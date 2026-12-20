//! Adaptive resource policy shared by the indexer, the debounced file watcher and
//! the background CAD prewarmer.
//!
//! The policy is intentionally OS-agnostic: it only consumes an
//! [`AdaptiveTelemetry`] snapshot (memory / CPU / power / idle telemetry) plus
//! lightweight runtime context. Low-core machines get a longer debounce window and
//! fewer scan workers; high-core workstations debounce faster and scan in parallel.
//!
//! Phase 5 adds the `eco` / `balanced` / `performance` CAD prewarm modes and hard
//! auto-pause rules so background DWG parsing never fights the foreground app:
//! - available RAM < 2.2 GB
//! - RAM load >= 84 %
//! - CPU busy >= 72 %
//! - battery saver active or battery <= 20 %
//! - user is actively interacting (idle < 45 s)
//! - an interactive CAD viewer window is open

use serde::{Deserialize, Serialize};

/// OS-agnostic telemetry slice consumed by the adaptive resource policy.
/// Mirrors the memory/CPU/power/idle fields of `rasd_platform::SystemSnapshot`
/// without introducing a dependency cycle between core and platform.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AdaptiveTelemetry {
    pub cpu_cores: u32,
    pub total_memory_bytes: u64,
    pub available_memory_bytes: u64,
    pub memory_percent: f32,
    pub on_battery: bool,
    pub battery_percent: Option<f32>,
    pub cpu_percent: Option<f32>,
    pub battery_saver: bool,
    pub idle_seconds: Option<u64>,
}

impl Default for AdaptiveTelemetry {
    fn default() -> Self {
        Self {
            cpu_cores: 2,
            total_memory_bytes: 0,
            available_memory_bytes: 0,
            memory_percent: 0.0,
            on_battery: false,
            battery_percent: None,
            cpu_percent: None,
            battery_saver: false,
            idle_seconds: None,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct ResourcePolicy {
    /// Quiet period after the last filesystem event before a watcher batch fires.
    pub watcher_debounce_ms: u64,
    /// Maximum time a continuous burst of filesystem events may delay a batch.
    pub watcher_max_wait_ms: u64,
    /// Number of parallel directory walkers used by the differential scanner.
    pub scan_workers: usize,
    /// Emit progress after this many scanned files.
    pub progress_every: usize,
    /// Upper bound on files a single scan will visit (protects against runaway trees).
    pub scan_limit: usize,
}

impl Default for ResourcePolicy {
    fn default() -> Self {
        compute_resource_policy()
    }
}

/// Computes a deterministic policy from the host's available parallelism.
pub fn compute_resource_policy() -> ResourcePolicy {
    let cores = std::thread::available_parallelism()
        .map(|n| n.get())
        .unwrap_or(2);
    policy_for_cores(cores)
}

/// Pure policy computation (unit-testable across core counts).
pub fn policy_for_cores(cores: usize) -> ResourcePolicy {
    let cores = cores.max(1);
    let watcher_debounce_ms = if cores <= 2 {
        900
    } else if cores <= 4 {
        650
    } else if cores <= 8 {
        450
    } else {
        300
    };
    let watcher_max_wait_ms = watcher_debounce_ms * 4;
    let scan_workers = cores.clamp(1, 8);
    ResourcePolicy {
        watcher_debounce_ms,
        watcher_max_wait_ms,
        scan_workers,
        progress_every: 250,
        scan_limit: 250_000,
    }
}

// ---------------------------------------------------------------------------
// Phase 5 — adaptive CAD background prewarming
// ---------------------------------------------------------------------------

/// Minimum available physical memory in bytes (2.2 GB) before prewarming pauses.
pub const PREWARM_MIN_AVAILABLE_BYTES: u64 = 2_200_000_000;
/// RAM load percentage at/above which prewarming pauses.
pub const PREWARM_MAX_MEMORY_PERCENT: f32 = 84.0;
/// CPU busy percentage at/above which prewarming pauses.
pub const PREWARM_MAX_CPU_PERCENT: f32 = 72.0;
/// Battery percentage at/below which prewarming pauses while on battery.
pub const PREWARM_MIN_BATTERY_PERCENT: f32 = 20.0;
/// User idle threshold (seconds); below this the user counts as active.
pub const PREWARM_USER_ACTIVE_IDLE_SECONDS: u64 = 45;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "lowercase")]
pub enum ResourceMode {
    Eco,
    Balanced,
    Performance,
}

impl ResourceMode {
    pub fn parse(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "eco" => Some(Self::Eco),
            "balanced" => Some(Self::Balanced),
            "performance" => Some(Self::Performance),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Eco => "eco",
            Self::Balanced => "balanced",
            Self::Performance => "performance",
        }
    }
}

