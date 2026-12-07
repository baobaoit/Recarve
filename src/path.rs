use std::{
    fs::{self, File, Metadata, OpenOptions},
    io,
    path::PathBuf,
};

use unicorn_engine::{RegisterARM64::X0, Unicorn, unicorn_const::Prot};

#[cfg(windows)]
mod windows;

#[cfg(windows)]
pub(crate) use windows::WindowsRoot;

use crate::{
    PAGE_SIZE, errno,
    libsystem::{RuntimeData, STDIN_SLOT},
    memory::c_string_length,
    unicorn_error,
};

const BUFFER: u64 = STDIN_SLOT - 2 * PAGE_SIZE;
const PATH_MAX: usize = 1024;
const INPUT_LIMIT: u64 = 1024 * 1024;

pub fn install(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    cpu.mem_map(BUFFER, PAGE_SIZE, Prot::READ | Prot::WRITE)
        .map_err(unicorn_error)
}

pub fn dirname(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let mut path = Vec::new();
    if address != 0 {
        let length = c_string_length(cpu, address, INPUT_LIMIT)?;
        path.resize(length as usize, 0);
        if length != 0 {
            cpu.mem_read(address, &mut path).map_err(unicorn_error)?;
        }
    }
    let directory = parent_path(&path);
    if directory.len() >= PATH_MAX {
        errno::set(cpu, errno::ENAMETOOLONG)?;
        return cpu.reg_write(X0, 0).map_err(unicorn_error);
    }
    cpu.mem_write(BUFFER, directory).map_err(unicorn_error)?;
    cpu.mem_write(BUFFER + directory.len() as u64, &[0])
        .map_err(unicorn_error)?;
    cpu.reg_write(X0, BUFFER).map_err(unicorn_error)
}

fn parent_path(path: &[u8]) -> &[u8] {
    let Some(last) = path.iter().rposition(|&byte| byte != b'/') else {
        return if path.is_empty() { b"." } else { b"/" };
    };
    let Some(separator) = path[..last].iter().rposition(|&byte| byte == b'/') else {
        return b".";
    };
    let end = path[..separator]
        .iter()
        .rposition(|&byte| byte != b'/')
        .map_or(1, |index| index + 1);
    &path[..end]
}

pub fn pathconf(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    use unicorn_engine::RegisterARM64::X1;
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let name = cpu.reg_read(X1).map_err(unicorn_error)? as i32;
    let path = match read_path(cpu, address) {
        Ok(path) => path,
        Err(error) => return errno::fail_io(cpu, error),
    };
    let limit = match name {
        4 => 255,             // Darwin _PC_NAME_MAX
        5 => PATH_MAX as u64, // Darwin _PC_PATH_MAX
        _ => return errno::fail_io(cpu, errno::EINVAL),
    };
    if let Err(error) = path.metadata() {
        return errno::fail_io(cpu, errno::from_io_error(error.kind()));
    }
    cpu.reg_write(X0, limit).map_err(unicorn_error)
}

pub fn realpath(cpu: &mut Unicorn<'_, RuntimeData>) -> Result<(), String> {
    use unicorn_engine::RegisterARM64::X1;
    let address = cpu.reg_read(X0).map_err(unicorn_error)?;
    let destination = cpu.reg_read(X1).map_err(unicorn_error)?;
    let path = match read_path(cpu, address) {
        Ok(path) => path,
        Err(error) => return null_with_error(cpu, error),
    };
    let path = match path.canonical_guest() {
        Ok(path) => path,
        Err(error) => return null_with_error(cpu, errno::from_io_error(error.kind())),
    };
    let mut bytes = path.as_os_str().as_encoded_bytes().to_vec();
    if bytes.len() >= PATH_MAX {
        return null_with_error(cpu, errno::ENAMETOOLONG);
    }
    bytes.push(0);
    let destination = if destination == 0 {
        let address = crate::heap::allocate(cpu, bytes.len() as u64)?;
        if address == 0 {
            return null_with_error(cpu, errno::ENOMEM);
        }
        address
    } else {
        destination
    };
    crate::memory::validate_buffer(cpu, destination, bytes.len() as u64, Prot::WRITE)?;
    cpu.mem_write(destination, &bytes).map_err(unicorn_error)?;
    cpu.reg_write(X0, destination).map_err(unicorn_error)
}

