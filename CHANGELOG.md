# Changelog

All notable changes to PLNC File Transfer are documented here.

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
- Stage received files before replacing destination files to avoid truncating an existing file on interrupted transfers.
- Improve Windows port-binding diagnostics.
