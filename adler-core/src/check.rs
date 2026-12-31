//! Verdict types produced when a site is probed.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fmt;

use serde::{Deserialize, Serialize};

use crate::confidence::{ConfidenceScore, ConfidenceSignals};
use crate::profile::{EvidenceOrigin, ProfileEvidence, ProfileEvidenceKind};

/// Outcome of a single site probe.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MatchKind {
    /// The account exists on this site.
    Found,
    /// The account does not exist on this site.
    NotFound,
    /// The response was inconclusive (network error, unexpected status,
    /// ambiguous content). Reported separately so the user can review them
    /// rather than silently dropping signal.
    Uncertain,
}

impl MatchKind {
    /// True if the verdict represents a positive (existing) account.
    pub const fn is_found(self) -> bool {
        matches!(self, Self::Found)
    }
}

/// Why a probe was inconclusive.
///
/// `Uncertain` outcomes carry a typed reason rather than a free-form string,
/// so logic that reacts to specific cases (e.g. retry on a transient ban)
/// matches an enum variant instead of a fragile string. The [`fmt::Display`]
/// rendering is what the CLI prints; serialization is the externally-tagged
/// default (unit variants → a `snake_case` string, detail-carrying variants →
/// `{ "network": "…" }`).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum UncertainReason {
    /// The response yielded no conclusive signal.
    InconclusiveEvidence,
    /// Invalid local input prevented a check.
    InvalidInput,
    /// A private saved reason the reader cannot interpret. Do not print its payload.
    UnknownHistorical(serde_json::Value),
    /// HTTP 429, or 503 with a `Retry-After` header.
    RateLimited,
    /// A Cloudflare interstitial / "checking your browser" page.
    CloudflareChallenge,
    /// An AWS `CloudFront` edge block / challenge response.
    CloudfrontChallenge,
    /// A generic JavaScript/browser client challenge that is not tied to a
    /// known WAF vendor.
    ClientChallenge,
    /// A captcha gate.
    Captcha,
    /// The path is disallowed by the host's `robots.txt` (`--respect-robots`).
    RobotsDisallowed,
    /// The scan deadline elapsed before this site finished.
    Deadline,
    /// The scheduler lost a worker before it returned a verdict.
    SchedulerClosed,
    /// A transport/network error while issuing the request.
    Network(String),
    /// An error reading the response body.
    BodyRead(String),
    /// A `bot-protected` site needed the browser backend but the per-scan
    /// `--browser-budget` cap was already spent on earlier sites.
    BrowserBudget,
    /// The username doesn't satisfy the site's `regex_check`
    /// (e.g. too short, contains forbidden characters). Reported
    /// without issuing any HTTP request — saves both network and the
    /// false-positive class where the site 404s on illegal usernames
    /// in ways our signal can't tell apart from a missing account.
    UsernameNotAllowed,
    /// The declared input constraint cannot be enforced.
    UnsupportedConstraint,
    /// Sending an identifier over plaintext HTTP is prohibited.
    PlaintextBlocked,
    /// A saved verdict failed the outcome consistency checks.
    InvalidSavedOutcome,
    /// The browser backend itself failed (timeout, navigation error,
    /// session drop, …) for a `bot-protected` site.
    BrowserFailed(String),
    /// The site's [`AccessPolicy`](crate::AccessPolicy) requires an
    /// egress (country / IP type) that no configured proxy in the pool
    /// satisfies, so the probe was skipped rather than fetched from the
    /// wrong location. "Couldn't reach from the required geo" is not
    /// "account absent" — hence `Uncertain`, never `NotFound`.
    GeoUnavailable,
    /// The site's [`AccessPolicy`](crate::AccessPolicy) names a session
    /// (`access.session`) that wasn't supplied, so the probe was skipped
    /// rather than sent unauthenticated into a login wall — which reads
    /// the same for an existing and a missing account.
    SessionRequired,
    /// Free-form reason from older readers or external callers.
    Other(String),
}

