#include "writer.h"
#include <errno.h>

int writer_next(Scheduler *s, FILE *output) {
    Batch *b = scheduler_wait_next(s);
    if (!b) return ECANCELED;
    if (b->error) return b->error;
    uint64_t start = s->detail ? metrics_now() : 0;
    if (b->output_storage) {
        if (fwrite(b->output_storage, 1, b->output_length, output) != b->output_length)
            return errno ? errno : EIO;
    } else for (size_t i = 0; i < b->count; ++i) {
        Job *j = &b->jobs[i];
        if (fwrite(j->output, 1, j->length, output) != j->length)
            return errno ? errno : EIO;
    }
    if (s->detail) s->detail->writer_write_ns += metrics_now() - start;
    start = s->detail ? metrics_now() : 0;
    scheduler_retire(s);
    if (s->detail) s->detail->writer_retire_ns += metrics_now() - start;
    return 0;
}

int writer_drain(Scheduler *s, FILE *output) {
    while (scheduler_pending(s)) {
        int e = writer_next(s, output);
        if (e) return e;
    }
    uint64_t start = s->detail ? metrics_now() : 0;
    int error = fflush(output) == EOF ? (errno ? errno : EIO) : 0;
    if (s->detail) s->detail->flush_ns += metrics_now() - start;
    return error;
}
