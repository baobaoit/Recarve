use std::{cell::Cell, rc::Rc};
use unicorn_engine::{
    RegisterARM64::{PC, X0},
    Unicorn,
    unicorn_const::{Arch, Mode, Prot},
};

const CODE_ADDRESS: u64 = 0x1000;
const CODE: [u8; 8] = [0x00, 0x04, 0x00, 0x91, 0xff, 0xff, 0xff, 0x17];

#[test]
fn exact_limits_survive_repeated_starts_and_hook_removal() {
    let mut cpu = Unicorn::new(Arch::ARM64, Mode::LITTLE_ENDIAN).unwrap();
    cpu.mem_map(CODE_ADDRESS, 0x1000, Prot::ALL).unwrap();
    cpu.mem_write(CODE_ADDRESS, &CODE).unwrap();

    let hits = Rc::new(Cell::new(0));
    let hook_hits = Rc::clone(&hits);
    let hook = cpu
        .add_code_hook(CODE_ADDRESS, CODE_ADDRESS, move |_, address, size| {
            if address == CODE_ADDRESS && size == 4 {
                hook_hits.set(hook_hits.get() + 1);
            } else {
                hook_hits.set(100);
            }
        })
        .unwrap();

    for with_hook in [true, false] {
        for limit in 1_usize..=16 {
            cpu.reg_write(X0, 0).unwrap();
            hits.set(0);
            cpu.emu_start(CODE_ADDRESS, CODE_ADDRESS + 8, 0, limit)
                .unwrap();
            let increments = limit.div_ceil(2) as u64;
            assert_eq!(cpu.reg_read(X0).unwrap(), increments, "limit {limit}");
            assert_eq!(
                cpu.reg_read(PC).unwrap(),
                CODE_ADDRESS + 4 * (limit as u64 % 2),
                "limit {limit}"
            );
            assert_eq!(hits.get(), if with_hook { increments } else { 0 });
        }

        cpu.reg_write(X0, 0).unwrap();
        hits.set(0);
        cpu.emu_start(CODE_ADDRESS, CODE_ADDRESS + 4, 0, 0).unwrap();
        assert_eq!(cpu.reg_read(X0).unwrap(), 1);
        assert_eq!(cpu.reg_read(PC).unwrap(), CODE_ADDRESS + 4);
        assert_eq!(hits.get(), u64::from(with_hook));
        if with_hook {
            cpu.remove_hook(hook).unwrap();
        }
    }
}

#[test]
fn code_hook_can_stop_before_the_instruction_executes() {
    let mut cpu = Unicorn::new(Arch::ARM64, Mode::LITTLE_ENDIAN).unwrap();
    cpu.mem_map(CODE_ADDRESS, 0x1000, Prot::ALL).unwrap();
    cpu.mem_write(CODE_ADDRESS, &CODE).unwrap();

    let observed = Rc::new(Cell::new(None));
    let hook_observed = Rc::clone(&observed);
    cpu.add_code_hook(CODE_ADDRESS, CODE_ADDRESS, move |cpu, address, size| {
        hook_observed.set(Some((address, size, cpu.emu_stop())));
    })
    .unwrap();
    cpu.emu_start(CODE_ADDRESS, CODE_ADDRESS + 8, 0, 16)
        .unwrap();
    assert_eq!(observed.take(), Some((CODE_ADDRESS, 4, Ok(()))));
    assert_eq!(cpu.reg_read(X0).unwrap(), 0);
    assert_eq!(cpu.reg_read(PC).unwrap(), CODE_ADDRESS);
}
