"""Structural grouping must follow indirect links without merging unrelated rows."""
from collections import Counter
import unittest

from audit21_catalog import split_groups


class GroupTests(unittest.TestCase):
    def test_shared_array_then_template_and_duplicates(self):
        pairs = Counter([("a", "x"), ("b", "x"), ("b", "y"), ("b", "y"), ("x", "b")])
        expected = dict(split_groups=2, largest_split_group=4, singleton_groups=1)
        self.assertEqual(split_groups(pairs), expected)
        self.assertEqual(split_groups(Counter(reversed(list(pairs.elements())))), expected)

    def test_empty(self):
        self.assertEqual(split_groups({}),
                         dict(split_groups=0, largest_split_group=0, singleton_groups=0))
