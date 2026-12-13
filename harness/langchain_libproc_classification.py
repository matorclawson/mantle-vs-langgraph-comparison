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
