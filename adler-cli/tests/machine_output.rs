//! The CLI contract for subprocess callers. The synthetic catalog rejects
//! all fixture names locally, so the test never starts an HTTP request.

use assert_cmd::Command;
use serde_json::Value;
use tempfile::TempDir;

#[test]
fn coverage_keeps_a_valid_empty_preview_distinct_from_invalid_arguments() {
    let preview = |args: &[&str], code| {
        Command::cargo_bin("adler")
            .unwrap()
            .args(["--no-wmn", "--coverage", "--format", "json"])
            .args(args)
            .assert()
            .code(code)
    };
    let valid = preview(&["--top", "0"], 0).stderr("");
    let body: Value = serde_json::from_slice(&valid.get_output().stdout).unwrap();
    assert_eq!(body["state"], "rank_empty");
    assert_eq!(body["listed"], 0);
    for args in [["--toop", "50"], ["--top", "invalid"]] {
        preview(&args, 2).stdout("");
    }
}

#[test]
fn uncertain_rows_keep_exit_one_and_their_single_and_batch_shapes() {
    let temp = TempDir::new().unwrap();
    std::fs::write(
        temp.path().join("catalog.json"),
        r#"{"sites":[{"name":"Local","url":"http://127.0.0.1:1/{username}",
            "regex_check":"^[0-9]+$","signals":[{"kind":"status_found","codes":[200]}]}]}"#,
    )
    .unwrap();
    std::fs::write(temp.path().join("input.txt"), "alpha\nbeta\n").unwrap();

    for (args, names) in [
        (&["alpha"][..], &["alpha"][..]),
        (&["--input", "input.txt"][..], &["alpha", "beta"][..]),
    ] {
        let run = |format| {
            Command::cargo_bin("adler")
                .unwrap()
                .current_dir(temp.path())
                .args([
                    "--sites",
                    "catalog.json",
                    "--ephemeral",
                    "--no-progress",
                    "--format",
                    format,
                ])
                .args(args)
                .assert()
                .code(1)
        };
        let output = run("json");
        let groups: Vec<Value> = serde_json::from_slice(&output.get_output().stdout).unwrap();
        assert_eq!(groups.len(), names.len());

        let output = run("ndjson");
        let raw = std::str::from_utf8(&output.get_output().stdout).unwrap();
        assert!(raw.ends_with('\n'));
        let lines: Vec<Value> = raw
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(lines.len(), names.len(), "no synthetic terminal record");

        for ((group, line), name) in groups.iter().zip(&lines).zip(names) {
            let row = if names.len() == 1 {
                assert!(line.get("username").is_none());
                group
            } else {
                assert_eq!(group["username"], *name);
                assert_eq!(line["username"], *name);
                let results = group["results"].as_array().unwrap();
                assert_eq!(results.len(), 1);
                &results[0]
            };
            for value in [row, line] {
                assert_eq!(value["site"], "Local");
                assert_eq!(value["kind"], "uncertain");
                assert_eq!(value["reason"], "username_not_allowed");
            }
        }
    }
}
