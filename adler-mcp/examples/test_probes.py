"""The probe defaults must protect local history and avoid external requests."""
import io
import os
import socket
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import probe_http
from probe_config import isolated_probe


class ProbeTests(unittest.TestCase):
    def test_default_is_offline_even_when_skip_is_disabled(self):
        for value in ("", "0", "no", "false"):
            with self.subTest(value=value), patch.dict(os.environ, ADLER_MCP_SKIP_LIVE=value):
                with isolated_probe([]) as probe:
                    self.assertFalse(probe.live)

    def test_exact_flag_only(self):
        with patch.dict(os.environ, ADLER_MCP_SKIP_LIVE=""):
            with isolated_probe(["--live"]) as probe:
                self.assertTrue(probe.live)
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                with isolated_probe(["--li"]):
                    self.fail("accepted abbreviated opt-in")

    def test_skip_overrides_opt_in(self):
        for value in ("1", "YES", "True"):
            with self.subTest(value=value), patch.dict(os.environ, ADLER_MCP_SKIP_LIVE=value):
                with redirect_stdout(io.StringIO()), isolated_probe(["--live"]) as probe:
                    self.assertFalse(probe.live)

    def test_history_and_watchlist_are_isolated_even_on_failure(self):
        with patch.dict(os.environ, ADLER_WATCHLIST="personal.json", XDG_CONFIG_HOME="personal"):
            with self.assertRaisesRegex(RuntimeError, "interrupted"):
                with isolated_probe([]) as probe:
                    root = Path(probe.env["HOME"])
                    self.assertEqual(Path(probe.scans).parent, root)
                    self.assertEqual(list(Path(probe.scans).iterdir()), [])
                    for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                        self.assertEqual(Path(probe.env[key]).parent, root)
                    self.assertNotIn("ADLER_WATCHLIST", probe.env)
                    raise RuntimeError("interrupted")
            self.assertFalse(root.exists())
            self.assertEqual(os.environ["ADLER_WATCHLIST"], "personal.json")

    def test_occupied_port_does_not_send_requests_to_an_existing_server(self):
        with socket.create_server(("127.0.0.1", 0)) as listener, isolated_probe([]) as probe:
            with patch.object(probe_http, "PORT", listener.getsockname()[1]), \
                    patch.object(probe_http.subprocess, "Popen") as spawn, \
                    patch.object(probe_http, "post_json") as post:
                with self.assertRaises(OSError):
                    probe_http.run(probe)
                spawn.assert_not_called()
                post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
