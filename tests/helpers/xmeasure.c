/* Test-only small measurement parent; wait4, never Python's inherited high-water mark. */
#define _DEFAULT_SOURCE
#define _DARWIN_C_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

static int cap(void) {
    struct rlimit as = {256UL*1024*1024, 256UL*1024*1024}, core = {0, 0};
    return setrlimit(RLIMIT_AS, &as) == 0 && setrlimit(RLIMIT_CORE, &core) == 0;
}
static int stream(const char *path, int dst, int output) {
    int fd = open(path, output ? O_WRONLY|O_CREAT|O_TRUNC : O_RDONLY, 0600);
    if (fd < 0) return 0;
    if (dup2(fd, dst) < 0) { close(fd); return 0; }
    return close(fd) == 0;
}
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--cap-control")) {
        if (!cap()) return 77;
        void *p = malloc(512UL*1024*1024);
        if (p) { free(p); fputs("CAP unsupported\n", stderr); return 77; }
        puts("CAP verified bytes=268435456");
        return 0;
    }
    if (argc < 5) return 64;
    pid_t pid = fork();
    if (pid < 0) return 70;
    if (pid == 0) {
#ifdef __APPLE__
        /* macOS uses the existing time parent with a finite, half-size input.
         * RLIMIT_AS is not enforced there; never claim this branch is a cap. */
        struct rlimit core = {0, 0};
        if (setrlimit(RLIMIT_CORE, &core) != 0) _exit(77);
#else
        if (!cap()) _exit(77);
#endif
        if (!stream(argv[1], 0, 0) || !stream(argv[2], 1, 1) || !stream(argv[3], 2, 1)) _exit(77);
        execvp(argv[4], argv+4);
        _exit(errno == ENOENT ? 127 : 126);
    }
    int status;
    struct rusage r;
    if (wait4(pid, &status, 0, &r) != pid) return 71;
    int code = WIFEXITED(status) ? WEXITSTATUS(status) : -WTERMSIG(status);
    unsigned long long rss = (unsigned long long)r.ru_maxrss;
#ifndef __APPLE__
    rss *= 1024;
#endif
    printf("{\"status\":%d,\"rss\":%llu,\"user\":%.6f,\"system\":%.6f,\"minor\":%ld,\"major\":%ld}\n",
        code, rss, r.ru_utime.tv_sec + r.ru_utime.tv_usec/1e6,
        r.ru_stime.tv_sec + r.ru_stime.tv_usec/1e6, r.ru_minflt, r.ru_majflt);
    return 0;
}
