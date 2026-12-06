#include "formatter.h"
#include "writer.h"
#include <stdint.h>
#include <inttypes.h>
#include <signal.h>
#include <errno.h>
#include <getopt.h>
#include <limits.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

typedef struct { Scheduler *scheduler; int width; size_t worker_id; WorkerMetrics *metrics; } WorkerContext;

typedef struct {
    size_t count, started;
    pthread_t *threads;
    WorkerContext *contexts;
    bool inline_run;
} WorkerGroup;

static void process_batch(WorkerContext *ctx, Batch *batch) {
    WorkerMetrics *m = ctx->metrics;
    if (m) { ++m->batches; m->tasks += batch->count; m->bytes += batch->input_bytes; }
    uint64_t format_start = m ? metrics_now() : 0;
    int error = 0;
    ByteBuffer output = { .data = batch->output_storage, .capacity = batch->output_capacity };
    for (size_t i = 0; i < batch->count; ++i) {
        Job *job = &batch->jobs[i];
        errno = 0;
        if (!error) {
            if (format_task_into(&job->task, job->input, ctx->width, &output) != 0)
                error = errno ? errno : EIO;
        }
        if (!batch->input_storage) free(job->input);
        job->input = NULL;
    }
    batch->output_storage = output.data;
    batch->output_length = output.length;
    batch->output_capacity = output.capacity;
    if (!batch->reuse_allowed || batch->input_capacity > FMT_CACHE_LIMIT || !batch->jobs_capacity) {
        free(batch->input_storage); batch->input_storage = NULL; batch->input_capacity = 0;
    }
    if (m) m->format_ns += metrics_now() - format_start;
    uint64_t start = m ? metrics_now() : 0;
    scheduler_complete(ctx->scheduler, batch, error);
    if (m) m->complete_ns += metrics_now() - start;

}
static void *worker(void *context) {
    WorkerContext *ctx = context;
    WorkerMetrics *m = ctx->metrics;
    if (m) m->start_ns = metrics_now();
    Batch *batch;
    while ((batch = scheduler_claim_for(ctx->scheduler, ctx->worker_id, m)) != NULL)
        process_batch(ctx, batch);
    if (m) m->end_ns = metrics_now();
    return NULL;
}
static int producer_room(Scheduler *s) {
    if (!scheduler_full(s)) return 0;
    return writer_next(s, stdout);
}
static int start_workers(WorkerGroup *g) {
    for (; g->started < g->count; ++g->started) {
        int error = pthread_create(&g->threads[g->started], NULL, worker, &g->contexts[g->started]);
        if (error) return error;
    }
    return 0;
}

/* Part 1 supplies byte ranges after scanning the entire stream. Preserve
   pipes in a temporary file so their ranges can be read a second time. */
