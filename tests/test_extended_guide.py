import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import field_guide_unlock as guide
import roster_records as records
import roster_store
from field_guide_slots import Inventory, Entry
from roster_profile import RosterProfile


class ExtendedGuideTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = self.root / "RosterFix"
        self.slot = self.root / "0001.bin"
        self.plain = bytearray(guide.SAVE_SIZE)
        header = b"5, 3097152, 176, 0, Tester"
        self.plain[:len(header)] = header
        self.record(0, 1, 0x8101, 0x1234, 0x5678, 0xDEADBEEF)
        self.scan(0, 1, 137)

    def record(self, n, identifier, flags=0, value=0, aux=0, extra=0):
        struct.pack_into("<iHHQ", self.plain, guide.GUIDE_OFFSET + 16 * n,
                         identifier, flags, value, extra)
        struct.pack_into("<H", self.plain, guide.AUX_OFFSET + n * 2, aux)

    def scan(self, n, identifier, percent):
        struct.pack_into("<HH", self.plain, guide.SCAN_OFFSET + 4 * n, identifier & 0xFFFF, percent)

    def test_limit_marker_position_and_auxiliary_word(self):
        ids = range(1, 1001)
        self.record(999, 1000, 2, 3, 5, 7)
        native, changes, snapshot = records.register(self.plain, ids, self.store)
        self.assertIsNone(snapshot)
        self.assertEqual(changes.used, 1000)
        full, changes, (token, raw) = records.register(native, range(1, 10000), self.store)
        self.assertEqual((changes.used, changes.extra_species), (9999, 9000))
        end = guide.GUIDE_OFFSET + 16 * 999
        self.assertEqual(full[end:end+16], struct.pack("<i", roster_store.MARKER_ID) + token[:12])
        self.assertEqual(full[guide.AUX_OFFSET + 1998:guide.AUX_OFFSET + 2000], token[12:])
        self.assertFalse(self.store.exists())
        self.assertEqual(roster_store.decode(raw, token)[0][1000], (6, 3, 5, 7))
        with self.assertRaisesRegex(ValueError, "free records"):
            records.register(native, range(1, 10001), self.store)

    def test_wide_legacy_scans_round_trip_with_other_progress(self):
        self.record(1, 71228, 8)
        self.record(2, 61000, 4)
        self.scan(1, 71228, 200)
        self.scan(2, 61000, 50)
        result, changes, (token, raw) = records.register(self.plain, [1, 71228], self.store)
        self.assertEqual((changes.extra_species, changes.extra_scans), (0, 2))
        self.assertEqual(roster_store.decode(raw, token), ({}, {71228: 200, 61000: 50}))
        roster_store.publish(self.store, token, raw)
        result, _, (token, raw) = records.register(result, range(1, 1100), self.store)
        rows, scans, _, _ = records.read_roster(result, self.store, staged=raw)
        self.assertEqual(scans, {1: 137, 71228: 200, 61000: 50})
        self.assertEqual(rows[1], (0x8105, 0x1234, 0x5678, 0xDEADBEEF))
        self.assertEqual(rows[71228], (12, 0, 0, 0))

    def test_ambiguous_scans_and_duplicate_overflow_are_rejected(self):
        self.record(1, 71228)
        self.record(2, 71228 + 65536)
        self.scan(1, 71228, 100)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            records.register(self.plain, [1], self.store)
        self.scan(1, 0, 0)
        token, raw = roster_store.encode({1: (1, 2, 3, 4)}, {})
        self.record(999, roster_store.MARKER_ID, aux=int.from_bytes(token[12:], "little"))
        start = guide.GUIDE_OFFSET + 999 * 16 + 4
        self.plain[start:start + 12] = token[:12]
        with self.assertRaisesRegex(ValueError, "repeated"):
            records.read_roster(self.plain, self.store, staged=raw)

    @unittest.skipUnless(os.name == "nt", "PC save support uses Windows CNG")
    def test_slot_edit_is_idempotent_and_requires_companion_on_reopen(self):
        original = guide._aes(bytes(self.plain), encrypt=True)
        self.slot.write_bytes(original)
        ids = range(1, 1081)
        plan = guide.preview_unlock(self.slot, ids, store_dir=self.store)
        self.assertFalse(self.store.exists())
        self.assertEqual(plan.changes.extra_species, 81)
        with patch.object(roster_store, "publish", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                guide.apply_unlock(plan)
        self.assertEqual(self.slot.read_bytes(), original)
        self.assertEqual(guide.apply_unlock(plan).read_bytes(), original)
        updated = self.slot.read_bytes()
        with self.assertRaisesRegex(ValueError, "requires"):
            guide.preview_unlock(self.slot, ids)
        again = guide.preview_unlock(self.slot, ids, store_dir=self.store)
        self.assertEqual(again.existing, 1080)
        self.assertIsNone(guide.apply_unlock(again))
        later = guide.preview_unlock(self.slot, range(1, 1082), store_dir=self.store)
        for path in self.store.rglob("*.dstsx"):
            path.write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError, "damaged"):
            guide.apply_unlock(later)
        self.assertEqual(self.slot.read_bytes(), updated)

    def test_removed_entries_with_progress_and_disabled_or_hidden_species_survive(self):
        active, disabled = self.root / "Active", self.root / "Disabled"
        inv = Inventory(self.root, mods={active: ("A", ""), disabled: ("B", "")})
        inv.add(Entry("Base", digimon_id=1, slot=2))
        inv.add(Entry("Active", mod=active, digimon_id=20, slot=1784))
        inv.add(Entry("Active", mod=active, digimon_id=21, slot=-1))
        inv.add(Entry("Disabled", mod=disabled, digimon_id=22, slot=1800))
        profile = RosterProfile(("a",))
        ids, installed = guide.catalogue(inv, profile)
        self.assertEqual(ids, {1, 20})
        self.assertEqual(installed, {1, 20, 21, 22})
        for n, identifier in enumerate([21, 22, 23, 24, 25], 1):
            self.record(n, identifier, 4 if identifier != 23 else 0)
        self.record(6, 26, 4, aux=5)
        self.record(7, 27, 1)
        self.scan(1, 23, 0)
        self.scan(2, 25, 30)
        plain, changes, _ = records.register(self.plain, ids, self.store, installed)
        self.assertEqual(changes.removed, (23, 24))
        self.assertEqual(changes.removed_scans, (23,))
        species, scans, _, _ = records.read_roster(plain, self.store)
        self.assertEqual(set(species), {1, 20, 21, 22, 25, 26, 27})
        self.assertEqual(species[26], (4, 0, 5, 0))
        self.assertEqual(scans, {1: 137, 25: 30})
        self.assertEqual(guide.catalogue(inv, RosterProfile()), ({1, 20, 22}, None))
        inv.warnings.append("Unreadable mod")
        self.assertIsNone(guide.catalogue(inv, profile)[1])
        self.assertFalse(records.register(self.plain, ids, self.store)[1].removed)

    def test_cleanup_can_return_to_native_without_destroying_older_saves(self):
        full, _, (token, raw) = records.register(self.plain, range(1, 1081), self.store)
        roster_store.publish(self.store, token, raw)
        native, changes, snapshot = records.register(full, [1], self.store, {1, 1050})
        self.assertIsNone(snapshot)
        self.assertTrue(changes.changed)
        self.assertEqual((changes.updated, changes.added, len(changes.removed)), (0, 0, 1078))
        self.assertEqual(set(records.read_roster(native, None)[0]), {1, 1050})
        self.assertEqual(len(records.read_roster(full, self.store)[0]), 1080)
