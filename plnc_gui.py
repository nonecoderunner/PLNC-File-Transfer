#!/usr/bin/env python3
"""PLNC cross-platform file transfer GUI (Windows and Linux).

The application can operate as either a Sender or a Receiver. It uses the
legacy PLNC protocol: TCP 9001 by default for the receiver's existing-file list
and TCP 9000 by default for a tar stream. Port choices are configurable and
persisted per user.

Requires Python 3.9+ and Tkinter. No third-party Python packages are needed.
Transfer buffers are tuned for high-throughput LAN streaming.
"""

from __future__ import annotations

import json
import os
import queue
import socket
import tarfile
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath
from tkinter import filedialog, messagebox, scrolledtext, ttk
import tkinter as tk
from typing import Callable

APP_TITLE = "PLNC File Transfer"
__version__ = "1.1.0"
LIST_PORT = 9001
DATA_PORT = 9000
# Large streaming buffers reduce Python-level read/write calls during LAN transfers.
TRANSFER_BUFFER_SIZE = 256 * 1024
DEFAULT_DESTINATION = Path.home() / "PLNC-Received"
IGNORE_NAME = ".ignore.txt"
SETTINGS_VERSION = 1
WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})

# Additive capability negotiation keeps the original two-port tar protocol
# compatible with earlier PLNC senders and receivers. Only peers that send the
# request marker receive a completion acknowledgement.
PROTOCOL_LIST_REQUEST = b"\x00PLNC/1 LIST-REQUEST\n"
PROTOCOL_LIST_CAPABILITY_CASE_SENSITIVE = b"\x00PLNC/1 ACK-SUPPORTED CASE-SENSITIVE\n"
PROTOCOL_LIST_CAPABILITY_CASE_INSENSITIVE = b"\x00PLNC/1 ACK-SUPPORTED CASE-INSENSITIVE\n"
PROTOCOL_TRANSFER_OK_PREFIX = b"PLNC/1 OK "
PROTOCOL_TRANSFER_ERROR = b"PLNC/1 ERROR "


def settings_file_path() -> Path:
    """Return a per-user settings path on Windows and Linux."""
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        config_root = Path(base) if base else Path.home() / "AppData" / "Roaming"
        return config_root / "PLNC File Transfer" / "settings.json"

    # Respect the XDG Base Directory convention on Linux and other Unix systems.
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME")
    config_root = Path(xdg_config_home) if xdg_config_home else Path.home() / ".config"
    return config_root / "plnc-file-transfer" / "settings.json"


def load_settings() -> dict[str, str]:
    """Load persisted port choices, falling back safely to default ports."""
    defaults = {
        "sender_file_list_port": str(LIST_PORT),
        "sender_data_port": str(DATA_PORT),
        "receiver_file_list_port": str(LIST_PORT),
        "receiver_data_port": str(DATA_PORT),
    }
    path = settings_file_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError):
        return defaults

    if not isinstance(data, dict) or data.get("version") != SETTINGS_VERSION:
        return defaults

    loaded = defaults.copy()
    for key in defaults:
        value = data.get(key)
        try:
            loaded[key] = str(parse_tcp_port(str(value), key.replace("_", " ")))
        except ValueError:
            # Ignore a malformed setting rather than preventing the GUI from opening.
            pass

    # A pair must use distinct ports. If the saved pair is invalid, restore both defaults.
    for list_key, data_key in (
        ("sender_file_list_port", "sender_data_port"),
        ("receiver_file_list_port", "receiver_data_port"),
    ):
        if loaded[list_key] == loaded[data_key]:
            loaded[list_key] = defaults[list_key]
            loaded[data_key] = defaults[data_key]
    return loaded


LogCallback = Callable[[str], None]


def log_no_newlines(value: str) -> bool:
    """The legacy line-based ignore-list protocol cannot represent newlines."""
    return "\n" not in value and "\r" not in value


def parse_tcp_port(value: str, label: str) -> int:
    """Validate a TCP port entered in the GUI."""
    try:
        port = int(value.strip())
    except (AttributeError, ValueError):
        raise ValueError(f"{label} must be a whole number between 1 and 65535.")
    if not 1 <= port <= 65535:
        raise ValueError(f"{label} must be between 1 and 65535.")
    return port


