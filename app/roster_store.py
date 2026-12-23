"""Roster Fix v1 immutable overflow snapshots. See Roster Fix/src/store.cpp."""
import hashlib
import os
from pathlib import Path
import stat
import struct
import tempfile
import threading


MARKER_ID = 0x7F395453
LIMIT = 9999
_MAGIC = b"DSTSEX\x01\x00"
_HEADER = struct.Struct("<8sII")
_SPECIES = struct.Struct("<iHHHQ")  # ID, flags, value, aux, extra
_SCAN = struct.Struct("<iH")
_TOKEN_SIZE = 14
_DIGEST_SIZE = hashlib.sha256().digest_size
_MAX_SIZE = _HEADER.size + LIMIT * (_SPECIES.size + _SCAN.size) + _DIGEST_SIZE
_WRITER = threading.Lock()


def default_store_dir():
    """Use the Windows user's Local AppData directory, including redirected profiles."""
    if os.name == "nt":
        import ctypes

        # CSIDL_LOCAL_APPDATA resolves the same folder as FOLDERID_LocalAppData.
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x1C, None, 0, buf) == 0 and buf.value:
            return Path(buf.value) / "DSTS" / "RosterFix"
    base = os.environ.get("LOCALAPPDATA")
    if not base or not Path(base).is_absolute():
        raise OSError("Could not locate Local AppData for Time Stranger Roster Fix.")
    return Path(base) / "DSTS" / "RosterFix"


def _validate_id(identifier):
    if type(identifier) is not int or not 0 < identifier <= 0x7FFFFFFF or identifier == MARKER_ID:
        raise ValueError(f"Invalid Roster Fix ID: {identifier!r}.")


def _validate_counts(ns, nc):
    if not (ns or nc) or max(ns, nc) > LIMIT:
        raise ValueError("Invalid Roster Fix species or scan count.")


def _validate_token(token):
    if not isinstance(token, bytes) or len(token) != _TOKEN_SIZE:
        raise ValueError("A Roster Fix reference must have 14 bytes.")


def encode(species, scans):
    """Return the save's 14-byte token and the complete little-endian .dstsx file."""
    _validate_counts(len(species), len(scans))
    data = bytearray(_HEADER.pack(_MAGIC, len(species), len(scans)))
    for rows, layout in ((species, _SPECIES), (scans, _SCAN)):
        for identifier in rows:
            _validate_id(identifier)
        for identifier, value in sorted(rows.items()):
            fields = (value,) if layout is _SCAN else value
            try:
                data.extend(layout.pack(identifier, *fields))
            except (TypeError, struct.error) as error:
                raise ValueError(f"Invalid Roster Fix row for ID {identifier}.") from error
    digest = hashlib.sha256(data).digest()
    return digest[:_TOKEN_SIZE], bytes(data) + digest


def decode(raw, token):
    """Verify a snapshot against the save reference before returning either table."""
    _validate_token(token)
    if not _HEADER.size + _DIGEST_SIZE <= len(raw) <= _MAX_SIZE:
        raise ValueError("Invalid Roster Fix companion size.")
    magic, ns, nc = _HEADER.unpack_from(raw)
    _validate_counts(ns, nc)
    size = _HEADER.size + ns * _SPECIES.size + nc * _SCAN.size
    if magic != _MAGIC or len(raw) != size + _DIGEST_SIZE:
        raise ValueError("Invalid Roster Fix v1 companion header.")
    digest = hashlib.sha256(raw[:size]).digest()
    if raw[size:] != digest or token != digest[:_TOKEN_SIZE]:
        raise ValueError("Roster Fix companion content does not match the save.")
    species, scans = {}, {}
    offset = _HEADER.size
    for count, layout, rows in ((ns, _SPECIES, species), (nc, _SCAN, scans)):
        previous = 0
        for _ in range(count):
            record = layout.unpack_from(raw, offset)
            offset += layout.size
            identifier = record[0]
            _validate_id(identifier)
            if identifier <= previous:
                raise ValueError("Repeated or unordered Roster Fix ID.")
            previous = identifier
            rows[identifier] = record[1] if layout is _SCAN else record[1:]
    return species, scans


def _paths(directory, token):
    _validate_token(token)
    directory = Path(directory)
    if not directory.is_absolute():
        raise ValueError("The Roster Fix folder must be an absolute path.")
    name = token.hex() + ".dstsx"
    return directory / name, directory / "backup" / name


def _read(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise OSError(f"Roster Fix expected a regular file at {path}.")
    with path.open("rb") as stream:
        return stream.read(_MAX_SIZE + 1)


def load(directory, token):
    """Try primary, then backup. Opening a save never repairs or creates files."""
    primary, backup = _paths(directory, token)
    try:
        return decode(_read(primary), token)
    except (OSError, ValueError):
        try:
            return decode(_read(backup), token)
        except (OSError, ValueError) as error:
            raise ValueError(f"Missing or damaged Roster Fix companion and backup for {primary}.") from error


def _publish_copy(path, token, raw):
    try:
        previous = _read(path)
    except FileNotFoundError:
        previous = None
    if previous == raw:
        return
    if previous is not None:
        try:
            decode(previous, token)
        except ValueError:
            pass  # Keep a damaged copy when publishing the verified replacement.
        else:
            raise ValueError(f"A different valid Roster Fix snapshot already exists at {path}.")

    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp",
                                         delete=False) as stream:
            temp = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if _read(temp) != raw:
            raise OSError(f"Could not verify the temporary Roster Fix file for {path}.")
        if previous is not None:
            try:
                if _read(path) == previous:
                    path.rename(temp.with_suffix(".damaged"))
            except FileNotFoundError:
                pass  # A concurrent publisher already moved it aside.
        try:
            # Never overwrite an existing snapshot. A concurrent writer may
            # finish first, so publish() checks both copies after this step.
            if os.name == "nt":
                temp.rename(path)
            else:
                os.link(temp, path)
        except FileExistsError:
            pass
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def publish(directory, token, raw):
    """Verify backup and primary before the caller links the token into the slot."""
    primary, backup = _paths(directory, token)
    decode(raw, token)
    with _WRITER:
        backup.parent.mkdir(parents=True, exist_ok=True)
        for path in (backup, primary):
            _publish_copy(path, token, raw)
            if _read(path) != raw:
                raise OSError(f"Could not verify the Roster Fix companion at {path}.")
