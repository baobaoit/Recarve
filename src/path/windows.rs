use std::{
    env,
    ffi::{OsStr, OsString, c_void},
    fs::{File, Metadata, OpenOptions},
    io,
    os::windows::{
        ffi::{OsStrExt, OsStringExt},
        fs::{MetadataExt, OpenOptionsExt},
        io::{AsRawHandle, FromRawHandle, RawHandle},
    },
    path::{Path, PathBuf},
    rc::Rc,
};

use crate::errno;

use super::ResolvedPath;

const OPEN_DIRECTORY: u32 = 0x0200_0000; // FILE_FLAG_BACKUP_SEMANTICS
const SHARE_READ_WRITE: u32 = 0x0000_0003;
const SHARE_ALL: u32 = 0x0000_0007;
const FILE_READ_DATA: u32 = 0x0001;
const FILE_WRITE_DATA: u32 = 0x0002;
const FILE_APPEND_DATA: u32 = 0x0004;
const FILE_TRAVERSE: u32 = 0x0020;
const FILE_READ_ATTRIBUTES: u32 = 0x0080;
const DELETE: u32 = 0x0001_0000;
const SYNCHRONIZE: u32 = 0x0010_0000;
const FILE_OPEN: u32 = 1;
const FILE_CREATE: u32 = 2;
const FILE_DIRECTORY_FILE: u32 = 0x0001;
const FILE_SYNCHRONOUS_IO_NONALERT: u32 = 0x0020;
const FILE_NON_DIRECTORY_FILE: u32 = 0x0040;
const FILE_OPEN_REPARSE_POINT: u32 = 0x0020_0000;
const FILE_ATTRIBUTE_REPARSE_POINT: u32 = 0x0400;

#[repr(C)]
struct UnicodeString {
    length: u16,
    maximum_length: u16,
    buffer: *const u16,
}

#[repr(C)]
struct ObjectAttributes {
    length: u32,
    root_directory: RawHandle,
    object_name: *const UnicodeString,
    attributes: u32,
    security_descriptor: *mut c_void,
    security_quality_of_service: *mut c_void,
}

#[repr(C)]
struct IoStatusBlock {
    status_or_pointer: usize,
    information: usize,
}

#[repr(C)]
struct FileRenameInformation {
    replace: u32,
    parent: RawHandle,
    name_bytes: u32,
    name: [u16; 1],
}

#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetDriveTypeW(root: *const u16) -> u32;
    fn GetFinalPathNameByHandleW(file: RawHandle, path: *mut u16, capacity: u32, flags: u32)
    -> u32;
    fn SetFileInformationByHandle(
        file: RawHandle,
        class: u32,
        info: *const c_void,
        size: u32,
    ) -> i32;
}

