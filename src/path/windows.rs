use std::{
    env,
    ffi::{OsStr, OsString},
    fs::{File, Metadata, OpenOptions},
    io,
    os::windows::{
        ffi::OsStringExt,
        fs::OpenOptionsExt,
        io::{AsRawHandle, RawHandle},
    },
    path::{Path, PathBuf},
    rc::Rc,
};

use crate::errno;

use super::ResolvedPath;

const OPEN_DIRECTORY: u32 = 0x0200_0000; // FILE_FLAG_BACKUP_SEMANTICS
const SHARE_READ_WRITE: u32 = 0x0000_0003;

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetDriveTypeW(root: *const u16) -> u32;
    fn GetFinalPathNameByHandleW(file: RawHandle, path: *mut u16, capacity: u32, flags: u32)
    -> u32;
}

pub(crate) struct WindowsRoot {
    path: PathBuf,
    _anchor: File,
}

impl WindowsRoot {
    pub(crate) fn from_environment() -> Result<Option<Rc<Self>>, String> {
        let Some(raw) = env::var_os("RECARVE_WINDOWS_ROOT") else {
            return Ok(None);
        };
        Self::open(&raw)
            .map(Rc::new)
            .map(Some)
            .map_err(|error| format!("invalid RECARVE_WINDOWS_ROOT {raw:?}: {error}"))
    }

    fn open(raw: &OsStr) -> io::Result<Self> {
        let path = raw
            .to_str()
            .map(|text| text.replace('\\', "/"))
            .filter(|text| drive_absolute(text) && !text[2..].contains(':'))
            .ok_or_else(|| {
                io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "expected an absolute drive-letter path",
                )
            })?;
        let drive = [u16::from(path.as_bytes()[0]), b':' as u16, b'\\' as u16, 0];
        // The fixed buffer is a complete null-terminated Win32 root path.
        if !matches!(unsafe { GetDriveTypeW(drive.as_ptr()) }, 2 | 3 | 5 | 6) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "expected a local drive",
            ));
        }
        let anchor = OpenOptions::new()
            .access_mode(0)
            .share_mode(SHARE_READ_WRITE)
            .custom_flags(OPEN_DIRECTORY)
            .open(path)?;
        if !anchor.metadata()?.is_dir() {
            return Err(io::Error::new(
                io::ErrorKind::NotADirectory,
                "expected a directory",
            ));
        }
        let path = final_path(&anchor)?;
        let physical_path = path.to_string_lossy();
        let normalized = physical_path.replace('\\', "/");
        if !normalized.strip_prefix("//?/").is_some_and(drive_absolute) {
            return Err(io::Error::new(
                io::ErrorKind::InvalidInput,
                "root must resolve to a local drive",
            ));
        }
        Ok(Self {
            path,
            _anchor: anchor,
        })
    }

    pub(super) fn resolve(self: &Rc<Self>, input: &str) -> Result<ResolvedPath, i32> {
        let input = input.replace('\\', "/");
        if input.starts_with("//") {
            return Err(errno::EINVAL);
        }
        if let Some(relative) = input.strip_prefix('/') {
            let path = mapped_components(relative)?;
            return Ok(ResolvedPath {
                host: self.path.join(path),
                mapped_root: Some(self.clone()),
                explicit_root: true,
            });
        }
        let start = if drive_absolute(&input) { 2 } else { 0 };
        if input[start..].contains(':') || input.split('/').any(device_name) {
            return Err(errno::EINVAL);
        }
        Ok(ResolvedPath {
            host: input.into(),
            mapped_root: None,
            explicit_root: true,
        })
    }

    pub(super) fn open_read(&self, path: &Path) -> io::Result<File> {
        let file = File::open(path)?;
        self.check_location(&file)?;
        Ok(file)
    }

    pub(super) fn checked_metadata(&self, path: &Path) -> io::Result<Metadata> {
        let file = open_attributes(path)?;
        self.check_location(&file)?;
        file.metadata()
    }

    pub(super) fn mapped_guest(&self, path: &Path) -> io::Result<PathBuf> {
        let file = open_attributes(path)?;
        let path = self.check_location(&file)?;
        let relative = path
            .strip_prefix(&self.path)
            .map_err(|_| io::ErrorKind::PermissionDenied)?;
        Ok(format!("/{}", relative.to_string_lossy().replace('\\', "/")).into())
    }

    fn check_location(&self, file: &File) -> io::Result<PathBuf> {
        let path = final_path(file)?;
        if !path.starts_with(&self.path) {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        Ok(path)
    }
}

fn open_attributes(path: &Path) -> io::Result<File> {
    OpenOptions::new()
        .access_mode(0)
        .custom_flags(OPEN_DIRECTORY)
        .open(path)
}

fn final_path(file: &File) -> io::Result<PathBuf> {
    let mut buffer = vec![0_u16; 256];
    loop {
        // The handle stays open while Win32 writes into the allocated UTF-16 buffer.
        let len = unsafe {
            GetFinalPathNameByHandleW(
                file.as_raw_handle(),
                buffer.as_mut_ptr(),
                buffer.len() as u32,
                0,
            )
        } as usize;
        if len == 0 {
            return Err(io::Error::last_os_error());
        }
        if len < buffer.len() {
            return Ok(OsString::from_wide(&buffer[..len]).into());
        }
        if len > 32_768 {
            return Err(io::ErrorKind::InvalidData.into());
        }
        buffer.resize(len + 1, 0);
    }
}

fn drive_absolute(path: &str) -> bool {
    let bytes = path.as_bytes();
    bytes.len() >= 3 && bytes[0].is_ascii_alphabetic() && &bytes[1..3] == b":/"
}

fn mapped_components(input: &str) -> Result<PathBuf, i32> {
    let mut path = PathBuf::new();
    for part in input.split('/') {
        match part {
            "" | "." => {}
            ".." if path.pop() => {}
            ".." => return Err(errno::EACCES),
            component if !supported_component(component) => return Err(errno::EINVAL),
            component => path.push(component),
        }
    }
    Ok(path)
}

fn supported_component(name: &str) -> bool {
    !name.ends_with(['.', ' '])
        && !name
            .chars()
            .any(|c| c < ' ' || matches!(c, ':' | '<' | '>' | '"' | '|' | '?' | '*'))
        && !device_name(name)
}

fn device_name(name: &str) -> bool {
    let stem = name
        .split('.')
        .next()
        .unwrap_or_default()
        .trim_end()
        .to_ascii_uppercase();
    matches!(
        stem.as_str(),
        "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$"
    ) || stem
        .strip_prefix("COM")
        .or_else(|| stem.strip_prefix("LPT"))
        .is_some_and(|n| {
            matches!(
                n,
                "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9" | "¹" | "²" | "³"
            )
        })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_mapped_names_without_accepting_an_escape() {
        assert_eq!(
            mapped_components("c/.././tmp/café file.txt"),
            Ok(PathBuf::from("tmp").join("café file.txt")),
        );
        assert_eq!(mapped_components("../outside"), Err(errno::EACCES));
        assert_eq!(mapped_components("a/../../outside"), Err(errno::EACCES));
    }

    #[test]
    fn rejects_names_with_windows_device_or_stream_semantics() {
        for input in ["dir/NUL.txt", "dir/Com¹", "dir/file:secret", "dir/file."] {
            assert_eq!(mapped_components(input), Err(errno::EINVAL), "{input}");
        }
        assert!(drive_absolute("c:/input"));
        assert!(!drive_absolute("c:input"));
    }
}
