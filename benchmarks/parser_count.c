#include "parser.h"
#include <errno.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    if (argc != 2) return 2;
    FILE *f = fopen(argv[1], "rb");
    if (!f) return 1;
    TaskList tasks = {0};
    int error = parse_file(f, &tasks);
    if (!error) printf("{\"tasks\":%zu,\"last_end\":%lld}\n", tasks.count,
                       tasks.count ? (long long)tasks.items[tasks.count-1].end : 0LL);
    free_tasks(&tasks);
    if (fclose(f)) error = 1;
    return error ? 1 : 0;
}
