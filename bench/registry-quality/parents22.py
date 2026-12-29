"""Stage 09 fictional directories. Generate with python3 parents22.py > parents22.json.

Directory membership is stipulated before rendering any response. An absent
entry is explicitly reserved as empty. An indeterminate entry has no membership
record. A withheld binary entry retains its membership but has a pending reply.
No registry, runtime predictions, network access or random state are inputs.
"""
import argparse
import json
from pathlib import Path

from cohort06 import FAMILIES, REFERENCES, SPLITS, sha256
from compare import unique_keys

MANIFEST = Path(__file__).with_suffix(".json")
# First four directories in each row are development, last four are sealed.
# Each directory has its own namespace, endpoint and marker or status contract.
DIRECTORIES = {
    "both_body_kinds": (
        ("acorn", "notes", "inked", "blank"), ("brass", "keys", "cut", "raw"),
        ("copper", "lines", "live", "idle"), ("drift", "logs", "moored", "afloat"),
        ("easel", "frames", "painted", "bare"), ("fable", "books", "bound", "loose"),
        ("glaze", "tiles", "fired", "clay"), ("hearth", "lamps", "lit", "dark")),
    "one_body_kind": (
        ("ibis", "nests", "woven", 404), ("jasper", "stones", 200, "rough"),
        ("kiln", "bowls", 203, "broken"), ("larch", "cones", "seeded", 410),
        ("moss", "trails", 200, "overgrown"), ("nimbus", "clouds", "rain", 410),
        ("oak", "rings", "carved", 404), ("pearl", "shells", 203, "hollow")),
    "status_only": (
        ("quartz", "veins", 200, 410), ("reed", "pipes", 201, 404),
        ("spruce", "trees", 203, 404), ("tulip", "bulbs", 206, 410),
        ("umber", "dyes", 203, 410), ("violet", "blooms", 206, 404),
        ("wax", "seals", 204, 410), ("yarn", "spools", 204, 404)),
    "redirect": (
        ("alder", "grove", 200, "stump"), ("breeze", "sails", 203, "calm"),
        ("coral", "reefs", 200, "sand"), ("delta", "streams", 201, "dry"),
        ("echo", "songs", 203, "silence"), ("fern", "leaves", 201, "wilt"),
        ("grain", "fields", 200, "fallow"), ("harbor", "docks", 203, "tide")),
    "username": (
        ("indigo", "swatches", "json", 404), ("juniper", "berries", "text", 410),
        ("kite", "tails", "text", 404), ("linen", "folds", "json", 410),
        ("maple", "seeds", "text", 404), ("nectar", "cups", "json", 410),
        ("opal", "gems", "json", 404), ("plume", "feathers", "text", 410)),
}
EXPECTED = {"present": "found", "absent": "not_found", "indeterminate": "uncertain"}


def _contract(family, name, path, positive, negative):
    """Declare signals and the two observable reply patterns for a directory."""
    yes = {"kind": "status_found", "codes": [positive]}
    no = {"kind": "status_not_found", "codes": [negative]}
    replies = {"present": {"status": positive}, "absent": {"status": negative}}
    if family == "username":
        if positive == "json":
            yes = {"kind": "json_username", "pointer": f"/{name}/{path}"}
            body = json.dumps({name: {path: "{username}"}})
        else:
            body = f"[{name}/{path}={{username}}]"
            yes = {"kind": "body_username", "text": body}
        replies["present"] = {"status": 200, "body": body}
    elif isinstance(positive, str):
        yes = {"kind": "body_present", "text": f"{name}:{positive}"}
        replies["present"] = {"status": 200, "body": f"<{name}:{positive}>"}

    if family == "redirect":
        fragment = f"/{negative}/{name}/"
        no = {"kind": "redirect_absent", "fragment": fragment}
        replies["absent"] = {"status": 302, "final_url": f"https://{name}.invalid{fragment}"}
    elif isinstance(negative, str):
        no = {"kind": "body_absent", "text": f"{name}:{negative}"}
        replies["absent"] = {"status": 203 if positive == 200 else 200, "body": f"<{name}:{negative}>"}
    return [yes, no], replies


def generate():
    parents = []
    for family_index, family in enumerate(FAMILIES):
        for index, (name, path, positive, negative) in enumerate(DIRECTORIES[family]):
            split, slot = divmod(index, 4)
            parent = sha256(["directory22", name])
            directory = {ref: "u" + sha256([parent, i])[:16] for i, ref in enumerate(REFERENCES)}
            withheld = {0: ["present"], 2: ["absent"]}.get((slot + family_index + split) % 4, [])
            template = f"https://{name}.invalid/{path}/{{username}}"
            signals, replies = _contract(family, name, path, positive, negative)
            observations = {}
            for ref, user in directory.items():
                reply = {} if ref in withheld else replies.get(ref, {})
                observations[user] = {
                    "status": reply.get("status", 202),
                    "body": reply.get("body", "" if reply.get("status") == 204 else f"[{name}]").replace("{username}", user),
                    "final_url": reply.get("final_url", template).replace("{username}", user),
                }
            parents.append(dict(id=parent, split=SPLITS[split], family=family, template=template,
                                signals=signals, directory=directory, observations=observations,
                                withheld=withheld))
    return {"parents": parents}


def render(data):
    return json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n"


def load():
    raw = MANIFEST.read_bytes()
    if raw != render(generate()).encode():
        raise ValueError("stage 09 directory manifest differs from its generator")
    return json.loads(raw, object_pairs_hook=unique_keys)


def primary(data=None):
    """Keep labels and policy outside the adapter's five-field input."""
    rows = []
    for source in (load() if data is None else data)["parents"]:
        for ref, user in source["directory"].items():
            fixture = dict(source["observations"][user], username=user, signals=source["signals"])
            expected = "uncertain" if ref in source["withheld"] else EXPECTED[ref]
            rows.append(dict(id=sha256([source["id"], user]), parent=source["id"],
                             split=source["split"], family=source["family"], reference=ref,
                             expected=expected, fixture=fixture, fixture_sha256=sha256(fixture)))
    return sorted(rows, key=lambda row: row["id"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    if parser.parse_args().check:
        load()
    else:
        print(render(generate()), end="")
