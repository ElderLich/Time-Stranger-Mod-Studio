"""Transfer Time Stranger v5 roster tables using the Roster Fix v1 save format."""
from dataclasses import dataclass
import struct

import roster_store


HEADER_SIZE = 0x400
SCAN_OFFSET = HEADER_SIZE + 0x5BF08
GUIDE_OFFSET = HEADER_SIZE + 0x5CEA8
AUX_OFFSET = HEADER_SIZE + 0x2F2240
CAPACITY = 1000
REGISTERED = 0x04
_ROW = struct.Struct("<iHHQ")
RECORD_SIZE = _ROW.size
_SCAN = struct.Struct("<hH")
_AUX = struct.Struct("<H")
_LAST = GUIDE_OFFSET + (CAPACITY - 1) * RECORD_SIZE
_LAST_AUX = AUX_OFFSET + (CAPACITY - 1) * 2


@dataclass(frozen=True)
class Changes:
    updated: int
    added: int
    removed: tuple[int, ...]
    removed_scans: tuple[int, ...]
    used: int
    capacity: int
    extra_species: int
    extra_scans: int

    @property
    def changed(self):
        return bool(self.updated or self.added or self.removed or self.removed_scans)


def _read_species(plain):
    species, positions = {}, {}
    token = None
    for index in range(CAPACITY):
        offset = GUIDE_OFFSET + index * RECORD_SIZE
        identifier, flags, value, extra = _ROW.unpack_from(plain, offset)
        aux, = _AUX.unpack_from(plain, AUX_OFFSET + 2 * index)
        if identifier == roster_store.MARKER_ID and offset == _LAST:
            token = bytes(plain[offset + 4:offset + 16] + plain[_LAST_AUX:_LAST_AUX + 2])
        elif not identifier:
            if flags or value or aux or extra:
                raise ValueError("An empty Field Guide record contains unexpected data.")
        elif identifier < 0 or identifier == roster_store.MARKER_ID or identifier in species:
            raise ValueError("The save contains an invalid or repeated Field Guide species ID.")
        else:
            species[identifier] = (flags, value, aux, extra)
            positions[identifier] = index
    return species, positions, token


def _read_scans(plain, species, extended, known):
    # A legacy slot can contain a signed, truncated scan ID. Resolve it only
    # against the original slot, before a new unlock can introduce aliases.
    matches = {}
    if not extended:
        for identifier in species:
            low = identifier & 0xFFFF
            matches[low] = None if low in matches else identifier
    scans = {}
    for index in range(CAPACITY):
        identifier, percent = _SCAN.unpack_from(plain, SCAN_OFFSET + index * 4)
        if not identifier:
            if percent:
                raise ValueError("An empty scan record contains unexpected progress.")
            continue
        if not extended and identifier not in species and identifier not in known:
            low = identifier & 0xFFFF
            if low in matches and not matches[low] and percent:
                raise ValueError(f"Ambiguous legacy scan ID {identifier}. Open and save with Roster Fix first.")
            identifier = matches.get(low) or identifier
        if identifier < 0 or identifier in scans:
            if not extended and not percent:
                continue
            raise ValueError("The save contains an invalid or repeated scan ID.")
        scans[identifier] = percent
    return scans


def _merge(native, overflow):
    if len(native) + len(overflow) > roster_store.LIMIT or not native.keys().isdisjoint(overflow):
        raise ValueError("Too many or repeated records across the save and its Roster Fix companion.")
    native.update(overflow)


def read_roster(plain, directory, known=(), *, staged=None):
    """Return all progress, plus native positions for stable in-place edits."""
    species, positions, token = _read_species(plain)
    if token is not None and directory is None:
        raise ValueError("This slot requires Time Stranger Roster Fix. Enable it before editing.")
    scans = _read_scans(plain, species, token is not None, known)
    counts = (0, 0)
    if token is not None:
        extra, wide = (roster_store.decode(staged, token) if staged is not None
                       else roster_store.load(directory, token))
        _merge(species, extra)
        _merge(scans, wide)
        counts = len(extra), len(wide)
    if not species:
        raise ValueError("The save contains no native Field Guide species records.")
    return species, scans, positions, counts