static int dispatch(FILE *input, Scheduler *pool, BatchPolicy policy) {
    FILE *spool = NULL;
    TaskList tasks = {0};
    fpos_t start;
    int error = 0;
    PipelineMetrics *m = pool->detail;
    uint64_t start_ns = m ? metrics_now() : 0;
    if (fgetpos(input, &start) != 0) {
        spool = tmpfile();
        if (!spool) return errno ? errno : EIO;
        char block[32768];
        size_t n;
        while ((n = fread(block, 1, sizeof(block), input)) != 0) {
            if (fwrite(block, 1, n, spool) != n) {
                error = errno ? errno : EIO;
                goto done;
            }
        }
        if (ferror(input) || fseek(spool, 0, SEEK_SET) != 0 ||
            fgetpos(spool, &start) != 0) {
            error = errno ? errno : EIO;
            goto done;
        }
        input = spool;
    }
    if (m && spool) m->spool_ns += metrics_now() - start_ns;
    start_ns = m ? metrics_now() : 0;
    int parsed = parse_file(input, &tasks);
    if (m) m->parse_ns += metrics_now() - start_ns;
    if (parsed != 0 || fsetpos(input, &start) != 0) {
        error = errno ? errno : EIO;
        goto done;
    }
    scheduler_phase(pool, false);
    for (size_t i = 0; i < tasks.count;) {
        /* Retire before allocating staging memory or observing occupancy. */
        if ((error = producer_room(pool))) break;
        size_t count;
        start_ns = m ? metrics_now() : 0;
        error = scheduler_select(pool, tasks.items + i, tasks.count - i, policy, &count);
        if (m) m->batch_select_ns += metrics_now() - start_ns;
        if (error) break;
        if (count > SIZE_MAX / sizeof(Job)) { error = EOVERFLOW; break; }
        start_ns = m ? metrics_now() : 0;
        Batch batch = { .jobs = calloc(count, sizeof(Job)), .count = count };
        if (!batch.jobs) { error = ENOMEM; break; }
        batch.input_bytes = (size_t)(tasks.items[i + count - 1].end - tasks.items[i].start);
        batch.input_storage = malloc(batch.input_bytes ? batch.input_bytes : 1);
        if (!batch.input_storage) { batch_destroy(&batch); error = ENOMEM; break; }
        for (size_t j = 0; j < count; ++j) {
            Job *job = &batch.jobs[j];
            job->task = tasks.items[i + j];
            job->input = batch.input_storage + (size_t)(job->task.start - tasks.items[i].start);
        }
        errno = 0;
        if (fread(batch.input_storage, 1, batch.input_bytes, input) != batch.input_bytes)
            error = errno ? errno : EIO;
        if (m) m->input_read_ns += metrics_now() - start_ns;
        start_ns = m ? metrics_now() : 0;
        if (!error) error = scheduler_submit(pool, &batch);
        if (m) m->submit_ns += metrics_now() - start_ns;
        batch_destroy(&batch);
        if (error) break;
        i += count;
    }
done:
    free_tasks(&tasks);
    if (spool && fclose(spool) == EOF && !error) error = errno ? errno : EIO;
    return error;
}

/* Incremental parse, one pending task for byte-budget lookahead; no spool or
   whole-file TaskList. Input ownership transfers once per submitted batch. */
