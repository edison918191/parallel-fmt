#ifndef SCHEDULER_H
#define SCHEDULER_H
#include "parser.h"
#include "metrics.h"
#include <pthread.h>

typedef enum { BATCH_SINGLE, BATCH_FIXED, BATCH_ADAPTIVE, BATCH_SIZE, BATCH_QUEUE } BatchMode;
typedef enum { SCHED_DYNAMIC, SCHED_STATIC } SchedulerMode;
typedef struct {
    BatchMode mode;
    size_t max_tasks, target_bytes;
} BatchPolicy;
typedef struct {
    Task task;
    char *input, *output;
    size_t length;
} Job;
typedef struct {
    Job *jobs;
    size_t jobs_capacity, input_capacity, output_capacity;
    char *input_storage;
    char *output_storage;
    size_t output_length;
    bool reuse_allowed;
    size_t count, input_bytes, sequence;
    int error;
    bool ready;
} Batch;
typedef struct {
    pthread_mutex_t mutex;
    pthread_cond_t work, result;
    Batch *slots;
    size_t capacity, submitted, claimed, written;
    size_t task_count, max_batch, queue_full;
    bool stopping;
    PipelineMetrics *detail;
    size_t ready_count;
    SchedulerMode mode;
    size_t worker_count, *next_owned;
    pthread_cond_t *owner_work;
} Scheduler;

/* All synchronization is internal. Main is the sole submitter and writer.
   Destroy only after every started worker has joined. */
int scheduler_init(Scheduler *s, size_t capacity);
/* Configure once, before creating workers. Static is cyclic by batch ID. */
int scheduler_configure(Scheduler *s, SchedulerMode mode, size_t worker_count);
void scheduler_stop(Scheduler *s);
void scheduler_destroy(Scheduler *s);
void batch_destroy(Batch *batch);
bool scheduler_full(Scheduler *s);
bool scheduler_pending(Scheduler *s);
/* Success transfers ownership and clears *batch; failure leaves it untouched. */
int scheduler_submit(Scheduler *s, Batch *batch);
/* Main-only: acquire cached buffers of an available ring slot. */
int scheduler_take_buffers(Scheduler *s, Batch *batch);
Batch *scheduler_claim(Scheduler *s);
Batch *scheduler_claim_for(Scheduler *s, size_t worker_id, WorkerMetrics *worker);
Batch *scheduler_claim_timed(Scheduler *s, WorkerMetrics *worker);
void scheduler_phase(Scheduler *s, bool drain);
void scheduler_complete(Scheduler *s, Batch *batch, int error);
Batch *scheduler_wait_next(Scheduler *s);
void scheduler_retire(Scheduler *s);
/* Pure selector for deterministic tests. Returns an errno code on invalid ranges/overflow. */
int batch_select(const Task *tasks, size_t remaining, BatchPolicy policy,
                 size_t queued, size_t capacity, size_t *count);
int scheduler_limits(Scheduler *s, BatchPolicy policy, size_t *cap, size_t *budget);
int scheduler_select(Scheduler *s, const Task *tasks, size_t remaining,
                     BatchPolicy policy, size_t *count);
#endif
