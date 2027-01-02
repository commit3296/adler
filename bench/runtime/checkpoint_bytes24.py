"""Model repeated serialization of sample rows in a complete, failure-free campaign."""
import json
from pathlib import Path
import sys

import paired24


def row_bytes(row):
    return len(json.dumps(row, allow_nan=False).encode("ascii"))


def reads_bytes(reads):
    full = tail = prior = 0
    for entry in reads["rounds"]:
        current = 0
        for run in range(1, 45):
            for route in ("list", "get"):
                if run > 3:
                    current += sum(row_bytes(arm[mode + "_" + route][run - 4])
                                   for arm in entry["samples"].values() for mode in ("cold", "warm"))
                full += prior + current
                tail += current
        tail += prior  # First checkpoint in the new round also writes the prefix.
        prior += current
    return full + prior, tail + prior  # Final complete receipt.


def saves_bytes(saves):
    full = tail = prior = 0
    for index in range(0, len(saves["runs"]), 2):
        pair = saves["runs"][index:index + 2]
        current = 0
        for run in range(1, 45):
            if run > 3:
                current += sum(row_bytes(arm["samples"][run - 4]) for arm in pair)
            if pair[0]["mode"] == "cold" or run == 44:
                full += prior + current
                tail += current
        tail += prior  # Completed pair.
        prior += current
    return full + 2 * prior, tail + 2 * prior  # Completion plus supervisor checkpoint.


def model(pin, directory):
    paired24.replay(pin, directory)
    reads, saves, production = (paired24.read(directory / (name + ".json"))
                                for name in ("reads", "saves", "production"))
    estimates = [reads_bytes(reads), saves_bytes(saves), saves_bytes(production)]
    full, tail = map(sum, zip(*estimates))
    return {"full_sample_bytes": full, "trial_sample_bytes": tail}


if __name__ == "__main__":
    print(json.dumps(model(Path(sys.argv[1]), Path(sys.argv[2]))))
