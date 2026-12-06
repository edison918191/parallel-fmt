#ifndef BYTE_BUFFER_H
#define BYTE_BUFFER_H
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifndef FMT_CACHE_LIMIT
#define FMT_CACHE_LIMIT 16384
#endif

typedef struct { char *data; size_t length, capacity; } ByteBuffer;
/* Additional bytes, with checked growth; failure leaves the buffer owned. */
static inline int buffer_reserve(ByteBuffer *b, size_t extra) {
    if (extra > SIZE_MAX - b->length) { errno = EOVERFLOW; return -1; }
    size_t need = b->length + extra;
    if (need <= b->capacity) return 0;
    size_t cap = b->capacity ? b->capacity : 256;
    while (cap < need) {
        if (cap > SIZE_MAX / 2) { cap = need; break; }
        cap *= 2;
    }
    char *data = realloc(b->data, cap);
    if (!data) return -1;
    b->data = data; b->capacity = cap;
    return 0;
}
static inline int buffer_append(ByteBuffer *b, const void *data, size_t n) {
    if (!n) return 0;
    if (buffer_reserve(b, n)) return -1;
    memcpy(b->data + b->length, data, n); b->length += n;
    return 0;
}
#endif
