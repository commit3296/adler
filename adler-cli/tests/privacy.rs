//! Local-only tests of the saved-report privacy boundary.
use assert_cmd::Command;
use predicates::str::contains;
use serde_json::{Value, json};
use std::{fs, path::Path};

fn adler(dir: &Path) -> Command {
    let mut cmd = Command::cargo_bin("adler").unwrap();
    cmd.env("XDG_CACHE_HOME", dir)
        .env("XDG_CONFIG_HOME", dir)
        .arg("--scans-dir")
        .arg(dir.join("history"));
    cmd
}

fn seed(root: &Path, id: &str, time: u64) {
    let dir = root.join("history");
    fs::create_dir_all(&dir).unwrap();
    let raw = json!({
    "schema_version":5,"scan_id":id,"username":"secretUser","site_count":2,
    "created_at_ms":time,"elapsed_ms":1,
    "summary":{"found":1,"not_found":0,"uncertain":1},
    "outcomes":[
        {"site":"secretSite","url":"https://secret.invalid/secret%20Link","kind":"found",
        "evidence":["secretEvidence"],"elapsed_ms":0,
        "profile_evidence":[{"kind":"external_link","field":"website","value":"secretNested",
            "source":{"site":"secretSource","url":"https://example.invalid/%73ecret","origin":"extractor"}}]},
        {"site":"secretOther","url":"https://example.invalid","kind":"uncertain",
         "reason":{"network":"secretError"},"elapsed_ms":0}
    ]});
    fs::write(
        dir.join(format!("{id}.json")),
        serde_json::to_vec(&raw).unwrap(),
    )
    .unwrap();
}

#[test]
fn manifest_is_private_exact_and_fails_closed() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path();
    seed(root, "prior", 0);
    seed(root, "current", 3);
    seed(root, "later", 4);
    let path = root.join("private.json");
    let capture = || {
        adler(root)
            .args([
                "--report-scan",
                "current",
                "--report-format",
                "json",
                "--report-manifest",
            ])
            .arg(&path)
            .assert()
    };
    let original = capture().success().get_output().stdout.clone();
    let manifest = fs::read(&path).unwrap();
    let data: Value = serde_json::from_slice(&manifest).unwrap();
    assert_eq!(data["prior"].as_array().unwrap().len(), 1);
    assert_eq!(data["prior"][0]["id"], "prior");
    assert_eq!(data["excluded"]["outside_window"], 1);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(fs::metadata(&path).unwrap().permissions().mode() & 0o077, 0);
    }
    capture().failure();
    assert_eq!(fs::read(&path).unwrap(), manifest);
    let replay = || {
        adler(root)
            .arg("--replay-manifest")
            .arg(&path)
            .args(["--report-format", "json"])
            .assert()
    };
    seed(root, "unlisted", 2);
    fs::remove_file(root.join("history/later.json")).unwrap();
    replay().success().stdout(original);
    assert_eq!(
        data["interpretation"],
        "saved_report_v6_points_v3_timeline_v3"
    );
    for interpretation in [
        "saved_report_v6_points_v3_timeline_v2",
        "saved_report_v5_points_v2_timeline_v1",
        "saved_report_v5_points_v3_timeline_v2",
    ] {
        let mut old = data.clone();
        old["interpretation"] = json!(interpretation);
        fs::write(&path, old.to_string()).unwrap();
        replay()
            .failure()
            .stdout("")
            .stderr(contains("unsupported manifest or interpretation"));
    }
    fs::write(&path, &manifest).unwrap();
    seed(root, "prior", 1);
    replay()
        .failure()
        .stdout("")
        .stderr(contains("changed input"));
    fs::remove_file(root.join("history/prior.json")).unwrap();
    replay()
        .failure()
        .stdout("")
        .stderr(contains("missing or unreadable"));
    let mut tampered = data;
    tampered["target"]["id"] = json!("../outside");
    fs::write(&path, tampered.to_string()).unwrap();
    replay()
        .failure()
        .stdout("")
        .stderr(contains("incomplete replay"));
}

#[test]
fn redaction_never_embeds_the_original_or_private_metadata() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path();
    seed(root, "secretId", 1);
    for format in ["json", "html", "markdown"] {
        let result = adler(root)
            .args([
                "--report-scan",
                "secretId",
                "--report-format",
                format,
                "--redacted",
            ])
            .assert()
            .success();
        let text = std::str::from_utf8(&result.get_output().stdout).unwrap();
        assert!(text.contains("redacted"));
        for marker in ["secret", "%73", "%20", "revision", "http", "sha256"] {
            assert!(!text.contains(marker), "{text}");
        }
        if format == "json" {
            assert_eq!(
                serde_json::from_str::<Value>(text).unwrap(),
                json!({
                    "redacted":true,"replayable":false,"total":2,"found":1,"not_found":0,"uncertain":1
                })
            );
        }
    }
    for (locale, reason) in [("en", "Network error"), ("ru", "Ошибка сети")] {
        adler(root)
            .args(["--report-scan", "secretId", "--report-overview", locale])
            .assert()
            .success()
            .stdout(contains(reason));
    }
}

