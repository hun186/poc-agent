"""Import-safe private JSON primitives for trusted local offline tools.

Only standard-library dependencies. Preserve bounded duplicate-key rejection,
owner-only POSIX reads/directories, and exclusive new-file creation. This is
not adversarial filesystem isolation or a power-loss transaction guarantee.
"""
from __future__ import annotations

import json
import os
import stat

_MAX_PRIVATE_BYTES = 2 * 1024 * 1024


def _unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate_key")
        result[k] = v
    return result



def _encoded(value):
    raw = (json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
    if len(raw) > _MAX_PRIVATE_BYTES:
        raise ValueError("output_size")
    return raw



def _private_directory(path):
    # Trusted local parent, not an adversarial filesystem isolation claim.
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("private_directory_unsupported")
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_mode & 0o077):
        raise ValueError("private_directory_required")



def _read_private_bytes(path, *, allow_empty=False):
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("private_input_unsupported")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or not (0 if allow_empty else 1) <= info.st_size <= _MAX_PRIVATE_BYTES):
            raise ValueError("private_input_required")
        raw = stream.read(_MAX_PRIVATE_BYTES + 1)
    if not (0 if allow_empty else 1) <= len(raw) <= _MAX_PRIVATE_BYTES:
        raise ValueError("input_size")
    return raw


def _read_private(path):
    return json.loads(_read_private_bytes(path), object_pairs_hook=_unique_pairs)



def _write_new(path, value):
    raw = _encoded(value)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())

