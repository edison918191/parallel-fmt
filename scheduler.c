#include "scheduler.h"
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>

int scheduler_init(Scheduler *s, size_t capacity) {
    *s = (Scheduler){0};
    if (!capacity || capacity > SIZE_MAX / sizeof(*s->slots)) return EINVAL;
    s->slots = calloc(capacity, sizeof(*s->slots));
    if (!s->slots) return ENOMEM;
    int e = pthread_mutex_init(&s->mutex, NULL);
    if (e) goto slots;
    e = pthread_cond_init(&s->work, NULL);
    if (e) goto mutex;
    e = pthread_cond_init(&s->result, NULL);
    if (e) goto work;
    s->capacity = capacity;
    return 0;
work: pthread_cond_destroy(&s->work);
mutex: pthread_mutex_destroy(&s->mutex);
slots: free(s->slots); s->slots = NULL; return e;
}

int scheduler_configure(Scheduler *s, SchedulerMode mode, size_t count) {
    if (!count || count > SIZE_MAX / sizeof(size_t) ||
        (mode != SCHED_DYNAMIC && mode != SCHED_STATIC)) return EINVAL;
    if (s->submitted || s->next_owned) return EBUSY;
    if (mode == SCHED_STATIC) {
        if (count > SIZE_MAX / sizeof(pthread_cond_t)) return EOVERFLOW;
        size_t *next = calloc(count, sizeof(*next));
        pthread_cond_t *conditions = calloc(count, sizeof(*conditions));
        if (!next || !conditions) { free(next); free(conditions); return ENOMEM; }
        size_t initialized = 0;
        for (; initialized < count; ++initialized) {
            int error = pthread_cond_init(&conditions[initialized], NULL);
            if (error) {
                while (initialized) pthread_cond_destroy(&conditions[--initialized]);
                free(next); free(conditions); return error;
            }
            next[initialized] = initialized;
        }
        s->next_owned = next; s->owner_work = conditions;
    }
    s->worker_count = count;
    s->mode = mode;
    return 0;
}

void batch_destroy(Batch *b) {
    for (size_t i = 0; i < b->count; ++i) {
        if (!b->input_storage) free(b->jobs[i].input);
        free(b->jobs[i].output);
    }
    free(b->output_storage);
    free(b->input_storage);
    free(b->jobs);
    *b = (Batch){0};
}

void scheduler_stop(Scheduler *s) {
    pthread_mutex_lock(&s->mutex);
    s->stopping = true;
    pthread_cond_broadcast(&s->work);
    if (s->owner_work) for (size_t i = 0; i < s->worker_count; ++i) pthread_cond_broadcast(&s->owner_work[i]);
    pthread_cond_broadcast(&s->result);
    pthread_mutex_unlock(&s->mutex);
}

void scheduler_destroy(Scheduler *s) {
    for (size_t i = 0; i < s->capacity; ++i) batch_destroy(&s->slots[i]);
    free(s->slots);
    free(s->next_owned);
    if (s->owner_work) for (size_t i = 0; i < s->worker_count; ++i) pthread_cond_destroy(&s->owner_work[i]);
    free(s->owner_work);
    pthread_cond_destroy(&s->result);
    pthread_cond_destroy(&s->work);
    pthread_mutex_destroy(&s->mutex);
}

bool scheduler_full(Scheduler *s) {
    pthread_mutex_lock(&s->mutex);
    bool full = s->submitted - s->written == s->capacity;
    if (full) ++s->queue_full;
    pthread_mutex_unlock(&s->mutex);
    return full;
}

bool scheduler_pending(Scheduler *s) {
    pthread_mutex_lock(&s->mutex);
    bool pending = s->written != s->submitted;
    pthread_mutex_unlock(&s->mutex);
    return pending;
}

int scheduler_submit(Scheduler *s, Batch *b) {
    pthread_mutex_lock(&s->mutex);
    int e = 0;
    if (s->stopping) e = ECANCELED;
    else if (s->submitted == SIZE_MAX || b->count > SIZE_MAX - s->task_count) e = EOVERFLOW;
    else if (s->submitted - s->written == s->capacity) e = EAGAIN;
    else if (s->detail && b->input_bytes > SIZE_MAX - s->detail->outstanding_bytes) e = EOVERFLOW;
    else {
        Batch *slot = &s->slots[s->submitted % s->capacity];
        if (slot->jobs || slot->input_storage || slot->output_storage) batch_destroy(slot);
        *slot = *b;
        slot->sequence = s->submitted++;
        s->task_count += b->count;
        if (b->count > s->max_batch) s->max_batch = b->count;
        if (s->detail) {
            PipelineMetrics *m = s->detail;
            m->outstanding_tasks += b->count;
            m->outstanding_bytes += b->input_bytes;
            size_t pending = s->submitted - s->written;
            if (pending > m->peak_batches) m->peak_batches = pending;
            if (m->outstanding_tasks > m->peak_tasks) m->peak_tasks = m->outstanding_tasks;
            if (m->outstanding_bytes > m->peak_bytes) m->peak_bytes = m->outstanding_bytes;
            ++m->task_hist[b->count < 65 ? b->count : 65];
            size_t bin = 0, bytes = b->input_bytes;
            while (bytes) { ++bin; bytes >>= 1; }
            ++m->byte_hist[bin];
        }
        *b = (Batch){0};
        if (s->mode == SCHED_STATIC) pthread_cond_signal(&s->owner_work[slot->sequence % s->worker_count]);
        else pthread_cond_signal(&s->work);
    }
    pthread_mutex_unlock(&s->mutex);
    return e;
}

