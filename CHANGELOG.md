# Changelog

All notable changes to PLNC File Transfer are documented here.

## [1.1.0] - 2026-12-27

### Performance

- Increase tar streaming, socket file-object, and file-copy buffers to 256 KiB.
- Stream folder entries directly into the archive instead of creating complete in-memory entry lists.
- Remove forced `fsync()` calls for every received file to avoid unnecessary disk waits.
- Reduce sender and receiver GUI log traffic by reporting transfer summaries instead of logging every transferred filename.

### Preserved behavior

- Keep temporary-file staging and atomic replacement so an interrupted transfer does not truncate an existing destination file.
- Continue preserving ordinary file timestamps and permission bits where the destination platform supports them.
- Retain the two-port TCP protocol, legacy compatibility, overwrite/skip behavior, saved port settings, and unconditional `.ignore.txt` exclusion.

## [1.0.0] - 2026-12-27

### Added

- One Tkinter GUI for Sender and Receiver modes on Windows and Linux.
- Configurable file-list and data ports with separate persistent settings for each mode.
- Optional overwrite behavior and automatic skipping of files already at the destination.
- Always-on `.ignore.txt` exclusion.
- Optional protocol capability negotiation for completion acknowledgements and filesystem-aware filename matching.
- Automated tests and Windows/Linux GitHub Actions workflow.

### Improved

- Validate incoming archive paths and reject links, special files, traversal, and non-portable filenames.
- Stage received files before replacing destination files to avoid truncating an existing file on interrupted transfer.
- Improve Windows port-binding diagnostics.