#[test]
fn saved_execution_overview_keeps_missing_results_separate_from_unknowns() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path();
    seed(root, "partial", 1);
    let path = root.join("history/partial.json");
    let mut record: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    record["site_count"] = json!(5);
    record["interrupted"] = json!(true);
    let original = serde_json::to_vec(&record).unwrap();
    fs::write(&path, &original).unwrap();
    for (locale, header, selected, unresolved, missing, cancelled) in [
        (
            "en",
            "Saved execution",
            "Selected sites 5",
            "Unresolved 1",
            "Missing results 3",
            "Cancelled 3",
        ),
        (
            "ru",
            "Сохранённая проверка",
            "Выбрано сайтов 5",
            "Без однозначного результата 1",
            "Нет результата 3",
            "Отменено 3",
        ),
    ] {
        adler(root)
            .args([
                "--report-scan",
                "partial",
                "--report-overview",
                locale,
                "--top",
                "1",
            ])
            .assert()
            .success()
            .stdout(contains(header))
            .stdout(contains(selected))
            .stdout(contains(unresolved))
            .stdout(contains(missing))
            .stdout(contains(cancelled));
    }
    assert_eq!(fs::read(&path).unwrap(), original);
}

#[test]
fn scoped_preview_preserves_decoys_and_does_not_list_handles() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path();
    seed(root, "secretId", 0);
    let dir = root.join("history");
    let decoy = dir.join("decoy.json");
    fs::write(&decoy, "{}").unwrap();
    fs::copy(dir.join("secretId.json"), dir.join("copy.json")).unwrap();
    #[cfg(unix)]
    std::os::unix::fs::symlink(&decoy, dir.join("link.json")).unwrap();
    let watch = root.join("adler/watch");
    fs::create_dir_all(&watch).unwrap();
    fs::write(watch.join("secretUser.json"), "[]").unwrap();
    fs::write(
        root.join("adler/cache.json"),
        r#"{"version":1,"entries":[]}"#,
    )
    .unwrap();
    let inventory = adler(root).arg("--inventory").assert().success();
    let body = &inventory.get_output().stdout;
    assert!(!String::from_utf8_lossy(body).contains("secret"));
    let values: Value = serde_json::from_slice(body).unwrap();
    for row in values["locations"].as_array().unwrap() {
        assert_eq!(row["files"], 1);
        assert!(row["bytes"].as_u64().unwrap() > 0);
    }
    let preview = adler(root)
        .args(["--cleanup-preview", "history"])
        .assert()
        .success();
    let data: Value = serde_json::from_slice(&preview.get_output().stdout).unwrap();
    assert_eq!(data["locations"].as_array().unwrap().len(), 1);
    assert_eq!(data["locations"][0]["candidates"], 1);
    assert_eq!(data["locations"][0]["skipped"], 2 + usize::from(cfg!(unix)));
    assert_eq!(fs::read_to_string(decoy).unwrap(), "{}");
    assert!(dir.join("secretId.json").exists());
    assert!(watch.join("secretUser.json").exists());
}

#[test]
fn ephemeral_rejects_persistent_modes_and_leaves_no_files() {
    let temp = tempfile::tempdir().unwrap();
    let root = temp.path();
    for mode in [
        "--watch",
        "--cache-clear",
        "--audit-log",
        "--mcp",
        "--inventory",
    ] {
        let mut cmd = adler(root);
        cmd.args(["--ephemeral", mode]);
        if mode == "--audit-log" {
            cmd.arg(root.join("audit"));
        }
        if matches!(mode, "--audit-log" | "--watch") {
            cmd.arg("fixture");
        }
        cmd.assert().failure().stderr(contains("cannot be used"));
    }
    let sites = root.join("sites.json");
    fs::write(&sites,r#"{"sites":[{"name":"Local","url":"http://127.0.0.1:1/{username}","signals":[{"kind":"status_found","codes":[200]}]}]}"#).unwrap();
    adler(root)
        .arg("--sites")
        .arg(&sites)
        .args(["--ephemeral", "fixture"])
        .assert()
        .code(1);
    assert_eq!(fs::read_dir(root).unwrap().count(), 1);
}
