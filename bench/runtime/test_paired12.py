"""Stage 12 release gates use exact paired inputs, never wall-clock tests in CI."""
import unittest

import paired12 as p


class PairedTests(unittest.TestCase):
    def setUp(self):
        common = dict(isolated=True, samples=41, warmup=3, timeouts=0, complete=True,
                      fixture={"fixture_sha256": p.history08.DIGEST}, machine={"cpu": "local"})
        builds = {k: dict(version=f"adler {v}\ntarget: same\nfeatures: impersonate", sha256=k)
                  for k, v in zip(p.ARMS, ("0.22.0", "0.23.0-rc.1"))}

        def samples():
            return [dict(run=i, total_ms=100, save_prune_ms=100, direct_ms=100) for i in range(4, 45)]

        self.reads = dict(common, binaries=builds, response_sha256={"list": "a", "get": "b"},
                          rounds=[dict(round=n, complete=True, failures=[], samples={
                              a: {op: samples() for op in p.history08.OPERATIONS} for a in p.ARMS})
                              for n in p.ROUNDS])
        self.saves = dict(common, rounds=3, runs=[
            dict(binary=a, mode=m, round=n, files=f, samples=samples(), failure=None)
            for n in p.ROUNDS for m in ("cold", "warm") for f in (200, 201) for a in p.ARMS])

    def test_threshold_and_tail(self):
        rows = self.reads["rounds"][0]["samples"]["candidate"]["cold_get"]
        for r in rows:
            r["total_ms"] = 110
        self.assertTrue(p.budget(self.reads, self.saves)["within_budget"])
        for r in rows[-3:]:
            r["total_ms"] = 111
        result = p.budget(self.reads, self.saves)
        self.assertEqual(len(result["comparisons"]), 36)
        self.assertEqual([r["missed"] for r in result["comparisons"] if r["missed"]], [["p95"]])
        self.assertFalse(result["within_budget"])

    def test_missing_or_shared(self):
        self.saves["isolated"] = False
        self.assertFalse(p.budget(self.reads, self.saves)["within_budget"])
        self.saves["runs"][0]["samples"].pop()
        with self.assertRaises(ValueError):
            p.budget(self.reads, self.saves)

    def test_no_prior_release_decision(self):
        for arm, version in zip(p.ARMS, ("0.21.0", "0.22.0-rc.1")):
            self.reads["binaries"][arm]["version"] = f"adler {version}\ntarget: same\nfeatures: impersonate"
        with self.assertRaisesRegex(ValueError, "wrong build"):
            p.budget(self.reads, self.saves)

    def test_timeout(self):
        self.reads["timeouts"] = 1
        with self.assertRaises(ValueError):
            p.budget(self.reads, self.saves)
