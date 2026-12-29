//! Cross-run result cache.
//!
//! Re-running a scan minutes apart should not re-hit every site. The cache
//! persists `Found` / `NotFound` verdicts keyed by `(site name, username)`
//! and guarded by two checks.
//!
//! - a **TTL**: entries older than the configured age are ignored (and
//!   pruned on load), and
//! - a **context signature** over the resolved definition, bundled identity,
//!   username, scoring model and interpretation version. Only eligible public
//!   observations are reusable. Sessions and private request data bypass caching.
//!
//! Library callers should isolate each client policy in its own cache file.
//! The cache cannot inspect client configuration. Use it only for anonymous
//! scans with the same transport and interpretation settings. This digest
//! detects changes and cannot authenticate an untrusted cache file.
//!
//! Version 1 had insufficient context. It remains visible to inventory but
//! reads as empty until the first fresh write replaces it with version 2.
//!
//! `Uncertain` outcomes are intentionally never cached — they're transient
//! (rate limits, network blips) and caching them would freeze a temporary
//! failure for the whole TTL window.
//!
//! Access pattern is bulk: [`Cache::load`] once at scan start, in-memory
//! [`Cache::get`] / [`Cache::put`] during the scan, [`Cache::save`] once at
//! the end. Saves and clears serialize on a stable sibling lock file.
//! A save commits only new puts against the latest snapshot. For a shared
//! key the last commit wins. Clear invalidates pending writes from older
//! handles. Readers see a complete snapshot until they reload.

use std::collections::{HashMap, HashSet};
use std::fmt::Write as _;
use std::fs::{self, File};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, PoisonError};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::check::{CheckOutcome, MatchKind};
use crate::error::Result;
use crate::integrity::{CheckedValue, parse_document};
use crate::site::Site;
use crate::username::Username;

const CACHE_VERSION: u32 = 2;

type Key = (String, String);

#[derive(Debug, Default)]
struct Pending {
    keys: HashSet<Key>,
    prune: bool,
}

/// In-memory cache backed by a JSON file.
#[derive(Debug)]
pub struct Cache {
    path: PathBuf,
    ttl: Duration,
    entries: HashMap<Key, Entry>,
    pending: Mutex<Pending>,
    generation: u64,
}

#[derive(Debug, Clone)]
struct Entry {
    signature: String,
    stored_at: u64,
    outcome: CheckOutcome,
}

#[derive(Serialize, Deserialize)]
struct StoredEntry<S = String> {
    site: String,
    username: String,
    signature: S,
    stored_at: u64,
    outcome: CheckOutcome,
}

#[derive(Serialize, Deserialize)]
struct CacheFile<T = StoredEntry> {
    version: u32,
    entries: Vec<T>,
}

fn fresh(stored_at: u64, now: u64, ttl: Duration) -> bool {
    // Zero future tolerance, including when the clock rolls back during a scan.
    now.checked_sub(stored_at)
        .is_some_and(|age| age <= ttl.as_secs())
}

fn cacheable(site: &str, outcome: &CheckOutcome) -> bool {
    !site.trim().is_empty()
        && site == outcome.site
        && outcome.kind != MatchKind::Uncertain
        && outcome.reason.is_none()
        && outcome.confidence.origin == crate::ObservationOrigin::Fresh
        && outcome.confidence.model_version == crate::ConfidenceScore::MODEL_VERSION
        && outcome
            .confidence
            .observation_id
            .as_deref()
            .is_some_and(|id| !id.trim().is_empty())
}

