"""Automated tests for PLNC File Transfer's transfer and safety functions."""

from __future__ import annotations

import io
import json
import os
import socket
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import plnc_gui as plnc


def make_tar(entries):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for name, payload in entries:
            info = tarfile.TarInfo(name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
    buffer.seek(0)
    return buffer


def free_tcp_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


class PerformanceConfigurationTests(unittest.TestCase):
    def test_bulk_transfer_buffer_is_at_least_256_kib(self):
        self.assertGreaterEqual(plnc.TRANSFER_BUFFER_SIZE, 256 * 1024)



class PortValidationTests(unittest.TestCase):
    def test_valid_port_boundaries(self):
        self.assertEqual(plnc.parse_tcp_port("1", "port"), 1)
        self.assertEqual(plnc.parse_tcp_port("65535", "port"), 65535)
        self.assertEqual(plnc.parse_tcp_port(" 9000 ", "port"), 9000)

    def test_invalid_ports(self):
        for value in ("", "abc", "0", "65536", "-1", "1.5"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                plnc.parse_tcp_port(value, "port")


class PathSafetyTests(unittest.TestCase):
    def test_normalizes_relative_paths(self):
        self.assertEqual(plnc.clean_relative_name("./folder\\file.txt"), "folder/file.txt")
        self.assertEqual(plnc.clean_relative_name("folder//file.txt"), "folder/file.txt")

    def test_rejects_unsafe_and_nonportable_paths(self):
        invalid = (
            "", "/etc/passwd", "//server/share/file", "../outside.txt",
            "folder/../../outside.txt", "C:/Windows/win.ini",
            "folder/C:drive-relative.txt", "file.txt:alternate-stream",
            ".ignore.txt", "folder/.ignore.txt", "folder/CON", "folder/nul.txt",
            "bad?.txt", "trailing-dot.", "trailing-space ", "line\nbreak.txt",
        )
        for value in invalid:
            with self.subTest(value=value):
                self.assertIsNone(plnc.clean_relative_name(value))

    def test_existing_file_scan_excludes_ignore_and_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "keep.txt").write_text("keep", encoding="utf-8")
            (root / ".ignore.txt").write_text("secret", encoding="utf-8")
            (root / "sub").mkdir()
            (root / "sub" / ".ignore.txt").write_text("secret", encoding="utf-8")
            (root / "sub" / "nested.txt").write_text("nested", encoding="utf-8")
            try:
                (root / "link.txt").symlink_to(root / "keep.txt")
            except (OSError, NotImplementedError):
                pass
            self.assertEqual(
                plnc.scan_existing_files(root),
                ["./keep.txt", "./sub/nested.txt"],
            )

    def test_sender_collection_excludes_ignore_files_and_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "keep.txt").write_text("keep", encoding="utf-8")
            (root / ".ignore.txt").write_text("secret", encoding="utf-8")
            (root / "nested").mkdir()
            (root / "nested" / "also-keep.txt").write_text("ok", encoding="utf-8")
            (root / "nested" / ".ignore.txt").mkdir()
            (root / "nested" / ".ignore.txt" / "hidden.txt").write_text("secret", encoding="utf-8")
            entries = list(plnc.collect_sender_entries(root, True, lambda _message: None))
            file_names = [entry[1] for entry in entries if not entry[2]]
            self.assertEqual(file_names, ["./keep.txt", "./nested/also-keep.txt"])

    def test_sender_refuses_symlink_root_and_ignore_named_root(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            real_directory = parent / "real"
            real_directory.mkdir()
            (real_directory / "file.txt").write_text("content", encoding="utf-8")
            ignore_directory = parent / ".ignore.txt"
            ignore_directory.mkdir()
            (ignore_directory / "secret.txt").write_text("secret", encoding="utf-8")
            with self.assertRaises(ValueError):
                list(plnc.collect_sender_entries(ignore_directory, True, lambda _message: None))

            link = parent / "linked-directory"
            try:
                link.symlink_to(real_directory, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("Directory symlinks are not available in this environment.")
            with self.assertRaises(ValueError):
                list(plnc.collect_sender_entries(link, True, lambda _message: None))


class SettingsTests(unittest.TestCase):
    def test_loads_separate_saved_port_pairs(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings_path = Path(temporary) / "settings.json"
            payload = {
                "version": plnc.SETTINGS_VERSION,
                "sender_file_list_port": "9101",
                "sender_data_port": "9100",
                "receiver_file_list_port": "9201",
                "receiver_data_port": "9200",
            }
            settings_path.write_text(json.dumps(payload), encoding="utf-8")
            with mock.patch.object(plnc, "settings_file_path", return_value=settings_path):
                settings = plnc.load_settings()
            self.assertEqual(settings["sender_file_list_port"], "9101")
            self.assertEqual(settings["sender_data_port"], "9100")
            self.assertEqual(settings["receiver_file_list_port"], "9201")
            self.assertEqual(settings["receiver_data_port"], "9200")

    def test_invalid_or_duplicate_saved_ports_fall_back_safely(self):
        with tempfile.TemporaryDirectory() as temporary:
            settings_path = Path(temporary) / "settings.json"
            payload = {
                "version": plnc.SETTINGS_VERSION,
                "sender_file_list_port": "9100",
                "sender_data_port": "9100",
                "receiver_file_list_port": "bad",
                "receiver_data_port": "9200",
            }
            settings_path.write_text(json.dumps(payload), encoding="utf-8")
            with mock.patch.object(plnc, "settings_file_path", return_value=settings_path):
                settings = plnc.load_settings()
            self.assertEqual(settings["sender_file_list_port"], str(plnc.LIST_PORT))
            self.assertEqual(settings["sender_data_port"], str(plnc.DATA_PORT))
            self.assertEqual(settings["receiver_file_list_port"], str(plnc.LIST_PORT))
            self.assertEqual(settings["receiver_data_port"], "9200")


class ExtractionTests(unittest.TestCase):
    def test_extracts_regular_files_and_replaces_existing_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            (destination / "existing.txt").write_text("old", encoding="utf-8")
            archive = make_tar([
                ("existing.txt", b"new value"),
                ("nested/created.txt", b"created"),
            ])
            result = plnc.safe_extract_tar_stream(archive, destination, lambda _message: None)
            self.assertEqual(result[0], 2)
            self.assertEqual((destination / "existing.txt").read_bytes(), b"new value")
            self.assertEqual((destination / "nested" / "created.txt").read_bytes(), b"created")

    def test_skips_traversal_ignore_and_link_entries(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "destination"
            archive_buffer = io.BytesIO()
            with tarfile.open(fileobj=archive_buffer, mode="w") as archive:
                for name, payload in (("../escaped.txt", b"bad"), (".ignore.txt", b"secret"), ("nested/.ignore.txt", b"secret")):
                    info = tarfile.TarInfo(name)
                    info.size = len(payload)
                    archive.addfile(info, io.BytesIO(payload))
                link = tarfile.TarInfo("linked.txt")
                link.type = tarfile.SYMTYPE
                link.linkname = "../escaped.txt"
                archive.addfile(link)
            archive_buffer.seek(0)
            logs = []
            result = plnc.safe_extract_tar_stream(archive_buffer, destination, logs.append)
            self.assertEqual(result[0], 0)
            self.assertGreaterEqual(result[2], 4)
            self.assertFalse((Path(temporary) / "escaped.txt").exists())
            self.assertFalse((destination / ".ignore.txt").exists())
            self.assertFalse((destination / "nested" / ".ignore.txt").exists())
            self.assertFalse((destination / "linked.txt").exists())

    def test_incomplete_file_does_not_destroy_existing_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            target = destination / "important.bin"
            target.write_bytes(b"original-data")
            archive_buffer = io.BytesIO()
            with tarfile.open(fileobj=archive_buffer, mode="w") as archive:
                info = tarfile.TarInfo("important.bin")
                info.size = 100
                archive.addfile(info, io.BytesIO(b"x" * 100))
            truncated = io.BytesIO(archive_buffer.getvalue()[: 512 + 7])
            try:
                plnc.safe_extract_tar_stream(truncated, destination, lambda _message: None)
            except (tarfile.ReadError, EOFError):
                pass
            self.assertEqual(target.read_bytes(), b"original-data")
            self.assertEqual(list(destination.glob(".plnc-*.part")), [])


class TransferIntegrationTests(unittest.TestCase):
    def _two_ports(self):
        list_port = free_tcp_port()
        data_port = free_tcp_port()
        while data_port == list_port:
            data_port = free_tcp_port()
        return list_port, data_port

    def test_sender_receiver_skip_overwrite_and_acknowledgement(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "destination"
            source.mkdir()
            destination.mkdir()
            (source / "same.txt").write_text("new contents", encoding="utf-8")
            (source / "fresh.txt").write_text("fresh", encoding="utf-8")
            (source / ".ignore.txt").write_text("must not transfer", encoding="utf-8")
            (destination / "same.txt").write_text("keep existing", encoding="utf-8")
            list_port, data_port = self._two_ports()
            logs = []
            receiver = plnc.ReceiverServer(destination, "127.0.0.1", list_port, data_port, logs.append)
            receiver.start()
            try:
                sent_files, _ = plnc.send_transfer(
                    source, True, "127.0.0.1", False, list_port, data_port, logs.append
                )
                self.assertEqual(sent_files, 1)
                self.assertEqual((destination / "same.txt").read_text(encoding="utf-8"), "keep existing")
                self.assertEqual((destination / "fresh.txt").read_text(encoding="utf-8"), "fresh")
                self.assertFalse((destination / ".ignore.txt").exists())
                self.assertTrue(any(message.startswith("Receiver completed extraction:") for message in logs))

                plnc.send_transfer(source, True, "127.0.0.1", True, list_port, data_port, logs.append)
                self.assertEqual((destination / "same.txt").read_text(encoding="utf-8"), "new contents")
            finally:
                receiver.stop()

    def test_legacy_sender_can_send_to_new_receiver(self):
        """A sender that sends no capability marker still gets the old plain list."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            destination = root / "destination"
            source_file = root / "legacy-sender.txt"
            source_file.write_text("legacy payload", encoding="utf-8")
            list_port, data_port = self._two_ports()
            receiver = plnc.ReceiverServer(destination, "127.0.0.1", list_port, data_port, lambda _message: None)
            receiver.start()
            try:
                with socket.create_connection(("127.0.0.1", list_port), timeout=3) as client:
                    client.settimeout(3)
                    with client.makefile("rb") as reader:
                        listed = reader.read()
                self.assertEqual(listed, b"")

                with socket.create_connection(("127.0.0.1", data_port), timeout=3) as client:
                    writer = client.makefile("wb")
                    with tarfile.open(fileobj=writer, mode="w|", format=tarfile.PAX_FORMAT) as archive:
                        archive.add(source_file, arcname="./legacy-sender.txt", recursive=False)
                    writer.flush()
                    writer.close()
                    client.shutdown(socket.SHUT_WR)

                deadline = time.time() + 3
                target = destination / "legacy-sender.txt"
                while time.time() < deadline:
                    if target.exists() and target.read_text(encoding="utf-8") == "legacy payload":
                        break
                    time.sleep(0.02)
                self.assertEqual(target.read_text(encoding="utf-8"), "legacy payload")
            finally:
                receiver.stop()

    def test_new_sender_remains_compatible_with_legacy_receiver(self):
        """A legacy receiver returns a plain list and does not send an ACK."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.txt"
            source.write_text("sent to legacy receiver", encoding="utf-8")
            list_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            data_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            list_listener.bind(("127.0.0.1", 0))
            data_listener.bind(("127.0.0.1", 0))
            list_port = list_listener.getsockname()[1]
            data_port = data_listener.getsockname()[1]
            while data_port == list_port:
                data_listener.close()
                data_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                data_listener.bind(("127.0.0.1", 0))
                data_port = data_listener.getsockname()[1]
            list_listener.listen(1)
            data_listener.listen(1)
            received_names = []
            server_errors = []

            def legacy_server():
                try:
                    client, _ = list_listener.accept()
                    with client:
                        # Deliberately ignore the optional capability request.
                        client.sendall(b"./already-there.txt\n")
                        client.shutdown(socket.SHUT_WR)
                    client, _ = data_listener.accept()
                    with client:
                        reader = client.makefile("rb")
                        try:
                            with tarfile.open(fileobj=reader, mode="r|*") as archive:
                                received_names.extend(member.name for member in archive)
                        finally:
                            reader.close()
                except Exception as exc:
                    server_errors.append(exc)
                finally:
                    list_listener.close()
                    data_listener.close()

            server_thread = threading.Thread(target=legacy_server, daemon=True)
            server_thread.start()
            logs = []
            try:
                plnc.send_transfer(source, False, "127.0.0.1", False, list_port, data_port, logs.append)
            finally:
                server_thread.join(timeout=5)
            self.assertFalse(server_thread.is_alive())
            self.assertFalse(server_errors, server_errors)
            self.assertIn("./source.txt", received_names)
            self.assertTrue(any("legacy receiver" in message for message in logs))

    def test_receiver_case_matching_uses_its_filesystem_behavior(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "destination"
            source.mkdir()
            destination.mkdir()
            (source / "readme.txt").write_text("sender", encoding="utf-8")
            (destination / "README.txt").write_text("receiver", encoding="utf-8")
            list_port, data_port = self._two_ports()
            receiver = plnc.ReceiverServer(destination, "127.0.0.1", list_port, data_port, lambda _message: None)
            receiver.start()
            try:
                sent_files, _ = plnc.send_transfer(
                    source, True, "127.0.0.1", False, list_port, data_port, lambda _message: None
                )
                if os.name == "nt":
                    self.assertEqual(sent_files, 0)
                    self.assertEqual((destination / "README.txt").read_text(encoding="utf-8"), "receiver")
                else:
                    self.assertEqual(sent_files, 1)
                    self.assertEqual((destination / "README.txt").read_text(encoding="utf-8"), "receiver")
                    self.assertEqual((destination / "readme.txt").read_text(encoding="utf-8"), "sender")
            finally:
                receiver.stop()


if __name__ == "__main__":
    unittest.main()