static bool available(Scheduler *s, size_t id) {
    if (s->mode == SCHED_DYNAMIC) return s->claimed < s->submitted;
    size_t next = s->next_owned[id];
    return next < s->submitted && next >= s->written &&
        s->slots[next % s->capacity].sequence == next;
}

Batch *scheduler_claim_for(Scheduler *s, size_t id, WorkerMetrics *w) {
    if (s->mode == SCHED_STATIC && id >= s->worker_count) { errno = EINVAL; return NULL; }
    pthread_mutex_lock(&s->mutex);
    while (!s->stopping && !available(s, id)) {
        uint64_t start = w ? metrics_now() : 0;
        pthread_cond_wait(s->mode == SCHED_STATIC ? &s->owner_work[id] : &s->work, &s->mutex);
        if (w) {
            uint64_t end = metrics_now();
            uint64_t parsed = s->detail->parse_done_ns ? s->detail->parse_done_ns : end;
            uint64_t dispatched = s->detail->dispatch_done_ns ? s->detail->dispatch_done_ns : end;
            w->claim_wait_ns += end - start;
            w->startup_parse_wait_ns += metrics_overlap(start, end, 0, parsed);
            w->dispatch_wait_ns += metrics_overlap(start, end, parsed, dispatched);
            w->drain_wait_ns += metrics_overlap(start, end, dispatched, end);
        }
    }
    Batch *b = NULL;
    if (!s->stopping) {
        size_t sequence = s->mode == SCHED_STATIC ? s->next_owned[id] : s->claimed;
        ++s->claimed;
        if (s->mode == SCHED_STATIC)
            s->next_owned[id] = sequence > SIZE_MAX - s->worker_count ? SIZE_MAX : sequence + s->worker_count;
        b = &s->slots[sequence % s->capacity];
    }
    pthread_mutex_unlock(&s->mutex);
    return b;
}

Batch *scheduler_claim_timed(Scheduler *s, WorkerMetrics *w) { return scheduler_claim_for(s, 0, w); }
Batch *scheduler_claim(Scheduler *s) { return scheduler_claim_for(s, 0, NULL); }

void scheduler_phase(Scheduler *s, bool drain) {
    if (!s->detail) return;
    pthread_mutex_lock(&s->mutex);
    if (drain) {
        s->detail->dispatch_done_ns = metrics_now();
        if (!s->detail->parse_done_ns) s->detail->parse_done_ns = s->detail->dispatch_done_ns;
    }
    else s->detail->parse_done_ns = metrics_now();
    pthread_mutex_unlock(&s->mutex);
}

void scheduler_complete(Scheduler *s, Batch *b, int error) {
    pthread_mutex_lock(&s->mutex);
    b->error = error;
    b->ready = true;
    if (s->detail) ++s->ready_count;
    pthread_cond_signal(&s->result);
    pthread_mutex_unlock(&s->mutex);
}

Batch *scheduler_wait_next(Scheduler *s) {
    uint64_t start = s->detail ? metrics_now() : 0;
    pthread_mutex_lock(&s->mutex);
    Batch *b = &s->slots[s->written % s->capacity];
    uint64_t hol_start = 0;
    if (s->detail && !b->ready && !s->stopping) ++s->detail->writer_wait_events;
    while (!b->ready && !s->stopping) {
        if (s->detail && s->ready_count && !hol_start) {
            hol_start = metrics_now();
            ++s->detail->hol_events;
        }
        pthread_cond_wait(&s->result, &s->mutex);
    }
    if (s->detail) {
        uint64_t end = metrics_now();
        s->detail->writer_wait_ns += end - start;
        if (hol_start) s->detail->hol_wait_ns += end - hol_start;
    }
    if (!b->ready) b = NULL;
    pthread_mutex_unlock(&s->mutex);
    return b;
}

