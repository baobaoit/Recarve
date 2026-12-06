# Windows guest resource contract

## Invocation and path resolution

Launch the host executable and guest program as `recarve run <host-path-to-arm64-macho> [guest arguments...]`. Set `RECARVE_WINDOWS_ROOT` in the host process environment to opt in to mapping Darwin absolute file paths. The value is an absolute drive-letter path to an existing local directory. An invalid configured value fails Recarve startup with a clear configuration error and nonzero exit before entering the guest. The CLI's host-side Mach-O argument continues to use ordinary host path handling.

| Guest path form | Windows resolution in covered imports |
|---|---|
| `input.json` or `fixtures/input.json` | Resolve from the caller's working directory. |
| `C:/data/input.json` or `C:\data\input.json` | Use the named Windows drive location, with standard host access checks. |
| `/tmp/input.json` | With the variable set, resolve as `tmp/input.json` beneath the configured directory. This rule also applies to other single-leading-slash paths, including names such as `/c/file` that resemble MSYS drive aliases. |
| Explicit root unset | Retain the existing MSYS path behavior, including `RECARVE_MSYS_TMPDIR`, `/d/...` and `/dev/null` aliases used by the current jq compatibility runner. |

Apply path resolution consistently to covered file opens, metadata queries, file and directory changes, and both operands of rename. Relative and drive-letter paths normally resolve independently of the mapping and are subject to ordinary host access checks. For mapped paths, normalize ordinary separators and dot components, reject attempts to leave the root, and check containment by volume and path component. Check the resolved object's location before returning its descriptor, content or metadata or performing a write or truncation. For a new entry, verify its parent before creation. Use the verified object or parent for the operation so a changed path cannot redirect it outside the root. Windows device names and alternate data streams are outside the supported mapped namespace. In explicit-root mode, reject ambiguous drive-relative and raw device namespace inputs in covered APIs.

File rename and deletion operate on the named directory entry, without following a final file symlink. A final symlink can be renamed, replaced as a destination, or deleted under the same checked parent rules even if its target is missing or outside the root. The target is unchanged. Follow parent links only when the resolved parent stays inside the configured root. If either rename operand is mapped, verify both parent directories and both entry locations inside the root. This includes a host-resolved operand written as a relative or drive-letter path. Reject a rename that fails containment with Darwin `EACCES` before changing either entry. A rename with two host-resolved operands follows ordinary host access checks and the native-reference rules for the documented workflow.

For guest-visible path producers that are part of the workflow, round-trip the emitted path through the same resolver. A canonical mapped result uses its Darwin path beneath the mapped root. A native drive result uses a drive-letter spelling in explicit-root mode. Preserve legacy output conventions for existing MSYS workflows when the root is unset. Linux and macOS retain their existing path model.

## Guest-visible file and stream behavior

Support file opens for read and write, create, truncate and append, plus read, write, seek, metadata queries, and close. Support directory creation, file rename and file deletion. Preserve the documented read workflows and redirected standard streams. Cover the descriptor and stdio entry points needed by the documented workflows.

| Operation | Expected behavior |
|---|---|
| Write to an existing file | Preserve access-mode checks, bytes already transferred on partial writes, and the resulting file position. |
| Create, truncate, append | A supported create request can create a missing file. A supported truncate request shortens the file as Darwin does. Append writes start at the then-current end of the file, including after a seek. Compare resulting bytes and offsets with native. |
| Create a directory | Create the named entry beneath an existing parent. Compare missing-parent and existing-entry failures with native. |
| Rename or delete a file | Compare resulting directory entries and file bytes with native. Cover rename to a fresh destination and replacement or failure when the destination exists, according to the native reference. |

| Condition | Guest-visible result |
|---|---|
| Missing resource | Operation's normal failure return with Darwin `ENOENT`. |
| Access denied or mapped resolution outside the root | Normal failure return with Darwin `EACCES`. |
| Malformed or unsupported Windows path syntax in explicit-root mode | Normal failure return with Darwin `EINVAL`. |
| Invalid guest buffer or path pointer in a covered failing operation | Darwin `EFAULT` where that operation defines it. Preserve memory permissions and bounds. |
| Invalid, already-closed, or read-only descriptor used for writing | Darwin `EBADF` where the native operation returns it. |
| Zero-length, partial or end-of-file transfer | Native reference return count and offset behavior. Preserve bytes already transferred and each stream's ordering. |
| Path with spaces or Unicode | Pass the intended UTF-8 guest spelling through Windows path conversion. Preserve file contents and output bytes. |

Use existing Darwin result and errno helpers and distinguish missing files, denied access and invalid arguments. Preserve ownership and lifetime on close, offset updates for successful transfers and the order visible through redirected streams. Test stdout/stderr independently and use a merged-redirection fixture if the documented workflow depends on interleaving. Any per-case path text variation must be declared before comparison. Capture output bytes, offset/count and errno values from the fixture rather than inferring them from text an application generates for a different path.

## Compatibility evidence

Use equivalent fixture contents for relative, drive-absolute and mapped Darwin paths, with independent expected identifiers to detect accidental aliases. For mutation cases, start each replay with a fresh fixture tree. Have the fixture emit deterministic observations of resulting directory entries, file bytes, descriptor positions, return values, and errno as applicable. Exercise final dangling links, final links to outside targets, and a parent link that resolves outside the root. Exercise mixed-path rename in both directions with both an inside and an outside host-resolved endpoint. Assert the expected change to the named entry and that any outside target stays unchanged. Compare ordinary Darwin outcomes and their filesystem effects with Apple Silicon references, and verify root mapping rules with Windows fixtures. Cover closed or invalid descriptors, EOF, partial and zero-length transfers, and redirected line endings. Include an application command that demonstrably fails on the pinned Windows baseline and passes with the candidate. Obtain denied cases with actual restricted access and verify the condition before replay.

After Windows jq compatibility passes, pin an additional upstream ARM64 macOS binary or a reproducible build of its upstream release. Document its release asset or source commit, SHA-256, required capabilities, invocation, fixture and reference outputs. Capture both a normal use case and an expected failure on Apple Silicon with that same artifact and compare the two Windows results byte-for-byte except for predeclared path substitutions. Use the same reference corpus for baseline and candidate replay and retain per-case host, revision and outcome for every previously passing compatibility case.
