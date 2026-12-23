"""Read Time Stranger's active Reloaded II profile without loading any plugins."""
import json
from dataclasses import dataclass
from pathlib import Path


APP_ID = "digimon story time stranger.exe"
ROSTER_ID = "DSTS.misc.Roster9999"
NUMBER_FIX_IDS = ("DSTS Digimon Field Guide Number Error Fix", "DSTS.Digipedia1000")
STANDARD_GUIDE_MAX = 999
EXPANDED_GUIDE_MAX = 9999


@dataclass(frozen=True)
class RosterProfile:
    enabled_ids: tuple[str, ...] | None = None
    roster_path: Path | None = None
    guide_max: int = STANDARD_GUIDE_MAX
    warnings: tuple[str, ...] = ()

    @property
    def roster_enabled(self) -> bool:
        # Both editions support expanded saves even if their guide display is incomplete.
        return self.roster_path is not None


def _read_config(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def _nonempty(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def is_redirected(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def iter_mod_folders(root):
    """Direct installs and grouped Reloaded mods, stopping before payloads and backups."""
    for folder in sorted(root.iterdir(), key=lambda p: p.name.casefold()):
        if not folder.is_dir():
            continue
        if (is_redirected(folder) or (folder / "ModConfig.json").is_file()
                or (folder / "dsts-loader").is_dir() or (folder / "dts-loader").is_dir()):
            yield folder
            continue
        for nested in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
            if nested.is_dir() and (is_redirected(nested) or (nested / "ModConfig.json").is_file()):
                yield nested


def _plugin_configs(root, enabled):
    for folder in iter_mod_folders(root):
        path = folder / "ModConfig.json"
        if is_redirected(folder) or is_redirected(path):
            continue
        try:
            config = _read_config(path)
        except (OSError, ValueError):
            continue
        mod_id = config.get("ModId")
        if isinstance(mod_id, str) and mod_id.casefold() in enabled:
            yield mod_id.casefold(), folder, config


def _has_number_fix(folder, config):
    for key in ("ModDll", "ModNativeDll64", "ModR2RManagedDll64"):
        dll = config.get(key)
        if isinstance(dll, str) and any(dll.casefold() == name.casefold() + ".dll" for name in NUMBER_FIX_IDS):
            if _nonempty(folder / dll):
                return True
    return False


def _has_guide_files(folder):
    return all(
        _nonempty(folder / "mvgl-loader" / archive / filename)
        for archive in ("app_0", "patch")
        for filename in ("ui_digivice_reference_num.geom", "ui_digivice_reference_num.nlst",
                         "images/ui_digivice_reference_num_blank.img")
    )


def read_roster_profile(mods_root) -> RosterProfile:
    """Return IDs in load order. None means unknown, while () means all mods disabled."""
    root = Path(mods_root).resolve()
    app_config = root.parent / "Apps" / APP_ID / "AppConfig.json"
    try:
        data = _read_config(app_config)
        mods = data.get("EnabledMods")
        if (str(data.get("AppId", APP_ID)).casefold() != APP_ID or not isinstance(mods, list)
                or not all(isinstance(item, str) and item.strip() for item in mods)):
            raise ValueError(f"Invalid Time Stranger profile in {app_config}")
    except (OSError, ValueError) as exc:
        return RosterProfile(warnings=(f"Could not read the active Reloaded II profile. {exc}",))

    ids = tuple(mods)
    enabled = {item.casefold() for item in ids}
    if ROSTER_ID.casefold() not in enabled:
        return RosterProfile(ids)

    try:
        plugins = list(_plugin_configs(root, enabled))
    except OSError as exc:
        return RosterProfile(ids, warnings=(f"Could not inspect Roster Fix. {exc}",))
    installs = [(path, cfg) for mid, path, cfg in plugins if mid == ROSTER_ID.casefold()]
    if len(installs) != 1:
        return RosterProfile(ids, warnings=(f"Expected one enabled Roster Fix installation. Found {len(installs)}.",))
    folder, config = installs[0]
    dll = config.get("ModNativeDll64")
    if str(dll).casefold() != "roster9999.dll" or not _nonempty(folder / dll):
        return RosterProfile(ids, warnings=(f"Missing or misconfigured Roster9999.dll in {folder}.",))

    external = any(_has_number_fix(path, cfg) for _, path, cfg in plugins)
    if (folder / "UseExistingGuide.txt").is_file():
        if not external:
            return RosterProfile(ids, folder, warnings=("Roster Fix Companion needs the enabled Field Guide Number Error Fix to display numbers above 999.",))
    elif external:
        return RosterProfile(ids, folder, warnings=("Disable the separate Field Guide Number Error Fix when using Roster Fix Full.",))
    elif not _has_guide_files(folder):
        return RosterProfile(ids, folder, warnings=("Roster Fix Full is missing Field Guide display files.",))
    return RosterProfile(ids, folder, EXPANDED_GUIDE_MAX)
