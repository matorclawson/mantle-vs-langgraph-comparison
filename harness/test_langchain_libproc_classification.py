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