#[link(name = "ntdll")]
unsafe extern "system" {
    fn NtCreateFile(
        file: *mut RawHandle,
        access: u32,
        attributes: *const ObjectAttributes,
        status: *mut IoStatusBlock,
        allocation_size: *const i64,
        file_attributes: u32,
        share: u32,
        disposition: u32,
        options: u32,
        ea: *const c_void,
        ea_len: u32,
    ) -> i32;
    fn RtlNtStatusToDosError(status: i32) -> u32;
    fn NtSetInformationFile(
        file: RawHandle,
        status: *mut IoStatusBlock,
        information: *const c_void,
        length: u32,
        class: u32,
    ) -> i32;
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
            .access_mode(FILE_TRAVERSE | FILE_READ_ATTRIBUTES | SYNCHRONIZE)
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

    fn verified_parent(&self, path: &Path) -> io::Result<VerifiedParent<'_>> {
        let leaf = path
            .file_name()
            .and_then(OsStr::to_str)
            .filter(|name| supported_component(name))
            .ok_or(io::ErrorKind::InvalidInput)?;
        let parent = path.parent().ok_or(io::ErrorKind::PermissionDenied)?;
        let parent = if parent.as_os_str().is_empty() {
            Path::new(".")
        } else {
            parent
        };
        let initial = open_attributes(parent)?;
        let canonical = self.check_location(&initial)?;
        let relative = canonical
            .strip_prefix(&self.path)
            .map_err(|_| io::ErrorKind::PermissionDenied)?;

        // Open each directory relative to the preceding directory handle.
        // Hold the directory chain without delete sharing until the operation ends.
        let mut directories = Vec::new();
        for component in relative.components() {
            let name = component.as_os_str();
            let parent = directories.last().unwrap_or(&self._anchor);
            let directory = open_relative(
                parent,
                name,
                FILE_TRAVERSE | FILE_READ_ATTRIBUTES,
                SHARE_READ_WRITE,
                FILE_OPEN,
                FILE_DIRECTORY_FILE,
            )?;
            if directory.metadata()?.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
                return Err(io::ErrorKind::PermissionDenied.into());
            }
            directories.push(directory);
        }
        let parent = directories.last().unwrap_or(&self._anchor);
        if self.check_location(parent)? != self.check_location(&initial)? {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        Ok(VerifiedParent {
            anchor: &self._anchor,
            directories,
            leaf: OsString::from(leaf),
        })
    }

    pub(super) fn create_file(
        &self,
        path: &Path,
        read: bool,
        write: bool,
        append: bool,
    ) -> io::Result<File> {
        let parent = self.verified_parent(path)?;
        open_relative(
            parent.directory(),
            &parent.leaf,
            data_access(read, write, append),
            SHARE_ALL,
            FILE_CREATE,
            FILE_NON_DIRECTORY_FILE,
        )
    }

    pub(super) fn open_existing(
        &self,
        path: &Path,
        read: bool,
        write: bool,
        append: bool,
    ) -> io::Result<File> {
        let initial = open_attributes(path)?;
        let canonical = self.check_location(&initial)?;
        let parent = self.verified_parent(&canonical)?;
        let file = open_relative(
            parent.directory(),
            &parent.leaf,
            data_access(read, write, append),
            SHARE_ALL,
            FILE_OPEN,
            FILE_NON_DIRECTORY_FILE,
        )?;
        if file.metadata()?.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0
            || self.check_location(&file)? != self.check_location(&initial)?
        {
            return Err(io::ErrorKind::PermissionDenied.into());
        }
        Ok(file)
    }

    pub(super) fn mkdir(&self, path: &Path) -> io::Result<()> {
        let parent = self.verified_parent(path)?;
        open_relative(
            parent.directory(),
            &parent.leaf,
            FILE_READ_ATTRIBUTES,
            SHARE_ALL,
            FILE_CREATE,
            FILE_DIRECTORY_FILE,
        )?;
        Ok(())
    }

    pub(super) fn unlink(&self, path: &Path) -> io::Result<()> {
        let parent = self.verified_parent(path)?;
        let entry = parent.open_entry()?;
        // A FileDispositionInfo contains a single Win32 BOOL. The entry handle
        // was opened without following its final reparse point.
        let delete_file = 1_i32;
        let ok = unsafe {
            SetFileInformationByHandle(
                entry.as_raw_handle(),
                4,
                (&delete_file as *const i32).cast(),
                4,
            )
        };
        if ok == 0 {
            Err(io::Error::last_os_error())
        } else {
            Ok(())
        }
    }

    pub(super) fn rename(&self, source: &Path, dest: &Path) -> io::Result<()> {
        let source = self.verified_parent(source)?;
        let dest = self.verified_parent(dest)?;
        let same_parent = final_path(source.directory())? == final_path(dest.directory())?;
        rename_entry(&source.open_entry()?, &dest, same_parent)
    }
}

fn data_access(read: bool, write: bool, append: bool) -> u32 {
    let mut access = FILE_READ_ATTRIBUTES;
    if read {
        access |= FILE_READ_DATA;
    }
    if append {
        access |= FILE_APPEND_DATA;
    } else if write {
        access |= FILE_WRITE_DATA;
    }
    access
}

