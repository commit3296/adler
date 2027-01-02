import unittest
from pathlib import Path
from unittest.mock import patch

import history_phases24 as phases
import paired24
from test_paired24 import campaign


class HistoryPhases(unittest.TestCase):
    def test_ranks_keep_components_from_one_observation_and_preserve_order(self):
        m, reads, saves, production = campaign()
        for i, sample in enumerate(saves["runs"][0]["samples"]):
            sample.update(save_ns=90000-i, prune_ns=10000+2*i, save_prune_ms=(100000+i)/1e6)
        budget = paired24.budget(m, reads, saves, production)
        with patch.object(paired24, "replay", return_value=budget), \
             patch.object(paired24, "read", side_effect=[saves, production]):
            result = phases.explain(Path("fixture"))
        cold, _, warm = result["saves"][:3]
        self.assertEqual([g["count"] for g in cold["order"]], [20, 21])
        self.assertEqual(len(warm["order"]), 1)
        self.assertEqual(warm["direct_drift"], dict(first10_ns=100000, middle21_ns=100000,
                                                    last10_ns=100000, change_percent=0))
        self.assertEqual(cold["save_prune"]["p95"]["run"], 42)
        self.assertEqual(cold["save_prune"]["p95"]["save_ns"], 89962)
        self.assertEqual(cold["save_prune"]["p95"]["prune_ns"], 10076)
        self.assertEqual(len(result["production"]), 24)

    def test_reject_change_between_replay_and_read(self):
        m, reads, saves, production = campaign()
        budget = paired24.budget(m, reads, saves, production)
        saves["runs"][0]["samples"][0]["pid"] += 1
        with patch.object(paired24, "replay", return_value=budget), \
             patch.object(paired24, "read", return_value=saves):
            with self.assertRaisesRegex(ValueError, "changed"):
                phases.explain(Path("fixture"))
