"""Roster Fix detection and Field Guide picker tests using isolated Reloaded profiles."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QListWidget, QPushButton

import digimon_editor as gui
from roster_profile import APP_ID, ROSTER_ID, read_roster_profile


FIX = "DSTS Digimon Field Guide Number Error Fix"


class RosterProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.mods = root / "Mods"
        self.config = root / "Apps" / APP_ID / "AppConfig.json"
        self.config.parent.mkdir(parents=True)
        self.roster = self.mods / "Plugins" / "Roster"
        self.roster.mkdir(parents=True)
        (self.roster / "ModConfig.json").write_text(json.dumps({
            "ModId": ROSTER_ID, "ModNativeDll64": "Roster9999.dll",
        }))
        (self.roster / "Roster9999.dll").write_bytes(b"fixture")
        self.enable("other", ROSTER_ID)

    def enable(self, *ids):
        self.config.write_text(json.dumps({"AppId": APP_ID, "EnabledMods": ids}), encoding="utf-8-sig")

    def panels(self):
        for archive in ("app_0", "patch"):
            panel = self.roster / "mvgl-loader" / archive
            (panel / "images").mkdir(parents=True)
            for file in ("ui_digivice_reference_num.geom", "ui_digivice_reference_num.nlst",
                         "images/ui_digivice_reference_num_blank.img"):
                (panel / file).write_bytes(b"panel")

    def test_full_requires_enabled_single_install_and_complete_display(self):
        incomplete = read_roster_profile(self.mods)
        self.assertTrue(incomplete.roster_enabled)
        self.assertTrue(incomplete.warnings)
        self.assertEqual(incomplete.guide_max, 999)
        self.panels()
        full = read_roster_profile(self.mods)
        self.assertEqual(full.enabled_ids, ("other", ROSTER_ID))
        self.assertEqual(full.roster_path, self.roster)
        self.assertEqual(full.guide_max, 9999)
        self.assertFalse(full.warnings)
        duplicate = self.mods / "Other copy"
        duplicate.mkdir()
        (duplicate / "ModConfig.json").write_bytes((self.roster / "ModConfig.json").read_bytes())
        self.assertFalse(read_roster_profile(self.mods).roster_enabled)
        (duplicate / "ModConfig.json").unlink()
        (self.roster / "Roster9999.dll").write_bytes(b"")
        self.assertFalse(read_roster_profile(self.mods).roster_enabled)

    def test_unavailable_profile_is_distinct_from_disabled(self):
        self.panels()
        self.enable()
        disabled = read_roster_profile(self.mods)
        self.assertEqual(disabled.enabled_ids, ())
        self.assertFalse(disabled.roster_enabled)
        self.assertEqual(disabled.guide_max, 999)
        for malformed in ("bad JSON", "{}", '{"EnabledMods":[1]}', '{"AppId":"other","EnabledMods":[]}'):
            self.config.write_text(malformed)
            self.assertIsNone(read_roster_profile(self.mods).enabled_ids)
        self.config.unlink()
        self.assertIsNone(read_roster_profile(self.mods).enabled_ids)

    def test_companion_needs_separate_enabled_number_plugin_and_full_rejects_conflict(self):
        marker = self.roster / "UseExistingGuide.txt"
        marker.touch()
        other = self.mods / "Guide fix"
        other.mkdir()
        (other / "ModConfig.json").write_text(json.dumps({"ModId": FIX, "ModDll": FIX + ".dll"}))
        self.enable(ROSTER_ID, FIX)
        self.assertEqual(read_roster_profile(self.mods).guide_max, 999)
        (other / (FIX + ".dll")).write_bytes(b"fixture")
        self.enable(ROSTER_ID)
        self.assertEqual(read_roster_profile(self.mods).guide_max, 999)
        self.enable(ROSTER_ID, FIX)
        self.assertEqual(read_roster_profile(self.mods).guide_max, 9999)
        marker.unlink()
        self.panels()
        self.assertEqual(read_roster_profile(self.mods).guide_max, 999)

    def test_expanded_picker_skips_occupied_numbers_and_rechecks_profile(self):
        self.panels()
        app = QApplication.instance() or QApplication([])
        observed = []

        def choose():
            dialog = app.activeModalWidget()
            guide = dialog.findChild(QListWidget)
            observed.append((guide.count(), guide.currentItem().text()))
            dialog.findChild(QPushButton, "firstFreeButton").click()

        occupied = {i: ["used"] for i in range(500, 1001)}
        with patch.object(gui, "get_default_mod_loader_path", return_value=self.mods), \
                patch.object(gui, "collect_field_guide_usage", return_value=occupied):
            self.assertEqual(gui.first_free_field_guide_id(None), 1001)
            QTimer.singleShot(0, choose)
            self.assertEqual(gui.choose_field_guide_id(None, None, current_value=9999), 1001)
            self.assertEqual(observed, [(9500, "9999  free")])
            self.enable()
            self.assertEqual(gui.first_free_field_guide_id(None), -1)


if __name__ == "__main__":
    unittest.main()
