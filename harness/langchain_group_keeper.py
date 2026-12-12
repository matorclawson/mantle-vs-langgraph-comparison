"""Experimental process-group keeper; not integrated or qualified for evaluation.

The caller must start this program as a session leader, retain its direct-child
identity, and kill/reap the owned group. It does not prevent session escape or
survive its own owner's death safely.
"""
import json
import os
import signal
import selectors
import time
import sys


def await_release(fd, timeout):
    """Accept exactly RELEASE newline within a deadline, before service fork."""
    if type(fd) is not int or fd < 3 or not 0 < timeout <= 60:
        raise ValueError('Invalid control descriptor or timeout')
    deadline = time.monotonic() + timeout
    data = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while len(data) < 8:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError('Keeper release timed out')
            part = os.read(fd, 1)
            if not part:
                raise RuntimeError('Keeper control closed before release')
            data.extend(part)
            if part == b'\n':
                if data != b'RELEASE\n':
                    raise ValueError('Invalid keeper release')
                return
    raise ValueError('Invalid keeper release')


def write_ready(fd, timeout):
    """Publish a bounded readiness record before accepting release."""
    if not 0 < timeout <= 60:
        raise ValueError('Invalid readiness timeout')
    deadline = time.monotonic() + timeout
    data = b'{"state":"ready","version":1}\n'
    os.set_blocking(fd, False)
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_WRITE)
        while data:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError('Keeper readiness write timed out')
            try:
                written = os.write(fd, data)
            except BlockingIOError:
                continue
            if written <= 0:
                raise RuntimeError('Keeper readiness write failed')
            data = data[written:]


def main():
    if len(sys.argv) < 3:
        raise ValueError('Expected a status descriptor and a command')
    status_fd = int(sys.argv[1])
    if status_fd < 3 or os.getsid(0) != os.getpid() or os.getpgrp() != os.getpid():
        raise ValueError('Expected an owned session leader and status descriptor')
    if sys.argv[2] == '--control':
        if len(sys.argv) < 6:
            raise ValueError('Expected control descriptor, timeout and command')
        control_fd = int(sys.argv[3])
        if control_fd == status_fd:
            raise ValueError('Control and status descriptors must differ')
        try:
            timeout = float(sys.argv[4])
            write_ready(status_fd, timeout)
            await_release(control_fd, timeout)
        finally:
            os.close(control_fd)
        command = sys.argv[5:]
    else:
        command = sys.argv[2:]
    child = os.fork()
    if child == 0:
        try:
            os.close(status_fd)
            os.execvpe(command[0], command, os.environ)
        except BaseException:
            os._exit(127)
    _, status = os.waitpid(child, 0)
    record = (json.dumps({'returncode': os.waitstatus_to_exitcode(status)}) + '\n').encode()
    if os.write(status_fd, record) != len(record):
        raise RuntimeError('Could not report service exit')
    os.close(status_fd)
    while True:
        signal.pause()


if __name__ == '__main__':
    main()