static int dispatch_stream(FILE *input, Scheduler *pool, BatchPolicy policy, WorkerGroup *group) {
    ParserStream parser;
    parser_stream_init(&parser, input);
    ByteBuffer pending_input = {0};
    Task pending_task;
    bool pending = false, eof = false, phase_started = false, allow_reuse = true;
    int error = 0;
    PipelineMetrics *m = pool->detail;
    while (!error && !eof) {
        if ((error = producer_room(pool))) break;
        if (!pending) {
            pending_input.length = 0;
            uint64_t start = m ? metrics_now() : 0;
            int state = parser_stream_next(&parser, &pending_task, &pending_input);
            if (m) m->parse_ns += metrics_now() - start;
            if (state < 0) { error = errno ? errno : EIO; break; }
            if (!state) break;
            pending = true;
        }
        size_t cap, budget;
        uint64_t start = m ? metrics_now() : 0;
        error = scheduler_limits(pool, policy, &cap, &budget);
        if (m) m->batch_select_ns += metrics_now() - start;
        if (error) break;
        Batch batch = {0};
        if (pending_input.length > 256) allow_reuse = false;
        if (allow_reuse) {
            error = scheduler_take_buffers(pool, &batch);
            if (error) break;
        }
        size_t allocated = batch.jobs_capacity;
        if (!batch.jobs) {
            allocated = cap < 32 ? cap : 32;
            batch.jobs = calloc(allocated, sizeof(Job));
        }
        ByteBuffer arena = { .data = batch.input_storage, .capacity = batch.input_capacity };
        if (!batch.jobs) { batch_destroy(&batch); error = ENOMEM; break; }
        while (batch.count < cap) {
            if (!pending) {
                pending_input.length = 0;
                start = m ? metrics_now() : 0;
                int state = parser_stream_next(&parser, &pending_task, &pending_input);
                if (m) m->parse_ns += metrics_now() - start;
                if (state < 0) { error = errno ? errno : EIO; break; }
                if (!state) { eof = true; break; }
                pending = true;
            }
            if (pending_input.length > 256) allow_reuse = false;
            if ((policy.mode == BATCH_SIZE || policy.mode == BATCH_ADAPTIVE) && batch.count &&
                (arena.length > budget || pending_input.length > budget - arena.length)) break;
            start = m ? metrics_now() : 0;
            if (batch.count == allocated) {
                size_t next = allocated > cap / 2 ? cap : allocated * 2;
                if (next > SIZE_MAX / sizeof(Job)) { error = EOVERFLOW; break; }
                Job *jobs = realloc(batch.jobs, next * sizeof(Job));
                if (!jobs) { error = ENOMEM; break; }
                batch.jobs = jobs; allocated = next;
            }
            if (!arena.length && pending_input.length > 65536) {
                free(arena.data); arena = pending_input; pending_input = (ByteBuffer){0};
            } else if (buffer_append(&arena, pending_input.data, pending_input.length)) {
                error = errno ? errno : ENOMEM; break;
            }
            batch.jobs[batch.count++] = (Job){ .task = pending_task };
            if (m) m->input_read_ns += metrics_now() - start;
            pending = false;
        }
        batch.reuse_allowed = allow_reuse && arena.length <= FMT_CACHE_LIMIT && allocated <= FMT_CACHE_LIMIT / sizeof(Job);
        batch.jobs_capacity = allocated;
        batch.input_capacity = arena.capacity;
        batch.input_storage = arena.data;
        batch.input_bytes = arena.length;
        bool inline_batch = !phase_started && parser.eof && !pending;
        if (!error) {
            for (size_t j = 0; j < batch.count; ++j)
                batch.jobs[j].input = arena.data + (size_t)(batch.jobs[j].task.start - batch.jobs[0].task.start);
            if (!phase_started) {
                if (!inline_batch) error = start_workers(group);
                if (!error) { scheduler_phase(pool, false); phase_started = true; }
            }
            start = m ? metrics_now() : 0;
            if (!error) error = scheduler_submit(pool, &batch);
            if (m) m->submit_ns += metrics_now() - start;
            if (!error && inline_batch) {
                /* EOF and no carried task: the whole input is one batch, so
                   there is no inter-batch formatting parallelism to exploit. */
                group->inline_run = true;
                free(pending_input.data); pending_input = (ByteBuffer){0};
                WorkerMetrics *w = group->contexts[0].metrics;
                if (w) w->start_ns = metrics_now();
                Batch *slot = scheduler_claim_for(pool, 0, w);
                if (!slot) error = ECANCELED;
                else process_batch(&group->contexts[0], slot);
                if (w) w->end_ns = metrics_now();
                if (!error) error = writer_next(pool, stdout);
                eof = true;
            }
        }
        batch_destroy(&batch);
    }
    free(pending_input.data);
    parser_stream_destroy(&parser);
    return error;
}

