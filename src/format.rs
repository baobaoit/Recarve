use crate::{
    libsystem::RuntimeData,
    memory::{read_string, validate_buffer},
    unicorn_error,
};
use unicorn_engine::{
    RegisterARM64::{SP, X0, X1, X2, X3},
    Unicorn,
    unicorn_const::Prot,
};

pub fn vsnprintf(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let args = cpu.reg_read(X3).map_err(unicorn_error)?;
    format_into(cpu, args)
}

pub fn snprintf(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let args = cpu.reg_read(SP).map_err(unicorn_error)?;
    format_into(cpu, args)
}

fn format_into(cpu: &mut Unicorn<'_, RuntimeData>, args: u64) -> Result<(), String> {
    let destination = cpu.reg_read(X0).map_err(unicorn_error)?;
    let capacity = cpu.reg_read(X1).map_err(unicorn_error)?;
    let format = cpu.reg_read(X2).map_err(unicorn_error)?;
    let bytes = render(cpu, format, args)?;
    if capacity != 0 {
        let count = (bytes.len() as u64).min(capacity - 1) as usize;
        validate_buffer(cpu, destination, count as u64 + 1, Prot::WRITE)?;
        let mut out = bytes[..count].to_vec();
        out.push(0);
        cpu.mem_write(destination, &out).map_err(unicorn_error)?;
    }
    cpu.reg_write(X0, bytes.len() as u64).map_err(unicorn_error)
}

fn render(cpu: &Unicorn<'_, RuntimeData>, format: u64, mut args: u64) -> Result<Vec<u8>, String> {
    let format = read_string(cpu, format)?;
    let mut output = Vec::new();
    let mut tokens = format[..format.len() - 1].iter().copied().peekable();
    const LIMIT: usize = 16 * 1024 * 1024;
    while let Some(ch) = tokens.next() {
        if ch != b'%' {
            output.push(ch);
            continue;
        }
        if tokens.next_if_eq(&b'%').is_some() {
            output.push(b'%');
            continue;
        }
        let mut left = false;
        let mut zero_pad = false;
        loop {
            if tokens.next_if_eq(&b'-').is_some() {
                left = true;
            } else if tokens.next_if_eq(&b'0').is_some() {
                zero_pad = true;
            } else {
                break;
            }
        }
        let width = if tokens.next_if_eq(&b'*').is_some() {
            let value = next_arg(cpu, &mut args)? as i32;
            left |= value < 0;
            value.unsigned_abs() as usize
        } else {
            parse_decimal(&mut tokens)?
        };
        let precision = if tokens.next_if_eq(&b'.').is_some() {
            if tokens.next_if_eq(&b'*').is_some() {
                usize::try_from(next_arg(cpu, &mut args)? as i32).ok()
            } else {
                Some(parse_decimal(&mut tokens)?)
            }
        } else {
            None
        };
        if width > LIMIT || precision.is_some_and(|value| value > LIMIT) {
            return Err("formatted field exceeds the 16 MiB limit".into());
        }
        let mut spec = tokens.next().ok_or("incomplete format specifier")?;
        let wide = spec == b'l' || spec == b'z';
        if wide {
            spec = tokens.next().ok_or("incomplete format length modifier")?;
            if spec == b'l' {
                spec = tokens.next().ok_or("incomplete format length modifier")?;
            }
        }
        let arg = next_arg(cpu, &mut args)?;
        let field = match spec {
            b's' if arg == 0 => b"(null)"[..precision.unwrap_or(6).min(6)].to_vec(),
            b's' => match precision {
                Some(limit) => {
                    let mut bytes = Vec::new();
                    for offset in 0..limit {
                        let address = arg
                            .checked_add(offset as u64)
                            .ok_or("format string address overflows")?;
                        let byte = crate::memory::read_byte(cpu, address)?;
                        if byte == 0 {
                            break;
                        }
                        bytes.push(byte);
                    }
                    bytes
                }
                None => {
                    let mut bytes = read_string(cpu, arg)?;
                    bytes.pop();
                    bytes
                }
            },
            b'd' | b'i' if precision.is_none() => if wide {
                (arg as i64).to_string()
            } else {
                (arg as i32).to_string()
            }
            .into_bytes(),
            b'u' if precision.is_none() => if wide {
                arg.to_string()
            } else {
                (arg as u32).to_string()
            }
            .into_bytes(),
            b'x' | b'X' if precision.is_none() => {
                let value = if wide { arg } else { u64::from(arg as u32) };
                if spec == b'X' {
                    format!("{value:X}")
                } else {
                    format!("{value:x}")
                }
                .into_bytes()
            }
            b'c' if precision.is_none() => vec![arg as u8],
            _ => {
                return Err(format!(
                    "unsupported format: {:?}",
                    String::from_utf8_lossy(&format)
                ));
            }
        };
        if output.len() + width.max(field.len()) > LIMIT {
            return Err("formatted output exceeds the 16 MiB limit".into());
        }
        let padding = width.saturating_sub(field.len());
        if left {
            output.extend_from_slice(&field);
            output.resize(output.len() + padding, b' ');
        } else if zero_pad
            && precision.is_none()
            && matches!(spec, b'd' | b'i' | b'u' | b'x' | b'X')
        {
            if field.first() == Some(&b'-') {
                output.push(b'-');
                output.resize(output.len() + padding, b'0');
                output.extend_from_slice(&field[1..]);
            } else {
                output.resize(output.len() + padding, b'0');
                output.extend_from_slice(&field);
            }
        } else {
            output.resize(output.len() + padding, b' ');
            output.extend_from_slice(&field);
        }
    }
    Ok(output)
}

fn parse_decimal(
    tokens: &mut std::iter::Peekable<impl Iterator<Item = u8>>,
) -> Result<usize, String> {
    let mut value = 0usize;
    while let Some(digit) = tokens.next_if(u8::is_ascii_digit) {
        value = value
            .checked_mul(10)
            .and_then(|value| value.checked_add(usize::from(digit - b'0')))
            .ok_or("format field width or precision overflows")?;
    }
    Ok(value)
}

fn next_arg(cpu: &Unicorn<'_, RuntimeData>, args: &mut u64) -> Result<u64, String> {
    let mut bytes = [0; 8];
    validate_buffer(cpu, *args, 8, Prot::READ)?;
    cpu.mem_read(*args, &mut bytes).map_err(unicorn_error)?;
    *args = args
        .checked_add(8)
        .ok_or("variadic argument pointer overflows")?;
    Ok(u64::from_le_bytes(bytes))
}

pub fn printf(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let format = cpu.reg_read(X0).map_err(unicorn_error)?;
    let args = cpu.reg_read(SP).map_err(unicorn_error)?;
    let bytes = render(cpu, format, args)?;
    crate::libsystem::write_formatted(cpu, None, &bytes)
}

pub fn fprintf(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let stream = cpu.reg_read(X0).map_err(unicorn_error)?;
    let format = cpu.reg_read(X1).map_err(unicorn_error)?;
    let args = cpu.reg_read(SP).map_err(unicorn_error)?;
    let bytes = render(cpu, format, args)?;
    crate::libsystem::write_formatted(cpu, Some(stream), &bytes)
}
