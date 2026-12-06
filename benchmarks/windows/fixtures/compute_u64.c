#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "rounds.h"

static uint64_t rotate(uint64_t value, unsigned shift) {
    return (value << shift) | (value >> (64 - shift));
}

int main(int argc, char **argv) {
    unsigned long rounds = argc >= 2 ? parse_rounds(argv[1], 1000000000) : 1000000;
    if (rounds == 0 || rounds > 1000000000)
        return 2;
    int branches = argc == 3 && strcmp(argv[2], "branches") == 0;
    uint64_t value = UINT64_C(0xb891e18c155358ed);

    for (unsigned long i = 0; i < rounds; ++i) {
        value ^= rotate(value, 13);
        value = value * UINT64_C(0x9e3779b97f4a7c15) + i;
        if (branches) {
            switch ((value >> 12) & 7) {
            case 0: value ^= rotate(value, 7); break;
            case 1: value += value >> 5; break;
            case 2: value ^= value >> 17; break;
            case 3: value += rotate(value, 21); break;
            case 4: value ^= value << 9; break;
            case 5: value *= UINT64_C(0xbf58476d1ce4e5b9); break;
            case 6: value += value >> 23; break;
            case 7: value ^= rotate(value, 31); break;
            }
        }
    }

    printf("%016llx\n", (unsigned long long)value);
    return 0;
}
