use crate::{errno, libsystem::RuntimeData, memory::validate_buffer, unicorn_error};
use std::collections::BTreeSet;
use unicorn_engine::{
    RegisterARM64::{PC, X0, X1, X16},
    Unicorn,
    unicorn_const::Prot,
};

#[derive(Default)]
pub struct ThreadState {
    once: BTreeSet<u64>,
    keys: Vec<u64>,
    trampoline: u64,
}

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
    Ok(())
}

pub fn once(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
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
