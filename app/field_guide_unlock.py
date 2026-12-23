"""Register Digipedia entries in native and Roster Fix version 5 PC saves."""
import ctypes
import hashlib
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QLockFile, Qt
from PyQt6.QtWidgets import QFileDialog, QMessageBox

import roster_store
from roster_profile import read_roster_profile
from roster_records import (
    AUX_OFFSET, CAPACITY, GUIDE_OFFSET, HEADER_SIZE, RECORD_SIZE, REGISTERED,
    SCAN_OFFSET, Changes, register,
)


PAYLOAD_SIZE = 0x2F4240
SAVE_SIZE = HEADER_SIZE + PAYLOAD_SIZE
_HEADER = re.compile(rb"5,\s*3097152,\s*176,")


def _aes(data, *, encrypt):
    """Time Stranger's PC format uses AES-128 ECB without padding."""
    if os.name != "nt":
        raise OSError("Editing Time Stranger PC saves requires Windows.")
    from ctypes import byref, c_uint32, c_void_p, c_wchar_p
    bcrypt = ctypes.WinDLL("bcrypt")

    def call(name, types, *args):
        function = getattr(bcrypt, name)
        function.argtypes = types
        function.restype = ctypes.c_int32
        status = function(*args)
        if status != 0:
            raise OSError(f"Windows AES failed at {name} (0x{status & 0xffffffff:08x}).")

    algorithm = c_void_p()
    key = c_void_p()
    output = ctypes.create_string_buffer(len(data))
    written = c_uint32()
    p, u = c_void_p, c_uint32
    call("BCryptOpenAlgorithmProvider", [p, c_wchar_p, c_wchar_p, u],
         byref(algorithm), "AES", None, 0)
    try:
        mode = ctypes.create_unicode_buffer("ChainingModeECB")
        call("BCryptSetProperty", [p, c_wchar_p, p, u, u],
             algorithm, "ChainingMode", mode, ctypes.sizeof(mode), 0)
        # The game's fixed on-disk format key (DSTS-Save-Editor, save_crypto.py).
        call("BCryptGenerateSymmetricKey", [p, p, p, u, p, u, u],
             algorithm, byref(key), None, 0, b"3962776754555883", 16, 0)
        try:
            call("BCryptEncrypt" if encrypt else "BCryptDecrypt",
                 [p, p, u, p, p, u, p, u, p, u],
                 key, data, len(data), None, None, 0, output, len(data), byref(written), 0)
            if written.value != len(data):
                raise OSError("Windows AES returned an incomplete save.")
            return output.raw
        finally:
            call("BCryptDestroyKey", [p], key)
    finally:
        call("BCryptCloseAlgorithmProvider", [p, u], algorithm, 0)


@dataclass(frozen=True)
class UnlockPlan:
    path: Path
    digest: bytes
    ids: tuple[int, ...]
    installed_ids: frozenset[int] | None
    store_dir: Path | None
    changes: Changes

    @property
    def existing(self):
        return len(self.ids) - self.updated - self.added

    @property
    def updated(self):
        return self.changes.updated

    @property
    def added(self):
        return self.changes.added


def _prepare(ciphertext, ids, store_dir, installed_ids):
    if len(ciphertext) != SAVE_SIZE:
        raise ValueError("Select a Time Stranger PC savedata slot (3,098,176 bytes).")
    plain = _aes(ciphertext, encrypt=False)
    if not _HEADER.match(plain) or 0 not in plain[:HEADER_SIZE]:
        raise ValueError("The selected file does not have a supported version 5 PC save header.")
    return register(plain, ids, store_dir, installed_ids)


def preview_unlock(path, digimon_ids, *, store_dir=None, installed_ids=None):
    """Preview without writing a companion or backup, even for an extended save."""
    path = Path(path).resolve(strict=True)
    if path.stat().st_size != SAVE_SIZE:
        raise ValueError("Select a Time Stranger PC savedata slot (3,098,176 bytes).")
    raw = path.read_bytes()
    ids = tuple(sorted(set(digimon_ids)))
    installed = None if installed_ids is None else frozenset(installed_ids)
    directory = Path(store_dir).resolve() if store_dir is not None else None
    _, changes, _ = _prepare(raw, ids, directory, installed)
    return UnlockPlan(path, hashlib.sha256(raw).digest(), ids, installed, directory, changes)


