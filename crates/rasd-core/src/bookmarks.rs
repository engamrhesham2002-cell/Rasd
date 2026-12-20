//! Bookmark manager stored in `app_settings['bookmarks_v1']` (100% JSON, additive).
//!
//! Scoping rules:
//! - `scope == "__GLOBAL__"` bookmarks appear in every workspace.
//! - Project-scoped bookmarks are returned **only** when that exact project is queried.
//! - `list_bookmarks(conn, scope)` returns the effective list for a scope
//!   (global bookmarks + the scope's own bookmarks), while `list_scope_bookmarks`
//!   returns only the exact scope.

use crate::db::{get_app_setting, now_stamp, set_app_setting};
use crate::workspace_tools::GLOBAL_SCOPE;
use crate::{CoreError, CoreResult};
use rusqlite::Connection;
use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicU64, Ordering};

pub const BOOKMARKS_KEY: &str = "bookmarks_v1";
pub const BOOKMARK_KINDS: [&str; 3] = ["url", "app", "folder"];

static ID_SEQ: AtomicU64 = AtomicU64::new(0);

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Bookmark {
    pub id: String,
    pub title: String,
    /// `"url"` | `"app"` | `"folder"`.
    pub kind: String,
    /// URL, executable path/name, or folder path.
    pub target: String,
    /// Material symbol fallback icon name.
    #[serde(default)]
    pub icon: String,
    /// Tailwind color token name (`secondary`, `warning`, `error`, `primary`).
    #[serde(default)]
    pub color: String,
    /// `"__GLOBAL__"` or a project folder name.
    #[serde(default = "default_scope")]
    pub scope: String,
    #[serde(default)]
    pub created_at: String,
    /// Cached native icon / favicon URL route (filled by the platform layer).
    #[serde(default)]
    pub icon_route: Option<String>,
}

fn default_scope() -> String {
    GLOBAL_SCOPE.to_string()
}

fn new_id() -> String {
    let seq = ID_SEQ.fetch_add(1, Ordering::Relaxed);
    let ms = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    format!("bm_{ms:x}_{seq:x}")
}

fn normalize_scope(scope: &str) -> String {
    let t = scope.trim();
    if t.is_empty() {
        GLOBAL_SCOPE.to_string()
    } else {
        t.to_string()
    }
}

fn validate_kind(kind: &str) -> CoreResult<String> {
    let k = kind.trim().to_ascii_lowercase();
    if BOOKMARK_KINDS.contains(&k.as_str()) {
        Ok(k)
    } else {
        Err(CoreError::Other(format!(
            "unsupported bookmark kind: {} (expected url, app or folder)",
            kind
        )))
    }
}

/// Default global bookmarks seeded once when the store is still empty.
/// Every entry is a real, launchable target.
pub fn default_bookmarks() -> Vec<Bookmark> {
    let stamp = now_stamp();
    vec![
        Bookmark {
            id: "bm_default_calendar".into(),
            title: "Google Calendar".into(),
            kind: "url".into(),
            target: "https://calendar.google.com/".into(),
            icon: "calendar_today".into(),
            color: "secondary".into(),
            scope: GLOBAL_SCOPE.into(),
            created_at: stamp.clone(),
            icon_route: None,
        },
        Bookmark {
            id: "bm_default_keep".into(),
            title: "Google Keep".into(),
            kind: "url".into(),
            target: "https://keep.google.com/".into(),
            icon: "lightbulb".into(),
            color: "warning".into(),
            scope: GLOBAL_SCOPE.into(),
            created_at: stamp.clone(),
            icon_route: None,
        },
        Bookmark {
            id: "bm_default_autocad".into(),
            title: "AutoCAD".into(),
            kind: "app".into(),
            target: "acad.exe".into(),
            icon: "design_services".into(),
            color: "error".into(),
            scope: GLOBAL_SCOPE.into(),
            created_at: stamp.clone(),
            icon_route: None,
        },
        Bookmark {
            id: "bm_default_gemini".into(),
            title: "Gemini".into(),
            kind: "url".into(),
            target: "https://gemini.google.com/".into(),
            icon: "auto_awesome".into(),
            color: "primary".into(),
            scope: GLOBAL_SCOPE.into(),
            created_at: stamp.clone(),
            icon_route: None,
        },
        Bookmark {
            id: "bm_default_whatsapp".into(),
            title: "WhatsApp Web".into(),
            kind: "url".into(),
            target: "https://web.whatsapp.com/".into(),
            icon: "chat".into(),
            color: "primary".into(),
            scope: GLOBAL_SCOPE.into(),
            created_at: stamp,
            icon_route: None,
        },
    ]
}

