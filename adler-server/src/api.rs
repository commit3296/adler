//! Axum router and request handlers.
//!
//! Routes:
//!
//! - `GET  /api/health`           — liveness probe (returns `{ "ok": true }`).
//! - `POST /api/coverage`         — aggregate selection counts without a scan.
//! - `GET  /api/sites`            — site catalogue available to scans.
//! - `GET  /api/scans`            — scan history.
//! - `GET  /api/scans/timeline/:username` — finished-scan timeline.
//! - `GET  /api/scans/:from/diff/:to` — diff two finished scans.
//! - `POST /api/scan`             — start a scan; returns a [`ScanId`].
//! - `GET  /api/scan/:id`         — running, cancelled or finished snapshot.
//! - `GET  /api/scan/:id/report`  — derived investigation report.
//! - `GET  /api/scan/:id/stream`  — Server-Sent Events stream of outcomes.
//!
//! Handler errors carry a stable `{ "error": "<code>", "message": "<human>" }`
//! shape. Coverage also maps JSON extractor failures to this envelope.

use axum::Router;
use axum::routing::{get, post};
use tower_http::cors::{Any, CorsLayer};
use tower_http::trace::TraceLayer;

mod dto;
mod error;
mod filter;
mod handlers;
#[cfg(test)]
pub(crate) mod history_profile;

use self::handlers::{
    diff_scans, get_scan, get_scan_report, health, list_access, list_scan_timeline, list_scans,
    list_sites, refilter_scan, retry_site, start_scan, stream_scan,
};
use crate::state::AppState;

