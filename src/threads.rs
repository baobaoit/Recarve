use crate::{errno, libsystem::RuntimeData, memory::validate_buffer, unicorn_error};
use std::collections::{BTreeMap, BTreeSet};
use unicorn_engine::{
    RegisterARM64::{PC, X0, X1, X2, X3, X16},
    Unicorn,
    unicorn_const::Prot,
};

#[derive(Default)]
pub struct ThreadState {
    once: BTreeSet<u64>,
    keys: Vec<u64>,
    trampoline: u64,
    create_return: u64,
    next_handle: u64,
    pending: Option<PendingThread>,
    finished: BTreeMap<u64, u64>,
}

#[derive(Clone, Copy)]
struct PendingThread {
    handle: u64,
    caller_return: u64,
}

const THREAD_HANDLE_BASE: u64 = 0x7fff_0000_0000;
const THREAD_RETURN_OFFSET: u64 = 0x20;
const ARM64_RET: u32 = 0xd65f_03c0;

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>, address: u64) -> Result<(), String> {
    // Save LR, call the guest initializer, restore LR and return zero to pthread_once's caller.
    let code = [
        0xa9bf7bfd_u32,
        0xd63f0200,
        0xa8c17bfd,
        0x52800000,
        0xd65f03c0,
    ];
    let bytes: Vec<u8> = code.into_iter().flat_map(u32::to_le_bytes).collect();
    cpu.mem_write(address, &bytes).map_err(unicorn_error)?;
    cpu.get_data_mut().threads.trampoline = address;
    let create_return = address + THREAD_RETURN_OFFSET;
    cpu.mem_write(create_return, &ARM64_RET.to_le_bytes())
        .map_err(unicorn_error)?;
    cpu.add_code_hook(create_return, create_return, |cpu, _, _| {
        if let Err(error) = finish_created_thread(cpu) {
            cpu.get_data_mut().bridge_error = Some(error);
            let _ = cpu.emu_stop();
        }
    })
    .map_err(unicorn_error)?;
    cpu.get_data_mut().threads.create_return = create_return;
    Ok(())
}

pub fn create(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    diagnostic_scope!("pthread.create", "bridge");
    let thread_pointer = cpu.reg_read(X0).map_err(unicorn_error)?;
    let routine = cpu.reg_read(X2).map_err(unicorn_error)?;
    let argument = cpu.reg_read(X3).map_err(unicorn_error)?;
    if thread_pointer == 0 || routine == 0 {
        return cpu
            .reg_write(X0, errno::EINVAL as u64)
            .map_err(unicorn_error);
    }
    if validate_buffer(cpu, thread_pointer, 8, Prot::WRITE).is_err()
        || validate_buffer(cpu, routine, 4, Prot::EXEC).is_err()
    {
        return cpu
            .reg_write(X0, errno::EFAULT as u64)
            .map_err(unicorn_error);
    }
    if cpu.get_data().threads.pending.is_some() {
        return cpu.reg_write(X0, 35).map_err(unicorn_error); // EAGAIN.
    }

    let caller_return = cpu
        .reg_read(unicorn_engine::RegisterARM64::LR)
        .map_err(unicorn_error)?;
    let thread_state = &mut cpu.get_data_mut().threads;
    thread_state.next_handle = thread_state.next_handle.wrapping_add(1).max(1);
    let handle = THREAD_HANDLE_BASE + thread_state.next_handle * 8;
    thread_state.pending = Some(PendingThread {
        handle,
        caller_return,
    });
    cpu.mem_write(thread_pointer, &handle.to_le_bytes())
        .map_err(unicorn_error)?;
    cpu.reg_write(X0, argument).map_err(unicorn_error)?;
    let return_address = cpu.get_data().threads.create_return;
    cpu.reg_write(unicorn_engine::RegisterARM64::LR, return_address)
        .map_err(unicorn_error)?;
    cpu.reg_write(PC, routine).map_err(unicorn_error)
}

fn finish_created_thread(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    diagnostic_scope!("pthread.continue", "bridge");
    let result = cpu.reg_read(X0).map_err(unicorn_error)?;
    let pending = cpu
        .get_data_mut()
        .threads
        .pending
        .take()
        .ok_or("pthread_create returned without a pending thread")?;
    cpu.get_data_mut()
        .threads
        .finished
        .insert(pending.handle, result);
    cpu.reg_write(unicorn_engine::RegisterARM64::LR, pending.caller_return)
        .map_err(unicorn_error)?;
    cpu.reg_write(X0, 0).map_err(unicorn_error)?;
    cpu.reg_write(PC, pending.caller_return)
        .map_err(unicorn_error)
}

pub fn join(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let handle = cpu.reg_read(X0).map_err(unicorn_error)?;
    let result_pointer = cpu.reg_read(X1).map_err(unicorn_error)?;
    if result_pointer != 0 && validate_buffer(cpu, result_pointer, 8, Prot::WRITE).is_err() {
        return cpu
            .reg_write(X0, errno::EFAULT as u64)
            .map_err(unicorn_error);
    }
    let Some(result) = cpu.get_data_mut().threads.finished.remove(&handle) else {
        return cpu.reg_write(X0, 3).map_err(unicorn_error); // ESRCH.
    };
    if result_pointer != 0 {
        cpu.mem_write(result_pointer, &result.to_le_bytes())
            .map_err(unicorn_error)?;
    }
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}

pub fn once(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    diagnostic_scope!("pthread.once", "bridge");
    let control = cpu.reg_read(X0).map_err(unicorn_error)?;
    let routine = cpu.reg_read(X1).map_err(unicorn_error)?;
    validate_buffer(cpu, control, 8, Prot::WRITE)?;
    if !cpu.get_data_mut().threads.once.insert(control) {
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    }
    let trampoline = cpu.get_data().threads.trampoline;
    cpu.reg_write(X16, routine).map_err(unicorn_error)?;
    cpu.reg_write(PC, trampoline).map_err(unicorn_error)
}

pub fn key_create(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    validate_buffer(cpu, address, 8, Prot::WRITE)?;
    let key = cpu.get_data().threads.keys.len() as u64;
    if key >= 512 {
        return cpu.reg_write(X0, 35).map_err(unicorn_error); // EAGAIN.
    }
    cpu.mem_write(address, &key.to_le_bytes())
        .map_err(unicorn_error)?;
    cpu.get_data_mut().threads.keys.push(0);
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}

pub fn get_specific(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let key = cpu.reg_read(X0).map_err(unicorn_error)? as usize;
    let value = cpu.get_data().threads.keys.get(key).copied().unwrap_or(0);
    cpu.reg_write(X0, value).map_err(unicorn_error)
}

pub fn set_specific(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let key = cpu.reg_read(X0).map_err(unicorn_error)? as usize;
    let value = cpu.reg_read(X1).map_err(unicorn_error)?;
    let result = if let Some(slot) = cpu.get_data_mut().threads.keys.get_mut(key) {
        *slot = value;
        0
    } else {
        errno::EINVAL as u64
    };
    cpu.reg_write(X0, result).map_err(unicorn_error)
}