def _write_species(plain, native, positions, token):
    plain[GUIDE_OFFSET:GUIDE_OFFSET + CAPACITY * RECORD_SIZE] = bytes(CAPACITY * RECORD_SIZE)
    plain[AUX_OFFSET:AUX_OFFSET + CAPACITY * 2] = bytes(CAPACITY * 2)
    limit = CAPACITY - int(token is not None)
    occupied = {positions[i] for i in native if i in positions and positions[i] < limit}
    free = (n for n in range(limit) if n not in occupied)
    for identifier, (flags, value, aux, extra) in native.items():
        index = positions.get(identifier, limit)
        if index >= limit:
            index = next(free)
        _ROW.pack_into(plain, GUIDE_OFFSET + index * RECORD_SIZE, identifier, flags, value, extra)
        _AUX.pack_into(plain, AUX_OFFSET + index * 2, aux)
    if token is not None:
        struct.pack_into("<i12s", plain, _LAST, roster_store.MARKER_ID, token[:12])
        plain[_LAST_AUX:_LAST_AUX + 2] = token[12:]


def register(plain, ids, directory=None, installed_ids=None):
    """Stage an unlock. Only a complete inventory may authorize removing empty rows."""
    if not ids or any(type(i) is not int or not 0 < i <= 0x7FFFFFFF
                      or i == roster_store.MARKER_ID for i in ids):
        raise ValueError("A catalogue of positive Digimon status IDs is required.")
    known = frozenset(ids).union(installed_ids or ())
    species, scans, positions, counts = read_roster(plain, directory, known)
    removed, removed_scans = (), ()
    if installed_ids is not None:
        # A previous unlock may be the only bit present for an uninstalled
        # species. Never discard acquired progress, even for an unknown ID.
        removed = tuple(i for i, row in species.items() if i not in known
                        and row in ((0, 0, 0, 0), (REGISTERED, 0, 0, 0)) and not scans.get(i))
        for i in removed:
            del species[i]
        removed_scans = tuple(i for i, value in scans.items() if not value
                              and i not in known and i not in species)
        for i in removed_scans:
            del scans[i]

    capacity = roster_store.LIMIT if directory is not None else CAPACITY
    missing = sorted(set(ids).difference(species))
    if len(species) + len(missing) > capacity:
        hint = " Enable Time Stranger Roster Fix for expanded saves." if directory is None else ""
        raise ValueError(f"The catalogue needs {len(missing)} more species records. "
                         f"This save has {capacity - len(species)} free records out of {capacity}.{hint}")
    updated = 0
    for identifier in ids:
        if identifier in species:
            flags, *other = species[identifier]
            if not flags & REGISTERED:
                species[identifier] = (flags | REGISTERED, *other)
                updated += 1
    species.update((i, (REGISTERED, 0, 0, 0)) for i in missing)
    if not (updated or missing or removed or removed_scans):
        return bytes(plain), Changes(0, 0, (), (), len(species), capacity, *counts), None

    native_scans, wide = {}, {}
    if directory is not None or removed_scans:
        for i, percent in scans.items():
            if i <= 32767 and len(native_scans) < CAPACITY:
                native_scans[i] = percent
            else:
                wide[i] = percent
        if wide and directory is None:
            raise ValueError("Enable Time Stranger Roster Fix to preserve wide scan IDs during cleanup.")
    extended = len(species) > CAPACITY or bool(wide)
    limit = CAPACITY - int(extended)
    items = list(species.items())
    native, overflow = dict(items[:limit]), dict(items[limit:])
    snapshot = roster_store.encode(overflow, wide) if extended else None
    result = bytearray(plain)
    if extended or any(counts) or removed_scans:
        result[SCAN_OFFSET:GUIDE_OFFSET] = bytes(CAPACITY * 4)
        for index, row in enumerate(native_scans.items()):
            _SCAN.pack_into(result, SCAN_OFFSET + index * 4, *row)
    _write_species(result, native, {} if removed else positions, snapshot[0] if snapshot else None)
    final_species, final_scans, _, sizes = read_roster(
        result, directory, known, staged=snapshot[1] if snapshot else None)
    if final_species != species or final_scans != scans:
        raise ValueError("The prepared Field Guide did not preserve all species and scans.")
    changes = Changes(updated, len(missing), removed, removed_scans, len(species), capacity, *sizes)
    return bytes(result), changes, snapshot
