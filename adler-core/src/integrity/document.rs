//! Read each JSON member once. Converting directly to Value would lose duplicate
//! keys before the schema or compatibility checks get to see them.
use serde::de::{Deserialize, Deserializer, MapAccess, SeqAccess, Visitor};
use serde_json::{Map, Value};
use std::fmt;

/// Decode local JSON without choosing a winner for repeated object members.
///
/// # Errors
/// Returns an error for invalid JSON or a repeated member at any depth.
pub fn parse_document(bytes: &[u8]) -> serde_json::Result<Value> {
    serde_json::from_slice::<CheckedValue>(bytes)?
        .0
        .ok_or_else(|| serde::de::Error::custom("duplicate JSON member"))
}

// A duplicate invalidates its whole document. Consume the full value so a
// cache can discard one ambiguous row without losing independent neighbors.
pub(crate) struct CheckedValue(pub(crate) Option<Value>);

impl<'de> Deserialize<'de> for CheckedValue {
    fn deserialize<D: Deserializer<'de>>(de: D) -> Result<Self, D::Error> {
        de.deserialize_any(DocumentVisitor)
    }
}

struct DocumentVisitor;

impl<'de> Visitor<'de> for DocumentVisitor {
    type Value = CheckedValue;

    fn expecting(&self, fmt: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt.write_str("a JSON value")
    }

    fn visit_unit<E>(self) -> Result<CheckedValue, E> {
        Ok(CheckedValue(Some(Value::Null)))
    }

    fn visit_bool<E>(self, value: bool) -> Result<CheckedValue, E> {
        Ok(CheckedValue(Some(value.into())))
    }

    fn visit_i64<E>(self, value: i64) -> Result<CheckedValue, E> {
        Ok(CheckedValue(Some(value.into())))
    }

    fn visit_u64<E>(self, value: u64) -> Result<CheckedValue, E> {
        Ok(CheckedValue(Some(value.into())))
    }

    fn visit_f64<E>(self, value: f64) -> Result<CheckedValue, E> {
        Ok(CheckedValue(Some(value.into())))
    }

    fn visit_str<E>(self, value: &str) -> Result<CheckedValue, E> {
        Ok(CheckedValue(Some(value.into())))
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut seq: A) -> Result<CheckedValue, A::Error> {
        let mut array = Some(Vec::new());
        while let Some(CheckedValue(value)) = seq.next_element()? {
            if let (Some(items), Some(item)) = (&mut array, value) {
                items.push(item);
            } else {
                array = None;
            }
        }
        Ok(CheckedValue(array.map(Value::Array)))
    }

    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<CheckedValue, A::Error> {
        let mut object = Some(Map::new());
        while let Some((key, CheckedValue(value))) = map.next_entry::<String, CheckedValue>()? {
            if let (Some(items), Some(item)) = (&mut object, value)
                && let serde_json::map::Entry::Vacant(slot) = items.entry(key)
            {
                slot.insert(item);
            } else {
                object = None;
            }
        }
        Ok(CheckedValue(object.map(Value::Object)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserves_unique_extensions_and_numeric_values() {
        let bytes = br#"{"extra":[null,false,-1,1.5,18446744073709551615,{"a":"x"},{"a":"y"}]}"#;
        assert_eq!(
            parse_document(bytes).unwrap(),
            serde_json::from_slice::<Value>(bytes).unwrap()
        );
    }

    #[test]
    fn rejects_duplicate_decoded_keys_without_disclosing_the_key() {
        for bytes in [
            r#"{"private":0,"private":0}"#,
            r#"[{"private":[],"pr\u0069vate":[]}]"#,
            r#"{"child":{"private":null,"private":true},"next":1}"#,
        ] {
            assert_eq!(
                parse_document(bytes.as_bytes()).unwrap_err().to_string(),
                "duplicate JSON member"
            );
        }
    }
}
