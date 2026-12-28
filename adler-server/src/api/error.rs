use axum::Json;
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use serde::Serialize;

use super::dto::DisabledSiteSummary;

/// JSON error envelope returned by failing handlers.
#[derive(Debug, Serialize)]
pub(super) struct ApiError {
    #[serde(skip)]
    status: StatusCode,
    error: &'static str,
    message: String,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    disabled_matches: Vec<DisabledSiteSummary>,
}

impl From<crate::state::AdmissionError> for ApiError {
    fn from(error: crate::state::AdmissionError) -> Self {
        use crate::state::AdmissionError;
        match error {
            AdmissionError::Full => Self {
                status: StatusCode::TOO_MANY_REQUESTS,
                ..Self::bad_request("scan_capacity", "all scan slots are busy; try again later")
            },
            AdmissionError::PredecessorInactive => Self {
                status: StatusCode::CONFLICT,
                ..Self::bad_request("scan_inactive", "scan is no longer running")
            },
        }
    }
}

impl ApiError {
    pub(super) fn cancelled() -> Self {
        Self {
            status: StatusCode::CONFLICT,
            ..Self::bad_request("scan_cancelled", "scan was cancelled")
        }
    }

    pub(super) fn history(error: &std::io::Error) -> Self {
        if matches!(
            error.kind(),
            std::io::ErrorKind::InvalidData | std::io::ErrorKind::InvalidInput
        ) {
            return Self::bad_request("invalid_saved_scan", error.to_string());
        }
        tracing::warn!(%error, "cannot read saved history");
        Self {
            status: StatusCode::INTERNAL_SERVER_ERROR,
            error: "history_unavailable",
            message: "could not read saved scan history".to_owned(),
            disabled_matches: Vec::new(),
        }
    }

    pub(super) fn bad_request(code: &'static str, msg: impl Into<String>) -> Self {
        Self {
            status: StatusCode::BAD_REQUEST,
            error: code,
            message: msg.into(),
            disabled_matches: Vec::new(),
        }
    }

    pub(super) fn not_found(code: &'static str, msg: impl Into<String>) -> Self {
        Self {
            status: StatusCode::NOT_FOUND,
            error: code,
            message: msg.into(),
            disabled_matches: Vec::new(),
        }
    }

    pub(super) fn with_disabled_matches(mut self, disabled: Vec<DisabledSiteSummary>) -> Self {
        self.disabled_matches = disabled;
        self
    }
}

impl IntoResponse for ApiError {
    fn into_response(self) -> Response {
        let status = self.status;
        (status, Json(self)).into_response()
    }
}
