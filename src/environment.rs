use unicorn_engine::{
    RegisterARM64::{X0, X1, X2},
    Unicorn,
    unicorn_const::Prot,
};

use crate::{
    PAGE_SIZE, errno,
    libsystem::{RuntimeData, STDIN_SLOT},
    memory::c_string_length,
    unicorn_error,
};

pub const ENVIRON_ADDRESS: u64 = STDIN_SLOT - 32 * PAGE_SIZE;
const CAPACITY: u64 = 64 * 1024;
const TABLE_ADDRESS: u64 = ENVIRON_ADDRESS + 8;

#[derive(Clone, Default)]
pub struct Environment {
    entries: Vec<Entry>,
}

#[derive(Clone)]
struct Entry {
    name: Vec<u8>,
    value: Vec<u8>,
}

impl Entry {
    fn byte_len(&self) -> usize {
        self.name.len() + self.value.len() + 2
    }
}

impl Environment {
    pub fn get(&self, name: &[u8]) -> Option<&[u8]> {
        self.entries
            .iter()
            .find(|entry| entry.name == name)
            .map(|entry| entry.value.as_slice())
    }

    pub fn time_locale(&self) -> &[u8] {
        [b"LC_ALL".as_slice(), b"LC_TIME", b"LANG"]
            .into_iter()
            .filter_map(|name| self.get(name))
            .find(|value| !value.is_empty())
            .unwrap_or(b"C")
    }
}

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    cpu.mem_map(ENVIRON_ADDRESS, CAPACITY, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)?;
    cpu.mem_write(ENVIRON_ADDRESS, &TABLE_ADDRESS.to_le_bytes())
        .map_err(unicorn_error)?;
    let environment = Environment {
        entries: std::env::var("RECARVE_GUEST_ENV")
            .unwrap_or_default()
            .split(',')
            .filter(|name| !name.is_empty() && !name.contains(['=', '\0']))
            .filter_map(|name| {
                let value = std::env::var_os(name)?;
                #[cfg(windows)]
                let value = if name == "HOME" {
                    crate::path::windows_guest_path_with_root(
                        &value.to_string_lossy(),
                        cpu.get_data().windows_root.is_some(),
                    )
                    .into_os_string()
                } else {
                    value
                };
                Some(Entry {
                    name: name.as_bytes().to_vec(),
                    value: value.as_encoded_bytes().to_vec(),
                })
            })
            .collect(),
    };
    publish(cpu, environment)
}

pub fn getenv(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let name = read_string(cpu, cpu.reg_read(X0).map_err(unicorn_error)?)?;
    let entries = &cpu.get_data().environment.entries;
    let mut address = TABLE_ADDRESS + table_size(entries.len()) as u64;
    for entry in entries {
        if entry.name == name {
            return cpu
                .reg_write(X0, address + entry.name.len() as u64 + 1)
                .map_err(unicorn_error);
        }
        address += entry.byte_len() as u64;
    }
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}

pub fn setenv(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let name = read_string(cpu, cpu.reg_read(X0).map_err(unicorn_error)?)?;
    if name.is_empty() || name.contains(&b'=') {
        return fail(cpu, errno::EINVAL);
    }
    let overwrite = cpu.reg_read(X2).map_err(unicorn_error)? as i32 != 0;
    let mut environment = cpu.get_data().environment.clone();
    let existing = environment
        .entries
        .iter()
        .position(|entry| entry.name == name);
    if existing.is_some() && !overwrite {
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    }
    let value = read_string(cpu, cpu.reg_read(X1).map_err(unicorn_error)?)?;
    let entry = Entry { name, value };
    if let Some(index) = existing {
        environment.entries[index] = entry;
    } else {
        environment.entries.push(entry);
    }
    publish(cpu, environment)
}

pub fn unsetenv(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let name = read_string(cpu, cpu.reg_read(X0).map_err(unicorn_error)?)?;
    if name.is_empty() || name.contains(&b'=') {
        return fail(cpu, errno::EINVAL);
    }
    let mut environment = cpu.get_data().environment.clone();
    let Some(index) = environment
        .entries
        .iter()
        .position(|entry| entry.name == name)
    else {
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    };
    environment.entries.remove(index);
    publish(cpu, environment)
}

fn table_size(count: usize) -> usize {
    (count + 1) * 8
}

fn publish(cpu: &mut Unicorn<'_, RuntimeData>, environment: Environment) -> Result<(), String> {
    let table_size = table_size(environment.entries.len());
    let total = table_size
        + environment
            .entries
            .iter()
            .map(Entry::byte_len)
            .sum::<usize>();
    if total as u64 > CAPACITY - 8 {
        return fail(cpu, errno::ENOMEM);
    }
    let mut data = vec![0; table_size];
    for (index, entry) in environment.entries.iter().enumerate() {
        let address = TABLE_ADDRESS + data.len() as u64;
        data[index * 8..(index + 1) * 8].copy_from_slice(&address.to_le_bytes());
        data.extend_from_slice(&entry.name);
        data.push(b'=');
        data.extend_from_slice(&entry.value);
        data.push(0);
    }
    cpu.mem_write(TABLE_ADDRESS, &data).map_err(unicorn_error)?;
    cpu.get_data_mut().environment = environment;
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}

fn fail(cpu: &mut Unicorn<'_, RuntimeData>, value: i32) -> Result<(), String> {
    errno::set(cpu, value)?;
    cpu.reg_write(X0, u64::from(u32::MAX))
        .map_err(unicorn_error)
}

fn read_string(cpu: &Unicorn<'_, RuntimeData>, address: u64) -> Result<Vec<u8>, String> {
    let length = c_string_length(cpu, address, CAPACITY)?;
    let mut bytes = vec![0; length as usize];
    if length != 0 {
        cpu.mem_read(address, &mut bytes).map_err(unicorn_error)?;
    }
    Ok(bytes)
}