pub(crate) struct ResolvedPath {
    host: PathBuf,
    #[cfg(windows)]
    mapped_root: Option<std::rc::Rc<WindowsRoot>>,
    #[cfg(windows)]
    explicit_root: bool,
}

#[derive(Clone, Copy)]
pub(crate) struct OpenRequest {
    pub read: bool,
    pub write: bool,
    pub append: bool,
    pub create: bool,
    pub exclusive: bool,
    pub truncate: bool,
    pub mode: u32,
}

impl ResolvedPath {
    pub(crate) fn open(&self, request: OpenRequest) -> io::Result<File> {
        let mut options = OpenOptions::new();
        options
            .read(request.read)
            .write(request.write)
            .append(request.append);
        #[cfg(windows)]
        if let Some(root) = &self.mapped_root {
            if request.exclusive {
                return root.create_file(&self.host, request.read, request.write, request.append);
            }
            return match root.open_existing(&self.host, request.read, request.write, request.append)
            {
                Ok(file) => {
                    if request.truncate {
                        file.set_len(0)?;
                    }
                    Ok(file)
                }
                Err(error) if error.kind() == io::ErrorKind::NotFound && request.create => {
                    root.create_file(&self.host, request.read, request.write, request.append)
                }
                Err(error) => Err(error),
            };
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(request.mode);
        }
        #[cfg(not(unix))]
        let _ = request.mode;
        options
            .create(request.create)
            .create_new(request.exclusive)
            .truncate(request.truncate)
            .open(&self.host)
    }

    pub(crate) fn mkdir(&self, mode: u32) -> io::Result<()> {
        #[cfg(windows)]
        if let Some(root) = &self.mapped_root {
            return root.mkdir(&self.host);
        }
        let mut options = fs::DirBuilder::new();
        #[cfg(unix)]
        {
            use std::os::unix::fs::DirBuilderExt;
            options.mode(mode);
        }
        #[cfg(not(unix))]
        let _ = mode;
        options.create(&self.host)
    }

    pub(crate) fn unlink(&self) -> io::Result<()> {
        #[cfg(windows)]
        if let Some(root) = &self.mapped_root {
            return root.unlink(&self.host);
        }
        fs::remove_file(&self.host)
    }

    pub(crate) fn rename(&self, dest: &Self) -> io::Result<()> {
        #[cfg(windows)]
        if let Some(root) = self.mapped_root.as_ref().or(dest.mapped_root.as_ref()) {
            return root.rename(&self.host, &dest.host);
        }
        fs::rename(&self.host, &dest.host)
    }

    pub(crate) fn metadata(&self) -> io::Result<Metadata> {
        #[cfg(windows)]
        if let Some(root) = &self.mapped_root {
            return root.checked_metadata(&self.host);
        }
        fs::metadata(&self.host)
    }

    fn canonical_guest(&self) -> io::Result<PathBuf> {
        #[cfg(windows)]
        if let Some(root) = &self.mapped_root {
            return root.mapped_guest(&self.host);
        }
        let path = fs::canonicalize(&self.host)?;
        #[cfg(windows)]
        return Ok(windows_guest_path_with_root(
            &path.to_string_lossy(),
            self.explicit_root,
        ));
        #[cfg(not(windows))]
        Ok(path)
    }
}

pub(crate) fn read_path(cpu: &Unicorn<'_, RuntimeData>, address: u64) -> Result<ResolvedPath, i32> {
    let mut bytes = crate::memory::read_string(cpu, address).map_err(|_| errno::EFAULT)?;
    bytes.pop();
    #[cfg(unix)]
    {
        use std::os::unix::ffi::OsStringExt;
        Ok(ResolvedPath {
            host: std::ffi::OsString::from_vec(bytes).into(),
        })
    }
    #[cfg(windows)]
    {
        let root = cpu.get_data().windows_root.as_ref();
        let path = String::from_utf8(bytes).map_err(|_| {
            if root.is_some() {
                errno::EINVAL
            } else {
                errno::EFAULT
            }
        })?;
        if let Some(root) = root {
            return root.resolve(&path);
        }
        let path = windows_host_path(&path, std::env::var("RECARVE_MSYS_TMPDIR").ok().as_deref())
            .unwrap_or(path);
        Ok(ResolvedPath {
            host: path.into(),
            mapped_root: None,
            explicit_root: false,
        })
    }
    #[cfg(not(any(unix, windows)))]
    {
        let path = String::from_utf8(bytes).map_err(|_| errno::EFAULT)?;
        Ok(ResolvedPath { host: path.into() })
    }
}

