#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <unicorn/unicorn.h>
#include <unicorn/arm64.h>

static void track(uc_engine *uc, uint64_t addr, uint32_t size, void *context)
{
    (void)uc;
    unsigned *hits = context;
    assert(addr == 0x1000 && size == 4);
    ++*hits;
}

static void stop(uc_engine *uc, uint64_t addr, uint32_t size, void *context)
{
    track(uc, addr, size, context);
    assert(uc_emu_stop(uc) == UC_ERR_OK);
}

int main(void)
{
    const uint8_t code[] = {0x00, 0x04, 0x00, 0x91, 0xff, 0xff, 0xff, 0x17};
    uc_engine *uc;
    uc_hook hook;
    unsigned hits = 0;
    assert(uc_open(UC_ARCH_ARM64, UC_MODE_ARM, &uc) == UC_ERR_OK);
    assert(uc_mem_map(uc, 0x1000, 4096, UC_PROT_ALL) == UC_ERR_OK);
    assert(uc_mem_write(uc, 0x1000, code, sizeof(code)) == UC_ERR_OK);
    assert(uc_hook_add(uc, &hook, UC_HOOK_CODE, track, &hits, 0x1000, 0x1000) == UC_ERR_OK);
    for (unsigned round = 0; round < 2; ++round) {
        for (size_t limit = 1; limit <= 16; ++limit) {
            uint64_t x0 = 0, pc = 0;
            hits = 0;
            assert(uc_reg_write(uc, UC_ARM64_REG_X0, &x0) == UC_ERR_OK);
            assert(uc_emu_start(uc, 0x1000, 0x1008, 0, limit) == UC_ERR_OK);
            assert(uc_reg_read(uc, UC_ARM64_REG_X0, &x0) == UC_ERR_OK);
            assert(uc_reg_read(uc, UC_ARM64_REG_PC, &pc) == UC_ERR_OK);
            assert(x0 == (limit + 1) / 2);
            assert(pc == 0x1000 + (limit % 2) * 4);
            assert(hits == (round ? 0 : x0));
        }
        if (round == 0) assert(uc_hook_del(uc, hook) == UC_ERR_OK);
    }
    uint64_t x0 = 0, pc = 0;
    assert(uc_reg_write(uc, UC_ARM64_REG_X0, &x0) == UC_ERR_OK);
    assert(uc_emu_start(uc, 0x1000, 0x1004, 0, 0) == UC_ERR_OK);
    assert(uc_reg_read(uc, UC_ARM64_REG_X0, &x0) == UC_ERR_OK && x0 == 1);

    hits = 0;
    x0 = 0;
    assert(uc_reg_write(uc, UC_ARM64_REG_X0, &x0) == UC_ERR_OK);
    assert(uc_hook_add(uc, &hook, UC_HOOK_CODE, stop, &hits, 0x1000, 0x1000) == UC_ERR_OK);
    assert(uc_emu_start(uc, 0x1000, 0x1008, 0, 16) == UC_ERR_OK);
    assert(uc_reg_read(uc, UC_ARM64_REG_PC, &pc) == UC_ERR_OK && pc == 0x1000);
    assert(uc_reg_read(uc, UC_ARM64_REG_X0, &x0) == UC_ERR_OK && x0 == 0);
    assert(hits == 1);
    assert(uc_close(uc) == UC_ERR_OK);
    puts("Exact limits, unbounded mode, and bounded hook stops passed");
}
