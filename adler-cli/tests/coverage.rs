//! Only local aggregate diagnostics, without creating scan artifacts.
use assert_cmd::Command;
use predicates::str;
use serde_json::{Value, json};
use tempfile::TempDir;

fn adler() -> Command {
    Command::cargo_bin("adler").unwrap()
}

#[test]
fn coverage_reconciles_with_the_current_default_and_base_lists() {
    for (flags, catalog, listed, plaintext, ceiling, ranked) in [
        (&[][..], "combined", 2205, 638, 1560, 40),
        (&["--no-wmn"][..], "base", 1821, 629, 1185, 32),
    ] {
        let output = adler()
            .args(flags)
            .args(["--coverage", "--format", "json"])
            .assert()
            .success()
            .stderr("");
        let actual: Value = serde_json::from_slice(&output.get_output().stdout).unwrap();
        assert_eq!(
            actual,
            json!({
                "schema_version": 2, "catalog": catalog, "lineage": "bundled",
                "state": "partial", "top": null, "ranked": ranked,
                "unranked": listed - ranked, "above_top": 0,
                "listed": listed, "plaintext_blocked": plaintext,
                "unsupported_constraints": 8, "overlap": 1,
                "policy_blocked": listed - ceiling, "eligible_ceiling": ceiling,
                "unknown_upstream": 279, "without_non_source_tag": 520,
                "unknown_validation": listed
            })
        );
    }
}

#[test]
fn coverage_applies_the_same_filters_as_plain_listing_without_identifying_rows() {
    let temp = TempDir::new().unwrap();
    let path = temp.path().join("private-file.json");
    std::fs::write(&path, r#"{"sites":[
        {"name":"SecretFixture","url":"http://127.0.0.1:1/{username}","tags":["source:hidden"],"popularity":1,
         "signals":[{"kind":"status_found","codes":[200]}]},
        {"name":"SecretBlocked","url":"http://example.invalid/{username}","regex_check":"[","popularity":2,
         "tags":["test"],"signals":[{"kind":"status_found","codes":[200]}]},
        {"name":"SecretRestricted","url":"https://restricted.invalid/{username}","tags":["nsfw"],
         "signals":[{"kind":"status_found","codes":[200]}]},
        {"name":"SecretDisabled","url":"https://disabled.invalid/{username}","disabled":true,
         "disabled_reason":"private-reason","signals":[{"kind":"status_found","codes":[200]}]}
    ]}"#).unwrap();

    let command = || {
        let mut cmd = adler();
        cmd.current_dir(temp.path())
            .arg("--sites")
            .arg(&path)
            .arg("--cache-path")
            .arg(temp.path().join("absent-cache"))
            .arg("--scans-dir")
            .arg(temp.path().join("absent-history"));
        cmd
    };
    command()
        .arg("--list-sites")
        .assert()
        .success()
        .stdout("SecretFixture\nSecretBlocked\n");
    let output = command()
        .args(["--coverage", "--format", "json"])
        .assert()
        .success()
        .stderr("");
    let actual: Value = serde_json::from_slice(&output.get_output().stdout).unwrap();
    assert_eq!(
        actual,
        json!({
            "schema_version": 2, "catalog": "custom", "lineage": "unknown",
            "state": "partial", "top": null, "ranked": 2, "unranked": 0, "above_top": 0,
            "listed": 2, "plaintext_blocked": 1, "unsupported_constraints": 1,
            "overlap": 1, "policy_blocked": 1, "eligible_ceiling": 1,
            "unknown_upstream": 2, "without_non_source_tag": 1, "unknown_validation": 2
        })
    );
    for (flags, listed, blocked) in [
        (vec!["--nsfw"], 3, 1),
        (vec!["--top", "1"], 1, 0),
        (vec!["--tag", "test"], 1, 1),
        (vec!["--exclude-tag", "test"], 1, 0),
        (vec!["--only", "Disabled"], 0, 0),
        (vec!["--exclude", "Secret"], 0, 0),
    ] {
        let out = command()
            .args(["--coverage", "--format", "json"])
            .args(flags)
            .assert()
            .success()
            .stderr("");
        let v: Value = serde_json::from_slice(&out.get_output().stdout).unwrap();
        assert_eq!(v["listed"], listed);
        assert_eq!(v["policy_blocked"], blocked);
        assert_eq!(v["eligible_ceiling"], listed - blocked);
        assert_eq!(v["lineage"], "unknown");
    }
    for (language, label, ceiling) in [
        ("en", "Unknown lineage", "Ceiling before username checks  1"),
        (
            "ru",
            "Происхождение неизвестно",
            "Максимум до проверки никнейма  1",
        ),
    ] {
        let out = command()
            .args(["--coverage", language])
            .assert()
            .success()
            .stderr("")
            .stdout(str::contains(label))
            .stdout(str::contains(ceiling));
        let text = std::str::from_utf8(&out.get_output().stdout).unwrap();
        for private in [
            "Secret",
            "example.invalid",
            "127.0.0.1",
            "private-",
            "hidden",
        ] {
            assert!(!text.contains(private));
        }
    }
    assert_eq!(std::fs::read_dir(temp.path()).unwrap().count(), 1);
}

