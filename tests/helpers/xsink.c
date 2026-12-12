/* Test-only constant-size sink. Own code; no production implementation. */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>

struct counts { uint64_t calls, args, bytes, hash; };
static uint64_t hash_arg(uint64_t hash, const unsigned char *s) {
    size_t n = strlen((const char *)s);
    /* Length framing matches the semantic framing, not concatenated strings. */
    for (int i = 3; i >= 0; --i) { hash ^= (n >> (8*i)) & 255; hash *= UINT64_C(1099511628211); }
    while (*s) { hash ^= *s++; hash *= UINT64_C(1099511628211); }
    return hash;
}
int main(int argc, char **argv) {
    const char *path = getenv("XARGS_COUNTS");
    if (!path || argc < 2 || strcmp(argv[1], "sink")) return 120;
    struct counts c = {0, 0, 0, UINT64_C(14695981039346656037)};
    FILE *f = fopen(path, "rb");
    if (f) { if (fread(&c, sizeof c, 1, f) != 1 || fgetc(f) != EOF || fclose(f)) return 121; }
    ++c.calls;
    for (int i = 2; i < argc; ++i) { ++c.args; c.bytes += strlen(argv[i]); c.hash = hash_arg(c.hash, (const unsigned char *)argv[i]); }
    f = fopen(path, "wb");
    if (!f) return 122;
    if (fwrite(&c, sizeof c, 1, f) != 1 || fclose(f)) return 122;
    return 0;
}