#[cfg(test)]
pub(crate) fn windows_guest_path(path: &str) -> std::path::PathBuf {
    windows_guest_path_with_root(path, false)
}

#[cfg(any(windows, test))]
pub(crate) fn windows_guest_path_with_root(path: &str, explicit_root: bool) -> PathBuf {
    let normalized = path.replace('\\', "/");
    let path = normalized.strip_prefix("//?/").unwrap_or(&normalized);
    if let Some(unc) = path.strip_prefix("UNC/") {
        return format!("//{unc}").into();
    }
    let bytes = path.as_bytes();
    if bytes.len() >= 3 && bytes[0].is_ascii_alphabetic() && &bytes[1..3] == b":/" {
        if explicit_root {
            return path.into();
        }
        return format!("/{}{}", bytes[0].to_ascii_lowercase() as char, &path[2..]).into();
    }
    path.into()
}

#[cfg(any(windows, test))]
fn windows_host_path(path: &str, msys_tmpdir: Option<&str>) -> Option<String> {
    if path == "/dev/null" {
        return Some("NUL".into());
    }

    if path == "/tmp" || path.starts_with("/tmp/") {
        let root = msys_tmpdir?;
        let suffix = path.strip_prefix("/tmp")?.trim_start_matches('/');
        let mut host_path = root.replace('/', "\\");
        if !suffix.is_empty() {
            host_path = host_path.trim_end_matches(['\\', '/']).to_owned();
            host_path.push('\\');
            host_path.push_str(&suffix.replace('/', "\\"));
        }
        return Some(host_path);
    }

    let bytes = path.as_bytes();
    if bytes.len() >= 2
        && bytes[0] == b'/'
        && bytes[1].is_ascii_alphabetic()
        && (bytes.len() == 2 || bytes[2] == b'/')
    {
        let drive = (bytes[1] as char).to_ascii_uppercase();
        let suffix = path.get(2..).unwrap_or_default().replace('/', "\\");
        return Some(if suffix.is_empty() {
            format!("{drive}:\\")
        } else {
            format!("{drive}:{suffix}")
        });
    }

    None
}

fn null_with_error(cpu: &mut Unicorn<'_, RuntimeData>, number: i32) -> Result<(), String> {
    errno::set(cpu, number)?;
    cpu.reg_write(X0, 0).map_err(unicorn_error)
}

#[cfg(test)]
mod tests {
    #[test]
    fn returns_darwin_style_paths_from_windows_canonical_paths() {
        assert_eq!(
            super::windows_guest_path(r"\\?\D:\a\Recarve\file.json").to_str(),
            Some("/d/a/Recarve/file.json")
        );
    }

    #[test]
    fn maps_msys_drive_paths_to_windows_paths() {
        assert_eq!(
            super::windows_host_path("/d/a/Recarve/file.json", None).as_deref(),
            Some("D:\\a\\Recarve\\file.json")
        );
        assert_eq!(
            super::windows_host_path("/c/Users/runneradmin", None).as_deref(),
            Some("C:\\Users\\runneradmin")
        );
        assert_eq!(
            super::windows_host_path("/d", None).as_deref(),
            Some("D:\\")
        );
    }

    #[test]
    fn maps_msys_runtime_paths() {
        assert_eq!(
            super::windows_host_path("/tmp/jq/input", Some("C:\\Temp")).as_deref(),
            Some("C:\\Temp\\jq\\input")
        );
        assert_eq!(
            super::windows_host_path("/dev/null", None).as_deref(),
            Some("NUL")
        );
        assert!(super::windows_host_path("relative/file.json", None).is_none());
        assert!(super::windows_host_path("/dev/console", None).is_none());
    }
}
