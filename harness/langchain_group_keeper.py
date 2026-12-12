"""Experimental process-group keeper; not integrated or qualified for evaluation.

The caller must start this program as a session leader, retain its direct-child
identity, and kill/reap the owned group. It does not prevent session escape or
survive its own owner's death safely.
"""
import json
import errno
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
                # Already-visible EOF or extra data revokes the release. This
                # point-in-time observation cannot close the later fork race.
                if selector.select(0):
                    raise RuntimeError('Keeper owner channel lost or sent extra data')
                return
    raise ValueError('Invalid keeper release')


def write_status(fd, data, timeout, control_fd=None):
    """Publish a bounded status record without waiting indefinitely."""
    if not 0 < timeout <= 60:
        raise ValueError('Invalid readiness timeout')
    deadline = time.monotonic() + timeout
    os.set_blocking(fd, False)
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_WRITE)
        if control_fd is not None:
            selector.register(control_fd, selectors.EVENT_READ)
        while data:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Keeper status write timed out')
            events = selector.select(remaining)
            if not events:
                raise TimeoutError('Keeper status write timed out')
            if any(key.fd == control_fd for key, _ in events):
                raise RuntimeError('Keeper owner channel lost during status write')
            try:
                written = os.write(fd, data)
            except BlockingIOError:
                continue
            if written <= 0:
                raise RuntimeError('Keeper status write failed')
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
        timeout = float(sys.argv[4])
        command = sys.argv[5:]
    else:
        control_fd = None
        command = sys.argv[2:]
    close_output = bool(command and command[0] == '--close-output')
    if close_output:
        command = command[1:]
    service_fds = []
    if command and command[0] == '--service-fds':
        if len(command) < 3:
            raise ValueError('Expected service descriptor list and command')
        service_fds = ([] if command[1] == '-' else
                       [int(value) for value in command[1].split(',')])
        if (len(set(service_fds)) != len(service_fds)
                or any(fd < 3 or fd in (status_fd, control_fd) for fd in service_fds)):
            raise ValueError('Invalid service descriptor list')
        for fd in service_fds:
            os.fstat(fd)
        command = command[2:]
        # The descriptor directory must be available; an uninspectable process
        # cannot use this experimental declared-descriptor mode.
        allowed = {0, 1, 2, status_fd, *service_fds}
        if control_fd is not None:
            allowed.add(control_fd)
        for name in os.listdir('/dev/fd'):
            if not name.isdecimal():
                raise RuntimeError('Unexpected descriptor directory entry')
            fd = int(name)
            if fd in allowed:
                continue
            try:
                os.fstat(fd)
            except OSError as exc:
                if exc.errno == errno.EBADF:
                    continue
                raise
            raise RuntimeError('Undeclared inherited descriptor')
    if control_fd is not None:
        write_status(status_fd, b'{"state":"ready","version":1}\n', timeout)
        await_release(control_fd, timeout)
    exec_r, exec_w = os.pipe()
    try:
        child = os.fork()
    except BaseException:
        os.close(exec_r)
        os.close(exec_w)
        raise
    if child == 0:
        os.close(exec_r)
        try:
            os.close(status_fd)
            if control_fd is not None:
                os.close(control_fd)
            os.execvpe(command[0], command, os.environ)
        except BaseException:
            try:
                os.write(exec_w, b'F')
            except OSError:
                pass
            os._exit(127)
    try:
        os.close(exec_w)
        if close_output:
            os.close(1)
            os.close(2)
        for fd in service_fds:
            os.close(fd)
        if control_fd is None:
            _, status = os.waitpid(child, 0)
        else:
            with selectors.DefaultSelector() as selector:
                selector.register(control_fd, selectors.EVENT_READ)
                while True:
                    if selector.select(.05):
                        # EOF or any unexpected control input revokes ownership.
                        os.killpg(os.getpgrp(), signal.SIGKILL)
                    pid, status = os.waitpid(child, os.WNOHANG)
                    if pid == child:
                        break
        exec_failure = os.read(exec_r, 2)
        os.close(exec_r)
        if exec_failure not in (b'', b'F'):
            os.killpg(os.getpgrp(), signal.SIGKILL)
            raise RuntimeError('Invalid exec failure indication')
        result = {'returncode': os.waitstatus_to_exitcode(status)}
        if exec_failure:
            result['exec_failed'] = True
        record = (json.dumps(result) + '\n').encode()
        try:
            write_status(status_fd, record, 2, control_fd)
        except (OSError, RuntimeError, TimeoutError):
            # Retain the session anchor until the group is stopped. This does not
            # cover escaped descendants or establish verified teardown.
            os.killpg(os.getpgrp(), signal.SIGKILL)
            raise
        os.close(status_fd)
        if control_fd is None:
            while True:
                signal.pause()
        with selectors.DefaultSelector() as selector:
            selector.register(control_fd, selectors.EVENT_READ)
            selector.select()
            os.killpg(os.getpgrp(), signal.SIGKILL)
    except BaseException:
        # Never abandon a started same-group service on an owner-side error.
        # Session escape and keeper death remain outside this guarantee.
        os.killpg(os.getpgrp(), signal.SIGKILL)
        raise



if __name__ == '__main__':
    main()