impl UncertainReason {
    /// Stable, detail-free serde tag for tabular exports and integrations.
    #[must_use]
    pub const fn code(&self) -> &'static str {
        match self {
            Self::InconclusiveEvidence => "inconclusive_evidence",
            Self::InvalidInput => "invalid_input",
            Self::UnknownHistorical(_) => "unknown_historical",
            Self::RateLimited => "rate_limited",
            Self::CloudflareChallenge => "cloudflare_challenge",
            Self::CloudfrontChallenge => "cloudfront_challenge",
            Self::ClientChallenge => "client_challenge",
            Self::Captcha => "captcha",
            Self::RobotsDisallowed => "robots_disallowed",
            Self::Deadline => "deadline",
            Self::SchedulerClosed => "scheduler_closed",
            Self::Network(_) => "network",
            Self::BodyRead(_) => "body_read",
            Self::BrowserBudget => "browser_budget",
            Self::UsernameNotAllowed => "username_not_allowed",
            Self::UnsupportedConstraint => "unsupported_constraint",
            Self::PlaintextBlocked => "plaintext_blocked",
            Self::InvalidSavedOutcome => "invalid_saved_outcome",
            Self::BrowserFailed(_) => "browser_failed",
            Self::GeoUnavailable => "geo_unavailable",
            Self::SessionRequired => "session_required",
            Self::Other(_) => "other",
        }
    }

    /// Coarse machine category. An omitted site has no outcome or reason.
    /// User cancellation is execution state, distinct from a lost worker.
    #[must_use]
    pub const fn category(&self) -> &'static str {
        match self {
            Self::InconclusiveEvidence => "inconclusive_evidence",
            Self::InvalidInput | Self::UsernameNotAllowed | Self::UnsupportedConstraint => {
                "ineligible_input"
            }
            Self::Deadline => "deadline",
            Self::SchedulerClosed => "interrupted",
            Self::Network(_)
            | Self::BodyRead(_)
            | Self::BrowserFailed(_)
            | Self::BrowserBudget
            | Self::GeoUnavailable
            | Self::SessionRequired => "dependency_unavailable",
            Self::RateLimited
            | Self::CloudflareChallenge
            | Self::CloudfrontChallenge
            | Self::ClientChallenge
            | Self::Captcha
            | Self::RobotsDisallowed
            | Self::PlaintextBlocked => "access_restricted",
            Self::InvalidSavedOutcome => "invalid_saved_outcome",
            Self::UnknownHistorical(_) | Self::Other(_) => "unknown",
        }
    }
}

impl fmt::Display for UncertainReason {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InconclusiveEvidence => f.write_str("no conclusive evidence"),
            Self::UnknownHistorical(_) => f.write_str("unknown historical reason"),
            Self::InvalidInput => f.write_str("invalid input"),
            Self::Deadline => f.write_str("deadline reached"),
            Self::SchedulerClosed => f.write_str("scheduler closed"),
            Self::Network(detail) => write!(f, "request: {detail}"),
            Self::BodyRead(detail) => write!(f, "body read: {detail}"),
            Self::BrowserBudget => f.write_str("browser_budget_exceeded"),
            Self::BrowserFailed(detail) => write!(f, "browser: {detail}"),
            Self::Other(detail) => f.write_str(detail),
            _ => f.write_str(self.code()),
        }
    }
}

