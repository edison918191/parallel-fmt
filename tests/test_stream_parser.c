#include "parser.h"
#include <assert.h>
#include <string.h>
#include <stdlib.h>

static void check(const char *data, size_t size) {
    FILE *f = tmpfile(); assert(f);
    assert(fwrite(data, 1, size, f) == size); rewind(f);
    TaskList eager = {0}; assert(!parse_file(f, &eager)); rewind(f);
    ParserStream stream; parser_stream_init(&stream, f);
    ByteBuffer b = {0}; Task task; size_t i = 0; int state;
    for (;;) {
        b.length = 0;
        state = parser_stream_next(&stream, &task, &b);
        if (!state) break;
        assert(state == 1 && i < eager.count);
        Task expected = eager.items[i++];
        assert(task.id == expected.id && task.start == expected.start && task.end == expected.end);
        assert(task.tabs_before == expected.tabs_before && task.tabs_in_lookahead == expected.tabs_in_lookahead);
        assert(b.length == (size_t)(task.end - task.start));
        assert(!memcmp(b.data, data + task.start, b.length));
    }
    assert(i == eager.count);
    assert(parser_stream_next(&stream, &task, &b) == 0);
    free(b.data); parser_stream_destroy(&stream); free_tasks(&eager); fclose(f);
}
int main(void) {
    const char *fixtures[] = {"", "\n\n \n", "word\tone\n\n        Next words", "        first\n\t\tsecond\n", "        first\n\n\t\tsecond\n", "first\r\n  \tsecond\n", "\r\tfirst\n\t\tnext"};
    for (size_t i = 0; i < sizeof(fixtures)/sizeof(*fixtures); ++i) check(fixtures[i], strlen(fixtures[i]));
    char *large = malloc(1024*1024); assert(large);
    memset(large, 'a', 1024*1024);
    for (size_t n = 32760; n < 32780; ++n) {
        large[n] = '\n'; large[n+1] = '\t'; large[n+2] = '\n';
        check(large, 100000);
        memset(large+n, 'a', 3);
    }
    memset(large, ' ', 100000); large[100000] = '\t'; large[100001] = 'x';
    check(large, 100002);
    unsigned rng = 741;
    const char alphabet[] = "abc def\t \n\r\0";
    for (size_t k = 0; k < 1000; ++k) {
        size_t n = 1+k*7;
        for (size_t i = 0; i < n; ++i) { rng = rng*1664525u+1013904223u; large[i] = alphabet[(rng>>16)%(sizeof(alphabet)-1)]; }
        check(large, n);
    }
    free(large); puts("stream parser: 1028 exact range/context/byte comparisons PASS");
}
