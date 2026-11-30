use unicorn_engine::{
    RegisterARM64::{X0, X1, X2},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{libsystem::RuntimeData, memory, unicorn_error};

// Darwin ARM64 struct tm has nine 32-bit fields, padding, then tm_gmtoff and tm_zone.
const TM_SIZE: u64 = 56;
const TM_SEC: u64 = 0;
const TM_MIN: u64 = 4;
const TM_HOUR: u64 = 8;
const TM_MDAY: u64 = 12;
const TM_MON: u64 = 16;
const TM_YEAR: u64 = 20;
const TM_WDAY: u64 = 24;
const TM_YDAY: u64 = 28;
const TM_ISDST: u64 = 32;
const TM_GMTOFF: u64 = 40;

#[derive(Default)]
struct ParsedTime {
    second: Option<i32>,
    minute: Option<i32>,
    hour: Option<i32>,
    month_day: Option<i32>,
    month: Option<i32>,
    year: Option<i32>,
    week_day: Option<i32>,
    year_day: Option<i32>,
    utc_offset: Option<i64>,
    meridiem: Option<bool>,
    twelve_hour_clock: bool,
}

pub fn strptime(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let input_address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let format_address = cpu.reg_read(X1).map_err(unicorn_error)?;
    let tm_address = cpu.reg_read(X2).map_err(unicorn_error)?;
    memory::validate_buffer(cpu, tm_address, TM_SIZE, Prot::WRITE)?;

    let input = memory::read_string(cpu, input_address)?;
    let format = memory::read_string(cpu, format_address)?;
    let input = &input[..input.len() - 1];
    let format = expand_format(&format[..format.len() - 1]);

    let mut parsed = ParsedTime::default();
    let consumed = parse(input, &format, &mut parsed);
    if parsed.twelve_hour_clock
        && let (Some(hour), Some(is_pm)) = (parsed.hour, parsed.meridiem)
    {
        parsed.hour = Some((hour % 12) + if is_pm { 12 } else { 0 });
    }

    write_tm(cpu, tm_address, &parsed)?;
    let result = match consumed {
        Some(consumed) => input_address
            .checked_add(consumed as u64)
            .ok_or("_strptime result pointer overflows")?,
        None => 0,
    };
    cpu.reg_write(X0, result).map_err(unicorn_error)
}

fn write_tm(
    cpu: &mut Unicorn<'_, RuntimeData>,
    address: u64,
    parsed: &ParsedTime,
) -> Result<(), String> {
    for (offset, value) in [
        (TM_SEC, parsed.second),
        (TM_MIN, parsed.minute),
        (TM_HOUR, parsed.hour),
        (TM_MDAY, parsed.month_day),
        (TM_MON, parsed.month),
        (TM_YEAR, parsed.year),
        (TM_WDAY, parsed.week_day),
        (TM_YDAY, parsed.year_day),
        (TM_ISDST, None),
    ] {
        if let Some(value) = value {
            cpu.mem_write(address + offset, &value.to_le_bytes())
                .map_err(unicorn_error)?;
        }
    }
    if let Some(offset) = parsed.utc_offset {
        cpu.mem_write(address + TM_GMTOFF, &offset.to_le_bytes())
            .map_err(unicorn_error)?;
    }
    Ok(())
}

fn parse(input: &[u8], format: &[u8], parsed: &mut ParsedTime) -> Option<usize> {
    let mut input_index = 0;
    let mut format_index = 0;

    while format_index < format.len() {
        if format[format_index].is_ascii_whitespace() {
            while format_index < format.len() && format[format_index].is_ascii_whitespace() {
                format_index += 1;
            }
            while input.get(input_index).is_some_and(u8::is_ascii_whitespace) {
                input_index += 1;
            }
            continue;
        }

        if format[format_index] != b'%' {
            if input.get(input_index) != format.get(format_index) {
                return None;
            }
            input_index += 1;
            format_index += 1;
            continue;
        }

        format_index += 1;
        if format_index == format.len() {
            return None;
        }
        if matches!(format[format_index], b'E' | b'O') {
            format_index += 1;
            if format_index == format.len() {
                return None;
            }
        }

        let directive = format[format_index];
        format_index += 1;
        match directive {
            b'%' => {
                if input.get(input_index) != Some(&b'%') {
                    return None;
                }
                input_index += 1;
            }
            b'n' | b't' => {
                while input.get(input_index).is_some_and(u8::is_ascii_whitespace) {
                    input_index += 1;
                }
            }
            b'Y' => {
                let (number, next) = number(input, input_index, 4, 9, false)?;
                parsed.year = Some(number.checked_sub(1900)?);
                input_index = next;
            }
            b'y' => {
                let (number, next) = number(input, input_index, 1, 2, false)?;
                parsed.year = Some(if number >= 69 { number } else { number + 100 });
                input_index = next;
            }
            b'm' => {
                let (number, next) = number(input, input_index, 1, 2, false)?;
                if !(1..=12).contains(&number) {
                    return None;
                }
                parsed.month = Some(number - 1);
                input_index = next;
            }
            b'd' | b'e' => {
                let (number, next) = number(input, input_index, 1, 2, directive == b'e')?;
                if !(1..=31).contains(&number) {
                    return None;
                }
                parsed.month_day = Some(number);
                input_index = next;
            }
            b'H' | b'k' => {
                let (number, next) = number(input, input_index, 1, 2, directive == b'k')?;
                if number > 23 {
                    return None;
                }
                parsed.hour = Some(number);
                parsed.twelve_hour_clock = false;
                input_index = next;
            }
            b'I' | b'l' => {
                let (number, next) = number(input, input_index, 1, 2, directive == b'l')?;
                if !(1..=12).contains(&number) {
                    return None;
                }
                parsed.hour = Some(number);
                parsed.twelve_hour_clock = true;
                input_index = next;
            }
            b'M' => {
                let (number, next) = number(input, input_index, 1, 2, false)?;
                if number > 59 {
                    return None;
                }
                parsed.minute = Some(number);
                input_index = next;
            }
            b'S' => {
                let (number, next) = number(input, input_index, 1, 2, false)?;
                if number > 60 {
                    return None;
                }
                parsed.second = Some(number);
                input_index = next;
            }
            b'a' | b'A' => {
                let (number, next) = name(input, input_index, &WEEKDAYS)?;
                parsed.week_day = Some(number as i32);
                input_index = next;
            }
            b'b' | b'B' | b'h' => {
                let (number, next) = name(input, input_index, &MONTHS)?;
                parsed.month = Some(number as i32);
                input_index = next;
            }
            b'w' | b'u' => {
                let (number, next) = number(input, input_index, 1, 1, false)?;
                if (directive == b'w' && number > 6)
                    || (directive == b'u' && !(1..=7).contains(&number))
                {
                    return None;
                }
                parsed.week_day = Some(if directive == b'u' {
                    number % 7
                } else {
                    number
                });
                input_index = next;
            }
            b'j' => {
                let (number, next) = number(input, input_index, 1, 3, false)?;
                if !(1..=366).contains(&number) {
                    return None;
                }
                parsed.year_day = Some(number - 1);
                input_index = next;
            }
            b'p' => {
                let (is_pm, next) = meridiem(input, input_index)?;
                parsed.meridiem = Some(is_pm);
                input_index = next;
            }
            b'z' => {
                let (offset, next) = utc_offset(input, input_index)?;
                parsed.utc_offset = Some(offset);
                input_index = next;
            }
            b'Z' => {
                let start = input_index;
                while input.get(input_index).is_some_and(|byte| {
                    byte.is_ascii_alphabetic() || *byte == b'/' || *byte == b'_'
                }) {
                    input_index += 1;
                }
                if input_index == start {
                    return None;
                }
            }
            _ => return None,
        }
    }

    Some(input_index)
}

fn number(
    input: &[u8],
    mut index: usize,
    minimum_digits: usize,
    maximum_digits: usize,
    leading_space: bool,
) -> Option<(i32, usize)> {
    if leading_space {
        while input.get(index) == Some(&b' ') {
            index += 1;
        }
    }
    let start = index;
    while index < input.len() && index - start < maximum_digits && input[index].is_ascii_digit() {
        index += 1;
    }
    if index - start < minimum_digits {
        return None;
    }
    let digits = std::str::from_utf8(&input[start..index]).ok()?;
    Some((digits.parse().ok()?, index))
}

fn name(input: &[u8], index: usize, names: &[(&str, usize)]) -> Option<(usize, usize)> {
    names
        .iter()
        .filter_map(|(candidate, value)| {
            input
                .get(index..index.checked_add(candidate.len())?)
                .filter(|slice| slice.eq_ignore_ascii_case(candidate.as_bytes()))
                .map(|_| (*value, index + candidate.len()))
        })
        .max_by_key(|(_, end)| *end)
}

fn meridiem(input: &[u8], index: usize) -> Option<(bool, usize)> {
    let tail = input.get(index..)?;
    if tail.len() >= 2 && tail[..2].eq_ignore_ascii_case(b"am") {
        Some((false, index + 2))
    } else if tail.len() >= 2 && tail[..2].eq_ignore_ascii_case(b"pm") {
        Some((true, index + 2))
    } else {
        None
    }
}

fn utc_offset(input: &[u8], index: usize) -> Option<(i64, usize)> {
    let first = *input.get(index)?;
    if matches!(first, b'Z' | b'z') {
        return Some((0, index + 1));
    }
    let sign = match first {
        b'+' => 1,
        b'-' => -1,
        _ => return None,
    };
    let (hour, mut next) = number(input, index + 1, 2, 2, false)?;
    if input.get(next) == Some(&b':') {
        next += 1;
    }
    let (minute, next) = number(input, next, 2, 2, false)?;
    if hour > 23 || minute > 59 {
        return None;
    }
    Some((sign * i64::from(hour * 3600 + minute * 60), next))
}

fn expand_format(format: &[u8]) -> Vec<u8> {
    let mut expanded = Vec::with_capacity(format.len());
    let mut index = 0;
    while index < format.len() {
        if format[index] != b'%' || index + 1 == format.len() {
            expanded.push(format[index]);
            index += 1;
            continue;
        }
        let directive = format[index + 1];
        let replacement: Option<&[u8]> = match directive {
            b'F' => Some(b"%Y-%m-%d"),
            b'T' => Some(b"%H:%M:%S"),
            b'R' => Some(b"%H:%M"),
            b'D' => Some(b"%m/%d/%y"),
            b'r' => Some(b"%I:%M:%S %p"),
            b'c' => Some(b"%a %b %e %H:%M:%S %Y"),
            b'x' => Some(b"%m/%d/%y"),
            b'X' => Some(b"%H:%M:%S"),
            _ => None,
        };
        if let Some(replacement) = replacement {
            expanded.extend_from_slice(replacement);
            index += 2;
        } else {
            expanded.extend_from_slice(&format[index..index + 2]);
            index += 2;
        }
    }
    expanded
}

const WEEKDAYS: [(&str, usize); 14] = [
    ("Sunday", 0),
    ("Monday", 1),
    ("Tuesday", 2),
    ("Wednesday", 3),
    ("Thursday", 4),
    ("Friday", 5),
    ("Saturday", 6),
    ("Sun", 0),
    ("Mon", 1),
    ("Tue", 2),
    ("Wed", 3),
    ("Thu", 4),
    ("Fri", 5),
    ("Sat", 6),
];

const MONTHS: [(&str, usize); 24] = [
    ("January", 0),
    ("February", 1),
    ("March", 2),
    ("April", 3),
    ("May", 4),
    ("June", 5),
    ("July", 6),
    ("August", 7),
    ("September", 8),
    ("October", 9),
    ("November", 10),
    ("December", 11),
    ("Jan", 0),
    ("Feb", 1),
    ("Mar", 2),
    ("Apr", 3),
    ("May", 4),
    ("Jun", 5),
    ("Jul", 6),
    ("Aug", 7),
    ("Sep", 8),
    ("Oct", 9),
    ("Nov", 10),
    ("Dec", 11),
];

#[cfg(test)]
mod tests {
    use super::{ParsedTime, expand_format, parse};

    #[test]
    fn parses_iso_date_and_returns_the_first_unconsumed_byte() {
        let input = b"2038-01-19T03:14:08Ztail";
        let format = expand_format(b"%Y-%m-%dT%H:%M:%SZ");
        let mut parsed = ParsedTime::default();

        assert_eq!(parse(input, &format, &mut parsed), Some(20));
        assert_eq!(parsed.year, Some(138));
        assert_eq!(parsed.month, Some(0));
        assert_eq!(parsed.month_day, Some(19));
        assert_eq!(parsed.hour, Some(3));
        assert_eq!(parsed.minute, Some(14));
        assert_eq!(parsed.second, Some(8));
    }

    #[test]
    fn parses_english_weekday_and_month_names() {
        let input = b"Tue 30 Jun 2015 at 14:39:02!";
        let format = expand_format(b"%a %d %b %Y at %H:%M:%S");
        let mut parsed = ParsedTime::default();

        let end = parse(input, &format, &mut parsed).unwrap();
        assert_eq!(input[end], b'!');
        assert_eq!(parsed.week_day, Some(2));
        assert_eq!(parsed.month_day, Some(30));
        assert_eq!(parsed.month, Some(5));
        assert_eq!(parsed.year, Some(115));
        assert_eq!(parsed.hour, Some(14));
        assert_eq!(parsed.minute, Some(39));
        assert_eq!(parsed.second, Some(2));
    }

    #[test]
    fn rejects_malformed_input_after_preserving_matched_fields() {
        let mut parsed = ParsedTime::default();
        assert_eq!(parse(b"2038/01/19", b"%Y-%m-%d", &mut parsed), None);
        assert_eq!(parsed.year, Some(138));
        assert_eq!(parsed.month, None);
    }
}
