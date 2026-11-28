use std::io::{self, Write};

use unicorn_engine::{
    RegisterARM64::{SP, X0, X1, X2, X3, X9},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{
    executable::{STACK_ADDRESS, STACK_SIZE},
    libsystem::{RuntimeData, STDIN_SLOT},
    memory::{c_string_length, validate_buffer},
    unicorn_error,
};

pub const STACK_GUARD_ADDRESS: u64 = STDIN_SLOT + 32;
const ABORT_EXIT_STATUS: u8 = 134;
pub(crate) const EXIT_CALLBACK_LIMIT: usize = 256;

pub enum Termination {
    Normal(u8),
    Immediate(u8),
}

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let mut guard = [0; 8];
    getrandom::fill(&mut guard)
        .map_err(|error| format!("cannot initialize guest stack guard: {error}"))?;
    cpu.mem_write(STACK_GUARD_ADDRESS, &guard)
        .map_err(unicorn_error)
}

pub fn stack_probe(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let size = cpu.reg_read(X9).map_err(unicorn_error)?;
    let sp = cpu.reg_read(SP).map_err(unicorn_error)?;
    let bottom = sp
        .checked_sub(size)
        .filter(|bottom| *bottom >= STACK_ADDRESS && sp <= STACK_ADDRESS + STACK_SIZE)
        .ok_or("Darwin stack probe extends beyond the guest stack")?;
    validate_buffer(cpu, bottom, size, Prot::WRITE)
}

pub fn assertion(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let function = cpu.reg_read(X0).map_err(unicorn_error)?;
    let file = cpu.reg_read(X1).map_err(unicorn_error)?;
    let line = cpu.reg_read(X2).map_err(unicorn_error)? as i32;
    let expression = cpu.reg_read(X3).map_err(unicorn_error)?;
    let function = read_message(cpu, function)?;
    let file = read_message(cpu, file)?;
    let expression = read_message(cpu, expression)?;
    let mut stderr = io::stderr().lock();
    if function.is_empty() {
        writeln!(
            stderr,
            "Assertion failed: ({expression}), file {file}, line {line}."
        )
    } else {
        writeln!(
            stderr,
            "Assertion failed: ({expression}), function {function}, file {file}, line {line}."
        )
    }
    .map_err(|error| format!("cannot write guest assertion to stderr: {error}"))?;
    abort(cpu)
}

pub fn stack_fail(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    writeln!(io::stderr().lock(), "Stack protection failure in guest")
        .map_err(|error| format!("cannot write guest stack failure to stderr: {error}"))?;
    abort(cpu)
}

pub fn abort(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    terminate(cpu, Termination::Immediate(ABORT_EXIT_STATUS))
}

pub fn atexit(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let callback = cpu.reg_read(X0).map_err(unicorn_error)?;
    let callbacks = &mut cpu.get_data_mut().exit_callbacks;
    let status = if callback == 0 || callbacks.len() >= EXIT_CALLBACK_LIMIT {
        u64::from(u32::MAX)
    } else {
        callbacks.push(callback);
        0
    };
    cpu.reg_write(X0, status).map_err(unicorn_error)
}

pub fn exit(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let status = cpu.reg_read(X0).map_err(unicorn_error)? as u8;
    terminate(cpu, Termination::Normal(status))
}

pub fn immediate_exit(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let status = cpu.reg_read(X0).map_err(unicorn_error)? as u8;
    terminate(cpu, Termination::Immediate(status))
}

fn terminate(cpu: &mut Unicorn<'_, RuntimeData>, termination: Termination) -> Result<(), String> {
    cpu.get_data_mut().termination = Some(termination);
    cpu.emu_stop().map_err(unicorn_error)
}

fn read_message(cpu: &Unicorn<'_, RuntimeData>, address: u64) -> Result<String, String> {
    if address == 0 {
        return Ok(String::new());
    }
    let length = c_string_length(cpu, address, 4096)?;
    let mut bytes = vec![0; length as usize];
    if !bytes.is_empty() {
        cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    }
    Ok(String::from_utf8_lossy(&bytes).into_owned())
}
