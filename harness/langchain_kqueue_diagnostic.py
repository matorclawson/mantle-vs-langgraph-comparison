"""Target-host process-event diagnostic, not a containment or admission check.

Run only on the owned host under its lock. The only observed process is a
direct child held on a pipe until its event registration completes.
"""
import os
import errno
import ctypes
import select
import signal
import subprocess
import sys
import time
import unittest
from contextlib import closing
from types import SimpleNamespace


def classify_observations(pid, first, second):
    """Compare two diagnostic batches; this does not establish coverage."""
    def valid(batch):
        return (len(batch) == 1 and batch[0].ident == pid
                and batch[0].filter == select.KQ_FILTER_PROC
                and not batch[0].flags & select.KQ_EV_ERROR
                and bool(batch[0].fflags & select.KQ_NOTE_EXIT))

    return 'paired_exit' if valid(first) and valid(second) else 'unknown'


def classify_native_wait(result, info, owned_pid):
    """Classify diagnostic normal exits only, never infer a live process."""
    if (result == 0 and owned_pid > 0 and info.pid == owned_pid
            and info.signo == signal.SIGCHLD and info.code == 1
            and 0 <= info.status <= 255):
        return 'normal_exit'
    return 'unknown'


class ProcessEventDiagnostic(unittest.TestCase):
    def test_native_waitid_nonreaping_direct_child_diagnostic(self):
        # Values and layout are from the target's macOS SDK sys/wait.h and
        # sys/signal.h, not a portable Python waitid interface.
        class Siginfo(ctypes.Structure):
            _fields_ = [('signo', ctypes.c_int), ('error', ctypes.c_int),
                        ('code', ctypes.c_int), ('pid', ctypes.c_int),
                        ('uid', ctypes.c_uint), ('status', ctypes.c_int),
                        ('addr', ctypes.c_void_p), ('value', ctypes.c_void_p),
                        ('band', ctypes.c_long), ('pad', ctypes.c_ulong * 7)]

        self.assertEqual(ctypes.sizeof(Siginfo), 104)
        self.assertEqual(Siginfo.signo.offset, 0)
        self.assertEqual(Siginfo.code.offset, 8)
        self.assertEqual(Siginfo.pid.offset, 12)
        self.assertEqual(Siginfo.status.offset, 20)

        libc = ctypes.CDLL(None, use_errno=True)
        waitid = libc.waitid
        waitid.argtypes = [ctypes.c_int, ctypes.c_uint,
                           ctypes.POINTER(Siginfo), ctypes.c_int]
        waitid.restype = ctypes.c_int
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c',
             'import os; os.write(1, b"r"); os.read(0, 1); os._exit(29)'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, close_fds=True)
        try:
            self.assertTrue(select.select([child.stdout], [], [], 3)[0])
            self.assertEqual(child.stdout.read(1), b'r')
            for _ in range(2):
                info = Siginfo()
                result = waitid(1, child.pid, ctypes.byref(info), 0x25)
                if result != 0:
                    print('native live waitid unavailable errno:', ctypes.get_errno(), flush=True)
                    break
                self.assertEqual(info.pid, 0)
                self.assertEqual(classify_native_wait(result, info, child.pid), 'unknown')
            else:
                print('native waitid: no exit status for held child twice', flush=True)
            invalid = Siginfo()
            ctypes.set_errno(0)
            result = waitid(-1, child.pid, ctypes.byref(invalid), 0x25)
            print('native waitid invalid id type:', result, 'errno:',
                  ctypes.get_errno(), 'pid field:', invalid.pid, flush=True)
            # A successful return here is not a valid ownership observation.
            no_events = Siginfo()
            ctypes.set_errno(0)
            result = waitid(1, child.pid, ctypes.byref(no_events), 0x21)
            print('native waitid no event types:', result, 'errno:',
                  ctypes.get_errno(), 'pid field:', no_events.pid, flush=True)
            with closing(select.kqueue()) as queue:
                event = select.kevent(child.pid, filter=select.KQ_FILTER_PROC,
                                     flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                                     fflags=select.KQ_NOTE_EXIT)
                queue.control([event], 0, 0)
                child.stdin.write(b'x')
                child.stdin.flush()
                # Poll waitid independently of event delivery, bounded by a
                # monotonic deadline while the direct child remains unreaped.
                deadline = time.monotonic() + 3
                while True:
                    info = Siginfo()
                    result = waitid(1, child.pid, ctypes.byref(info), 0x25)
                    self.assertEqual(result, 0)
                    if info.pid:
                        self.assertEqual(info.pid, child.pid)
                        self.assertEqual(info.status, 29)
                        self.assertEqual(classify_native_wait(result, info, child.pid), 'normal_exit')
                        break
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.01)
                print('native waitid observed exit before event collection', flush=True)
                ctypes.set_errno(0)
                result = waitid(1, child.pid, None, 0x25)
                native_errno = ctypes.get_errno()
                print('native waitid null siginfo:', result,
                      'errno:', native_errno, flush=True)
                self.assertEqual((result, native_errno), (-1, errno.EFAULT))
                # An error never becomes an exit, even if the output buffer
                # still contains fields from a preceding successful call.
                self.assertEqual(classify_native_wait(result, info, child.pid), 'unknown')
                observed = queue.control(None, 1, 3)
                self.assertEqual(len(observed), 1)
                self.assertEqual(observed[0].ident, child.pid)
                self.assertTrue(observed[0].fflags & select.KQ_NOTE_EXIT)
                self.assertFalse(observed[0].flags & select.KQ_EV_ERROR)
                for _ in range(2):
                    info = Siginfo()
                    result = waitid(1, child.pid, ctypes.byref(info), 0x25)
                    if result != 0:
                        print('native waitid unavailable errno:', ctypes.get_errno(), flush=True)
                        break
                    self.assertEqual(info.pid, child.pid)
                    self.assertEqual(info.status, 29)
                    self.assertEqual(classify_native_wait(result, info, child.pid), 'normal_exit')
                else:
                    print('native waitid observed exit twice without reaping', flush=True)
                # Verify the exact status remains waitable; do not use Popen's
                # ECHILD fallback, which can conceal an earlier reap.
                pid, status = os.waitpid(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(status)
                self.assertEqual(pid, child.pid)
                self.assertEqual(child.returncode, 29)
        finally:
            child.stdin.close()
            child.stdout.close()
            if child.returncode is None:
                try:
                    pid, status = os.waitpid(child.pid, os.WNOHANG)
                except ChildProcessError:
                    child.returncode = 255  # Ownership was lost; never signal it.
                else:
                    if pid:
                        child.returncode = os.waitstatus_to_exitcode(status)
                    else:
                        child.kill()
                        child.wait(timeout=2)

    def test_native_signal_exit_and_reaped_child_error(self):
        # Diagnostic only: a signal exit is deliberately not classified as a
        # normal exit. Retain ownership until the final explicit waitpid.
        class Siginfo(ctypes.Structure):
            _fields_ = [('signo', ctypes.c_int), ('error', ctypes.c_int),
                        ('code', ctypes.c_int), ('pid', ctypes.c_int),
                        ('uid', ctypes.c_uint), ('status', ctypes.c_int),
                        ('addr', ctypes.c_void_p), ('value', ctypes.c_void_p),
                        ('band', ctypes.c_long), ('pad', ctypes.c_ulong * 7)]

        libc = ctypes.CDLL(None, use_errno=True)
        waitid = libc.waitid
        waitid.argtypes = [ctypes.c_int, ctypes.c_uint,
                           ctypes.POINTER(Siginfo), ctypes.c_int]
        waitid.restype = ctypes.c_int
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c',
             'import os; os.write(1, b"r"); os.read(0, 1)'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, close_fds=True)
        try:
            self.assertTrue(select.select([child.stdout], [], [], 3)[0])
            self.assertEqual(child.stdout.read(1), b'r')
            child.send_signal(signal.SIGTERM)
            deadline = time.monotonic() + 3
            while True:
                info = Siginfo()
                ctypes.set_errno(0)
                result = waitid(1, child.pid, ctypes.byref(info), 0x25)
                self.assertEqual(result, 0, ctypes.get_errno())
                if info.pid:
                    break
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.01)
            self.assertEqual(info.pid, child.pid)
            self.assertEqual(info.signo, signal.SIGCHLD)
            self.assertEqual(info.code, 2)  # CLD_KILLED on target SDK
            self.assertEqual(info.status, signal.SIGTERM)
            self.assertEqual(classify_native_wait(result, info, child.pid), 'unknown')
            again = Siginfo()
            self.assertEqual(waitid(1, child.pid, ctypes.byref(again), 0x25), 0)
            self.assertEqual((again.pid, again.signo, again.code, again.status),
                             (info.pid, info.signo, info.code, info.status))
            pid, status = os.waitpid(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
            self.assertEqual(pid, child.pid)
            self.assertEqual(child.returncode, -signal.SIGTERM)
            after = Siginfo()
            ctypes.set_errno(0)
            result = waitid(1, child.pid, ctypes.byref(after), 0x25)
            actual_errno = ctypes.get_errno()
            self.assertEqual((result, actual_errno), (-1, errno.ECHILD))
            self.assertEqual(classify_native_wait(result, after, child.pid), 'unknown')
            print('native signal exit repeated; post-reap errno:', actual_errno, flush=True)
        finally:
            child.stdin.close()
            child.stdout.close()
            if child.returncode is None:
                try:
                    pid, status = os.waitpid(child.pid, os.WNOHANG)
                except ChildProcessError:
                    child.returncode = 255
                else:
                    if pid:
                        child.returncode = os.waitstatus_to_exitcode(status)
                    else:
                        child.kill()
                        child.wait(timeout=2)

    def test_early_session_leader_exit_has_two_limited_witnesses(self):
        # A pipe EOF and a kernel exit event observe this controlled leader;
        # neither proves that arbitrary descendants are gone.
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c',
             'import os; os.write(1, b"r"); os.read(0, 1); os._exit(31)'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        try:
            self.assertTrue(select.select([child.stdout], [], [], 3)[0])
            self.assertEqual(child.stdout.read(1), b'r')
            with closing(select.kqueue()) as queue:
                registration = select.kevent(
                    child.pid, filter=select.KQ_FILTER_PROC,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                    fflags=select.KQ_NOTE_EXIT)
                queue.control([registration], 0, 0)
                live_outcomes = []
                for _ in range(3):
                    try:
                        os.killpg(child.pid, 0)
                    except OSError as exc:
                        live_outcomes.append(('error', exc.errno))
                    else:
                        live_outcomes.append(('success', 0))
                print('held leader group signal-zero outcomes:', live_outcomes, flush=True)
                child.stdin.write(b'x')
                child.stdin.flush()
                self.assertTrue(select.select([child.stdout], [], [], 3)[0])
                self.assertEqual(child.stdout.read(1), b'')
                events = queue.control(None, 1, 3)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].ident, child.pid)
                self.assertEqual(events[0].filter, select.KQ_FILTER_PROC)
                self.assertFalse(events[0].flags & select.KQ_EV_ERROR)
                self.assertTrue(events[0].fflags & select.KQ_NOTE_EXIT)
                # Signal zero performs a permission/existence probe without
                # delivering a signal. The owned leader is still unreaped;
                # every outcome remains unknown for descendant containment.
                outcomes = []
                for _ in range(3):
                    try:
                        os.killpg(child.pid, 0)
                    except OSError as exc:
                        outcomes.append(('error', exc.errno))
                    else:
                        outcomes.append(('success', 0))
                print('post-exit group signal-zero outcomes:', outcomes, flush=True)
                pid, status = os.waitpid(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(status)
                self.assertEqual((pid, child.returncode), (child.pid, 31))
        finally:
            child.stdin.close()
            child.stdout.close()
            if child.returncode is None:
                try:
                    pid, status = os.waitpid(child.pid, os.WNOHANG)
                except ChildProcessError:
                    child.returncode = 255
                else:
                    if pid:
                        child.returncode = os.waitstatus_to_exitcode(status)
                    else:
                        child.kill()
                        child.wait(timeout=2)

    def test_escaped_descendant_survives_leader_exit(self):
        # The descendant has a self-imposed deadline and is never identified
        # by a reported PID or signalled by this observer.
        release_r, release_w = os.pipe()
        witness_r, witness_w = os.pipe()
        child = None
        try:
            code = ("import os,select,sys; r=int(sys.argv[1]); w=int(sys.argv[2]); "
                    "p=os.fork(); "
                    "(os.write(1,b'R'),os._exit(32)) if p else None; "
                    "os.setsid(); "
                    "ready=select.select([r],[],[],3)[0]; "
                    "os.write(w,b'A' if ready and os.read(r,1)==b'X' else b'T'); "
                    "os._exit(0)")
            child = subprocess.Popen(
                [sys.executable, '-I', '-B', '-c', code, str(release_r), str(witness_w)],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                pass_fds=(release_r, witness_w), start_new_session=True)
            os.close(release_r); release_r = -1
            os.close(witness_w); witness_w = -1
            self.assertTrue(select.select([child.stdout], [], [], 3)[0])
            self.assertEqual(child.stdout.read(1), b'R')
            # waitpid reaps only the owned session leader; the grandchild's
            # witness reports setsid succeeded and it ran afterward; this is
            # not independent identity evidence or proof of process death.
            self.assertEqual(child.wait(timeout=3), 32)
            os.write(release_w, b'X')
            self.assertTrue(select.select([witness_r], [], [], 3)[0])
            self.assertEqual(os.read(witness_r, 1), b'A')
            self.assertTrue(select.select([witness_r], [], [], 3)[0])
            self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            for fd in (release_r, release_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)
            if child is not None:
                child.stdout.close()
                if child.returncode is None:
                    try:
                        pid, status = os.waitpid(child.pid, os.WNOHANG)
                    except ChildProcessError:
                        child.returncode = 255
                    else:
                        if pid:
                            child.returncode = os.waitstatus_to_exitcode(status)
                        else:
                            child.kill()
                            child.wait(timeout=2)

    def test_group_probe_with_controlled_descendant_after_leader_exit(self):
        release_r, release_w = os.pipe()
        witness_r, witness_w = os.pipe()
        child = None
        try:
            code = ("import os,select,sys; r=int(sys.argv[1]); w=int(sys.argv[2]); "
                    "p=os.fork(); "
                    "(os.write(1,b'R'),os.read(0,1),os._exit(33)) if p else None; "
                    "os.write(w,b'R'); ready=select.select([r],[],[],5)[0]; "
                    "os.write(w,b'A' if ready and os.read(r,1)==b'X' else b'T'); "
                    "os._exit(0)")
            child = subprocess.Popen(
                [sys.executable, '-I', '-B', '-c', code, str(release_r), str(witness_w)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                pass_fds=(release_r, witness_w), start_new_session=True)
            os.close(release_r); release_r = -1
            os.close(witness_w); witness_w = -1
            self.assertTrue(select.select([child.stdout], [], [], 3)[0])
            self.assertEqual(child.stdout.read(1), b'R')
            self.assertTrue(select.select([witness_r], [], [], 3)[0])
            self.assertEqual(os.read(witness_r, 1), b'R')
            with closing(select.kqueue()) as queue:
                event = select.kevent(child.pid, filter=select.KQ_FILTER_PROC,
                                      flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                                      fflags=select.KQ_NOTE_EXIT)
                queue.control([event], 0, 0)
                child.stdin.write(b'X'); child.stdin.flush()
                observed = queue.control(None, 1, 3)
                self.assertEqual(len(observed), 1)
                self.assertEqual(observed[0].ident, child.pid)
                self.assertEqual(observed[0].filter, select.KQ_FILTER_PROC)
                self.assertFalse(observed[0].flags & select.KQ_EV_ERROR)
                self.assertTrue(observed[0].fflags & select.KQ_NOTE_EXIT)
                try:
                    os.killpg(child.pid, 0)
                except OSError as exc:
                    outcome = ('error', exc.errno)
                else:
                    outcome = ('success', 0)
                print('post-exit group probe with held descendant:', outcome, flush=True)
                os.write(release_w, b'X')
                self.assertTrue(select.select([witness_r], [], [], 3)[0])
                self.assertEqual(os.read(witness_r, 1), b'A')
                self.assertTrue(select.select([witness_r], [], [], 3)[0])
                self.assertEqual(os.read(witness_r, 1), b'')
                # EOF is not proof the descendant has exited. Keep the direct
                # leader unreaped and record, rather than interpret, this probe.
                try:
                    os.killpg(child.pid, 0)
                except OSError as exc:
                    after_eof = ('error', exc.errno)
                else:
                    after_eof = ('success', 0)
                print('post-witness-EOF group probe:', after_eof, flush=True)
                self.assertEqual(child.wait(timeout=3), 33)
        finally:
            for fd in (release_r, release_w, witness_r, witness_w):
                if fd >= 0:
                    os.close(fd)
            if child is not None:
                child.stdin.close()
                child.stdout.close()
                if child.returncode is None:
                    try:
                        pid, status = os.waitpid(child.pid, os.WNOHANG)
                    except ChildProcessError:
                        child.returncode = 255
                    else:
                        if pid:
                            child.returncode = os.waitstatus_to_exitcode(status)
                        else:
                            child.kill()
                            child.wait(timeout=2)

    def test_observation_disagreement_is_unknown(self):
        event = SimpleNamespace(ident=123, filter=select.KQ_FILTER_PROC,
                                flags=0, fflags=select.KQ_NOTE_EXIT)
        bad_event = SimpleNamespace(ident=124, filter=select.KQ_FILTER_PROC,
                                    flags=0, fflags=select.KQ_NOTE_EXIT)
        error_event = SimpleNamespace(ident=123, filter=select.KQ_FILTER_PROC,
                                      flags=select.KQ_EV_ERROR,
                                      fflags=select.KQ_NOTE_EXIT)
        self.assertEqual(classify_observations(123, [event], [event]), 'paired_exit')
        for first, second in (([event], []), ([], [event]), ([], []),
                              ([event], [bad_event]), ([event], [error_event]),
                              ([event], [event, event])):
            self.assertEqual(classify_observations(123, first, second), 'unknown')

    def test_native_wait_unexpected_results_are_unknown(self):
        good = SimpleNamespace(pid=123, signo=signal.SIGCHLD, code=1, status=29)
        self.assertEqual(classify_native_wait(0, good, 123), 'normal_exit')
        for result, info, owned in (
                (-1, good, 123), (0, good, 0),
                (0, SimpleNamespace(pid=0, signo=0, code=0, status=0), 123),
                (0, SimpleNamespace(pid=124, signo=signal.SIGCHLD, code=1, status=29), 123),
                (0, SimpleNamespace(pid=123, signo=0, code=1, status=29), 123),
                (0, SimpleNamespace(pid=123, signo=signal.SIGCHLD, code=2, status=29), 123),
                (0, SimpleNamespace(pid=123, signo=signal.SIGCHLD, code=1, status=256), 123)):
            self.assertEqual(classify_native_wait(result, info, owned), 'unknown')

    def test_disabled_registration_across_child_exit(self):
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c',
             'import os; os.read(0, 1); os._exit(28)'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        try:
            with closing(select.kqueue()) as witness, closing(select.kqueue()) as disabled:
                registration = select.kevent(
                    child.pid, filter=select.KQ_FILTER_PROC,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                    fflags=select.KQ_NOTE_EXIT)
                witness.control([registration], 0, 0)
                disabled.control([registration], 0, 0)
                disable = select.kevent(child.pid, filter=select.KQ_FILTER_PROC,
                                        flags=select.KQ_EV_DISABLE)
                disabled.control([disable], 0, 0)
                child.stdin.write(b'x')
                child.stdin.flush()
                observed = witness.control(None, 1, 3)
                self.assertEqual(len(observed), 1)
                self.assertEqual(observed[0].ident, child.pid)
                self.assertTrue(observed[0].fflags & select.KQ_NOTE_EXIT)
                self.assertFalse(observed[0].flags & select.KQ_EV_ERROR)
                self.assertEqual(disabled.control(None, 1, 0), [])
                enable = select.kevent(child.pid, filter=select.KQ_FILTER_PROC,
                                       flags=select.KQ_EV_ENABLE)
                events = []
                try:
                    disabled.control([enable], 0, 0)
                except OSError as exc:
                    print('disabled observer re-enable errno:', exc.errno, flush=True)
                else:
                    events = disabled.control(None, 1, 0.2)
                    print('disabled observer events after enable:', len(events), flush=True)
                    if events:
                        self.assertEqual(len(events), 1)
                        self.assertEqual(events[0].ident, child.pid)
                        self.assertTrue(events[0].fflags & select.KQ_NOTE_EXIT)
                        self.assertFalse(events[0].flags & select.KQ_EV_ERROR)
                result = classify_observations(child.pid, observed, events)
                self.assertEqual(result, 'paired_exit' if events else 'unknown')
                print('disabled observer comparison:', result, flush=True)
                self.assertEqual(child.wait(timeout=2), 28)
        finally:
            child.stdin.close()
            if child.returncode is None:
                child.kill()
                child.wait(timeout=2)

    def test_registration_races_owned_child_exit(self):
        counts = {'event': 0, 'esrch': 0, 'no_event': 0}
        for _ in range(12):
            child = subprocess.Popen(
                [sys.executable, '-I', '-B', '-c',
                 'import os; os.write(1, b"r"); os.read(0, 1); os._exit(27)'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, close_fds=True)
            try:
                self.assertTrue(select.select([child.stdout], [], [], 3)[0])
                self.assertEqual(child.stdout.read(1), b'r')
                with closing(select.kqueue()) as witness, closing(select.kqueue()) as racing:
                    registration = select.kevent(
                        child.pid, filter=select.KQ_FILTER_PROC,
                        flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                        fflags=select.KQ_NOTE_EXIT)
                    witness.control([registration], 0, 0)
                    child.stdin.write(b'x')
                    child.stdin.flush()
                    try:
                        racing.control([registration], 0, 0)
                    except OSError as exc:
                        self.assertEqual(exc.errno, errno.ESRCH)
                        counts['esrch'] += 1
                    else:
                        events = racing.control(None, 1, 1)
                        if not events:
                            counts['no_event'] += 1  # Unknown, never proof of life.
                        else:
                            self.assertEqual(len(events), 1)
                            self.assertEqual(events[0].ident, child.pid)
                            self.assertTrue(events[0].fflags & select.KQ_NOTE_EXIT)
                            self.assertFalse(events[0].flags & select.KQ_EV_ERROR)
                            counts['event'] += 1
                    observed = witness.control(None, 1, 2)
                    self.assertEqual(len(observed), 1)
                    self.assertEqual(observed[0].ident, child.pid)
                    self.assertTrue(observed[0].fflags & select.KQ_NOTE_EXIT)
                    self.assertFalse(observed[0].flags & select.KQ_EV_ERROR)
                    self.assertEqual(child.wait(timeout=2), 27)
            finally:
                child.stdin.close()
                child.stdout.close()
                if child.returncode is None:
                    child.kill()
                    child.wait(timeout=2)
        print('registration race outcomes:', counts, flush=True)

    def test_empty_queue_is_not_evidence_child_is_alive(self):
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c',
             'import os; os.read(0, 1); os._exit(26)'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        try:
            with closing(select.kqueue()) as primary, closing(select.kqueue()) as witness:
                registration = select.kevent(
                    child.pid, filter=select.KQ_FILTER_PROC,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                    fflags=select.KQ_NOTE_EXIT)
                primary.control([registration], 0, 0)
                witness.control([registration], 0, 0)
                self.assertEqual(primary.control(None, 1, 0), [])
                child.stdin.write(b'x')
                child.stdin.flush()
                events = primary.control(None, 1, 3)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].ident, child.pid)
                self.assertTrue(events[0].fflags & select.KQ_NOTE_EXIT)
                self.assertFalse(events[0].flags & select.KQ_EV_ERROR)
                independently_seen = witness.control(None, 1, 3)
                self.assertEqual(len(independently_seen), 1)
                self.assertEqual(independently_seen[0].ident, child.pid)
                self.assertTrue(independently_seen[0].fflags & select.KQ_NOTE_EXIT)
                self.assertFalse(independently_seen[0].flags & select.KQ_EV_ERROR)
                # Once consumed, an empty queue looks just like the initial
                # empty queue, though the other observer saw the child's exit.
                self.assertEqual(primary.control(None, 1, 0), [])
                self.assertEqual(child.wait(timeout=2), 26)
        finally:
            child.stdin.close()
            if child.returncode is None:
                child.kill()
                child.wait(timeout=2)

    def test_closed_observer_cannot_report_exit(self):
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c',
             'import os; os.read(0, 1); os._exit(25)'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        try:
            queue = select.kqueue()
            try:
                registration = select.kevent(
                    child.pid, filter=select.KQ_FILTER_PROC,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                    fflags=select.KQ_NOTE_EXIT)
                queue.control([registration], 0, 0)
            finally:
                queue.close()
            child.stdin.write(b'x')
            child.stdin.flush()
            with self.assertRaises(ValueError):
                queue.control(None, 1, 0)
            self.assertEqual(child.wait(timeout=2), 25)
        finally:
            child.stdin.close()
            if child.returncode is None:
                child.kill()
                child.wait(timeout=2)

    def test_late_registration_after_observed_exit(self):
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c',
             'import os; os.read(0, 1); os._exit(24)'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        try:
            with closing(select.kqueue()) as first, closing(select.kqueue()) as late:
                registration = select.kevent(
                    child.pid, filter=select.KQ_FILTER_PROC,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                    fflags=select.KQ_NOTE_EXIT)
                first.control([registration], 0, 0)
                child.stdin.write(b'x')
                child.stdin.flush()
                observed = first.control(None, 1, 3)
                self.assertEqual(len(observed), 1)
                self.assertEqual(observed[0].ident, child.pid)
                self.assertTrue(observed[0].fflags & select.KQ_NOTE_EXIT)
                self.assertFalse(observed[0].flags & select.KQ_EV_ERROR)
                # The first observer has not reaped the direct child, so its
                # PID remains owned while the late registration is attempted.
                with self.assertRaises(OSError) as raised:
                    late.control([registration], 0, 0)
                self.assertEqual(raised.exception.errno, errno.ESRCH)
                # Failed registration supplies no exit evidence on this queue.
                self.assertEqual(late.control(None, 1, 0), [])
                self.assertEqual(child.wait(timeout=2), 24)
        finally:
            child.stdin.close()
            if child.returncode is None:
                child.kill()
                child.wait(timeout=2)

    def test_unregistered_delete_reports_failure(self):
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c', 'import os; os.read(0, 1)'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        try:
            with closing(select.kqueue()) as queue:
                deletion = select.kevent(child.pid, filter=select.KQ_FILTER_PROC,
                                         flags=select.KQ_EV_DELETE)
                with self.assertRaises(OSError) as raised:
                    queue.control([deletion], 0, 0)
                self.assertEqual(raised.exception.errno, errno.ENOENT)
        finally:
            child.stdin.close()
            child.wait(timeout=2)

    def test_direct_child_exit_is_reported_before_reaping(self):
        child = subprocess.Popen(
            [sys.executable, '-I', '-B', '-c',
             'import os; os.read(0, 1); os._exit(23)'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True)
        try:
            with closing(select.kqueue()) as queue:
                registration = select.kevent(
                    child.pid, filter=select.KQ_FILTER_PROC,
                    flags=select.KQ_EV_ADD | select.KQ_EV_ENABLE,
                    fflags=select.KQ_NOTE_EXIT)
                self.assertEqual(queue.control([registration], 0, 0), [])
                self.assertEqual(queue.control(None, 1, 0), [])
                child.stdin.write(b'x')
                child.stdin.flush()
                events = queue.control(None, 1, 3)
                self.assertEqual(len(events), 1)
                event = events[0]
                self.assertEqual(event.ident, child.pid)
                self.assertEqual(event.filter, select.KQ_FILTER_PROC)
                self.assertFalse(event.flags & select.KQ_EV_ERROR)
                self.assertTrue(event.fflags & select.KQ_NOTE_EXIT)
                # This direct wait succeeds only after the event; the event
                # itself has not consumed the owned child's exit status.
                self.assertEqual(child.wait(timeout=2), 23)
        finally:
            child.stdin.close()
            if child.returncode is None:
                child.kill()
                child.wait(timeout=2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
