//! Local inventory is deliberately read-only, including the scoped preview.
use std::{fs, io, path::Path};

use adler_core::{Cache, CheckOutcome, Username};
use anyhow::Result;
use clap::ValueEnum;
use serde::Serialize;

use crate::{Cli, cache_path, history_dir};

#[derive(Clone, Copy, Debug, Serialize, ValueEnum)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Scope {
    Cache,
    Watch,
    History,
}

#[derive(Serialize)]
struct Inventory {
    scope: Scope,
    location: std::path::PathBuf,
    files: usize,
    bytes: u64,
    candidates: usize,
    candidate_bytes: u64,
    skipped: usize,
    unreadable: usize,
}

impl Inventory {
    fn inspect(&mut self, path: &Path) {
        let Ok(meta) = fs::symlink_metadata(path) else {
            self.unreadable += 1;
            return;
        };
        if !meta.is_file() {
            self.skipped += 1;
            return;
        }
        let Ok(bytes) = fs::read(path) else {
            self.unreadable += 1;
            return;
        };
        let id = path
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or_default();
        let (recognized, eligible) = match self.scope {
            Scope::Cache => {
                let valid = Cache::is_snapshot(&bytes);
                (valid, valid)
            }
            Scope::Watch => {
                let valid = Username::new(id).is_ok()
                    && serde_json::from_slice::<Vec<CheckOutcome>>(&bytes)
                        .is_ok_and(|rows| rows.iter().all(|row| row.kind.is_found()));
                (valid, valid)
            }
            Scope::History => adler_server::history_store::classify_snapshot(id, &bytes),
        };
        if !recognized {
            self.skipped += 1;
            return;
        }
        self.files += 1;
        self.bytes += bytes.len() as u64;
        if eligible {
            self.candidates += 1;
            self.candidate_bytes += bytes.len() as u64;
        }
    }
}

fn inventory(cli: &Cli, scope: Scope) -> Inventory {
    let cache = cache_path(cli);
    let location = match scope {
        Scope::Cache => cache,
        Scope::Watch => cache
            .parent()
            .unwrap_or_else(|| Path::new("."))
            .join("watch"),
        Scope::History => history_dir(cli),
    };
    let mut result = Inventory {
        scope,
        location: location.clone(),
        files: 0,
        bytes: 0,
        candidates: 0,
        candidate_bytes: 0,
        skipped: 0,
        unreadable: 0,
    };
    let meta = match fs::symlink_metadata(&location) {
        Ok(meta) => meta,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return result,
        Err(_) => {
            result.unreadable += 1;
            return result;
        }
    };
    if meta.is_symlink() {
        result.skipped += 1;
    } else if matches!(scope, Scope::Cache) {
        result.inspect(&location);
    } else if let Ok(entries) = fs::read_dir(location) {
        for entry in entries {
            match entry {
                Ok(file) if file.path().extension().is_some_and(|ext| ext == "json") => {
                    result.inspect(&file.path());
                }
                Ok(_) => result.skipped += 1,
                Err(_) => result.unreadable += 1,
            }
        }
    } else {
        result.unreadable += 1;
    }
    result
}

pub(crate) fn print_inventory(cli: &Cli) -> Result<()> {
    let scopes = cli.cleanup_preview.map_or_else(
        || vec![Scope::Cache, Scope::Watch, Scope::History],
        |scope| vec![scope],
    );
    let rows: Vec<_> = scopes
        .into_iter()
        .map(|scope| inventory(cli, scope))
        .collect();
    println!(
        "{}",
        serde_json::to_string_pretty(&serde_json::json!({
            "read_only":true, "scoped_preview":cli.cleanup_preview.is_some(), "locations":rows,
            "excluded":["exports","manifests","backups","external logs","browser preferences","configuration","lock files"]
        }))?
    );
    anyhow::ensure!(
        rows.iter().all(|r| r.unreadable == 0),
        "inventory incomplete, some entries could not be read"
    );
    Ok(())
}
