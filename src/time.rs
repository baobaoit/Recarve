#[cfg(unix)]
use std::ffi::{CStr, CString};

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
const TM_ZONE: u64 = 48;
const UTC_ZONE: u64 = crate::libsystem::TIME_ZONE_BASE;
const GMT_ZONE: u64 = UTC_ZONE + 8;
const CET_ZONE: u64 = UTC_ZONE + 16;
const CEST_ZONE: u64 = UTC_ZONE + 24;
const JST_ZONE: u64 = UTC_ZONE + 32;
const GMT_MINUS_7_ZONE: u64 = UTC_ZONE + 40;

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
    is_dst: Option<i32>,
    utc_offset: Option<i64>,
    zone: Option<u64>,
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
    let names = localized_names(cpu.get_data().environment.time_locale());
    let consumed = parse_with_names(input, &format, &mut parsed, names.as_ref());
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

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    for (offset, name) in [
        (0, b"UTC\0".as_slice()),
        (8, b"GMT\0".as_slice()),
        (16, b"CET\0".as_slice()),
        (24, b"CEST\0".as_slice()),
        (32, b"JST\0".as_slice()),
        (40, b"GMT-07\0".as_slice()),
    ] {
        cpu.mem_write(UTC_ZONE + offset, name)
            .map_err(unicorn_error)?;
    }
    Ok(())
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
        (TM_ISDST, parsed.is_dst),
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
    if let Some(zone) = parsed.zone {
        cpu.mem_write(address + TM_ZONE, &zone.to_le_bytes())
            .map_err(unicorn_error)?;
    }
    Ok(())
}

#[derive(Clone, Copy)]
struct BrokenDownTime {
    second: i32,
    minute: i32,
    hour: i32,
    month_day: i32,
    month: i32,
    year: i32,
    week_day: i32,
    year_day: i32,
    is_dst: i32,
    utc_offset: i64,
    zone: u64,
}

#[derive(Clone, Copy)]
struct ZoneInfo {
    offset: i64,
    is_dst: i32,
    pointer: u64,
}

pub fn mktime(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    make_time(cpu, false)
}

pub fn timegm(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    make_time(cpu, true)
}

fn make_time(cpu: &mut Unicorn<'_, RuntimeData>, utc: bool) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    memory::validate_buffer(cpu, address, TM_SIZE, Prot::READ | Prot::WRITE)?;
    let mut time = read_tm(cpu, address)?;

    let year = i64::from(time.year) + 1900;
    let month_number = i64::from(time.month) + 1;
    let normalized_year = year + (month_number - 1).div_euclid(12);
    let normalized_month = (month_number - 1).rem_euclid(12) + 1;
    let days = days_from_civil(normalized_year, normalized_month, 1)
        .checked_add(i64::from(time.month_day) - 1)
        .ok_or("_mktime date overflows")?;
    let wall_seconds = days
        .checked_mul(86_400)
        .and_then(|value| value.checked_add(i64::from(time.hour) * 3_600))
        .and_then(|value| value.checked_add(i64::from(time.minute) * 60))
        .and_then(|value| value.checked_add(i64::from(time.second)))
        .ok_or("_mktime time overflows")?;

    let zone = if utc {
        zone_for_offset(0)
    } else if time.utc_offset != 0 {
        zone_for_offset(time.utc_offset)
    } else {
        zone_for_local_date(normalized_year, normalized_month, time.month_day, time.hour)
    };
    let epoch = wall_seconds
        .checked_sub(zone.offset)
        .ok_or("_mktime epoch overflows")?;
    let local_seconds = epoch
        .checked_add(zone.offset)
        .ok_or("_mktime normalized time overflows")?;
    time = broken_down(local_seconds, zone);
    write_broken_down(cpu, address, time)?;
    cpu.reg_write(X0, epoch as u64).map_err(unicorn_error)
}

pub fn gmtime_r(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    convert_time(cpu, false)
}

pub fn localtime_r(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    convert_time(cpu, true)
}

