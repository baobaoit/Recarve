use std::collections::BTreeMap;

use unicorn_engine::{RegisterARM64, Unicorn, unicorn_const::Prot};

use crate::{PAGE_SIZE, errno, libsystem::RuntimeData, unicorn_error};

const HEAP_START: u64 = 0x6000_0000_0000;
const HEAP_SIZE: u64 = 64 * 1024 * 1024;
const ALIGNMENT: u64 = 16;
const HEAP_END: u64 = HEAP_START + HEAP_SIZE;

#[derive(Default)]
pub struct Heap {
    allocations: BTreeMap<u64, Allocation>,
    initialized: bool,
}

#[derive(Clone, Copy)]
struct Allocation {
    requested: u64,
    span: u64,
}

impl Heap {
    fn find_space(&self, length: u64) -> Option<u64> {
        diagnostic_scope!("allocation.find_space", "allocation");
        let mut address = HEAP_START;
        for (&start, allocation) in &self.allocations {
            if start - address >= length {
                return Some(address);
            }
            address = start + allocation.span;
        }
        (HEAP_END - address >= length).then_some(address)
    }
}

pub fn malloc(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let size = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let address = allocate(cpu, size)?;
    return_pointer(cpu, address)
}

pub fn calloc(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let count = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let size = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    let Some(total) = count.checked_mul(size) else {
        return return_pointer(cpu, 0);
    };
    let address = allocate(cpu, total)?;
    if address != 0 {
        diagnostic_scope!("allocation.zero", "guest_memory");
        let zeroes = [0; PAGE_SIZE as usize];
        let mut offset = 0;
        while offset < total {
            let count = (total - offset).min(PAGE_SIZE) as usize;
            cpu.mem_write(address + offset, &zeroes[..count])
                .map_err(unicorn_error)?;
            offset += count as u64;
        }
    }
    return_pointer(cpu, address)
}

pub fn realloc(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let old_address = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    let size = cpu.reg_read(RegisterARM64::X1).map_err(unicorn_error)?;
    if old_address == 0 {
        let address = allocate(cpu, size)?;
        return return_pointer(cpu, address);
    }
    let previous = *cpu
        .get_data()
        .heap
        .allocations
        .get(&old_address)
        .ok_or("_realloc received an invalid heap pointer")?;
    if let Some(mapped) = size.max(1).checked_next_multiple_of(ALIGNMENT)
        && mapped <= previous.span
    {
        cpu.get_data_mut().heap.allocations.insert(
            old_address,
            Allocation {
                requested: size,
                span: mapped,
            },
        );
        return return_pointer(cpu, old_address);
    }

    let address = allocate(cpu, size)?;
    if address != 0 {
        diagnostic_scope!("allocation.resize_copy", "guest_memory");
        let length = previous.requested.min(size);
        let mut buffer = [0; PAGE_SIZE as usize];
        let mut offset = 0;
        while offset < length {
            let count = (length - offset).min(PAGE_SIZE) as usize;
            cpu.mem_read(old_address + offset, &mut buffer[..count])
                .map_err(unicorn_error)?;
            cpu.mem_write(address + offset, &buffer[..count])
                .map_err(unicorn_error)?;
            offset += count as u64;
        }
        release(cpu, old_address)?;
    }
    return_pointer(cpu, address)
}

pub fn free(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(RegisterARM64::X0).map_err(unicorn_error)?;
    if address != 0 {
        release(cpu, address)?;
    }
    Ok(())
}

pub(crate) fn allocate(cpu: &mut Unicorn<'_, RuntimeData>, size: u64) -> Result<u64, String> {
    diagnostic_scope!("allocation.reserve", "allocation");
    let Some(mapped) = size.max(1).checked_next_multiple_of(ALIGNMENT) else {
        return Ok(0);
    };
    let Some(address) = cpu.get_data().heap.find_space(mapped) else {
        return Ok(0);
    };
    if !cpu.get_data().heap.initialized {
        diagnostic_scope!("mapping.heap", "mapping");
        cpu.mem_map(HEAP_START, HEAP_SIZE, Prot::READ | Prot::WRITE)
            .map_err(unicorn_error)?;
        cpu.get_data_mut().heap.initialized = true;
    }
    cpu.get_data_mut().heap.allocations.insert(
        address,
        Allocation {
            requested: size,
            span: mapped,
        },
    );
    Ok(address)
}

fn release(cpu: &mut Unicorn<'_, RuntimeData>, address: u64) -> Result<(), String> {
    diagnostic_scope!("allocation.release", "allocation");
    cpu.get_data_mut()
        .heap
        .allocations
        .remove(&address)
        .ok_or("_free received an invalid heap pointer")?;
    Ok(())
}

fn return_pointer(cpu: &mut Unicorn<'_, RuntimeData>, address: u64) -> Result<(), String> {
    if address == 0 {
        errno::set(cpu, errno::ENOMEM)?;
    }
    cpu.reg_write(RegisterARM64::X0, address)
        .map_err(unicorn_error)
}