/// Build the axum router. Public so test harnesses can drive it
/// directly without going through [`crate::serve`].
pub fn router(state: AppState) -> Router {
    Router::new()
        .route("/api/health", get(health))
        .route("/api/sites", get(list_sites))
        .route("/api/coverage", post(handlers::coverage))
        .route("/api/access", get(list_access))
        .route("/api/scans", get(list_scans))
        .route("/api/scans/timeline/{username}", get(list_scan_timeline))
        .route("/api/scans/{from}/diff/{to}", get(diff_scans))
        .route("/api/scan", post(start_scan))
        .route("/api/scan/{id}", get(get_scan))
        .route("/api/scan/{id}/report", get(get_scan_report))
        .route("/api/scan/{id}/stream", get(stream_scan))
        .route("/api/scan/{id}/retry", post(retry_site))
        .route("/api/scan/{id}/refilter", post(refilter_scan))
        .layer(
            CorsLayer::new()
                .allow_origin(Any)
                .allow_methods(Any)
                .allow_headers(Any),
        )
        .layer(axum::middleware::map_response(
            |mut response: axum::response::Response| async move {
                response.headers_mut().insert(
                    axum::http::header::CACHE_CONTROL,
                    axum::http::HeaderValue::from_static("no-store"),
                );
                response
            },
        ))
        .layer(TraceLayer::new_for_http())
        .with_state(state)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    use super::dto::StartScanRequest;
    use super::filter::filter_catalog;
    use crate::scan::{ScanHandle, ScanId};
    use adler_core::{
        CheckOutcome, Client, KnownPresent, MatchKind, ProfileEvidence, Signal, Site, UrlTemplate,
    };
    use axum::body::{Body, to_bytes};
    use axum::http::{Request, StatusCode, header};
    use tower::ServiceExt;
    use wiremock::matchers::{any, path};
    use wiremock::{Mock, MockServer, ResponseTemplate};

    fn site(name: &str, base: &str, segment: &str) -> Site {
        Site {
            bundled: None,
            name: name.into(),
            url: UrlTemplate::new(format!("{base}/{segment}/{{username}}")).unwrap(),
            signals: vec![
                Signal::StatusFound { codes: vec![200] },
                Signal::StatusNotFound { codes: vec![404] },
            ],
            known_present: None::<KnownPresent>,
            known_absent: None,
            extract: Vec::new(),
            tags: Vec::new(),
            request_headers: std::collections::BTreeMap::new(),
            regex_check: None,
            engine: None,
            strip_bad_char: None,
            request_method: adler_core::HttpMethod::Get,
            request_body: None,
            protection: Vec::new(),
            disabled: false,
            disabled_reason: None,
            source: None,
            popularity: None,
            access: adler_core::AccessPolicy::default(),
        }
    }

    fn outcome(site: &str, kind: MatchKind) -> CheckOutcome {
        CheckOutcome {
            provenance: None,
            site: site.into(),
            url: format!("https://{site}.example/alice"),
            kind,
            reason: None,
            elapsed_ms: 10,
            enrichment: std::collections::BTreeMap::new(),
            evidence: Vec::new(),
            profile_evidence: Vec::new(),
            confidence: adler_core::ConfidenceScore::default(),
            transport: None,
            escalations: 0,
        }
    }

    fn found_with_website(site: &str, website: &str) -> CheckOutcome {
        let mut outcome = outcome(site, MatchKind::Found);
        outcome
            .profile_evidence
            .push(ProfileEvidence::from_enrichment(
                site,
                &outcome.url,
                "website",
                website,
            ));
        outcome.refresh_confidence();
        outcome
    }

    fn persisted_scan(
        scan_id: &str,
        created_at_ms: u64,
        outcomes: Vec<CheckOutcome>,
    ) -> crate::persist::PersistedScan {
        crate::persist::PersistedScan::from_finished(
            ScanId::from(scan_id.to_owned()),
            "alice".into(),
            outcomes.len(),
            created_at_ms,
            crate::scan::FinishedScan::from_outcomes("alice", outcomes, 20),
        )
    }

    async fn test_app() -> (Router, MockServer) {
        let mock = MockServer::start().await;
        Mock::given(any())
            .and(path("/a/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&mock)
            .await;
        Mock::given(any())
            .and(path("/b/alice"))
            .respond_with(ResponseTemplate::new(404))
            .mount(&mock)
            .await;
        let sites = vec![site("A", &mock.uri(), "a"), site("B", &mock.uri(), "b")];
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(sites, client, 16);
        (router(state), mock)
    }

    #[tokio::test]
    async fn history_lists_valid_entries_and_reports_direct_validation_errors() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path();
        let client = Client::builder().build().unwrap();
        let app = router(AppState::new(Vec::new(), client, 16).with_scans_dir(dir.to_owned()));
        for id in ["b", "a"] {
            crate::persist::save(dir, &persisted_scan(id, 42, vec![]))
                .await
                .unwrap();
        }
        std::fs::copy(dir.join("a.json"), dir.join("copy.json")).unwrap();
        std::fs::write(dir.join("broken.json"), "{").unwrap();
        let request = |uri: &str| Request::builder().uri(uri).body(Body::empty()).unwrap();
        let response = app.clone().oneshot(request("/api/scans")).await.unwrap();
        let entries: serde_json::Value =
            serde_json::from_slice(&to_bytes(response.into_body(), 4096).await.unwrap()).unwrap();
        assert_eq!(entries.as_array().unwrap().len(), 2);
        assert_eq!(entries[0]["scan_id"], "a");
        let response = app.oneshot(request("/api/scan/copy/report")).await.unwrap();
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
        let error: serde_json::Value =
            serde_json::from_slice(&to_bytes(response.into_body(), 4096).await.unwrap()).unwrap();
        assert_eq!(error["error"], "invalid_saved_scan");
    }

    #[tokio::test]
    async fn health_returns_ok() {
        let (app, _mock) = test_app().await;
        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/health")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["ok"], true);
    }

    #[tokio::test]
    async fn list_sites_returns_summary() {
        let (app, _mock) = test_app().await;
        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/sites")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["sites"].as_array().unwrap().len(), 2);
        assert_eq!(v["disabled"].as_array().unwrap().len(), 0);
        assert_eq!(v["sites"][0]["name"], "A");
        assert!(
            v["sites"][0]["url"]
                .as_str()
                .unwrap()
                .contains("{username}")
        );
    }

    #[tokio::test]
    async fn list_sites_includes_disabled_catalog_entries() {
        let mock = MockServer::start().await;
        let enabled = site("A", &mock.uri(), "a");
        let mut disabled = site("Threads", &mock.uri(), "threads");
        disabled.disabled = true;
        disabled.disabled_reason = Some("Honest Limits: parked".to_owned());
        let client = Client::builder().build().unwrap();
        let state = AppState::with_catalog(vec![enabled], vec![disabled], client, 16);
        let resp = router(state)
            .oneshot(
                Request::builder()
                    .uri("/api/sites")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();

        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["sites"].as_array().unwrap().len(), 1);
        assert_eq!(v["disabled"][0]["name"], "Threads");
        assert_eq!(v["disabled"][0]["disabled_reason"], "Honest Limits: parked");
    }

    #[tokio::test]
    async fn list_access_empty_when_nothing_configured() {
        let (app, _mock) = test_app().await;
        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/access")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["egress"].as_array().unwrap().len(), 0);
        assert_eq!(v["sessions"].as_array().unwrap().len(), 0);
    }

    #[tokio::test]
    async fn list_access_surfaces_pool_and_sessions_without_secrets() {
        use adler_core::{EgressKind, EgressSpec, Session, SessionStore};
        let mock = MockServer::start().await;
        let sites = vec![site("A", &mock.uri(), "a")];

        let pool = vec![
            EgressSpec {
                url: "http://corp-proxy.invalid:8080".into(),
                country: adler_core::CountryCode::new("de"),
                kind: EgressKind::Datacenter,
                name: Some("corp-de".into()),
            },
            EgressSpec {
                url: "socks5://user:hunter2@residential.invalid:1080".into(),
                country: adler_core::CountryCode::new("us"),
                kind: EgressKind::Residential,
                name: Some("us-residential".into()),
            },
        ];
        let mut sessions = SessionStore::new();
        let mut hdr = std::collections::BTreeMap::new();
        hdr.insert("Cookie".into(), "sessionid=secret-token-do-not-leak".into());
        sessions.insert("instagram", Session::from_headers(hdr));

        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .egress_pool(pool)
            .sessions(sessions)
            .build()
            .unwrap();
        let state = AppState::new(sites, client, 16);
        let app = router(state);

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/access")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let raw = String::from_utf8(body.to_vec()).unwrap();
        // Negative assertions first — a regression here is the whole point
        // of the API design (no URLs, no header values reach the browser).
        assert!(
            !raw.contains("corp-proxy.invalid"),
            "proxy URLs must never leak into /api/access — got body: {raw}"
        );
        assert!(
            !raw.contains("residential.invalid"),
            "proxy URLs must never leak: {raw}"
        );
        assert!(
            !raw.contains("hunter2"),
            "proxy credentials must never leak: {raw}"
        );
        assert!(
            !raw.contains("secret-token-do-not-leak"),
            "session values must never leak: {raw}"
        );

        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        let egress = v["egress"].as_array().unwrap();
        assert_eq!(egress.len(), 2);
        assert_eq!(egress[0]["name"], "corp-de");
        assert_eq!(egress[0]["country"], "de");
        assert_eq!(egress[0]["kind"], "datacenter");
        assert_eq!(egress[1]["name"], "us-residential");
        assert_eq!(egress[1]["country"], "us");
        assert_eq!(egress[1]["kind"], "residential");

        let sessions = v["sessions"].as_array().unwrap();
        assert_eq!(sessions.len(), 1);
        assert_eq!(sessions[0]["name"], "instagram");
    }

    #[tokio::test]
    async fn start_scan_rejects_unknown_egress_name() {
        use adler_core::{EgressKind, EgressSpec};
        let mock = MockServer::start().await;
        let sites = vec![site("A", &mock.uri(), "a")];
        let pool = vec![EgressSpec {
            url: "http://only-one.invalid:8080".into(),
            country: adler_core::CountryCode::new("de"),
            kind: EgressKind::Datacenter,
            name: Some("only-one".into()),
        }];
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .egress_pool(pool)
            .build()
            .unwrap();
        let app = router(AppState::new(sites, client, 16));

        let resp = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        r#"{"username":"alice","egress_names":["does-not-exist"]}"#,
                    ))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "unknown_egress");
        assert!(
            v["message"].as_str().unwrap().contains("does-not-exist"),
            "message should name the bad egress, got {}",
            v["message"]
        );
    }

    #[tokio::test]
    async fn start_scan_accepts_known_egress_name() {
        use adler_core::{EgressKind, EgressSpec};
        let mock = MockServer::start().await;
        Mock::given(any())
            .and(path("/a/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&mock)
            .await;
        let sites = vec![site("A", &mock.uri(), "a")];
        let pool = vec![EgressSpec {
            url: "http://corp-de.invalid:8080".into(),
            country: adler_core::CountryCode::new("de"),
            kind: EgressKind::Datacenter,
            name: Some("corp-de".into()),
        }];
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .egress_pool(pool)
            .build()
            .unwrap();
        let app = router(AppState::new(sites, client, 16));

        let resp = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        r#"{"username":"alice","egress_names":["corp-de"]}"#,
                    ))
                    .unwrap(),
            )
            .await
            .unwrap();
        // Known egress name; the scan is accepted (the actual probe
        // outcome happens off-task and is checked elsewhere — this
        // assertion just covers the validation boundary).
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert!(v["scan_id"].is_string());
    }

    #[tokio::test]
    async fn start_scan_persists_request_context() {
        let mock = MockServer::start().await;
        Mock::given(any())
            .and(path("/a/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&mock)
            .await;

        let mut enabled = site("A", &mock.uri(), "a");
        enabled.tags = vec!["social".into()];
        enabled.popularity = Some(10);

        let mut disabled = site("A Parked", &mock.uri(), "parked");
        disabled.tags = vec!["social".into()];
        disabled.popularity = Some(20);
        disabled.disabled = true;
        disabled.disabled_reason = Some("Honest Limits: parked for test".into());

        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let tmp = tempfile::TempDir::new().unwrap();
        let state = AppState::with_catalog(vec![enabled], vec![disabled], client, 16)
            .with_scans_dir(tmp.path().to_owned());
        let app = router(state);

        let resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        r#"{
                            "username":"alice",
                            "only":["A"],
                            "tag":["social"],
                            "exclude_tag":["nsfw"],
                            "top":100,
                            "deadline_secs":5
                        }"#,
                    ))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        let scan_id = v["scan_id"].as_str().unwrap().to_owned();

        wait_for_finished_scan(&app, &scan_id).await;

        let raw = tokio::fs::read_to_string(tmp.path().join(format!("{scan_id}.json")))
            .await
            .unwrap();
        let persisted: serde_json::Value = serde_json::from_str(&raw).unwrap();
        let ctx = &persisted["request_context"];
        assert_eq!(ctx["username"], "alice");
        assert_eq!(ctx["catalog_size"], 2);
        assert_eq!(ctx["only"], serde_json::json!(["A"]));
        assert_eq!(ctx["tag"], serde_json::json!(["social"]));
        assert_eq!(ctx["exclude_tag"], serde_json::json!(["nsfw"]));
        assert_eq!(ctx["top"], 100);
        assert_eq!(ctx["deadline_secs"], 5);
        assert_eq!(ctx["disabled_matches"][0]["name"], "A Parked");
        assert_eq!(
            ctx["disabled_matches"][0]["disabled_reason"],
            "Honest Limits: parked for test"
        );
        assert_reports_survive_restart(&app, &scan_id, tmp.path()).await;
    }

    async fn report_body(app: &Router, id: &str, format: &str) -> String {
        let response = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri(format!("/api/scan/{id}/report?format={format}"))
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        assert_eq!(response.headers()[header::CACHE_CONTROL], "no-store");
        let body = to_bytes(response.into_body(), 65536).await.unwrap();
        String::from_utf8(body.to_vec()).unwrap()
    }

    async fn assert_reports_survive_restart(app: &Router, id: &str, dir: &std::path::Path) {
        let client = Client::builder().build().unwrap();
        let restarted =
            router(AppState::new(Vec::new(), client, 16).with_scans_dir(dir.to_owned()));
        let json: serde_json::Value =
            serde_json::from_str(&report_body(app, id, "json").await).unwrap();
        assert_eq!(json["summary"]["disabled_sites"], 1);
        assert_eq!(json["disabled_sites"][0]["name"], "A Parked");
        let disk: serde_json::Value =
            serde_json::from_str(&report_body(&restarted, id, "json").await).unwrap();
        assert_eq!(json, disk);
        let html = report_body(app, id, "html").await;
        assert!(html.contains("A Parked"));
        assert_eq!(html, report_body(&restarted, id, "html").await);
    }

    #[tokio::test]
    async fn private_report_warns_on_scope_mismatch_without_changing_public_row_counts() {
        let tmp = tempfile::TempDir::new().unwrap();
        let client = Client::builder().build().unwrap();
        let app =
            router(AppState::new(Vec::new(), client, 16).with_scans_dir(tmp.path().to_owned()));
        let mut scan = persisted_scan(
            "scope",
            1_000,
            vec![found_with_website("Local", "https://fixture.invalid")],
        );
        for (selected, interrupted, status, cancelled, unreturned) in [
            (1, false, "finished", 0, 0),
            (100, false, "incomplete", 0, 99),
            (100, true, "interrupted", 99, 0),
        ] {
            scan.site_count = selected;
            scan.interrupted = interrupted;
            tokio::fs::write(
                tmp.path().join("scope.json"),
                serde_json::to_vec(&scan).unwrap(),
            )
            .await
            .unwrap();
            let report: serde_json::Value =
                serde_json::from_str(&report_body(&app, "scope", "json").await).unwrap();
            assert_eq!(report["schema_version"], 6);
            assert_eq!(report["summary"]["total"], 1);
            assert_eq!(
                report["execution"],
                serde_json::json!({
                    "selected": selected, "completed": 1, "unresolved": 0,
                    "excluded": null, "status": status, "cancelled": cancelled, "unreturned": unreturned
                })
            );
            for format in ["markdown", "html"] {
                let private = report_body(&app, "scope", format).await;
                assert_eq!(private.contains("Incomplete scope"), status == "incomplete");
                assert_eq!(private.contains("Interrupted scan"), interrupted);
            }
            let public: serde_json::Value =
                serde_json::from_str(&report_body(&app, "scope", "json&redacted=true").await)
                    .unwrap();
            assert_eq!(
                public,
                serde_json::json!({
                    "redacted": true, "replayable": false, "total": 1,
                    "found": 1, "not_found": 0, "uncertain": 0
                })
            );
        }
    }

    #[tokio::test]
    async fn scan_report_accepts_legacy_file_without_request_context() {
        let tmp = tempfile::TempDir::new().unwrap();
        tokio::fs::write(
            tmp.path().join("legacy.json"),
            br#"{
                "scan_id":"legacy", "username":"alice", "site_count":0,
                "created_at_ms":1700000000000, "elapsed_ms":0, "outcomes":[],
                "summary":{"found":0,"not_found":0,"uncertain":0}
            }"#,
        )
        .await
        .unwrap();
        let client = Client::builder().build().unwrap();
        let app =
            router(AppState::new(Vec::new(), client, 16).with_scans_dir(tmp.path().to_owned()));
        let json: serde_json::Value =
            serde_json::from_str(&report_body(&app, "legacy", "json").await).unwrap();
        assert_eq!(json["summary"]["disabled_sites"], 0);
        assert!(json.get("disabled_sites").is_none());
        assert!(report_body(&app, "legacy", "html").await.contains("alice"));
        for format in ["json", "markdown", "html"] {
            let text = report_body(&app, "legacy", &format!("{format}&redacted=true")).await;
            assert!(!text.contains("alice") && !text.contains("legacy"));
            assert!(text.contains("redacted"));
        }
    }

    #[tokio::test]
    async fn start_scan_rejects_invalid_username() {
        let (app, _mock) = test_app().await;
        let resp = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"username":" bad "}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "invalid_username");
    }

    #[tokio::test]
    async fn start_then_poll_finishes_with_expected_counts() {
        let (app, _mock) = test_app().await;
        let resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"username":"alice"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        let scan_id = v["scan_id"].as_str().unwrap().to_owned();
        assert_eq!(v["site_count"], 2);

        // Poll until finished, max ~5s.
        for _ in 0..50 {
            tokio::time::sleep(Duration::from_millis(100)).await;
            let r = app
                .clone()
                .oneshot(
                    Request::builder()
                        .uri(format!("/api/scan/{scan_id}"))
                        .body(Body::empty())
                        .unwrap(),
                )
                .await
                .unwrap();
            assert_eq!(r.status(), StatusCode::OK);
            let body = to_bytes(r.into_body(), 16384).await.unwrap();
            let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
            if v["status"] == "finished" {
                assert_eq!(v["summary"]["found"], 1);
                assert_eq!(v["summary"]["not_found"], 1);
                assert_eq!(v["outcomes"].as_array().unwrap().len(), 2);
                return;
            }
        }
        panic!("scan did not finish within 5s");
    }

    #[tokio::test]
    async fn get_scan_404s_on_unknown_id() {
        let (app, _mock) = test_app().await;
        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scan/does-not-exist")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::NOT_FOUND);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "scan_not_found");
    }

    fn tagged_site(name: &str, base: &str, segment: &str, tags: &[&str]) -> Site {
        let mut s = site(name, base, segment);
        s.tags = tags.iter().map(|t| (*t).to_owned()).collect();
        s
    }

    #[test]
    fn filter_catalog_honours_only_exclude() {
        let sites = vec![
            site("GitHub", "http://x", "gh"),
            site("GitLab", "http://x", "gl"),
            site("Bitbucket", "http://x", "bb"),
        ];
        let only = StartScanRequest {
            only: vec!["git".into()],
            ..Default::default()
        };
        let names: Vec<_> = filter_catalog(&sites, &only)
            .into_iter()
            .map(|s| s.name)
            .collect();
        assert_eq!(names, vec!["GitHub", "GitLab"]);

        let exclude = StartScanRequest {
            exclude: vec!["lab".into()],
            ..Default::default()
        };
        let names: Vec<_> = filter_catalog(&sites, &exclude)
            .into_iter()
            .map(|s| s.name)
            .collect();
        assert_eq!(names, vec!["GitHub", "Bitbucket"]);
    }

    #[test]
    fn filter_catalog_honours_tags_and_nsfw() {
        let sites = vec![
            tagged_site("A", "http://x", "a", &["social"]),
            tagged_site("B", "http://x", "b", &["dev"]),
            tagged_site("C", "http://x", "c", &["social", "nsfw"]),
            tagged_site("D", "http://x", "d", &[]),
        ];
        let only_social = StartScanRequest {
            tag: vec!["social".into()],
            ..Default::default()
        };
        // C has `nsfw` so default `nsfw=false` excludes it.
        let names: Vec<_> = filter_catalog(&sites, &only_social)
            .into_iter()
            .map(|s| s.name)
            .collect();
        assert_eq!(names, vec!["A"]);

        let with_nsfw = StartScanRequest {
            tag: vec!["social".into()],
            nsfw: true,
            ..Default::default()
        };
        let names: Vec<_> = filter_catalog(&sites, &with_nsfw)
            .into_iter()
            .map(|s| s.name)
            .collect();
        assert_eq!(names, vec!["A", "C"]);

        let exclude_dev = StartScanRequest {
            exclude_tag: vec!["dev".into()],
            ..Default::default()
        };
        // dev excluded → A, C (still no nsfw), D remain.
        let names: Vec<_> = filter_catalog(&sites, &exclude_dev)
            .into_iter()
            .map(|s| s.name)
            .collect();
        assert_eq!(names, vec!["A", "D"]);
    }

    #[test]
    fn filter_catalog_top_sorts_by_popularity() {
        let mut a = site("A", "http://x", "a");
        a.popularity = Some(3);
        let mut b = site("B", "http://x", "b");
        b.popularity = Some(1);
        let mut c = site("C", "http://x", "c");
        c.popularity = Some(2);
        let d = site("D", "http://x", "d"); // no rank
        let sites = vec![a, b, c, d];
        let req = StartScanRequest {
            top: Some(2),
            ..Default::default()
        };
        let names: Vec<_> = filter_catalog(&sites, &req)
            .into_iter()
            .map(|s| s.name)
            .collect();
        assert_eq!(names, vec!["B", "C"]);
    }

    #[test]
    fn filter_catalog_disabled_matches_use_same_filter() {
        let mut disabled = tagged_site("Threads", "http://x", "threads", &["social"]);
        disabled.disabled = true;
        disabled.disabled_reason = Some("Honest Limits".into());
        let sites = vec![site("GitHub", "http://x", "gh"), disabled];
        let req = StartScanRequest {
            only: vec!["threads".into()],
            tag: vec!["social".into()],
            ..Default::default()
        };

        let disabled = super::filter::disabled_matches(&sites, &req);
        assert_eq!(disabled.len(), 1);
        assert_eq!(disabled[0].name, "Threads");
    }

    #[tokio::test]
    async fn coverage_rejects_bad_bodies_without_expanding_the_selection() {
        let tmp = tempfile::tempdir().unwrap();
        let mock = MockServer::start().await;
        let state = AppState::new(
            vec![site("Fixture", &mock.uri(), "fixture")],
            Client::builder().build().unwrap(),
            1,
        )
        .with_scans_dir(tmp.path().to_owned());
        let app = router(state.clone());
        let json = Some("application/json");
        for (mime, raw) in [
            (None, "{}"),
            (Some("text/plain"), "{}"),
            (json, "{"),
            (json, "[]"),
            (json, "null"),
            (json, r#"{"top":"bad"}"#),
            (json, r#"{"top":50,"top":0}"#),
            (json, r#"{"toop":50}"#),
            (json, r#"{"filter":{"top":50}}"#),
            (json, r#"{"top":50,"tags":["private"]}"#),
            (json, r#"{"concurrency":0}"#),
        ] {
            let mut req = Request::post("/api/coverage");
            if let Some(mime) = mime {
                req = req.header(header::CONTENT_TYPE, mime);
            }
            let response = app
                .clone()
                .oneshot(req.body(Body::from(raw)).unwrap())
                .await
                .unwrap();
            assert_eq!(response.status(), StatusCode::BAD_REQUEST, "{raw}");
            assert_eq!(response.headers()[header::CONTENT_TYPE], "application/json");
            let bytes = to_bytes(response.into_body(), 1024).await.unwrap();
            assert_eq!(
                serde_json::from_slice::<serde_json::Value>(&bytes).unwrap(),
                serde_json::json!({"error":"invalid_filter","message":"invalid coverage filter"})
            );
        }
        assert!(mock.received_requests().await.unwrap().is_empty());
        assert!(state.scans.read().await.is_empty());
        assert!(std::fs::read_dir(tmp.path()).unwrap().next().is_none());
    }

    #[tokio::test]
    async fn coverage_preserves_known_inputs_without_changing_refilter() {
        use serde_json::json;

        let state = AppState::new(
            vec![tagged_site(
                "Fixture",
                "http://localhost",
                "fixture",
                &["test"],
            )],
            Client::builder().build().unwrap(),
            1,
        );
        let app = router(state);
        let route = "/api/coverage";
        let expected = scan_json(&app, route, Some(json!({})), StatusCode::OK).await;
        assert_eq!(expected["listed"], 1);
        let known = json!({
            "only":["Fixture"], "exclude":[], "tag":["test"], "exclude_tag":[],
            "top":null, "nsfw":false, "concurrency":2, "deadline_secs":1,
            "egress_names":["unused"]
        });
        assert_eq!(
            scan_json(&app, route, Some(known), StatusCode::OK).await,
            expected
        );
        let body = json!({"top": 50, "old_extra":true});
        let req: super::dto::RefilterRequest = serde_json::from_value(body).unwrap();
        assert_eq!(req.top, Some(50));
    }

    #[tokio::test]
    async fn history_io_error_returns_machine_code_without_private_path() {
        let file = tempfile::NamedTempFile::new().unwrap();
        let state = AppState::new(Vec::new(), Client::builder().build().unwrap(), 1)
            .with_scans_dir(file.path().to_owned());
        let error = scan_json(
            &router(state),
            "/api/scans",
            None,
            StatusCode::INTERNAL_SERVER_ERROR,
        )
        .await;
        assert_eq!(error["error"], "history_unavailable");
        assert_eq!(error["message"], "could not read saved scan history");
    }

    #[tokio::test]
    async fn coverage_respects_startup_scope_without_executing_or_saving() {
        use serde_json::json;

        let tmp = tempfile::tempdir().unwrap();
        let mock = MockServer::start().await;
        let mut open = tagged_site("PrivateOpen", &mock.uri(), "a", &["test"]);
        open.popularity = Some(3);
        let mut blocked = tagged_site("PrivateBlock", "http://example.invalid", "b", &["test"]);
        blocked.popularity = Some(2);
        let plain = tagged_site("PrivatePlain", &mock.uri(), "c", &["test"]);
        let outside = tagged_site("PrivateOther", &mock.uri(), "d", &["other"]);
        let mut parked = tagged_site("PrivateParked", &mock.uri(), "e", &["test"]);
        parked.disabled = true;
        let state = AppState::with_catalog(
            vec![open, blocked, plain],
            vec![outside, parked],
            Client::builder().build().unwrap(),
            16,
        )
        .with_scans_dir(tmp.path().to_owned());
        let app = router(state.clone());
        for (body, status, listed, ranked, unranked, above) in [
            (json!({"tag":["other"]}), "empty", 0, 0, 0, 0),
            (json!({"tag":["test"],"top":1}), "rank_empty", 0, 2, 1, 2),
            (json!({"tag":["test"],"top":2}), "all_blocked", 1, 2, 1, 1),
            (json!({"tag":["test"],"top":3}), "partial", 2, 2, 1, 0),
            (json!({"tag":["test"]}), "partial", 3, 2, 1, 0),
            (
                json!({"tag":["test"],"exclude":["PrivateBlock"]}),
                "unblocked",
                2,
                1,
                1,
                0,
            ),
        ] {
            let req = Request::post("/api/coverage")
                .header(header::CONTENT_TYPE, "application/json")
                .body(Body::from(body.to_string()))
                .unwrap();
            let response = app.clone().oneshot(req).await.unwrap();
            assert_eq!(response.status(), StatusCode::OK);
            let raw = to_bytes(response.into_body(), 4096).await.unwrap();
            let data: serde_json::Value = serde_json::from_slice(&raw).unwrap();
            assert_eq!(data["schema_version"], 2);
            assert_eq!(data["catalog"], "custom");
            assert_eq!(data["lineage"], "unknown");
            assert_eq!(data["unknown_upstream"], listed);
            assert_eq!(data["unknown_validation"], listed);
            assert_eq!(data["state"], status);
            assert_eq!(data["listed"], listed);
            assert_eq!(data["top"], body["top"]);
            assert_eq!(data["ranked"], ranked);
            assert_eq!(data["unranked"], unranked);
            assert_eq!(data["above_top"], above);
            assert!(data.get("execution").is_none());
            assert!(!data.to_string().contains("Private"));
        }
        assert!(mock.received_requests().await.unwrap().is_empty());
        assert!(state.scans.read().await.is_empty());
        assert!(std::fs::read_dir(tmp.path()).unwrap().next().is_none());
    }

    #[tokio::test]
    async fn start_scan_empty_filter_returns_disabled_matches() {
        let mock = MockServer::start().await;
        let mut disabled = site("Threads", &mock.uri(), "threads");
        disabled.disabled = true;
        disabled.disabled_reason = Some("Honest Limits: parked".to_owned());
        let client = Client::builder().build().unwrap();
        let state = AppState::with_catalog(Vec::new(), vec![disabled], client, 16);
        let resp = router(state)
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"username":"alice","only":["Threads"]}"#))
                    .unwrap(),
            )
            .await
            .unwrap();

        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "empty_site_filter");
        assert_eq!(v["message"], "no enabled sites match the requested filter");
        assert_eq!(v["disabled_matches"][0]["name"], "Threads");
    }

    #[tokio::test]
    async fn start_scan_with_tag_filter_only_runs_matching_sites() {
        let mock = MockServer::start().await;
        Mock::given(any())
            .and(path("/a/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&mock)
            .await;
        Mock::given(any())
            .and(path("/b/alice"))
            .respond_with(ResponseTemplate::new(404))
            .mount(&mock)
            .await;
        let sites = vec![
            tagged_site("A", &mock.uri(), "a", &["social"]),
            tagged_site("B", &mock.uri(), "b", &["dev"]),
        ];
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(sites, client, 16);
        let app = router(state);
        let resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"username":"alice","tag":["social"]}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["site_count"], 1);
    }

    #[tokio::test]
    async fn empty_filter_returns_bad_request() {
        let (app, _mock) = test_app().await;
        let resp = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(
                        r#"{"username":"alice","only":["definitely-not-a-site"]}"#,
                    ))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "empty_site_filter");
    }

    async fn scan_json(
        app: &Router,
        uri: &str,
        post: Option<serde_json::Value>,
        expected: StatusCode,
    ) -> serde_json::Value {
        let (request, body) = post.map_or_else(
            || (Request::builder().uri(uri), Body::empty()),
            |value| {
                (
                    Request::builder()
                        .uri(uri)
                        .method("POST")
                        .header(header::CONTENT_TYPE, "application/json"),
                    Body::from(value.to_string()),
                )
            },
        );
        let response = app
            .clone()
            .oneshot(request.body(body).unwrap())
            .await
            .unwrap();
        assert_eq!(response.status(), expected);
        serde_json::from_slice(&to_bytes(response.into_body(), 65536).await.unwrap()).unwrap()
    }

    async fn single_row_replay(app: &Router, id: &str) -> serde_json::Value {
        let response = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri(format!("/api/scan/{id}/stream"))
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        parse_replay(response.into_body()).await
    }

    async fn parse_replay(body: Body) -> serde_json::Value {
        let bytes = to_bytes(body, 65536).await.unwrap();
        let stream = std::str::from_utf8(&bytes).unwrap();
        let events = stream.trim().split("\n\n").collect::<Vec<_>>();
        assert_eq!(events.len(), 3);
        let row: serde_json::Value =
            serde_json::from_str(events[1].strip_prefix("event: outcome\ndata: ").unwrap())
                .unwrap();
        let done: serde_json::Value =
            serde_json::from_str(events[2].strip_prefix("event: done\ndata: ").unwrap()).unwrap();
        assert_eq!(done["outcomes"], serde_json::json!([row]));
        done
    }

    #[tokio::test]
    async fn live_subscriber_drains_original_while_reconnect_gets_new_revision() {
        let state = AppState::new(Vec::new(), Client::builder().build().unwrap(), 2);
        let id = ScanId::new();
        let handle = ScanHandle::new("fixture", 1, 1);
        assert!(state.insert_scan(id.clone(), handle.clone()).await);
        let app = router(state);
        let response = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri(format!("/api/scan/{id}/stream"))
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        let mut original = outcome("A", MatchKind::Found);
        original.refresh_confidence();
        handle.extend_outcomes(vec![original.clone()]).await;
        let finished = crate::FinishedScan::from_outcomes("fixture", vec![original], 1);
        let base = handle
            .snapshot_for_storage(id.clone(), finished.clone())
            .revision();
        handle.publish(finished).await;
        handle
            .replace_outcome(id.clone(), &base, outcome("A", MatchKind::NotFound))
            .await
            .unwrap();
        // The original connection was created before publication but has
        // not polled its body until after the retry completed.
        let first = parse_replay(response.into_body()).await;
        let latest = single_row_replay(&app, id.as_str()).await;
        assert_eq!(first["storage_status"], "ephemeral");
        assert_eq!(first["revision"], base);
        assert_eq!(first["summary"]["found"], 1);
        assert_ne!(latest["revision"], base);
        assert_eq!(latest["summary"]["not_found"], 1);
    }

    #[tokio::test]
    async fn failed_storage_keeps_snapshot_and_export() {
        let tmp = tempfile::tempdir().unwrap();
        let file = tmp.path().join("not-a-directory");
        std::fs::write(&file, "untouched").unwrap();
        let mock = MockServer::start().await;
        Mock::given(any())
            .respond_with(ResponseTemplate::new(200))
            .mount(&mock)
            .await;
        let state = AppState::new(
            vec![site("A", &mock.uri(), "a")],
            Client::builder().build().unwrap(),
            2,
        )
        .with_scans_dir(file.clone());
        let app = router(state);
        let id = start_and_wait(&app, "alice").await;
        let uri = format!("/api/scan/{id}");
        let current = scan_json(&app, &uri, None, StatusCode::OK).await;
        let replay = single_row_replay(&app, &id).await;
        assert_eq!(current["storage_status"], "write_failed");
        assert_eq!(replay["storage_status"], "write_failed");
        assert_eq!(replay["revision"], current["revision"]);
        let report = scan_json(&app, &format!("{uri}/report"), None, StatusCode::OK).await;
        assert_eq!(report["summary"]["found"], 1);
        assert_eq!(std::fs::read_to_string(file).unwrap(), "untouched");
    }

    #[tokio::test]
    async fn web_filters_and_retries_stay_inside_startup_and_selected_sites() {
        use serde_json::json;
        let mock = MockServer::start().await;
        Mock::given(any())
            .respond_with(ResponseTemplate::new(200))
            .mount(&mock)
            .await;
        let mut parked = site("Local Parked", &mock.uri(), "parked");
        parked.disabled = true;
        let mut hidden = site("Outside Parked", &mock.uri(), "hidden");
        hidden.disabled = true;
        let registry = vec![
            site("Local First", &mock.uri(), "first"),
            site("Local Second", &mock.uri(), "second"),
            site("Outside", &mock.uri(), "outside"),
            parked,
            hidden,
        ];
        let startup = adler_core::SiteFilter {
            include: vec!["Local".into()],
            ..Default::default()
        };
        let app = router(AppState::with_catalog(
            startup.apply(&registry),
            startup.apply_including_disabled(&registry),
            Client::builder().build().unwrap(),
            4,
        ));
        let listing = scan_json(&app, "/api/sites", None, StatusCode::OK).await;
        assert_eq!(listing["sites"].as_array().unwrap().len(), 2);
        assert_eq!(listing["disabled"].as_array().unwrap().len(), 1);
        assert_eq!(listing["disabled"][0]["name"], "Local Parked");
        assert!(!listing.to_string().contains("Outside"));
        let disjoint = scan_json(
            &app,
            "/api/scan",
            Some(json!({
                "username":"fixture", "only":["Outside"], "nsfw":true
            })),
            StatusCode::BAD_REQUEST,
        )
        .await;
        assert_eq!(disjoint["error"], "empty_site_filter");
        assert!(!disjoint.to_string().contains("Outside"));
        assert!(mock.received_requests().await.unwrap().is_empty());

        let selected = scan_json(
            &app,
            "/api/scan",
            Some(json!({
                "username":"fixture", "only":["First", "Outside"]
            })),
            StatusCode::OK,
        )
        .await;
        assert_eq!(selected["site_count"], 1);
        let id = selected["scan_id"].as_str().unwrap();
        wait_for_finished_scan(&app, id).await;
        let uri = format!("/api/scan/{id}");
        let before = scan_json(&app, &uri, None, StatusCode::OK).await;
        assert_eq!(before["outcomes"][0]["site"], "Local First");
        for (name, error) in [
            ("Local Second", "invalid_retry_row"),
            ("Outside", "site_not_in_catalog"),
            ("Local Parked", "site_not_in_catalog"),
        ] {
            let rejected = scan_json(
                &app,
                &format!("{uri}/retry"),
                Some(json!({"site":name})),
                StatusCode::BAD_REQUEST,
            )
            .await;
            assert_eq!(rejected["error"], error);
        }
        let after = scan_json(&app, &uri, None, StatusCode::OK).await;
        assert_eq!(before["revision"], after["revision"]);
        let requests = mock.received_requests().await.unwrap();
        assert_eq!(requests.len(), 1);
        assert_eq!(requests[0].url.path(), "/first/fixture");
    }

    #[tokio::test]
    async fn web_disabled_only_catalog_cannot_retry_a_previously_enabled_site() {
        use serde_json::json;
        let tmp = tempfile::tempdir().unwrap();
        let mock = MockServer::start().await;
        let mut parked = site("Parked", &mock.uri(), "parked");
        parked.disabled = true;
        let previous = persisted_scan("previous", 1, vec![outcome("Parked", MatchKind::Found)]);
        crate::persist::save(tmp.path(), &previous).await.unwrap();
        let app = router(
            AppState::new(vec![parked], Client::builder().build().unwrap(), 4)
                .with_scans_dir(tmp.path().to_owned()),
        );
        let listing = scan_json(&app, "/api/sites", None, StatusCode::OK).await;
        assert_eq!(listing["sites"], json!([]));
        assert_eq!(listing["disabled"][0]["name"], "Parked");
        let error = scan_json(
            &app,
            "/api/scan/previous/retry",
            Some(json!({"site":"Parked"})),
            StatusCode::BAD_REQUEST,
        )
        .await;
        assert_eq!(error["error"], "site_not_in_catalog");
        assert!(mock.received_requests().await.unwrap().is_empty());
    }

    #[tokio::test]
    async fn web_retry_rejects_a_reused_name_with_different_provenance_or_destination() {
        let tmp = tempfile::tempdir().unwrap();
        let mock = MockServer::start().await;
        let mut row = outcome("Shared", MatchKind::Found);
        let custom = persisted_scan("custom", 1, vec![row.clone()]);
        crate::persist::save(tmp.path(), &custom).await.unwrap();
        row.url = format!("{}/custom/alice", mock.uri());
        row.provenance = Some(adler_core::provenance::RuleProvenance {
            site_id: "fixture".into(),
            rule_revision: "old".into(),
        });
        let previous = persisted_scan("previous", 1, vec![row]);
        crate::persist::save(tmp.path(), &previous).await.unwrap();
        let app = router(
            AppState::new(
                vec![site("Shared", &mock.uri(), "custom")],
                Client::builder().build().unwrap(),
                4,
            )
            .with_scans_dir(tmp.path().to_owned()),
        );
        for id in ["custom", "previous"] {
            let error = scan_json(
                &app,
                &format!("/api/scan/{id}/retry"),
                Some(serde_json::json!({"site":"Shared"})),
                StatusCode::BAD_REQUEST,
            )
            .await;
            assert_eq!(error["error"], "retry_rule_mismatch");
        }
        assert!(mock.received_requests().await.unwrap().is_empty());
    }

    #[tokio::test]
    async fn retry_is_visible_in_replay_and_restart_and_rejects_stale_bases() {
        let tmp = tempfile::tempdir().unwrap();
        let mock = MockServer::start().await;
        Mock::given(any())
            .respond_with(ResponseTemplate::new(404))
            .up_to_n_times(1)
            .mount(&mock)
            .await;
        Mock::given(any())
            .respond_with(ResponseTemplate::new(200))
            .mount(&mock)
            .await;
        let state = AppState::new(
            vec![site("A", &mock.uri(), "a")],
            Client::builder()
                .min_request_interval(Duration::ZERO)
                .build()
                .unwrap(),
            2,
        )
        .with_scans_dir(tmp.path().to_owned());
        let app = router(state.clone());
        let id = start_and_wait(&app, "alice").await;
        let uri = format!("/api/scan/{id}");
        let retry_uri = format!("{uri}/retry");
        let before = single_row_replay(&app, &id).await;
        assert_eq!(before["storage_status"], "saved");
        assert_eq!(before["summary"]["not_found"], 1);
        let request = serde_json::json!({"site": "A", "revision": before["revision"]});
        let updated = scan_json(&app, &retry_uri, Some(request.clone()), StatusCode::OK).await;
        assert_ne!(before["revision"], updated["revision"]);
        assert_eq!(updated["outcome"]["kind"], "found");
        let conflict = scan_json(&app, &retry_uri, Some(request), StatusCode::CONFLICT).await;
        assert_eq!(conflict["error"], "revision_conflict");
        let replay = single_row_replay(&app, &id).await;
        let after = scan_json(&app, &uri, None, StatusCode::OK).await;
        assert_eq!(replay["revision"], updated["revision"]);
        assert_eq!(after["revision"], updated["revision"]);
        assert_eq!(after["outcomes"], replay["outcomes"]);
        assert_eq!(after["summary"]["found"], 1);
        let handle = state.get_scan(&id.clone().into()).await.unwrap();
        assert_eq!(handle.outcomes_snapshot().await[0].kind, MatchKind::Found);
        let restarted = router(
            AppState::new(Vec::new(), Client::builder().build().unwrap(), 2)
                .with_scans_dir(tmp.path().to_owned()),
        );
        assert_eq!(single_row_replay(&restarted, &id).await, replay);
        std::fs::remove_file(tmp.path().join(format!("{id}.json"))).unwrap();
        let missing = scan_json(&app, &uri, None, StatusCode::NOT_FOUND).await;
        assert_eq!(missing["error"], "scan_not_found");
    }

    #[tokio::test]
    async fn retry_flips_outcome_when_response_changes() {
        // First call returns 404 (one-shot via `up_to_n_times`); second
        // and later calls hit the longer-lived 200 mock that follows it.
        let mock = MockServer::start().await;
        Mock::given(any())
            .and(path("/a/alice"))
            .respond_with(ResponseTemplate::new(404))
            .up_to_n_times(1)
            .mount(&mock)
            .await;
        Mock::given(any())
            .and(path("/a/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&mock)
            .await;

        let sites = vec![site("A", &mock.uri(), "a")];
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(sites, client, 16);
        let app = router(state);

        let r = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"username":"alice"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        let body = to_bytes(r.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        let scan_id = v["scan_id"].as_str().unwrap().to_owned();

        // Wait for completion with NotFound for site A.
        let mut finished = false;
        for _ in 0..60 {
            tokio::time::sleep(Duration::from_millis(60)).await;
            let r = app
                .clone()
                .oneshot(
                    Request::builder()
                        .uri(format!("/api/scan/{scan_id}"))
                        .body(Body::empty())
                        .unwrap(),
                )
                .await
                .unwrap();
            let body = to_bytes(r.into_body(), 8192).await.unwrap();
            let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
            if v["status"] == "finished" {
                assert_eq!(v["summary"]["not_found"], 1);
                finished = true;
                break;
            }
        }
        assert!(finished, "scan did not finish");

        // Retry — should now hit the 200 mock and flip to found.
        let r = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/scan/{scan_id}/retry"))
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"site":"A"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(r.status(), StatusCode::OK);
        let body = to_bytes(r.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["outcome"]["site"], "A");
        assert_eq!(v["outcome"]["kind"], "found");

        // Persistent scan state reflects the new outcome.
        let r = app
            .oneshot(
                Request::builder()
                    .uri(format!("/api/scan/{scan_id}"))
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        let body = to_bytes(r.into_body(), 16384).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["summary"]["found"], 1);
        assert_eq!(v["summary"]["not_found"], 0);
    }

    #[tokio::test]
    async fn retry_404s_unknown_site_or_scan() {
        let (app, _mock) = test_app().await;
        // Unknown scan.
        let r = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan/nope/retry")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"site":"A"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(r.status(), StatusCode::NOT_FOUND);

        // Start a scan, then ask to retry a site that isn't in the catalog.
        let r = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"username":"alice"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        let body = to_bytes(r.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        let scan_id = v["scan_id"].as_str().unwrap().to_owned();
        let r = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/scan/{scan_id}/retry"))
                    .header(header::CONTENT_TYPE, "application/json")
                    .body(Body::from(r#"{"site":"NoSuch"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(r.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(r.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "site_not_in_catalog");
    }

    #[tokio::test]
    async fn list_scans_returns_newest_first() {
        let (app, _mock) = test_app().await;
        // Kick off two scans.
        for _ in 0..2 {
            let r = app
                .clone()
                .oneshot(
                    Request::builder()
                        .method("POST")
                        .uri("/api/scan")
                        .header(header::CONTENT_TYPE, "application/json")
                        .body(Body::from(r#"{"username":"alice"}"#))
                        .unwrap(),
                )
                .await
                .unwrap();
            assert_eq!(r.status(), StatusCode::OK);
            // Yield so SystemTime moves forward between insertions.
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scans")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        let arr = v.as_array().unwrap();
        assert_eq!(arr.len(), 2);
        assert!(
            arr[0]["started_at_ms"].as_u64() >= arr[1]["started_at_ms"].as_u64(),
            "scans must be newest-first",
        );
    }

    #[tokio::test]
    async fn diff_scans_returns_persisted_scan_diff() {
        let tmp = tempfile::TempDir::new().unwrap();
        let previous = persisted_scan(
            "old",
            1_000,
            vec![
                outcome("GitHub", MatchKind::Found),
                outcome("Reddit", MatchKind::Found),
                outcome("Mastodon", MatchKind::NotFound),
            ],
        );
        let current = persisted_scan(
            "new",
            2_000,
            vec![
                outcome("GitHub", MatchKind::Found),
                outcome("Reddit", MatchKind::NotFound),
                outcome("Mastodon", MatchKind::Found),
            ],
        );
        crate::persist::save(tmp.path(), &previous).await.unwrap();
        crate::persist::save(tmp.path(), &current).await.unwrap();

        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16).with_scans_dir(tmp.path().to_owned());
        let app = router(state);

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scans/old/diff/new")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["from_scan_id"], "old");
        assert_eq!(v["to_scan_id"], "new");
        assert_eq!(v["added_found"][0]["site"], "Mastodon");
        assert_eq!(v["removed_found"][0]["site"], "Reddit");
        assert_eq!(v["verdict_changes"].as_array().unwrap().len(), 2);
    }

    #[tokio::test]
    async fn live_done_matches_reconnect_with_history_and_keeps_original_revision() {
        let tmp = tempfile::TempDir::new().unwrap();
        let row = found_with_website("Fixture", "https://fixture.invalid");
        for (key, time) in [("first", 1), ("second", 2)] {
            crate::persist::save(tmp.path(), &persisted_scan(key, time, vec![row.clone()]))
                .await
                .unwrap();
        }
        let state = AppState::new(Vec::new(), Client::builder().build().unwrap(), 16)
            .with_scans_dir(tmp.path().to_owned());
        let id = ScanId::new();
        let handle = ScanHandle::new("alice", 1, 1);
        handle.extend_outcomes(vec![row]).await;
        state.insert_scan(id.clone(), handle.clone()).await;
        let app = router(state.clone());
        let subscribe = || {
            app.clone().oneshot(
                Request::builder()
                    .uri(format!("/api/scan/{id}/stream"))
                    .body(Body::empty())
                    .unwrap(),
            )
        };
        let active = subscribe().await.unwrap();
        crate::scan::worker(
            handle,
            state.client.clone(),
            Vec::new().into(),
            adler_core::Username::new("alice").unwrap(),
            adler_core::ExecutorOptions::default(),
            Some(crate::scan::PersistContext {
                scan_id: id.clone(),
                dir: state.scans_dir.unwrap(),
            }),
        )
        .await;
        let mut terminals = Vec::new();
        for response in [active, subscribe().await.unwrap()] {
            let bytes = to_bytes(response.into_body(), 65536).await.unwrap();
            let (_, data) = std::str::from_utf8(&bytes)
                .unwrap()
                .split_once("event: done\ndata: ")
                .unwrap();
            terminals.push(serde_json::from_str::<serde_json::Value>(data).unwrap());
        }
        assert_eq!(terminals[0], terminals[1]);
        let raw = crate::history_store::read_scan(tmp.path(), id.as_str()).unwrap();
        assert_eq!(terminals[0]["revision"], raw.revision());
        assert!(
            terminals[0]["outcomes"][0]["confidence"]["reasons"]
                .as_array()
                .unwrap()
                .iter()
                .any(|r| r["kind"] == "historical_consistency" && r["count"] == 2)
        );
    }

    #[tokio::test]
    async fn get_scan_from_persisted_dir_applies_historical_confidence_overlay() {
        let tmp = tempfile::TempDir::new().unwrap();
        let older = persisted_scan(
            "older",
            1_000,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let previous = persisted_scan(
            "previous",
            2_000,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let current = persisted_scan(
            "current",
            3_000,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        crate::persist::save(tmp.path(), &older).await.unwrap();
        crate::persist::save(tmp.path(), &previous).await.unwrap();
        crate::persist::save(tmp.path(), &current).await.unwrap();

        let raw_before = tokio::fs::read(tmp.path().join("current.json"))
            .await
            .unwrap();
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16).with_scans_dir(tmp.path().to_owned());
        let app = router(state);

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scan/current")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();

        let reasons = v["outcomes"][0]["confidence"]["reasons"]
            .as_array()
            .unwrap();
        assert!(
            reasons.iter().any(|reason| {
                reason["kind"] == "historical_consistency" && reason["count"] == 2
            })
        );
        let raw_after = tokio::fs::read(tmp.path().join("current.json"))
            .await
            .unwrap();
        assert_eq!(raw_before, raw_after);
    }

    #[tokio::test]
    async fn scan_report_returns_json_markdown_and_html_from_persisted_scan() {
        let tmp = tempfile::TempDir::new().unwrap();
        let current = persisted_scan(
            "scan123",
            3_000,
            vec![
                found_with_website("GitHub", "https://alice.dev"),
                found_with_website("GitLab", "https://alice.dev"),
            ],
        );
        crate::persist::save(tmp.path(), &current).await.unwrap();

        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16).with_scans_dir(tmp.path().to_owned());
        let app = router(state);

        let json_resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri("/api/scan/scan123/report")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(json_resp.status(), StatusCode::OK);
        assert_eq!(
            json_resp.headers()[header::CONTENT_TYPE],
            "application/json"
        );
        let json_body = to_bytes(json_resp.into_body(), 65536).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&json_body).unwrap();
        assert_eq!(json["username"], "alice");
        assert_eq!(json["identity_clusters"][0]["id"], "identity-0001");
        assert_eq!(json["evidence_table"].as_array().unwrap().len(), 2);

        let markdown_resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri("/api/scan/scan123/report?format=markdown")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(markdown_resp.status(), StatusCode::OK);
        assert_eq!(
            markdown_resp.headers()[header::CONTENT_TYPE],
            "text/markdown; charset=utf-8"
        );
        let markdown = String::from_utf8(
            to_bytes(markdown_resp.into_body(), 65536)
                .await
                .unwrap()
                .to_vec(),
        )
        .unwrap();
        assert!(markdown.contains("# Adler investigation report: alice"));
        assert!(markdown.contains("identity-0001"));

        let html_resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scan/scan123/report?format=html")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(html_resp.status(), StatusCode::OK);
        assert_eq!(
            html_resp.headers()[header::CONTENT_TYPE],
            "text/html; charset=utf-8"
        );
        let html = String::from_utf8(
            to_bytes(html_resp.into_body(), 65536)
                .await
                .unwrap()
                .to_vec(),
        )
        .unwrap();
        assert!(html.contains("<!doctype html>"));
        assert!(html.contains("<h2>Identity Clusters</h2>"));
        assert!(!html.contains("<script"));
    }

    #[tokio::test]
    async fn scan_report_supports_finished_in_memory_scan() {
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16);
        let scan_id = ScanId::from("live".to_owned());
        let handle = ScanHandle::new("alice", 1, 16);
        handle
            .publish(crate::scan::FinishedScan::from_outcomes(
                "alice",
                vec![found_with_website("GitHub", "https://alice.dev")],
                20,
            ))
            .await;
        state.insert_scan(scan_id, handle).await;
        let app = router(state);

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scan/live/report")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 65536).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["username"], "alice");
        assert_eq!(json["summary"]["found"], 1);
        assert_eq!(json["found_accounts"][0]["site"], "GitHub");
    }

    #[tokio::test]
    async fn scan_report_rejects_running_unknown_and_invalid_format() {
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16);
        state
            .insert_scan(
                ScanId::from("running".to_owned()),
                ScanHandle::new("alice", 1, 16),
            )
            .await;
        let app = router(state);

        let running = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri("/api/scan/running/report")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(running.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(running.into_body(), 1024).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["error"], "scan_not_finished");

        let unknown = app
            .clone()
            .oneshot(
                Request::builder()
                    .uri("/api/scan/missing/report")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(unknown.status(), StatusCode::NOT_FOUND);
        let body = to_bytes(unknown.into_body(), 1024).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["error"], "scan_not_found");

        let invalid_format = app
            .oneshot(
                Request::builder()
                    .uri("/api/scan/running/report?format=pdf")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(invalid_format.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(invalid_format.into_body(), 1024).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["error"], "invalid_report_format");
    }

    #[tokio::test]
    async fn scan_report_derives_clusters_from_legacy_persisted_scan() {
        let tmp = tempfile::TempDir::new().unwrap();
        let outcomes = vec![
            found_with_website("GitHub", "https://alice.dev"),
            found_with_website("GitLab", "https://alice.dev"),
        ];
        let legacy = serde_json::json!({
            "schema_version": 1,
            "scan_id": "legacy",
            "username": "alice",
            "site_count": 2,
            "created_at_ms": 3_000,
            "summary": { "found": 2, "not_found": 0, "uncertain": 0 },
            "outcomes": outcomes,
            "elapsed_ms": 20
        });
        tokio::fs::write(
            tmp.path().join("legacy.json"),
            serde_json::to_vec_pretty(&legacy).unwrap(),
        )
        .await
        .unwrap();

        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16).with_scans_dir(tmp.path().to_owned());
        let app = router(state);

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scan/legacy/report")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 65536).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(json["identity_clusters"][0]["id"], "identity-0001");
        assert_eq!(json["summary"]["identity_clusters"], 1);
    }

    #[tokio::test]
    async fn scan_report_applies_historical_overlay_without_rewriting_json() {
        let tmp = tempfile::TempDir::new().unwrap();
        let older = persisted_scan(
            "older",
            1_000,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let previous = persisted_scan(
            "previous",
            2_000,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let current = persisted_scan(
            "current",
            3_000,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        crate::persist::save(tmp.path(), &older).await.unwrap();
        crate::persist::save(tmp.path(), &previous).await.unwrap();
        crate::persist::save(tmp.path(), &current).await.unwrap();

        let raw_before = tokio::fs::read(tmp.path().join("current.json"))
            .await
            .unwrap();
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16).with_scans_dir(tmp.path().to_owned());
        let app = router(state);

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scan/current/report")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 65536).await.unwrap();
        let json: serde_json::Value = serde_json::from_slice(&body).unwrap();
        let reasons = json["found_accounts"][0]["confidence"]["reasons"]
            .as_array()
            .unwrap();
        assert!(
            reasons.iter().any(|reason| {
                reason["kind"] == "historical_consistency" && reason["count"] == 2
            })
        );
        let raw_after = tokio::fs::read(tmp.path().join("current.json"))
            .await
            .unwrap();
        assert_eq!(raw_before, raw_after);
    }

    #[tokio::test]
    async fn scan_timeline_returns_persisted_username_history() {
        let tmp = tempfile::TempDir::new().unwrap();
        let previous = persisted_scan("old", 1_000, vec![outcome("GitHub", MatchKind::Found)]);
        let current = persisted_scan("new", 2_000, vec![outcome("GitHub", MatchKind::NotFound)]);
        let mut unrelated = persisted_scan("bob", 3_000, vec![outcome("GitHub", MatchKind::Found)]);
        unrelated.username = "bob".into();
        crate::persist::save(tmp.path(), &previous).await.unwrap();
        crate::persist::save(tmp.path(), &current).await.unwrap();
        crate::persist::save(tmp.path(), &unrelated).await.unwrap();

        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16).with_scans_dir(tmp.path().to_owned());
        let app = router(state);

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scans/timeline/alice")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 4096).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["username"], "alice");
        assert_eq!(v["scan_count"], 2);
        assert_eq!(v["from_ms"], 1_000);
        assert_eq!(v["to_ms"], 2_000);
        assert_eq!(v["profiles"][0]["site"], "GitHub");
        assert_eq!(v["profiles"][0]["present_in_latest"], false);
        assert_eq!(v["events"][0]["kind"], "first_seen");
        assert_eq!(v["events"][1]["kind"], "disappeared");
    }

    #[tokio::test]
    async fn scan_timeline_rejects_invalid_username() {
        let (app, _mock) = test_app().await;

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scans/timeline/bad%20space")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "invalid_username");
    }

    #[tokio::test]
    async fn scan_timeline_returns_requested_username_when_empty() {
        let (app, _mock) = test_app().await;

        let resp = app
            .oneshot(
                Request::builder()
                    .uri("/api/scans/timeline/absent")
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["username"], "absent");
        assert_eq!(v["scan_count"], 0);
        assert!(v.get("profiles").is_none());
        assert!(v.get("events").is_none());
    }

    #[tokio::test]
    async fn diff_scans_rejects_running_scan() {
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(Vec::new(), client, 16);
        let running_id = ScanId::from("running".to_owned());
        state
            .insert_scan(running_id.clone(), ScanHandle::new("alice", 0, 16))
            .await;
        let app = router(state);

        let resp = app
            .oneshot(
                Request::builder()
                    .uri(format!("/api/scans/{running_id}/diff/missing"))
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "scan_not_finished");
    }

    #[tokio::test]
    async fn refilter_404s_unknown_scan() {
        let (app, _mock) = test_app().await;
        let resp = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan/does-not-exist/refilter")
                    .header("content-type", "application/json")
                    .body(Body::from(r"{}"))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::NOT_FOUND);
    }

    #[tokio::test]
    async fn refilter_rejects_finished_scan() {
        // Start a scan, wait for it to finish naturally (both sites
        // resolve from the mock instantly), then refilter — must
        // return 400 scan_finished.
        let (app, _mock) = test_app().await;
        let id = start_and_wait(&app, "alice").await;
        let resp = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/scan/{id}/refilter"))
                    .header("content-type", "application/json")
                    .body(Body::from(r#"{"only":["A"]}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "scan_finished");
    }

    #[tokio::test]
    async fn refilter_rejects_empty_filter() {
        let (app, _mock) = test_app().await;
        let id = start_and_wait(&app, "alice").await;
        // Even with a finished predecessor, the empty-filter check
        // would fire before scan_finished — but here we get
        // scan_finished first. Use the live router with a custom
        // handle to actually exercise empty_site_filter. We instead
        // construct a fake running scan by inserting a never-ending
        // handle directly into AppState.
        let _ = id;
        let mock = MockServer::start().await;
        let sites = vec![site("A", &mock.uri(), "a"), site("B", &mock.uri(), "b")];
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let state = AppState::new(sites, client, 16);
        let prev_id = ScanId::new();
        let handle = ScanHandle::new("bob", 2, 16);
        state.insert_scan(prev_id.clone(), handle).await;
        let app = router(state);
        let resp = app
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/scan/{prev_id}/refilter"))
                    .header("content-type", "application/json")
                    // `only=Z` matches no site in the catalog (`A`, `B`).
                    .body(Body::from(r#"{"only":["Z"]}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::BAD_REQUEST);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["error"], "empty_site_filter");
    }

    #[tokio::test]
    async fn refilter_carries_overlap_and_returns_fresh_id() {
        // Synthesize a "running" predecessor whose handle already has
        // an outcome recorded for site A. Refiltering to `only=A`
        // means the new scan should carry A over (1 outcome) and have
        // 0 sites left to probe.
        let mock = MockServer::start().await;
        let sites = vec![site("A", &mock.uri(), "a"), site("B", &mock.uri(), "b")];
        let client = Client::builder()
            .timeout(Duration::from_secs(2))
            .min_request_interval(Duration::ZERO)
            .build()
            .unwrap();
        let tmp = tempfile::tempdir().unwrap();
        let state = AppState::new(sites, client, 16).with_scans_dir(tmp.path().to_owned());

        let prev_id = ScanId::new();
        let handle = ScanHandle::new("bob", 2, 16);
        // Match a live result, including the score recomputed on reload.
        let mut carried = adler_core::CheckOutcome {
            provenance: None,
            site: "A".to_owned(),
            url: "https://a.test/bob".to_owned(),
            kind: adler_core::MatchKind::Found,
            reason: None,
            elapsed_ms: 12,
            evidence: Vec::new(),
            enrichment: std::collections::BTreeMap::new(),
            profile_evidence: Vec::new(),
            confidence: adler_core::ConfidenceScore::default(),
            transport: None,
            escalations: 0,
        };
        carried.refresh_confidence();
        handle.extend_outcomes(vec![carried]).await;
        state.insert_scan(prev_id.clone(), handle).await;
        let app = router(state.clone());

        let resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri(format!("/api/scan/{prev_id}/refilter"))
                    .header("content-type", "application/json")
                    .body(Body::from(r#"{"only":["A"]}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        assert_eq!(v["carried_outcomes"], 1);
        assert_eq!(v["site_count"], 1);
        assert_eq!(v["derived_from"].as_str().unwrap(), prev_id.as_str());
        let new_id = v["scan_id"].as_str().unwrap();
        assert_ne!(new_id, prev_id.as_str(), "new scan must have a fresh id");

        // The successor handle should hold the carried-over outcome
        // already, even before the spawn task gets a chance to run.
        let new_handle = state
            .get_scan(&ScanId::from(new_id.to_owned()))
            .await
            .expect("new handle registered");
        let snap = new_handle.outcomes_snapshot().await;
        assert_eq!(snap.len(), 1);
        assert_eq!(snap[0].site, "A");
        assert_eq!(
            snap[0].confidence.origin,
            adler_core::ObservationOrigin::Reused
        );

        let live = refilter_events(app, new_id).await;
        let finished = new_handle.finished().await.unwrap();
        let mut expected = serde_json::to_value(finished.clone()).unwrap();
        expected["revision"] = serde_json::json!(
            new_handle
                .snapshot_for_storage(new_id.to_owned().into(), finished)
                .revision()
        );
        expected["storage_status"] = serde_json::json!("saved");
        expected["undated"] = serde_json::json!(false);
        expected["summary_mismatch"] = serde_json::json!(false);
        expected["execution"] = serde_json::json!({"selected":1, "excluded":1, "completed":1,
            "unresolved":0, "cancelled":0, "unreturned":0, "status":"finished"});
        assert_eq!(live, expected);
        let restarted = AppState::new(Vec::new(), Client::builder().build().unwrap(), 16)
            .with_scans_dir(tmp.path().to_owned());
        assert_eq!(refilter_events(router(restarted), new_id).await, live);
    }

    async fn refilter_events(app: Router, id: &str) -> serde_json::Value {
        let response = app
            .oneshot(
                Request::builder()
                    .uri(format!("/api/scan/{id}/stream"))
                    .body(Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(response.status(), StatusCode::OK);
        let bytes = tokio::time::timeout(
            Duration::from_secs(5),
            to_bytes(response.into_body(), 65536),
        )
        .await
        .unwrap()
        .unwrap();
        let stream = std::str::from_utf8(&bytes).unwrap();
        let mut events = stream.trim().split("\n\n");
        let mut read = |name: &str| -> serde_json::Value {
            let record = events.next().unwrap();
            let payload = record
                .strip_prefix(&format!("event: {name}\ndata: "))
                .unwrap();
            serde_json::from_str(payload).unwrap()
        };
        assert_eq!(read("start")["username"], "bob");
        let row = read("outcome");
        assert_eq!(row["site"], "A");
        assert_eq!(row["kind"], "found");
        let done = read("done");
        assert!(events.next().is_none());
        assert_eq!(done["outcomes"], serde_json::json!([row]));
        assert_eq!(done["summary"]["found"], 1);
        done
    }

    /// Test helper: start a scan and wait for it to finish. Returns
    /// the scan id as a string.
    async fn start_and_wait(app: &Router, username: &str) -> String {
        let resp = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header("content-type", "application/json")
                    .body(Body::from(
                        serde_json::json!({"username": username}).to_string(),
                    ))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        let body = to_bytes(resp.into_body(), 1024).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
        let id = v["scan_id"].as_str().unwrap().to_owned();
        wait_for_finished_scan(app, &id).await;
        id
    }

    async fn wait_for_finished_scan(app: &Router, id: &str) {
        // Poll status until finished (test mocks resolve instantly).
        for _ in 0..50 {
            let r = app
                .clone()
                .oneshot(
                    Request::builder()
                        .uri(format!("/api/scan/{id}"))
                        .body(Body::empty())
                        .unwrap(),
                )
                .await
                .unwrap();
            let b = to_bytes(r.into_body(), 16384).await.unwrap();
            let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
            if v["status"] == "finished" {
                return;
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        panic!("scan {id} did not finish within ~1s");
    }

    #[tokio::test]
    async fn cancelled_scan_closes_live_and_late_streams_and_agrees_with_history() {
        use futures::StreamExt;
        let state = AppState::new(
            vec![site("A", "http://localhost", "a")],
            Client::builder().build().unwrap(),
            1,
        );
        let id = ScanId::new();
        let handle = ScanHandle::new("fixture", 2, 1);
        handle
            .extend_outcomes(vec![outcome("A", MatchKind::NotFound)])
            .await;
        state
            .admit(id.clone(), handle, None, Some(std::future::pending()))
            .await
            .unwrap();
        let app = router(state.clone());
        let busy = app
            .clone()
            .oneshot(
                Request::builder()
                    .method("POST")
                    .uri("/api/scan")
                    .header("content-type", "application/json")
                    .body(Body::from(r#"{"username":"fixture"}"#))
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(busy.status(), StatusCode::TOO_MANY_REQUESTS);
        let data = to_bytes(busy.into_body(), 1024).await.unwrap();
        let error: serde_json::Value = serde_json::from_slice(&data).unwrap();
        assert_eq!(error["error"], "scan_capacity");
        let get = |path: String| {
            app.clone()
                .oneshot(Request::builder().uri(path).body(Body::empty()).unwrap())
        };
        let subscribe = || get(format!("/api/scan/{id}/stream"));
        let mut live = subscribe().await.unwrap().into_body().into_data_stream();
        for name in ["start", "outcome"] {
            let bytes = live.next().await.unwrap().unwrap();
            assert!(std::str::from_utf8(&bytes).unwrap().contains(name));
        }
        assert!(futures::poll!(live.next()).is_pending());
        assert!(state.abort_scan(&id).await);
        let cancelled = scan_json(
            &app,
            &format!("/api/scan/{id}/report"),
            None,
            StatusCode::CONFLICT,
        )
        .await;
        assert_eq!(cancelled["error"], "scan_cancelled");
        let late = subscribe().await.unwrap().into_body().into_data_stream();
        let execution = serde_json::json!({"selected":2,"excluded":null,"completed":1,
            "unresolved":0,"cancelled":1,"unreturned":0,"status":"interrupted"});
        for mut stream in [live, late] {
            let body = tokio::time::timeout(Duration::from_secs(2), async {
                let mut text = String::new();
                while let Some(chunk) = stream.next().await {
                    text.push_str(std::str::from_utf8(&chunk.unwrap()).unwrap());
                }
                text
            })
            .await
            .unwrap();
            assert_eq!(body.matches("event: cancelled").count(), 1);
            let (_, data) = body.split_once("event: cancelled\ndata: ").unwrap();
            let terminal: serde_json::Value = serde_json::from_str(data).unwrap();
            assert_eq!(terminal["execution"], execution);
            assert_eq!(terminal["partial"].as_array().unwrap().len(), 1);
            assert!(!body.contains("event: done"));
        }
        for path in [format!("/api/scan/{id}"), "/api/scans".into()] {
            let response = get(path).await.unwrap();
            let body = to_bytes(response.into_body(), 8192).await.unwrap();
            let value: serde_json::Value = serde_json::from_slice(&body).unwrap();
            let row = value.get(0).unwrap_or(&value);
            assert_eq!(row["status"], "cancelled");
            assert_eq!(row["execution"], execution);
            assert!(row["summary"].is_null());
        }
    }
}