static int run(FILE *input, size_t count, int width, size_t capacity,
               BatchPolicy policy, bool stats, bool detail, SchedulerMode scheduler_mode, bool streaming) {
    Scheduler pool;
    int error = scheduler_init(&pool, capacity);
    if (error) return error;
    error = scheduler_configure(&pool, scheduler_mode, count);
    if (error) { scheduler_destroy(&pool); return error; }
    PipelineMetrics metrics = {0};
    if (detail) { pool.detail = &metrics; metrics.start_ns = metrics_now(); metrics.pipeline = streaming ? "stream" : "eager"; metrics.requested_workers = count; }
    pthread_t *threads = count <= SIZE_MAX / sizeof(*threads)
        ? calloc(count, sizeof(*threads)) : NULL;
    WorkerContext *contexts = count <= SIZE_MAX / sizeof(*contexts) ? calloc(count, sizeof(*contexts)) : NULL;
    WorkerMetrics *workers = detail && count <= SIZE_MAX / sizeof(*workers) ? calloc(count, sizeof(*workers)) : NULL;
    WorkerGroup group = { .count = count, .threads = threads, .contexts = contexts };
    if (!threads || !contexts || (detail && !workers)) { error = ENOMEM; goto done; }
    for (size_t i = 0; i < count; ++i)
        contexts[i] = (WorkerContext){ .scheduler = &pool, .width = width, .worker_id = i,
                                      .metrics = detail ? &workers[i] : NULL };
    if (!streaming && (error = start_workers(&group))) goto done;
    error = streaming ? dispatch_stream(input, &pool, policy, &group) : dispatch(input, &pool, policy);
    scheduler_phase(&pool, true);
    if (!error) error = writer_drain(&pool, stdout);
done:
    scheduler_stop(&pool);
    for (size_t i = 0; i < group.started; ++i) pthread_join(threads[i], NULL);
    if (detail) { metrics.end_ns = metrics_now(); metrics.inline_execution = group.inline_run; }
    if (stats) fprintf(stderr,
        "tasks=%zu batches=%zu avg_batch=%.3f max_batch=%zu queue_full=%zu\n",
        pool.task_count, pool.submitted,
        pool.submitted ? (double)pool.task_count / pool.submitted : 0.0,
        pool.max_batch, pool.queue_full);
    if (detail && workers)
        metrics_print(stderr, &metrics, workers, group.inline_run ? 1 : group.started, pool.submitted, pool.claimed,
                       pool.written, pool.task_count, pool.max_batch, pool.queue_full, scheduler_mode == SCHED_STATIC ? "static" : "dynamic");
    scheduler_destroy(&pool);
    free(workers);
    free(contexts);
    free(threads);
    return error;
}

static void usage(FILE *stream) {
    fprintf(stream, "Usage: parallel_fmt [-j THREADS] [-w WIDTH] [OPTIONS] [FILE|-]\n"
            "  --batch single|fixed|size|queue|adaptive  (default single)\n"
            "  --batch-size K                max tasks per batch (default 32)\n"
            "  --target-bytes B              adaptive base budget (default 16384)\n"
            "  --queue-size Q                outstanding batches (default 2 * threads)\n"
            "  --scheduler dynamic|static    (default dynamic; static is cyclic)\n"
            "  --pipeline eager|stream       input preparation (default stream)\n"
            "  --stats                       diagnostics on stderr\n"
            "  --stats-detail                detailed JSON diagnostics on stderr\n"
            "Default: 4 worker threads, width 75, standard input.\n");
}

static int positive_size(const char *text, size_t *result) {
    if (*text < '0' || *text > '9') return -1;
    char *end;
    errno = 0;
    uintmax_t value = strtoumax(text, &end, 10);
    if (errno || *end || !value || value > SIZE_MAX) return -1;
    *result = (size_t)value;
    return 0;
}

static int number(const char *text, int min, int max) {
    if (*text < '0' || *text > '9') return -1;
    char *end;
    errno = 0;
    long value = strtol(text, &end, 10);
    if (errno || *end || value < min || value > max) return -1;
    return (int)value;
}

