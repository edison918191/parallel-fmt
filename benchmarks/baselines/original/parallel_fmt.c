#include "formatter.h"
#include <errno.h>
#include <getopt.h>
#include <limits.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    Task task;
    char *input;
    char *output;
    size_t length;
    int error;
    bool ready;
} Slot;

typedef struct {
    pthread_mutex_t mutex;
    pthread_cond_t work;
    pthread_cond_t result;
    Slot *slots;
    size_t capacity;
    size_t submitted, claimed, written;
    int width;
    bool stopping;
} Pool;

static void *worker(void *context) {
    Pool *pool = context;
    pthread_mutex_lock(&pool->mutex);
    for (;;) {
        while (!pool->stopping && pool->claimed == pool->submitted)
            pthread_cond_wait(&pool->work, &pool->mutex);
        if (pool->stopping) break;
        Slot *slot = &pool->slots[pool->claimed++ % pool->capacity];
        pthread_mutex_unlock(&pool->mutex);

        if (format_task(&slot->task, slot->input, pool->width,
                        &slot->output, &slot->length) != 0)
            slot->error = errno;
        free(slot->input);
        slot->input = NULL;

        pthread_mutex_lock(&pool->mutex);
        slot->ready = true;
        /* Only the producer/writer waits for results. */
        pthread_cond_signal(&pool->result);
    }
    pthread_mutex_unlock(&pool->mutex);
    return NULL;
}

/* Only the main thread writes or reuses slots. A slow pipe never holds
   the queue mutex, so the workers can finish outstanding paragraphs. */
static int write_next(Pool *pool) {
    Slot *slot = &pool->slots[pool->written % pool->capacity];
    pthread_mutex_lock(&pool->mutex);
    while (!slot->ready)
        pthread_cond_wait(&pool->result, &pool->mutex);
    pthread_mutex_unlock(&pool->mutex);
    if (slot->error) {
        errno = slot->error;
        return -1;
    }
    if (fwrite(slot->output, 1, slot->length, stdout) != slot->length) return -1;
    free(slot->output);
    *slot = (Slot){0};
    ++pool->written;
    return 0;
}

static int submit(Pool *pool, Task task, char *bytes) {
    if (pool->submitted - pool->written == pool->capacity && write_next(pool) != 0) {
        free(bytes);
        return -1;
    }
    pthread_mutex_lock(&pool->mutex);
    Slot *slot = &pool->slots[pool->submitted % pool->capacity];
    slot->task = task;
    slot->input = bytes;
    ++pool->submitted;
    pthread_cond_signal(&pool->work);
    pthread_mutex_unlock(&pool->mutex);
    return 0;
}

/* Part 1 supplies byte ranges after scanning the entire stream. Preserve
   pipes in a temporary file so their ranges can be read a second time. */
static int dispatch(FILE *input, Pool *pool) {
    FILE *spool = NULL;
    TaskList tasks = {0};
    fpos_t start;
    int error = 0;
    if (fgetpos(input, &start) != 0) {
        spool = tmpfile();
        if (!spool) return errno;
        char block[32768];
        size_t n;
        while ((n = fread(block, 1, sizeof(block), input)) != 0) {
            if (fwrite(block, 1, n, spool) != n) {
                error = errno;
                goto done;
            }
        }
        if (ferror(input) || fseek(spool, 0, SEEK_SET) != 0 ||
            fgetpos(spool, &start) != 0) {
            error = errno;
            goto done;
        }
        input = spool;
    }
    if (parse_file(input, &tasks) != 0 || fsetpos(input, &start) != 0) {
        error = errno;
        goto done;
    }
    for (size_t i = 0; i < tasks.count; ++i) {
        Task task = tasks.items[i];
        size_t length = (size_t)(task.end - task.start);
        char *bytes = malloc(length);
        if (!bytes) {
            error = ENOMEM;
            break;
        }
        if (fread(bytes, 1, length, input) != length) {
            error = ferror(input) ? errno : EIO;
            free(bytes);
            break;
        }
        if (submit(pool, task, bytes) != 0) {
            error = errno;
            break;
        }
    }
done:
    free_tasks(&tasks);
    if (spool) fclose(spool);
    return error;
}

static int run(FILE *input, size_t count, int width) {
    Pool pool = {
        .mutex = PTHREAD_MUTEX_INITIALIZER,
        .work = PTHREAD_COND_INITIALIZER,
        .result = PTHREAD_COND_INITIALIZER,
        .width = width,
        .capacity = count * 2
    };
    size_t started = 0;
    pthread_t *threads = calloc(count, sizeof(*threads));
    pool.slots = calloc(pool.capacity, sizeof(*pool.slots));
    int error = 0;
    if (!threads || !pool.slots) {
        error = ENOMEM;
        goto done;
    }
    for (; started < count; ++started) {
        error = pthread_create(&threads[started], NULL, worker, &pool);
        if (error) goto done;
    }
    error = dispatch(input, &pool);
    if (error) goto done;
    while (pool.written < pool.submitted) {
        if (write_next(&pool) != 0) {
            error = errno;
            goto done;
        }
    }
    if (fflush(stdout) == EOF) error = errno;
done:
    pthread_mutex_lock(&pool.mutex);
    pool.stopping = true;
    pthread_cond_broadcast(&pool.work);
    pthread_mutex_unlock(&pool.mutex);
    for (size_t i = 0; i < started; ++i) pthread_join(threads[i], NULL);
    for (size_t i = pool.written; i < pool.submitted; ++i) {
        Slot *slot = &pool.slots[i % pool.capacity];
        free(slot->input);
        free(slot->output);
    }
    free(pool.slots);
    free(threads);
    pthread_cond_destroy(&pool.result);
    pthread_cond_destroy(&pool.work);
    pthread_mutex_destroy(&pool.mutex);
    return error;
}

static void usage(FILE *stream) {
    fprintf(stream, "Usage: parallel_fmt [-j THREADS] [-w WIDTH] [FILE|-]\n"
            "Default: 4 worker threads, width 75, standard input.\n");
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
    while ((option = getopt(argc, argv, "j:w:h")) != -1) {
        switch (option) {
        case 'j': threads = number(optarg, 1, INT_MAX); break;
        case 'w': width = number(optarg, 0, FMT_MAX_WIDTH); break;
        case 'h': usage(stdout); return 0;
        default: usage(stderr); return 2;
        }
        if (threads < 1 || width < 0) {
            fprintf(stderr, "Invalid -%c value: %s\n", option, optarg);
            return 2;
        }
    }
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
    int error = run(input, threads, width);
    if (input != stdin && fclose(input) == EOF && !error) error = errno;
    if (error) fprintf(stderr, "parallel_fmt: %s\n", strerror(error));
    return error ? 1 : 0;
}
