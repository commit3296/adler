"""Offline recommendation survey. Python 3.11+, standard library only."""

import argparse
import csv
import hashlib
import itertools
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

BANK = Path(__file__).with_name("prompts.tsv")
PLATFORMS = ("chatgpt", "claude", "gemini", "perplexity")
MODES = ("off", "web")
ALL_MODES = (*MODES, "auto")
PEERS = {"sherlock", "maigret", "whatsmyname"}
NAME = re.compile(r"\b(?:adler|адлер)\b", re.I)
CRATES = {"adler-core", "adler-server", "adler-mcp", "adler-cli"}


def questions():
    with BANK.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if [row["id"] for row in rows] != [f"q{i:02d}" for i in range(1, 31)]:
        raise ValueError("expected q01 through q30 exactly once")
    for i, row in enumerate(rows):
        if row["language"] != ("en" if i % 2 == 0 else "ru"):
            raise ValueError(f"wrong language label for {row['id']}")
        if not row["question"] or NAME.search(row["question"]):
            raise ValueError(f"empty or branded prompt {row['id']}")
    return {row["id"]: row["question"] for row in rows}


def plan(bank, platforms, modes=MODES):
    return itertools.product(platforms, modes, bank, range(1, 4))


def template(key, bank):
    platform, mode, prompt_id, repeat = key
    return dict(platform=platform, mode=mode, prompt_id=prompt_id, repeat=repeat,
                question=bank[prompt_id], model=None, captured_at=None, answer=None,
                recommended=None, rank=None, accurate=None, sources=[], peers=[])


def project_link(url):
    if not isinstance(url, str) or any(c.isspace() for c in url):
        raise ValueError("sources must contain absolute web URLs")
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("sources must contain absolute web URLs")
    host = parsed.hostname
    parts = parsed.path.strip("/").lower().split("/")
    if host == "github.com":
        return parts[:2] in (["commit3296", "adler"], ["commit3296", "adler-docs"])
    if host == "crates.io":
        return len(parts) >= 2 and parts[0] == "crates" and parts[1] in CRATES
    if host == "docs.rs":
        if parts[0] == "crate":
            parts = parts[1:]
        return bool(parts) and parts[0] in CRATES
    return host == "adler-docs.pages.dev"


def validate(row, bank, platforms):
    if not isinstance(row, dict):
        raise ValueError("expected one JSON object per line")
    key = tuple(row[k] for k in ("platform", "mode", "prompt_id", "repeat"))
    platform, mode, prompt_id, repeat = key
    if platform not in platforms or mode not in ALL_MODES or prompt_id not in bank:
        raise ValueError("invalid platform, mode or prompt_id")
    if type(repeat) is not int or not 1 <= repeat <= 3:
        raise ValueError("repeat must be 1, 2 or 3")
    if row.get("question", bank[prompt_id]) != bank[prompt_id]:
        raise ValueError("prompt text differs from the saved question")
    if row["answer"] is None:
        if row != template(key, bank):
            raise ValueError("incomplete response, leave unused template rows untouched")
        return key, None

    for field in ("model", "answer", "captured_at"):
        if not isinstance(row[field], str) or not row[field].strip():
            raise ValueError(f"missing {field}")
    if datetime.fromisoformat(row["captured_at"]).tzinfo is None:
        raise ValueError("captured_at must include timezone")
    if row["sources"] is not None and not isinstance(row["sources"], list):
        raise ValueError("expected a list of sources")
    links = [project_link(url) for url in row["sources"] or []]
    peers = row["peers"]
    if not isinstance(peers, list) or not all(isinstance(p, str) and p in PEERS for p in peers):
        raise ValueError("invalid peer")
    if len(peers) != len(set(peers)):
        raise ValueError("duplicate peer")

    mentioned = bool(NAME.search(row["answer"]))
    rec, rank, accurate = row["recommended"], row["rank"], row["accurate"]
    if type(rec) is not bool or (accurate is not None and type(accurate) is not bool):
        raise ValueError("recommended must be boolean, accurate boolean or null")
    if not mentioned and (rec or accurate is not None):
        raise ValueError("recommendation and accuracy require a mention in the answer")
    if rank is not None and (not rec or type(rank) is not int or rank < 1):
        raise ValueError("rank must be positive and requires a recommendation")
    return key, Counter(
        answered=1, mentions=int(mentioned), recommendations=int(rec),
        top3=int(rank is not None and rank <= 3), citations=int(any(links)),
        sources_checked=int(row["sources"] is not None),
        assessed=int(accurate is not None), accurate=int(accurate is True),
        peer_mentions=len(peers),
    )


def percent(n, total):
    return round(100 * n / total, 2) if total else None


def summarize(key, c, models, planned):
    n = c["answered"]
    return dict(
        platform=key[0], mode=key[1], models=sorted(models),
        planned=planned, answered=n, missing=planned - n,
        mentions=c["mentions"], recommendations=c["recommendations"],
        top3=c["top3"], citations=c["citations"], assessed=c["assessed"],
        accurate=c["accurate"], peer_mentions=c["peer_mentions"],
        mention_pct=percent(c["mentions"], n),
        recommendation_pct=percent(c["recommendations"], n),
        top3_pct=percent(c["top3"], n), sources_checked=c["sources_checked"],
        citation_pct=percent(c["citations"], c["sources_checked"]),
        accuracy_pct=percent(c["accurate"], c["assessed"]),
        share_of_voice_pct=percent(c["mentions"], c["mentions"] + c["peer_mentions"]),
    )


def report(lines, bank, platforms=PLATFORMS):
    cells = {(p, m): Counter() for p in platforms for m in ALL_MODES}
    models = {k: set() for k in cells}
    seen = set()
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            key, counts = validate(row, bank, platforms)
            if key in seen:
                raise ValueError(f"duplicate slot {key}")
            seen.add(key)
            if counts is not None:
                cells[key[:2]].update(counts)
                models[key[:2]].add(row["model"])
        except (ValueError, KeyError, TypeError) as exc:
            raise ValueError(f"line {number}: {exc}") from exc

    planned = len(bank) * 3
    groups = [summarize(k, c, models[k], planned) for k, c in cells.items()]
    controlled = [g for g in groups if g["mode"] in MODES]
    automatic = [g for g in groups if g["mode"] == "auto" and g["answered"]]
    return dict(
        study="baseline" if platforms == PLATFORMS else "pilot",
        bank_sha256=hashlib.sha256(BANK.read_bytes()).hexdigest(),
        planned=sum(g["planned"] for g in controlled),
        answered=sum(g["answered"] for g in controlled),
        groups=controlled,
        auto_answered=sum(g["answered"] for g in automatic),
        auto_groups=automatic,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["template", "auto-template", "report"])
    parser.add_argument("file", type=Path)
    parser.add_argument("--pilot", help="Separate experimental surface, e.g. codex")
    args = parser.parse_args()
    if args.pilot is not None and (args.pilot in PLATFORMS or
                                   not re.fullmatch("[a-z][a-z0-9_-]*", args.pilot)):
        parser.error("use a distinct lowercase identifier for the pilot")
    platforms = (args.pilot,) if args.pilot else PLATFORMS
    try:
        bank = questions()
        if args.command != "report":
            modes = MODES if args.command == "template" else ("auto",)
            with args.file.open("x", encoding="utf-8") as f:
                for key in plan(bank, platforms, modes):
                    print(json.dumps(template(key, bank), ensure_ascii=False), file=f)
        else:
            with args.file.open(encoding="utf-8") as f:
                print(json.dumps(report(f, bank, platforms), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