fn convert_time(cpu: &mut Unicorn<'_, RuntimeData>, local: bool) -> Result<(), String> {
    let time_address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let tm_address = cpu.reg_read(X1).map_err(unicorn_error)?;
    memory::validate_buffer(cpu, time_address, 8, Prot::READ)?;
    memory::validate_buffer(cpu, tm_address, TM_SIZE, Prot::WRITE)?;
    let mut bytes = [0; 8];
    cpu.mem_read(time_address, &mut bytes)
        .map_err(unicorn_error)?;
    let epoch = i64::from_le_bytes(bytes);
    let zone = if local {
        zone_for_epoch(epoch)
    } else {
        zone_for_offset(0)
    };
    let seconds = epoch
        .checked_add(zone.offset)
        .ok_or("time conversion overflows")?;
    let time = broken_down(seconds, zone);
    write_broken_down(cpu, tm_address, time)?;
    cpu.reg_write(X0, tm_address).map_err(unicorn_error)
}

pub fn strftime(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let destination = cpu.reg_read(X0).map_err(unicorn_error)?;
    let capacity = cpu.reg_read(X1).map_err(unicorn_error)?;
    let format_address = cpu.reg_read(X2).map_err(unicorn_error)?;
    let tm_address = cpu
        .reg_read(unicorn_engine::RegisterARM64::X3)
        .map_err(unicorn_error)?;
    if capacity == 0 {
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    }
    if capacity > 64 * 1024 * 1024 {
        return Err("_strftime buffer exceeds the 64 MiB limit".into());
    }
    memory::validate_buffer(cpu, destination, capacity, Prot::WRITE)?;
    memory::validate_buffer(cpu, tm_address, TM_SIZE, Prot::READ)?;
    let format = memory::read_string(cpu, format_address)?;
    let time = read_tm(cpu, tm_address)?;
    let zone = if time.zone == 0 {
        if time.utc_offset == 0 {
            "UTC".into()
        } else {
            String::new()
        }
    } else {
        String::from_utf8_lossy(&memory::read_string(cpu, time.zone)?[..])
            .trim_end_matches('\0')
            .to_owned()
    };
    let output = format_time(&format[..format.len() - 1], time, &zone);
    if output.len() + 1 > capacity as usize {
        cpu.mem_write(destination, &[0]).map_err(unicorn_error)?;
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    }
    cpu.mem_write(destination, &output).map_err(unicorn_error)?;
    cpu.mem_write(destination + output.len() as u64, &[0])
        .map_err(unicorn_error)?;
    cpu.reg_write(X0, output.len() as u64)
        .map_err(unicorn_error)
}

fn read_tm(cpu: &Unicorn<'_, RuntimeData>, address: u64) -> Result<BrokenDownTime, String> {
    let mut bytes = [0; TM_SIZE as usize];
    cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    let read_i32 =
        |offset: usize| i32::from_le_bytes(bytes[offset..offset + 4].try_into().unwrap());
    Ok(BrokenDownTime {
        second: read_i32(TM_SEC as usize),
        minute: read_i32(TM_MIN as usize),
        hour: read_i32(TM_HOUR as usize),
        month_day: read_i32(TM_MDAY as usize),
        month: read_i32(TM_MON as usize),
        year: read_i32(TM_YEAR as usize),
        week_day: read_i32(TM_WDAY as usize),
        year_day: read_i32(TM_YDAY as usize),
        is_dst: read_i32(TM_ISDST as usize),
        utc_offset: i64::from_le_bytes(
            bytes[TM_GMTOFF as usize..TM_GMTOFF as usize + 8]
                .try_into()
                .unwrap(),
        ),
        zone: u64::from_le_bytes(
            bytes[TM_ZONE as usize..TM_ZONE as usize + 8]
                .try_into()
                .unwrap(),
        ),
    })
}

fn write_broken_down(
    cpu: &mut Unicorn<'_, RuntimeData>,
    address: u64,
    time: BrokenDownTime,
) -> Result<(), String> {
    let parsed = ParsedTime {
        second: Some(time.second),
        minute: Some(time.minute),
        hour: Some(time.hour),
        month_day: Some(time.month_day),
        month: Some(time.month),
        year: Some(time.year),
        week_day: Some(time.week_day),
        year_day: Some(time.year_day),
        is_dst: Some(time.is_dst),
        utc_offset: Some(time.utc_offset),
        zone: Some(time.zone),
        ..ParsedTime::default()
    };
    write_tm(cpu, address, &parsed)
}