int main(int argc, char **argv) {
    int threads = 4, width = 75, option;
    size_t capacity = 0;
    BatchPolicy policy = { BATCH_SINGLE, 32, 16384 };
    bool stats = false, detail = false, streaming = true;
    SchedulerMode scheduler_mode = SCHED_DYNAMIC;
    enum { OPT_BATCH = 256, OPT_SIZE, OPT_BYTES, OPT_QUEUE, OPT_STATS, OPT_DETAIL, OPT_SCHEDULER, OPT_PIPELINE };
    static const struct option options[] = {
        {"batch", required_argument, NULL, OPT_BATCH},
        {"batch-size", required_argument, NULL, OPT_SIZE},
        {"target-bytes", required_argument, NULL, OPT_BYTES},
        {"queue-size", required_argument, NULL, OPT_QUEUE},
        {"stats", no_argument, NULL, OPT_STATS},
        {"stats-detail", no_argument, NULL, OPT_DETAIL},
        {"scheduler", required_argument, NULL, OPT_SCHEDULER},
        {"pipeline", required_argument, NULL, OPT_PIPELINE},
        {"help", no_argument, NULL, 'h'},
        {NULL, 0, NULL, 0}
    };
    while ((option = getopt_long(argc, argv, "j:w:h", options, NULL)) != -1) {
        bool invalid = false;
        switch (option) {
        case 'j': threads = number(optarg, 1, INT_MAX); invalid = threads < 1; break;
        case 'w': width = number(optarg, 0, FMT_MAX_WIDTH); invalid = width < 0; break;
        case OPT_BATCH:
            if (!strcmp(optarg, "single")) policy.mode = BATCH_SINGLE;
            else if (!strcmp(optarg, "fixed")) policy.mode = BATCH_FIXED;
            else if (!strcmp(optarg, "adaptive")) policy.mode = BATCH_ADAPTIVE;
            else if (!strcmp(optarg, "size")) policy.mode = BATCH_SIZE;
            else if (!strcmp(optarg, "queue")) policy.mode = BATCH_QUEUE;
            else invalid = true;
            break;
        case OPT_PIPELINE:
            if (!strcmp(optarg, "stream")) streaming = true;
            else if (!strcmp(optarg, "eager")) streaming = false;
            else invalid = true;
            break;
        case OPT_SCHEDULER:
            if (!strcmp(optarg, "dynamic")) scheduler_mode = SCHED_DYNAMIC;
            else if (!strcmp(optarg, "static")) scheduler_mode = SCHED_STATIC;
            else invalid = true;
            break;
        case OPT_SIZE: invalid = positive_size(optarg, &policy.max_tasks) != 0; break;
        case OPT_BYTES: invalid = positive_size(optarg, &policy.target_bytes) != 0; break;
        case OPT_QUEUE: invalid = positive_size(optarg, &capacity) != 0; break;
        case OPT_STATS: stats = true; break;
        case OPT_DETAIL: detail = true; break;
        case 'h': usage(stdout); return 0;
        default: usage(stderr); return 2;
        }
        if (invalid) {
            fprintf(stderr, "Invalid option value: %s\n", optarg);
            return 2;
        }
    }
    if (policy.mode == BATCH_QUEUE && policy.max_tasks > SIZE_MAX / 2) {
        fprintf(stderr, "Queue batch-size overflows hard max (2*K)\n");
        return 2;
    }
    if (!capacity) {
        if ((size_t)threads > SIZE_MAX / 2) {
            fprintf(stderr, "Thread count exceeds queue capacity limit\n");
            return 2;
        }
        capacity = (size_t)threads * 2;
    }
    /* Report EPIPE through the ordinary cleanup path. */
    signal(SIGPIPE, SIG_IGN);
    if (argc - optind > 1) {
        usage(stderr);
        return 2;
    }
    FILE *input = stdin;
    if (optind < argc && strcmp(argv[optind], "-") != 0) {
        input = fopen(argv[optind], "rb");
        if (!input) {
            perror(argv[optind]);
            return 1;
        }
    }
    int error = run(input, threads, width, capacity, policy, stats, detail, scheduler_mode, streaming);
    if (input != stdin && fclose(input) == EOF && !error) error = errno ? errno : EIO;
    if (error) fprintf(stderr, "parallel_fmt: %s\n", strerror(error));
    return error ? 1 : 0;
}
