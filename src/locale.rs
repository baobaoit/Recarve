use unicorn_engine::{
    RegisterARM64::{X0, X1},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{
    errno,
    libsystem::{RuntimeData, STDIN_SLOT},
    memory::validate_buffer,
    unicorn_error,
};

pub const RUNE_LOCALE_ADDRESS: u64 = STDIN_SLOT + 0x100;
const C_NAME_ADDRESS: u64 = STDIN_SLOT + 0xff0;

// Darwin's 64-bit _RuneLocale contains three 256-entry tables at byte offset 60.
const RUNE_LOCALE_SIZE: usize = 3208;
const RUNE_COUNT: usize = 256;
const TYPE_OFFSET: usize = 60;
const LOWER_OFFSET: usize = TYPE_OFFSET + RUNE_COUNT * 4;
const UPPER_OFFSET: usize = LOWER_OFFSET + RUNE_COUNT * 4;

const ALPHA: u32 = 0x0100;
const CONTROL: u32 = 0x0200;
const DIGIT: u32 = 0x0400;
const GRAPH: u32 = 0x0800;
const LOWER: u32 = 0x1000;
const PUNCT: u32 = 0x2000;
const SPACE: u32 = 0x4000;
const UPPER: u32 = 0x8000;
const HEX: u32 = 0x1_0000;
const BLANK: u32 = 0x2_0000;
const PRINT: u32 = 0x4_0000;

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let mut bytes = [0; RUNE_LOCALE_SIZE];
    bytes[..8].copy_from_slice(b"RuneMagA");
    bytes[8..12].copy_from_slice(b"NONE");
    bytes[56..60].copy_from_slice(&0xfffd_u32.to_le_bytes());
    for byte in 0..=u8::MAX {
        let offset = usize::from(byte) * 4;
        for (base, value) in [
            (TYPE_OFFSET, rune_type(byte)),
            (LOWER_OFFSET, u32::from(byte.to_ascii_lowercase())),
            (UPPER_OFFSET, u32::from(byte.to_ascii_uppercase())),
        ] {
            bytes[base + offset..base + offset + 4].copy_from_slice(&value.to_le_bytes());
        }
    }
    cpu.mem_write(RUNE_LOCALE_ADDRESS, &bytes)
        .map_err(unicorn_error)?;
    cpu.mem_write(C_NAME_ADDRESS, b"C\0")
        .map_err(unicorn_error)?;
    Ok(())
}

fn rune_type(byte: u8) -> u32 {
    let print_graph = PRINT | GRAPH;
    match byte {
        b'\t' => CONTROL | SPACE | BLANK,
        b'\n'..=b'\r' => CONTROL | SPACE,
        b' ' => PRINT | SPACE | BLANK,
        b'0'..=b'9' => print_graph | DIGIT | HEX | u32::from(byte - b'0'),
        b'A'..=b'F' => print_graph | ALPHA | UPPER | HEX | (u32::from(byte - b'A') + 10),
        b'a'..=b'f' => print_graph | ALPHA | LOWER | HEX | (u32::from(byte - b'a') + 10),
        b'G'..=b'Z' => print_graph | ALPHA | UPPER,
        b'g'..=b'z' => print_graph | ALPHA | LOWER,
        b'!'..=b'~' => print_graph | PUNCT,
        0..=31 | 127 => CONTROL,
        _ => 0,
    }
}

pub fn mask_rune(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let rune = cpu.reg_read(X0).map_err(unicorn_error)? as u32;
    let mask = cpu.reg_read(X1).map_err(unicorn_error)? as u32;
    let flags = u8::try_from(rune).map_or(0, rune_type);
    cpu.reg_write(X0, u64::from(flags & mask))
        .map_err(unicorn_error)
}

pub fn set_locale(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let category = cpu.reg_read(X0).map_err(unicorn_error)? as u32;
    let name = cpu.reg_read(X1).map_err(unicorn_error)?;
    // LC_ALL, LC_COLLATE, LC_CTYPE, LC_MONETARY, LC_NUMERIC, LC_TIME, LC_MESSAGES.
    // This bridge currently models only C/POSIX. strptime reads localized names
    // from the allowlisted LC_TIME environment values.
    if category > 6 {
        errno::set(cpu, errno::EINVAL)?;
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    }
    let result = if selects_c(cpu, name)? {
        C_NAME_ADDRESS
    } else {
        0
    };
    cpu.reg_write(X0, result).map_err(unicorn_error)
}

fn selects_c(cpu: &Unicorn<'_, RuntimeData>, address: u64) -> Result<bool, String> {
    if address == 0 {
        return Ok(true);
    }
    let mut byte = [0];
    validate_buffer(cpu, address, 1, Prot::READ)?;
    cpu.mem_read(address, &mut byte).map_err(unicorn_error)?;
    match byte[0] {
        0 => Ok(true),
        b'C' => {
            let next = address
                .checked_add(1)
                .ok_or("setlocale address overflows")?;
            validate_buffer(cpu, next, 1, Prot::READ)?;
            cpu.mem_read(next, &mut byte).map_err(unicorn_error)?;
            Ok(byte[0] == 0)
        }
        _ => Ok(false),
    }
}
