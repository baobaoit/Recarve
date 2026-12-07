use unicorn_engine::{
    RegisterARM64::{X0, X1, X2, X3},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{PAGE_SIZE, libsystem::RuntimeData, unicorn_error};

const CHUNK: usize = PAGE_SIZE as usize;
const MAX_RANGE: u64 = 64 * 1024 * 1024;

#[cfg(feature = "memory-region-cache-trial")]
type RegionSnapshot = std::rc::Rc<[unicorn_engine::unicorn_const::MemRegion]>;

#[cfg(feature = "memory-region-cache-trial")]
#[derive(Default)]
pub(crate) struct RegionCache(std::cell::RefCell<Option<RegionSnapshot>>);

#[cfg(feature = "memory-region-cache-trial")]
impl RegionCache {
    pub(crate) fn invalidate(&mut self) {
        *self.0.get_mut() = None;
    }

    fn snapshot(&self, cpu: &Unicorn<'_, RuntimeData>) -> Result<RegionSnapshot, String> {
        let mut cache = self.0.borrow_mut();
        if let Some(snapshot) = cache.as_ref() {
            return Ok(snapshot.clone());
        }
        let snapshot: RegionSnapshot = cpu.mem_regions().map_err(unicorn_error)?.into();
        *cache = Some(snapshot.clone());
        Ok(snapshot)
    }
}

pub fn string_span(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let input = cpu.reg_read(X0).map_err(unicorn_error)?;
    let accept = cpu.reg_read(X1).map_err(unicorn_error)?;
    let mut accepted = [false; 256];
    for byte in read_string(cpu, accept)?
        .into_iter()
        .take_while(|&byte| byte != 0)
    {
        accepted[usize::from(byte)] = true;
    }
    let count = read_string(cpu, input)?
        .into_iter()
        .take_while(|&byte| accepted[usize::from(byte)])
        .count();
    cpu.reg_write(X0, count as u64).map_err(unicorn_error)
}

pub fn copy(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    diagnostic_scope!("guest_memory.copy", "guest_memory");
    let dest = cpu.reg_read(X0).map_err(unicorn_error)?;
    let src = cpu.reg_read(X1).map_err(unicorn_error)?;
    let length = cpu.reg_read(X2).map_err(unicorn_error)?;
    validate_buffer(cpu, src, length, Prot::READ)?;
    validate_buffer(cpu, dest, length, Prot::WRITE)?;
    let copy_backwards = dest > src && dest - src < length;
    let mut buffer = [0; CHUNK];
    let mut copied = 0;
    while copied < length {
        let count = (length - copied).min(CHUNK as u64);
        let offset = if copy_backwards {
            length - copied - count
        } else {
            copied
        };
        let bytes = &mut buffer[..count as usize];
        cpu.mem_read(src + offset, bytes).map_err(unicorn_error)?;
        cpu.mem_write(dest + offset, bytes).map_err(unicorn_error)?;
        copied += count;
    }
    // x0 still holds the destination pointer.
    Ok(())
}

pub fn checked_copy(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let length = cpu.reg_read(X2).map_err(unicorn_error)?;
    let capacity = cpu.reg_read(X3).map_err(unicorn_error)?;
    if length > capacity {
        return Err("__memcpy_chk size exceeds the destination capacity".into());
    }
    copy(cpu)
}

pub fn set(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let dest = cpu.reg_read(X0).map_err(unicorn_error)?;
    let value = cpu.reg_read(X1).map_err(unicorn_error)? as u8;
    let length = cpu.reg_read(X2).map_err(unicorn_error)?;
    fill(cpu, dest, value, length)
}

pub fn zero(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let dest = cpu.reg_read(X0).map_err(unicorn_error)?;
    let length = cpu.reg_read(X1).map_err(unicorn_error)?;
    fill(cpu, dest, 0, length)
}

fn fill(
    cpu: &mut Unicorn<'_, RuntimeData>,
    dest: u64,
    value: u8,
    length: u64,
) -> Result<(), String> {
    diagnostic_scope!("guest_memory.fill", "guest_memory");
    validate_buffer(cpu, dest, length, Prot::WRITE)?;
    let buffer = [value; CHUNK];
    let mut offset = 0;
    while offset < length {
        let count = (length - offset).min(CHUNK as u64);
        cpu.mem_write(dest + offset, &buffer[..count as usize])
            .map_err(unicorn_error)?;
        offset += count;
    }
    Ok(())
}

pub fn compare(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let lhs = cpu.reg_read(X0).map_err(unicorn_error)?;
    let rhs = cpu.reg_read(X1).map_err(unicorn_error)?;
    let length = cpu.reg_read(X2).map_err(unicorn_error)?;
    validate_buffer(cpu, lhs, length, Prot::READ)?;
    validate_buffer(cpu, rhs, length, Prot::READ)?;
    let mut lhs_bytes = [0; CHUNK];
    let mut rhs_bytes = [0; CHUNK];
    let mut offset = 0;
    while offset < length {
        let count = (length - offset).min(CHUNK as u64) as usize;
        cpu.mem_read(lhs + offset, &mut lhs_bytes[..count])
            .map_err(unicorn_error)?;
        cpu.mem_read(rhs + offset, &mut rhs_bytes[..count])
            .map_err(unicorn_error)?;
        if let Some((&a, &b)) = lhs_bytes[..count]
            .iter()
            .zip(&rhs_bytes[..count])
            .find(|(a, b)| a != b)
        {
            let result = i32::from(a) - i32::from(b);
            return cpu
                .reg_write(X0, u64::from(result as u32))
                .map_err(unicorn_error);
        }
        offset += count as u64;
    }
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}

pub fn string_length(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let length = c_string_length(cpu, address, MAX_RANGE)?;
    cpu.reg_write(X0, length).map_err(unicorn_error)
}

pub fn c_string_length(
    cpu: &Unicorn<'_, RuntimeData>,
    address: u64,
    limit: u64,
) -> Result<u64, String> {
    diagnostic_scope!("guest_memory.scan_string", "guest_memory");
    #[cfg(not(feature = "memory-region-cache-trial"))]
    let regions = cpu.mem_regions().map_err(unicorn_error)?;
    #[cfg(feature = "memory-region-cache-trial")]
    let regions = cpu.get_data().memory_regions.snapshot(cpu)?;
    let mut buffer = [0; CHUNK];
    let mut length = 0;
    while length < limit {
        let cursor = address
            .checked_add(length)
            .ok_or("strlen address overflows")?;
        let region = regions
            .iter()
            .find(|region| {
                region.begin <= cursor
                    && cursor <= region.end
                    && region.perms & Prot::READ.0 as u32 != 0
            })
            .ok_or("strlen reached unreadable guest memory")?;
        let count = (region.end - cursor).min(CHUNK as u64 - 1) + 1;
        let count = count.min(limit - length) as usize;
        let bytes = &mut buffer[..count];
        cpu.mem_read(cursor, bytes).map_err(unicorn_error)?;
        if let Some(end) = bytes.iter().position(|byte| *byte == 0) {
            return Ok(length + end as u64);
        }
        length += count as u64;
    }
    Err(format!("C string exceeded the {limit}-byte scan limit"))
}

pub fn validate_buffer(
    cpu: &Unicorn<'_, RuntimeData>,
    address: u64,
    count: u64,
    permission: Prot,
) -> Result<(), String> {
    diagnostic_scope!("guest_memory.validate", "guest_memory");
    if count == 0 {
        return Ok(());
    }
    if count > MAX_RANGE {
        return Err("buffer exceeds the 64 MiB limit".into());
    }
    let end = address
        .checked_add(count - 1)
        .ok_or("buffer address overflows")?;
    #[cfg(not(feature = "memory-region-cache-trial"))]
    let regions = cpu.mem_regions().map_err(unicorn_error)?;
    #[cfg(feature = "memory-region-cache-trial")]
    let regions = cpu.get_data().memory_regions.snapshot(cpu)?;
    let mut cursor = address;
    loop {
        let region = regions
            .iter()
            .find(|region| {
                region.begin <= cursor
                    && cursor <= region.end
                    && region.perms & permission.0 as u32 != 0
            })
            .ok_or("buffer references guest memory without the required permission")?;
        if region.end >= end {
            return Ok(());
        }
        cursor = region.end + 1;
    }
}

pub(crate) fn read_string(cpu: &Unicorn<'_, RuntimeData>, address: u64) -> Result<Vec<u8>, String> {
    let length = c_string_length(cpu, address, MAX_RANGE)?;
    let mut data = vec![0; length as usize + 1];
    cpu.mem_read(address, &mut data).map_err(unicorn_error)?;
    Ok(data)
}

pub fn duplicate_string(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let input = cpu.reg_read(X0).map_err(unicorn_error)?;
    let data = read_string(cpu, input)?;
    let address = crate::heap::allocate(cpu, data.len() as u64)?;
    if address == 0 {
        crate::errno::set(cpu, crate::errno::ENOMEM)?;
    } else {
        cpu.mem_write(address, &data).map_err(unicorn_error)?;
    }
    cpu.reg_write(X0, address).map_err(unicorn_error)
}

pub fn copy_string(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let destination = cpu.reg_read(X0).map_err(unicorn_error)?;
    let source = cpu.reg_read(X1).map_err(unicorn_error)?;
    let data = read_string(cpu, source)?;
    validate_buffer(cpu, destination, data.len() as u64, Prot::WRITE)?;
    cpu.mem_write(destination, &data).map_err(unicorn_error)
}

pub fn compare_strings(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let lhs = read_string(cpu, cpu.reg_read(X0).map_err(unicorn_error)?)?;
    let rhs = read_string(cpu, cpu.reg_read(X1).map_err(unicorn_error)?)?;
    let difference = lhs
        .iter()
        .zip(rhs)
        .find_map(|(&a, b)| (a != b).then_some(i32::from(a) - i32::from(b)))
        .unwrap_or(0);
    cpu.reg_write(X0, u64::from(difference as u32))
        .map_err(unicorn_error)
}

pub fn find_string_byte(cpu: &mut Unicorn<'_, RuntimeData>, reverse: bool) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let byte = cpu.reg_read(X1).map_err(unicorn_error)? as u8;
    let data = read_string(cpu, address)?;
    let position = if reverse {
        data.iter().rposition(|&b| b == byte)
    } else {
        data.iter().position(|&b| b == byte)
    };
    let result = position.map_or(0, |index| address + index as u64);
    cpu.reg_write(X0, result).map_err(unicorn_error)
}

pub(crate) fn read_byte(cpu: &Unicorn<'_, RuntimeData>, address: u64) -> Result<u8, String> {
    let mut byte = [0];
    validate_buffer(cpu, address, 1, Prot::READ)?;
    cpu.mem_read(address, &mut byte).map_err(unicorn_error)?;
    Ok(byte[0])
}

pub fn compare_string_prefix(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let lhs = cpu.reg_read(X0).map_err(unicorn_error)?;
    let rhs = cpu.reg_read(X1).map_err(unicorn_error)?;
    let count = cpu.reg_read(X2).map_err(unicorn_error)?;
    for offset in 0..count.min(MAX_RANGE) {
        let a = read_byte(
            cpu,
            lhs.checked_add(offset).ok_or("strncmp address overflow")?,
        )?;
        let b = read_byte(
            cpu,
            rhs.checked_add(offset).ok_or("strncmp address overflow")?,
        )?;
        if a != b || a == 0 {
            let difference = i32::from(a) - i32::from(b);
            return cpu
                .reg_write(X0, u64::from(difference as u32))
                .map_err(unicorn_error);
        }
    }
    if count > MAX_RANGE {
        return Err("strncmp exceeded the 64 MiB scan limit".into());
    }
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}

fn read_range(
    cpu: &Unicorn<'_, RuntimeData>,
    address: u64,
    length: u64,
) -> Result<Vec<u8>, String> {
    diagnostic_scope!("guest_memory.read", "guest_memory");
    validate_buffer(cpu, address, length, Prot::READ)?;
    let mut data = vec![0; length as usize];
    if length != 0 {
        cpu.mem_read(address, &mut data).map_err(unicorn_error)?;
    }
    Ok(data)
}

pub fn find_byte(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let byte = cpu.reg_read(X1).map_err(unicorn_error)? as u8;
    let count = cpu.reg_read(X2).map_err(unicorn_error)?;
    let data = read_range(cpu, address, count)?;
    let result = data
        .iter()
        .position(|&element| element == byte)
        .map_or(0, |offset| address + offset as u64);
    cpu.reg_write(X0, result).map_err(unicorn_error)
}

pub fn find_subslice(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let count = cpu.reg_read(X1).map_err(unicorn_error)?;
    let needle_address = cpu.reg_read(X2).map_err(unicorn_error)?;
    let needle_count = cpu.reg_read(X3).map_err(unicorn_error)?;
    let result = if needle_count == 0 {
        address
    } else if needle_count > count {
        0
    } else {
        let data = read_range(cpu, address, count)?;
        let needle = read_range(cpu, needle_address, needle_count)?;
        data.windows(needle.len())
            .position(|window| window == needle)
            .map_or(0, |offset| address + offset as u64)
    };
    cpu.reg_write(X0, result).map_err(unicorn_error)
}
