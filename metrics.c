#include "metrics.h"
#include <inttypes.h>

void metrics_print(FILE *out, const PipelineMetrics *m, const WorkerMetrics *workers,
                   size_t count, size_t submitted, size_t claimed, size_t written,
                   size_t tasks, size_t max_batch, size_t queue_full, const char *scheduler) {
    fprintf(out, "{\"schema\":2,\"scheduler\":\"%s\",\"elapsed_ns\":%" PRIu64,
            scheduler, m->end_ns - m->start_ns);
    fprintf(out, ",\"pipeline\":\"%s\",\"inline_execution\":%s,\"requested_workers\":%zu,\"worker_threads\":%zu",
            m->pipeline ? m->pipeline : "eager", m->inline_execution ? "true" : "false",
            m->requested_workers, m->inline_execution ? 0 : count);
#define NS(name) fprintf(out, ",\"" #name "\":%" PRIu64, m->name)
    NS(parse_ns); NS(spool_ns); NS(input_read_ns); NS(batch_select_ns); NS(submit_ns);
    NS(writer_wait_ns); NS(writer_write_ns); NS(writer_retire_ns); NS(flush_ns); NS(hol_wait_ns);
#undef NS
    fprintf(out, ",\"submitted\":%zu,\"claimed\":%zu,\"written\":%zu,\"tasks\":%zu,"
            "\"max_batch\":%zu,\"avg_batch\":%.6f,\"queue_full_count\":%zu,"
            "\"writer_wait_events\":%zu,\"hol_events\":%zu,"
            "\"peak_outstanding_batches\":%zu,\"peak_outstanding_tasks\":%zu,"
            "\"peak_outstanding_input_bytes\":%zu,\"budget_tier_counts\":[%zu,%zu,%zu]",
            submitted, claimed, written, tasks, max_batch,
            submitted ? (double)tasks / submitted : 0., queue_full,
            m->writer_wait_events, m->hol_events, m->peak_batches, m->peak_tasks,
            m->peak_bytes, m->tiers[0], m->tiers[1], m->tiers[2]);
    fprintf(out, ",\"batch_task_hist\":[");
    for (size_t i = 0; i < 66; ++i) fprintf(out, "%s%zu", i ? "," : "", m->task_hist[i]);
    fprintf(out, "],\"batch_byte_log2_hist\":[");
    for (size_t i = 0; i < 65; ++i) fprintf(out, "%s%zu", i ? "," : "", m->byte_hist[i]);
    fprintf(out, "],\"workers\":[");
    for (size_t i = 0; i < count; ++i) {
        const WorkerMetrics *w = &workers[i];
        uint64_t observation = w->end_ns >= w->start_ns ? w->end_ns - w->start_ns : 0;
        uint64_t dispatch_observation = metrics_overlap(w->start_ns, w->end_ns,
                                                        m->parse_done_ns, m->dispatch_done_ns);
        fprintf(out, "%s{\"id\":%zu,\"batches\":%zu,\"tasks\":%zu,\"bytes\":%zu,"
                "\"observation_ns\":%" PRIu64 ",\"dispatch_observation_ns\":%" PRIu64
                ",\"claim_wait_ns\":%" PRIu64 ",\"startup_parse_wait_ns\":%" PRIu64
                ",\"dispatch_wait_ns\":%" PRIu64 ",\"drain_wait_ns\":%" PRIu64
                ",\"worker_format_ns\":%" PRIu64 ",\"complete_ns\":%" PRIu64
                ",\"idle_ratio\":%.9f,\"dispatch_idle_ratio\":%.9f}",
                i ? "," : "", i, w->batches, w->tasks, w->bytes, observation, dispatch_observation,
                w->claim_wait_ns, w->startup_parse_wait_ns, w->dispatch_wait_ns, w->drain_wait_ns,
                w->format_ns, w->complete_ns,
                observation ? (double)w->claim_wait_ns / observation : 0.,
                dispatch_observation ? (double)w->dispatch_wait_ns / dispatch_observation : 0.);
    }
    fprintf(out, "]}\n");
}
