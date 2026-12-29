"""Check the directory diagnostic without relaxing saved-report equality."""
import unittest

from audit_saved_reports23 import preserved


class HistoryDiagnosticTests(unittest.TestCase):
    def test_only_the_exact_directory_count_may_change(self):
        report = {"revision": "original"}
        dirty = dict(report, history_directory_skipped=4)
        self.assertTrue(preserved(report, dirty))
        for observed in (report, dict(dirty, history_directory_skipped=3),
                         dict(dirty, revision="changed"), dict(dirty, extra=True)):
            self.assertFalse(preserved(report, observed))
        self.assertFalse(preserved(dirty, dirty))