fn load_all(conn: &Connection) -> CoreResult<Vec<Bookmark>> {
    let Some(raw) = get_app_setting(conn, BOOKMARKS_KEY) else {
        return Ok(Vec::new());
    };
    if raw.trim().is_empty() {
        return Ok(Vec::new());
    }
    let parsed: Vec<Bookmark> = serde_json::from_str(&raw).map_err(|e| {
        CoreError::Other(format!("bookmarks_v1 JSON is invalid: {e}"))
    })?;
    Ok(parsed)
}

fn save_all(conn: &Connection, bookmarks: &[Bookmark]) -> CoreResult<()> {
    let payload = serde_json::to_string(bookmarks)?;
    set_app_setting(conn, BOOKMARKS_KEY, &payload)
}

/// Seeds the default bookmarks if the store key was never written.
/// Returns `true` when defaults were written.
pub fn ensure_default_bookmarks(conn: &Connection) -> CoreResult<bool> {
    if get_app_setting(conn, BOOKMARKS_KEY).is_some() {
        return Ok(false);
    }
    save_all(conn, &default_bookmarks())?;
    Ok(true)
}

/// Returns only bookmarks stored in the exact scope.
pub fn list_scope_bookmarks(conn: &Connection, scope: &str) -> CoreResult<Vec<Bookmark>> {
    let scope = normalize_scope(scope);
    Ok(load_all(conn)?
        .into_iter()
        .filter(|b| normalize_scope(&b.scope) == scope)
        .collect())
}

/// Effective bookmarks for a scope: global bookmarks plus that scope's own bookmarks.
pub fn list_bookmarks(conn: &Connection, scope: &str) -> CoreResult<Vec<Bookmark>> {
    let scope = normalize_scope(scope);
    Ok(load_all(conn)?
        .into_iter()
        .filter(|b| {
            let bs = normalize_scope(&b.scope);
            bs == GLOBAL_SCOPE || bs == scope
        })
        .collect())
}

/// Lists all bookmarks across every scope (used by the Bookmarks Manager).
pub fn list_all_bookmarks(conn: &Connection) -> CoreResult<Vec<Bookmark>> {
    load_all(conn)
}

/// Creates a bookmark and persists it.
pub fn create_bookmark(
    conn: &Connection,
    title: &str,
    kind: &str,
    target: &str,
    icon: Option<&str>,
    color: Option<&str>,
    scope: Option<&str>,
) -> CoreResult<Bookmark> {
    let title = title.trim();
    let target = target.trim();
    if title.is_empty() {
        return Err(CoreError::Other("bookmark title must not be empty".into()));
    }
    if target.is_empty() {
        return Err(CoreError::Other("bookmark target must not be empty".into()));
    }
    let kind = validate_kind(kind)?;
    let scope = normalize_scope(scope.unwrap_or(GLOBAL_SCOPE));
    let default_icon = match kind.as_str() {
        "app" => "rocket_launch",
        "folder" => "folder",
        _ => "bookmark",
    };
    let default_color = match kind.as_str() {
        "app" => "secondary",
        "folder" => "primary",
        _ => "secondary",
    };
    let bm = Bookmark {
        id: new_id(),
        title: title.to_string(),
        kind,
        target: target.to_string(),
        icon: icon.map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).unwrap_or_else(|| default_icon.to_string()),
        color: color.map(|s| s.trim().to_string()).filter(|s| !s.is_empty()).unwrap_or_else(|| default_color.to_string()),
        scope,
        created_at: now_stamp(),
        icon_route: None,
    };
    let mut all = load_all(conn)?;
    all.push(bm.clone());
    save_all(conn, &all)?;
    Ok(bm)
}

