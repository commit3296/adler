"""Fictional snapshots and private isolated directories only."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import consent23
import pair23 as pair
from provenance import digest
from test_blind23 import case, vote
from test_consent23 import KEY, OFFERED, PAYLOAD, permission


class PairTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.pins = dict(stable_sha256="a" * 64, candidate_sha256="b" * 64, adapter_sha256="c" * 64)
        self.raw = {"1" * 64: b"fictional one", "2" * 64: b"fictional two"}
        self.rows = [dict(id=k, group=k, site="base-" + k[:24], reference="present",
                          revision=digest(k.encode()), snapshot_sha256=digest(v))
                     for k, v in self.raw.items()]
        frame = {row["site"]: (row["revision"], "ranked") for row in self.rows}
        self.enterContext(patch.object(pair.design23, "population", return_value=frame))
        self.read = Mock(side_effect=self.raw.__getitem__)

    def response(self, side, row):
        return dict(id=row["id"], snapshot_sha256=row["snapshot_sha256"], revision=row["revision"],
                    boundary="decoded_response", adapter_sha256=self.pins["adapter_sha256"],
                    build_sha256=self.pins[pair.SIDES[side]], outcome="found")

    def test_reordered_missing_and_failed_remain_visible(self):
        one, two = self.rows
        baseline = [self.response("baseline", two), self.response("baseline", one)]
        candidate = [dict(self.response("candidate", two), outcome="failed")]
        rows = pair.join(self.rows[::-1], baseline, candidate, self.pins)
        self.assertEqual([r["id"] for r in rows], list(self.raw))
        self.assertEqual([r["candidate"] for r in rows], ["missing", "failed"])
        self.assertEqual([r["baseline"] for r in rows], ["found", "found"])
        self.assertEqual(rows[0].keys(), {"id", "group", "reference", "site", "stratum",
                                          "baseline", "candidate"})
        self.assertEqual(pair.join([], [], [], self.pins), [])

    def test_unknown_duplicate_stale_swapped_or_extra_fields_rejected(self):
        answer = self.response("baseline", self.rows[0])
        for key in ["id", "revision", "snapshot_sha256", "adapter_sha256", "build_sha256",
                    "boundary", "outcome", "unexpected"]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                pair.join(self.rows, [dict(answer, **{key: "0" * 64})], [], self.pins)
        for left, right in (([answer, answer], []), ([], [answer]), ([], [None])):
            with self.assertRaises(ValueError):
                pair.join(self.rows, left, right, self.pins)

    def test_roster_shape_and_membership(self):
        left, right = self.rows
        for field in left:
            changed = left[field] if field != "reference" else "disputed"
            with self.subTest(field=field), self.assertRaises(ValueError):
                pair.join([left, dict(right, **{field: changed})], [], [], self.pins)
        with self.assertRaises(ValueError):
            pair.join(self.rows, [], [], dict(self.pins, stable_sha256=self.pins["candidate_sha256"]))

    def test_one_read_per_input_and_no_labels(self):
        seen = {}

        def observe(side, batch):
            seen[side] = {}
            for item in batch:
                self.assertTrue((self.rows[0].keys() - {"id", "revision", "snapshot_sha256"}).isdisjoint(item))
                seen[side][item["id"]] = item.pop("payload")
            return [dict(item, outcome="uncertain") for item in batch]

        result = pair.once(self.path, self.rows, self.pins, self.read, observe)
        self.assertEqual(self.read.call_count, 2)
        self.assertEqual(seen, dict(baseline=self.raw, candidate=self.raw))
        self.assertTrue(all(row["candidate"] == row["baseline"] == "uncertain" for row in result))
        marker = (self.path / pair.MARKER).read_text()
        self.assertIs(json.loads(marker)["consumed"], True)
        self.assertNotIn("fictional", marker)
        self.assertNotIn(self.rows[0]["id"], marker)

    def test_failure_consumes_before_observer_and_prevents_retuning(self):
        def observe(side, batch):
            self.assertTrue((self.path / pair.MARKER).is_file())
            if side == "candidate":
                raise RuntimeError("injected failure")
            return []

        with self.assertRaises(RuntimeError):
            pair.once(self.path, self.rows, self.pins, self.read, observe)
        for rows in (self.rows, self.rows[::-1], self.rows[:1]):
            with self.assertRaisesRegex(ValueError, "consumed"):
                pair.once(self.path, rows, dict(self.pins, candidate_sha256="d" * 64), self.read, observe)
        self.assertEqual(self.read.call_count, 2)

    def test_empty_preflight_vs_failed_read(self):
        observer = Mock()
        with self.assertRaisesRegex(ValueError, "empty"):
            pair.once(self.path, [], self.pins, self.read, observer)
        self.assertFalse((self.path / pair.MARKER).exists())
        with self.assertRaisesRegex(ValueError, "snapshot"):
            pair.once(self.path, self.rows, self.pins, lambda _: b"altered", observer)
        with self.assertRaisesRegex(ValueError, "consumed"):
            pair.once(self.path, self.rows, self.pins, self.read, observer)
        observer.assert_not_called()

    def test_torn_marker_and_unsafe_directory_fail_closed(self):
        self.path.chmod(0o755)
        with self.assertRaises(ValueError):
            pair.once(self.path, self.rows, self.pins, self.read, Mock())
        self.path.chmod(0o700)
        (self.path / pair.MARKER).touch()
        with self.assertRaisesRegex(ValueError, "consumed"):
            pair.once(self.path, self.rows, self.pins, self.read, Mock())
        self.read.assert_not_called()

    def test_stage09_selection_excludes_disputes_and_withdrawals(self):
        p = permission()
        records = [dict(id=KEY, offered_on=OFFERED, state="accepted", permission=p)]
        review = case(id=KEY, **{field: p[field] for field in consent23.BINDING})
        rows = pair.roster(records, [review], as_of=OFFERED, prior=[])
        self.assertEqual(rows[0].keys(), pair.FIELDS)
        self.assertEqual(rows[0]["snapshot_sha256"], digest(PAYLOAD))
        review["labels"][1] = vote(review, "B", "absent")
        self.assertEqual(pair.roster(records, [review], as_of=OFFERED, prior=[]), [])
        with self.assertRaisesRegex(ValueError, "inactive"):
            pair.roster([], [review], as_of=OFFERED, prior=[])