def apply_unlock(plan):
    """Back up the exact previewed file, verify the candidate and replace atomically."""
    path = plan.path
    lock = QLockFile(str(path) + ".tsms-guide.lock")
    if not lock.tryLock(0):
        raise OSError("Time Stranger Mod Studio could not lock this save for editing.")
    temporary = None
    try:
        original = path.read_bytes()
        if hashlib.sha256(original).digest() != plan.digest:
            raise ValueError("This save changed after the preview. Select it again.")
        plain, changes, snapshot = _prepare(original, plan.ids, plan.store_dir, plan.installed_ids)
        if changes != plan.changes:
            raise ValueError("This roster changed after the preview. Select it again.")
        if not changes.changed:
            return None
        result = _aes(plain, encrypt=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".",
                                         suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            file.write(result)
            file.flush()
            os.fsync(file.fileno())
        if _aes(temporary.read_bytes(), encrypt=False) != plain:
            raise OSError("Could not verify the encrypted save before replacement.")
        backup_prefix = f"{path.name}.pre-guide-{datetime.now():%Y%m%d-%H%M%S}-"
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=backup_prefix,
                                         suffix=".bak", delete=False) as file:
            backup = Path(file.name)
            file.write(original)
            file.flush()
            os.fsync(file.fileno())
        if backup.read_bytes() != original:
            raise OSError(f"Could not verify the backup at {backup}.")
        if snapshot:
            roster_store.publish(plan.store_dir, *snapshot)
        if path.read_bytes() != original:
            raise ValueError("This save changed during the edit. Select it again.")
        os.replace(temporary, path)
        return backup
    finally:
        try:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        finally:
            lock.unlock()


def _steam_client_paths():
    if os.name == "nt":
        import winreg

        for hive, value, view in (
            (winreg.HKEY_CURRENT_USER, "SteamPath", 0),
            (winreg.HKEY_LOCAL_MACHINE, "InstallPath", winreg.KEY_WOW64_32KEY),
            (winreg.HKEY_LOCAL_MACHINE, "InstallPath", winreg.KEY_WOW64_64KEY),
        ):
            try:
                with winreg.OpenKey(hive, r"Software\Valve\Steam", 0, winreg.KEY_READ | view) as key:
                    folder, _ = winreg.QueryValueEx(key, value)
                    if folder:
                        yield Path(folder)
            except OSError:
                continue
    for variable in ("ProgramFiles(x86)", "ProgramFiles"):
        if folder := os.environ.get(variable):
            yield Path(folder) / "Steam"


def _steam_metadata(path):
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return ""


def find_steam_save_directory():
    """Locate the installed game's savedata folder across the user's Steam libraries."""
    libraries = []
    for client in dict.fromkeys(_steam_client_paths()):
        libraries.append(client)
        metadata = _steam_metadata(client / "steamapps" / "libraryfolders.vdf")
        # Modern entries use "path". Older Steam clients keyed library paths by number.
        for value in re.findall(r'^\s*"(?:path|\d+)"\s*"([^"\r\n]+)"', metadata, re.MULTILINE):
            library = Path(value.replace("\\\\", "\\"))
            if library.is_absolute():
                libraries.append(library)

    fallback = None
    for library in dict.fromkeys(libraries):
        steamapps = library / "steamapps"
        common = steamapps / "common"
        manifest = _steam_metadata(steamapps / "appmanifest_1984270.acf")
        install = re.search(r'^\s*"installdir"\s*"([^"\r\n]+)"', manifest, re.MULTILINE)
        if install:
            folder = install.group(1)
            if folder not in (".", "..") and Path(folder).name == folder:
                saves = common / folder / "gamedata" / "savedata"
                if saves.is_dir():
                    return saves
        standard = common / "Digimon Story Time Stranger" / "gamedata" / "savedata"
        if fallback is None and standard.is_dir():
            fallback = standard
    return fallback


def catalogue(inventory, profile):
    """Select enabled guide entries but protect all installed IDs during cleanup."""
    enabled = None if profile.enabled_ids is None else {i.casefold() for i in profile.enabled_ids}
    installed, ids = set(), set()
    for row in inventory.entries:
        if row.digimon_id is None or row.digimon_id <= 0:
            continue
        installed.add(row.digimon_id)
        if row.slot is None or row.slot < 0:
            continue
        if row.mod is None or enabled is None or inventory.mods[row.mod][0].casefold() in enabled:
            ids.add(row.digimon_id)
    has_stock = any(row.mod is None and row.digimon_id for row in inventory.entries)
    complete = enabled is not None and has_stock and not inventory.warnings
    return ids, installed if complete else None


