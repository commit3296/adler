"""Public fictional controls for stage 08. Never an independent accuracy sample.

Each parent hosts three directories with different codebooks. A directory
stipulates membership of three fictional keys before rendering any probe.
The status rotation is orthogonal to membership. Reusing keys and reply
values *within* a parent makes each single input field uninformative.
"""
from collections import Counter, defaultdict
from urllib.parse import urlsplit
import re

import cohort06
import parents22
from fixtures08 import digest, encode

# The two splits share neither directory families nor signal shapes.
FAMILIES = {
    "plates": ("development", ("basalt", "parchment", "zircon", "vellum")),
    "stamps": ("development", ("rebus", "silica", "ember", "banyan")),
    "shelves": ("sealed", ("awning", "trident", "ginkgo", "lilac")),
    "tickets": ("sealed", ("plover", "crane", "gannet", "swift")),
}
REFERENCES = (
    ("present", "absent", "indeterminate"),
    ("indeterminate", "present", "absent"),
    ("absent", "indeterminate", "present"),
)
EXPECTED = {"present": "found", "absent": "not_found", "indeterminate": "uncertain"}
STATUSES = (200, 202, 203)
FIELDS = ("status", "final_url", "body", "username", "signals")
LOCK = "141755d83f55818d8b5eec87f736d29cbeff409f232e7055cf24488cff34495f"


def _render(family, name, directory, slot):
    user = "k" + digest(f"{name}/{slot}")[:16]
    codes = [digest(f"code/{name}/{i}")[:8] for i in range(3)]
    yes, no = codes[directory], codes[(directory + 1) % 3]
    mark = codes[slot]
    url = f"https://{name}.invalid/{family}/{mark}/{user}"
    if family == "plates":
        body = f"<plate ref='{mark}'/>"
        positive = dict(kind="body_present", text=f"ref='{yes}'")
        negative = dict(kind="body_absent", text=f"ref='{no}'")
    elif family == "stamps":
        body = f"[{mark}] {user}"
        positive = dict(kind="body_username", text=f"[{yes}] {{username}}")
        negative = dict(kind="redirect_absent", fragment=f"/{no}/")
    elif family == "shelves":
        body = encode({"shelf": {mark: user}})
        positive = dict(kind="json_username", pointer=f"/shelf/{yes}")
        negative = dict(kind="body_absent", text=f'"{no}":')
    else:
        body = f"ticket = {mark}."
        positive = dict(kind="body_present", text=f"ticket = {yes}.")
        negative = dict(kind="redirect_absent", fragment=f"/{no}/")
    return dict(username=user, final_url=url, status=STATUSES[(directory + slot) % 3],
                body=body, signals=[positive, negative])


def _generate():
    cases = []
    for family, (split, names) in FAMILIES.items():
        for name in names:
            parent = digest(f"directory23/{name}")
            for directory, membership in enumerate(REFERENCES):
                for slot, reference in enumerate(membership):
                    fixture = _render(family, name, directory, slot)
                    cases.append(dict(id=digest(f"{parent}/{directory}/{slot}"),
                                      parent=parent, split=split, family=family,
                                      reference=reference, expected=EXPECTED[reference],
                                      fixture=fixture, fixture_sha256=digest(encode(fixture))))
    return sorted(cases, key=lambda row: row["id"])


def _keys(fixture):
    # Catch reskins that change host, user, codewords, whitespace or status.
    url = urlsplit(fixture["final_url"])
    body = fixture["body"].replace(fixture["username"], "{key}")
    yield "host", url.hostname
    yield "username", fixture["username"]
    yield "signals", encode(fixture["signals"])
    yield "template", re.sub(r"\s+|[a-f0-9]{8,}", "", body.casefold())


def preflight(cases):
    """Check the complete roster before sending any payloads to the adapter."""
    owners = {}
    for old in cohort06.controls() + [r["fixture"] for r in parents22.primary()]:
        for key in _keys(old):
            owners[key] = "legacy"

    ids, fixtures = set(), set()
    cells = defaultdict(Counter)
    counts = Counter()
    parents = defaultdict(set)
    for row in cases:
        fixture = row["fixture"]
        split = row["split"]
        if set(fixture) != set(FIELDS) or digest(encode(fixture)) != row["fixture_sha256"]:
            raise ValueError("invalid or stale control payload")
        if row["id"] in ids or row["fixture_sha256"] in fixtures:
            raise ValueError("duplicate control")
        ids.add(row["id"])
        fixtures.add(row["fixture_sha256"])
        if row["expected"] != EXPECTED.get(row["reference"]):
            raise ValueError("control reference mismatch")
        shape = tuple(sorted(s["kind"] for s in fixture["signals"]))
        for key in [("parent", row["parent"]), ("family", row["family"]),
                    ("shape", shape), *_keys(fixture)]:
            if owners.setdefault(key, split) != split:
                raise ValueError(f"cross-split leakage: {key[0]}")
        parents[split].add(row["parent"])
        counts[split] += 1
        for field in FIELDS:
            cells[row["parent"], field, encode(fixture[field])][row["expected"]] += 1

    for (_, field, _), outcomes in cells.items():
        if outcomes != Counter(EXPECTED.values()):
            raise ValueError(f"unbalanced single-field control: {field}")
    binding = digest(encode(sorted(cases, key=lambda r: r["id"])))
    if binding != LOCK:
        raise ValueError("incomplete or modified control roster")
    return dict(sha256=binding, cases=len(cases), parents=sum(map(len, parents.values())),
                splits=dict(counts), families=len(FAMILIES), balanced_fields=list(FIELDS))


def rows():
    cases = _generate()
    preflight(cases)
    return cases
