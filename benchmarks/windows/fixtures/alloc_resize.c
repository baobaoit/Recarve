#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "rounds.h"

enum { initial = 64, grown = 8193, reduced = 23 };
static volatile size_t impossible = SIZE_MAX;

static unsigned char pattern(size_t offset) {
    return (unsigned char)(3 + offset * 23);
}

static int intact(const unsigned char *bytes, size_t length) {
    for (size_t i = 0; i < length; ++i)
        if (bytes[i] != pattern(i))
            return 0;
    return 1;
}

static void seed(unsigned char *bytes) {
    for (size_t i = 0; i < initial; ++i)
        bytes[i] = pattern(i);
}

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "zero") == 0) {
        unsigned char *ptr = malloc(0);
        printf("zero-size allocation: %s\n", ptr ? "pointer" : "null");
        free(ptr);
        return 0;
    }
    if (argc == 2 && strcmp(argv[1], "failure") == 0) {
        unsigned char *ptr = malloc(initial);
        if (!ptr)
            return 2;
        seed(ptr);
        errno = 0;
        unsigned char *replacement = realloc(ptr, impossible);
        int failure = errno;
        if (replacement) {
            free(replacement);
            return 3;
        }
        if (!intact(ptr, initial))
            return 4;
        free(ptr);
        printf("resize failed: %s\n", failure == ENOMEM ? "ENOMEM" : "unexpected errno");
        return failure == ENOMEM ? 0 : 5;
    }

    unsigned long rounds = argc == 2 ? parse_rounds(argv[1], 1000000) : 128;
    if (rounds == 0 || rounds > 1000000)
        return 2;
    unsigned long long checksum = 0;
    for (unsigned long i = 0; i < rounds; ++i) {
        unsigned char *ptr = malloc(initial);
        unsigned char *neighbor = malloc(initial);
        if (!ptr || !neighbor)
            return 2;
        seed(ptr);
        seed(neighbor);
        unsigned char *next = realloc(ptr, grown);
        if (!next) {
            free(ptr);
            free(neighbor);
            return 3;
        }
        ptr = next;
        if (!intact(ptr, initial))
            return 4;
        ptr[grown - 1] = (unsigned char)i;
        checksum += ptr[grown - 1];
        next = realloc(ptr, reduced);
        if (!next) {
            free(ptr);
            free(neighbor);
            return 3;
        }
        if (!intact(next, reduced) || !intact(neighbor, initial))
            return 4;
        checksum += next[reduced - 1];
        free(next);
        free(neighbor);
    }
    printf("%llu\n", checksum);
    return 0;
}
