#ifndef RECARVE_FIXTURE_ROUNDS_H
#define RECARVE_FIXTURE_ROUNDS_H

static unsigned long parse_rounds(const char *text, unsigned long limit) {
    unsigned long value = 0;
    for (; *text; ++text) {
        if (*text < '0' || *text > '9')
            return 0;
        unsigned long digit = (unsigned long)(*text - '0');
        if (value > (limit - digit) / 10)
            return 0;
        value = value * 10 + digit;
    }
    return value;
}

#endif
