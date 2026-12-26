"""Compatibility shims for environments where optional native extensions are unavailable.

If the native ``uuid_utils`` extension cannot be imported (for example, when blocked
by an OS application control policy), a lightweight pure-Python RFC 9562 fallback is
registered in ``sys.modules["uuid_utils"]`` and ``sys.modules["uuid_utils.compat"]``
using Python's standard library.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import types
import uuid

_LOCK = threading.Lock()
_LAST_MS = 0
_COUNTER = 0
_COUNTER_MASK = (1 << 42) - 1


def uuid7(timestamp: int | None = None, nanos: int | None = None) -> uuid.UUID:
    """Generate an RFC 9562 UUIDv7 using pure Python.

    Supports both ``uuid7()`` and ``uuid7(timestamp=seconds, nanos=nanos)`` signatures
    expected by ``uuid_utils.compat.uuid7``.
    """
    global _LAST_MS, _COUNTER

    if timestamp is None:
        unix_ts_ms = time.time_ns() // 1_000_000
    else:
        sub_ms = (nanos // 1_000_000) if nanos is not None else 0
        unix_ts_ms = int(timestamp) * 1000 + sub_ms

    with _LOCK:
        if unix_ts_ms > _LAST_MS:
            _LAST_MS = unix_ts_ms
            # 42-bit counter with MSB set to 0 (RFC 9562, section 6.2, Method 1)
            _COUNTER = int.from_bytes(os.urandom(6), "big") & ((1 << 41) - 1)
        else:
            _COUNTER = (_COUNTER + 1) & _COUNTER_MASK
            if _COUNTER == 0:
                _LAST_MS += 1
                _COUNTER = int.from_bytes(os.urandom(6), "big") & ((1 << 41) - 1)
            unix_ts_ms = _LAST_MS

        counter = _COUNTER

    unix_ts_ms &= (1 << 48) - 1
    counter_hi = (counter >> 30) & 0x0FFF  # 12 bits
    counter_lo = counter & 0x3FFFFFFF      # 30 bits
    rand_tail = int.from_bytes(os.urandom(4), "big")  # 32 bits

    # 48-bit ts | 4-bit version (7) | 12-bit counter_hi | 2-bit variant (0b10) | 30-bit counter_lo | 32-bit rand
    uuid_int = (
        (unix_ts_ms << 80)
        | (0x7 << 76)
        | (counter_hi << 64)
        | (0b10 << 62)
        | (counter_lo << 32)
        | rand_tail
    )
    return uuid.UUID(int=uuid_int)


def _install_uuid_utils_fallback() -> None:
    """Register pure-Python ``uuid_utils`` and ``uuid_utils.compat`` modules."""
    pkg = types.ModuleType("uuid_utils")
    pkg.__path__ = []  # Mark as a package so submodule imports resolve
    pkg.UUID = uuid.UUID
    pkg.uuid4 = uuid.uuid4
    pkg.uuid7 = uuid7
    pkg.__all__ = ["UUID", "uuid4", "uuid7", "compat"]

    compat_mod = types.ModuleType("uuid_utils.compat")
    compat_mod.UUID = uuid.UUID
    compat_mod.uuid4 = uuid.uuid4
    compat_mod.uuid7 = uuid7
    compat_mod.__all__ = ["UUID", "uuid4", "uuid7"]

    pkg.compat = compat_mod

    sys.modules["uuid_utils"] = pkg
    sys.modules["uuid_utils.compat"] = compat_mod


def apply_compat_shims() -> bool:
    """Ensure ``uuid_utils`` is importable, installing a pure-Python fallback if needed.

    Returns:
        ``True`` if the fallback shim was installed, ``False`` if native ``uuid_utils`` loaded.
    """
    try:
        import uuid_utils  # noqa: F401
        import uuid_utils.compat  # noqa: F401

        return False
    except (ImportError, OSError):
        _install_uuid_utils_fallback()
        return True


USED_UUID_FALLBACK = apply_compat_shims()
