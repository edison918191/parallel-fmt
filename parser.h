#ifndef PARSER_H
#define PARSER_H

#include "buffer.h"
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <sys/types.h>

typedef struct {
    size_t id;
    off_t start;
    off_t end;
    /* Whether earlier input bytes contain a TAB character.
       This is a raw-input snapshot, not a full GNU fmt state snapshot. */
    bool tabs_before;
    /* GNU reads the next line's indentation before emitting this paragraph. */
    bool tabs_in_lookahead;
} Task;

typedef struct {
    Task *items;
    size_t count;
    size_t capacity;
} TaskList;

/* Incremental parser: only a pending indentation prefix and one read block.
   Returned bytes append to caller storage; metadata matches parse_file(). */
typedef struct {
    FILE *input;
    unsigned char block[32768];
    size_t cursor, available, next_id, indent;
    off_t offset;
    ByteBuffer prefix;
    bool eof, pending, blank, prefix_tabs, history;
} ParserStream;
void parser_stream_init(ParserStream *stream, FILE *input);
void parser_stream_destroy(ParserStream *stream);
/* 1=one task, 0=EOF, -1=error (errno); caller retains buffer on all paths. */
int parser_stream_next(ParserStream *stream, Task *task, ByteBuffer *bytes);

int parse_file(FILE *file, TaskList *tasks);
void free_tasks(TaskList *tasks);

#endif