/// Updates editable fields of a bookmark. `None` keeps the existing value.
#[allow(clippy::too_many_arguments)]
pub fn update_bookmark(
    conn: &Connection,
    id: &str,
    title: Option<&str>,
    kind: Option<&str>,
    target: Option<&str>,
    icon: Option<&str>,
    color: Option<&str>,
    scope: Option<&str>,
) -> CoreResult<Bookmark> {
    let mut all = load_all(conn)?;
    let Some(slot) = all.iter_mut().find(|b| b.id == id) else {
        return Err(CoreError::Other(format!("bookmark not found: {id}")));
    };
    if let Some(t) = title {
        let t = t.trim();
        if t.is_empty() {
            return Err(CoreError::Other("bookmark title must not be empty".into()));
        }
        slot.title = t.to_string();
    }
    if let Some(k) = kind {
        slot.kind = validate_kind(k)?;
    }
    if let Some(t) = target {
        let t = t.trim();
        if t.is_empty() {
            return Err(CoreError::Other("bookmark target must not be empty".into()));
        }
        slot.target = t.to_string();
    }
    if let Some(i) = icon {
        slot.icon = i.trim().to_string();
    }
    if let Some(c) = color {
        slot.color = c.trim().to_string();
    }
    if let Some(s) = scope {
        slot.scope = normalize_scope(s);
    }
    // Target/kind changes invalidate any previously cached icon route.
    if kind.is_some() || target.is_some() {
        slot.icon_route = None;
    }
    let updated = slot.clone();
    save_all(conn, &all)?;
    Ok(updated)
}

/// Stores the cached icon route (rasd-thumb route string) for a bookmark.
pub fn set_bookmark_icon_route(
    conn: &Connection,
    id: &str,
    route: Option<&str>,
) -> CoreResult<Option<Bookmark>> {
    let mut all = load_all(conn)?;
    let Some(slot) = all.iter_mut().find(|b| b.id == id) else {
        return Ok(None);
    };
    slot.icon_route = route.map(|s| s.to_string());
    let updated = slot.clone();
    save_all(conn, &all)?;
    Ok(Some(updated))
}

/// Deletes a bookmark by id.
pub fn delete_bookmark(conn: &Connection, id: &str) -> CoreResult<bool> {
    let mut all = load_all(conn)?;
    let before = all.len();
    all.retain(|b| b.id != id);
    if all.len() == before {
        return Ok(false);
    }
    save_all(conn, &all)?;
    Ok(true)
}

/// Reorders bookmarks to match `ordered_ids`; unknown ids keep their relative order at the end.
pub fn reorder_bookmarks(conn: &Connection, ordered_ids: &[String]) -> CoreResult<Vec<Bookmark>> {
    let all = load_all(conn)?;
    let mut remaining = all.clone();
    let mut out: Vec<Bookmark> = Vec::with_capacity(all.len());
    for id in ordered_ids {
        if let Some(pos) = remaining.iter().position(|b| &b.id == id) {
            out.push(remaining.remove(pos));
        }
    }
    out.extend(remaining);
    save_all(conn, &out)?;
    Ok(out)
}

/// Deletes every bookmark belonging to a scope (used when a project is deep-deleted).
pub fn delete_scope_bookmarks(conn: &Connection, scope: &str) -> CoreResult<usize> {
    let scope = normalize_scope(scope);
    let all = load_all(conn)?;
    let before = all.len();
    let kept: Vec<Bookmark> = all
        .into_iter()
        .filter(|b| normalize_scope(&b.scope) != scope)
        .collect();
    let removed = before - kept.len();
    if removed > 0 {
        save_all(conn, &kept)?;
    }
    Ok(removed)
}