fn read_snapshot(path: &Path, ttl: Duration) -> Result<(HashMap<Key, Entry>, bool)> {
    let bytes = match fs::read(path) {
        Ok(bytes) => bytes,
        Err(err) if err.kind() == io::ErrorKind::NotFound => return Ok(Default::default()),
        Err(err) => return Err(err.into()),
    };
    // Decode each row separately so a single type error cannot hide its neighbors.
    let file: CacheFile<CheckedValue> = serde_json::from_slice(&bytes)?;
    if file.version == 1 {
        return Ok(Default::default());
    }
    if file.version != CACHE_VERSION {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "unsupported cache version").into());
    }
    let now = now_unix();
    let count = file.entries.len();
    let mut entries = HashMap::new();
    let mut duplicates = HashSet::new();
    for CheckedValue(row) in file.entries {
        let Some(row) = row else {
            continue;
        };
        let Ok(stored) = serde_json::from_value::<StoredEntry>(row) else {
            continue;
        };
        if !fresh(stored.stored_at, now, ttl)
            || !cacheable(&stored.site, &stored.outcome)
            || Username::new(&stored.username).is_err()
        {
            continue;
        }
        // Native snapshots have exactly one row per key. Quarantine even
        // identical repeats. A third row must never resurrect a conflict.
        let key = (stored.site, stored.username);
        if duplicates.contains(&key) {
            continue;
        }
        if entries.remove(&key).is_some() {
            duplicates.insert(key);
            continue;
        }
        entries.insert(
            key,
            Entry {
                signature: stored.signature,
                stored_at: stored.stored_at,
                outcome: stored.outcome,
            },
        );
    }
    let prune = entries.len() != count;
    Ok((entries, prune))
}

fn parent_dir(path: &Path) -> &Path {
    path.parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."))
}

fn generation_path(path: &Path) -> PathBuf {
    let mut name = path.as_os_str().to_owned();
    name.push(".generation");
    PathBuf::from(name)
}

fn generation(path: &Path) -> io::Result<u64> {
    match File::open(generation_path(path)) {
        Ok(mut file) => {
            let mut bytes = [0; 8];
            io::Read::read_exact(&mut file, &mut bytes)?;
            Ok(u64::from_le_bytes(bytes))
        }
        Err(err) if err.kind() == io::ErrorKind::NotFound => Ok(0),
        Err(err) => Err(err),
    }
}

fn lock_cache(path: &Path) -> io::Result<File> {
    // Never unlink the lock. Replacing it would let concurrent writers lock different files.
    let mut name = path.as_os_str().to_owned();
    name.push(".lock");
    let file = File::options()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(name)?;
    fs4::FileExt::lock(&file)?;
    Ok(file)
}

fn replace_cache(path: &Path, write: impl FnOnce(&mut File) -> Result<()>) -> Result<()> {
    let mut tmp = tempfile::NamedTempFile::new_in(parent_dir(path))?;
    write(tmp.as_file_mut())?;
    tmp.as_file().sync_all()?;
    tmp.persist(path).map_err(|err| err.error)?;
    Ok(())
}

impl Cache {
    /// Validate an inventory candidate without opening a cache or scheduling writes.
    #[must_use]
    pub fn is_snapshot(bytes: &[u8]) -> bool {
        let Ok(value) = parse_document(bytes) else {
            return false;
        };
        let mut seen = HashSet::new();
        if value.get("version").and_then(serde_json::Value::as_u64) == Some(1) {
            return serde_json::from_value::<CacheFile<StoredEntry<u64>>>(value).is_ok_and(
                |file| {
                    file.entries.into_iter().all(|entry| {
                        !entry.site.trim().is_empty()
                            && entry.site == entry.outcome.site
                            && entry.outcome.kind != MatchKind::Uncertain
                            && Username::new(&entry.username).is_ok()
                            && seen.insert((entry.site, entry.username))
                    })
                },
            );
        }
        serde_json::from_value::<CacheFile>(value).is_ok_and(|file| {
            file.version == CACHE_VERSION
                && file.entries.into_iter().all(|entry| {
                    cacheable(&entry.site, &entry.outcome)
                        && Username::new(&entry.username).is_ok()
                        && seen.insert((entry.site, entry.username))
                })
        })
    }

    /// Load a cache from `path`, dropping entries older than `ttl`.
    ///
    /// Infallible: a missing, unreadable, or corrupt file yields an empty
    /// cache (a warning is logged). The cache should never be the reason a
    /// scan fails.
    pub fn load(path: PathBuf, ttl: Duration) -> Self {
        // Read the generation first. A racing clear removes the JSON before
        // publishing a new generation, so a pre-clear snapshot cannot acquire it.
        let generation = generation(&path).unwrap_or_else(|err| {
            tracing::warn!(error = %err, "cache generation unavailable");
            0
        });
        let (entries, prune) = read_snapshot(&path, ttl).unwrap_or_else(|err| {
            tracing::warn!(error = %err, path = %path.display(), "cache read failed; starting empty");
            Default::default()
        });
        Self {
            path,
            ttl,
            entries,
            generation,
            pending: Mutex::new(Pending {
                prune,
                ..Pending::default()
            }),
        }
    }

