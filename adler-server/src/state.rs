//! Shared application state: registry, sites cache, HTTP client, scans.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::Arc;

use adler_core::{Client, Registry, Site, SiteFilter};
use tokio::sync::RwLock;
use tokio::task::JoinHandle;

use crate::scan::{ScanHandle, ScanId};

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum AdmissionError {
    Full,
    PredecessorInactive,
}

/// State shared across all axum handlers.
///
/// Cheap to clone — every field is an [`Arc`] or a small primitive.
/// axum requires `State<T>` to be `Clone`, hence this design.
#[derive(Clone)]
pub struct AppState {
    /// Pre-filtered site list (registry + workspace flags applied at
    /// startup). Held as an `Arc<[Site]>` to avoid re-cloning the
    /// 2.5k-entry vector on every scan dispatch.
    pub sites: Arc<[Site]>,
    /// Source declared at startup, independent of the filtered membership.
    pub(crate) coverage_catalog: adler_core::CoverageCatalog,
    /// Startup-filtered catalogue including disabled/parked entries.
    /// Scan handlers use [`Self::sites`]; catalogue and error-diagnostic
    /// surfaces use this to explain why an otherwise matching site is not
    /// currently scannable.
    pub catalog: Arc<[Site]>,
    /// Shared HTTP client (connection pool, throttle, etc.).
    pub client: Arc<Client>,
    /// In-flight + recently-finished scans, keyed by ID.
    pub scans: Arc<RwLock<HashMap<ScanId, ScanHandle>>>,
    /// Running-scan task handles, keyed by [`ScanId`]. Lets the
    /// refilter endpoint cancel an in-flight scan via
    /// [`JoinHandle::abort`] before spawning a successor with the new
    /// filter. Entries are removed when their scan finishes naturally
    /// (the task's last act before returning) or when the eviction
    /// policy reaps them alongside the [`ScanHandle`].
    pub scan_tasks: Arc<RwLock<HashMap<ScanId, JoinHandle<()>>>>,
    /// Maximum number of scans retained in memory. Beyond this, the
    /// oldest finished scan is evicted on the next insertion (a tiny
    /// LRU — we never need more than ~dozens of recent scans in a
    /// human-driven web session).
    pub scan_capacity: usize,
    /// Directory where finished scans are persisted as JSON. `None`
    /// disables persistence (used by tests and ephemeral runs).
    pub scans_dir: Option<Arc<PathBuf>>,
}

impl AppState {
    /// Build initial state from a registry + a pre-built HTTP client.
    ///
    /// Disabled entries remain available for diagnostics only.
    /// Persistence is off by default —
    /// chain [`Self::with_scans_dir`] to enable.
    #[must_use]
    pub fn new(sites: Vec<Site>, client: Client, scan_capacity: usize) -> Self {
        Self::with_catalog(sites.clone(), sites, client, scan_capacity)
    }

    /// Build initial state with separate scan and catalogue views.
    /// Disabled entries are removed from `sites` even if the caller
    /// supplied a mixed list. Only `catalog` provides diagnostics.
    #[must_use]
    pub fn with_catalog(
        mut sites: Vec<Site>,
        catalog: Vec<Site>,
        client: Client,
        scan_capacity: usize,
    ) -> Self {
        sites.retain(|site| !site.disabled);
        Self {
            sites: Arc::from(sites.into_boxed_slice()),
            coverage_catalog: adler_core::CoverageCatalog::Custom,
            catalog: Arc::from(catalog.into_boxed_slice()),
            client: Arc::new(client),
            scans: Arc::new(RwLock::new(HashMap::new())),
            scan_tasks: Arc::new(RwLock::new(HashMap::new())),
            scan_capacity: scan_capacity.max(1),
            scans_dir: None,
        }
    }

    /// Convenience: build state from a [`Registry`] using the
    /// "no filter, NSFW excluded" default. The web UI exposes
    /// per-scan filters anyway, so the initial site list is the full
    /// non-NSFW set.
    #[must_use]
    pub fn from_registry(registry: &Registry, client: Client, scan_capacity: usize) -> Self {
        let filter = SiteFilter::default();
        let sites = registry.filter_with(&filter);
        let catalog = registry.matches_with(&filter);
        Self::with_catalog(sites, catalog, client, scan_capacity)
    }

