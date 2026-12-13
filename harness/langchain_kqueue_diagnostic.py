"""Target-host process-event diagnostic, not a containment or admission check.

Run only on the owned host under its lock. The only observed process is a
direct child held on a pipe until its event registration completes.
"""
import os
import select
import subprocess
import sys
import unittest
from contextlib import closing


class ProcessEventDiagnostic(unittest.TestCase):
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
