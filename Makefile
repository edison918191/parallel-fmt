CC ?= cc
CPPFLAGS ?= -D_POSIX_C_SOURCE=200809L
CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Wpedantic
THREAD_FLAGS ?= -pthread

all: inspect_paragraphs parallel_fmt

inspect_paragraphs: inspect_paragraphs.c parser.c parser.h buffer.h
	$(CC) $(CPPFLAGS) $(CFLAGS) inspect_paragraphs.c parser.c $(LDFLAGS) $(LDLIBS) -o $@

parallel_fmt: parallel_fmt.c scheduler.c scheduler.h writer.c writer.h metrics.c metrics.h parser.c parser.h formatter.c formatter.h buffer.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(THREAD_FLAGS) parallel_fmt.c scheduler.c writer.c metrics.c parser.c formatter.c $(LDFLAGS) $(LDLIBS) -o $@

clean:
	rm -f inspect_paragraphs parallel_fmt parallel_fmt_fast tests/test_batch_selector tests/test_pipeline tests/test_stream_parser

.PHONY: all clean test

tests/test_batch_selector: tests/test_batch_selector.c scheduler.c scheduler.h parser.h metrics.h buffer.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(THREAD_FLAGS) -I. tests/test_batch_selector.c scheduler.c $(LDFLAGS) $(LDLIBS) -o $@

test: all tests/test_batch_selector tests/test_pipeline tests/test_stream_parser
	timeout 300s python3 tests/test_parser_context.py
	timeout 300s python3 tests/test_part1_regression.py
	timeout 60s ./tests/test_batch_selector
	timeout 60s ./tests/test_pipeline
	timeout 60s ./tests/test_stream_parser
	timeout 60s python3 tests/test_stream_pipeline.py
	timeout 300s python3 tests/test_batching.py
	timeout 300s python3 tests/test_gnu_compat.py
	timeout 300s python3 tests/test_tab_state.py

tests/test_pipeline: tests/test_pipeline.c scheduler.c scheduler.h writer.c writer.h metrics.h parser.h buffer.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(THREAD_FLAGS) -I. tests/test_pipeline.c scheduler.c writer.c $(LDFLAGS) $(LDLIBS) -o $@

.PHONY: test-faults
test-faults:
	timeout 300s python3 tests/test_faults.py

tests/test_stream_parser: tests/test_stream_parser.c parser.c parser.h buffer.h
	$(CC) $(CPPFLAGS) $(CFLAGS) -I. tests/test_stream_parser.c parser.c $(LDFLAGS) $(LDLIBS) -o $@

# Portable compiler optimization profile; no architecture-specific/fast-math flags.
PERF_CFLAGS ?= $(CFLAGS) -O3
.PHONY: performance
performance: parallel_fmt_fast
parallel_fmt_fast: parallel_fmt.c scheduler.c scheduler.h writer.c writer.h metrics.c metrics.h parser.c parser.h formatter.c formatter.h buffer.h
	$(CC) $(CPPFLAGS) $(PERF_CFLAGS) $(THREAD_FLAGS) parallel_fmt.c scheduler.c writer.c metrics.c parser.c formatter.c $(LDFLAGS) $(LDLIBS) -o $@