/// Result of probing a single site for a username.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CheckOutcome {
    /// Bundled rule that produced this result. Absent for custom and legacy inputs.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub provenance: Option<crate::provenance::RuleProvenance>,
    /// Site name (matches `Site::name`).
    pub site: String,
    /// Concrete URL that was requested.
    pub url: String,
    /// Verdict produced by the site's detection strategy.
    pub kind: MatchKind,
    /// Why the outcome is `Uncertain`, if it is. `None` for `Found` /
    /// `NotFound`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reason: Option<UncertainReason>,
    /// Wall-clock duration of the probe.
    pub elapsed_ms: u64,
    /// Fields extracted from a `Found` profile when `--enrich` is active
    /// (e.g. `name`, `bio`, `avatar`). Empty unless enrichment ran and the
    /// site has extractor rules. Ordered by field name.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub enrichment: BTreeMap<String, String>,
    /// Human-readable descriptions of the signals that produced the verdict —
    /// e.g. `"HTTP 404 (status_not_found)"`. Empty for `Uncertain` (no signal
    /// fired). Surfaced by `--explain`; always present in JSON output.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub evidence: Vec<String>,
    /// Normalized profile facts collected from extraction/enrichment. This is
    /// distinct from the legacy `evidence` field above: `evidence` explains
    /// the detection signal, while `profile_evidence` is structured product
    /// data for confidence scoring, identity clustering, timelines, and
    /// reports.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub profile_evidence: Vec<ProfileEvidence>,
    /// Explainable confidence in this per-site verdict.
    #[serde(default)]
    pub confidence: ConfidenceScore,
    /// Which transport produced this outcome (HTTP / impersonate / browser).
    /// `None` only on outcomes from older persisted scans saved before this
    /// field existed; live scans always populate it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub transport: Option<crate::escalation::TransportTier>,
    /// Number of *automatic* escalations to a heavier transport beyond the
    /// site's primary route — usually 0, at most 1 today (HTTP / impersonate
    /// → browser on `Uncertain(CloudflareChallenge | RateLimited)`).
    /// Stamped so the doctor can spot sites where the primary route
    /// systematically fails and the registry should pre-tag them.
    #[serde(default, skip_serializing_if = "is_zero_u8")]
    pub escalations: u8,
}

/// Distinct attributable facts and legacy enrichment without collection metadata.
#[derive(Debug, Clone, Eq)]
pub struct ProfileContent {
    // Original field names describe edits, but aliases do not change content.
    facts: HashMap<(ProfileEvidenceKind, Option<String>, String), String>,
    enrichment: BTreeMap<String, String>,
}

impl PartialEq for ProfileContent {
    fn eq(&self, other: &Self) -> bool {
        self.enrichment == other.enrichment
            && self.facts.len() == other.facts.len()
            && self.facts.keys().all(|key| other.facts.contains_key(key))
    }
}

impl ProfileContent {
    /// Number of distinct usable structured facts.
    #[must_use]
    pub fn fact_count(&self) -> usize {
        self.facts.len()
    }

    /// Labels of fields added, edited or removed between observations.
    #[must_use]
    pub fn changed_fields(&self, other: &Self) -> Vec<String> {
        let mut fields = BTreeSet::new();
        for (before, after) in [(self, other), (other, self)] {
            for (key, value) in &before.enrichment {
                if after.enrichment.get(key) != Some(value) {
                    fields.insert(key.clone());
                }
            }
            for (key, label) in &before.facts {
                if !after.facts.contains_key(key) {
                    fields.insert(label.clone());
                }
            }
        }
        fields.into_iter().collect()
    }
}

impl CheckOutcome {
    /// Recompute confidence after callers attach signal or profile evidence.
    pub fn refresh_confidence(&mut self) {
        self.refresh_confidence_with_history(0);
    }

    /// Recompute confidence with a derived historical-consistency overlay.
    ///
    /// Live scan paths should call [`Self::refresh_confidence`] so outcomes
    /// remain stateless. Persisted/history views can call this method after
    /// computing a non-persisted history count.
    pub fn refresh_confidence_with_history(&mut self, historical_consistency_count: usize) {
        self.refresh_confidence_for_with_history("", historical_consistency_count);
    }

    /// Project points with the username supplied by the originating scan.
    pub fn refresh_confidence_for(&mut self, username: &str) {
        self.refresh_confidence_for_with_history(username, 0);
    }

