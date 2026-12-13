"""Target-host process-event diagnostic, not a containment or admission check.

Run only on the owned host under its lock. The only observed process is a
direct child held on a pipe until its event registration completes.
"""
import os
import errno
import select
import subprocess
import sys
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


class ProcessEventDiagnostic(unittest.TestCase):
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
