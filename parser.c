#include "parser.h"
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <stdint.h>

#define TAB_WIDTH 8

static int add_task(TaskList *tasks, off_t start, off_t end, bool tabs_before) {
    if (start >= end) return 0;
    if (tasks->count == tasks->capacity) {
        size_t next = tasks->capacity ? tasks->capacity * 2 : 8;
        Task *tmp = realloc(tasks->items, next * sizeof(*tmp));
        if (!tmp) return -1;
        tasks->items = tmp;
        tasks->capacity = next;
    }
    tasks->items[tasks->count] = (Task){
        .id = tasks->count,
        .start = start,
        .end = end,
        .tabs_before = tabs_before
    };
    tasks->count++;
    return 0;
}

void free_tasks(TaskList *tasks) {
    free(tasks->items);
    *tasks = (TaskList){0};
}

/* Candidate boundaries for the default GNU fmt mode only.
   Return visual indentation (TAB stop width 8). */
static size_t line_indent(const char *line, ssize_t length, int *is_blank) {
    size_t column = 0;
    *is_blank = 1;
    for (ssize_t i = 0; i < length; ++i) {
        if (line[i] == ' ') {
            ++column;
        } else if (line[i] == '\t') {
            column += TAB_WIDTH - (column % TAB_WIDTH);
        } else if (line[i] == '\r' || line[i] == '\n') {
            /* Whitespace-only lines are considered blank. */
        } else {
            *is_blank = 0;
            break;
        }
    }
    return column;
}

int parse_file(FILE *file, TaskList *tasks) {
    char *line = NULL;
    size_t capacity = 0;
    ssize_t nread;
    off_t pos = 0, start = 0;
    int have_text = 0;
    int saw_blank = 0;
    size_t previous_indent = 0;
    bool tabs_before = false;
    bool tabs_in_current_task = false;

    while ((nread = getline(&line, &capacity, file)) != -1) {
        int blank;
        size_t indent = line_indent(line, nread, &blank);
        if (blank) {
            saw_blank = 1;
        } else {
            /* At a candidate boundary, finalize the previous task.
               The current line belongs to the NEW task, so inspect its
               TABs only AFTER closing the previous task. */
            if (have_text && (saw_blank || indent != previous_indent)) {
                if (add_task(tasks, start, pos, tabs_before) != 0) goto error;
                if (!saw_blank) {
                    /* Only the leading space/TAB prefix is consumed by GNU's
                       get_indent lookahead, not tabs inside the next line. */
                    for (ssize_t i = 0; i < nread &&
                         (line[i] == ' ' || line[i] == '\t'); ++i)
                        if (line[i] == '\t')
                            tasks->items[tasks->count - 1].tabs_in_lookahead = true;
                }
                tabs_before = tabs_before || tabs_in_current_task;
                tabs_in_current_task = false;
                start = pos;
            }
            have_text = 1;
            saw_blank = 0;
            previous_indent = indent;
        }
        /* getline gives a byte count; memchr also works with embedded NUL. */
        if (!tabs_before && !tabs_in_current_task && memchr(line, '\t', (size_t)nread) != NULL)
            tabs_in_current_task = true;
        pos += nread;
    }
    if (ferror(file) || add_task(tasks, start, pos, tabs_before) != 0)
        goto error;
    free(line);
    return 0;
error:
    free(line);
    free_tasks(tasks);
    return -1;
}