    /// Retain the first display form of each compatible fact. Raw observations
    /// remain available on the outcome for audit, including rejected evidence.
    pub(crate) fn usable_evidence<'a>(
        &'a self,
        username: &'a str,
    ) -> impl Iterator<Item = &'a ProfileEvidence> {
        let mut seen = HashSet::new();
        self.profile_evidence.iter().filter(move |item| {
            self.kind == MatchKind::Found
                && self.reason.is_none()
                && !self.site.trim().is_empty()
                && !self.url.trim().is_empty()
                && item.source.site == self.site
                && item.source.url == self.url
                && !item.value.trim().is_empty()
                && (item.kind != ProfileEvidenceKind::Username
                    || (item.source.origin == EvidenceOrigin::Signal && item.value == username))
                && seen.insert(fact_key(item))
        })
    }

    /// Content identity for history and diffs, independent of collection metadata.
    #[must_use]
    pub(crate) fn profile_facts_for(
        &self,
        username: &str,
    ) -> HashSet<(ProfileEvidenceKind, Option<String>, String)> {
        self.usable_evidence(username).map(fact_key).collect()
    }

    /// Compare the content of two profiles independently of when or how they were collected.
    #[must_use]
    pub fn profile_content_for(&self, username: &str) -> ProfileContent {
        ProfileContent {
            facts: self
                .usable_evidence(username)
                .map(|item| {
                    let label = item
                        .field
                        .clone()
                        .unwrap_or_else(|| format!("{:?}", item.kind));
                    (fact_key(item), label)
                })
                .collect(),
            enrichment: self
                .enrichment
                .iter()
                .filter(|(_, value)| !value.trim().is_empty())
                .map(|(field, value)| {
                    (
                        field.trim().to_lowercase(),
                        value.split_whitespace().collect::<Vec<_>>().join(" "),
                    )
                })
                .collect(),
        }
    }

    /// Project points using explicit scan context and a non-persisted history overlay.
    pub fn refresh_confidence_for_with_history(
        &mut self,
        username: &str,
        historical_consistency_count: usize,
    ) {
        let mut signals = ConfidenceSignals {
            kind: self.kind,
            reason: self.reason.clone(),
            signal_evidence_count: distinct_signal_count(&self.evidence),
            profile_evidence_count: 0,
            username_evidence_count: 0,
            historical_consistency_count,
            authenticated_access: false,
            transport: None,
            escalations: self.escalations,
        };
        if !self.profile_evidence.is_empty() {
            for item in self.usable_evidence(username) {
                match item.kind {
                    ProfileEvidenceKind::Username => signals.username_evidence_count += 1,
                    ProfileEvidenceKind::AvatarHash => {}
                    _ => signals.profile_evidence_count += 1,
                }
                if let Some(path) = &item.source.access_path {
                    signals.authenticated_access |= path.authenticated;
                    signals.transport.get_or_insert(path.transport);
                    signals.escalations = signals.escalations.max(u8::from(path.escalated));
                }
            }
        }
        signals.transport = signals.transport.or(self.transport);
        let mut projected = ConfidenceScore::from_signals_reusing(
            &signals,
            std::mem::take(&mut self.confidence.reasons),
        );
        projected.origin = self.confidence.origin;
        projected.observation_id = self.confidence.observation_id.take();
        let source = &self.confidence;
        if source.model_version != ConfidenceScore::MODEL_VERSION
            && (source.model_version != 0 || source.score != 0)
        {
            projected.legacy_score = Some(source.score);
            projected.legacy_model_version = Some(source.model_version);
        } else {
            projected.legacy_score = source.legacy_score;
            projected.legacy_model_version = source.legacy_model_version;
        }
        self.confidence = projected;
    }
}

fn distinct_signal_count(evidence: &[String]) -> usize {
    match evidence {
        [] => 0,
        // A single nonblank description survives normalization and cannot
        // be a duplicate. Avoid building a normalized string and a tree.
        [only] => usize::from(!only.trim().is_empty()),
        many => many
            .iter()
            .map(|s| {
                s.split_whitespace()
                    .collect::<Vec<_>>()
                    .join(" ")
                    .to_lowercase()
            })
            .filter(|s| !s.is_empty())
            .collect::<BTreeSet<_>>()
            .len(),
    }
}

fn fact_key(item: &ProfileEvidence) -> (ProfileEvidenceKind, Option<String>, String) {
    // For typed facts, aliases of the extractor field are the same fact.
    let field = item
        .field
        .as_deref()
        .filter(|_| item.kind == ProfileEvidenceKind::ExtractedField)
        .map(str::trim)
        .filter(|v| !v.is_empty())
        .map(str::to_lowercase);
    let value = item.value.split_whitespace().collect::<Vec<_>>().join(" ");
    (item.kind, field, value)
}