fn broken_down(seconds: i64, zone: ZoneInfo) -> BrokenDownTime {
    let days = seconds.div_euclid(86_400);
    let day_seconds = seconds.rem_euclid(86_400);
    let (year, month, month_day) = civil_from_days(days);
    BrokenDownTime {
        second: (day_seconds % 60) as i32,
        minute: ((day_seconds / 60) % 60) as i32,
        hour: (day_seconds / 3_600) as i32,
        month_day: month_day as i32,
        month: (month - 1) as i32,
        year: (year - 1900) as i32,
        week_day: (days + 4).rem_euclid(7) as i32,
        year_day: (days - days_from_civil(year, 1, 1)) as i32,
        is_dst: zone.is_dst,
        utc_offset: zone.offset,
        zone: zone.pointer,
    }
}

fn days_from_civil(mut year: i64, month: i64, day: i64) -> i64 {
    year -= i64::from(month <= 2);
    let era = year.div_euclid(400);
    let year_of_era = year - era * 400;
    let adjusted_month = month + if month > 2 { -3 } else { 9 };
    let day_of_year = (153 * adjusted_month + 2) / 5 + day - 1;
    let day_of_era = year_of_era * 365 + year_of_era / 4 - year_of_era / 100 + day_of_year;
    era * 146_097 + day_of_era - 719_468
}

fn civil_from_days(days: i64) -> (i64, i64, i64) {
    let shifted_days = days + 719_468;
    let era = shifted_days.div_euclid(146_097);
    let day_of_era = shifted_days - era * 146_097;
    let year_of_era =
        (day_of_era - day_of_era / 1_460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let mut year = year_of_era + era * 400;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let month_prime = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * month_prime + 2) / 5 + 1;
    let month = month_prime + if month_prime < 10 { 3 } else { -9 };
    year += i64::from(month <= 2);
    (year, month, day)
}

fn zone_for_offset(offset: i64) -> ZoneInfo {
    match offset {
        0 => ZoneInfo {
            offset,
            is_dst: 0,
            pointer: UTC_ZONE,
        },
        3_600 => ZoneInfo {
            offset,
            is_dst: 0,
            pointer: CET_ZONE,
        },
        7_200 => ZoneInfo {
            offset,
            is_dst: 1,
            pointer: CEST_ZONE,
        },
        32_400 => ZoneInfo {
            offset,
            is_dst: 0,
            pointer: JST_ZONE,
        },
        -25_200 => ZoneInfo {
            offset,
            is_dst: 0,
            pointer: GMT_MINUS_7_ZONE,
        },
        _ => ZoneInfo {
            offset,
            is_dst: 0,
            pointer: GMT_ZONE,
        },
    }
}

fn zone_for_local_date(year: i64, month: i64, day: i32, hour: i32) -> ZoneInfo {
    match std::env::var("TZ").unwrap_or_default().as_str() {
        "Asia/Tokyo" => zone_for_offset(32_400),
        "Etc/GMT+7" => zone_for_offset(-25_200),
        "Europe/Paris" if paris_summer_time(year, month, i64::from(day), i64::from(hour)) => {
            zone_for_offset(7_200)
        }
        "Europe/Paris" => zone_for_offset(3_600),
        _ => zone_for_offset(0),
    }
}

fn zone_for_epoch(epoch: i64) -> ZoneInfo {
    let (year, month, day) = civil_from_days(epoch.div_euclid(86_400));
    let hour = (epoch.rem_euclid(86_400) / 3_600) as i32;
    zone_for_local_date(year, month, day as i32, hour)
}

fn paris_summer_time(year: i64, month: i64, day: i64, hour: i64) -> bool {
    if !(3..=10).contains(&month) {
        return false;
    }
    if month > 3 && month < 10 {
        return true;
    }
    if month == 3 {
        let transition = last_sunday(year, 3);
        day > transition || (day == transition && hour >= 2)
    } else {
        let transition = last_sunday(year, 10);
        day < transition || (day == transition && hour < 3)
    }
}

fn last_sunday(year: i64, month: i64) -> i64 {
    let next_month = if month == 12 {
        (year + 1, 1)
    } else {
        (year, month + 1)
    };
    let last_day = days_from_civil(next_month.0, next_month.1, 1) - 1;
    let week_day = (last_day + 4).rem_euclid(7);
    civil_from_days(last_day).2 - week_day
}