/// Runtime context that is not part of the OS telemetry snapshot.
#[derive(Debug, Clone, Copy, Default, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct PrewarmContext {
    /// True while at least one interactive CAD viewer window is open.
    pub viewer_open: bool,
    /// Overrides the idle-based user-active detection when true (e.g. focused viewer).
    pub user_forced_active: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AdaptiveResourcePolicy {
    pub mode: ResourceMode,
    /// False when any hard auto-pause rule fires.
    pub prewarm_allowed: bool,
    /// Machine-readable auto-pause reasons (`viewer_open`, `ram_available`, ...).
    pub pause_reasons: Vec<String>,
    /// Delay between prewarm batches while allowed.
    pub prewarm_interval_ms: u64,
    /// Files warmed per batch.
    pub prewarm_batch_size: usize,
    /// Maximum concurrent background conversions.
    pub max_concurrent_prewarms: usize,
    /// Whether the watcher/scanner should run in low-impact mode.
    pub low_impact: bool,
}

impl AdaptiveResourcePolicy {
    pub fn primary_pause_reason(&self) -> Option<&str> {
        self.pause_reasons.first().map(|s| s.as_str())
    }
}

/// Chooses the operating mode from telemetry. Explicit user overrides are applied
/// by [`evaluate_adaptive_policy_with_override`].
pub fn resource_mode_for(snapshot: &AdaptiveTelemetry) -> ResourceMode {
    let cores = snapshot.cpu_cores.max(1) as usize;
    let low_ram = snapshot.available_memory_bytes > 0
        && snapshot.available_memory_bytes < PREWARM_MIN_AVAILABLE_BYTES;
    let high_load =
        snapshot.memory_percent >= PREWARM_MAX_MEMORY_PERCENT || snapshot.cpu_percent.unwrap_or(0.0) >= PREWARM_MAX_CPU_PERCENT;
    let low_battery = snapshot.battery_saver
        || (snapshot.on_battery
            && snapshot
                .battery_percent
                .map(|p| p <= PREWARM_MIN_BATTERY_PERCENT)
                .unwrap_or(false));

    if low_ram || high_load || low_battery {
        return ResourceMode::Eco;
    }
    if snapshot.on_battery || cores <= 2 || snapshot.available_memory_bytes < 4_000_000_000 {
        return ResourceMode::Balanced;
    }
    ResourceMode::Performance
}

/// Hard auto-pause rules independent of the selected mode.
pub fn prewarm_pause_reasons(snapshot: &AdaptiveTelemetry, ctx: &PrewarmContext) -> Vec<String> {
    let mut reasons = Vec::new();
    if ctx.viewer_open {
        reasons.push("viewer_open".to_string());
    }
    let user_active = ctx.user_forced_active
        || snapshot
            .idle_seconds
            .map(|idle| idle < PREWARM_USER_ACTIVE_IDLE_SECONDS)
            .unwrap_or(false);
    if user_active {
        reasons.push("user_active".to_string());
    }
    if snapshot.available_memory_bytes > 0
        && snapshot.available_memory_bytes < PREWARM_MIN_AVAILABLE_BYTES
    {
        reasons.push("ram_available".to_string());
    }
    if snapshot.memory_percent >= PREWARM_MAX_MEMORY_PERCENT {
        reasons.push("ram_percent".to_string());
    }
    if snapshot.cpu_percent.unwrap_or(0.0) >= PREWARM_MAX_CPU_PERCENT {
        reasons.push("cpu_percent".to_string());
    }
    if snapshot.battery_saver {
        reasons.push("battery_saver".to_string());
    }
    if snapshot.on_battery
        && snapshot
            .battery_percent
            .map(|p| p <= PREWARM_MIN_BATTERY_PERCENT)
            .unwrap_or(false)
    {
        reasons.push("battery_low".to_string());
    }
    reasons
}

/// Evaluates the full adaptive policy, applying an optional explicit mode setting
/// (`cad_resource_mode` in `config.json`). Hard pause rules always win.
pub fn evaluate_adaptive_policy_with_override(
    snapshot: &AdaptiveTelemetry,
    ctx: &PrewarmContext,
    mode_override: Option<ResourceMode>,
) -> AdaptiveResourcePolicy {
    let mode = mode_override.unwrap_or_else(|| resource_mode_for(snapshot));
    let pause_reasons = prewarm_pause_reasons(snapshot, ctx);
    let prewarm_allowed = pause_reasons.is_empty();

    let (prewarm_interval_ms, prewarm_batch_size, max_concurrent_prewarms, low_impact) = match mode {
        ResourceMode::Eco => (180_000, 1, 1, true),
        ResourceMode::Balanced => (60_000, 2, 1, false),
        ResourceMode::Performance => (20_000, 4, 2, false),
    };

    AdaptiveResourcePolicy {
        mode,
        prewarm_allowed,
        pause_reasons,
        prewarm_interval_ms,
        prewarm_batch_size,
        max_concurrent_prewarms,
        low_impact,
    }
}

