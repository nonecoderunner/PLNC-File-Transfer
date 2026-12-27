# PLNC File Transfer

A free, open-source file transfer application for **Windows and Linux**. The same graphical application can run as either a **Sender** or a **Receiver**. It uses Python's standard library and Tkinter; no third-party Python packages, `nc`, or `netcat` are required.

**Project:** [github.com/nonecoderunner/PLNC-File-Transfer](https://github.com/nonecoderunner/PLNC-File-Transfer)  
**Maintainer:** [@nonecoderunner](https://github.com/nonecoderunner)

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/nonecoderunner/PLNC-File-Transfer/blob/main/LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux-blue.svg)](#requirements)
[![Tests](https://github.com/nonecoderunner/PLNC-File-Transfer/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/nonecoderunner/PLNC-File-Transfer/actions/workflows/tests.yml)
[![GitHub issues](https://img.shields.io/github/issues/nonecoderunner/PLNC-File-Transfer)](https://github.com/nonecoderunner/PLNC-File-Transfer/issues)

### Quick links

- [View the GitHub repository](https://github.com/nonecoderunner/PLNC-File-Transfer)
- [Download source code (ZIP)](https://github.com/nonecoderunner/PLNC-File-Transfer/archive/refs/heads/main.zip)
- [Browse releases](https://github.com/nonecoderunner/PLNC-File-Transfer/releases)
- [Report a bug](https://github.com/nonecoderunner/PLNC-File-Transfer/issues/new?template=bug_report.yml)
- [Request a feature](https://github.com/nonecoderunner/PLNC-File-Transfer/issues/new?template=feature_request.yml)
- [Contributing guidelines](https://github.com/nonecoderunner/PLNC-File-Transfer/blob/main/CONTRIBUTING.md)
- [Security policy](https://github.com/nonecoderunner/PLNC-File-Transfer/blob/main/SECURITY.md)
- [MIT License](https://github.com/nonecoderunner/PLNC-File-Transfer/blob/main/LICENSE)

## Screenshots

- `scrn1.png` — Sender mode.  **Sender** is selected.
- `scrn2.png` — Receiver mode.  **Receiver** is selected.

| Sender mode | Receiver mode |
|---|---|
| ![PLNC Sender mode](scrn1.png) | ![PLNC Receiver mode](scrn2.png) |

## Features

- One GUI for both operating systems and both operating modes.
- Send one file or the contents of an entire folder.
- Choose the destination folder on the receiving computer.
- Skip files already present at the destination by default.
- Optional overwrite mode for existing files.
- `.ignore.txt` is always excluded, at every directory depth, including overwrite mode.
- Configurable file-list and data ports, with separate saved values for Sender and Receiver.
- Port settings are saved automatically and restored on the next launch.
- Clear activity log and receiver status.
- Completion acknowledgement between current PLNC versions.
- Backward compatibility with the earlier PLNC two-port tar-stream scripts.
- Rejects unsafe archive paths, links, special files, and Windows-incompatible filenames.
- Writes incoming files to a temporary file before replacing the destination, so an interrupted file transfer does not truncate an existing file.

## Performance

PLNC is designed for high-throughput transfers over local area networks (LAN). The transfer path is kept deliberately simple: direct TCP connections, an uncompressed streaming tar archive, and no third-party runtime dependencies.

The current transfer engine includes these throughput optimizations:

- **256 KiB streaming buffers** for tar input/output, file copying, and socket file objects. This reduces the number of Python-level read and write operations compared with the small defaults used by the standard library.
- **Streaming folder traversal.** Entries are passed into the outgoing archive as the folder is scanned instead of building a complete in-memory list of every archive entry first.
- **No per-file forced disk sync.** Received data is written to a temporary file and closed before it replaces the destination, but PLNC does not call `fsync()` for every file. This avoids unnecessary storage waits, especially with folders containing many small files. A sudden power loss can still leave recently written data uncommitted by the operating system.
- **Reduced per-file GUI logging.** Transfer results are summarized instead of sending every filename to the GUI log while data is moving.
- **No compression.** PLNC does not spend CPU time compressing data that is already moving across a fast LAN.

Actual throughput depends on both computers, network adapters, link speed, storage devices, file sizes, file count, and other system activity. These optimizations reduce PLNC overhead; they are not a claim that PLNC is faster than every other LAN transfer method.

## Requirements

- Python **3.9 or later**.
- Tkinter, which is included with the standard Python installer on Windows. On Linux it may need to be installed separately.
- A network connection between the two computers.

PLNC has no third-party Python runtime dependencies.

## Installation

### Windows

1. Install Python 3.9 or later from [python.org](https://www.python.org/downloads/). Keep Tcl/Tk support enabled during installation.
2. Download or clone this repository.
3. Double-click `Start-PLNC-GUI.bat`.
4. Select **Sender** or **Receiver** in the application.

You can also start the application from PowerShell in the repository folder:

```powershell
py -3 plnc_gui.py
```

### Linux

Install Python 3 and Tkinter. On Debian or Ubuntu:

```bash
sudo apt update
sudo apt install python3 python3-tk
```

Then, from the repository folder:

```bash
chmod +x plnc-gui
./plnc-gui
```

Or start it directly:

```bash
python3 plnc_gui.py
```

## Using PLNC

### Sender mode

1. Set **Operation mode** to **Sender**.
2. Enter the receiver computer's IPv4 address or resolvable hostname.
3. Choose **Choose folder…** to send the selected folder's contents, or **Choose file…** to send one file.
4. Leave **Overwrite existing files at the destination** unchecked to skip existing files. Enable it to replace matching files.
5. Make sure the file-list and data ports match the Receiver settings.
6. Click **Send** and follow the Activity log. With another current PLNC instance, the sender waits for the receiver's completion acknowledgement.

A folder transfer copies the selected folder's contents relative to the destination root; it does not add an extra enclosing folder. A single-file transfer places that file in the destination root.

### Receiver mode

1. Set **Operation mode** to **Receiver**.
2. Choose the folder where incoming files should be saved.
3. Set **Listen address** to `0.0.0.0` to accept connections on all IPv4 network interfaces. Use `127.0.0.1` only for transfers from the same computer.
4. Set the **File-list port** and **Data port**. These must match the Sender's values and must be different from each other.
5. Click **Start receiver** and leave the application running while files are being sent.
6. Click **Stop receiver** when finished.

The default destination is `PLNC-Received` in the current user's home directory.

## Ports and saved settings

The default TCP ports are:

| Purpose | Default port |
|---|---:|
| File list | `9001` |
| Tar data | `9000` |

Both ports can be changed in the GUI. The same pair must be configured on the Sender and Receiver. Choose another pair if a port is already in use or reserved by the operating system.

PLNC remembers the last valid port pair separately for Sender and Receiver. Settings are saved when a port field loses focus, when an operation starts, and when the application closes.

Settings locations:

- **Windows:** `%APPDATA%\PLNC File Transfer\settings.json`
- **Linux:** `$XDG_CONFIG_HOME/plnc-file-transfer/settings.json`, or `~/.config/plnc-file-transfer/settings.json` when `XDG_CONFIG_HOME` is not set.

The settings file is generated automatically. Invalid or incomplete port values are not saved.

## Existing files and overwrite behavior

- With overwrite disabled, the Sender asks the Receiver for a list of existing regular files and skips matching relative paths.
- With overwrite enabled, the Sender sends matching files as well; the Receiver replaces matching regular files.
- Current PLNC peers use the receiver's filesystem behavior when comparing filename case: case-sensitive on typical Linux filesystems and case-insensitive on Windows.
- When communicating with an older PLNC receiver, the Sender uses the legacy case-insensitive comparison behavior.
- `.ignore.txt` is excluded case-insensitively at every directory depth. A selected file with this name is refused, and the Receiver rejects archive entries containing this path component.
- Symbolic links and special filesystem entries are not transferred.
- Filenames that are unsafe or not portable between Windows and Linux (including Windows reserved device names, alternate data stream syntax, control characters, and invalid punctuation) are skipped or rejected.

## Network protocol and compatibility

PLNC uses two TCP connections:

- The **file-list port** (default `9001`) returns the destination's existing file list.
- The **data port** (default `9000`) receives a streaming tar archive.

Current PLNC versions use a small optional capability negotiation on the file-list connection. This enables completion acknowledgements and correct case-sensitive matching on Linux without changing the original two-port transfer structure.

Compatibility behavior:

- A current Sender can send to an older PLNC Receiver. The transfer uses the original file-list and tar-stream behavior; the older Receiver cannot provide a completion acknowledgement.
- An older PLNC Sender can send to a current PLNC Receiver. The Receiver detects the legacy request and returns the original plain-text file list.
- To use custom ports with older scripts, configure those scripts with the same port numbers if they support port arguments or settings.

### Firewall

Allow inbound TCP connections to both selected ports on the receiving computer. On Windows, an elevated PowerShell session can create a rule for the default ports:

```powershell
New-NetFirewallRule -DisplayName "PLNC File Transfer" -Direction Inbound -Protocol TCP -LocalPort 9000,9001 -Action Allow
```

For custom ports, replace `9000,9001` with the selected data and file-list ports. On Linux, add equivalent rules to the firewall in use on that computer.

## Security

PLNC is designed for **trusted local networks**. The network protocol is not encrypted and does not authenticate peers. A person who can reach the Receiver's ports may be able to send files into its selected destination. Do not expose PLNC ports directly to the public internet or use it across untrusted networks.

The Receiver validates archive paths and only extracts regular files and directories. It rejects absolute paths, parent-directory traversal, symbolic links, hard links, devices, FIFOs, `.ignore.txt` path components, and non-portable Windows filenames. Files are staged in the destination directory and replaced only after their declared payload has been received.

These safeguards reduce common archive extraction risks, but they do not replace authentication, encryption, resource limits, or operating-system security controls. Only run PLNC where you trust the connecting devices and the files being sent.

See [SECURITY.md](SECURITY.md) for reporting security issues.

## Troubleshooting

- **Address already in use / access denied:** another application may be listening on the port, or Windows may have reserved/excluded it. Choose a different pair in Receiver settings and use the same pair in Sender settings.
- **Windows error 10013:** inspect active listeners with `Get-NetTCPConnection -LocalPort 9000,9001 -State Listen` and excluded ranges with `netsh interface ipv4 show excludedportrange protocol=tcp`.
- **Connection refused or timed out:** confirm the Receiver is running, verify its IP address and selected ports, and check both firewall rules.
- **Tkinter not found on Linux:** install the `python3-tk` package for your distribution.
- **No completion acknowledgement:** the remote endpoint may be an older PLNC receiver. In that case the sender can confirm only that it sent the data stream, not that extraction completed.

## Running tests

The project includes standard-library unit and local integration tests. No third-party test framework is required.

```bash
python -m py_compile plnc_gui.py
python -m unittest discover -s tests -v
```

On Linux, install Tkinter first if it is missing (`sudo apt install python3-tk`). The integration tests use loopback TCP ports and temporary directories; they do not transfer data over an external network.

GitHub Actions runs the test suite on Windows and Linux for pushes and pull requests.

## Contributing

Bug reports, fixes, documentation improvements, and feature suggestions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request. Please include reproduction steps and relevant log output with bug reports, and never publish passwords, private IP details, or sensitive files in an issue.

## License

PLNC File Transfer is released under the [MIT License](LICENSE). You may use, copy, modify, merge, publish, distribute, sublicense, and sell copies of the software, subject to the license notice and disclaimer.
