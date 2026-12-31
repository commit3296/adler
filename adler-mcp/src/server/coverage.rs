//! Wire contracts for the offline preview. Leave the shared scan filter alone.
use std::sync::Arc;

use rmcp::model::JsonObject;
use serde::Deserialize;
use serde_json::{Value, json};

use super::ScanFilter;

#[derive(Deserialize)]
struct PreviewArguments {
    #[serde(flatten)]
    filter: ScanFilter,
    #[serde(flatten)]
    unexpected: JsonObject,
}

pub(super) fn parse(args: JsonObject) -> Option<ScanFilter> {
    let args: PreviewArguments = serde_json::from_value(Value::Object(args)).ok()?;
    args.unexpected.is_empty().then_some(args.filter)
}

pub(super) fn input_schema() -> Arc<JsonObject> {
    let mut schema = rmcp::handler::server::common::schema_for_input::<ScanFilter>()
        .expect("scan filters are JSON objects");
    let object = Arc::make_mut(&mut schema);
    object.insert("additionalProperties".into(), Value::Bool(false));
    // JSON Schema validators can ignore the uint32 format annotation.
    object
        .get_mut("properties")
        .expect("scan filter properties")["top"]["maximum"] = json!(u32::MAX);
    schema
}

// Keep schema generation local to MCP so library consumers need no schema dependency.
// Derive the required keys from the properties, including nullable top. Extra response
// properties are permitted for additive upgrades.
pub(super) fn output_schema() -> Arc<JsonObject> {
    let mut properties = JsonObject::from_iter([
        (
            "schema_version".into(),
            json!({"type":"integer", "const":2}),
        ),
        (
            "catalog".into(),
            json!({"type":"string", "enum":["base","combined","custom"]}),
        ),
        (
            "lineage".into(),
            json!({"type":"string", "enum":["bundled","unknown"]}),
        ),
        (
            "state".into(),
            json!({"type":"string", "enum":["empty","rank_empty","all_blocked","partial","unblocked"]}),
        ),
        (
            "top".into(),
            json!({"type":["integer","null"], "minimum":0, "maximum":u32::MAX}),
        ),
    ]);
    for name in [
        "ranked",
        "unranked",
        "above_top",
        "listed",
        "eligible_ceiling",
        "plaintext_blocked",
        "unsupported_constraints",
        "overlap",
        "policy_blocked",
        "unknown_upstream",
        "unknown_validation",
        "without_non_source_tag",
    ] {
        properties.insert(name.into(), json!({"type":"integer", "minimum":0}));
    }
    let required = properties.keys().collect::<Vec<_>>();
    Arc::new(JsonObject::from_iter([
        (
            "$schema".into(),
            json!("https://json-schema.org/draft/2020-12/schema"),
        ),
        ("type".into(), json!("object")),
        (
            "oneOf".into(),
            json!([
                {"properties":properties, "required":required},
                {"properties":{"error":{"const":"invalid_filter"}, "message":{"type":"string"}},
                 "required":["error","message"]}
            ]),
        ),
    ]))
}
