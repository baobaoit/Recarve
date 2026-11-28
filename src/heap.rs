use std::collections::BTreeMap;

use unicorn_engine::{RegisterARM64, Unicorn, unicorn_const::Prot};

use crate::{PAGE_SIZE, errno, libsystem::RuntimeData, unicorn_error};

const HEAP_START: u64 = 0x6000_0000_0000;
const HEAP_SIZE: u64 = 64 * 1024 * 1024;
const HEAP_END: u64 = HEAP_START + HEAP_SIZE;

#[derive(Default)]
pub struct Heap {
    allocations: BTreeMap<u64, Allocation>,
}

#[derive(Clone, Copy)]
struct Allocation {
    requested: u64,
    mapped: u64,
}

impl Heap {
    fn find_space(&self, length: u64) -> Option<u64> {
        let mut address = HEAP_START;
        for (&start, allocation) in &self.allocations {
            if start - address >= length {
                return Some(address);
            }
            address = start + allocation.mapped;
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
    let address = match count.checked_mul(size) {
        Some(total) => allocate(cpu, total)?,
        None => 0,
    };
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
    if let Some(mapped) = size.max(1).checked_next_multiple_of(PAGE_SIZE)
        && mapped <= previous.mapped
    {
        if mapped < previous.mapped {
            cpu.mem_unmap(old_address + mapped, previous.mapped - mapped)
                .map_err(unicorn_error)?;
        }
        cpu.get_data_mut().heap.allocations.insert(
            old_address,
            Allocation {
                requested: size,
                mapped,
            },
        );
        return return_pointer(cpu, old_address);
    }

    let address = allocate(cpu, size)?;
    if address != 0 {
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

fn allocate(cpu: &mut Unicorn<'_, RuntimeData>, size: u64) -> Result<u64, String> {
    let Some(mapped) = size.max(1).checked_next_multiple_of(PAGE_SIZE) else {
        return Ok(0);
    };
    let Some(address) = cpu.get_data().heap.find_space(mapped) else {
        return Ok(0);
    };
    // Unicorn initializes newly mapped anonymous memory to zero.
    cpu.mem_map(address, mapped, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    cpu.get_data_mut().heap.allocations.insert(
        address,
        Allocation {
            requested: size,
            mapped,
        },
    );
    Ok(address)
}

fn release(cpu: &mut Unicorn<'_, RuntimeData>, address: u64) -> Result<(), String> {
    let length = cpu
        .get_data()
        .heap
        .allocations
        .get(&address)
        .ok_or("_free received an invalid heap pointer")?
        .mapped;
    cpu.mem_unmap(address, length).map_err(unicorn_error)?;
    cpu.get_data_mut().heap.allocations.remove(&address);
    Ok(())
}

fn return_pointer(cpu: &mut Unicorn<'_, RuntimeData>, address: u64) -> Result<(), String> {
    if address == 0 {
        errno::set(cpu, errno::ENOMEM)?;
    }
    cpu.reg_write(RegisterARM64::X0, address)
        .map_err(unicorn_error)
}
