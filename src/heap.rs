use std::collections::BTreeMap;

use unicorn_engine::{RegisterARM64, Unicorn, unicorn_const::Prot};

use crate::{PAGE_SIZE, errno, libsystem::RuntimeData, unicorn_error};

const HEAP_START: u64 = 0x6000_0000_0000;
const HEAP_SIZE: u64 = 64 * 1024 * 1024;
const ALIGNMENT: u64 = 16;

pub struct Heap {
    allocations: BTreeMap<u64, Allocation>,
    free_spans: BTreeMap<u64, u64>,
    initialized: bool,
}

#[derive(Clone, Copy)]
struct Allocation {
    requested: u64,
    span: u64,
}

impl Heap {
    fn find_space(&self, length: u64) -> Option<u64> {
        self.free_spans
            .iter()
            .find_map(|(&start, &span)| (span >= length).then_some(start))
    }

    fn reserve_span(&mut self, length: u64) -> Option<u64> {
        let start = self.find_space(length)?;
        let span = self.free_spans.remove(&start)?;
        if span > length {
            self.free_spans.insert(start + length, span - length);
        }
        Some(start)
    }

    fn shrink_allocation(&mut self, address: u64, requested: u64, span: u64) {
        let Some(allocation) = self.allocations.get_mut(&address) else {
            return;
        };
        let previous_span = allocation.span;
        allocation.requested = requested;
        allocation.span = span;
        if span < previous_span {
            self.release_span(address + span, previous_span - span);
        }
    }

    fn release_span(&mut self, mut start: u64, mut length: u64) {
        if let Some((&previous_start, &previous_length)) =
            self.free_spans.range(..start).next_back()
            && previous_start.checked_add(previous_length) == Some(start)
        {
            self.free_spans.remove(&previous_start);
            start = previous_start;
            length += previous_length;
        }

        if let Some((&next_start, &next_length)) = self.free_spans.range(start..).next()
            && start.checked_add(length) == Some(next_start)
        {
            self.free_spans.remove(&next_start);
            length += next_length;
        }

        self.free_spans.insert(start, length);
    }
}

impl Default for Heap {
    fn default() -> Self {
        Self {
            allocations: BTreeMap::new(),
            free_spans: BTreeMap::from([(HEAP_START, HEAP_SIZE)]),
            initialized: false,
        }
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
        cpu.get_data_mut()
            .heap
            .shrink_allocation(old_address, size, mapped);
        return return_pointer(cpu, old_address);
    }

    let address = allocate(cpu, size)?;
    if address != 0 {
        let length = previous.requested.min(size);
        let mut buffer = [0; PAGE_SIZE as usize];
        let mut offset = 0;
        let copy_result = (|| {
            while offset < length {
                let count = (length - offset).min(PAGE_SIZE) as usize;
                cpu.mem_read(old_address + offset, &mut buffer[..count])
                    .map_err(unicorn_error)?;
                cpu.mem_write(address + offset, &buffer[..count])
                    .map_err(unicorn_error)?;
                offset += count as u64;
            }
            Ok::<(), String>(())
        })();
        if let Err(error) = copy_result {
            release(cpu, address)?;
            return Err(error);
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
    let Some(mapped) = size.max(1).checked_next_multiple_of(ALIGNMENT) else {
        return Ok(0);
    };
    let Some(address) = cpu.get_data_mut().heap.reserve_span(mapped) else {
        return Ok(0);
    };
    if !cpu.get_data().heap.initialized {
        if let Err(error) = cpu.mem_map(HEAP_START, HEAP_SIZE, Prot::READ | Prot::WRITE) {
            cpu.get_data_mut().heap.release_span(address, mapped);
            return Err(unicorn_error(error));
        }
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
    let heap = &mut cpu.get_data_mut().heap;
    let allocation = heap
        .allocations
        .remove(&address)
        .ok_or("_free received an invalid heap pointer")?;
    heap.release_span(address, allocation.span);
    Ok(())
}

fn return_pointer(cpu: &mut Unicorn<'_, RuntimeData>, address: u64) -> Result<(), String> {
    if address == 0 {
        errno::set(cpu, errno::ENOMEM)?;
    }
    cpu.reg_write(RegisterARM64::X0, address)
        .map_err(unicorn_error)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn allocation_splits_free_span_and_reuses_low_address() {
        let mut heap = Heap::default();

        let first = heap.reserve_span(32).unwrap();
        let second = heap.reserve_span(16).unwrap();
        assert_eq!(first, HEAP_START);
        assert_eq!(second, HEAP_START + 32);
        assert_eq!(
            heap.free_spans,
            BTreeMap::from([(HEAP_START + 48, HEAP_SIZE - 48)])
        );

        heap.release_span(first, 32);
        assert_eq!(heap.reserve_span(16), Some(HEAP_START));
    }

    #[test]
    fn release_coalesces_both_neighbors() {
        let mut heap = Heap::default();
        let first = heap.reserve_span(16).unwrap();
        let middle = heap.reserve_span(16).unwrap();
        let last = heap.reserve_span(16).unwrap();

        heap.release_span(first, 16);
        heap.release_span(last, 16);
        heap.release_span(middle, 16);

        assert_eq!(heap.free_spans, BTreeMap::from([(HEAP_START, HEAP_SIZE)]));
    }

    #[test]
    fn shrinking_allocation_coalesces_released_tail_with_next_span() {
        let mut heap = Heap::default();
        let address = heap.reserve_span(48).unwrap();
        heap.allocations.insert(
            address,
            Allocation {
                requested: 48,
                span: 48,
            },
        );

        heap.shrink_allocation(address, 16, 16);

        assert_eq!(heap.allocations.get(&address).unwrap().requested, 16);
        assert_eq!(heap.allocations.get(&address).unwrap().span, 16);
        assert_eq!(
            heap.free_spans,
            BTreeMap::from([(HEAP_START + 16, HEAP_SIZE - 16)])
        );
    }

    #[test]
    fn exhaustion_and_failed_growth_keep_existing_allocation_owned() {
        let mut heap = Heap::default();
        let address = heap.reserve_span(16).unwrap();
        let allocation = Allocation {
            requested: 16,
            span: 16,
        };
        heap.allocations.insert(address, allocation);
        assert_eq!(heap.reserve_span(HEAP_SIZE - 16), Some(HEAP_START + 16));

        assert_eq!(heap.reserve_span(16), None);
        assert_eq!(
            heap.allocations.get(&address).unwrap().requested,
            allocation.requested
        );
        assert_eq!(
            heap.allocations.get(&address).unwrap().span,
            allocation.span
        );
    }
}
