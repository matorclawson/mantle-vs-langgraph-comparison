"""Experimental macOS kernel peer-identity observation; never signals a process.

A token and executable path are a point-in-time observation, not an ownership
handle, process-tree inventory, lifetime boundary, or evaluator admission.
The connecting peer must be created after exec; inherited sockets are not proof
of the identity of a later writer. This module does not arrange that protocol.
"""
import ctypes
from dataclasses import dataclass
import os
import socket
import sys


class AuditToken(ctypes.Structure):
    _fields_ = [('value', ctypes.c_uint32 * 8)]


@dataclass(frozen=True)
class PeerObservation:
    pid: int
    pidversion: int
    executable: str


def observe_peer(sock):
    """Read the kernel peer token and resolve a path using that same token."""
    if sys.platform != 'darwin':
        raise OSError('macOS peer-token support required')
    if sock.family != socket.AF_UNIX or sock.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE) != socket.SOCK_STREAM:
        raise ValueError('Expected a connected Unix stream socket')
    raw = sock.getsockopt(0, 6, ctypes.sizeof(AuditToken))  # SOL_LOCAL, LOCAL_PEERTOKEN
    if len(raw) != ctypes.sizeof(AuditToken):
        raise OSError('Incomplete peer token')
    token = AuditToken.from_buffer_copy(raw)
    bsm = ctypes.CDLL('/usr/lib/libbsm.dylib', use_errno=True)
    pid_fn, version_fn = bsm.audit_token_to_pid, bsm.audit_token_to_pidversion
    for function in (pid_fn, version_fn):
        function.argtypes = [AuditToken]
        function.restype = ctypes.c_int
    pid, version = pid_fn(token), version_fn(token)
    if pid <= 0 or version <= 0:
        raise OSError('Invalid peer process identity')
    proc = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
    path_fn = proc.proc_pidpath_audittoken
    path_fn.argtypes = [ctypes.POINTER(AuditToken), ctypes.c_void_p, ctypes.c_uint32]
    path_fn.restype = ctypes.c_int
    buffer = ctypes.create_string_buffer(4096)
    count = path_fn(ctypes.byref(token), buffer, ctypes.sizeof(buffer))
    if count <= 0 or count >= len(buffer):
        raise OSError(ctypes.get_errno(), 'Peer path unavailable')
    path = os.fsdecode(buffer.value)
    if not os.path.isabs(path):
        raise OSError('Invalid peer executable path')
    return PeerObservation(pid, version, path)
