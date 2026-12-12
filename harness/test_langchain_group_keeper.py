import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import unittest

KEEPER = Path(__file__).resolve().with_name('langchain_group_keeper.py')


class GroupKeeperTests(unittest.TestCase):
    def test_keeper_stays_alive_after_service_exits_and_can_be_signaled(self):
        read_fd, write_fd = os.pipe()
        process = None
        try:
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(write_fd),
                                        sys.executable, '-c', 'pass'],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, pass_fds=(write_fd,),
                                       start_new_session=True, env={})
            os.close(write_fd)
            write_fd = -1
            with selectors.DefaultSelector() as selector:
                selector.register(read_fd, selectors.EVENT_READ)
                self.assertTrue(selector.select(3), 'keeper did not report service exit')
                self.assertEqual(json.loads(os.read(read_fd, 4096)), {'returncode': 0})
            self.assertIsNone(process.poll())
            os.killpg(process.pid, signal.SIGKILL)
            self.assertEqual(process.wait(timeout=3), -signal.SIGKILL)
        finally:
            if process is not None and process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=3)
            os.close(read_fd)
            if write_fd >= 0:
                os.close(write_fd)

    def test_keeper_group_signal_stops_descendant_after_service_exit(self):
        status_r, status_w = os.pipe()
        witness_r, witness_w = os.pipe()
        process = None
        try:
            child = 'import os,sys,time; os.write(int(sys.argv[1]),b"R"); time.sleep(3)'
            service = ('import subprocess,sys; '
                       'subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2]], '
                       'pass_fds=(int(sys.argv[2]),), stdout=subprocess.DEVNULL)')
            process = subprocess.Popen([sys.executable, '-B', str(KEEPER), str(status_w),
                                        sys.executable, '-c', service, child, str(witness_w)],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, pass_fds=(status_w, witness_w),
                                       start_new_session=True, env={})
            os.close(status_w)
            os.close(witness_w)
            status_w = witness_w = -1
            with selectors.DefaultSelector() as selector:
                selector.register(status_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(3))
                self.assertEqual(json.loads(os.read(status_r, 4096)), {'returncode': 0})
                selector.unregister(status_r)
                selector.register(witness_r, selectors.EVENT_READ)
                self.assertTrue(selector.select(3))
                self.assertEqual(os.read(witness_r, 1), b'R')
                self.assertIsNone(process.poll())
                os.killpg(process.pid, signal.SIGKILL)
                self.assertEqual(process.wait(timeout=3), -signal.SIGKILL)
                self.assertTrue(selector.select(1), 'descendant retained the witness pipe')
                self.assertEqual(os.read(witness_r, 1), b'')
        finally:
            if process is not None and process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait(timeout=3)
            os.close(status_r)
            os.close(witness_r)
            if status_w >= 0:
                os.close(status_w)
            if witness_w >= 0:
                os.close(witness_w)
