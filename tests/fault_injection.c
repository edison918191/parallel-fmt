/* Test-only linker wrappers: production binary has no injection hooks. */
#include "formatter.h"
#include <errno.h>
#include <pthread.h>
#include <stdatomic.h>
#include <time.h>
#include <stdlib.h>

static bool fail(const char *name, atomic_size_t *counter) {
    const char *value = getenv(name);
    size_t n = atomic_fetch_add(counter, 1) + 1;
    return value && n == strtoull(value, NULL, 10);
}
static atomic_size_t allocations, creates, formats, reads, writes, mutexes, conditions;
void *__real_malloc(size_t);
void *__real_calloc(size_t, size_t);
void *__real_realloc(void *, size_t);
void *__wrap_malloc(size_t n) {
    if (fail("FAIL_ALLOC", &allocations)) { errno = ENOMEM; return NULL; }
    return __real_malloc(n);
}
void *__wrap_calloc(size_t n, size_t size) {
    if (fail("FAIL_ALLOC", &allocations)) { errno = ENOMEM; return NULL; }
    return __real_calloc(n, size);
}
void *__wrap_realloc(void *p, size_t n) {
    if (fail("FAIL_ALLOC", &allocations)) { errno = ENOMEM; return NULL; }
    return __real_realloc(p, n);
}
int __real_pthread_create(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
int __wrap_pthread_create(pthread_t *t, const pthread_attr_t *a, void *(*f)(void *), void *p) {
    if (fail("FAIL_THREAD", &creates)) return EAGAIN;
    return __real_pthread_create(t, a, f, p);
}
int __real_pthread_mutex_init(pthread_mutex_t *, const pthread_mutexattr_t *);
int __wrap_pthread_mutex_init(pthread_mutex_t *m, const pthread_mutexattr_t *a) {
    if (fail("FAIL_MUTEX", &mutexes)) return ENOMEM;
    return __real_pthread_mutex_init(m, a);
}
int __real_pthread_cond_init(pthread_cond_t *, const pthread_condattr_t *);
int __wrap_pthread_cond_init(pthread_cond_t *c, const pthread_condattr_t *a) {
    if (fail("FAIL_COND", &conditions)) return ENOMEM;
    return __real_pthread_cond_init(c, a);
}
static int format_fault(const Task *t) {
    if (getenv("SLOW_TASK0") && t->id == 0) {
        struct timespec delay = { .tv_nsec = 50000000 };
        nanosleep(&delay, NULL);
    }
    if (fail("FAIL_FORMAT", &formats)) { errno = 0; return -1; }
    return 0;
}
int __real_format_task(const Task *, const char *, int, char **, size_t *);
int __wrap_format_task(const Task *t, const char *b, int w, char **o, size_t *n) {
    if (format_fault(t)) return -1;
    return __real_format_task(t, b, w, o, n);
}
int __real_format_task_into(const Task *, const char *, int, ByteBuffer *);
int __wrap_format_task_into(const Task *t, const char *b, int w, ByteBuffer *o) {
    if (format_fault(t)) return -1;
    return __real_format_task_into(t, b, w, o);
}
size_t __real_fread(void *, size_t, size_t, FILE *);
size_t __wrap_fread(void *b, size_t s, size_t n, FILE *f) {
    if (fail("FAIL_READ", &reads)) { errno = EIO; return 0; }
    return __real_fread(b, s, n, f);
}
size_t __real_fwrite(const void *, size_t, size_t, FILE *);
size_t __wrap_fwrite(const void *b, size_t s, size_t n, FILE *f) {
    if (fail("FAIL_WRITE", &writes)) { errno = 0; return 0; }
    return __real_fwrite(b, s, n, f);
}

int __real_clock_gettime(clockid_t, struct timespec *);
int __wrap_clock_gettime(clockid_t id, struct timespec *value) {
    if (getenv("FORBID_CLOCK")) abort();
    return __real_clock_gettime(id, value);
}

/* Count reachable allocation sites for each actual storage strategy. */
__attribute__((destructor)) static void report_allocations(void) {
    if (getenv("COUNT_ALLOC")) fprintf(stderr, "allocations=%zu\n", atomic_load(&allocations));
}
