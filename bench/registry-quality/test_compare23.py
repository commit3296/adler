"""No private panel or external binaries required."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import compare23 as gate
import consent23
import design23
import dryrun23
import pair23
import panel23
from merge_audit import read_json
from provenance import digest
from review22 import canonical
from test_blind23 import case
from test_consent23 import KEY, OFFERED, PAYLOAD, permission


class ComparisonTests(unittest.TestCase):
    def test_public_receipt_cannot_promote_a_rehearsal(self):
        result = gate.public_cut()
        panel23.verify(gate.REPORT, result)
        self.assertFalse(result["blind_set_opened"])
        self.assertFalse(result["gain_proven"])
        self.assertEqual(result["status"], "insufficient_evidence")
        self.assertEqual(result["representation"], 0)
        self.assertIsNone(result["analysis"]["overall"]["paired"]["recall"]["delta"])
        self.assertEqual(result["analysis"]["overall"]["groups"], 0)
        self.assertEqual(len(result["analysis"]["by_stratum"]), 3)

    def test_no_data_access_on_unapproved_registration(self):
        vault = Mock()
        with self.assertRaisesRegex(ValueError, "approved"):
            gate.evaluate_once(vault, [], as_of=OFFERED, prior=[], invited=0, directory=None,
                               artifacts={}, observe=None, registration=dict(intake_open=True, candidate_final=True))
        vault.records.assert_not_called()

    def test_rehearsal_requires_complete_outputs(self):
        rows = [dict(id="example", expected="found", fixture_sha256="a" * 64)]
        with self.assertRaisesRegex(ValueError, "incomplete"):
            dryrun23.summarize(rows, {"example": "found"}, {})
        changed = dryrun23.summarize(rows, {"example": "found"}, {"example": "uncertain"})
        self.assertEqual(changed["changed"], 1)

    def test_disclosure_and_one_time_join(self):
        # Lower the size gate only in this fictional one-row lifecycle test.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            vault = consent23.Vault(path)
            p = permission()
            self.assertIsNone(vault.offer(KEY, p, PAYLOAD, OFFERED))
            review = case(id=KEY, **{k: p[k] for k in consent23.BINDING})
            roster = pair23.roster(vault.records(OFFERED), [review], as_of=OFFERED, prior=[])
            pins = read_json(dryrun23.PINS)
            registration = dict(artifacts=pins, roster_sha256=digest(canonical([roster, {KEY: False}])))
            plan = dict(intake_open=True, blind_set_opened=False, candidate_final=True,
                        design=dict(eligible=1560), evaluation_sha256=digest(canonical(registration)))
            support = dict(design23.support(roster), sufficient=True, reasons=[])
            self.enterContext(patch.object(gate, "read_json", return_value=plan))
            self.enterContext(patch.object(dryrun23, "freeze", return_value=pins))
            self.enterContext(patch.object(design23, "support", return_value=support))

            def observe(binary, batch):
                item, = batch
                self.assertEqual(item.pop("payload"), PAYLOAD)
                self.assertNotIn("answerable", item)
                return [dict(item, outcome="uncertain")] if binary == "stable" else []

            def run():
                return gate.evaluate_once(vault, [review], as_of=OFFERED, prior=[], invited=1,
                                          directory=path, artifacts=dict(stable_core="stable", candidate_core="other"),
                                          observe=observe, registration=registration)

            result = run()
            self.assertEqual(result["status"], "incomplete_pairs")
            self.assertTrue(result["suppressed"])
            self.assertIsNone(result["analysis"])
            self.assertIsNone(result["accounting"])
            self.assertNotIn(KEY, panel23.render(result))
            with self.assertRaisesRegex(ValueError, "consumed"):
                run()