    /// Look up a cached outcome for `site` + `username`.
    ///
    /// Returns `None` on a miss, a TTL expiry, or a site-signature mismatch
    /// (the site definition changed since the entry was stored).
    pub fn get(&self, site: &Site, username: &Username) -> Option<CheckOutcome> {
        let key = (site.name.clone(), username.as_str().to_owned());
        let entry = self.entries.get(&key)?;
        if entry.signature != signature(site, username, &entry.outcome)? {
            return None;
        }
        if !fresh(entry.stored_at, now_unix(), self.ttl) {
            return None;
        }
        let mut outcome = entry.outcome.clone();
        outcome.refresh_confidence_for(username.as_str());
        outcome.confidence.origin = crate::ObservationOrigin::Reused;
        Some(outcome)
    }

    /// Keep fresh, eligible conclusions with a matching site, URL and rule.
    /// Use the exact site and username supplied to the original check.
    /// Reused observations cannot extend their own lifetime.
    pub fn put(&mut self, site: &Site, username: &Username, outcome: CheckOutcome) {
        let Some(signature) = signature(site, username, &outcome) else {
            return;
        };
        let key = (site.name.clone(), username.as_str().to_owned());
        self.pending
            .get_mut()
            .unwrap_or_else(PoisonError::into_inner)
            .keys
            .insert(key.clone());
        self.entries.insert(
            key,
            Entry {
                signature,
                stored_at: now_unix(),
                outcome,
            },
        );
    }

    /// Persist the cache to disk if anything changed since load. Writes
    /// atomically (temp file + rename) and creates parent directories.
    /// If the latest snapshot cannot be read or has an unsupported version,
    /// preserve it and return an error. Pending puts remain available to retry.
    /// A clear since load invalidates the entire handle. Reload before writing.
    pub fn save(&self) -> Result<()> {
        let mut pending = self.pending.lock().unwrap_or_else(PoisonError::into_inner);
        if pending.keys.is_empty() && !pending.prune {
            return Ok(());
        }
        fs::create_dir_all(parent_dir(&self.path))?;
        let _lock = lock_cache(&self.path)?;
        if generation(&self.path)? != self.generation {
            return Err(io::Error::other("cache cleared since load; reload before saving").into());
        }
        let (mut latest, mut changed) = read_snapshot(&self.path, self.ttl)?;
        let now = now_unix();
        for key in &pending.keys {
            let entry = &self.entries[key];
            if fresh(entry.stored_at, now, self.ttl) {
                latest.insert(key.clone(), entry.clone());
                changed = true;
            }
        }
        if changed {
            let mut entries: Vec<StoredEntry> = latest
                .into_iter()
                .map(|((site, username), entry)| StoredEntry {
                    site,
                    username,
                    signature: entry.signature,
                    stored_at: entry.stored_at,
                    outcome: entry.outcome,
                })
                .collect();
            entries.sort_by(|a, b| {
                a.site
                    .cmp(&b.site)
                    .then_with(|| a.username.cmp(&b.username))
            });
            let file = CacheFile {
                version: CACHE_VERSION,
                entries,
            };
            replace_cache(&self.path, |tmp| {
                let mut writer = io::BufWriter::new(tmp);
                serde_json::to_writer_pretty(&mut writer, &file)?;
                io::Write::flush(&mut writer)?;
                Ok(())
            })?;
        }
        *pending = Pending::default();
        drop(pending);
        Ok(())
    }

    /// Number of live entries.
    pub fn len(&self) -> usize {
        self.entries.len()
    }

    /// True if the cache has no entries.
    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// Delete the cache file at `path`. A missing file is not an error.
    pub fn clear(path: &Path) -> Result<()> {
        fs::create_dir_all(parent_dir(path))?;
        let _lock = lock_cache(path)?;
        let next = generation(path)?.wrapping_add(1);
        match fs::remove_file(path) {
            Ok(()) => (),
            Err(err) if err.kind() == io::ErrorKind::NotFound => (),
            Err(err) => return Err(err.into()),
        }
        replace_cache(&generation_path(path), |tmp| {
            io::Write::write_all(tmp, &next.to_le_bytes())?;
            Ok(())
        })
    }

