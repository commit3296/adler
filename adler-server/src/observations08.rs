//! Evaluate the private report path in memory, with no history neighbors.
use crate::{build_investigation_report, history_store};
use adler_core::ConfidenceScore;
use serde::Deserialize;
use serde_json::json;
use sha2::{Digest, Sha256};
use std::fmt::Write;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    id: String,
    payload: String,
}

#[test]
#[ignore = "requires the offline stage 08 harness"]
fn observe() {
    let dir = std::path::PathBuf::from(std::env::var_os("ADLER_LAB08").unwrap());
    let bytes = std::fs::read(dir.join("saved.json")).unwrap();
    let requests: Vec<Request> = serde_json::from_slice(&bytes).unwrap();
    let mut output = Vec::new();
    for Request { id, payload } in requests {
        let mut sha256 = String::with_capacity(64);
        for byte in Sha256::digest(payload.as_bytes()) {
            write!(sha256, "{byte:02x}").unwrap();
        }
        let raw = payload.as_bytes();
        let value = history_store::parse_document(raw).unwrap();
        let result = match history_store::decode(value, "case") {
            Ok(record) => {
                let timestamp = (!record.scan.undated).then_some(record.scan.created_at_ms);
                let report = build_investigation_report(record.scan, &[]);
                json!({
                    "id": id, "sha256":sha256, "source_schema":record.schema_version,
                    "timestamp":timestamp, "score_model":ConfidenceScore::MODEL_VERSION,
                    "report":report
                })
            }
            Err(error) if error.to_string() == "missing created_at_ms" => {
                json!({"id":id, "sha256":sha256, "rejected":"missing_time"})
            }
            Err(error) => panic!("unexpected synthetic input failure: {error}"),
        };
        output.push(result);
    }
    std::fs::write(dir.join("saved.out"), serde_json::to_vec(&output).unwrap()).unwrap();
}