fn format_time(format: &[u8], time: BrokenDownTime, zone: &str) -> Vec<u8> {
    let expanded = expand_format(format);
    let mut output = Vec::with_capacity(expanded.len() + 32);
    let year = time.year + 1900;
    let month = time.month as usize;
    let weekday = time.week_day as usize;
    let mut index = 0;
    while index < expanded.len() {
        if expanded[index] != b'%' || index + 1 == expanded.len() {
            output.push(expanded[index]);
            index += 1;
            continue;
        }
        let directive = expanded[index + 1];
        index += 2;
        let text = match directive {
            b'%' => "%".to_owned(),
            b'a' => WEEKDAY_ABBREVIATIONS
                .get(weekday)
                .copied()
                .unwrap_or("")
                .to_owned(),
            b'A' => WEEKDAY_NAMES.get(weekday).copied().unwrap_or("").to_owned(),
            b'b' | b'h' => MONTH_ABBREVIATIONS
                .get(month)
                .copied()
                .unwrap_or("")
                .to_owned(),
            b'B' => MONTH_NAMES.get(month).copied().unwrap_or("").to_owned(),
            b'd' => format!("{:02}", time.month_day),
            b'e' => format!("{:2}", time.month_day),
            b'm' => format!("{:02}", time.month + 1),
            b'Y' => format!("{year:04}"),
            b'y' => format!("{:02}", year.rem_euclid(100)),
            b'C' => format!("{:02}", year.div_euclid(100)),
            b'H' => format!("{:02}", time.hour),
            b'I' => format!(
                "{:02}",
                if time.hour % 12 == 0 {
                    12
                } else {
                    time.hour % 12
                }
            ),
            b'M' => format!("{:02}", time.minute),
            b'S' => format!("{:02}", time.second),
            b'p' => if time.hour < 12 { "AM" } else { "PM" }.to_owned(),
            b'j' => format!("{:03}", time.year_day + 1),
            b'w' => time.week_day.to_string(),
            b'u' => (if time.week_day == 0 { 7 } else { time.week_day }).to_string(),
            b'z' => format_zone_offset(time.utc_offset),
            b'Z' => zone.to_owned(),
            b'n' => "\n".to_owned(),
            b't' => "\t".to_owned(),
            b's' => {
                let days =
                    days_from_civil(year as i64, time.month as i64 + 1, time.month_day as i64);
                (days * 86_400
                    + i64::from(time.hour) * 3_600
                    + i64::from(time.minute) * 60
                    + i64::from(time.second)
                    - time.utc_offset)
                    .to_string()
            }
            other => format!("%{}", char::from(other)),
        };
        output.extend_from_slice(text.as_bytes());
    }
    output
}

fn format_zone_offset(offset: i64) -> String {
    let sign = if offset < 0 { '-' } else { '+' };
    let absolute = offset.abs();
    format!("{sign}{:02}{:02}", absolute / 3_600, absolute % 3_600 / 60)
}

const WEEKDAY_ABBREVIATIONS: [&str; 7] = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const WEEKDAY_NAMES: [&str; 7] = [
    "Sunday",
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
];
const MONTH_ABBREVIATIONS: [&str; 12] = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
];
const MONTH_NAMES: [&str; 12] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
];

#[cfg(test)]
fn parse(input: &[u8], format: &[u8], parsed: &mut ParsedTime) -> Option<usize> {
    parse_with_names(input, format, parsed, None)
}

fn parse_with_names(
    input: &[u8],
    format: &[u8],
    parsed: &mut ParsedTime,
    localized: Option<&LocalizedNames>,
) -> Option<usize> {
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
                let (number, next) = match localized {
                    Some(names) => localized_name(input, input_index, &names.weekdays),
                    None => name(input, input_index, &WEEKDAYS),
                }?;
                parsed.week_day = Some(number as i32);
                input_index = next;
            }
            b'b' | b'B' | b'h' => {
                let (number, next) = match localized {
                    Some(names) => localized_name(input, input_index, &names.months),
                    None => name(input, input_index, &MONTHS),
                }?;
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
            name_prefix_end(input, index, candidate.as_bytes()).map(|end| (*value, end))
        })
        .max_by_key(|(_, end)| *end)
}

fn localized_name(
    input: &[u8],
    index: usize,
    names: &[(Vec<u8>, usize)],
) -> Option<(usize, usize)> {
    names
        .iter()
        .filter_map(|(candidate, value)| {
            name_prefix_end(input, index, candidate).map(|end| (*value, end))
        })
        .max_by_key(|(_, end)| *end)
}

