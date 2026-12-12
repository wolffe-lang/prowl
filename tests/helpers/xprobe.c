/* Test-only argv witness. Own code; no xargs implementation or source borrowed.
 * XARGV1\0\0, invocation index and argc (big endian u32), then (u32 length, bytes)
 * for every argument including argv[0]. Sequential only: parallel logging is not
 * supported by this protocol. The process records before its selected action.
 */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <sys/resource.h>

static const unsigned char magic[8] = {'X','A','R','G','V','1',0,0};
static int read32(FILE *f, uint32_t *n) {
    unsigned char b[4];
    if (fread(b, 1, 4, f) != 4) return 0;
    *n = ((uint32_t)b[0]<<24) | ((uint32_t)b[1]<<16) | ((uint32_t)b[2]<<8) | b[3];
    return 1;
}
static int put32(FILE *f, uint32_t n) {
    unsigned char b[4] = {(unsigned char)(n>>24), (unsigned char)(n>>16),
                          (unsigned char)(n>>8), (unsigned char)n};
    return fwrite(b, 1, 4, f) == 4;
}
static int record(int argc, char **argv) {
    const char *name = getenv("XARGS_LOG");
    if (!name) return 0;
    FILE *f = fopen(name, "a+b");
    if (!f || fseek(f, 0, SEEK_SET)) { if (f) fclose(f); return 0; }
    uint32_t index = 0;
    unsigned char header[8];
    size_t got;
    while ((got = fread(header, 1, 8, f)) != 0) {
        uint32_t old_index, count, len;
        if (got != 8 || memcmp(header, magic, 8) || !read32(f, &old_index) ||
            old_index != index || !read32(f, &count) || count == 0 || count > 131072) goto bad;
        for (uint32_t i = 0; i < count; ++i) {
            if (!read32(f, &len) || len > 16*1024*1024) goto bad;
            for (uint32_t j = 0; j < len; ++j) if (fgetc(f) == EOF) goto bad;
        }
        ++index;
    }
    if (ferror(f) || fseek(f, 0, SEEK_END)) goto bad;
    if (fwrite(magic, 1, 8, f) != 8 || !put32(f, index) || !put32(f, (uint32_t)argc)) goto bad;
    for (int i = 0; i < argc; ++i) {
        size_t len = strlen(argv[i]);
        if (len > UINT32_MAX || !put32(f, (uint32_t)len) || fwrite(argv[i], 1, len, f) != len) goto bad;
    }
    return fclose(f) == 0;
bad:
    fclose(f);
    return 0;
}
int main(int argc, char **argv) {
    if (!record(argc, argv)) return 120;
    if (argc < 2 || strcmp(argv[1], "ok") == 0) return 0;
    if (strcmp(argv[1], "stdio") == 0) {
        if (fputs("helper-stdout\n", stdout) == EOF || fputs("helper-stderr\n", stderr) == EOF) return 121;
        return 0;
    }
    if (strcmp(argv[1], "stdin") == 0) {
        int ch = getchar();
        if (ch != EOF || ferror(stdin)) return 122;
        return puts("stdin=eof") == EOF ? 121 : 0;
    }
    if (strcmp(argv[1], "signal") == 0) {
        struct rlimit limit = {0, 0};
        sigset_t unblocked;
        if (setrlimit(RLIMIT_CORE, &limit) != 0 || signal(SIGTERM, SIG_DFL) == SIG_ERR ||
            sigemptyset(&unblocked) != 0 || sigaddset(&unblocked, SIGTERM) != 0 ||
            sigprocmask(SIG_UNBLOCK, &unblocked, NULL) != 0) return 123;
        if (raise(SIGTERM) != 0) return 123;
        return 124;
    }
    if (strncmp(argv[1], "exit=", 5) == 0) {
        char *end;
        long n = strtol(argv[1] + 5, &end, 10);
        if (*end || end == argv[1] + 5 || n < 0 || n > 255) return 125;
        return (int)n;
    }
    return 126;
}
