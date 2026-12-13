import errno
import unittest

from langchain_libproc_classification import ListObservation, classify_child_list, classify_task_token


class TaskTokenClassificationTests(unittest.TestCase):
    def test_only_well_formed_success_is_a_point(self):
        self.assertEqual(classify_task_token(0, 0, 8, (0,) * 8), "point")

    def test_errors_and_malformed_results_are_unknown(self):
        words = (0,) * 8
        cases = [(1, 0, 8, words), (0, 268435459, 8, words),
                 (None, 0, 8, words), (0, True, 8, words),
                 (0, 0, None, words), (0, 0, 7, words),
                 (0, 0, 9, words), (0, 0, 8, None),
                 (0, 0, 8, list(words)), (0, 0, 8, (0,) * 7),
                 (0, 0, 8, (0,) * 7 + (-1,)),
                 (0, 0, 8, (0,) * 7 + (2**32,)),
                 (0, 0, 8, (0,) * 7 + (True,))]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(classify_task_token(*args), "unknown")


class ChildListClassificationTests(unittest.TestCase):
    def test_denied_list_is_not_empty(self):
        self.assertEqual(classify_child_list(0, errno.EPERM, 4, ()), ListObservation("unknown"))

    def test_full_buffer_is_not_complete(self):
        self.assertEqual(classify_child_list(2, 0, 2, (11, 12)), ListObservation("unknown"))
        self.assertEqual(classify_child_list(3, 0, 2, (11, 12)), ListObservation("unknown"))

    def test_missing_or_malformed_observation_is_unknown(self):
        cases = [(None, 0, 4, ()), (0, None, 4, ()), (0, 0, 0, ()),
                 (True, 0, 4, (1,)), (1, 0, 4, ()), (1, 0, 4, [1]),
                 (2, 0, 4, (7, 7)), (1, 0, 4, (0,)), (-1, 0, 4, ())]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(classify_child_list(*args), ListObservation("unknown"))

    def test_unsaturated_snapshot_remains_only_a_point(self):
        self.assertEqual(classify_child_list(0, 0, 4, ()), ListObservation("point", ()))
        self.assertEqual(classify_child_list(2, 0, 4, (11, 12)), ListObservation("point", (11, 12)))


class NativeChildListTests(unittest.TestCase):
    def test_bounded_native_owned_children(self):
        import os
        import sys
        from langchain_libproc_classification import observe_own_children

        if sys.platform != "darwin":
            self.skipTest("Darwin libproc only")
        read_fd, write_fd = os.pipe()
        children = []
        try:
            for _ in range(2):
                child = os.fork()
                if child == 0:
                    os.close(write_fd)
                    import signal
                    signal.alarm(8)
                    os.read(read_fd, 1)
                    os._exit(0)
                children.append(child)
            self.assertEqual(observe_own_children(1), ListObservation("unknown"))
            result = observe_own_children(8)
            if os.environ.get("RASA_TEST_LIBPROC_DENIED") == "1":
                self.assertEqual(result, ListObservation("unknown"))
            else:
                self.assertEqual(result.kind, "point")
                self.assertTrue(set(children).issubset(result.pids))
            for bad in (0, 65, True, None):
                self.assertEqual(observe_own_children(bad), ListObservation("unknown"))
        finally:
            os.close(read_fd)
            os.close(write_fd)
            for child in children:
                _, status = os.waitpid(child, 0)
                self.assertEqual(status, 0)


class NativeFailureClassificationTests(unittest.TestCase):
    def test_unavailable_library_and_symbol_are_unknown(self):
        from unittest.mock import patch
        from langchain_libproc_classification import observe_own_children

        with patch("sys.platform", "darwin"):
            with patch("ctypes.CDLL", side_effect=OSError("unavailable")):
                self.assertEqual(observe_own_children(4), ListObservation("unknown"))
            with patch("ctypes.CDLL", return_value=object()):
                self.assertEqual(observe_own_children(4), ListObservation("unknown"))

    def test_wrong_integer_width_refuses_before_loading(self):
        from unittest.mock import patch
        from langchain_libproc_classification import observe_own_children

        with patch("sys.platform", "darwin"), patch("ctypes.sizeof", return_value=8):
            with patch("ctypes.CDLL") as load:
                self.assertEqual(observe_own_children(4), ListObservation("unknown"))
                load.assert_not_called()

    def test_interrupted_native_result_is_unknown_and_errno_is_cleared(self):
        import ctypes
        from unittest.mock import patch
        from langchain_libproc_classification import observe_own_children

        class Interrupted:
            def __call__(self, _pid, _buf, _size):
                self.observed_errno = ctypes.get_errno()
                ctypes.set_errno(errno.EINTR)
                return 0

        class Library:
            proc_listchildpids = Interrupted()

        ctypes.set_errno(errno.EPERM)
        try:
            with patch("sys.platform", "darwin"), patch("ctypes.CDLL", return_value=Library()):
                self.assertEqual(observe_own_children(4), ListObservation("unknown"))
            self.assertEqual(Library.proc_listchildpids.observed_errno, 0)
        finally:
            ctypes.set_errno(0)


class NativeScopeTests(unittest.TestCase):
    def test_child_helper_observes_its_own_scope_not_parents(self):
        import os
        import signal
        import sys
        from langchain_libproc_classification import observe_own_children

        if sys.platform != "darwin":
            self.skipTest("Darwin libproc only")
        release_read, release_write = os.pipe()
        report_read, report_write = os.pipe()
        child = os.fork()
        if child == 0:
            try:
                os.close(release_write)
                os.close(report_read)
                signal.alarm(8)
                result = observe_own_children(8)
                os.write(report_write, b"Y" if result == ListObservation("point", ()) else b"N")
                os.read(release_read, 1)
                os._exit(0)
            except BaseException:
                os._exit(2)
        os.close(release_read)
        os.close(report_write)
        try:
            self.assertEqual(os.read(report_read, 1), b"Y")
            parent_result = observe_own_children(8)
            self.assertEqual(parent_result.kind, "point")
            self.assertIn(child, parent_result.pids)
        finally:
            os.close(release_write)
            os.close(report_read)
            _, status = os.waitpid(child, 0)
            self.assertEqual(status, 0)
