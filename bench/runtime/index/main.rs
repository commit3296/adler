//! Disposable, offline index experiment. No input paths or real user data.
use adler_server::history_store::{read_scan, read_summaries};
use rusqlite::{Connection, OpenFlags, params};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{error::Error, fs, path::Path, time::Instant};
use tempfile::TempDir;

type Result<T> = std::result::Result<T, Box<dyn Error>>;
type Page = (Vec<Value>, usize);
const NAME: &str = "fixture0";
const SCHEMA: u32 = 1;
const VALIDATOR: u32 = 1;

fn json_page(dir: &Path, filtered: bool) -> Result<Page> {
    let (rows, skipped) = read_summaries(dir, filtered.then_some(NAME))?;
    let take = if filtered { 10 } else { usize::MAX };
    Ok((rows.into_iter().take(take).map(|r| json!({
        "id":r.id, "username":r.username, "time":r.created_at_ms, "started":r.started_at,
        "revision":r.revision, "schema":r.schema_version, "elapsed":r.elapsed_ms,
        "sites":r.site_count, "summary":r.summary, "mismatch":r.summary_mismatch,
    })).collect(), skipped))
}

// Reconcile the whole source set. Do not trust file sizes or mtimes.
fn fingerprint(dir: &Path) -> Result<([u8; 32], u64)> {
    let mut files = Vec::new();
    for entry in fs::read_dir(dir)? {
        let path = entry?.path();
        if path.extension().is_some_and(|x| x == "json") {
            files.push(path);
        }
    }
    files.sort_unstable();
    let mut digest = Sha256::new();
    let mut bytes = 0;
    for path in files {
        digest.update(Sha256::digest(path.file_name().unwrap().as_encoded_bytes()));
        if fs::symlink_metadata(&path)?.is_file() {
            let raw = fs::read(path)?;
            bytes += raw.len() as u64;
            digest.update([1]);
            digest.update(Sha256::digest(raw));
        } else {
            digest.update([0]);
        }
    }
    Ok((digest.finalize().into(), bytes))
}

struct Index {
    // A process-local seal. Rebuild on restart instead of trusting an unknown file.
    seal: [u8; 32],
    sources: [u8; 32],
    skipped: usize,
}

fn key(time: u64) -> String {
    format!("{time:020}")
}

impl Index {
    fn build(dir: &Path, path: &Path) -> Result<Self> {
        let (sources, _) = fingerprint(dir)?;
        let (rows, skipped) = json_page(dir, false)?;
        let mut file = tempfile::NamedTempFile::new_in(path.parent().unwrap())?;
        {
            let mut db = Connection::open(file.path())?;
            let tx = db.transaction()?;
            tx.execute_batch(
                "CREATE TABLE summaries(id TEXT PRIMARY KEY, name TEXT, stamp TEXT, body TEXT);
                CREATE INDEX by_time ON summaries(stamp DESC,id);
                CREATE INDEX by_name ON summaries(name,stamp DESC,id);",
            )?;
            tx.pragma_update(None, "user_version", SCHEMA)?;
            tx.pragma_update(None, "application_id", VALIDATOR)?;
            for row in rows {
                tx.execute(
                    "INSERT INTO summaries VALUES (?,?,?,?)",
                    params![
                        row["id"].as_str().unwrap(),
                        row["username"].as_str().unwrap(),
                        row["time"].as_u64().map(key),
                        row.to_string()
                    ],
                )?;
            }
            tx.commit()?;
        }
        if sources != fingerprint(dir)?.0 {
            return Err("source changed during import".into());
        }
        let seal = Sha256::digest(fs::read(file.path())?).into();
        file.as_file_mut().sync_all()?;
        file.persist(path)?;
        Ok(Self {
            seal,
            sources,
            skipped,
        })
    }

    fn query(&self, dir: &Path, path: &Path, filtered: bool) -> Result<Page> {
        if !fs::symlink_metadata(path)?.is_file()
            || self.seal != <[u8; 32]>::from(Sha256::digest(fs::read(path)?))
            || fingerprint(dir)?.0 != self.sources
        {
            return Err("invalidated".into());
        }
        let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        let mut stmt = db.prepare(if filtered {
            "SELECT body FROM summaries WHERE name=? ORDER BY stamp DESC,id LIMIT 10"
        } else {
            "SELECT body FROM summaries ORDER BY stamp DESC,id"
        })?;
        let mut rows = if filtered {
            stmt.query([NAME])?
        } else {
            stmt.query([])?
        };
        let mut page = Vec::new();
        while let Some(row) = rows.next()? {
            page.push(serde_json::from_str(&row.get::<_, String>(0)?)?)
        }
        Ok((page, self.skipped))
    }

    #[cfg(test)]
    fn read(&self, dir: &Path, path: &Path, filtered: bool) -> Result<Page> {
        self.query(dir, path, filtered)
            .or_else(|_| json_page(dir, filtered))
    }
}

fn fixture(dir: &Path, files: usize, rows: usize) -> Result<()> {
    let outcomes: Vec<_> = (0..rows)
        .map(|n| {
            json!({"site":format!("Fixture{n}"),
        "url":"https://example.invalid/","kind":"found","elapsed_ms":1,"evidence":[]})
        })
        .collect();
    let mut record = json!({"schema_version":5,"site_count":rows,"elapsed_ms":1,
        "summary":{"found":0,"not_found":0,"uncertain":0},"outcomes":outcomes});
    for i in 0..files {
        record["scan_id"] = json!(format!("{i:06}"));
        record["username"] = json!(format!("fixture{}", i % 4));
        record["created_at_ms"] = json!(i / 8);
        fs::write(
            dir.join(format!("{i:06}.json")),
            serde_json::to_vec(&record)?,
        )?;
    }
    Ok(())
}

fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let files: usize = args.next().unwrap().parse()?;
    let rows: usize = args.next().unwrap().parse()?;
    let variant = args.next().unwrap();
    let operation = args.next().unwrap();
    let samples: usize = args.next().unwrap().parse()?;
    let dir = TempDir::new()?;
    let dir = dir.path();
    fixture(dir, files, rows)?;
    let path = dir.join("index.sqlite");
    let indexed = variant == "sqlite";
    let filtered = operation == "filter";
    let reference = json_page(dir, filtered)?;
    assert_eq!(reference.1, 0);
    assert_eq!(
        reference.0.len(),
        if filtered {
            files.div_ceil(4).min(10)
        } else {
            files
        }
    );
    let bytes = fingerprint(dir)?.1;
    let start = Instant::now();
    let index = if indexed {
        Some(Index::build(dir, &path)?)
    } else {
        None
    };
    let import = start.elapsed().as_micros();
    let size = fs::metadata(&path).map_or(0, |m| m.len());
    let mut times = Vec::new();
    for n in 0..samples + 3 {
        let start = Instant::now();
        let page = match (&index, operation.as_str()) {
            (_, "get") => {
                let scan = read_scan(dir, "000000")?;
                assert_eq!(scan.outcomes.len(), rows);
                None
            }
            (Some(idx), _) => Some(idx.query(dir, &path, filtered)?),
            (None, _) => Some(json_page(dir, filtered)?),
        };
        let elapsed = start.elapsed().as_micros();
        if let Some(page) = page {
            assert_eq!(page, reference);
        }
        if n == 0 {
            print!("{import},{size},{bytes},{elapsed},");
        }
        if n >= 3 {
            times.push(elapsed);
        }
    }
    times.sort_unstable();
    println!(
        "{},{}",
        times[samples / 2],
        times[(samples * 95).div_ceil(100) - 1]
    );
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parity_recovery_and_rollback() -> Result<()> {
        let root = TempDir::new()?;
        let dir = root.path();
        fixture(dir, 50, 1)?;
        let path = dir.join("index.sqlite");
        let first = dir.join("000000.json");
        fs::write(dir.join("bad.json"), "{")?;
        fs::copy(&first, dir.join("duplicate.json"))?;
        #[cfg(unix)]
        std::os::unix::fs::symlink(&first, dir.join("symlink.json"))?;
        let legacy = dir.join("old.json");
        fs::write(
            &legacy,
            br#"{"id":"old","username":"fixture0","outcomes":[]}"#,
        )?;
        fs::write(dir.join("overflow.json"),br#"{"id":"overflow","username":"fixture0","created_at_ms":18446744073709551615,"outcomes":[]}"#)?;
        assert!(key(u64::MAX) > key(i64::MAX as u64));
        let protected = fingerprint(dir)?;
        let index = Index::build(dir, &path)?;
        let original_db = fs::read(&path)?;
        assert_eq!(index.skipped, 3 + usize::from(cfg!(unix)));
        for filter in [false, true] {
            let page = index.query(dir, &path, filter)?;
            assert_eq!(page, json_page(dir, filter)?);
            assert_eq!(page.0[0]["mismatch"], true);
            if filter {
                assert_eq!(page.0.len(), 10)
            } else {
                assert_eq!(page.0.last().unwrap()["id"], "old");
            }
        }
        assert_eq!(fs::read(&path)?, original_db);
        assert_eq!(protected, fingerprint(dir)?);
        assert_eq!(fs::read_dir(dir)?.count(), 50 + index.skipped + 2);
        // Simulate interruption before publication. A stale temporary
        // file must never participate in a read.
        let partial = tempfile::NamedTempFile::new_in(dir)?;
        fs::write(partial.path(), "partial")?;
        index.query(dir, &path, true)?;
        drop(partial);
        // Corrupt the published index. Read-only fallback must leave it alone.
        fs::write(&path, "corrupt")?;
        assert!(index.query(dir, &path, false).is_err());
        assert_eq!(index.read(dir, &path, false)?, json_page(dir, false)?);
        assert_eq!(fs::read(&path)?, b"corrupt");
        let index = Index::build(dir, &path)?;
        let old_time = fs::metadata(&first)?.modified()?;
        let prev = fs::read_to_string(&first)?;
        let replacement = prev.replace("fixture0", "fixture9");
        assert_ne!(prev, replacement);
        assert_eq!(prev.len(), replacement.len());
        let edit = tempfile::NamedTempFile::new_in(dir)?;
        fs::write(edit.path(), replacement)?;
        edit.as_file().set_modified(old_time)?;
        edit.persist(&first)?;
        assert_eq!(fs::metadata(&first)?.modified()?, old_time);
        assert!(index.query(dir, &path, false).is_err());
        assert_eq!(index.read(dir, &path, false)?, json_page(dir, false)?);
        let index = Index::build(dir, &path)?;
        fs::remove_file(&first)?;
        assert!(index.query(dir, &path, false).is_err());
        let index = Index::build(dir, &path)?;
        let current = index.query(dir, &path, false)?;
        let before = fingerprint(dir)?;
        fs::remove_file(&path)?;
        assert_eq!(index.read(dir, &path, false)?, current);
        assert_eq!(before, fingerprint(dir)?);
        assert_eq!(fs::read_dir(dir)?.count(), 49 + index.skipped + 1);
        Ok(())
    }
}