struct VerifiedParent<'a> {
    anchor: &'a File,
    directories: Vec<File>,
    leaf: OsString,
}

impl VerifiedParent<'_> {
    fn directory(&self) -> &File {
        self.directories.last().unwrap_or(self.anchor)
    }

    fn open_entry(&self) -> io::Result<File> {
        open_relative(
            self.directory(),
            &self.leaf,
            DELETE | FILE_READ_ATTRIBUTES,
            SHARE_READ_WRITE,
            FILE_OPEN,
            FILE_NON_DIRECTORY_FILE,
        )
    }
}

fn open_relative(
    parent: &File,
    name: &OsStr,
    access: u32,
    share: u32,
    disposition: u32,
    options: u32,
) -> io::Result<File> {
    let buffer: Vec<u16> = name.encode_wide().collect();
    let length =
        u16::try_from(buffer.len().saturating_mul(2)).map_err(|_| io::ErrorKind::InvalidInput)?;
    let string = UnicodeString {
        length,
        maximum_length: length,
        buffer: buffer.as_ptr(),
    };
    let attributes = ObjectAttributes {
        length: std::mem::size_of::<ObjectAttributes>() as u32,
        root_directory: parent.as_raw_handle(),
        object_name: &string,
        attributes: 0x40, // OBJ_CASE_INSENSITIVE
        security_descriptor: std::ptr::null_mut(),
        security_quality_of_service: std::ptr::null_mut(),
    };
    let mut handle = std::ptr::null_mut();
    let mut status = IoStatusBlock {
        status_or_pointer: 0,
        information: 0,
    };
    // All buffers and the parent handle live through this synchronous call.
    // The name is a single validated component and the final entry is not followed.
    let result = unsafe {
        NtCreateFile(
            &mut handle,
            access | SYNCHRONIZE,
            &attributes,
            &mut status,
            std::ptr::null(),
            0x80,
            share,
            disposition,
            options | FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT,
            std::ptr::null(),
            0,
        )
    };
    if result < 0 {
        // Conversion accepts every NTSTATUS value.
        return Err(io::Error::from_raw_os_error(
            unsafe { RtlNtStatusToDosError(result) } as i32,
        ));
    }
    // Successful NtCreateFile returns an owned file handle.
    Ok(unsafe { File::from_raw_handle(handle) })
}

fn rename_entry(file: &File, dest: &VerifiedParent<'_>, same_parent: bool) -> io::Result<()> {
    let name: Vec<u16> = dest.leaf.encode_wide().collect();
    let length = name
        .len()
        .checked_mul(2)
        .ok_or(io::ErrorKind::InvalidInput)?;
    let size = std::mem::size_of::<FileRenameInformation>() + length;
    let mut storage = vec![0_usize; size.div_ceil(std::mem::size_of::<usize>())];
    let info = storage.as_mut_ptr().cast::<FileRenameInformation>();
    // The aligned buffer holds the fixed header and the complete UTF-16 name.
    // The entry and destination directory handles remain live through the call.
    let mut status = IoStatusBlock {
        status_or_pointer: 0,
        information: 0,
    };
    let result = unsafe {
        info.write(FileRenameInformation {
            replace: 1,
            parent: if same_parent {
                std::ptr::null_mut()
            } else {
                dest.directory().as_raw_handle()
            },
            name_bytes: u32::try_from(length).map_err(|_| io::ErrorKind::InvalidInput)?,
            name: [0],
        });
        std::ptr::copy_nonoverlapping(
            name.as_ptr(),
            std::ptr::addr_of_mut!((*info).name).cast::<u16>(),
            name.len(),
        );
        NtSetInformationFile(
            file.as_raw_handle(),
            &mut status,
            info.cast(),
            size as u32,
            10,
        )
    };
    if result < 0 {
        // Conversion accepts every NTSTATUS value.
        Err(io::Error::from_raw_os_error(
            unsafe { RtlNtStatusToDosError(result) } as i32,
        ))
    } else {
        Ok(())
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
