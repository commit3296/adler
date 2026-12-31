"""Compile the two public examples outside the workspace, against a local .crate."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples/integration"
REFERENCE = ROOT / "docs/evidence/v0.24.0/stage01/reference.json"
PREVIOUS = "7aa66156e6400b8b4e115c803dee86a85c42b52e7eed877172dca30ef9c92ec2"

# Exercise the old typed helper as well as the five public preview states.
MATRIX = """
use adler_core::{Coverage, CoverageCatalog, CoveragePreview, Registry, SiteFilter};
fn main() -> Result<(), Box<dyn std::error::Error>> {
    let registry = Registry::default_embedded()?;
    let base = CoverageCatalog::Base;
    for query in serde_json::from_reader::<_, Vec<serde_json::Value>>(std::io::stdin())? {
        let filter = SiteFilter {
            top: serde_json::from_value(query["top"].clone())?,
            include: serde_json::from_value::<Option<Vec<String>>>(query["only"].clone())?.unwrap_or_default(),
            tags: serde_json::from_value::<Option<Vec<String>>>(query["tag"].clone())?.unwrap_or_default(),
            ..SiteFilter::default()
        };
        let old = Coverage::for_selection(&filter.apply(registry.sites()), base)?;
        let view = CoveragePreview::for_filter(registry.sites(), &filter, base)?;
        println!("{}", serde_json::to_string(&(old, view))?);
    }
    Ok(())
}
"""


def check(package, previous):
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    if previous and digest != PREVIOUS:
        raise ValueError("unexpected v0.23.0 adler-core package")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with tarfile.open(package) as archive:
            archive.extractall(root, filter="data")
        [core] = root.glob("adler-core-*")
        # Published tarballs can share mtimes and versions. Never reuse
        # another build's path dependency for this compatibility check.
        shutil.copyfile(core / "Cargo.lock", root / "Cargo.lock")
        bins = root / "src/bin"
        bins.mkdir(parents=True)
        for name in ("coverage.rs", "read_report.rs"):
            example = ROOT / "adler-core/examples" / name
            if not previous and example.read_bytes() != (core / "examples" / name).read_bytes():
                raise ValueError("packaged example is stale")
            shutil.copyfile(example, bins / name)
        (bins / "matrix.rs").write_text(MATRIX)
        (root / "Cargo.toml").write_text(
            '[package]\nname = "adler-example-consumer"\nversion = "0.0.0"\nedition = "2024"\n'
            '[dependencies]\nserde_json = "1"\nadler-core = { path = "' + core.name + '" }\n')
        target = root / "target"
        subprocess.run(["cargo", "build", "--offline", "--bins", "--target-dir", target],
                       cwd=root, check=True)

        def run(name, value=None, valid=True):
            binary = target / "debug" / (name + (".exe" if os.name == "nt" else ""))
            result = subprocess.run([binary], cwd=root, capture_output=True, timeout=15,
                                    input=json.dumps(value).encode())
            if valid:
                result.check_returncode()
            elif not result.returncode or result.stdout:
                raise ValueError("accepted invalid report")
            return result.stdout

        cases = json.loads(REFERENCE.read_bytes())["examples"]["base"]
        if json.loads(run("coverage")) != cases[0]["response"]:
            raise ValueError("default preview mismatch")
        output = run("matrix", [case["request"] for case in cases]).splitlines()
        for case, line in zip(cases, output, strict=True):
            old, new = json.loads(line)
            legacy = dict(case["response"], schema_version=1)
            for key in ("state", "top", "ranked", "unranked", "above_top"):
                del legacy[key]
            if old != legacy or new != case["response"]:
                raise ValueError("Rust preview or legacy projection differs")
        report = json.loads((EXAMPLES / "incomplete.json").read_bytes())
        result = json.loads(run("read_report", report))
        if result != dict(execution=report["execution"], negative_rows=1, uncertain_rows=1):
            raise ValueError("execution mismatch")
        for extra in (dict(schema_version=99), dict(execution=None),
                      dict(execution=dict(report["execution"], unreturned=0))):
            run("read_report", {**report, **extra}, valid=False)
        return dict(package_sha256=digest, previous=previous, coverage_cases=len(cases),
                    schemas=[1, 2], rejected_reports=3, **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--previous", action="store_true")
    args = parser.parse_args()
    print(json.dumps(check(args.package, args.previous), sort_keys=True, indent=2))
