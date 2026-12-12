"""Experimental process-group keeper; not integrated or qualified for evaluation.

The caller must start this program as a session leader, retain its direct-child
identity, and kill/reap the owned group. It does not prevent session escape or
survive its own owner's death safely.
"""
import json
import os
import signal
import sys


def main():
    if len(sys.argv) < 3:
        raise ValueError('Expected a status descriptor and a command')
    status_fd = int(sys.argv[1])
    if status_fd < 3 or os.getsid(0) != os.getpid() or os.getpgrp() != os.getpid():
        raise ValueError('Expected an owned session leader and status descriptor')
    child = os.fork()
    if child == 0:
        try:
            os.close(status_fd)
            os.execvpe(sys.argv[2], sys.argv[2:], os.environ)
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
