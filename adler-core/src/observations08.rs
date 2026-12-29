//! Offline stage 08 bridge. Only the request ID and literal JSON payload enter the adapter.
use crate::site::{Probe, Signal, aggregate};
use serde::Deserialize;
use sha2::{Digest, Sha256};
use std::fmt::Write;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    id: String,
    payload: String,
}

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
#[ignore = "requires the offline stage 08 harness"]
fn observe() {
    let dir = std::path::PathBuf::from(std::env::var_os("ADLER_LAB08").unwrap());
    let bytes = std::fs::read(dir.join("controls.json")).unwrap();
    let requests: Vec<Request> = serde_json::from_slice(&bytes).unwrap();
    let mut output = Vec::new();
    for Request { id, payload } in requests {
        let mut sha256 = String::with_capacity(64);
        for byte in Sha256::digest(payload.as_bytes()) {
            write!(sha256, "{byte:02x}").unwrap();
        }
        let input: Input = serde_json::from_str(&payload).unwrap();
        let probe = Probe {
            status: input.status,
            final_url: &input.final_url,
            body: &input.body,
            username: &input.username,
        };
        let outcome = aggregate(input.signals.iter().map(|signal| signal.evaluate(&probe)));
        output.push(serde_json::json!({
            "id": id, "sha256": sha256,
            "outcome": outcome
        }));
    }
    std::fs::write(
        dir.join("controls.out"),
        serde_json::to_vec(&output).unwrap(),
    )
    .unwrap();
}