def clean_relative_name(name: str) -> str | None:
    """Normalize a tar/list path and reject unsafe or always-ignored paths."""
    if not name or "\x00" in name:
        return None
    value = name.replace("\\", "/")
    if value.startswith("/") or value.startswith("//"):
        return None
    # Reject drive-qualified Windows paths as well as POSIX absolute paths.
    if len(value) >= 2 and value[1] == ":":
        return None
    while value.startswith("./"):
        value = value[2:]
    parts = [part for part in value.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    if any(part.casefold() == IGNORE_NAME.casefold() for part in parts):
        return None

    # Keep names portable and prevent Windows drive/ADS/device-name surprises
    # when a transfer is sent between Linux and Windows.
    for part in parts:
        if any(ord(char) < 32 for char in part):
            return None
        if any(char in part for char in '<>\\:"|?*'):
            return None
        if part.endswith((".", " ")):
            return None
        if part.split(".", 1)[0].upper() in WINDOWS_RESERVED_NAMES:
            return None

    relative = PurePosixPath(*parts).as_posix()
    if not log_no_newlines(relative):
        return None
    return relative


def path_key(value: str, case_sensitive: bool = False) -> str | None:
    relative = clean_relative_name(value)
    if relative is None:
        return None
    return relative if case_sensitive else relative.casefold()


def scan_existing_files(destination: Path) -> list[str]:
    """Return existing destination files in the legacy ./relative/path format."""
    results: list[str] = []
    for current, directories, filenames in os.walk(destination, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            name for name in directories
            if name.casefold() != IGNORE_NAME.casefold()
            and not (current_path / name).is_symlink()
        )
        for filename in sorted(filenames):
            if filename.casefold() == IGNORE_NAME.casefold():
                continue
            full_path = current_path / filename
            if full_path.is_symlink() or not full_path.is_file():
                continue
            relative = full_path.relative_to(destination).as_posix()
            if clean_relative_name(relative) is not None:
                results.append("./" + relative)
    return results


def _is_within_root(root: Path, candidate: Path) -> bool:
    root_real = os.path.realpath(str(root))
    candidate_real = os.path.realpath(str(candidate))
    try:
        common = os.path.commonpath([root_real, candidate_real])
    except ValueError:
        return False
    return os.path.normcase(common) == os.path.normcase(root_real)


def safe_extract_tar_stream(
    stream,
    destination: Path,
    log: LogCallback,
) -> tuple[int, int, int, int]:
    """Safely extract regular files/directories from a streaming tar archive.

    Directory traversal, absolute paths, links/special files and every entry
    containing a .ignore.txt path component are rejected. Existing regular
    files are replaced when an incoming archive contains the same path; the
    Sender decides whether such files are included based on its overwrite box.
    """
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    extracted_files = 0
    extracted_dirs = 0
    skipped = 0
    total_bytes = 0

    with tarfile.open(
        fileobj=stream, mode="r|*", bufsize=TRANSFER_BUFFER_SIZE
    ) as archive:
        for member in archive:
            relative = clean_relative_name(member.name)
            if relative is None:
                skipped += 1
                log(f"Skipped unsafe or excluded archive entry: {member.name!r}")
                continue

            target = destination.joinpath(*PurePosixPath(relative).parts)
            if not _is_within_root(root, target):
                skipped += 1
                log(f"Skipped path outside the destination: {member.name!r}")
                continue

            # Do not extract links, devices, FIFOs or other special entries.
            if not (member.isdir() or member.isfile()):
                skipped += 1
                log(f"Skipped unsupported archive entry: {member.name!r}")
                continue
            if member.isfile() and member.size < 0:
                skipped += 1
                log(f"Skipped archive entry with a negative file size: {member.name!r}")
                continue

            # Refuse to traverse an existing symlink in any path component.
            cursor = destination
            unsafe_parent = False
            for part in PurePosixPath(relative).parts[:-1]:
                cursor = cursor / part
                if cursor.is_symlink():
                    unsafe_parent = True
                    break
            if unsafe_parent or target.is_symlink():
                skipped += 1
                log(f"Skipped path containing an existing symbolic link: {relative}")
                continue

            if member.isdir():
                if target.exists() and not target.is_dir():
                    skipped += 1
                    log(f"Skipped directory because a non-directory already exists: {relative}")
                    continue
                try:
                    target.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    skipped += 1
                    log(f"Could not create directory {relative}: {exc}")
                    continue
                extracted_dirs += 1
                continue

            # A file cannot replace an existing directory. Do not remove a
            # directory tree just because a sender supplied a conflicting name.
            if target.exists() and target.is_dir():
                skipped += 1
                log(f"Skipped file because a directory already exists: {relative}")
                continue

            try:
                target.parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                skipped += 1
                log(f"Could not create parent directory for {relative}: {exc}")
                continue
            if not _is_within_root(root, target):
                skipped += 1
                log(f"Skipped path that resolved outside the destination: {relative}")
                continue

            source = archive.extractfile(member)
            if source is None:
                skipped += 1
                log(f"Could not read archive file: {relative}")
                continue

            temporary_path = None
            try:
                # Write beside the destination and atomically replace it only
                # after the complete file payload has arrived. An interrupted
                # transfer therefore does not leave a truncated replacement.
                with source, tempfile.NamedTemporaryFile(
                    mode="wb", prefix=".plnc-", suffix=".part",
                    dir=target.parent, delete=False, buffering=TRANSFER_BUFFER_SIZE
                ) as output:
                    temporary_path = Path(output.name)
                    remaining = member.size
                    while remaining:
                        chunk = source.read(min(TRANSFER_BUFFER_SIZE, remaining))
                        if not chunk:
                            raise EOFError(f"Incomplete archive payload for {relative}")
                        output.write(chunk)
                        remaining -= len(chunk)
                os.replace(temporary_path, target)
                temporary_path = None
            except (OSError, EOFError) as exc:
                skipped += 1
                log(f"Could not write {relative}: {exc}")
                continue
            finally:
                if temporary_path is not None:
                    try:
                        temporary_path.unlink(missing_ok=True)
                    except OSError:
                        pass

            # Preserve ordinary file metadata without forcing a disk sync.
            # File data is flushed by close(); os.replace() happens only after
            # the full payload has arrived. Avoiding fsync per file prevents
            # storage latency from throttling batches of small files.
            try:
                os.chmod(target, member.mode & 0o777)
                os.utime(target, (member.mtime, member.mtime))
            except OSError:
                pass

            extracted_files += 1
            total_bytes += member.size

    return extracted_files, extracted_dirs, skipped, total_bytes


def collect_sender_entries(source: Path, is_directory: bool, log: LogCallback):
    """Yield (filesystem path, archive path, is_directory) entries."""
    if not is_directory:
        if source.name.casefold() == IGNORE_NAME.casefold():
            raise ValueError(f"{IGNORE_NAME} is always excluded and cannot be sent.")
        if clean_relative_name(source.name) is None:
            raise ValueError("The selected file name is not supported on both Windows and Linux.")
        if source.is_symlink() or not source.is_file():
            raise ValueError("The selected path is not a regular file.")
        yield source, "./" + source.name, False
        return

    if source.is_symlink():
        raise ValueError("The selected folder is a symbolic link; select its real directory instead.")
    if not source.is_dir():
        raise ValueError("The selected folder does not exist or is not a directory.")
    if source.name.casefold() == IGNORE_NAME.casefold():
        raise ValueError(f"A folder named {IGNORE_NAME} is always excluded.")

    root = source.resolve()
    for current, directories, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        keep_directories = []
        for name in sorted(directories):
            path = current_path / name
            if name.casefold() == IGNORE_NAME.casefold():
                log(f"Excluded {IGNORE_NAME} directory and its contents: {path}")
                continue
            if path.is_symlink():
                log(f"Skipped symbolic-link directory: {path}")
                continue
            if clean_relative_name(name) is None:
                log(f"Skipped directory with a non-portable name: {path}")
                continue
            keep_directories.append(name)
        directories[:] = keep_directories

        relative_directory = current_path.relative_to(root)
        if relative_directory.parts:
            rel = relative_directory.as_posix()
            if clean_relative_name(rel) is not None:
                yield current_path, "./" + rel, True

        for name in sorted(filenames):
            path = current_path / name
            if name.casefold() == IGNORE_NAME.casefold():
                log(f"Excluded {IGNORE_NAME}: {path}")
                continue
            if clean_relative_name(name) is None:
                log(f"Skipped file with a non-portable name: {path}")
                continue
            if path.is_symlink():
                log(f"Skipped symbolic link: {path}")
                continue
            if path.is_file():
                rel = path.relative_to(root).as_posix()
                if clean_relative_name(rel) is not None:
                    yield path, "./" + rel, False


def receive_existing_file_list(host: str, list_port: int, log: LogCallback) -> tuple[set[str], bool, bool]:
    """Read existing paths and negotiate optional completion acknowledgements.

    Older PLNC receivers ignore the request marker and return the original
    plain-text file list. New receivers recognize it and return a capability
    marker before the list, allowing this sender to wait for extraction status.
    """
    log(f"Connecting to {host}:{list_port} to request the destination file list...")
    existing: set[str] = set()
    ack_supported = False
    case_sensitive = False
    with socket.create_connection((host, list_port), timeout=15) as sock:
        sock.sendall(PROTOCOL_LIST_REQUEST)
        try:
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        sock.settimeout(None)
        with sock.makefile("rb") as reader:
            first_line = True
            for raw_line in reader:
                if first_line and raw_line in (
                    PROTOCOL_LIST_CAPABILITY_CASE_SENSITIVE,
                    PROTOCOL_LIST_CAPABILITY_CASE_INSENSITIVE,
                ):
                    ack_supported = True
                    case_sensitive = raw_line == PROTOCOL_LIST_CAPABILITY_CASE_SENSITIVE
                    first_line = False
                    continue
                first_line = False
                line = raw_line.decode("utf-8-sig", errors="replace").rstrip("\r\n")
                key = path_key(line, case_sensitive=case_sensitive)
                if key:
                    existing.add(key)
    log(f"Destination reported {len(existing):,} existing files.")
    if ack_supported:
        mode = "case-sensitive" if case_sensitive else "case-insensitive"
        log(f"Receiver supports completion acknowledgements and {mode} path matching.")
    else:
        log("Receiver uses the legacy protocol; completion can only be confirmed as data sent.")
    return existing, ack_supported, case_sensitive


def send_transfer(
    source: Path,
    is_directory: bool,
    target_host: str,
    overwrite: bool,
    list_port: int,
    data_port: int,
    log: LogCallback,
) -> tuple[int, int]:
    """Send one file or a directory's contents using the PLNC tar protocol."""
    existing, ack_supported, case_sensitive = receive_existing_file_list(target_host, list_port, log)
    if overwrite:
        existing.clear()
        log("Overwrite is enabled: existing destination entries will not be skipped.")
    else:
        log("Overwrite is disabled: files already present at the destination will be skipped.")

    skipped_existing = 0
    archive_entries = 0
    log(f"Connecting to {target_host}:{data_port} and streaming tar data...")

    sent_files = 0
    sent_bytes = 0
    with socket.create_connection((target_host, data_port), timeout=15) as sock:
        sock.settimeout(None)
        file_object = sock.makefile("wb", buffering=TRANSFER_BUFFER_SIZE)
        try:
            with tarfile.open(
                fileobj=file_object,
                mode="w|",
                format=tarfile.PAX_FORMAT,
                bufsize=TRANSFER_BUFFER_SIZE,
                copybufsize=TRANSFER_BUFFER_SIZE,
            ) as archive:
                # Stream the directory walk directly into tar instead of building
                # two complete in-memory entry lists before sending.
                for item_path, archive_name, is_dir in collect_sender_entries(source, is_directory, log):
                    relative_key = path_key(archive_name, case_sensitive=case_sensitive)
                    if not is_dir and relative_key and relative_key in existing:
                        skipped_existing += 1
                        continue

                    archive.add(item_path, arcname=archive_name, recursive=False)
                    archive_entries += 1
                    if not is_dir:
                        sent_files += 1
                        try:
                            sent_bytes += item_path.stat().st_size
                        except OSError:
                            pass
        finally:
            try:
                file_object.flush()
            finally:
                file_object.close()
        try:
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            pass

        if ack_supported:
            # The receiver sends this only after extraction has finished.
            # Legacy peers simply close the connection without an ACK.
            sock.settimeout(120)
            with sock.makefile("rb") as reader:
                response = reader.readline(65537)
            if response.startswith(PROTOCOL_TRANSFER_ERROR):
                detail = response[len(PROTOCOL_TRANSFER_ERROR):].decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"Receiver reported a transfer error: {detail or 'unknown error'}")
            if not response.startswith(PROTOCOL_TRANSFER_OK_PREFIX):
                raise RuntimeError("The receiver did not confirm that extraction completed.")
            try:
                files_received, directories_received, skipped_entries, received_bytes = (
                    int(value) for value in response[len(PROTOCOL_TRANSFER_OK_PREFIX):].split()
                )
            except (TypeError, ValueError):
                log("Receiver confirmed that extraction completed.")
            else:
                log(
                    "Receiver completed extraction: "
                    f"{files_received:,} files, {directories_received:,} directories, "
                    f"{received_bytes:,} bytes; skipped {skipped_entries:,} entries."
                )
                if skipped_entries:
                    log("WARNING: The Receiver skipped one or more entries; review its Activity log.")
        else:
            log("No completion acknowledgement is available from this legacy receiver.")

    log(
        f"Transfer finished: {sent_files:,} files, {sent_bytes:,} source bytes sent; "
        f"{archive_entries:,} archive entries, {skipped_existing:,} existing files skipped."
    )
    return sent_files, sent_bytes


