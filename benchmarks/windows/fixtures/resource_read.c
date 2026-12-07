#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void report_open(const char *path) {
    errno = 0;
    int fd = open(path, O_RDONLY);
    printf("open=%d errno=%d\n", fd != -1, errno);
    if (fd != -1) {
        close(fd);
    }
}

static int report_file(const char *path) {
    struct stat named, opened;
    int fd = open(path, O_RDONLY);
    if (fd == -1 || stat(path, &named) == -1 || fstat(fd, &opened) == -1) {
        return 1;
    }
    printf("regular=%d size=%lld named_size=%lld\n",
           S_ISREG(opened.st_mode) != 0, (long long)opened.st_size, (long long)named.st_size);

    char bytes[64];
    ssize_t count = read(fd, bytes, 2);
    if (count < 0) {
        return 1;
    }
    printf("prefix=%.*s count=%ld offset=%lld\n",
           (int)count, bytes, (long)count, (long long)lseek(fd, 0, SEEK_CUR));
    count = read(fd, bytes, 0);
    printf("empty=%ld offset=%lld\n", (long)count, (long long)lseek(fd, 0, SEEK_CUR));
    off_t offset = lseek(fd, 1, SEEK_SET);
    count = read(fd, bytes, sizeof(bytes));
    if (count < 0) {
        return 1;
    }
    printf("seek=%lld tail=%.*s count=%ld offset=%lld\n",
           (long long)offset, (int)count, bytes, (long)count, (long long)lseek(fd, 0, SEEK_CUR));
    printf("eof=%ld\n", (long)read(fd, bytes, sizeof(bytes)));
    printf("close=%d\n", close(fd));
    errno = 0;
    count = read(fd, bytes, 1);
    printf("closed_read=%ld errno=%d\n", (long)count, errno);
    return 0;
}

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "streams") == 0) {
        if (write(STDOUT_FILENO, "stdout one\n", 11) != 11 ||
            write(STDERR_FILENO, "stderr one\n", 11) != 11 ||
            write(STDOUT_FILENO, "stdout two\n", 11) != 11) {
            return 1;
        }
        return 0;
    }
    if (argc != 3) {
        return 2;
    }
    if (strcmp(argv[1], "read") == 0) {
        return report_file(argv[2]);
    }
    if (strcmp(argv[1], "open-result") == 0) {
        report_open(argv[2]);
        return 0;
    }
    return 2;
}
