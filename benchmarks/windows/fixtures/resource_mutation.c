#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void report_result(const char *operation, int result) {
    int error = errno;
    printf("%s=%d errno=%d\n", operation, result, error);
}

static int report_bytes(const char *path) {
    int fd = open(path, O_RDONLY);
    if (fd == -1) {
        return 1;
    }
    char bytes[64];
    ssize_t count = read(fd, bytes, sizeof(bytes));
    if (count < 0 || close(fd) == -1) {
        return 1;
    }
    printf("bytes=%.*s count=%ld\n", (int)count, bytes, (long)count);
    return 0;
}

static int report_writes(const char *path) {
    int fd = open(path, O_CREAT | O_EXCL | O_RDWR, 0600);
    if (fd == -1 || write(fd, "abcd", 4) != 4 || lseek(fd, 1, SEEK_SET) != 1 ||
        write(fd, "X", 1) != 1) {
        return 1;
    }
    printf("overwrite_offset=%lld\n", (long long)lseek(fd, 0, SEEK_CUR));
    if (close(fd) == -1 || report_bytes(path)) {
        return 1;
    }
    fd = open(path, O_WRONLY | O_APPEND);
    if (fd == -1 || lseek(fd, 0, SEEK_SET) != 0 || write(fd, "!", 1) != 1) {
        return 1;
    }
    printf("append_offset=%lld\n", (long long)lseek(fd, 0, SEEK_CUR));
    if (close(fd) == -1 || report_bytes(path)) {
        return 1;
    }
    fd = open(path, O_WRONLY | O_TRUNC);
    if (fd == -1 || write(fd, "new", 3) != 3 || close(fd) == -1 || report_bytes(path)) {
        return 1;
    }
    fd = open(path, O_RDONLY);
    if (fd == -1) {
        return 1;
    }
    errno = 0;
    report_result("readonly_write", (int)write(fd, "?", 1));
    if (close(fd) == -1) {
        return 1;
    }
    errno = 0;
    report_result("closed_write", (int)write(fd, "?", 1));
    return report_bytes(path);
}

int main(int argc, char **argv) {
    if (argc == 4 && strcmp(argv[1], "rename") == 0) {
        errno = 0;
        report_result("rename", rename(argv[2], argv[3]));
        return 0;
    }
    if (argc != 3) {
        return 2;
    }
    if (strcmp(argv[1], "write") == 0) {
        return report_writes(argv[2]);
    }
    if (strcmp(argv[1], "mkdir") == 0) {
        errno = 0;
        report_result("mkdir", mkdir(argv[2], 0700));
        return 0;
    }
    if (strcmp(argv[1], "unlink") == 0) {
        errno = 0;
        report_result("unlink", unlink(argv[2]));
        return 0;
    }
    if (strcmp(argv[1], "truncate-result") == 0) {
        errno = 0;
        int fd = open(argv[2], O_WRONLY | O_TRUNC);
        report_result("truncate", fd == -1 ? -1 : 0);
        if (fd != -1) {
            close(fd);
        }
        return 0;
    }
    return 2;
}
