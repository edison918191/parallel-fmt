/* Test-only link wrapper. No production runtime or semantics changes. */
#include "scheduler.h"
#include <errno.h>
#include <stdlib.h>

int __real_scheduler_submit(Scheduler *, Batch *);
int __wrap_scheduler_submit(Scheduler *s, Batch *b) {
    size_t sequence = s->submitted, count = b->count, bytes = b->input_bytes;
    Task first = b->jobs[0].task, last = b->jobs[count - 1].task;
    int error = __real_scheduler_submit(s, b);
    if (!error) {
        const char *path = getenv("BOUNDARY_LOG");
        if (!path) return EINVAL;
        FILE *out = fopen(path, sequence ? "a" : "w");
        if (!out) return errno ? errno : EIO;
        int failed = fprintf(out, "%zu,%zu,%zu,%zu,%lld,%lld,%zu\n", sequence, first.id, last.id,
                             count, (long long)first.start, (long long)last.end, bytes) < 0;
        if (fclose(out) != 0 || failed) return EIO;
    }
    return error;
}
