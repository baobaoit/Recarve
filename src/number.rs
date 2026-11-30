use unicorn_engine::{
    RegisterARM64::{X0, X1, X2},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{
    errno,
    libsystem::RuntimeData,
    memory::{c_string_length, validate_buffer},
    unicorn_error,
};

const INPUT_LIMIT: u64 = 1024 * 1024;

pub fn atoi(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let bytes = read_input(cpu, address)?;
    let (value, _, _) = parse(&bytes, 10);
    cpu.reg_write(X0, u64::from(value as u32))
        .map_err(unicorn_error)
}

pub fn strtol(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let end = cpu.reg_read(X1).map_err(unicorn_error)?;
    let base = cpu.reg_read(X2).map_err(unicorn_error)? as u32;
    let (value, consumed, overflow) = if base == 0 || (2..=36).contains(&base) {
        parse(&read_input(cpu, address)?, base)
    } else {
        (0, 0, false)
    };
    if end != 0 {
        validate_buffer(cpu, end, 8, Prot::WRITE)?;
        let position = address
            .checked_add(consumed as u64)
            .ok_or("strtol end pointer overflows")?;
        cpu.mem_write(end, &position.to_le_bytes())
            .map_err(unicorn_error)?;
    }
    if overflow {
        errno::set(cpu, errno::ERANGE)?;
    } else if consumed == 0 {
        errno::set(cpu, errno::EINVAL)?;
    }
    cpu.reg_write(X0, value as u64).map_err(unicorn_error)
}

fn read_input(cpu: &Unicorn<'_, RuntimeData>, address: u64) -> Result<Vec<u8>, String> {
    let length = c_string_length(cpu, address, INPUT_LIMIT)?;
    let mut bytes = vec![0; length as usize];
    if !bytes.is_empty() {
        cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    }
    Ok(bytes)
}

fn parse(bytes: &[u8], mut base: u32) -> (i64, usize, bool) {
    let mut at = bytes
        .iter()
        .take_while(|&&byte| matches!(byte, b' ' | b'\t'..=b'\r'))
        .count();
    let negative = bytes.get(at) == Some(&b'-');
    if matches!(bytes.get(at), Some(b'+' | b'-')) {
        at += 1;
    }
    if matches!(base, 0 | 16)
        && matches!(bytes.get(at..at + 2), Some(b"0x" | b"0X"))
        && bytes.get(at + 2).is_some_and(u8::is_ascii_hexdigit)
    {
        base = 16;
        at += 2;
    } else if base == 0 {
        base = if bytes.get(at) == Some(&b'0') { 8 } else { 10 };
    }
    let start = at;
    let limit = i64::MAX as u64 + u64::from(negative);
    let mut magnitude = 0u64;
    let mut overflow = false;
    while let Some(digit) = bytes
        .get(at)
        .and_then(|&byte| char::from(byte).to_digit(base))
    {
        match magnitude
            .checked_mul(u64::from(base))
            .and_then(|value| value.checked_add(u64::from(digit)))
            .filter(|&value| value <= limit)
        {
            Some(value) => magnitude = value,
            None => {
                overflow = true;
                magnitude = limit;
            }
        }
        at += 1;
    }
    if at == start {
        return (0, 0, false);
    }
    let value = if negative {
        (magnitude as i64).wrapping_neg()
    } else {
        magnitude as i64
    };
    (value, at, overflow)
}
