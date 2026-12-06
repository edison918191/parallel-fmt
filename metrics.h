#ifndef METRICS_H
#define METRICS_H
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <time.h>
#include <errno.h>

typedef struct {
    uint64_t start_ns, end_ns, claim_wait_ns, startup_parse_wait_ns;
    uint64_t dispatch_wait_ns, drain_wait_ns, format_ns, complete_ns;
    size_t batches, tasks, bytes;
} WorkerMetrics;

typedef struct {
    const char *pipeline;
    bool inline_execution;
    size_t requested_workers;
    uint64_t start_ns, end_ns, parse_done_ns, dispatch_done_ns;
    uint64_t parse_ns, spool_ns, input_read_ns, batch_select_ns, submit_ns;
    uint64_t writer_wait_ns, writer_write_ns, writer_retire_ns, flush_ns;
    uint64_t hol_wait_ns;
    size_t writer_wait_events, hol_events;
    size_t outstanding_tasks, outstanding_bytes;
    size_t peak_batches, peak_tasks, peak_bytes;
    size_t task_hist[66], byte_hist[65], tiers[3];
} PipelineMetrics;

static inline uint64_t metrics_now(void) {
    struct timespec t = {0};
    int saved = errno;
    clock_gettime(CLOCK_MONOTONIC, &t);
    errno = saved;
    return (uint64_t)t.tv_sec * UINT64_C(1000000000) + (uint64_t)t.tv_nsec;
}
static inline uint64_t metrics_overlap(uint64_t a, uint64_t b, uint64_t c, uint64_t d) {
    uint64_t lo = a > c ? a : c, hi = b < d ? b : d;
    return hi > lo ? hi - lo : 0;
}
void metrics_print(FILE *out, const PipelineMetrics *m, const WorkerMetrics *workers,
                   size_t count, size_t submitted, size_t claimed, size_t written,
                   size_t tasks, size_t max_batch, size_t queue_full, const char *scheduler);
#endif
