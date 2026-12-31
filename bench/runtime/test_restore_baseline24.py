from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import restore_baseline24 as restore
from test_paired24 import campaign


class Restore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.source = base / "saved"
        self.source.write_bytes(b"binary")
        self.log = base / "saved.log"
        self.log.write_bytes(b"log")
        self.dest = base / "new"
        self.pin = campaign()[0]
        self.info = self.pin["server_identity"]["baseline"]
        self.info["log_sha256"] = restore.paired.sha(self.log)
        self.build = self.pin["builds"]["baseline"]
        self.build["sha256"] = restore.paired.sha(self.source)
        self.compiler = {"host": restore.paired.TARGET, "commit-hash": self.info["compiler"],
                         "release": self.info["rustc"]}
        self.digest = restore.paired.digest(self.pin)

    def stage(self, identity):
        with patch.object(restore.paired, "read", return_value=self.pin), \
             patch.object(restore.paired.measure, "machine", return_value=self.pin["machine"]), \
             patch.object(restore, "toolchain", return_value=self.compiler), \
             patch.object(restore.paired.save08, "build_info",
                          side_effect=lambda path: dict(self.build, sha256=restore.paired.sha(path))), \
             patch.object(restore.paired, "server_identity", identity):
            return restore.restore(None, self.digest, self.source, self.dest)

    def test_restore_and_protect_existing_destination(self):
        result = self.stage(lambda path: self.info)
        self.assertEqual(result.read_bytes(), b"binary")
        self.assertEqual((self.dest / "baseline.log").read_bytes(), b"log")
        with self.assertRaises(FileExistsError):
            self.stage(self.fail)

    def test_reject_before_execution(self):
        for field in ("digest", "compiler", "binary", "log"):
            with self.subTest(field=field):
                self.dest = self.source.parent / field
                self.source.write_bytes(b"bad" if field == "binary" else b"binary")
                self.log.write_bytes(b"bad" if field == "log" else b"log")
                self.compiler["release"] = "0" if field == "compiler" else self.info["rustc"]
                self.digest = "0"*64 if field == "digest" else restore.paired.digest(self.pin)
                with self.assertRaises(ValueError):
                    self.stage(self.fail)
                self.assertFalse((self.dest / "baseline").exists())

    def test_identity_mismatch_never_promotes(self):
        with self.assertRaisesRegex(ValueError, "identity"):
            self.stage(lambda path: {})
        self.assertFalse((self.dest / "baseline").exists())