    /// Default cache file location: `$XDG_CACHE_HOME/adler/cache.json`,
    /// falling back to `$HOME/.cache/adler/cache.json`, then a relative
    /// path if neither env var is set.
    pub fn default_path() -> PathBuf {
        if let Some(xdg) = std::env::var_os("XDG_CACHE_HOME") {
            return PathBuf::from(xdg).join("adler").join("cache.json");
        }
        if let Some(home) = std::env::var_os("HOME") {
            return PathBuf::from(home)
                .join(".cache")
                .join("adler")
                .join("cache.json");
        }
        PathBuf::from("adler-cache.json")
    }
}

/// Bind the observation to its exact key, rule and interpretation. Hash only
/// public contexts. A custom site has no bundled identity, but does have a
/// resolved definition. A modified bundled site loses eligibility entirely.
fn signature(site: &Site, username: &Username, outcome: &CheckOutcome) -> Option<String> {
    if site.disabled
        || site.eligibility_error(username).is_some()
        || site.access.session.is_some()
        || !site.access.geo.is_empty()
        || site.access.ip_type.is_some()
        || !site.request_headers.is_empty()
        || site.request_body.is_some()
        || !cacheable(&site.name, outcome)
        || outcome.url != site.url_for(username)
    {
        return None;
    }
    let url = url::Url::parse(&outcome.url).ok()?;
    if !url.username().is_empty()
        || url.password().is_some()
        || outcome.profile_evidence.iter().any(|fact| {
            fact.source
                .access_path
                .as_ref()
                .is_some_and(|path| path.authenticated)
        })
    {
        return None;
    }
    let source = site.rule_provenance();
    if source != outcome.provenance.as_ref() || site.bundled.is_some() != source.is_some() {
        return None;
    }
    let context = serde_json::to_vec(&(
        CACHE_VERSION,
        env!("CARGO_PKG_VERSION"),
        cfg!(feature = "impersonate"),
        crate::ConfidenceScore::MODEL_VERSION,
        site.definition_digest()?,
        source,
        username.as_str(),
        outcome,
    ))
    .ok()?;
    let mut digest = String::with_capacity(64);
    for byte in Sha256::digest(context) {
        write!(&mut digest, "{byte:02x}").ok()?;
    }
    Some(digest)
}

