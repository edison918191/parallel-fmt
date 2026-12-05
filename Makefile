CC ?= cc
CPPFLAGS ?= -D_POSIX_C_SOURCE=200809L
CFLAGS ?= -std=c11 -O2 -Wall -Wextra -Wpedantic
THREAD_FLAGS ?= -pthread

all: inspect_paragraphs parallel_fmt

inspect_paragraphs: inspect_paragraphs.c parser.c parser.h
	$(CC) $(CPPFLAGS) $(CFLAGS) inspect_paragraphs.c parser.c $(LDFLAGS) $(LDLIBS) -o $@

parallel_fmt: parallel_fmt.c scheduler.c scheduler.h writer.c writer.h metrics.c metrics.h parser.c parser.h formatter.c formatter.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(THREAD_FLAGS) parallel_fmt.c scheduler.c writer.c metrics.c parser.c formatter.c $(LDFLAGS) $(LDLIBS) -o $@

clean:
	rm -f inspect_paragraphs parallel_fmt tests/test_batch_selector tests/test_pipeline

.PHONY: all clean test

tests/test_batch_selector: tests/test_batch_selector.c scheduler.c scheduler.h parser.h metrics.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(THREAD_FLAGS) -I. tests/test_batch_selector.c scheduler.c $(LDFLAGS) $(LDLIBS) -o $@

test: all tests/test_batch_selector tests/test_pipeline
	timeout 300s python3 tests/test_parser_context.py
	timeout 300s python3 tests/test_part1_regression.py
	timeout 60s ./tests/test_batch_selector
	timeout 60s ./tests/test_pipeline
	timeout 300s python3 tests/test_batching.py
	timeout 300s python3 tests/test_gnu_compat.py
	timeout 300s python3 tests/test_tab_state.py

tests/test_pipeline: tests/test_pipeline.c scheduler.c scheduler.h writer.c writer.h metrics.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(THREAD_FLAGS) -I. tests/test_pipeline.c scheduler.c writer.c $(LDFLAGS) $(LDLIBS) -o $@

.PHONY: test-faults
test-faults:
	timeout 300s python3 tests/test_faults.py