def open_inventory_unlock(parent, inventory):
    profile = read_roster_profile(inventory.root)
    ids, installed = catalogue(inventory, profile)
    try:
        directory = roster_store.default_store_dir() if profile.roster_enabled else None
    except OSError as exc:
        QMessageBox.warning(parent, "Field Guide", str(exc))
        return
    def still_current():
        from field_guide_slots import scan_inventory
        if profile != read_roster_profile(inventory.root):
            return False
        return catalogue(scan_inventory(inventory.root, parent.loader), profile) == (ids, installed)

    open_field_guide_unlock(
        parent, ids, store_dir=directory, installed_ids=installed,
        inventory_warnings=(*inventory.warnings, *profile.warnings),
        profile_check=still_current)


def open_field_guide_unlock(parent, digimon_ids, *, inventory_warnings=(), store_dir=None,
                            installed_ids=None, profile_check=None):
    directory = find_steam_save_directory()
    chosen, _ = QFileDialog.getOpenFileName(
        parent, "Choose a save slot (autosave is 0000.bin or savedata00.dat)",
        str(directory) if directory else "",
        "Time Stranger slots (????.bin savedata*.dat);;Autosave only (0000.bin savedata00.dat);;All files (*)")
    if not chosen:
        return
    try:
        plan = preview_unlock(chosen, digimon_ids, store_dir=store_dir, installed_ids=installed_ids)
        changes = plan.changes
        title = "Unlock Field Guide"
        box = QMessageBox(parent)
        box.setWindowTitle(title)
        box.setTextFormat(Qt.TextFormat.PlainText)
        label = "Autosave" if plan.path.name.casefold() in {"0000.bin", "savedata00.dat"} else "Save slot"
        box.setText(f"{label} · {plan.path.name} · {len(plan.ids)} catalogued species")
        mode = "Roster Fix" if plan.store_dir else "Native"
        message = (f"Already registered: {plan.existing}\n"
                   f"Register existing records: {plan.updated}\n"
                   f"Add species: {plan.added}\n"
                   f"{mode} after edit: {changes.used:,} of {changes.capacity:,} records "
                   f"({changes.capacity - changes.used:,} free)")
        details = list(map(str, inventory_warnings))
        if installed_ids is None:
            message += "\nCleanup skipped because the installed roster could not be verified."
        else:
            message += (f"\nRemove empty entries for missing mods: {len(changes.removed)} species, "
                        f"{len(changes.removed_scans)} scans")
            for kind, removed in (("Species", changes.removed), ("Scans", changes.removed_scans)):
                if removed:
                    details.append(f"{kind} to remove: " + ", ".join(map(str, removed)))
            if changes.removed or changes.removed_scans:
                message += "\nOnly blank or registration-only entries without scan progress will be removed."
        if changes.extra_species or changes.extra_scans:
            message += (f"\n\nRoster Fix companion: {changes.extra_species} species, "
                        f"{changes.extra_scans} scans. Keep Roster Fix enabled and back up "
                        f"this folder with the save:\n{plan.store_dir}")
        if inventory_warnings:
            message += "\n\nCatalogue or profile warnings are available under Details."
        if details:
            box.setDetailedText("\n".join(details))
        if changes.changed:
            message += ("\n\nClose Time Stranger before applying. Mod Studio will back up this "
                        "slot before changing the Field Guide.")
            box.setStandardButtons(QMessageBox.StandardButton.Apply | QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        else:
            box.setStandardButtons(QMessageBox.StandardButton.Ok)
        box.setInformativeText(message)
        if box.exec() == QMessageBox.StandardButton.Apply:
            if profile_check and not profile_check():
                raise ValueError("Your Reloaded II profile or catalogue changed. Open the Field Guide again.")
            backup = apply_unlock(plan)
            if backup is not None:
                QMessageBox.information(parent, title, f"Registered {plan.updated + plan.added} species. "
                                        f"Removed {len(changes.removed)} empty species records "
                                        f"and {len(changes.removed_scans)} empty scans.\n\n"
                                        f"Original save backup:\n{backup}\n\n"
                                        f"To restore, close the game and copy this backup over {plan.path.name}.")
    except (ValueError, OSError) as exc:
        QMessageBox.warning(parent, "Field Guide", str(exc))
