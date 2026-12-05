#ifndef FORMATTER_H
#define FORMATTER_H

#include "parser.h"

#define FMT_MAX_WIDTH 2500

/* Return a malloc-owned, length-delimited result on success. */
int format_task(const Task *task, const char *bytes, int width,
                char **output, size_t *length);

#endif