fn ranked_fixture(temp: &TempDir) -> std::path::PathBuf {
    let path = temp.path().join("fixture.json");
    std::fs::write(
        &path,
        r#"{"sites":[
        {"name":"PrivateA","url":"https://a.invalid/{username}","tags":["group"],"popularity":2,
         "signals":[{"kind":"status_found","codes":[200]}]},
        {"name":"PrivateB","url":"http://b.invalid/{username}","tags":["group"],"popularity":7,
         "signals":[{"kind":"status_found","codes":[200]}]},
        {"name":"PrivateC","url":"https://c.invalid/{username}","tags":["group"],
         "signals":[{"kind":"status_found","codes":[200]}]},
        {"name":"PrivateD","url":"https://d.invalid/{username}","tags":["other"],"popularity":1,
         "signals":[{"kind":"status_found","codes":[200]}]}
    ]}"#,
    )
    .unwrap();
    path
}

#[test]
fn localized_previews_distinguish_rank_losses_from_policy_and_filter_losses() {
    let temp = TempDir::new().unwrap();
    let path = ranked_fixture(&temp);
    for (flags, state, en, ru, [ranked, unranked, above, listed]) in [
        (
            ["--exclude", "Private"],
            "empty",
            "No enabled sites",
            "Ни один активный сайт",
            [0, 0, 0, 0],
        ),
        (
            ["--top", "1"],
            "rank_empty",
            "rank cutoff removed",
            "Фильтр рейтинга исключил",
            [2, 1, 2, 0],
        ),
        (
            ["--only", "PrivateB"],
            "all_blocked",
            "block every listed site",
            "блокируют все сайты",
            [1, 0, 0, 1],
        ),
        (
            ["--top", "2"],
            "unblocked",
            "No listed sites are blocked",
            "не блокируют сайты",
            [2, 1, 1, 1],
        ),
        (
            ["--top", "500"],
            "partial",
            "block some listed sites",
            "блокируют часть сайтов",
            [2, 1, 0, 2],
        ),
    ] {
        let command = || {
            let mut cmd = adler();
            cmd.current_dir(temp.path())
                .arg("--sites")
                .arg(&path)
                .arg("--scans-dir")
                .arg(temp.path().join("history"))
                .args(["--tag", "group"])
                .args(flags);
            cmd
        };
        let out = command()
            .args(["--coverage", "--format", "json"])
            .assert()
            .success()
            .stderr("");
        let v: Value = serde_json::from_slice(&out.get_output().stdout).unwrap();
        assert_eq!(v["state"], state);
        assert_eq!(v["ranked"], ranked);
        assert_eq!(v["unranked"], unranked);
        assert_eq!(v["above_top"], above);
        assert_eq!(v["listed"], listed);
        assert_eq!(
            v["top"],
            if flags[0] == "--top" {
                json!(flags[1].parse::<u32>().unwrap())
            } else {
                Value::Null
            }
        );
        for (language, label, unranked_label) in
            [("en", en, "Unranked"), ("ru", ru, "Без рейтинга")]
        {
            let out = command()
                .args(["--coverage", language])
                .assert()
                .success()
                .stderr("")
                .stdout(str::contains(label))
                .stdout(str::contains(format!("{unranked_label}  {unranked}")));
            let text = std::str::from_utf8(&out.get_output().stdout).unwrap();
            assert!(!text.contains("Private") && !text.contains(".invalid"));
            let plateau = if language == "en" {
                "A higher --top value"
            } else {
                "увеличение --top"
            };
            assert_eq!(text.contains(plateau), flags == ["--top", "500"]);
        }
    }
    assert_eq!(std::fs::read_dir(temp.path()).unwrap().count(), 1);
}

#[test]
fn coverage_rejects_other_modes_and_keeps_catalog_errors_private() {
    for mode in [
        "--web",
        "--mcp",
        "--list-sites",
        "--list-tags",
        "--inventory",
        "--doctor",
        "--cache-clear",
    ] {
        adler()
            .args(["--coverage", mode])
            .assert()
            .code(2)
            .stdout("")
            .stderr(str::contains("--coverage"));
    }
    adler()
        .args(["--coverage", "--sites", "private-missing-file"])
        .assert()
        .code(2)
        .stdout("")
        .stderr("adler: could not load custom coverage catalog\n");
    adler()
        .args(["--coverage", "--format", "html"])
        .assert()
        .code(2)
        .stdout("")
        .stderr(str::contains("--coverage"));
}