    /// Enable on-disk persistence of finished scans under `dir`. Files
    /// are written as `<scan_id>.json` after each scan completes;
    /// startup reads them back so history survives server restarts.
    #[must_use]
    pub fn with_scans_dir(mut self, dir: PathBuf) -> Self {
        self.scans_dir = Some(Arc::new(dir));
        self
    }

    /// Insert a record without a worker (e.g. restored state). Returns
    /// false if the ID exists or all slots are occupied by active scans.
    pub async fn insert_scan(&self, id: ScanId, handle: ScanHandle) -> bool {
        self.admit(id, handle, None, None::<std::future::Pending<()>>)
            .await
            .is_ok()
    }

    /// Admit and spawn in one critical section. Lock order is scans,
    /// then tasks. There is no suspension between spawn and registration.
    #[allow(clippy::significant_drop_tightening)]
    pub(crate) async fn admit(
        &self,
        id: ScanId,
        handle: ScanHandle,
        predecessor: Option<&ScanId>,
        worker: Option<impl Future<Output = ()> + Send + 'static>,
    ) -> Result<(), AdmissionError> {
        let mut scans = self.scans.write().await;
        let mut tasks = self.scan_tasks.write().await;
        if scans.contains_key(&id) {
            return Err(AdmissionError::Full);
        }
        if let Some(prev) = predecessor {
            if !scans.get(prev).is_some_and(ScanHandle::cancel) {
                return Err(AdmissionError::PredecessorInactive);
            }
            Self::stop_task(&mut tasks, prev).await;
        }
        if scans.len() >= self.scan_capacity {
            let victim = scans
                .iter()
                .filter(|(_, scan)| scan.is_terminal())
                .min_by_key(|(_, scan)| scan.created_at_ms())
                .map(|(id, _)| id.clone())
                .ok_or(AdmissionError::Full)?;
            Self::stop_task(&mut tasks, &victim).await;
            scans.remove(&victim);
        }
        if let Some(work) = worker {
            let registry = Arc::downgrade(&self.scan_tasks);
            let task_id = id.clone();
            let owner = handle.clone();
            let task = tokio::spawn(async move {
                use futures::FutureExt;
                if std::panic::AssertUnwindSafe(work)
                    .catch_unwind()
                    .await
                    .is_err()
                {
                    tracing::error!(scan_id = %task_id, "scan worker panicked");
                }
                owner.retire();
                if let Some(registry) = registry.upgrade() {
                    registry.write().await.remove(&task_id);
                }
            });
            tasks.insert(id.clone(), task);
        }
        scans.insert(id, handle);
        Ok(())
    }

    /// Register an externally spawned task. Never detach a rejected task.
    pub async fn register_scan_task(&self, id: ScanId, task: JoinHandle<()>) {
        let scans = self.scans.read().await;
        let mut tasks = self.scan_tasks.write().await;
        if scans.get(&id).is_some_and(|scan| !scan.is_terminal()) && !tasks.contains_key(&id) {
            tasks.insert(id, task);
            return;
        }
        drop(tasks);
        drop(scans);
        task.abort();
        let _ = task.await;
    }

    /// Only release ownership of an already terminated task.
    pub async fn forget_scan_task(&self, id: &ScanId) {
        let mut tasks = self.scan_tasks.write().await;
        if tasks.get(id).is_some_and(JoinHandle::is_finished) {
            tasks.remove(id);
        }
    }

    async fn stop_task(tasks: &mut HashMap<ScanId, JoinHandle<()>>, id: &ScanId) {
        if let Some(task) = tasks.get_mut(id) {
            task.abort();
            let _ = task.await;
            tasks.remove(id);
        }
    }

    /// Cancellation loses once completion owns the commit. A successful
    /// return guarantees that the worker has already stopped.
    #[allow(clippy::significant_drop_tightening)]
    pub async fn abort_scan(&self, id: &ScanId) -> bool {
        let scans = self.scans.read().await;
        let mut tasks = self.scan_tasks.write().await;
        if !scans.get(id).is_some_and(ScanHandle::cancel) {
            return false;
        }
        Self::stop_task(&mut tasks, id).await;
        true
    }