fn now_unix() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_secs())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::site::{Signal, UrlTemplate};

    fn site(name: &str) -> Site {
        Site {
            bundled: None,
            name: name.into(),
            url: UrlTemplate::new("https://example.com/{username}").unwrap(),
            signals: vec![Signal::StatusFound { codes: vec![200] }],
            known_present: None,
            known_absent: None,
            extract: Vec::new(),
            tags: Vec::new(),
            request_headers: std::collections::BTreeMap::new(),
            regex_check: None,
            engine: None,
            strip_bad_char: None,
            request_method: crate::site::HttpMethod::Get,
            request_body: None,
            protection: Vec::new(),
            disabled: false,
            disabled_reason: None,
            source: None,
            popularity: None,
            access: crate::AccessPolicy::default(),
        }
    }

    fn outcome(kind: MatchKind) -> CheckOutcome {
        outcome_for(kind, "alice")
    }

    fn outcome_for(kind: MatchKind, name: &str) -> CheckOutcome {
        CheckOutcome {
            provenance: None,
            site: "Example".into(),
            url: format!("https://example.com/{name}"),
            kind,
            reason: None,
            elapsed_ms: 5,
            enrichment: std::collections::BTreeMap::new(),
            evidence: Vec::new(),
            profile_evidence: Vec::new(),
            confidence: crate::ConfidenceScore {
                origin: crate::ObservationOrigin::Fresh,
                observation_id: Some("opaque".into()),
                model_version: crate::ConfidenceScore::MODEL_VERSION,
                ..crate::ConfidenceScore::default()
            },
            transport: None,
            escalations: 0,
        }
    }

    fn empty_cache(ttl: Duration) -> Cache {
        Cache {
            path: PathBuf::new(),
            ttl,
            entries: HashMap::new(),
            pending: Mutex::default(),
            generation: 0,
        }
    }

    #[test]
    fn put_then_get_round_trips() {
        let mut cache = empty_cache(Duration::from_secs(3600));
        let s = site("Example");
        let user = Username::new("alice").unwrap();
        cache.put(&s, &user, outcome(MatchKind::Found));
        let got = cache.get(&s, &user).unwrap();
        assert_eq!(got.kind, MatchKind::Found);
    }

    #[test]
    fn uncertain_is_not_cached() {
        let mut cache = empty_cache(Duration::from_secs(3600));
        let s = site("Example");
        let user = Username::new("alice").unwrap();
        cache.put(&s, &user, outcome(MatchKind::Uncertain));
        assert!(cache.get(&s, &user).is_none());
        assert!(cache.is_empty());
    }

    #[test]
    fn get_misses_on_different_username() {
        let mut cache = empty_cache(Duration::from_secs(3600));
        let s = site("Example");
        cache.put(
            &s,
            &Username::new("alice").unwrap(),
            outcome(MatchKind::Found),
        );
        assert!(cache.get(&s, &Username::new("bob").unwrap()).is_none());
    }

    #[test]
    fn get_misses_when_signature_changes() {
        let mut cache = empty_cache(Duration::from_secs(3600));
        let s = site("Example");
        let user = Username::new("alice").unwrap();
        cache.put(&s, &user, outcome(MatchKind::Found));

        // Same name, different signals → different signature → miss.
        let mut changed = site("Example");
        changed.signals = vec![Signal::StatusNotFound { codes: vec![404] }];
        assert!(cache.get(&changed, &user).is_none());
    }

    #[test]
    fn get_misses_on_expired_entry() {
        let mut cache = empty_cache(Duration::from_secs(0));
        let s = site("Example");
        let user = Username::new("alice").unwrap();
        // stored_at = now, ttl = 0 → already expired (now - stored_at > 0 is
        // false at the same second, so force an old timestamp).
        cache.entries.insert(
            ("Example".into(), "alice".into()),
            Entry {
                signature: signature(&s, &user, &outcome(MatchKind::Found)).unwrap(),
                stored_at: now_unix().saturating_sub(10),
                outcome: outcome(MatchKind::Found),
            },
        );
        assert!(cache.get(&s, &user).is_none());
    }

    #[test]
    fn save_and_load_round_trip() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        let s = site("Example");
        let user = Username::new("alice").unwrap();
        {
            let mut cache = Cache::load(path.clone(), Duration::from_secs(3600));
            let mut row = outcome(MatchKind::Found);
            row.confidence.origin = crate::ObservationOrigin::Fresh;
            row.confidence.observation_id = Some("opaque".into());
            cache.put(&s, &user, row);
            cache.save().unwrap();
        }
        let reloaded = Cache::load(path, Duration::from_secs(3600));
        let got = reloaded.get(&s, &user).unwrap();
        assert_eq!(got.confidence.origin, crate::ObservationOrigin::Reused);
        assert_eq!(got.confidence.observation_id.as_deref(), Some("opaque"));
        assert_eq!(got.kind, MatchKind::Found);
    }

    #[test]
    fn load_drops_expired_entries() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        // Write a cache file by hand with a stored_at two hours in the past.
        let file = CacheFile {
            version: CACHE_VERSION,
            entries: vec![StoredEntry {
                site: "Example".into(),
                username: "alice".into(),
                signature: String::from("expired"),
                stored_at: now_unix().saturating_sub(7200),
                outcome: outcome(MatchKind::Found),
            }],
        };
        std::fs::write(&path, serde_json::to_string(&file).unwrap()).unwrap();
        // TTL of 1 hour → the 2-hour-old entry is pruned.
        let reloaded = Cache::load(path, Duration::from_secs(3600));
        assert!(reloaded.is_empty());
    }

    #[test]
    fn corrupt_file_yields_empty_cache() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        std::fs::write(&path, b"this is not json {{{").unwrap();
        let cache = Cache::load(path, Duration::from_secs(3600));
        assert!(cache.is_empty());
    }

    #[test]
    fn clear_removes_file_and_tolerates_missing() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        std::fs::write(&path, b"{}").unwrap();
        Cache::clear(&path).unwrap();
        assert!(!path.exists());
        // Second clear on a missing file is fine.
        Cache::clear(&path).unwrap();
    }

    #[test]
    fn merges_independent_writers_and_never_replays_saved_entries_after_clear() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        let load = || Cache::load(path.clone(), Duration::from_secs(300));
        let (mut a, mut b) = (load(), load());
        let (alice, bob) = (
            Username::new("alice").unwrap(),
            Username::new("bob").unwrap(),
        );
        let s = site("Example");
        a.put(&s, &alice, outcome(MatchKind::Found));
        b.put(&s, &bob, outcome_for(MatchKind::NotFound, "bob"));
        a.save().unwrap();
        b.save().unwrap();
        let mut stale = load();
        assert_eq!(stale.len(), 2);
        stale.put(&s, &bob, outcome_for(MatchKind::NotFound, "bob"));

        Cache::clear(&path).unwrap();
        a.save().unwrap();
        b.save().unwrap();
        assert!(!path.exists());
        assert!(stale.save().is_err());
        assert!(!path.exists());
        let mut new = load();
        new.put(&s, &bob, outcome_for(MatchKind::Found, "bob"));
        new.save().unwrap();
        stale.put(&s, &alice, outcome(MatchKind::Found));
        assert!(stale.save().is_err());
        let current = load();
        assert_eq!(current.len(), 1);
        assert!(current.get(&s, &alice).is_none());
        assert_eq!(current.get(&s, &bob).unwrap().kind, MatchKind::Found);
    }

    fn stored_row(username: &str, kind: MatchKind) -> String {
        let outcome = outcome_for(kind, username);
        let signature = signature(
            &site("Example"),
            &Username::new(username).unwrap(),
            &outcome,
        )
        .unwrap();
        serde_json::to_string(&StoredEntry {
            site: outcome.site.clone(),
            username: username.to_owned(),
            signature,
            stored_at: now_unix(),
            outcome,
        })
        .unwrap()
    }

    #[test]
    fn duplicate_keys_cannot_win_by_order_or_reappear_on_reload() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        let positive = stored_row("alice", MatchKind::Found);
        let negative = stored_row("alice", MatchKind::NotFound);
        let bob = stored_row("bob", MatchKind::Found);
        let repeated = positive.replace(
            r#""kind":"found""#,
            r#""kind":"not_found","k\u0069nd":"found""#,
        );
        assert_ne!(repeated, positive);
        let s = site("Example");
        let alice = Username::new("alice").unwrap();
        let other = Username::new("bob").unwrap();
        for rows in [
            vec![&positive, &negative],
            vec![&negative, &positive],
            vec![&positive, &negative, &positive],
            vec![&positive, &positive],
            vec![&repeated],
        ] {
            let entries = rows
                .into_iter()
                .map(String::as_str)
                .collect::<Vec<_>>()
                .join(",");
            let raw = format!(r#"{{"version":2,"entries":[{entries},{bob}]}}"#);
            assert!(!Cache::is_snapshot(raw.as_bytes()));
            fs::write(&path, raw).unwrap();
            for _ in 0..2 {
                let loaded = Cache::load(path.clone(), Duration::from_secs(600));
                assert!(loaded.get(&s, &alice).is_none());
                assert_eq!(loaded.get(&s, &other).unwrap().kind, MatchKind::Found);
                assert_eq!(loaded.len(), 1);
                loaded.save().unwrap();
            }
            assert!(Cache::is_snapshot(&fs::read(&path).unwrap()));
        }
    }

    #[test]
    fn expired_rows_cannot_mask_a_fresh_neighbor() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        let mut stale: serde_json::Value =
            serde_json::from_str(&stored_row("alice", MatchKind::NotFound)).unwrap();
        stale["stored_at"] = 0.into();
        let fresh = stored_row("alice", MatchKind::Found);
        for entries in [format!("{stale},{fresh}"), format!("{fresh},{stale}")] {
            let raw = format!(r#"{{"version":2,"entries":[{entries}]}}"#);
            fs::write(&path, raw).unwrap();
            let cache = Cache::load(path.clone(), Duration::from_secs(600));
            assert_eq!(
                cache
                    .get(&site("Example"), &Username::new("alice").unwrap())
                    .unwrap()
                    .kind,
                MatchKind::Found
            );
        }
    }

    #[test]
    fn invalid_rows_are_pruned_individually_and_clock_rollback_is_a_miss() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        let ttl = Duration::from_secs(300);
        let mut cache = Cache::load(path.clone(), ttl);
        let s = site("Example");
        let alice = Username::new("alice").unwrap();
        cache.put(&site("Other"), &alice, outcome(MatchKind::Found));
        assert!(cache.is_empty());
        cache.put(&s, &alice, outcome(MatchKind::Found));
        cache.save().unwrap();
        let mut json: serde_json::Value =
            serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        let rows = json["entries"].as_array_mut().unwrap();
        for name in ["future", "wrong", "uncertain", "malformed", "bad name"] {
            let mut row = rows[0].clone();
            row["username"] = name.into();
            match name {
                "future" => row["stored_at"] = u64::MAX.into(),
                "wrong" => row["outcome"]["site"] = "Other".into(),
                "uncertain" => {
                    row["outcome"] = serde_json::to_value(outcome(MatchKind::Uncertain)).unwrap();
                }
                "malformed" => row["stored_at"] = "broken".into(),
                _ => {}
            }
            rows.push(row);
        }
        std::fs::write(&path, json.to_string()).unwrap();
        let mut loaded = Cache::load(path.clone(), ttl);
        assert_eq!(loaded.len(), 1);
        assert!(loaded.get(&s, &alice).is_some());
        loaded.save().unwrap();
        let file: CacheFile = serde_json::from_slice(&std::fs::read(&path).unwrap()).unwrap();
        assert_eq!(file.entries.len(), 1);
        loaded.entries.values_mut().next().unwrap().stored_at = u64::MAX;
        assert!(loaded.get(&s, &alice).is_none());
    }

    #[test]
    fn simultaneous_writers_preserve_disjoint_updates() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        let ttl = Duration::from_secs(300);
        let barrier = std::sync::Barrier::new(4);
        std::thread::scope(|scope| {
            for name in ["a", "b", "c", "d"] {
                let mut cache = Cache::load(path.clone(), ttl);
                let barrier = &barrier;
                scope.spawn(move || {
                    cache.put(
                        &site("Example"),
                        &Username::new(name).unwrap(),
                        outcome_for(MatchKind::Found, name),
                    );
                    barrier.wait();
                    cache.save().unwrap();
                });
            }
        });
        assert_eq!(Cache::load(path, ttl).len(), 4);
    }

    #[test]
    fn interrupted_write_keeps_snapshot_and_removes_partial_file() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        fs::write(&path, b"original").unwrap();
        let interrupted = replace_cache(&path, |tmp| {
            io::Write::write_all(tmp, b"partial")?;
            Err(io::Error::from(io::ErrorKind::Interrupted).into())
        });
        assert!(interrupted.is_err());
        assert_eq!(fs::read(&path).unwrap(), b"original");
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 1);
    }

    #[test]
    fn failed_merge_preserves_unknown_version_and_can_retry() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        let ttl = Duration::from_secs(300);
        let mut cache = Cache::load(path.clone(), ttl);
        cache.put(
            &site("Example"),
            &Username::new("alice").unwrap(),
            outcome(MatchKind::Found),
        );
        let newer = br#"{"version":999,"entries":[]}"#;
        fs::write(&path, newer).unwrap();
        assert!(cache.save().is_err());
        assert_eq!(fs::read(&path).unwrap(), newer);
        fs::remove_file(&path).unwrap();
        cache.save().unwrap();
        assert_eq!(Cache::load(path, ttl).len(), 1);
    }

    #[test]
    fn signature_is_deterministic() {
        let s = site("Example");
        let user = Username::new("alice").unwrap();
        let row = outcome(MatchKind::Found);
        assert_eq!(signature(&s, &user, &row), signature(&s, &user, &row));
    }

    #[test]
    fn bundled_source_is_required_even_with_identical_custom_definition() {
        let registry = crate::Registry::default_embedded().unwrap();
        let user = Username::new("alice").unwrap();
        let site = registry
            .sites()
            .iter()
            .find(|s| {
                !s.disabled
                    && s.eligibility_error(&user).is_none()
                    && s.access.session.is_none()
                    && s.request_headers.is_empty()
                    && s.request_body.is_none()
            })
            .unwrap();
        let mut row = outcome(MatchKind::Found);
        row.site.clone_from(&site.name);
        row.url = site.url_for(&user);
        let mut cache = empty_cache(Duration::from_secs(300));
        cache.put(site, &user, row.clone());
        assert!(cache.is_empty());
        row.provenance = site.rule_provenance().cloned();
        cache.put(site, &user, row.clone());
        let hit = cache.get(site, &user).unwrap();
        assert_eq!(hit.provenance, row.provenance);
        let imported: Site = serde_json::from_value(serde_json::to_value(site).unwrap()).unwrap();
        assert!(cache.get(&imported, &user).is_none());
        let entry = cache.entries.values_mut().next().unwrap();
        entry
            .outcome
            .provenance
            .as_mut()
            .unwrap()
            .rule_revision
            .push('0');
        assert!(cache.get(site, &user).is_none());
    }

    #[test]
    fn changed_inherited_policy_or_label_does_not_reuse() {
        let registry = |pattern: &str| {
            let data = serde_json::json!({
                "engines":{"E":{"regex_check":pattern,"signals":[{"kind":"status_found","codes":[200]}]}},
                "sites":[{"name":"Example","url":"https://example.com/{username}","engine":"E"}]
            });
            crate::Registry::from_json_str(&data.to_string())
                .unwrap()
                .sites()[0]
                .clone()
        };
        let original = registry("^alice$");
        let user = Username::new("alice").unwrap();
        let mut cache = empty_cache(Duration::from_secs(300));
        cache.put(&original, &user, outcome(MatchKind::Found));
        assert!(cache.get(&original, &user).is_some());
        for pattern in ["^bob$", "^a"] {
            assert!(cache.get(&registry(pattern), &user).is_none());
        }
        let mut renamed = original;
        renamed.name = "Renamed".into();
        assert!(cache.get(&renamed, &user).is_none());
    }

    #[test]
    fn context_required_and_private_or_invalid_results_rejected() {
        let mut cache = empty_cache(Duration::from_secs(300));
        let mut site = site("Example");
        let user = Username::new("alice").unwrap();
        for invalid in ["contradiction", "unknown", "legacy", "misbound", "missing"] {
            let mut row = outcome(MatchKind::Found);
            match invalid {
                "contradiction" => row.reason = Some(crate::UncertainReason::Deadline),
                "unknown" => row.confidence.model_version = 500,
                "legacy" => row.confidence.origin = crate::ObservationOrigin::Unknown,
                "misbound" => row.url = "https://example.com/other".into(),
                _ => row.confidence.observation_id = None,
            }
            cache.put(&site, &user, row);
        }
        site.request_headers
            .insert("Authorization".into(), "secret".into());
        cache.put(&site, &user, outcome(MatchKind::Found));
        site.request_headers.clear();
        site.access.session = Some("private".into());
        cache.put(&site, &user, outcome(MatchKind::Found));
        site.access.session = None;
        site.url = UrlTemplate::new("https://user:secret@example.invalid/{username}").unwrap();
        let mut row = outcome(MatchKind::Found);
        row.url = site.url_for(&user);
        cache.put(&site, &user, row);
        assert!(cache.is_empty());
    }

    #[test]
    fn old_cache_is_inventory_only_until_a_fresh_write() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("cache.json");
        let ttl = Duration::from_secs(300);
        let bytes = serde_json::to_vec(&CacheFile {
            version: 1,
            entries: vec![StoredEntry {
                site: "Example".into(),
                username: "alice".into(),
                signature: 42_u64,
                stored_at: now_unix(),
                outcome: outcome(MatchKind::Found),
            }],
        })
        .unwrap();
        fs::write(&path, &bytes).unwrap();
        assert!(Cache::is_snapshot(&bytes));
        let mut cache = Cache::load(path.clone(), ttl);
        assert!(cache.is_empty());
        cache.save().unwrap();
        assert_eq!(fs::read(&path).unwrap(), bytes);
        let site = site("Example");
        let user = Username::new("alice").unwrap();
        cache.put(&site, &user, outcome(MatchKind::NotFound));
        cache.save().unwrap();
        let json: serde_json::Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
        assert_eq!(json["version"], CACHE_VERSION);
        for context in [serde_json::Value::Null, "stale".into()] {
            let mut data = json.clone();
            data["entries"][0]["signature"] = context;
            fs::write(&path, data.to_string()).unwrap();
            assert!(Cache::load(path.clone(), ttl).get(&site, &user).is_none());
        }
    }
}
