#include "writer.h"
#include <assert.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>

static Batch batch(const char *text) {
    Batch b = { .count = 1, .jobs = calloc(1, sizeof(Job)) };
    assert(b.jobs);
    b.jobs[0].output = strdup(text);
    b.jobs[0].length = strlen(text);
    assert(b.jobs[0].output);
    return b;
}

static void *cancelled_claim(void *context) {
    return scheduler_claim_for(context, 3, NULL);
}

static void static_order(void) {
    Scheduler s;
    assert(!scheduler_init(&s, 3));
    assert(scheduler_configure(&s, SCHED_STATIC, 0) == EINVAL);
    assert(!scheduler_configure(&s, SCHED_STATIC, 3));
    FILE *out = tmpfile();
    assert(out);
    for (size_t i = 0; i < 3; ++i) {
        char text[2] = { (char)('0' + i), 0 };
        Batch b = batch(text);
        assert(!scheduler_submit(&s, &b));
    }
    assert(scheduler_configure(&s, SCHED_DYNAMIC, 3) == EBUSY);
    Batch *third = scheduler_claim_for(&s, 2, NULL);
    assert(third->sequence == 2 && s.claimed == 1);
    scheduler_complete(&s, third, 0);
    Batch *first = scheduler_claim_for(&s, 0, NULL);
    assert(first->sequence == 0 && s.claimed == 2);
    Batch *second = scheduler_claim_for(&s, 1, NULL);
    assert(second->sequence == 1 && s.claimed == 3);
    scheduler_complete(&s, first, 0);
    scheduler_complete(&s, second, 0);
    assert(!writer_next(&s, out));
    Batch fourth = batch("3");
    assert(!scheduler_submit(&s, &fourth));
    Batch *fourth_slot = scheduler_claim_for(&s, 0, NULL);
    assert(fourth_slot->sequence == 3);
    scheduler_complete(&s, fourth_slot, 0);
    assert(!writer_drain(&s, out));
    for (size_t sequence = 4; sequence < 100; ++sequence) {
        Batch b = batch("x");
        assert(!scheduler_submit(&s, &b));
        Batch *slot = scheduler_claim_for(&s, sequence % 3, NULL);
        assert(slot->sequence == sequence);
        scheduler_complete(&s, slot, 0);
        assert(!writer_next(&s, out));
    }
    assert(s.submitted == 100 && s.claimed == 100 && s.written == 100);
    rewind(out);
    char bytes[100];
    assert(fread(bytes, 1, sizeof(bytes), out) == 100);
    assert(!memcmp(bytes, "0123", 4));
    for (size_t i = 4; i < 100; ++i) assert(bytes[i] == 'x');
    scheduler_stop(&s);
    Batch b = batch("cancelled");
    assert(scheduler_submit(&s, &b) == ECANCELED && b.jobs);
    batch_destroy(&b);
    scheduler_destroy(&s);
    fclose(out);

    /* Q < workers and stop/cancel must release an owner waiting for work. */
    assert(!scheduler_init(&s, 1));
    assert(!scheduler_configure(&s, SCHED_STATIC, 4));
    pthread_t waiter;
    assert(!pthread_create(&waiter, NULL, cancelled_claim, &s));
    scheduler_stop(&s);
    void *result = (void *)1;
    assert(!pthread_join(waiter, &result) && result == NULL);
    scheduler_destroy(&s);
    puts("static cyclic: ordered claim, 100 generations, Q<workers, stop/cancel PASS");
}

int main(void) {
    Scheduler s;
    assert(!scheduler_init(&s, 2));
    FILE *out = tmpfile();
    assert(out);
    Batch first = batch("first"), second = batch("second"), third = batch("third");
    assert(!scheduler_submit(&s, &first) && !first.jobs);
    assert(!scheduler_submit(&s, &second) && !second.jobs);
    assert(scheduler_full(&s));
    assert(scheduler_submit(&s, &third) == EAGAIN && third.jobs);
    Batch *a = scheduler_claim(&s), *b = scheduler_claim(&s);
    assert(a != b);
    scheduler_complete(&s, b, 0); /* Later batch finishes first. */
    scheduler_complete(&s, a, 0);
    assert(!writer_next(&s, out));
    assert(!scheduler_submit(&s, &third)); /* Wrap into the retired first slot. */
    Batch *c = scheduler_claim(&s);
    scheduler_complete(&s, c, 0);
    assert(!writer_drain(&s, out));
    rewind(out);
    char bytes[32] = {0};
    assert(fread(bytes, 1, sizeof(bytes), out) == 16);
    assert(!strcmp(bytes, "firstsecondthird"));
    scheduler_stop(&s);
    assert(!scheduler_claim(&s));
    assert(!scheduler_wait_next(&s));
    scheduler_destroy(&s);
    fclose(out);
    static_order();
    puts("ordered pipeline: 14 contract checks PASS");
    return 0;
}
