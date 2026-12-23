"""Compatibility with the native Roster Fix v1 immutable companion store."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import roster_store as store


SPECIES = {71710: (4, 557, 494, 0x1020304050607080)}
SCANS = {71710: 200}


class CodecTests(unittest.TestCase):
    def test_native_store_tests_cpp_vector(self):
        token, data = store.encode(SPECIES, SCANS)
        self.assertEqual(token.hex(), "39ad372c6cca8d9153a3ad5ebebf")
        self.assertEqual(len(data), 72)
        self.assertEqual(store.decode(data, token), (SPECIES, SCANS))

    def test_limits_and_independent_lists(self):
        species = {i: (65535, 32768, 65535, 2**64 - 1) for i in range(9999, 0, -1)}
        scans = {i: 200 for i in reversed(species)}
        for rows in ((species, scans), (species, {}), ({}, scans)):
            token, data = store.encode(*rows)
            self.assertEqual(store.decode(data, token), rows)
        for bad in ((species, {**scans, 10000: 12}), ({**species, 10000: (0, 0, 0, 0)}, scans),
                    ({}, {}), ({3: (0, 0, 0, -1)}, {}), ({}, {7: 65536}),
                    ({}, {store.MARKER_ID: 1}), ({True: (1, 0, 0, 0)}, {})):
            with self.assertRaises(ValueError):
                store.encode(*bad)

    def test_bad_header_digest_token_and_length(self):
        token, data = store.encode(SPECIES, SCANS)
        for invalid in (b"", data[:12], data + b"\0", data[:-1], b"!" + data[1:],
                        data[:-1] + bytes([data[-1] ^ 1])):
            with self.assertRaises(ValueError):
                store.decode(invalid, token)
        for bad_token in (b"", bytes(14), token.hex()):
            with self.assertRaises(ValueError):
                store.decode(data, bad_token)

    def test_well_formed_checksum_cannot_hide_invalid_ids(self):
        for ids in ((0,), (-3,), (store.MARKER_ID,), (10, 10), (7, 1)):
            for species in (True, False):
                counts = (len(ids), 0) if species else (0, len(ids))
                raw = struct.pack("<8sII", b"DSTSEX\x01\x00", *counts)
                for identifier in ids:
                    raw += struct.pack("<i14x" if species else "<i2x", identifier)
                digest = hashlib.sha256(raw).digest()
                with self.assertRaises(ValueError):
                    store.decode(raw + digest, digest[:14])


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "DSTS Ω" / "RosterFix"
        self.token, self.data = store.encode(SPECIES, SCANS)
        filename = self.token.hex() + ".dstsx"
        self.primary = self.root / filename
        self.backup = self.root / "backup" / filename

    def publish(self):
        store.publish(self.root, self.token, self.data)

    def test_idempotent_concurrent_writes_and_old_snapshots(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.publish(), range(8)))
        times = [f.stat().st_mtime_ns for f in (self.primary, self.backup)]
        self.publish()
        next_token, new = store.encode(SPECIES, {71710: 201})
        store.publish(self.root, next_token, new)
        self.assertEqual(store.load(self.root, self.token), (SPECIES, SCANS))
        self.assertEqual(store.load(self.root, next_token), (SPECIES, {71710: 201}))
        self.assertEqual(times, [f.stat().st_mtime_ns for f in (self.primary, self.backup)])
        self.assertEqual(len(list(self.root.rglob("*.dstsx"))), 4)
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_recover_backup_repair_preserves_damaged_files(self):
        self.publish()
        bad = b"!" * 250000
        self.primary.write_bytes(bad)
        self.assertEqual(store.load(self.root, self.token), (SPECIES, SCANS))
        self.assertEqual(self.primary.read_bytes(), bad)
        self.backup.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "companion and backup"):
            store.load(self.root, self.token)
        self.publish()
        self.assertEqual(self.primary.read_bytes(), self.data)
        self.assertEqual(self.backup.read_bytes(), self.data)
        self.assertEqual({p.read_bytes() for p in self.root.rglob("*.damaged")}, {bad, b"broken"})

    def test_missing_and_invalid_input_have_no_side_effects(self):
        with self.assertRaises(ValueError):
            store.load(self.root, self.token)
        with self.assertRaises(ValueError):
            store.publish(self.root, self.token, self.data[:-1])
        self.assertFalse(self.root.exists())

    def test_failed_flush_preserves_old_copy_and_stops_before_primary(self):
        self.backup.parent.mkdir(parents=True)
        self.backup.write_bytes(b"old")
        with patch("roster_store.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.publish()
        self.assertFalse(self.primary.exists())
        self.assertEqual(self.backup.read_bytes(), b"old")
        self.assertFalse(list(self.root.rglob("*.tmp")))

    def test_never_replace_an_unreadable_target(self):
        self.primary.mkdir(parents=True)
        with self.assertRaises(OSError):
            self.publish()
        self.assertTrue(self.primary.is_dir())
        self.assertEqual(self.backup.read_bytes(), self.data)


if __name__ == "__main__":
    unittest.main()