class ReceiverServer:
    """Small threaded PLNC receiver compatible with the legacy sender scripts."""

    def __init__(self, destination: Path, bind_address: str, list_port: int, data_port: int, log: LogCallback):
        self.destination = destination
        self.bind_address = bind_address
        self.list_port = list_port
        self.data_port = data_port
        self.log = log
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.list_listener: socket.socket | None = None
        self.data_listener: socket.socket | None = None
        self.active_client: socket.socket | None = None

    @staticmethod
    def _make_listener(bind_address: str, port: int) -> socket.socket:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((bind_address, port))
            listener.listen(5)
            listener.settimeout(0.5)
            return listener
        except OSError as exc:
            listener.close()
            detail = f"Could not bind TCP port {port} on {bind_address}: {exc}"
            if getattr(exc, "winerror", None) == 10013:
                detail += (
                    "\n\nWindows error 10013 usually means this port is reserved/excluded, "
                    "held with exclusive access by another program, or blocked by security software. "
                    "Try another port in the PLNC settings. To inspect Windows TCP exclusions, run:\n"
                    "netsh interface ipv4 show excludedportrange protocol=tcp\n\n"
                    "To check for a listening process, run in PowerShell:\n"
                    f"Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue"
                )
            raise OSError(detail) from exc

    def start(self) -> None:
        self.destination.mkdir(parents=True, exist_ok=True)
        self.list_listener = self._make_listener(self.bind_address, self.list_port)
        try:
            self.data_listener = self._make_listener(self.bind_address, self.data_port)
        except Exception:
            self.list_listener.close()
            self.list_listener = None
            raise
        self.thread = threading.Thread(target=self._serve, name="PLNC-Receiver", daemon=True)
        self.thread.start()
        self.log(f"Receiver started. Listening on {self.bind_address}:{self.list_port} (file list) and {self.bind_address}:{self.data_port} (data).")
        self.log(f"Destination folder: {self.destination}")

    def stop(self) -> None:
        self.stop_event.set()
        for sock in (self.active_client, self.list_listener, self.data_listener):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
        if self.thread is not None and self.thread is not threading.current_thread():
            self.thread.join(timeout=2.0)

    def _accept(self, listener: socket.socket):
        while not self.stop_event.is_set():
            try:
                return listener.accept()
            except socket.timeout:
                continue
            except OSError:
                if self.stop_event.is_set():
                    return None
                raise
        return None

    def _serve(self) -> None:
        assert self.list_listener is not None and self.data_listener is not None
        try:
            while not self.stop_event.is_set():
                list_result = self._accept(self.list_listener)
                if list_result is None:
                    break
                list_client, address = list_result
                ack_supported = False
                with list_client:
                    # New senders announce support by writing a short marker
                    # and half-closing. Legacy senders send nothing and simply
                    # wait for the list, so they time out into the old behavior.
                    list_client.settimeout(0.35)
                    request = bytearray()
                    try:
                        while len(request) <= len(PROTOCOL_LIST_REQUEST):
                            chunk = list_client.recv(1)
                            if not chunk:
                                break
                            request.extend(chunk)
                            if request.endswith(b"\n"):
                                break
                    except socket.timeout:
                        pass
                    except OSError:
                        request.clear()
                    ack_supported = bytes(request) == PROTOCOL_LIST_REQUEST
                    list_client.settimeout(None)

                    self.log(f"Sender connected from {address[0]}; scanning destination...")
                    existing = scan_existing_files(self.destination)
                    if ack_supported:
                        capability = (
                            PROTOCOL_LIST_CAPABILITY_CASE_INSENSITIVE
                            if os.name == "nt"
                            else PROTOCOL_LIST_CAPABILITY_CASE_SENSITIVE
                        )
                        list_client.sendall(capability)
                    payload = ("\n".join(existing) + ("\n" if existing else "")).encode("utf-8")
                    list_client.sendall(payload)
                    try:
                        list_client.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
                self.log(f"Sent {len(existing):,} existing file paths. Waiting for the data connection...")

                data_result = self._accept(self.data_listener)
                if data_result is None:
                    break
                data_client, data_address = data_result
                self.active_client = data_client
                try:
                    self.log(f"Receiving tar stream from {data_address[0]}...")
                    stream = data_client.makefile("rb", buffering=TRANSFER_BUFFER_SIZE)
                    try:
                        files, directories, skipped, byte_count = safe_extract_tar_stream(
                            stream, self.destination, self.log
                        )
                    finally:
                        stream.close()

                    self.log(
                        f"Transfer complete: {files:,} files, {directories:,} directories, "
                        f"{byte_count:,} bytes. Skipped {skipped:,} entries."
                    )
                    if ack_supported:
                        acknowledgement = (
                            f"{PROTOCOL_TRANSFER_OK_PREFIX.decode('ascii')}"
                            f"{files} {directories} {skipped} {byte_count}\n"
                        ).encode("ascii")
                        data_client.sendall(acknowledgement)
                except Exception as exc:
                    if ack_supported:
                        try:
                            message = str(exc).replace("\r", " ").replace("\n", " ")[:1000]
                            data_client.sendall(PROTOCOL_TRANSFER_ERROR + message.encode("utf-8", errors="replace") + b"\n")
                        except OSError:
                            pass
                    if not self.stop_event.is_set():
                        self.log(f"TRANSFER ERROR: {exc}")
                finally:
                    try:
                        data_client.close()
                    except OSError:
                        pass
                    self.active_client = None
                time.sleep(0.05)
        except Exception as exc:
            if not self.stop_event.is_set():
                self.log(f"RECEIVER ERROR: {exc}")
        finally:
            self.log("Receiver stopped.")


class PLNCApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("850x690")
        self.root.minsize(720, 600)

        self.ui_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.selected_source: Path | None = None
        self.source_is_directory = False
        self.sender_running = False
        self.receiver: ReceiverServer | None = None
        self.settings_path = settings_file_path()
        self.saved_settings = load_settings()

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(120, self._poll_queue)
        self._log("PLNC is ready. Choose Sender or Receiver above.")
        self._log("Default protocol ports: TCP 9001 for the destination file list, TCP 9000 for tar data.")
        self._log("Ports can be changed in the GUI; both computers must use matching values.")
        self._log(f"Port choices are saved automatically in: {self.settings_path}")
        self._log(f"{IGNORE_NAME} is always excluded, including when overwrite is enabled.")

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill="both", expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(4, weight=1)

        header = ttk.Frame(outer)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="PLNC File Transfer", font=("Segoe UI", 18, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="One application for sending and receiving on Windows and Linux").grid(row=1, column=0, sticky="w", pady=(3, 0))

        mode_frame = ttk.LabelFrame(outer, text="Operation mode", padding=10)
        mode_frame.grid(row=1, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(mode_frame, text="Run this computer as:").pack(side="left", padx=(0, 10))
        self.mode_var = tk.StringVar(value="Sender")
        self.mode_combo = ttk.Combobox(mode_frame, textvariable=self.mode_var, values=("Sender", "Receiver"), state="readonly", width=18)
        self.mode_combo.pack(side="left")
        self.mode_combo.bind("<<ComboboxSelected>>", self._change_mode)
        ttk.Label(mode_frame, text="The same choice is available on both operating systems.", foreground="#666666").pack(side="left", padx=(14, 0))

        self.sender_panel = ttk.LabelFrame(outer, text="Sender settings", padding=12)
        self.sender_panel.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        self.sender_panel.columnconfigure(1, weight=1)
        self.sender_panel.columnconfigure(3, weight=1)
        ttk.Label(self.sender_panel, text="Receiver IP address / hostname:").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=4)
        self.target_var = tk.StringVar(value="")
        ttk.Entry(self.sender_panel, textvariable=self.target_var).grid(row=0, column=1, columnspan=3, sticky="ew", pady=4)

        ttk.Label(self.sender_panel, text="File-list port:").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=4)
        self.send_list_port_var = tk.StringVar(value=self.saved_settings["sender_file_list_port"])
        self.send_list_port_entry = ttk.Entry(self.sender_panel, textvariable=self.send_list_port_var, width=10)
        self.send_list_port_entry.grid(row=1, column=1, sticky="w", pady=4)
        self.send_list_port_entry.bind("<FocusOut>", self._save_settings_event)
        ttk.Label(self.sender_panel, text="Data port:").grid(row=1, column=2, sticky="e", padx=(12, 8), pady=4)
        self.send_data_port_var = tk.StringVar(value=self.saved_settings["sender_data_port"])
        self.send_data_port_entry = ttk.Entry(self.sender_panel, textvariable=self.send_data_port_var, width=10)
        self.send_data_port_entry.grid(row=1, column=3, sticky="w", pady=4)
        self.send_data_port_entry.bind("<FocusOut>", self._save_settings_event)

        ttk.Label(self.sender_panel, text="Source:").grid(row=2, column=0, sticky="nw", padx=(0, 10), pady=(10, 4))
        self.source_var = tk.StringVar(value="No file or folder selected")
        ttk.Label(self.sender_panel, textvariable=self.source_var, wraplength=560).grid(row=2, column=1, columnspan=3, sticky="w", pady=(10, 4))
        sender_buttons = ttk.Frame(self.sender_panel)
        sender_buttons.grid(row=3, column=1, columnspan=3, sticky="w", pady=5)
        ttk.Button(sender_buttons, text="Choose folder…", command=self._choose_folder).pack(side="left")
        ttk.Button(sender_buttons, text="Choose file…", command=self._choose_file).pack(side="left", padx=(8, 0))
        ttk.Button(sender_buttons, text="Clear selection", command=self._clear_source).pack(side="left", padx=(8, 0))

        self.overwrite_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.sender_panel, text="Overwrite existing files at the destination", variable=self.overwrite_var).grid(row=4, column=1, columnspan=3, sticky="w", pady=(8, 2))
        self.send_button = ttk.Button(self.sender_panel, text="Send", command=self._start_send)
        self.send_button.grid(row=5, column=1, sticky="w", pady=(10, 0))

        self.receiver_panel = ttk.LabelFrame(outer, text="Receiver settings", padding=12)
        self.receiver_panel.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        self.receiver_panel.columnconfigure(1, weight=1)
        self.receiver_panel.columnconfigure(3, weight=1)
        ttk.Label(self.receiver_panel, text="Save incoming files to:").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=4)
        self.destination_var = tk.StringVar(value=str(DEFAULT_DESTINATION))
        ttk.Entry(self.receiver_panel, textvariable=self.destination_var).grid(row=0, column=1, columnspan=2, sticky="ew", pady=4)
        ttk.Button(self.receiver_panel, text="Browse…", command=self._choose_destination).grid(row=0, column=3, padx=(8, 0))
        ttk.Label(self.receiver_panel, text="Listen address:").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=(8, 4))
        self.bind_var = tk.StringVar(value="0.0.0.0")
        ttk.Entry(self.receiver_panel, textvariable=self.bind_var, width=22).grid(row=1, column=1, sticky="w", pady=(8, 4))
        ttk.Label(self.receiver_panel, text="Use 0.0.0.0 to accept connections on all network interfaces.", foreground="#666666").grid(row=2, column=1, columnspan=3, sticky="w")
        ttk.Label(self.receiver_panel, text="File-list port:").grid(row=3, column=0, sticky="w", padx=(0, 10), pady=(8, 4))
        self.receive_list_port_var = tk.StringVar(value=self.saved_settings["receiver_file_list_port"])
        self.receive_list_port_entry = ttk.Entry(self.receiver_panel, textvariable=self.receive_list_port_var, width=10)
        self.receive_list_port_entry.grid(row=3, column=1, sticky="w", pady=(8, 4))
        self.receive_list_port_entry.bind("<FocusOut>", self._save_settings_event)
        ttk.Label(self.receiver_panel, text="Data port:").grid(row=3, column=2, sticky="e", padx=(12, 8), pady=(8, 4))
        self.receive_data_port_var = tk.StringVar(value=self.saved_settings["receiver_data_port"])
        self.receive_data_port_entry = ttk.Entry(self.receiver_panel, textvariable=self.receive_data_port_var, width=10)
        self.receive_data_port_entry.grid(row=3, column=3, sticky="w", pady=(8, 4))
        self.receive_data_port_entry.bind("<FocusOut>", self._save_settings_event)
        ttk.Label(self.receiver_panel, text="The Sender must use the same two port numbers.", foreground="#666666").grid(row=4, column=1, columnspan=3, sticky="w")
        receiver_actions = ttk.Frame(self.receiver_panel)
        receiver_actions.grid(row=5, column=1, columnspan=3, sticky="w", pady=(10, 0))
        self.start_receiver_button = ttk.Button(receiver_actions, text="Start receiver", command=self._start_receiver)
        self.start_receiver_button.pack(side="left")
        self.stop_receiver_button = ttk.Button(receiver_actions, text="Stop receiver", command=self._stop_receiver, state="disabled")
        self.stop_receiver_button.pack(side="left", padx=(8, 0))

        status_frame = ttk.Frame(outer)
        status_frame.grid(row=3, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(status_frame, text="Status:").pack(side="left")
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(status_frame, textvariable=self.status_var).pack(side="left", padx=(5, 0))

        log_frame = ttk.LabelFrame(outer, text="Activity log", padding=8)
        log_frame.grid(row=4, column=0, sticky="nsew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log_box = scrolledtext.ScrolledText(log_frame, height=14, wrap="word", state="disabled", font=("Consolas", 9))
        self.log_box.grid(row=0, column=0, sticky="nsew")

        footer = ttk.Label(outer, text="For trusted local networks only. Transfers are not encrypted or authenticated.", foreground="#8a4b08")
        footer.grid(row=5, column=0, sticky="w", pady=(8, 0))
        self.receiver_panel.grid_remove()

    def _settings_snapshot(self) -> dict[str, str]:
        """Return the currently valid port settings, retaining prior values if a field is invalid."""
        values = self.saved_settings.copy()
        pairs = (
            ("sender_file_list_port", self.send_list_port_var.get(), "Sender file-list port"),
            ("sender_data_port", self.send_data_port_var.get(), "Sender data port"),
            ("receiver_file_list_port", self.receive_list_port_var.get(), "Receiver file-list port"),
            ("receiver_data_port", self.receive_data_port_var.get(), "Receiver data port"),
        )
        for key, raw_value, label in pairs:
            try:
                values[key] = str(parse_tcp_port(raw_value, label))
            except ValueError:
                # Do not overwrite a valid saved value with partially typed/invalid input.
                pass

        for list_key, data_key in (
            ("sender_file_list_port", "sender_data_port"),
            ("receiver_file_list_port", "receiver_data_port"),
        ):
            if values[list_key] == values[data_key]:
                values[list_key] = self.saved_settings[list_key]
                values[data_key] = self.saved_settings[data_key]
        return values

    def _save_settings(self) -> None:
        """Persist the last valid sender and receiver port choices atomically."""
        values = self._settings_snapshot()
        payload = {"version": SETTINGS_VERSION, **values}
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self.settings_path.with_suffix(".json.tmp")
            temporary_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            os.replace(temporary_path, self.settings_path)
            self.saved_settings = values
        except OSError as exc:
            self._log(f"WARNING: Could not save settings to {self.settings_path}: {exc}")

    def _save_settings_event(self, _event=None) -> None:
        self._save_settings()

    def _queue_log(self, message: str) -> None:
        self.ui_queue.put(("log", message))

    def _log(self, message: str) -> None:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", message.rstrip() + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self._log(str(payload))
                elif kind == "send_done":
                    success = bool(payload)
                    self.sender_running = False
                    self.send_button.configure(state="normal")
                    self.mode_combo.configure(state="readonly")
                    self.status_var.set("Transfer complete" if success else "Transfer failed")
                elif kind == "send_error":
                    messagebox.showerror("PLNC Send Error", str(payload), parent=self.root)
        except queue.Empty:
            pass
        self.root.after(120, self._poll_queue)

    def _change_mode(self, _event=None) -> None:
        if self.receiver is not None or self.sender_running:
            return
        if self.mode_var.get() == "Sender":
            self.receiver_panel.grid_remove()
            self.sender_panel.grid()
            self.status_var.set("Ready to send")
        else:
            self.sender_panel.grid_remove()
            self.receiver_panel.grid()
            self.status_var.set("Ready to receive")

    def _choose_folder(self) -> None:
        selected = filedialog.askdirectory(title="Choose a folder to send", parent=self.root)
        if selected:
            self.selected_source = Path(selected)
            self.source_is_directory = True
            self.source_var.set(f"Folder: {self.selected_source}")

    def _choose_file(self) -> None:
        selected = filedialog.askopenfilename(title="Choose a file to send", parent=self.root)
        if selected:
            self.selected_source = Path(selected)
            self.source_is_directory = False
            self.source_var.set(f"File: {self.selected_source}")

    def _clear_source(self) -> None:
        self.selected_source = None
        self.source_is_directory = False
        self.source_var.set("No file or folder selected")

    def _choose_destination(self) -> None:
        selected = filedialog.askdirectory(title="Choose the destination folder", parent=self.root)
        if selected:
            self.destination_var.set(selected)

    def _start_send(self) -> None:
        if self.sender_running:
            return
        source = self.selected_source
        host = self.target_var.get().strip()
        if not host:
            messagebox.showwarning("PLNC", "Enter the receiver IP address or hostname.", parent=self.root)
            return
        if source is None or not source.exists():
            messagebox.showwarning("PLNC", "Choose an existing file or folder first.", parent=self.root)
            return
        if not self.source_is_directory and source.name.casefold() == IGNORE_NAME.casefold():
            messagebox.showwarning("PLNC", f"{IGNORE_NAME} is always excluded.", parent=self.root)
            return

        try:
            list_port = parse_tcp_port(self.send_list_port_var.get(), "File-list port")
            data_port = parse_tcp_port(self.send_data_port_var.get(), "Data port")
        except ValueError as exc:
            messagebox.showwarning("PLNC", str(exc), parent=self.root)
            return
        if list_port == data_port:
            messagebox.showwarning("PLNC", "File-list port and data port must be different.", parent=self.root)
            return

        self._save_settings()
        overwrite = self.overwrite_var.get()
        is_directory = self.source_is_directory
        self.sender_running = True
        self.send_button.configure(state="disabled")
        self.mode_combo.configure(state="disabled")
        self.status_var.set("Sending…")
        self._log(f"Starting transfer to {host}...")

        def worker() -> None:
            success = False
            try:
                send_transfer(source, is_directory, host, overwrite, list_port, data_port, self._queue_log)
                success = True
            except Exception as exc:
                self._queue_log(f"SEND ERROR: {exc}")
                self.ui_queue.put(("send_error", str(exc)))
            finally:
                self.ui_queue.put(("send_done", success))

        threading.Thread(target=worker, name="PLNC-Sender", daemon=True).start()

    def _start_receiver(self) -> None:
        if self.receiver is not None:
            return
        destination_text = self.destination_var.get().strip()
        bind_address = self.bind_var.get().strip() or "0.0.0.0"
        if not destination_text:
            messagebox.showwarning("PLNC", "Choose a destination folder.", parent=self.root)
            return
        destination = Path(destination_text).expanduser()
        try:
            list_port = parse_tcp_port(self.receive_list_port_var.get(), "File-list port")
            data_port = parse_tcp_port(self.receive_data_port_var.get(), "Data port")
            if list_port == data_port:
                raise ValueError("File-list port and data port must be different.")
            self._save_settings()
            receiver = ReceiverServer(destination, bind_address, list_port, data_port, self._queue_log)
            receiver.start()
        except Exception as exc:
            messagebox.showerror("PLNC Receiver Error", str(exc), parent=self.root)
            return
        self.receiver = receiver
        self.start_receiver_button.configure(state="disabled")
        self.stop_receiver_button.configure(state="normal")
        self.mode_combo.configure(state="disabled")
        self.status_var.set("Listening for incoming transfers")

    def _stop_receiver(self) -> None:
        if self.receiver is None:
            return
        self.receiver.stop()
        self.receiver = None
        self.start_receiver_button.configure(state="normal")
        self.stop_receiver_button.configure(state="disabled")
        self.mode_combo.configure(state="readonly")
        self.status_var.set("Receiver stopped")

    def _on_close(self) -> None:
        self._save_settings()
        if self.receiver is not None:
            self.receiver.stop()
            self.receiver = None
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("clam")
    except tk.TclError:
        pass
    PLNCApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
