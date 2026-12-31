"""Diagnostic Q12 supervisor. See trial24.md. Never a release receipt."""
from contextlib import contextmanager
from pathlib import Path
import sys

import history08
import paired24
import telemetry24


class Checkpoints:
    """Keep the last complete prefix and replace only the active tail."""

    def __init__(self, write):
        self.write = write
        self.prefix = {}

    def __call__(self, path, report):
        if path is None or path.name not in {"reads.json", "saves.json", "production.json"}:
            return self.write(path, report)
        part = path.with_suffix(".pending.json")
        key = "rounds" if path.name == "reads.json" else "runs"
        rows = report[key]
        terminal = report["complete"] or "invalid" in report
        if key == "rounds":
            checkpoint = (not rows or rows[-1]["complete"] or rows[-1]["failures"]
                          or len(rows) != self.prefix.get(path))
            tail = 1
        else:
            # Cold partials lack a summary. Finished, failed and warm pairs
            # always carry one, even when the process returned no samples.
            checkpoint = path not in self.prefix or not rows or "summary" in rows[-1]
            tail = 2
        if terminal or checkpoint:
            self.write(path, report)
            self.prefix[path] = len(rows)
            part.unlink(missing_ok=True)
        else:
            # Each tail is self-contained, including the two arm identities,
            # all observations so far in this unit and the campaign binding.
            self.write(part, {**report, key: rows[-tail:], "prefix_count": len(rows) - tail})


@contextmanager
def diagnostic():
    # Scope both hooks to this standalone collector. Do not change the
    # pinned sources needed to replay prior campaigns. A different harness
    # digest also prevents the release reader from accepting a trial.
    harness, write = paired24.harness, history08.checkpoint

    def sources():
        return {**harness(), "trial24.py": paired24.sha(Path(__file__)),
                "telemetry24.py": paired24.sha(Path(telemetry24.__file__))}

    paired24.harness = sources
    history08.checkpoint = Checkpoints(write)
    try:
        yield
    finally:
        paired24.harness = harness
        history08.checkpoint = write


def main():
    if sys.argv[1:2] == ["record"]:
        if sys.platform != "darwin" or len(sys.argv) < 4:
            raise SystemExit("record requires macOS and HOST.jsonl followed by run arguments")
        return telemetry24.collect(Path(sys.argv[2]), "disk0",
                                   [sys.executable, "-B", Path(__file__), "run", *sys.argv[3:]])
    with diagnostic():
        return paired24.main()


if __name__ == "__main__":
    raise SystemExit(main())