void scheduler_retire(Scheduler *s) {
    /* Completed worker no longer accesses this slot. Only main can reuse it. */
    Batch *b = &s->slots[s->written % s->capacity];
    size_t tasks = b->count, bytes = b->input_bytes;
    if (b->reuse_allowed && b->jobs_capacity && b->jobs_capacity <= FMT_CACHE_LIMIT / sizeof(Job) && b->input_bytes <= FMT_CACHE_LIMIT && b->output_length <= FMT_CACHE_LIMIT && b->input_capacity <= FMT_CACHE_LIMIT && b->output_capacity <= FMT_CACHE_LIMIT) {
        for (size_t i = 0; i < b->count; ++i) {
            if (!b->input_storage) free(b->jobs[i].input);
            free(b->jobs[i].output);
        }
        b->count = b->input_bytes = b->output_length = 0;
        b->ready = false; b->error = 0;
    } else batch_destroy(b);
    pthread_mutex_lock(&s->mutex);
    ++s->written;
    if (s->detail) {
        --s->ready_count;
        s->detail->outstanding_tasks -= tasks;
        s->detail->outstanding_bytes -= bytes;
    }
    pthread_mutex_unlock(&s->mutex);
}

static int policy_limits(BatchPolicy p, size_t queued, size_t capacity,
                         size_t *cap_out, size_t *budget_out) {
    if (!p.max_tasks || !p.target_bytes || !capacity ||
        p.mode < BATCH_SINGLE || p.mode > BATCH_QUEUE) return EINVAL;
    size_t cap = p.mode == BATCH_SINGLE ? 1 : p.max_tasks;
    if (p.mode == BATCH_QUEUE) {
        if (p.max_tasks > SIZE_MAX / 2) return EOVERFLOW;
        if (!queued) cap = p.max_tasks / 4 ? p.max_tasks / 4 : 1;
        else if (queued >= capacity / 2 + capacity % 2) cap = p.max_tasks * 2;
    }
    size_t budget = p.target_bytes;
    if (p.mode == BATCH_ADAPTIVE) {
        if (!queued) budget = budget / 4 ? budget / 4 : 1;
        else if (queued >= capacity / 2 + capacity % 2)
            budget = budget > SIZE_MAX / 2 ? SIZE_MAX : budget * 2;
    }
    *cap_out = cap; *budget_out = budget;
    return 0;
}

int batch_select(const Task *tasks, size_t remaining, BatchPolicy p,
                 size_t queued, size_t capacity, size_t *count) {
    *count = 0;
    size_t cap, budget;
    int error = policy_limits(p, queued, capacity, &cap, &budget);
    if (error) return error;
    size_t bytes = 0;
    while (*count < remaining && *count < cap) {
        const Task *t = &tasks[*count];
        if (t->start < 0 || t->end < t->start ||
            (uintmax_t)(t->end - t->start) > SIZE_MAX) return EINVAL;
        size_t length = (size_t)(t->end - t->start);
        if (length > SIZE_MAX - bytes) return EOVERFLOW;
        if ((p.mode == BATCH_ADAPTIVE || p.mode == BATCH_SIZE) && *count &&
            (bytes > budget || length > budget - bytes)) break;
        bytes += length;
        ++*count;
    }
    return 0;
}

int scheduler_select(Scheduler *s, const Task *tasks, size_t remaining,
                     BatchPolicy p, size_t *count) {
    pthread_mutex_lock(&s->mutex);
    size_t queued = s->submitted - s->claimed;
    if (s->detail && (p.mode == BATCH_ADAPTIVE || p.mode == BATCH_QUEUE)) {
        size_t tier = !queued ? 0 : queued >= s->capacity / 2 + s->capacity % 2 ? 2 : 1;
        ++s->detail->tiers[tier];
    }
    pthread_mutex_unlock(&s->mutex);
    return batch_select(tasks, remaining, p, queued, s->capacity, count);
}

int scheduler_limits(Scheduler *s, BatchPolicy p, size_t *cap, size_t *budget) {
    pthread_mutex_lock(&s->mutex);
    size_t queued = s->submitted - s->claimed;
    if (s->detail && (p.mode == BATCH_ADAPTIVE || p.mode == BATCH_QUEUE)) {
        size_t tier = !queued ? 0 : queued >= s->capacity / 2 + s->capacity % 2 ? 2 : 1;
        ++s->detail->tiers[tier];
    }
    pthread_mutex_unlock(&s->mutex);
    return policy_limits(p, queued, s->capacity, cap, budget);
}

int scheduler_take_buffers(Scheduler *s, Batch *batch) {
    pthread_mutex_lock(&s->mutex);
    int error = s->stopping ? ECANCELED : s->submitted - s->written == s->capacity ? EAGAIN : 0;
    if (!error) {
        Batch *slot = &s->slots[s->submitted % s->capacity];
        *batch = *slot;
        *slot = (Batch){0};
    }
    pthread_mutex_unlock(&s->mutex);
    return error;
}
