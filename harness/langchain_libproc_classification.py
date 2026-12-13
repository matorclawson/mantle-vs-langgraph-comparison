"""Experimental classification of one child-list result; never admission or cleanup.

A point result cannot establish ancestry, liveness, or an empty lifetime boundary.
The caller must clear errno before the native call and capture it immediately after.
No returned PID is authorized for signaling by this module.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class ListObservation:
    kind: str
    pids: tuple[int, ...] = ()


def classify_task_token(lookup_result: object, info_result: object,
                        count: object, words: object) -> str:
    """Classify supplied SDK-shaped results, not identity or lifecycle coverage.

    Eight 32-bit words describe the inspected SDK only; the actual ABI and
    independently bound target must be qualified before any native use.
    """
    if any(type(v) is not int for v in (lookup_result, info_result, count)):
        return "unknown"
    if lookup_result != 0 or info_result != 0 or count != 8:
        return "unknown"
    if type(words) is not tuple or len(words) != 8:
        return "unknown"
    if any(type(w) is not int or not 0 <= w <= 0xffffffff for w in words):
        return "unknown"
    return "point"


def classify_child_list(count: object, error: object, capacity: object,
                        pids: object) -> ListObservation:
    """Reject denied, malformed, missing, or potentially truncated results."""
    unknown = ListObservation("unknown")
    if any(type(value) is not int for value in (count, error, capacity)):
        return unknown
    if error != 0 or capacity <= 0 or count < 0 or count >= capacity:
        return unknown
    if type(pids) is not tuple or len(pids) != count:
        return unknown
    if any(type(pid) is not int or pid <= 0 for pid in pids):
        return unknown
    if len(set(pids)) != len(pids):
        return unknown
    return ListObservation("point", pids)


def observe_own_children(capacity: object) -> ListObservation:
    """Experimental Darwin-only bounded point query; never a lifetime observer."""
    import ctypes
    import os
    import sys

    unknown = ListObservation("unknown")
    if (sys.platform != "darwin" or type(capacity) is not int
            or not 1 <= capacity <= 64 or ctypes.sizeof(ctypes.c_int) != 4):
        return unknown
    try:
        library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        query = library.proc_listchildpids
        query.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_int)
        query.restype = ctypes.c_int
        buf = (ctypes.c_int * capacity)()
        ctypes.set_errno(0)
        count = query(os.getpid(), buf, ctypes.sizeof(buf))
        error = ctypes.get_errno()
        pids = tuple(buf[:count]) if 0 <= count <= capacity else ()
        return classify_child_list(count, error, capacity, pids)
    except (OSError, AttributeError, ValueError, OverflowError):
        return unknown