    /// Look up a scan by ID, cloning the handle (cheap — `Arc` inside).
    pub async fn get_scan(&self, id: &ScanId) -> Option<ScanHandle> {
        self.scans.read().await.get(id).cloned()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::scan::FinishedScan;

    fn client() -> Client {
        Client::builder().build().expect("default client")
    }

    #[tokio::test]
    async fn evicts_oldest_finished_when_over_capacity() {
        let state = AppState::new(Vec::new(), client(), 2);

        let id_a = ScanId::from("aaaaaaaaaaaa".to_owned());
        let handle_a = ScanHandle::new("a", 0, 4);
        handle_a
            .publish(FinishedScan::from_outcomes("a", Vec::new(), 0))
            .await;
        state.insert_scan(id_a.clone(), handle_a).await;

        let id_b = ScanId::from("bbbbbbbbbbbb".to_owned());
        state
            .insert_scan(id_b.clone(), ScanHandle::new("b", 0, 4))
            .await;

        // Capacity is 2; both fit.
        assert!(state.get_scan(&id_a).await.is_some());
        assert!(state.get_scan(&id_b).await.is_some());

        // Inserting a third evicts the finished one (a) over the
        // running one (b).
        let id_c = ScanId::from("cccccccccccc".to_owned());
        state
            .insert_scan(id_c.clone(), ScanHandle::new("c", 0, 4))
            .await;

        assert!(
            state.get_scan(&id_a).await.is_none(),
            "finished scan should be evicted first"
        );
        assert!(state.get_scan(&id_b).await.is_some());
        assert!(state.get_scan(&id_c).await.is_some());
    }

    #[tokio::test]
    async fn active_capacity_keeps_ownership_and_cancellation_joins_worker() {
        let state = AppState::new(Vec::new(), client(), 1);
        let id = ScanId::new();
        let handle = ScanHandle::new("fixture", 1, 1);
        let (released, dropped) = tokio::sync::oneshot::channel::<()>();
        state
            .admit(
                id.clone(),
                handle.clone(),
                None,
                Some(async move {
                    std::future::pending::<()>().await;
                    let _ = released.send(());
                }),
            )
            .await
            .unwrap();
        assert!(
            !state
                .insert_scan(ScanId::new(), ScanHandle::new("next", 1, 1))
                .await
        );
        assert!(state.get_scan(&id).await.is_some());
        assert_eq!(state.scan_tasks.read().await.len(), 1);
        let mut before = Box::pin(handle.wait_done());
        assert!(futures::poll!(&mut before).is_pending());
        assert!(state.abort_scan(&id).await);
        assert!(!state.abort_scan(&id).await);
        assert!(dropped.await.is_err());
        assert!(state.scan_tasks.read().await.is_empty());
        assert!(futures::poll!(&mut before).is_ready());
        assert!(futures::poll!(Box::pin(handle.wait_done())).is_ready());
        assert!(handle.is_cancelled());
        assert!(
            state
                .insert_scan(ScanId::new(), ScanHandle::new("next", 1, 1))
                .await
        );
    }

    #[tokio::test]
    async fn competing_refilters_have_one_successor_at_capacity_one() {
        let state = AppState::new(Vec::new(), client(), 1);
        let id = ScanId::new();
        let handle = ScanHandle::new("fixture", 1, 1);
        state
            .admit(
                id.clone(),
                handle.clone(),
                None,
                Some(std::future::pending()),
            )
            .await
            .unwrap();
        let replace = || {
            state.admit(
                ScanId::new(),
                ScanHandle::new("fixture", 1, 1),
                Some(&id),
                Some(std::future::pending()),
            )
        };
        let (first, second) = tokio::join!(replace(), replace());
        assert!(matches!(
            (first, second),
            (Ok(()), Err(AdmissionError::PredecessorInactive))
                | (Err(AdmissionError::PredecessorInactive), Ok(()))
        ));
        assert!(handle.is_cancelled());
        assert_eq!(state.scans.read().await.len(), 1);
        let successor = state.scan_tasks.read().await.keys().next().unwrap().clone();
        assert_ne!(successor, id);
        assert!(state.abort_scan(&successor).await);
        assert!(state.scan_tasks.read().await.is_empty());
    }
}
