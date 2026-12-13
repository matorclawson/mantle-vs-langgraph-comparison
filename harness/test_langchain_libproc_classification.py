import errno
import unittest

from langchain_libproc_classification import ListObservation, classify_child_list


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
