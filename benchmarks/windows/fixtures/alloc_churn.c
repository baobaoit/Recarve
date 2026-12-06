#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "rounds.h"

enum { slots = 32 };

int main(int argc, char **argv) {
    unsigned long rounds = argc == 2 ? parse_rounds(argv[1], 1000000) : 128;
    if (rounds == 0 || rounds > 1000000)
        return 2;

    unsigned char *live[slots] = {0};
    unsigned long long checksum = 0;
    for (unsigned long round = 0; round < rounds; ++round) {
        for (unsigned i = round % 2; i < slots; i += 2) {
            if (live[i]) {
                checksum += live[i][0];
                free(live[i]);
            }
            size_t size = 16 + (round + 13 * i) % 241;
            if (round % 2 == 0) {
                live[i] = calloc(size, 1);
                if (!live[i])
                    return 3;
                for (size_t j = 0; j < size; ++j)
                    if (live[i][j] != 0)
                        return 4;
            } else {
                live[i] = malloc(size);
                if (!live[i])
                    return 3;
            }
            live[i][0] = (unsigned char)(round + i);
            live[i][size - 1] = (unsigned char)size;
            checksum += live[i][size - 1];
        }
    }
    for (unsigned i = 0; i < slots; ++i) {
        if (live[i])
            checksum += live[i][0];
        free(live[i]);
    }
    printf("%llu\n", checksum);
    return 0;
}
