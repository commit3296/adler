//! Offline contract for vote aggregation. Artificial votes include deliberate
//! mistakes. Their frequency says nothing about accuracy on public sites.

use crate::MatchKind;
use crate::site::{SignalVerdict, aggregate};
use SignalVerdict::{Ambiguous, Found, NotFound};
use serde_json::{Value, json};

#[derive(Clone, Copy)]
enum Truth {
    Present,
    Absent,
}

// Keep labels independent of the observed votes. Change the suite identifier
// if any inputs change so cross-version comparisons can reject mixed cohorts.
const SUITE: &str = "votes-v1";
const CASES: &[(&str, Truth, &[SignalVerdict])] = &[
    ("present-01", Truth::Present, &[Found]),
    ("present-02", Truth::Present, &[Found, Found]),
    ("present-03", Truth::Present, &[Ambiguous, Found]),
    ("present-04", Truth::Present, &[Found, NotFound]),
    ("present-05", Truth::Present, &[Ambiguous, Ambiguous]),
    ("present-06", Truth::Present, &[]),
    ("absent-01", Truth::Absent, &[NotFound]),
    ("absent-02", Truth::Absent, &[NotFound, Ambiguous]),
    ("absent-03", Truth::Absent, &[NotFound, Found]),
    ("absent-04", Truth::Absent, &[Found]),
    ("absent-05", Truth::Absent, &[Ambiguous]),
    ("absent-06", Truth::Absent, &[]),
];

fn ratio(n: u32, d: u32) -> Option<f64> {
    (d != 0).then(|| f64::from(n) / f64::from(d))
}

fn score(outcomes: impl IntoIterator<Item = (Truth, MatchKind)>) -> Value {
    let (mut tp, mut tn, mut fp, mut missed) = (0, 0, 0, 0);
    let (mut uncertain_positive, mut uncertain_negative) = (0, 0);
    for (truth, outcome) in outcomes {
        match (truth, outcome) {
            (Truth::Present, MatchKind::Found) => tp += 1,
            (Truth::Absent, MatchKind::NotFound) => tn += 1,
            (Truth::Absent, MatchKind::Found) => fp += 1,
            (Truth::Present, MatchKind::NotFound) => missed += 1,
            (Truth::Present, MatchKind::Uncertain) => uncertain_positive += 1,
            (Truth::Absent, MatchKind::Uncertain) => uncertain_negative += 1,
        }
    }
    let decided = tp + tn + fp + missed;
    let total = decided + uncertain_positive + uncertain_negative;
    json!({
        "suite": SUITE, "total": total, "decided": decided,
        "tp": tp, "tn": tn, "fp": fp, "fn": missed,
        "uncertain_positive": uncertain_positive, "uncertain_negative": uncertain_negative,
        "coverage": ratio(decided, total),
        "accuracy_decided": ratio(tp + tn, decided),
        "precision": ratio(tp, tp + fp),
        "fpr_decided": ratio(fp, fp + tn),
        "fnr_decided": ratio(missed, missed + tp),
    })
}

#[test]
fn synthetic_vote_report() {
    let mut cases = Vec::new();
    let mut ids = std::collections::BTreeSet::new();
    let mut result = score(CASES.iter().map(|&(id, truth, votes)| {
        assert!(ids.insert(id), "duplicate fixture {id}");
        let expected = match truth {
            Truth::Present => MatchKind::Found,
            Truth::Absent => MatchKind::NotFound,
        };
        let observed = aggregate(votes.iter().copied());
        cases.push(json!({"id": id, "expected": expected, "observed": observed}));
        (truth, observed)
    }));
    result["cases"] = Value::Array(cases);
    println!("QUALITY_JSON={result}");
    assert_eq!(result["total"], CASES.len());
}

#[test]
fn errors_and_abstentions_have_separate_denominators() {
    let result = score([
        (Truth::Present, MatchKind::Found),
        (Truth::Present, MatchKind::NotFound),
        (Truth::Present, MatchKind::NotFound),
        (Truth::Present, MatchKind::Uncertain),
        (Truth::Absent, MatchKind::Found),
        (Truth::Absent, MatchKind::Uncertain),
        (Truth::Absent, MatchKind::Uncertain),
        (Truth::Absent, MatchKind::NotFound),
    ]);
    assert_eq!(result["fp"], 1);
    assert_eq!(result["fn"], 2);
    assert_eq!(result["uncertain_positive"], 1);
    assert_eq!(result["uncertain_negative"], 2);
    assert_eq!(result["coverage"], 5.0 / 8.0);
    assert_eq!(result["accuracy_decided"], 2.0 / 5.0);
    assert_eq!(result["fpr_decided"], 0.5);
    assert_eq!(result["fnr_decided"], 2.0 / 3.0);
}

#[test]
fn missing_denominators_are_null() {
    assert_eq!(score([])["coverage"], Value::Null);
    let result = score([(Truth::Absent, MatchKind::Uncertain)]);
    assert_eq!(result["coverage"], 0.0);
    for key in [
        "accuracy_decided",
        "precision",
        "fpr_decided",
        "fnr_decided",
    ] {
        assert_eq!(result[key], Value::Null);
    }
}
