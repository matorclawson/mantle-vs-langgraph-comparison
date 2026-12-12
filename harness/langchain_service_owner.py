"""Experimental direct-parent owner; not yet wired into the joined driver."""
import os
import signal
import subprocess


def run_owned_services(supervisor_argv, service_argvs, *, env, ready):
    """Own two direct service children until the direct supervisor exits.

    The caller must arrange readiness, timeouts and containment. This prototype
    does not admit evaluation and cannot account for escaped grandchildren.
    """
    if len(service_argvs) != 2 or not callable(ready):
        raise ValueError('Expected exactly two services and a readiness callback')
    services = []
    supervisor = None
    try:
        for argv in service_argvs:
            services.append(subprocess.Popen(argv, env=env, start_new_session=True,
                                             stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL))
        supervisor = subprocess.Popen(supervisor_argv, env=env, start_new_session=True,
                                      stdin=subprocess.DEVNULL,
                                      stdout=subprocess.DEVNULL,
                                      stderr=subprocess.DEVNULL)
        ready(supervisor, tuple(services))
        return supervisor.wait()
    finally:
        for process in ([supervisor] if supervisor is not None else []) + services:
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        for process in ([supervisor] if supervisor is not None else []) + services:
            process.wait(timeout=2)