fn name_prefix_end(input: &[u8], index: usize, candidate: &[u8]) -> Option<usize> {
    let remainder = input.get(index..)?;
    if remainder
        .get(..candidate.len())
        .is_some_and(|slice| slice.eq_ignore_ascii_case(candidate))
    {
        return Some(index + candidate.len());
    }

    let input_text = std::str::from_utf8(remainder).ok()?;
    let candidate_text = std::str::from_utf8(candidate).ok()?;
    let target: String = candidate_text
        .chars()
        .flat_map(char::to_lowercase)
        .collect();
    let mut folded = String::new();
    for (offset, character) in input_text.char_indices() {
        folded.extend(character.to_lowercase());
        if folded == target {
            return Some(index + offset + character.len_utf8());
        }
        if !target.starts_with(&folded) {
            return None;
        }
    }
    None
}

struct LocalizedNames {
    weekdays: Vec<(Vec<u8>, usize)>,
    months: Vec<(Vec<u8>, usize)>,
}

#[cfg(unix)]
fn localized_names(locale_name: &[u8]) -> Option<LocalizedNames> {
    if locale_name.is_empty() || locale_name.eq_ignore_ascii_case(b"C") || locale_name == b"POSIX" {
        return None;
    }
    let locale_name = CString::new(locale_name).ok()?;
    // Locale objects keep this lookup independent of process-global setlocale state.
    let locale = unsafe {
        libc::newlocale(
            libc::LC_TIME_MASK,
            locale_name.as_ptr(),
            std::ptr::null_mut(),
        )
    };
    if locale.is_null() {
        return None;
    }

    let mut weekdays = Vec::with_capacity(14);
    let mut months = Vec::with_capacity(24);
    for day in 0..7 {
        if let Some(name) = format_locale_name(locale, b"%A\0", day, 0) {
            weekdays.push((name, day));
        }
        if let Some(name) = format_locale_name(locale, b"%a\0", day, 0) {
            weekdays.push((name, day));
        }
    }
    for month in 0..12 {
        if let Some(name) = format_locale_name(locale, b"%B\0", 0, month) {
            months.push((name, month));
        }
        if let Some(name) = format_locale_name(locale, b"%b\0", 0, month) {
            months.push((name, month));
        }
    }
    unsafe { libc::freelocale(locale) };
    (!weekdays.is_empty() && !months.is_empty()).then_some(LocalizedNames { weekdays, months })
}

#[cfg(not(unix))]
fn localized_names(_locale_name: &[u8]) -> Option<LocalizedNames> {
    None
}

#[cfg(unix)]
fn format_locale_name(
    locale: libc::locale_t,
    format: &[u8],
    weekday: usize,
    month: usize,
) -> Option<Vec<u8>> {
    let format = CStr::from_bytes_with_nul(format).ok()?;
    let mut time: libc::tm = unsafe { std::mem::zeroed() };
    time.tm_wday = weekday as _;
    time.tm_mon = month as _;
    let mut buffer = [0 as libc::c_char; 128];
    let length = unsafe {
        libc::strftime_l(
            buffer.as_mut_ptr(),
            buffer.len(),
            format.as_ptr(),
            &time,
            locale,
        )
    };
    (length > 0).then(|| unsafe {
        std::slice::from_raw_parts(buffer.as_ptr().cast::<u8>(), length).to_vec()
    })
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
    use super::{
        ParsedTime, broken_down, civil_from_days, days_from_civil, expand_format, format_time,
        paris_summer_time, parse, zone_for_offset,
    };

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

    #[test]
    fn converts_epoch_seconds_and_formats_utc_dates() {
        assert_eq!(days_from_civil(2038, 1, 19), 24_855);
        assert_eq!(civil_from_days(24_855), (2038, 1, 19));
        let time = broken_down(2_147_483_648, zone_for_offset(0));
        assert_eq!(time.week_day, 2);
        assert_eq!(time.year_day, 18);
        let output = format_time(b"%A, %B %e, %Y", time, "UTC");
        assert_eq!(
            String::from_utf8(output).unwrap(),
            "Tuesday, January 19, 2038"
        );
    }

    #[test]
    fn identifies_the_paris_daylight_saving_period() {
        assert!(paris_summer_time(2025, 6, 21, 12));
        assert!(!paris_summer_time(2024, 11, 14, 23));
    }
}
