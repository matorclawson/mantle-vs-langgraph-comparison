import os
import socket
import subprocess
import sys
import tempfile
import unittest

from langchain_peer_identity import observe_peer


@unittest.skipUnless(sys.platform == 'darwin', 'requires macOS peer tokens')
class PeerIdentityTests(unittest.TestCase):
    def test_current_process_peer_has_kernel_resolved_executable(self):
        left, right = socket.socketpair()
        try:
            observed = observe_peer(left)
            self.assertEqual(observed.pid, os.getpid())
            self.assertGreater(observed.pidversion, 0)
            self.assertTrue(os.path.isfile(observed.executable))
            self.assertTrue(os.access(observed.executable, os.X_OK))
        finally:
            left.close()
            right.close()

    def test_peer_connecting_after_exec_has_child_identity(self):
        with tempfile.TemporaryDirectory(prefix='peer-') as directory:
            path = os.path.join(directory, 's')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(path)
                server.listen(1)
                server.settimeout(5)
                code = ('import socket,sys; s=socket.socket(socket.AF_UNIX); '
                        's.connect(sys.argv[1]); s.sendall(b"R"); s.recv(1)')
                child = subprocess.Popen([sys.executable, '-I', '-B', '-c', code, path], env={})
                try:
                    with server.accept()[0] as peer:
                        peer.settimeout(5)
                        self.assertEqual(peer.recv(1), b'R')
                        observed = observe_peer(peer)
                        self.assertEqual(observed.pid, child.pid)
                        self.assertGreater(observed.pidversion, 0)
                        self.assertTrue(os.path.isfile(observed.executable))
                        peer.sendall(b'X')
                        self.assertEqual(child.wait(timeout=5), 0)
                        with self.assertRaises(OSError):
                            observe_peer(peer)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=5)

    def test_inherited_socket_can_report_child_as_peer(self):
        left, right = socket.socketpair()
        child = None
        try:
            code = ('import os,socket,sys; s=socket.socket(fileno=int(sys.argv[1])); '
                    's.sendall(b"R"); s.recv(1)')
            child = subprocess.Popen([sys.executable, '-I', '-B', '-c', code, str(right.fileno())],
                                     env={}, pass_fds=(right.fileno(),))
            left.settimeout(5)
            self.assertEqual(left.recv(1), b'R')
            # A matching peer PID alone cannot prove a fresh post-exec connect.
            self.assertEqual(observe_peer(left).pid, child.pid)
            left.sendall(b'X')
            self.assertEqual(child.wait(timeout=5), 0)
        finally:
            left.close()
            right.close()
            if child is not None and child.poll() is None:
                child.kill()
                child.wait(timeout=5)

    def test_peer_token_after_same_pid_exec(self):
        with tempfile.TemporaryDirectory(prefix='peer-exec-') as directory:
            path = os.path.join(directory, 's')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(path)
                server.listen(1)
                server.settimeout(5)
                after = ('import socket,sys; s=socket.socket(fileno=int(sys.argv[1])); '
                         's.sendall(b"B"); s.recv(1)')
                before = ('import os,socket,sys; s=socket.socket(socket.AF_UNIX); '
                          's.connect(sys.argv[1]); s.sendall(b"A"); s.recv(1); '
                          'os.set_inheritable(s.fileno(),True); '
                          'os.execv(sys.executable,[sys.executable,"-I","-B","-c",sys.argv[2],str(s.fileno())])')
                child = subprocess.Popen([sys.executable, '-I', '-B', '-c', before, path, after], env={})
                try:
                    with server.accept()[0] as peer:
                        peer.settimeout(5)
                        self.assertEqual(peer.recv(1), b'A')
                        first = observe_peer(peer)
                        self.assertEqual(first.pid, child.pid)
                        peer.sendall(b'X')
                        self.assertEqual(peer.recv(1), b'B')
                        second = observe_peer(peer)
                        self.assertEqual(second.pid, child.pid)
                        self.assertNotEqual(first.pidversion, second.pidversion)
                        peer.sendall(b'X')
                        self.assertEqual(child.wait(timeout=5), 0)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=5)

    def test_rejects_non_unix_socket(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            with self.assertRaises(ValueError):
                observe_peer(sock)