void parser_stream_init(ParserStream *s, FILE *input) {
    *s = (ParserStream){ .input = input };
}
void parser_stream_destroy(ParserStream *s) {
    free(s->prefix.data);
    *s = (ParserStream){0};
}
static int stream_fill(ParserStream *s) {
    if (s->cursor < s->available) return 1;
    if (s->eof) return 0;
    errno = 0;
    s->available = fread(s->block, 1, sizeof(s->block), s->input);
    s->cursor = 0;
    if (!s->available) {
        if (ferror(s->input) || errno) { if (!errno) errno = EIO; return -1; }
        s->eof = true;
        return 0;
    }
    return 1;
}
/* Read only enough of the following line to establish its boundary. */
static int stream_prefix(ParserStream *s) {
    s->prefix.length = 0;
    s->indent = 0; s->blank = true; s->prefix_tabs = false;
    int initial = stream_fill(s);
    if (initial <= 0) return initial;
    unsigned char first = s->block[s->cursor];
    if (first != ' ' && first != '\t' && first != '\r') {
        /* Common unindented text / empty line: retain the constant-size copy. */
        if (buffer_append(&s->prefix, &first, 1)) return -1;
        ++s->cursor; s->blank = first == '\n'; s->pending = true;
        return 1;
    }
    bool leading = true;
    for (;;) {
        int state = stream_fill(s);
        if (state < 0) return -1;
        if (!state) { s->pending = s->prefix.length != 0; return s->pending; }
        size_t begin = s->cursor;
        bool finish = false;
        while (s->cursor < s->available) {
            unsigned char c = s->block[s->cursor++];
            if (c == ' ') {
                if (s->indent == SIZE_MAX) { errno = EOVERFLOW; return -1; }
                ++s->indent;
            } else if (c == '\t') {
                if (leading) s->prefix_tabs = true;
                if (s->indent > SIZE_MAX - TAB_WIDTH) { errno = EOVERFLOW; return -1; }
                s->indent += TAB_WIDTH - s->indent % TAB_WIDTH;
            } else if (c == '\r') leading = false;
            else if (c == '\n') { finish = true; break; }
            else { s->blank = false; finish = true; break; }
        }
        if (buffer_append(&s->prefix, s->block + begin, s->cursor - begin)) return -1;
        if (finish) { s->pending = true; return 1; }
    }
}

static int stream_append(ParserStream *s, ByteBuffer *bytes, const void *data, size_t n) {
    uintmax_t off_max = ((uintmax_t)1 << (sizeof(off_t) * CHAR_BIT - 1)) - 1;
    if ((uintmax_t)n > off_max - (uintmax_t)s->offset) { errno = EOVERFLOW; return -1; }
    if (buffer_append(bytes, data, n)) return -1;
    if (!s->history && n && memchr(data, '\t', n)) s->history = true;
    s->offset += (off_t)n;
    return 0;
}
int parser_stream_next(ParserStream *s, Task *task, ByteBuffer *bytes) {
    off_t start = s->offset;
    bool before = s->history, have_text = false, saw_blank = false;
    size_t previous_indent = 0;
    bool lookahead = false;
    for (;;) {
        if (!s->pending) {
            int state = stream_prefix(s);
            if (state < 0) return -1;
            if (!state) break;
        }
        if (!s->blank && have_text && (saw_blank || s->indent != previous_indent)) {
            lookahead = !saw_blank && s->prefix_tabs;
            break;
        }
        if (s->blank) saw_blank = true;
        else { have_text = true; saw_blank = false; previous_indent = s->indent; }
        if (!bytes->length && s->prefix.length > 65536) {
            /* A huge indentation/blank prefix already owns the complete bytes:
               move it rather than retaining a duplicate allocation. */
            uintmax_t off_max = ((uintmax_t)1 << (sizeof(off_t) * CHAR_BIT - 1)) - 1;
            if ((uintmax_t)s->prefix.length > off_max - (uintmax_t)s->offset) { errno = EOVERFLOW; return -1; }
            if (!s->history && memchr(s->prefix.data, '\t', s->prefix.length)) s->history = true;
            s->offset += (off_t)s->prefix.length;
            free(bytes->data); *bytes = s->prefix; s->prefix = (ByteBuffer){0};
        } else if (stream_append(s, bytes, s->prefix.data, s->prefix.length)) return -1;
        if (!s->blank) {
            /* The remainder is copied directly from the read block, without
               retaining a whole getline buffer for very long input lines. */
            for (;;) {
                int state = stream_fill(s);
                if (state < 0) return -1;
                if (!state) break;
                unsigned char *data = s->block + s->cursor;
                size_t n = s->available - s->cursor;
                unsigned char *end = memchr(data, '\n', n);
                if (end) n = (size_t)(end - data) + 1;
                if (stream_append(s, bytes, data, n)) return -1;
                s->cursor += n;
                if (end) break;
            }
        }
        s->pending = false;
    }
    if (s->offset == start) return 0;
    if (s->next_id == SIZE_MAX) { errno = EOVERFLOW; return -1; }
    *task = (Task){ .id = s->next_id++, .start = start, .end = s->offset,
                    .tabs_before = before, .tabs_in_lookahead = lookahead };
    return 1;
}
