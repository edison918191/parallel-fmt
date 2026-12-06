#ifndef FORMATTER_H
#define FORMATTER_H

#include "parser.h"
#include "buffer.h"

#define FMT_MAX_WIDTH 2500

/* Append one independently initialized task; caller owns and retains the buffer. */
int format_task_into(const Task *task, const char *bytes, int width, ByteBuffer *output);

/* Return a malloc-owned, length-delimited result on success. */
int format_task(const Task *task, const char *bytes, int width,
                char **output, size_t *length);

#endif
