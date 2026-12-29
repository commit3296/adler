"""Stage 07. Compare aggregate coverage with local catalog memberships, without scans."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from audit_ephemeral import isolated_env
from audit_parity import require, session, tool
from audit_saved_reports import write
from audit_scope22 import FIELDS, reports

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench/registry-quality"))
from tags22 import BLOCKS, FILES, HERE, paired, read_json

V2 = FIELDS | {"state", "top", "ranked", "unranked", "above_top"}
CUTS = (5, 10, 25, 50, 100, 500)


def selected(rows, query):
    def keep(site):
        tags = set(site.get("tags", []))
        return ((not query.get("tag") or tags.intersection(query["tag"]))
                and not tags.intersection(query.get("exclude_tag", []))
                and all(term not in site["name"].lower() for term in query.get("exclude", []))
                and (not query.get("only") or any(term in site["name"].lower() for term in query["only"])))
    return {k: site for k, site in rows.items() if keep(site)}


def cuts(rows, blocked):
    yield {}
    yield {"tag": ["dev"]}
    tags = sorted({tag for site in rows.values() for tag in site.get("tags", []) if tag != "nsfw"})
    for tag in tags:
        keys = selected(rows, {"tag": [tag]}).keys()
        if keys and keys <= blocked:
            yield {"tag": [tag]}
    for top in CUTS:
        yield {"top": top}
    yield {"only": ["missingmarker07"]}
    yield {"tag": ["dev", "social"], "exclude_tag": ["forum"], "top": 25}
    yield {"only": ["a"], "exclude": ["zz"], "tag": ["dev", "social"], "top": 10}
    yield {"top": 0}


def verify(view, scope, query, before, blocked):
    top = query.get("top")
    ranked = {k for k, site in before.items() if site.get("popularity") is not None}
    keys = set(before) if top is None else {k for k in ranked if before[k]["popularity"] <= top}
    blocks = keys & blocked
    state = ("empty" if not before else "rank_empty" if not keys else "all_blocked" if keys == blocks
             else "partial" if blocks else "unblocked")
    expected = dict(schema_version=2, listed=len(keys), catalog=scope, state=state, top=top,
                    ranked=len(ranked), unranked=len(before)-len(ranked),
                    above_top=0 if top is None else len(ranked)-len(keys),
                    policy_blocked=len(blocks), eligible_ceiling=len(keys-blocks))
    require(set(view) == V2 and all(view[k] == v and type(view[k]) is type(v)
                                    for k, v in expected.items()), "selection or rank partition")
    require(view["lineage"] == ("unknown" if scope == "custom" else "bundled"), "lineage")
    require(all(type(view[k]) is int and 0 <= view[k] <= len(keys)
                for k in FIELDS - {"schema_version", "catalog", "lineage"}), "aggregate types")
    require(view["plaintext_blocked"] + view["unsupported_constraints"] - view["overlap"]
            == len(blocks), "distinct blocks")
    return sorted(before[k]["name"] for k in keys)


def audit(binary, root):
    history = root / "history"
    history.mkdir()
    env = isolated_env(root)

    def run(*args, **kwargs):
        return subprocess.run([binary, "--scans-dir", history, *args], env=env, cwd=root,
                              capture_output=True, text=True, timeout=30,
                              check=kwargs.pop("check", True), **kwargs)

    policy = read_json(HERE / "review21.json")
    blocked = {k for k, row in policy.items() if BLOCKS.intersection(row[2:])}
    rows = {k: site for file in FILES for k, (site, row) in paired(file).items()
            if row["disposition"] == "default"}
    output = {}
    for scope, flags in [("combined", []), ("base", ["--no-wmn"])]:
        catalog = {k: s for k, s in rows.items() if not flags or k.startswith("base-")}
        states = Counter()
        plateau = []
        with session(binary, root, history, None, env, flags=flags) as web:
            require(sorted(s["name"] for s in web("sites")["sites"]) ==
                    sorted(s["name"] for s in catalog.values()), "startup roster")
            for query in cuts(catalog, blocked):
                args = list(flags)
                for key, value in query.items():
                    for item in value if isinstance(value, list) else [value]:
                        args.extend(["--" + key.replace("_", "-"), str(item)])
                cli = json.loads(run("--coverage", "--format", "json", *args).stdout)
                expected = verify(cli, scope, query, selected(catalog, query), blocked)
                listing = run("--list-sites", *args, check=False)
                require(listing.returncode == (0 if expected else 2)
                        and sorted(listing.stdout.splitlines()) == expected, "CLI membership")
                require(web("coverage", query) == cli, "Web preview")
                if scope == "base":
                    require(json.loads(tool(run, "catalog_coverage", **query)) == cli, "MCP preview")
                    if set(query) == {"tag"}:
                        sites = json.loads(tool(run, "list_sites", **query))["sites"]
                        require(sorted(s["name"] for s in sites) == expected, "MCP listing")
                states[cli["state"]] += 1
                if set(query) == {"top"} and query["top"] >= 50:
                    plateau.append(expected)
        require(len(plateau) == 3 and plateau[0] == plateau[1] == plateau[2], "rank plateau")
        require(states["all_blocked"] == (9 if flags else 8), "blocked cuts")
        output[scope] = dict(cases=sum(states.values()), states=dict(states), plateau=len(plateau[0]))

    fixture = dict(name="LocalMarker07", tags=["demo"], url="https://example.invalid/{username}",
                   signals=[dict(kind="status_found", codes=[200])])
    custom = write(root, "custom", {"sites": [fixture]})
    with session(binary, root, history, custom, env) as web:
        for query in ({}, {"top": 50}):
            args = ["--top", "50"] if query else []
            cli = json.loads(run("--sites", custom, "--coverage", "--format", "json", *args).stdout)
            verify(cli, "custom", query, {"fixture": fixture}, set())
            require(cli == web("coverage", query) and cli["lineage"] == "unknown"
                    and cli["unknown_upstream"] == cli["listed"] == cli["unknown_validation"],
                    "custom isolation")
    # Retain the previous custom overlap and all six private execution controls.
    parked = dict(fixture, tags=["dev"], regex_check="[", url="http://example.invalid/{username}")
    write(root, "custom", {"sites": [parked]})
    with session(binary, root, history, custom, env) as web:
        for args, query in [([], {}), (["--tag", "dev"], {"tag": ["dev"]}),
                            (["--only", "missingmarker07"], {"only": ["missingmarker07"]}),
                            (["--top", "5"], {"top": 5})]:
            view = json.loads(run("--sites", custom, "--coverage", "--format", "json", *args).stdout)
            verify(view, "custom", query, selected({"fixture": parked}, query), {"fixture"})
            require(view == web("coverage", query) and view["overlap"] == view["listed"],
                    "custom overlap")
        require(not list(history.iterdir()), "preview created history")
        checked = reports(web, run, history, root, None)
    return dict(output, schema_version=2, custom_cases=6, history_writes=0,
                private_cases=checked, report_schema=6, public_fields=6,
                replay_exact=True, old_interpretation_rejected=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(audit(args.binary.resolve(), Path(tmp)), sort_keys=True))