#[allow(clippy::trivially_copy_pass_by_ref)]
fn is_zero_u8(n: &u8) -> bool {
    *n == 0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn single_signal_count_matches_normalized_duplicates() {
        assert_eq!(distinct_signal_count(&[]), 0);
        for text in [
            "",
            "  ",
            "\t\n",
            "\u{2003}",
            " HTTP  200 ",
            "İ",
            "ß",
            " a\nb ",
        ] {
            let signal = text.to_string();
            assert_eq!(
                distinct_signal_count(std::slice::from_ref(&signal)),
                distinct_signal_count(&[signal.clone(), signal]),
            );
        }
        assert_eq!(
            distinct_signal_count(&["HTTP 200".into(), "http  200".into(), "Body".into()]),
            2
        );
    }

    #[test]
    fn match_kind_serialises_snake_case() {
        assert_eq!(
            serde_json::to_string(&MatchKind::Found).unwrap(),
            "\"found\""
        );
        assert_eq!(
            serde_json::to_string(&MatchKind::NotFound).unwrap(),
            "\"not_found\""
        );
        assert_eq!(
            serde_json::to_string(&MatchKind::Uncertain).unwrap(),
            "\"uncertain\""
        );
    }

    #[test]
    fn match_kind_is_found() {
        assert!(MatchKind::Found.is_found());
        assert!(!MatchKind::NotFound.is_found());
        assert!(!MatchKind::Uncertain.is_found());
    }

    #[test]
    fn outcome_skips_absent_reason() {
        let outcome = CheckOutcome {
            provenance: None,
            site: "GitHub".into(),
            url: "https://github.com/alice".into(),
            kind: MatchKind::Found,
            reason: None,
            elapsed_ms: 42,
            enrichment: BTreeMap::new(),
            evidence: Vec::new(),
            profile_evidence: Vec::new(),
            confidence: ConfidenceScore::default(),
            transport: None,
            escalations: 0,
        };
        let json = serde_json::to_string(&outcome).unwrap();
        assert!(
            !json.contains("reason"),
            "reason field must be omitted when None"
        );
        assert!(
            !json.contains("enrichment"),
            "enrichment must be omitted when empty"
        );
        assert!(
            !json.contains("transport"),
            "transport must be omitted when None"
        );
        assert!(
            !json.contains("escalations"),
            "escalations must be omitted when zero"
        );
        assert!(json.contains("\"kind\":\"found\""));
        assert!(json.contains("\"elapsed_ms\":42"));
    }

    #[test]
    fn reason_tags_match_serde_and_never_embed_details() {
        use UncertainReason as R;
        for (reason, category) in [
            (R::InconclusiveEvidence, "inconclusive_evidence"),
            (R::InvalidInput, "ineligible_input"),
            (R::UsernameNotAllowed, "ineligible_input"),
            (R::UnsupportedConstraint, "ineligible_input"),
            (R::Deadline, "deadline"),
            (R::SchedulerClosed, "interrupted"),
            (R::RateLimited, "access_restricted"),
            (R::ClientChallenge, "access_restricted"),
            (R::CloudfrontChallenge, "access_restricted"),
            (R::CloudflareChallenge, "access_restricted"),
            (R::Captcha, "access_restricted"),
            (R::RobotsDisallowed, "access_restricted"),
            (R::PlaintextBlocked, "access_restricted"),
            (R::BrowserBudget, "dependency_unavailable"),
            (R::BrowserFailed("private".into()), "dependency_unavailable"),
            (R::Network("private".into()), "dependency_unavailable"),
            (R::BodyRead("private".into()), "dependency_unavailable"),
            (R::GeoUnavailable, "dependency_unavailable"),
            (R::SessionRequired, "dependency_unavailable"),
            (R::InvalidSavedOutcome, "invalid_saved_outcome"),
            (
                R::UnknownHistorical(serde_json::json!({"future": "private"})),
                "unknown",
            ),
            (R::Other("private".into()), "unknown"),
        ] {
            let value = serde_json::to_value(&reason).unwrap();
            assert!(value == reason.code() || value.get(reason.code()).is_some());
            assert_eq!(reason.category(), category);
            assert!(!reason.code().contains("private"));
            assert_eq!(serde_json::from_value::<R>(value).unwrap(), reason);
        }
    }

    #[test]
    fn unit_reason_serialises_as_snake_case_string() {
        let outcome = CheckOutcome {
            provenance: None,
            site: "GitHub".into(),
            url: "https://github.com/alice".into(),
            kind: MatchKind::Uncertain,
            reason: Some(UncertainReason::RateLimited),
            elapsed_ms: 5_000,
            enrichment: BTreeMap::new(),
            evidence: Vec::new(),
            profile_evidence: Vec::new(),
            confidence: ConfidenceScore::default(),
            transport: None,
            escalations: 0,
        };
        let json = serde_json::to_string(&outcome).unwrap();
        assert!(json.contains("\"reason\":\"rate_limited\""), "{json}");
    }

    #[test]
    fn detail_reason_serialises_as_tagged_object() {
        let json = serde_json::to_string(&UncertainReason::Network("refused".into())).unwrap();
        assert_eq!(json, "{\"network\":\"refused\"}");
    }

    #[test]
    fn reason_display_matches_legacy_note_text() {
        assert_eq!(UncertainReason::RateLimited.to_string(), "rate_limited");
        assert_eq!(
            UncertainReason::CloudfrontChallenge.to_string(),
            "cloudfront_challenge"
        );
        assert_eq!(
            UncertainReason::ClientChallenge.to_string(),
            "client_challenge"
        );
        assert_eq!(UncertainReason::Deadline.to_string(), "deadline reached");
        assert_eq!(
            UncertainReason::Network("boom".into()).to_string(),
            "request: boom"
        );
    }

    #[test]
    fn old_outcome_json_defaults_confidence_and_profile_evidence() {
        let json = r#"{
            "site": "GitHub",
            "url": "https://github.com/alice",
            "kind": "found",
            "elapsed_ms": 42
        }"#;
        let mut outcome: CheckOutcome = serde_json::from_str(json).unwrap();
        assert_eq!(outcome.profile_evidence, []);
        assert_eq!(outcome.confidence, ConfidenceScore::default());
        outcome.refresh_confidence();
        assert_eq!(outcome.confidence.score, 65);
    }

    #[test]
    fn duplicated_or_reordered_evidence_and_transport_do_not_raise_points() {
        let mut row: CheckOutcome = serde_json::from_str(
            r#"{
            "site":"Example", "url":"https://example.invalid", "kind":"found",
            "elapsed_ms":0, "evidence":["status"], "confidence":{"label":"verified","score":99}
        }"#,
        )
        .unwrap();
        row.refresh_confidence();
        assert_eq!(row.confidence.legacy_score, Some(99));
        assert_eq!(row.confidence.score, 70);
        row.evidence.extend(["status".into(), " STATUS ".into()]);
        row.transport = Some(crate::TransportTier::Browser);
        row.escalations = 1;
        row.refresh_confidence_with_history(20);
        assert_eq!(row.confidence.score, 70);
        assert_eq!(row.confidence.legacy_score, Some(99));
        let fact = ProfileEvidence::from_enrichment("Example", &row.url, "bio", "synthetic");
        row.profile_evidence = vec![fact.clone(), fact.clone(), fact];
        row.refresh_confidence();
        assert_eq!(row.confidence.score, 85);
        row.evidence.reverse();
        row.refresh_confidence();
        assert_eq!(row.confidence.score, 85);
    }

    #[test]
    fn exact_reason_requires_matching_scan_and_signal_provenance() {
        let mut row: CheckOutcome = serde_json::from_str(
            r#"{"site":"Example","url":"https://example.invalid/alice","kind":"found",
            "elapsed_ms":0,"evidence":["status"]}"#,
        )
        .unwrap();
        let original =
            ProfileEvidence::from_signal_username(&row.site, &row.url, "alice", Some(1), None);
        row.profile_evidence = vec![original.clone(), original.clone()];
        row.refresh_confidence_for("alice");
        assert!(
            row.confidence
                .reasons
                .contains(&crate::ConfidenceReason::ExactUsernameMatch { count: 1 })
        );
        assert_eq!(row.confidence.verification, crate::Verification::Unknown);

        row.refresh_confidence();
        let control = ConfidenceScore::from_parts(MatchKind::Found, None, 1, 0);
        assert_eq!(row.confidence, control);
        for change in 0..5 {
            let mut fact = original.clone();
            match change {
                0 => fact.value = "ALICE".into(),
                1 => fact.source.site = "Another".into(),
                2 => fact.source.url.push_str("/another"),
                3 => fact.source.origin = EvidenceOrigin::Extractor,
                _ => fact.source.site.clear(),
            }
            row.profile_evidence = vec![fact];
            row.refresh_confidence_for("alice");
            assert_eq!(row.confidence, control);
            assert_eq!(row.profile_evidence.len(), 1);
        }
    }

    #[test]
    fn refresh_uses_first_transport_and_combines_flags_without_stale_reasons() {
        use crate::{ConfidenceReason, EvidenceAccessPath, TransportTier};
        let mut row: CheckOutcome = serde_json::from_str(
            r#"{"site":"Example","url":"https://example.invalid","kind":"found","elapsed_ms":1}"#,
        )
        .unwrap();
        row.profile_evidence = vec![
            ProfileEvidence::from_signal_username(
                &row.site,
                &row.url,
                "alice",
                None,
                Some(EvidenceAccessPath::new(TransportTier::Browser, 0, false)),
            ),
            ProfileEvidence::from_enrichment_with_source(
                &row.site,
                &row.url,
                "bio",
                "synthetic",
                None,
                Some(EvidenceAccessPath::new(TransportTier::Impersonate, 1, true)),
            ),
        ];
        row.refresh_confidence_for("alice");
        assert_eq!(
            row.confidence.reasons,
            [
                ConfidenceReason::FoundBySignal,
                ConfidenceReason::ProfileMetadataExtracted { count: 1 },
                ConfidenceReason::ExactUsernameMatch { count: 1 },
                ConfidenceReason::AuthenticatedAccess,
                ConfidenceReason::BrowserTransport,
                ConfidenceReason::EscalatedTransport,
            ]
        );
        row.profile_evidence.clear();
        row.refresh_confidence_for("alice");
        assert_eq!(
            row.confidence,
            ConfidenceScore::from_parts(MatchKind::Found, None, 0, 0)
        );
    }

    #[test]
    fn repeated_projection_preserves_import_model_and_points() {
        for version in [2, 500] {
            let mut row: CheckOutcome = serde_json::from_str(
                r#"{"site":"Example","url":"https://example.invalid","kind":"found",
                "elapsed_ms":0,"confidence":{"score":99,"label":"verified"}}"#,
            )
            .unwrap();
            row.confidence.model_version = version;
            row.refresh_confidence();
            row.refresh_confidence();
            assert_eq!(row.confidence.model_version, 3);
            assert_eq!(row.confidence.legacy_model_version, Some(version));
            assert_eq!(row.confidence.legacy_score, Some(99));
            assert_eq!(row.confidence.score, 65);
            assert_eq!(
                row.confidence
                    .display_points()
                    .contains("unsupported source model"),
                version == 500
            );
        }
    }

    #[test]
    fn avatar_hash_evidence_does_not_count_as_profile_metadata() {
        let mut outcome = CheckOutcome {
            provenance: None,
            site: "Example".to_owned(),
            url: "https://example.com/alice".to_owned(),
            kind: MatchKind::Found,
            reason: None,
            elapsed_ms: 10,
            enrichment: std::collections::BTreeMap::new(),
            evidence: vec!["HTTP 200 (status_found)".to_owned()],
            profile_evidence: vec![ProfileEvidence::from_avatar_hash(
                "Example",
                "https://example.com/alice",
                "dhash64_v1:0123456789abcdef",
                Some(100),
                None,
            )],
            confidence: ConfidenceScore::default(),
            transport: Some(crate::TransportTier::Http),
            escalations: 0,
        };

        outcome.refresh_confidence();

        assert_eq!(outcome.confidence.score, 70);
        assert!(
            outcome
                .confidence
                .reasons
                .contains(&crate::ConfidenceReason::WeakStatusOnly)
        );
        assert!(!outcome.confidence.reasons.iter().any(|reason| {
            matches!(
                reason,
                crate::ConfidenceReason::ProfileMetadataExtracted { .. }
            )
        }));
    }
}
