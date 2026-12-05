#include "scheduler.h"
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>

int main(void) {
    Task tasks[10];
    for (size_t i = 0; i < 10; ++i)
        tasks[i] = (Task){ .start = (off_t)i * 100, .end = (off_t)(i + 1) * 100 };
    BatchPolicy p = { BATCH_ADAPTIVE, 10, 800 };
    size_t n;
    assert(!batch_select(tasks, 0, p, 0, 8, &n) && n == 0);
    assert(!batch_select(tasks, 10, p, 0, 8, &n) && n == 2);
    assert(!batch_select(tasks, 10, p, 1, 8, &n) && n == 8);
    assert(!batch_select(tasks, 10, p, 4, 8, &n) && n == 10);
    assert(!batch_select(tasks, 10, p, 1, 3, &n) && n == 8);
    assert(!batch_select(tasks, 10, p, 2, 3, &n) && n == 10);
    assert(!batch_select(tasks, 3, p, 4, 8, &n) && n == 3);
    p.max_tasks = 4;
    assert(!batch_select(tasks, 10, p, 4, 8, &n) && n == 4);
    p.target_bytes = 1;
    assert(!batch_select(tasks, 10, p, 0, 1, &n) && n == 1);
    p.target_bytes = SIZE_MAX;
    assert(!batch_select(tasks, 10, p, 4, 8, &n) && n == 4);
    p.mode = BATCH_FIXED;
    assert(!batch_select(tasks, 10, p, 0, 8, &n) && n == 4);
    p.mode = BATCH_SINGLE;
    assert(!batch_select(tasks, 10, p, 0, 8, &n) && n == 1);
    tasks[0].start = -1;
    assert(batch_select(tasks, 10, p, 0, 8, &n) == EINVAL);
    tasks[0].start = 101;
    assert(batch_select(tasks, 10, p, 0, 8, &n) == EINVAL);
    p.max_tasks = 0;
    assert(batch_select(tasks, 10, p, 0, 8, &n) == EINVAL);
    /* Zero-length ranges and byte-only / queue-only ablations. */
    tasks[0] = (Task){ .start = 0, .end = 0 };
    p = (BatchPolicy){ BATCH_SIZE, 10, 250 };
    assert(!batch_select(tasks, 10, p, 0, 8, &n) && n == 3);
    assert(!batch_select(tasks, 10, p, 7, 8, &n) && n == 3);
    p.target_bytes = 1;
    tasks[0].end = 100;
    assert(!batch_select(tasks, 10, p, 0, 8, &n) && n == 1);
    p = (BatchPolicy){ BATCH_QUEUE, 4, 1 };
    assert(!batch_select(tasks, 10, p, 0, 8, &n) && n == 1);
    assert(!batch_select(tasks, 10, p, 1, 8, &n) && n == 4);
    assert(!batch_select(tasks, 10, p, 4, 8, &n) && n == 8);
    assert(!batch_select(tasks, 10, p, 1, 3, &n) && n == 4);
    assert(!batch_select(tasks, 10, p, 2, 3, &n) && n == 8);
    assert(!batch_select(tasks, 2, p, 4, 8, &n) && n == 2);
    p.max_tasks = SIZE_MAX;
    assert(batch_select(tasks, 10, p, 4, 8, &n) == EOVERFLOW);
    puts("batch selector: 25 PASS");
    return 0;
}
