# Adler Fast Release · Shadow decision

[Stage 3](fast-release-roadmap.md) adds an offline check for stable
v0.24.0. [The script](../scripts/fast_release_gate.py) reads files and
prints one JSON diagnostic. It cannot approve a release, change the
existing [publication guard](../scripts/release_gate.py), run archived
binaries or write Actions outputs. It needs Python 3.11 or later.

## Rehearse without a release

From the repository root, exercise the positive path, negative cases and
the existing guard. The [synthetic fixture](../scripts/test_fast_release_gate.py)
builds five small archives, four package metadata fixtures and two complete
raw Q12 datasets. A previous-attempt archive is permitted when its exact
producer job and digest have been reviewed for the same run.

```sh
python3 -B -m unittest discover -s scripts -p 'test_fast_release_gate.py'
python3 -B -m unittest discover -s scripts -p 'test_release_gate.py'
```

When the private rehearsal files are available, independently replay the
[paired measurements](../bench/runtime/paired24.md). The following command
must return status 1 and report both campaigns on the original receipts.

```sh
python3 -B scripts/fast_release_gate.py replay-q12 \
  ../artifacts/v0.24.0-c8f28080839d/rc1-local-c8f2808 \
  ../artifacts/v0.24.0-c8f28080839d/rc1-native-c8f2808
```

| Replayed campaign | Historical misses / 36 | Production misses / 24 |
|---|---:|---:|
| Local c8f2808 | 1 | 3 |
| Actions c8f2808 | 5 | 5 |

The two archived runs remain blocked. A successful replay alone prints
`replay_only`. This command also accepts older RC campaigns for diagnosis.
The complete shadow review rejects all prerelease versions.

## Compare an independently reviewed bundle

Use a read-only directory prepared by a trusted reviewer. Obtain the
approval digest, dispatch ID and attempt, remote main SHA, stable workspace
version, reviewed docs SHA and actual legacy guard outcome independently
of that directory. Never source those arguments from a candidate artifact.
Pass `--require-audit` when the push triggers the path-filtered audit job.
Omit it only after checking that the job is inapplicable.

```sh
python3 -B scripts/fast_release_gate.py review "$BUNDLE" \
  --approval-sha256 "$REVIEWED_APPROVAL_DIGEST" \
  --dispatch-id "$DISPATCH_ID" --attempt "$DISPATCH_ATTEMPT" \
  --main-sha "$REMOTE_MAIN" --docs-sha "$REVIEWED_DOCS" --version 0.24.0 \
  --legacy "$LEGACY_DECISION" --require-audit
```

The observed legacy outcome is `allow`, `skip` or `block`. Compare it with
`decision` in the diagnostic. Any failed evidence check gives `block` and
exit status 1. An existing block stays blocked. An existing skip stays a
skip on valid evidence. Status zero also covers a skip, so never wire this
script's exit code to a publish job.

### Version 1 inputs

Use the fixture's `ShadowChecks.setUp` and `args` as the executable schema.
File pins apply to the exact bytes. Q12 manifest pins use the existing
canonical digest from paired24.

- `approval.json` contains `schema` 1, `approved` true, `repository`
  commit3296/adler, `ref` refs/heads/main, `sha`, `version`, `docs_sha`,
  `dispatch_id`, `attempt` and `evidence_sha256`. Changing the dispatch,
  retry attempt or reviewed inputs requires a new pin.
- `evidence.json` contains `schema` 1 plus the six fields below.
- `archives/` contains exactly the five native archives and receipts
  checked by [verify_release_set](../scripts/verify_release_set.py).
- `crates/` contains the four versioned Cargo archives. First verify the
  tracked checkout and run [verify_crate_archives](../scripts/verify_crate_archives.py)
  against the generated Web assets. Cargo can mark the server archive
  dirty because of ignored dist files. Only the server may carry that
  marker, and both checks must be attested.
- `local/` and `native/` each contain `manifest.json` and the complete
  `series/` from the frozen campaign. Include both attempts in the
  review and preserve every other attempt in the release log.

| Evidence field | Reviewed binding |
|---|---|
| checks | Successful main push CI and CodeQL workflow records keyed by protected check name, plus applicable cargo audit |
| producer | Successful main release.yml manual run, SHA, run ID and latest attempt |
| targets | Exactly five target records with parent run, successful job, producing attempt, distinct artifact ID, name, features and archive digest |
| docs | Successful Pages and link checks, their IDs, docs repository and SHA, source SHA and version |
| crates | Content verification, tracked-tree check and SHA-256 map keyed by package |
| q12 | Local and native campaign IDs, manifest and CLI digests, power and isolation confirmations. The native CLI digest must match the macOS arm64 receipt |

## Limits before enforcement

Reviewers must independently confirm producer identity, protected check
origin, workflow revisions, current successful attempt for each target,
artifact ownership and freshness, applicable checks, package verification,
power, isolation and the complete list of campaigns. The offline script
validates consistency with the pinned snapshot. It cannot establish the
authenticity of a pin, fetch current remote state, detect omitted attempts
or consume approval atomically. Repeating the identical read-only
comparison is intentional. Before enforcing this path, integrate a
trusted collector, authenticated approval, a serialized final state check
and durable replay protection. Preserve the existing main, tag and
duplicate dispatch checks throughout migration.