/// Convenience wrapper using automatic mode selection.
pub fn evaluate_adaptive_policy(
    snapshot: &AdaptiveTelemetry,
    ctx: &PrewarmContext,
) -> AdaptiveResourcePolicy {
    evaluate_adaptive_policy_with_override(snapshot, ctx, None)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn healthy_snapshot() -> AdaptiveTelemetry {
        AdaptiveTelemetry {
            cpu_cores: 8,
            total_memory_bytes: 16_000_000_000,
            available_memory_bytes: 9_000_000_000,
            memory_percent: 44.0,
            on_battery: false,
            battery_percent: Some(100.0),
            cpu_percent: Some(8.0),
            battery_saver: false,
            idle_seconds: Some(600),
        }
    }

    #[test]
    fn policy_scales_with_cpu_cores() {
        let low = policy_for_cores(2);
        let high = policy_for_cores(16);
        assert!(low.watcher_debounce_ms > high.watcher_debounce_ms);
        assert_eq!(low.scan_workers, 2);
        assert_eq!(high.scan_workers, 8);
        assert_eq!(low.progress_every, 250);
        assert!(low.watcher_max_wait_ms >= low.watcher_debounce_ms);
    }

    #[test]
    fn zero_cores_falls_back_to_safe_values() {
        let p = policy_for_cores(0);
        assert_eq!(p.scan_workers, 1);
        assert!(p.watcher_debounce_ms >= 300);
    }

    #[test]
    fn healthy_idle_workstation_uses_performance_mode() {
        let snap = healthy_snapshot();
        let policy = evaluate_adaptive_policy(&snap, &PrewarmContext::default());
        assert_eq!(policy.mode, ResourceMode::Performance);
        assert!(policy.prewarm_allowed);
        assert!(policy.pause_reasons.is_empty());
        assert!(policy.prewarm_batch_size >= 4);
        assert!(!policy.low_impact);
    }

    #[test]
    fn battery_saver_and_low_battery_pause_and_force_eco() {
        let mut snap = healthy_snapshot();
        snap.on_battery = true;
        snap.battery_percent = Some(15.0);
        let p = evaluate_adaptive_policy(&snap, &PrewarmContext::default());
        assert_eq!(p.mode, ResourceMode::Eco);
        assert!(!p.prewarm_allowed);
        assert!(p.pause_reasons.iter().any(|r| r == "battery_low"));
        assert!(p.low_impact);

        let mut snap2 = healthy_snapshot();
        snap2.battery_saver = true;
        let p2 = evaluate_adaptive_policy(&snap2, &PrewarmContext::default());
        assert!(!p2.prewarm_allowed);
        assert!(p2.pause_reasons.iter().any(|r| r == "battery_saver"));
    }

    #[test]
    fn low_available_ram_pauses_below_2_2gb() {
        let mut snap = healthy_snapshot();
        snap.available_memory_bytes = 1_800_000_000;
        let p = evaluate_adaptive_policy(&snap, &PrewarmContext::default());
        assert!(!p.prewarm_allowed);
        assert!(p.pause_reasons.iter().any(|r| r == "ram_available"));
        assert_eq!(p.mode, ResourceMode::Eco);
    }

    #[test]
    fn high_ram_or_cpu_load_pauses() {
        let mut snap = healthy_snapshot();
        snap.memory_percent = 84.0;
        let p = evaluate_adaptive_policy(&snap, &PrewarmContext::default());
        assert!(!p.prewarm_allowed);
        assert!(p.pause_reasons.iter().any(|r| r == "ram_percent"));

        let mut snap2 = healthy_snapshot();
        snap2.cpu_percent = Some(72.0);
        let p2 = evaluate_adaptive_policy(&snap2, &PrewarmContext::default());
        assert!(!p2.prewarm_allowed);
        assert!(p2.pause_reasons.iter().any(|r| r == "cpu_percent"));
        assert_eq!(p2.mode, ResourceMode::Eco);
    }

    #[test]
    fn viewer_open_and_active_user_pause() {
        let snap = healthy_snapshot();
        let view_ctx = PrewarmContext {
            viewer_open: true,
            user_forced_active: false,
        };
        let p = evaluate_adaptive_policy(&snap, &view_ctx);
        assert!(!p.prewarm_allowed);
        assert_eq!(p.primary_pause_reason(), Some("viewer_open"));

        let mut active = healthy_snapshot();
        active.idle_seconds = Some(5);
        let p2 = evaluate_adaptive_policy(&active, &PrewarmContext::default());
        assert!(!p2.prewarm_allowed);
        assert!(p2.pause_reasons.iter().any(|r| r == "user_active"));
    }

    #[test]
    fn explicit_mode_override_respected_when_unpaused() {
        let snap = healthy_snapshot();
        let p = evaluate_adaptive_policy_with_override(
            &snap,
            &PrewarmContext::default(),
            Some(ResourceMode::Eco),
        );
        assert_eq!(p.mode, ResourceMode::Eco);
        assert!(p.prewarm_allowed);
        assert_eq!(p.prewarm_batch_size, 1);
        assert!(p.prewarm_interval_ms > 60_000);
        assert_eq!(ResourceMode::parse("Performance"), Some(ResourceMode::Performance));
        assert_eq!(ResourceMode::parse("turbo"), None);
    }

    #[test]
    fn on_battery_alone_prefers_balanced() {
        let mut snap = healthy_snapshot();
        snap.on_battery = true;
        snap.battery_percent = Some(80.0);
        let p = evaluate_adaptive_policy(&snap, &PrewarmContext::default());
        assert_eq!(p.mode, ResourceMode::Balanced);
        assert!(p.prewarm_allowed);
    }
}
