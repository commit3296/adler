//! Local, label-blind signal controls. Only the lab invokes this adapter.
//! It accepts decoded observations, never URLs to fetch.

use crate::site::{Probe, Signal, aggregate};
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    status: u16,
    final_url: String,
    body: String,
    username: String,
    signals: Vec<Signal>,
}

#[test]
#[ignore = "requires the frozen stage 06 fixture inputs"]
fn classify_controls() {
    let file = std::env::var_os("ADLER_LAB_CONTROLS").expect("missing controls path");
    let payload = std::fs::read(file).expect("read local controls");
    let inputs: Vec<Input> = serde_json::from_slice(&payload).expect("decode local controls");
    assert!(!inputs.is_empty());
    let outcomes: Vec<_> = inputs
        .iter()
        .map(|input| {
            let probe = Probe {
                status: input.status,
                final_url: &input.final_url,
                body: &input.body,
                username: &input.username,
            };
            aggregate(input.signals.iter().map(|s| s.evaluate(&probe)))
        })
        .collect();
    println!("CONTROL_JSON={}", serde_json::to_string(&outcomes).unwrap());
}
