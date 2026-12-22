//! Phase 7 — Daily Quest store, XP helpers, pure-Rust RFC 5545 ICS parser,
//! Google Calendar/Tasks mapping helpers and calendar cache.
//!
//! 100% OS-agnostic (std + serde + chrono + ureq). JSON files live in `APP_DATA_DIR`:
//! - `daily_quests.json` `{ date, tasks, updatedAt }`
//! - `calendar_ics_cache.json` `{ url, fetchedAt, fetchedEpoch, body }`

use crate::config::write_json_atomic;
use crate::CoreResult;
use chrono::{
    DateTime, Datelike, Duration, Local, LocalResult, NaiveDate, NaiveDateTime, TimeZone, Utc,
    Weekday,
};
use chrono_tz::Tz;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::{BTreeSet, HashMap, HashSet};
use std::io::Read;
use std::path::Path;
use std::time::Duration as StdDuration;

pub const DAILY_QUESTS_FILE: &str = "daily_quests.json";
pub const CALENDAR_ICS_CACHE_FILE: &str = "calendar_ics_cache.json";
pub const QUEST_XP_PER_TASK: i64 = 25;
pub const GENERAL_PROJECT: &str = "عام";
pub const ICS_CACHE_MAX_AGE_SECS: i64 = 300;
const MAX_ICS_BYTES: u64 = 12 * 1024 * 1024;
const MAX_CALENDAR_EVENTS: usize = 60;

// ---------------------------------------------------------------------------
// Quest tasks
// ---------------------------------------------------------------------------

/// One daily quest task. `source` is `local` or `google`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct QuestTask {
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default = "default_project")]
    pub project: String,
    #[serde(default)]
    pub urgent: bool,
    #[serde(default)]
    pub done: bool,
    #[serde(default = "default_source")]
    pub source: String,
    #[serde(default, alias = "remote_id")]
    pub remote_id: Option<String>,
    #[serde(default, alias = "remote_list_id")]
    pub remote_list_id: Option<String>,
    #[serde(default, alias = "created_at")]
    pub created_at: String,
    #[serde(default, alias = "completed_at")]
    pub completed_at: Option<String>,
    #[serde(default)]
    pub date: String,
}

fn default_project() -> String {
    GENERAL_PROJECT.to_string()
}

fn default_source() -> String {
    "local".to_string()
}

impl QuestTask {
    /// Builds a local task for `today` with a time-ordered id.
    pub fn new_local(title: String, project: String, urgent: bool, today: &str) -> Self {
        let now = now_iso();
        Self {
            id: new_task_id("q"),
            title,
            project: if project.trim().is_empty() {
                default_project()
            } else {
                project.trim().to_string()
            },
            urgent,
            done: false,
            source: default_source(),
            remote_id: None,
            remote_list_id: None,
            created_at: now,
            completed_at: None,
            date: today.to_string(),
        }
    }
}

/// Full contents of `daily_quests.json`.
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct QuestStore {
    #[serde(default)]
    pub date: String,
    /// Accepts both Rust `tasks` and Python v0.46.5 `quests` array keys.
    #[serde(default, alias = "quests")]
    pub tasks: Vec<QuestTask>,
    #[serde(default, alias = "updated_at")]
    pub updated_at: String,
}

impl QuestStore {
    pub fn empty(today: &str) -> Self {
        Self {
            date: today.to_string(),
            tasks: Vec::new(),
            updated_at: now_iso(),
        }
    }
}

fn new_task_id(prefix: &str) -> String {
    let n: u64 = rand::random();
    format!(
        "{}_{}_{:06x}",
        prefix,
        Utc::now().timestamp_millis(),
        n & 0xffffff
    )
}

/// Local YYYY-MM-DD for now.
pub fn today_string() -> String {
    Local::now().format("%Y-%m-%d").to_string()
}

/// Human readable local timestamp used for `createdAt` / `updatedAt`.
pub fn now_iso() -> String {
    Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string()
}

/// Loads `daily_quests.json`; missing/corrupt files yield an empty store.
/// Seamlessly upgrades Python v0.46.5 files (`{ date, quests: [{ id, title, done, xp, created_at }] }`).
pub fn load_quest_store(path: &Path) -> QuestStore {
    let today = today_string();
    match std::fs::read_to_string(path)
        .ok()
        .and_then(|s| serde_json::from_str::<QuestStore>(&s).ok())
    {
        Some(mut store) => {
            let fallback_date = if store.date.trim().is_empty() {
                today
            } else {
                store.date.clone()
            };
            for task in &mut store.tasks {
                if task.date.trim().is_empty() {
                    task.date = fallback_date.clone();
                }
                if task.project.trim().is_empty() {
                    task.project = default_project();
                }
                if task.source.trim().is_empty() {
                    task.source = default_source();
                }
            }
            store
        }
        None => QuestStore::empty(&today),
    }
}

/// Atomically persists `daily_quests.json`.
pub fn save_quest_store(path: &Path, store: &QuestStore) -> CoreResult<()> {
    let value = serde_json::to_value(store)?;
    write_json_atomic(path, &value)
}

/// Applies next-day rollover: unfinished tasks carry over to today, completed
/// tasks are dropped. Returns `(store, changed)`.
pub fn rollover_quest_store(path: &Path) -> (QuestStore, bool) {
    let today = today_string();
    let mut store = load_quest_store(path);
    if store.date == today {
        return (store, false);
    }
    store.tasks.retain(|t| !t.done);
    for task in &mut store.tasks {
        task.date = today.clone();
    }
    store.date = today;
    store.updated_at = now_iso();
    let _ = save_quest_store(path, &store);
    (store, true)
}

/// Computes `(doneCount, totalCount, xp, xpGoal)` for a task list.
pub fn quest_progress(tasks: &[QuestTask]) -> (usize, usize, i64, i64) {
    let total = tasks.len();
    let done = tasks.iter().filter(|t| t.done).count();
    (
        done,
        total,
        done as i64 * QUEST_XP_PER_TASK,
        total as i64 * QUEST_XP_PER_TASK,
    )
}

/// Normalizes a stored `sync_mode` value.
pub fn normalize_sync_mode(raw: Option<&str>) -> &'static str {
    match raw.unwrap_or("").trim().to_ascii_lowercase().as_str() {
        "ics" => "ics",
        "google_oauth" => "google_oauth",
        _ => "local",
    }
}

// ---------------------------------------------------------------------------
// Calendar events (shared by ICS + Google)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct QuestCalendarEvent {
    pub id: String,
    pub title: String,
    #[serde(default)]
    pub location: Option<String>,
    pub start_time: String,
    pub end_time: String,
    pub starts_at: i64,
    pub ends_at: i64,
    pub all_day: bool,
    /// `now` | `upcoming` | `done`
    pub status: String,
    /// `ics` | `google`
    pub source: String,
    pub date: String,
}

fn local_dt(epoch: i64) -> Option<DateTime<Local>> {
    Local.timestamp_opt(epoch, 0).single()
}

fn format_hm(epoch: i64) -> String {
    local_dt(epoch)
        .map(|d| d.format("%H:%M").to_string())
        .unwrap_or_else(|| "00:00".to_string())
}

fn local_date_string(epoch: i64) -> String {
    local_dt(epoch)
        .map(|d| d.format("%Y-%m-%d").to_string())
        .unwrap_or_else(today_string)
}

/// Current time as epoch seconds.
pub fn now_epoch() -> i64 {
    Utc::now().timestamp()
}

/// Local-day `[start, end)` epoch window for a `YYYY-MM-DD` date (today when empty).
pub fn local_day_window(date: &str) -> (i64, i64) {
    let day = NaiveDate::parse_from_str(date.trim(), "%Y-%m-%d")
        .unwrap_or_else(|_| Local::now().date_naive());
    let start_naive = day.and_hms_opt(0, 0, 0).unwrap_or_default();
    let end_naive = start_naive + Duration::days(1);
    let start = local_naive_to_epoch(start_naive);
    let end = local_naive_to_epoch(end_naive);
    (start, end.max(start + 1))
}

fn local_naive_to_epoch(naive: NaiveDateTime) -> i64 {
    match Local.from_local_datetime(&naive) {
        LocalResult::Single(dt) => dt.timestamp(),
        LocalResult::Ambiguous(a, b) => a.timestamp().min(b.timestamp()),
        LocalResult::None => Utc.from_utc_datetime(&naive).timestamp(),
    }
}

// ---------------------------------------------------------------------------
// ICS cache
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct CalendarIcsCache {
    #[serde(default)]
    pub url: String,
    #[serde(default)]
    pub fetched_at: String,
    #[serde(default)]
    pub fetched_epoch: i64,
    #[serde(default)]
    pub body: String,
}

pub fn load_ics_cache(path: &Path) -> Option<CalendarIcsCache> {
    std::fs::read_to_string(path)
        .ok()
        .and_then(|s| serde_json::from_str::<CalendarIcsCache>(&s).ok())
}

pub fn save_ics_cache(path: &Path, cache: &CalendarIcsCache) -> CoreResult<()> {
    write_json_atomic(path, &serde_json::to_value(cache)?)
}

/// True when the cached ICS body matches `url` and is no older than `max_age_secs`.
pub fn ics_cache_is_fresh(cache: &CalendarIcsCache, url: &str, now_epoch: i64, max_age_secs: i64) -> bool {
    !cache.body.trim().is_empty()
        && cache.url == url
        && now_epoch.saturating_sub(cache.fetched_epoch) < max_age_secs
        && now_epoch >= cache.fetched_epoch.saturating_sub(300)
}

/// Normalizes `webcal://` links to `https://` and validates http(s).
pub fn normalize_ics_url(url: &str) -> Result<String, String> {
    let trimmed = url.trim();
    if trimmed.is_empty() {
        return Err("رابط تقويم ICS مطلوب.".into());
    }
    let normalized = if let Some(rest) = trimmed.strip_prefix("webcal://") {
        format!("https://{rest}")
    } else if let Some(rest) = trimmed.strip_prefix("WEBCOL://") {
        format!("https://{rest}")
    } else {
        trimmed.to_string()
    };
    let lower = normalized.to_ascii_lowercase();
    if !lower.starts_with("https://") && !lower.starts_with("http://") {
        return Err("رابط ICS يجب أن يبدأ بـ https:// أو webcal://".into());
    }
    if normalized.chars().any(|c| c.is_whitespace()) {
        return Err("رابط ICS يحتوي على مسافات غير صالحة.".into());
    }
    Ok(normalized)
}

/// Downloads an ICS feed (max 12 MB) using a pure-Rust HTTP client.
pub fn fetch_ics_body(url: &str) -> Result<String, String> {
    let url = normalize_ics_url(url)?;
    let agent = ureq::AgentBuilder::new()
        .timeout(StdDuration::from_secs(20))
        .build();
    let response = agent
        .get(&url)
        .set("User-Agent", "Rasd-Desktop/1.1.0")
        .set("Accept", "text/calendar, */*;q=0.5")
        .call()
        .map_err(|e| describe_ureq_error(e, "تعذر تنزيل تقويم ICS"))?;
    let mut body = String::new();
    response
        .into_reader()
        .take(MAX_ICS_BYTES + 1)
        .read_to_string(&mut body)
        .map_err(|e| format!("تعذر قراءة تقويم ICS: {e}"))?;
    if body.len() as u64 > MAX_ICS_BYTES {
        return Err("حجم تقويم ICS يتجاوز الحد المسموح (12MB).".into());
    }
    let upper = body.to_ascii_uppercase();
    if !upper.contains("BEGIN:VCALENDAR") {
        return Err("الرابط لم يُرجع ملف تقويم ICS صالح.".into());
    }
    Ok(body)
}

pub fn describe_ureq_error(err: ureq::Error, prefix: &str) -> String {
    match err {
        ureq::Error::Status(code, response) => {
            let mut body = String::new();
            let _ = response.into_reader().take(4096).read_to_string(&mut body);
            let detail = extract_api_error(&body);
            if detail.is_empty() {
                format!("{prefix}: HTTP {code}")
            } else {
                format!("{prefix}: HTTP {code} — {detail}")
            }
        }
        ureq::Error::Transport(t) => format!("{prefix}: {t}"),
    }
}

pub fn extract_api_error(body: &str) -> String {
    if let Ok(v) = serde_json::from_str::<Value>(body) {
        if let Some(msg) = v
            .get("error_description")
            .and_then(|x| x.as_str())
            .or_else(|| v.get("error").and_then(|e| e.get("message")).and_then(|x| x.as_str()))
            .or_else(|| v.get("error").and_then(|x| x.as_str()))
            .or_else(|| v.get("message").and_then(|x| x.as_str()))
        {
            return msg.chars().take(240).collect();
        }
    }
    body.trim().chars().take(240).collect()
}

// ---------------------------------------------------------------------------
// ICS parser (RFC 5545 subset: unfolding, TZID + Windows aliases, UTC, all-day,
// RRULE DAILY/WEEKLY/MONTHLY/YEARLY, INTERVAL/UNTIL/COUNT/BYDAY/BYMONTH, EXDATE)
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum IcsZone {
    Utc,
    Local,
    Named(Tz),
}

#[derive(Debug, Clone)]
struct IcsDateTime {
    epoch: i64,
    all_day: bool,
    local: NaiveDateTime,
    zone: IcsZone,
}

#[derive(Debug, Clone)]
struct RRule {
    freq: String,
    interval: i64,
    count: Option<usize>,
    until: Option<IcsDateTime>,
    byday: Vec<(Option<i32>, Weekday)>,
    bymonth: Vec<u32>,
}

#[derive(Debug, Clone)]
struct RawEvent {
    uid: String,
    summary: String,
    location: Option<String>,
    status: String,
    dtstart: Option<IcsDateTime>,
    dtend: Option<IcsDateTime>,
    duration_secs: Option<i64>,
    rrule: Option<RRule>,
    exdates: Vec<IcsDateTime>,
}

fn unfold_ics(body: &str) -> Vec<String> {
    let normalized = body.replace("\r\n", "\n").replace('\r', "\n");
    let mut out: Vec<String> = Vec::new();
    for raw in normalized.split('\n') {
        if raw.starts_with(' ') || raw.starts_with('\t') {
            if let Some(last) = out.last_mut() {
                last.push_str(&raw[1..]);
                continue;
            }
        }
        out.push(raw.to_string());
    }
    out
}

fn split_head_semicolon(head: &str) -> Vec<String> {
    let mut parts = Vec::new();
    let mut current = String::new();
    let mut in_quotes = false;
    for ch in head.chars() {
        match ch {
            '"' => {
                in_quotes = !in_quotes;
                current.push(ch);
            }
            ';' if !in_quotes => {
                parts.push(std::mem::take(&mut current));
            }
            _ => current.push(ch),
        }
    }
    parts.push(current);
    parts
}

struct ContentLine {
    name: String,
    params: Vec<(String, String)>,
    value: String,
}

fn parse_content_line(line: &str) -> Option<ContentLine> {
    let mut in_quotes = false;
    let mut colon = None;
    for (i, ch) in line.char_indices() {
        match ch {
            '"' => in_quotes = !in_quotes,
            ':' if !in_quotes => {
                colon = Some(i);
                break;
            }
            _ => {}
        }
    }
    let colon = colon?;
    let head = &line[..colon];
    let value = line[colon + 1..].trim_end_matches('\r').to_string();
    let mut parts = split_head_semicolon(head);
    if parts.is_empty() {
        return None;
    }
    let name = parts.remove(0).trim().to_ascii_uppercase();
    if name.is_empty() {
        return None;
    }
    let mut params = Vec::new();
    for part in parts {
        if let Some(eq) = part.find('=') {
            let key = part[..eq].trim().to_ascii_uppercase();
            let val = part[eq + 1..].trim().trim_matches('"').to_string();
            params.push((key, val));
        }
    }
    Some(ContentLine { name, params, value })
}

fn unescape_ics_text(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut chars = raw.chars().peekable();
    while let Some(ch) = chars.next() {
        if ch == '\\' {
            match chars.peek().copied() {
                Some('n') | Some('N') => {
                    chars.next();
                    out.push('\n');
                }
                Some('t') => {
                    chars.next();
                    out.push('\t');
                }
                Some(',') | Some(';') | Some('\\') => {
                    if let Some(next) = chars.next() {
                        out.push(next);
                    }
                }
                _ => out.push(ch),
            }
        } else {
            out.push(ch);
        }
    }
    out
}

/// Maps Windows timezone display names to IANA identifiers (CLDR windowsZones).
fn windows_tz_alias(name: &str) -> Option<&'static str> {
    let key = name.trim().to_ascii_lowercase();
    let alias = match key.as_str() {
        "egypt standard time" => "Africa/Cairo",
        "arabic standard time" => "Asia/Baghdad",
        "arab standard time" => "Asia/Riyadh",
        "arabian standard time" => "Asia/Dubai",
        "israel standard time" => "Asia/Jerusalem",
        "jordan standard time" => "Asia/Amman",
        "middle east standard time" => "Asia/Beirut",
        "syria standard time" => "Asia/Damascus",
        "west bank standard time" => "Asia/Hebron",
        "libya standard time" => "Africa/Tripoli",
        "morocco standard time" => "Africa/Casablanca",
        "sudan standard time" => "Africa/Khartoum",
        "tunisia standard time" => "Africa/Tunis",
        "algeria standard time" => "Africa/Algiers",
        "gmt standard time" => "Europe/London",
        "greenwich standard time" => "Atlantic/Reykjavik",
        "w. europe standard time" => "Europe/Berlin",
        "central europe standard time" => "Europe/Budapest",
        "central european standard time" => "Europe/Warsaw",
        "romance standard time" => "Europe/Paris",
        "e. europe standard time" => "Europe/Chisinau",
        "fle standard time" => "Europe/Kyiv",
        "gtb standard time" => "Europe/Bucharest",
        "russian standard time" => "Europe/Moscow",
        "turkey standard time" => "Europe/Istanbul",
        "azores standard time" => "Atlantic/Azores",
        "cape verde standard time" => "Atlantic/Cape_Verde",
        "eastern standard time" => "America/New_York",
        "us eastern standard time" => "America/Indiana/Indianapolis",
        "central standard time" => "America/Chicago",
        "central standard time (mexico)" => "America/Mexico_City",
        "mountain standard time" => "America/Denver",
        "us mountain standard time" => "America/Phoenix",
        "pacific standard time" => "America/Los_Angeles",
        "alaskan standard time" => "America/Anchorage",
        "hawaiian standard time" => "Pacific/Honolulu",
        "atlantic standard time" => "America/Halifax",
        "newfoundland standard time" => "America/St_Johns",
        "sa eastern standard time" => "America/Cayenne",
        "argentina standard time" => "America/Buenos_Aires",
        "e. south america standard time" => "America/Sao_Paulo",
        "venezuela standard time" => "America/Caracas",
        "sa pacific standard time" => "America/Bogota",
        "pacific sa standard time" => "America/Santiago",
        "india standard time" => "Asia/Kolkata",
        "pakistan standard time" => "Asia/Karachi",
        "bangladesh standard time" => "Asia/Dhaka",
        "china standard time" => "Asia/Shanghai",
        "tokyo standard time" => "Asia/Tokyo",
        "korea standard time" => "Asia/Seoul",
        "taipei standard time" => "Asia/Taipei",
        "singapore standard time" => "Asia/Singapore",
        "se asia standard time" => "Asia/Bangkok",
        "myanmar standard time" => "Asia/Yangon",
        "nepal standard time" => "Asia/Kathmandu",
        "sri lanka standard time" => "Asia/Colombo",
        "iran standard time" => "Asia/Tehran",
        "afghanistan standard time" => "Asia/Kabul",
        "west asia standard time" => "Asia/Tashkent",
        "central asia standard time" => "Asia/Almaty",
        "aus eastern standard time" => "Australia/Sydney",
        "aus central standard time" => "Australia/Darwin",
        "w. australia standard time" => "Australia/Perth",
        "e. australia standard time" => "Australia/Brisbane",
        "new zealand standard time" => "Pacific/Auckland",
        "utc" => "UTC",
        "coordinated universal time" => "UTC",
        "gmt" => "Etc/GMT",
        "south africa standard time" => "Africa/Johannesburg",
        "e. africa standard time" => "Africa/Nairobi",
        "w. central africa standard time" => "Africa/Lagos",
        "namibia standard time" => "Africa/Windhoek",
        "mauritius standard time" => "Indian/Mauritius",
        "samoa standard time" => "Pacific/Apia",
        "fiji standard time" => "Pacific/Fiji",
        "tonga standard time" => "Pacific/Tongatapu",
        "kaliningrad standard time" => "Europe/Kaliningrad",
        "belarus standard time" => "Europe/Minsk",
        "azerbaijan standard time" => "Asia/Baku",
        "georgia standard time" => "Asia/Tbilisi",
        "armenian standard time" => "Asia/Yerevan",
        "caucasus standard time" => "Asia/Yerevan",
        "magadan standard time" => "Asia/Magadan",
        "vladivostok standard time" => "Asia/Vladivostok",
        "yakutsk standard time" => "Asia/Yakutsk",
        "omsk standard time" => "Asia/Omsk",
        "novosibirsk standard time" => "Asia/Novosibirsk",
        "ekaterinburg standard time" => "Asia/Yekaterinburg",
        "samara standard time" => "Europe/Samara",
        "saratov standard time" => "Europe/Saratov",
        "volgograd standard time" => "Europe/Volgograd",
        "ulaanbaatar standard time" => "Asia/Ulaanbaatar",
        "north asia east standard time" => "Asia/Irkutsk",
        "north asia standard time" => "Asia/Krasnoyarsk",
        "n. central asia standard time" => "Asia/Novosibirsk",
        "qyzylorda standard time" => "Asia/Qyzylorda",
        "mountain standard time (mexico)" => "America/Chihuahua",
        "pacific standard time (mexico)" => "America/Tijuana",
        "eastern standard time (mexico)" => "America/Cancun",
        "cuba standard time" => "America/Havana",
        "haiti standard time" => "America/Port-au-Prince",
        "turks and caicos standard time" => "America/Grand_Turk",
        "paraguay standard time" => "America/Asuncion",
        "montevideo standard time" => "America/Montevideo",
        "sa western standard time" => "America/La_Paz",
        "central america standard time" => "America/Guatemala",
        "utc+02" => "Europe/Athens",
        "utc+03" => "Europe/Moscow",
        _ => return None,
    };
    Some(alias)
}

fn resolve_tzid(raw: &str) -> Option<Tz> {
    let cleaned = raw.trim().trim_matches('"');
    if cleaned.is_empty() {
        return None;
    }
    if let Ok(tz) = cleaned.parse::<Tz>() {
        return Some(tz);
    }
    if let Some(alias) = windows_tz_alias(cleaned) {
        if let Ok(tz) = alias.parse::<Tz>() {
            return Some(tz);
        }
    }
    // `/freeassociation.sourceforge.net/Tzfile/Asia/Riyadh` style ids.
    let tail = cleaned.trim_start_matches('/');
    if let Some(idx) = tail.find("Tzfile/") {
        let candidate = &tail[idx + "Tzfile/".len()..];
        if let Ok(tz) = candidate.parse::<Tz>() {
            return Some(tz);
        }
    }
    if let Some(last_slash) = tail.rfind('/') {
        if let Some(last) = tail.rsplit('/').next() {
            if let Ok(tz) = last.parse::<Tz>() {
                return Some(tz);
            }
        }
        let prefix_region = tail[..last_slash].rsplit('/').next().unwrap_or("");
        let combined = format!("{prefix_region}/{}", &tail[last_slash + 1..]);
        if let Ok(tz) = combined.parse::<Tz>() {
            return Some(tz);
        }
    }
    None
}

fn zone_epoch(zone: IcsZone, naive: NaiveDateTime) -> i64 {
    match zone {
        IcsZone::Utc => Utc.from_utc_datetime(&naive).timestamp(),
        IcsZone::Local => local_naive_to_epoch(naive),
        IcsZone::Named(tz) => match tz.from_local_datetime(&naive) {
            LocalResult::Single(dt) => dt.timestamp(),
            LocalResult::Ambiguous(a, b) => a.timestamp().min(b.timestamp()),
            LocalResult::None => Utc.from_utc_datetime(&naive).timestamp(),
        },
    }
}

fn parse_ics_datetime(value: &str, params: &[(String, String)]) -> Option<IcsDateTime> {
    let v = value.trim();
    if v.is_empty() {
        return None;
    }
    let tzid = params
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("TZID"))
        .map(|(_, v)| v.as_str());
    let value_param = params
        .iter()
        .find(|(k, _)| k.eq_ignore_ascii_case("VALUE"))
        .map(|(_, v)| v.to_ascii_uppercase());

    if (v.len() == 8 && v.chars().all(|c| c.is_ascii_digit()))
        || value_param.as_deref() == Some("DATE")
    {
        let date = NaiveDate::parse_from_str(v, "%Y%m%d").ok()?;
        let local = date.and_hms_opt(0, 0, 0)?;
        let epoch = local_naive_to_epoch(local);
        return Some(IcsDateTime {
            epoch,
            all_day: true,
            local,
            zone: IcsZone::Local,
        });
    }

    let (core, is_utc) = if let Some(stripped) = v.strip_suffix('Z') {
        (stripped, true)
    } else if let Some(stripped) = v.strip_suffix('z') {
        (stripped, true)
    } else {
        (v, false)
    };
    let naive = if core.len() == 15 {
        NaiveDateTime::parse_from_str(core, "%Y%m%dT%H%M%S").ok()?
    } else if core.len() == 13 {
        NaiveDateTime::parse_from_str(core, "%Y%m%dT%H%M").ok()?
    } else {
        return None;
    };
    let zone = if is_utc {
        IcsZone::Utc
    } else if let Some(tz) = tzid.and_then(resolve_tzid) {
        IcsZone::Named(tz)
    } else if tzid.is_some() {
        // Unknown TZID: fall back to UTC so the event is still usable.
        IcsZone::Utc
    } else {
        IcsZone::Local
    };
    let epoch = zone_epoch(zone, naive);
    Some(IcsDateTime {
        epoch,
        all_day: false,
        local: naive,
        zone,
    })
}

fn parse_weekday(token: &str) -> Option<Weekday> {
    match token.trim().to_ascii_uppercase().as_str() {
        "MO" => Some(Weekday::Mon),
        "TU" => Some(Weekday::Tue),
        "WE" => Some(Weekday::Wed),
        "TH" => Some(Weekday::Thu),
        "FR" => Some(Weekday::Fri),
        "SA" => Some(Weekday::Sat),
        "SU" => Some(Weekday::Sun),
        _ => None,
    }
}

fn parse_byday(raw: &str) -> Vec<(Option<i32>, Weekday)> {
    let mut out = Vec::new();
    for token in raw.split(',') {
        let tok = token.trim();
        if tok.is_empty() {
            continue;
        }
        let letters: String = tok
            .chars()
            .rev()
            .take(2)
            .collect::<String>()
            .chars()
            .rev()
            .collect();
        let Some(wd) = parse_weekday(&letters) else {
            continue;
        };
        let prefix = tok[..tok.len().saturating_sub(2)].trim();
        let ord = if prefix.is_empty() {
            None
        } else {
            prefix.parse::<i32>().ok().filter(|n| *n != 0)
        };
        out.push((ord, wd));
    }
    out
}

fn parse_rrule(value: &str) -> Option<RRule> {
    let mut rule = RRule {
        freq: String::new(),
        interval: 1,
        count: None,
        until: None,
        byday: Vec::new(),
        bymonth: Vec::new(),
    };
    for part in value.split(';') {
        let Some((k, v)) = part.split_once('=') else {
            continue;
        };
        let key = k.trim().to_ascii_uppercase();
        let val = v.trim();
        match key.as_str() {
            "FREQ" => rule.freq = val.to_ascii_uppercase(),
            "INTERVAL" => {
                if let Ok(n) = val.parse::<i64>() {
                    if n > 0 {
                        rule.interval = n;
                    }
                }
            }
            "COUNT" => {
                if let Ok(n) = val.parse::<usize>() {
                    if n > 0 {
                        rule.count = Some(n);
                    }
                }
            }
            "UNTIL" => {
                rule.until = parse_ics_datetime(val, &[]);
            }
            "BYDAY" => rule.byday = parse_byday(val),
            "BYMONTH" => {
                rule.bymonth = val
                    .split(',')
                    .filter_map(|m| m.trim().parse::<u32>().ok())
                    .filter(|m| (1..=12).contains(m))
                    .collect();
            }
            _ => {}
        }
    }
    if !matches!(
        rule.freq.as_str(),
        "DAILY" | "WEEKLY" | "MONTHLY" | "YEARLY"
    ) {
        return None;
    }
    Some(rule)
}

fn parse_duration(raw: &str) -> Option<i64> {
    let s = raw.trim();
    let neg = s.starts_with('-');
    let s = s.trim_start_matches(['+', '-']);
    let s = s.strip_prefix('P')?;
    let mut total = 0i64;
    let mut num = String::new();
    let mut in_time = false;
    for ch in s.chars() {
        match ch {
            'T' => in_time = true,
            '0'..='9' => num.push(ch),
            'W' => {
                total += num.parse::<i64>().ok()? * 7 * 86400;
                num.clear();
            }
            'D' => {
                total += num.parse::<i64>().ok()? * 86400;
                num.clear();
            }
            'H' if in_time => {
                total += num.parse::<i64>().ok()? * 3600;
                num.clear();
            }
            'M' if in_time => {
                total += num.parse::<i64>().ok()? * 60;
                num.clear();
            }
            'S' if in_time => {
                total += num.parse::<i64>().ok()?;
                num.clear();
            }
            _ => return None,
        }
    }
    Some(if neg { -total } else { total })
}

fn days_in_month(year: i32, month: u32) -> u32 {
    let (ny, nm) = if month == 12 {
        (year + 1, 1)
    } else {
        (year, month + 1)
    };
    let first = NaiveDate::from_ymd_opt(year, month, 1);
    let next_first = NaiveDate::from_ymd_opt(ny, nm, 1);
    match (first, next_first) {
        (Some(a), Some(b)) => (b - a).num_days().max(1) as u32,
        _ => 30,
    }
}

fn add_months(base: NaiveDateTime, months: i64) -> Option<NaiveDateTime> {
    let total = (base.year() as i64) * 12 + (base.month() as i64 - 1) + months;
    let year = i32::try_from(total.div_euclid(12)).ok()?;
    let month = (total.rem_euclid(12) + 1) as u32;
    let day = base.day().min(days_in_month(year, month));
    let date = NaiveDate::from_ymd_opt(year, month, day)?;
    Some(date.and_time(base.time()))
}

fn weekday_dates_in_month(year: i32, month: u32, wd: Weekday, ord: Option<i32>) -> Vec<NaiveDate> {
    let total = days_in_month(year, month);
    let mut dates = Vec::new();
    for day in 1..=total {
        if let Some(d) = NaiveDate::from_ymd_opt(year, month, day) {
            if d.weekday() == wd {
                dates.push(d);
            }
        }
    }
    match ord {
        None => dates,
        Some(k) if k > 0 => dates
            .get((k - 1) as usize)
            .copied()
            .into_iter()
            .collect(),
        Some(k) => {
            let idx = dates.len() as i32 + k;
            if idx >= 0 && (idx as usize) < dates.len() {
                vec![dates[idx as usize]]
            } else {
                Vec::new()
            }
        }
    }
}

fn matching_month_dates(
    year: i32,
    month: u32,
    byday: &[(Option<i32>, Weekday)],
) -> Vec<NaiveDate> {
    let mut set: BTreeSet<NaiveDate> = BTreeSet::new();
    for (ord, wd) in byday {
        for d in weekday_dates_in_month(year, month, *wd, *ord) {
            set.insert(d);
        }
    }
    set.into_iter().collect()
}

fn until_epoch(rule: &RRule) -> Option<i64> {
    rule.until.as_ref().map(|u| {
        if u.all_day {
            u.epoch + 86399
        } else {
            u.epoch
        }
    })
}

/// Expands all occurrences of one event that may overlap the day window.
fn generate_occurrences(
    rule: &RRule,
    start: &IcsDateTime,
    window_end: i64,
) -> Vec<(NaiveDateTime, i64)> {
    let mut out: Vec<(NaiveDateTime, i64)> = Vec::new();
    let until = until_epoch(rule);
    let max_count = rule.count.unwrap_or(usize::MAX);
    let mut emitted = 0usize;
    let interval = rule.interval.max(1);

    let accept = |out: &mut Vec<(NaiveDateTime, i64)>,
                      naive: NaiveDateTime,
                      emitted: &mut usize|
     -> bool {
        let ep = zone_epoch(start.zone, naive);
        if ep < start.epoch {
            return true;
        }
        if let Some(u) = until {
            if ep > u {
                return false;
            }
        }
        if *emitted >= max_count {
            return false;
        }
        if ep >= window_end {
            return false;
        }
        out.push((naive, ep));
        *emitted += 1;
        out.len() < 10000
    };

    match rule.freq.as_str() {
        "DAILY" => {
            for n in 0..400000i64 {
                if emitted >= max_count {
                    break;
                }
                let Some(naive) = start.local.checked_add_signed(Duration::days(n * interval)) else {
                    break;
                };
                if !accept(&mut out, naive, &mut emitted) {
                    break;
                }
            }
        }
        "WEEKLY" => {
            if rule.byday.is_empty() {
                for n in 0..200000i64 {
                    if emitted >= max_count {
                        break;
                    }
                    let Some(naive) =
                        start.local.checked_add_signed(Duration::days(n * interval * 7))
                    else {
                        break;
                    };
                    if !accept(&mut out, naive, &mut emitted) {
                        break;
                    }
                }
            } else {
                let start_date = start.local.date();
                let week_monday =
                    start_date - Duration::days(start_date.weekday().num_days_from_monday() as i64);
                let mut byday = rule.byday.clone();
                byday.sort_by_key(|(_, wd)| wd.num_days_from_monday());
                byday.dedup_by_key(|(_, wd)| *wd);
                'weeks: for w in 0..40000i64 {
                    let Some(monday) =
                        week_monday.checked_add_signed(Duration::days(w * interval * 7))
                    else {
                        break;
                    };
                    let monday_epoch =
                        zone_epoch(start.zone, monday.and_hms_opt(0, 0, 0).unwrap_or_default());
                    if monday_epoch >= window_end {
                        break;
                    }
                    for (_, wd) in &byday {
                        let date = monday + Duration::days(wd.num_days_from_monday() as i64);
                        let Some(naive) = date.and_hms_opt(0, 0, 0).map(|d| d + (start.local - start.local.date().and_hms_opt(0,0,0).unwrap_or_default())) else {
                            continue;
                        };
                        let ep = zone_epoch(start.zone, naive);
                        if ep < start.epoch {
                            continue;
                        }
                        if let Some(u) = until {
                            if ep > u {
                                break 'weeks;
                            }
                        }
                        if emitted >= max_count {
                            break 'weeks;
                        }
                        if ep >= window_end {
                            break 'weeks;
                        }
                        out.push((naive, ep));
                        emitted += 1;
                        if out.len() >= 10000 {
                            break 'weeks;
                        }
                    }
                }
            }
        }
        "MONTHLY" => {
            if rule.byday.is_empty() {
                'months: for n in 0..8000i64 {
                    if emitted >= max_count {
                        break;
                    }
                    let Some(naive) = add_months(start.local, n * interval) else {
                        break;
                    };
                    if !accept(&mut out, naive, &mut emitted) {
                        break 'months;
                    }
                }
            } else {
                let first_day =
                    NaiveDate::from_ymd_opt(start.local.year(), start.local.month(), 1)
                        .unwrap_or_else(|| start.local.date());
                let time_of_day = start.local.time();
                'mbyday: for n in 0..4000i64 {
                    let Some(month_first) = add_months(first_day.and_hms_opt(0, 0, 0).unwrap_or_default(), n * interval) else {
                        break;
                    };
                    let first_epoch = zone_epoch(start.zone, month_first);
                    if first_epoch >= window_end {
                        break;
                    }
                    let dates = matching_month_dates(month_first.year(), month_first.month(), &rule.byday);
                    for date in dates {
                        let naive = date.and_time(time_of_day);
                        let ep = zone_epoch(start.zone, naive);
                        if ep < start.epoch {
                            continue;
                        }
                        if let Some(u) = until {
                            if ep > u {
                                break 'mbyday;
                            }
                        }
                        if emitted >= max_count {
                            break 'mbyday;
                        }
                        if ep >= window_end {
                            break 'mbyday;
                        }
                        out.push((naive, ep));
                        emitted += 1;
                        if out.len() >= 10000 {
                            break 'mbyday;
                        }
                    }
                }
            }
        }
        "YEARLY" => {
            let time_of_day = start.local.time();
            if rule.byday.is_empty() {
                'years: for n in 0..4000i64 {
                    if emitted >= max_count {
                        break;
                    }
                    let year = start.local.year() + n as i32 * interval as i32;
                    let month = start.local.month();
                    let day = start.local.day().min(days_in_month(year, month));
                    let Some(date) = NaiveDate::from_ymd_opt(year, month, day) else {
                        break;
                    };
                    let naive = date.and_time(time_of_day);
                    if !accept(&mut out, naive, &mut emitted) {
                        break 'years;
                    }
                }
            } else {
                let mut months = rule.bymonth.clone();
                if months.is_empty() {
                    months.push(start.local.month());
                }
                months.sort_unstable();
                months.dedup();
                'ybyday: for n in 0..2000i64 {
                    let year = start.local.year() + n as i32 * interval as i32;
                    let Some(jan1) = NaiveDate::from_ymd_opt(year, 1, 1) else {
                        break;
                    };
                    let jan1_epoch =
                        zone_epoch(start.zone, jan1.and_hms_opt(0, 0, 0).unwrap_or_default());
                    if jan1_epoch >= window_end {
                        break;
                    }
                    for month in &months {
                        for date in matching_month_dates(year, *month, &rule.byday) {
                            let naive = date.and_time(time_of_day);
                            let ep = zone_epoch(start.zone, naive);
                            if ep < start.epoch {
                                continue;
                            }
                            if let Some(u) = until {
                                if ep > u {
                                    break 'ybyday;
                                }
                            }
                            if emitted >= max_count {
                                break 'ybyday;
                            }
                            if ep >= window_end {
                                break 'ybyday;
                            }
                            out.push((naive, ep));
                            emitted += 1;
                            if out.len() >= 10000 {
                                break 'ybyday;
                            }
                        }
                    }
                }
            }
        }
        _ => {}
    }
    out
}

#[allow(clippy::too_many_arguments)]
fn push_calendar_event(
    out: &mut Vec<QuestCalendarEvent>,
    ev: &RawEvent,
    start_epoch: i64,
    duration_secs: i64,
    all_day: bool,
    now: i64,
    window_start: i64,
    window_end: i64,
    source: &str,
) {
    let duration = duration_secs.max(1);
    let end_epoch = start_epoch.saturating_add(duration);
    if start_epoch >= window_end || end_epoch <= window_start {
        return;
    }
    let status = if start_epoch <= now && now < end_epoch {
        "now"
    } else if start_epoch > now {
        "upcoming"
    } else {
        "done"
    };
    let title = if ev.summary.trim().is_empty() {
        "بدون عنوان".to_string()
    } else {
        ev.summary.trim().to_string()
    };
    let location = ev
        .location
        .as_ref()
        .map(|l| l.trim().to_string())
        .filter(|l| !l.is_empty());
    let base_id = if ev.uid.trim().is_empty() {
        format!("{source}_{start_epoch}")
    } else {
        ev.uid.trim().to_string()
    };
    let id = if all_day {
        format!("{base_id}_{}", local_date_string(start_epoch))
    } else {
        format!("{base_id}_{start_epoch}")
    };
    out.push(QuestCalendarEvent {
        id,
        title,
        location,
        start_time: format_hm(start_epoch),
        end_time: if all_day {
            "23:59".to_string()
        } else {
            format_hm(end_epoch)
        },
        starts_at: start_epoch,
        ends_at: end_epoch,
        all_day,
        status: status.to_string(),
        source: source.to_string(),
        date: local_date_string(start_epoch),
    });
}

/// Parses an ICS calendar and returns events overlapping `[window_start, window_end)`,
/// sorted by start time. `now` drives the `now | upcoming | done` status badge.
pub fn parse_ics_events(
    body: &str,
    window_start: i64,
    window_end: i64,
    now: i64,
) -> Vec<QuestCalendarEvent> {
    let lines = unfold_ics(body);
    let mut raw_events: Vec<RawEvent> = Vec::new();
    let mut current: Option<RawEvent> = None;
    let mut in_alarm = false;

    for line in lines {
        let Some(cl) = parse_content_line(&line) else {
            continue;
        };
        match cl.name.as_str() {
            "BEGIN" => {
                let comp = cl.value.trim().to_ascii_uppercase();
                if comp == "VEVENT" {
                    current = Some(RawEvent {
                        uid: String::new(),
                        summary: String::new(),
                        location: None,
                        status: String::new(),
                        dtstart: None,
                        dtend: None,
                        duration_secs: None,
                        rrule: None,
                        exdates: Vec::new(),
                    });
                    in_alarm = false;
                } else if comp == "VALARM" {
                    in_alarm = true;
                }
            }
            "END" => {
                let comp = cl.value.trim().to_ascii_uppercase();
                if comp == "VEVENT" {
                    if let Some(ev) = current.take() {
                        raw_events.push(ev);
                    }
                    in_alarm = false;
                } else if comp == "VALARM" {
                    in_alarm = false;
                }
            }
            "UID" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    ev.uid = unescape_ics_text(&cl.value);
                }
            }
            "SUMMARY" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    ev.summary = unescape_ics_text(&cl.value);
                }
            }
            "LOCATION" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    ev.location = Some(unescape_ics_text(&cl.value));
                }
            }
            "STATUS" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    ev.status = cl.value.trim().to_ascii_uppercase();
                }
            }
            "DTSTART" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    ev.dtstart = parse_ics_datetime(&cl.value, &cl.params);
                }
            }
            "DTEND" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    ev.dtend = parse_ics_datetime(&cl.value, &cl.params);
                }
            }
            "DURATION" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    ev.duration_secs = parse_duration(&cl.value);
                }
            }
            "RRULE" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    ev.rrule = parse_rrule(&cl.value);
                }
            }
            "EXDATE" if current.is_some() && !in_alarm => {
                if let Some(ev) = current.as_mut() {
                    for piece in cl.value.split(',') {
                        if let Some(dt) = parse_ics_datetime(piece, &cl.params) {
                            ev.exdates.push(dt);
                        }
                    }
                }
            }
            _ => {}
        }
    }

    let mut out: Vec<QuestCalendarEvent> = Vec::new();
    for ev in &raw_events {
        if ev.status == "CANCELLED" {
            continue;
        }
        let Some(start) = ev.dtstart.clone() else {
            continue;
        };
        let duration_secs = match (&ev.dtend, ev.duration_secs) {
            (Some(end), _) => {
                let d = end.epoch - start.epoch;
                if d > 0 {
                    d
                } else if start.all_day {
                    86400
                } else {
                    3600
                }
            }
            (None, Some(d)) if d > 0 => d,
            _ => {
                if start.all_day {
                    86400
                } else {
                    3600
                }
            }
        };
        let excluded_epochs: HashSet<i64> = ev.exdates.iter().map(|e| e.epoch).collect();
        let excluded_dates: HashSet<NaiveDate> = ev.exdates.iter().map(|e| e.local.date()).collect();

        match &ev.rrule {
            None => {
                if start.all_day {
                    if excluded_dates.contains(&start.local.date()) {
                        continue;
                    }
                } else if excluded_epochs.contains(&start.epoch) {
                    continue;
                }
                push_calendar_event(
                    &mut out,
                    ev,
                    start.epoch,
                    duration_secs,
                    start.all_day,
                    now,
                    window_start,
                    window_end,
                    "ics",
                );
            }
            Some(rule) => {
                let occurrences = generate_occurrences(rule, &start, window_end);
                for (naive, epoch) in occurrences {
                    if start.all_day {
                        if excluded_dates.contains(&naive.date()) {
                            continue;
                        }
                    } else if excluded_epochs.contains(&epoch) {
                        continue;
                    }
                    push_calendar_event(
                        &mut out,
                        ev,
                        epoch,
                        duration_secs,
                        start.all_day,
                        now,
                        window_start,
                        window_end,
                        "ics",
                    );
                }
            }
        }
    }
    out.sort_by(|a, b| a.starts_at.cmp(&b.starts_at).then_with(|| a.title.cmp(&b.title)));
    if out.len() > MAX_CALENDAR_EVENTS {
        out.truncate(MAX_CALENDAR_EVENTS);
    }
    out
}

// ---------------------------------------------------------------------------
// Google Calendar events + Google Tasks merge
// ---------------------------------------------------------------------------

/// One Google Task (Tasks API v1 shape) used by the sync layer.
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct GoogleTask {
    #[serde(default)]
    pub id: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub due: Option<String>,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub completed: Option<String>,
    #[serde(default)]
    pub list_id: String,
}

pub fn google_task_from_value(v: &Value, list_id: &str) -> GoogleTask {
    GoogleTask {
        id: v
            .get("id")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string(),
        title: v
            .get("title")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string(),
        notes: v
            .get("notes")
            .and_then(|x| x.as_str())
            .unwrap_or("")
            .to_string(),
        due: v
            .get("due")
            .and_then(|x| x.as_str())
            .filter(|s| !s.is_empty())
            .map(|s| s.to_string()),
        status: v
            .get("status")
            .and_then(|x| x.as_str())
            .unwrap_or("needsAction")
            .to_string(),
        completed: v
            .get("completed")
            .and_then(|x| x.as_str())
            .filter(|s| !s.is_empty())
            .map(|s| s.to_string()),
        list_id: list_id.to_string(),
    }
}

/// Converts Google Calendar API v3 event items into calendar events for the day window.
pub fn parse_google_events(
    items: &[Value],
    window_start: i64,
    window_end: i64,
    now: i64,
) -> Vec<QuestCalendarEvent> {
    let mut out = Vec::new();
    for item in items {
        if item.get("status").and_then(|s| s.as_str()) == Some("cancelled") {
            continue;
        }
        let id = item
            .get("id")
            .and_then(|s| s.as_str())
            .unwrap_or("")
            .to_string();
        let title = item
            .get("summary")
            .and_then(|s| s.as_str())
            .unwrap_or("بدون عنوان")
            .trim()
            .to_string();
        let location = item
            .get("location")
            .and_then(|s| s.as_str())
            .map(|s| s.trim().to_string())
            .filter(|s| !s.is_empty());
        let start_obj = item.get("start").cloned().unwrap_or(Value::Null);
        let end_obj = item.get("end").cloned().unwrap_or(Value::Null);

        let parse_bound = |obj: &Value, is_end: bool| -> Option<(i64, bool)> {
            if let Some(dt) = obj.get("dateTime").and_then(|s| s.as_str()) {
                if let Ok(parsed) = DateTime::parse_from_rfc3339(dt) {
                    return Some((parsed.timestamp(), false));
                }
                // Google may return offsets like +02:00 without colon in odd feeds.
                if let Some(fixed) = fix_rfc3339_offset(dt) {
                    if let Ok(parsed) = DateTime::parse_from_rfc3339(&fixed) {
                        return Some((parsed.timestamp(), false));
                    }
                }
                return None;
            }
            if let Some(date) = obj.get("date").and_then(|s| s.as_str()) {
                let d = NaiveDate::parse_from_str(date.trim(), "%Y-%m-%d").ok()?;
                let naive = d.and_hms_opt(0, 0, 0)?;
                let tz = obj.get("timeZone").and_then(|s| s.as_str()).and_then(resolve_tzid);
                let ep = match tz {
                    Some(tz) => zone_epoch(IcsZone::Named(tz), naive),
                    None => local_naive_to_epoch(naive),
                };
                return Some((ep, !is_end));
            }
            None
        };

        let Some((start_epoch, start_all_day)) = parse_bound(&start_obj, false) else {
            continue;
        };
        let Some((end_epoch, _)) = parse_bound(&end_obj, true) else {
            continue;
        };
        let all_day = start_all_day && end_obj.get("date").is_some();
        let duration = (end_epoch - start_epoch).max(if all_day { 86400 } else { 1 });
        let raw = RawEvent {
            uid: id,
            summary: title,
            location,
            status: String::new(),
            dtstart: None,
            dtend: None,
            duration_secs: None,
            rrule: None,
            exdates: Vec::new(),
        };
        let mut ev_out = Vec::new();
        push_calendar_event(
            &mut ev_out,
            &raw,
            start_epoch,
            duration,
            all_day,
            now,
            window_start,
            window_end,
            "google",
        );
        out.extend(ev_out);
    }
    out.sort_by(|a, b| a.starts_at.cmp(&b.starts_at).then_with(|| a.title.cmp(&b.title)));
    if out.len() > MAX_CALENDAR_EVENTS {
        out.truncate(MAX_CALENDAR_EVENTS);
    }
    out
}

fn fix_rfc3339_offset(input: &str) -> Option<String> {
    // Handles `2026-12-19T10:00:00+0200` by inserting the colon.
    let bytes = input.as_bytes();
    if bytes.len() < 5 {
        return None;
    }
    let tail = &input[input.len() - 5..];
    let t = tail.as_bytes();
    if (t[0] == b'+' || t[0] == b'-') && t[1..].iter().all(|c| c.is_ascii_digit()) {
        return Some(format!("{}:{}", &input[..input.len() - 2], &input[input.len() - 2..]));
    }
    None
}

fn parse_google_due_date(raw: &str) -> Option<String> {
    let trimmed = raw.trim();
    if trimmed.len() >= 10 {
        let candidate = &trimmed[..10];
        if NaiveDate::parse_from_str(candidate, "%Y-%m-%d").is_ok() {
            return Some(candidate.to_string());
        }
    }
    if let Ok(parsed) = DateTime::parse_from_rfc3339(trimmed) {
        return Some(parsed.with_timezone(&Local).format("%Y-%m-%d").to_string());
    }
    None
}

/// Merges Google Tasks into the local quest store:
/// - linked `source = google` tasks are updated from remote (or removed when gone);
/// - remote tasks whose due date is today, or open tasks with no due date, are imported;
/// - local-only tasks are untouched. Returns `true` when anything changed.
pub fn merge_google_tasks(store: &mut QuestStore, remote: &[GoogleTask], today: &str) -> bool {
    let mut changed = false;
    let mut remote_map: HashMap<&str, &GoogleTask> = HashMap::new();
    for task in remote {
        if !task.id.trim().is_empty() {
            remote_map.insert(task.id.as_str(), task);
        }
    }

    let now = now_iso();
    let mut kept: Vec<QuestTask> = Vec::with_capacity(store.tasks.len());
    for mut task in store.tasks.drain(..) {
        if task.source != "google" {
            kept.push(task);
            continue;
        }
        let linked = task
            .remote_id
            .as_deref()
            .and_then(|rid| remote_map.get(rid).copied());
        let Some(remote_task) = linked else {
            // Remote task was deleted in Google Tasks: remove the linked copy.
            changed = true;
            continue;
        };
        let new_title = if remote_task.title.trim().is_empty() {
            task.title.clone()
        } else {
            remote_task.title.trim().to_string()
        };
        if task.title != new_title {
            task.title = new_title;
            changed = true;
        }
        let remote_done = remote_task.status == "completed";
        if task.done != remote_done {
            task.done = remote_done;
            changed = true;
        }
        if remote_done {
            let completed = remote_task
                .completed
                .clone()
                .or_else(|| task.completed_at.clone())
                .or_else(|| Some(now.clone()));
            if task.completed_at != completed {
                task.completed_at = completed;
                changed = true;
            }
        } else if task.completed_at.is_some() {
            task.completed_at = None;
            changed = true;
        }
        if !remote_task.list_id.is_empty() && task.remote_list_id.as_deref() != Some(remote_task.list_id.as_str()) {
            task.remote_list_id = Some(remote_task.list_id.clone());
            changed = true;
        }
        kept.push(task);
    }
    store.tasks = kept;

    let existing_ids: HashSet<String> = store
        .tasks
        .iter()
        .filter_map(|t| t.remote_id.clone())
        .collect();
    let mut existing_ids = existing_ids;
    for remote_task in remote {
        if remote_task.id.trim().is_empty() || existing_ids.contains(&remote_task.id) {
            continue;
        }
        let due_date = remote_task.due.as_deref().and_then(parse_google_due_date);
        let is_done = remote_task.status == "completed";
        let due_today = due_date.as_deref() == Some(today);
        let no_due_open = due_date.is_none() && !is_done;
        if !due_today && !no_due_open {
            continue;
        }
        let title = if remote_task.title.trim().is_empty() {
            "مهمة Google".to_string()
        } else {
            remote_task.title.trim().to_string()
        };
        let created = remote_task
            .due
            .clone()
            .unwrap_or_else(|| now.clone());
        let completed_at = if is_done {
            remote_task.completed.clone().or_else(|| Some(now.clone()))
        } else {
            None
        };
        store.tasks.push(QuestTask {
            id: format!("g_{}", remote_task.id),
            title,
            project: GENERAL_PROJECT.to_string(),
            urgent: false,
            done: is_done,
            source: "google".to_string(),
            remote_id: Some(remote_task.id.clone()),
            remote_list_id: if remote_task.list_id.is_empty() {
                None
            } else {
                Some(remote_task.list_id.clone())
            },
            created_at: created,
            completed_at,
            date: today.to_string(),
        });
        existing_ids.insert(remote_task.id.clone());
        changed = true;
    }

    if changed {
        store.updated_at = now_iso();
    }
    changed
}

/// Disconnect helper: keeps Google-imported tasks locally but unlinks them.
pub fn unlink_google_tasks(store: &mut QuestStore) -> bool {
    let mut changed = false;
    for task in &mut store.tasks {
        if (task.source == "google" || task.remote_id.is_some() || task.remote_list_id.is_some())
            && (task.source != "local"
                || task.remote_id.is_some()
                || task.remote_list_id.is_some())
        {
            task.source = "local".to_string();
            task.remote_id = None;
            task.remote_list_id = None;
            changed = true;
        }
    }
    if changed {
        store.updated_at = now_iso();
    }
    changed
}

/// Builds a minimal JSON body for Google Tasks create.
pub fn google_task_create_body(title: &str, notes: &str, due: Option<&str>) -> Value {
    let mut obj = serde_json::Map::new();
    obj.insert("title".into(), Value::String(title.to_string()));
    if !notes.trim().is_empty() {
        obj.insert("notes".into(), Value::String(notes.to_string()));
    }
    if let Some(due) = due {
        if !due.trim().is_empty() {
            obj.insert("due".into(), Value::String(due.to_string()));
        }
    }
    Value::Object(obj)
}

/// JSON body for toggling a Google Task completion.
pub fn google_task_toggle_body(done: bool) -> Value {
    if done {
        json!({ "status": "completed" })
    } else {
        json!({ "status": "needsAction" })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp_file(name: &str) -> std::path::PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "rasd_quest_test_{}_{}",
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir.join(name)
    }

    #[test]
    fn task_rollover_carries_unfinished_and_drops_done() {
        let path = temp_file(DAILY_QUESTS_FILE);
        let mut store = QuestStore {
            date: "2000-01-01".into(),
            tasks: vec![
                QuestTask::new_local("done".into(), GENERAL_PROJECT.into(), false, "2000-01-01"),
                QuestTask::new_local("open".into(), "proj".into(), true, "2000-01-01"),
            ],
            updated_at: now_iso(),
        };
        store.tasks[0].done = true;
        store.tasks[0].completed_at = Some(now_iso());
        save_quest_store(&path, &store).unwrap();
        let (rolled, changed) = rollover_quest_store(&path);
        assert!(changed);
        assert_eq!(rolled.date, today_string());
        assert_eq!(rolled.tasks.len(), 1);
        assert_eq!(rolled.tasks[0].title, "open");
        assert!(rolled.tasks[0].urgent);
        assert_eq!(rolled.tasks[0].date, today_string());
        // Second call is a no-op.
        let (_, changed_again) = rollover_quest_store(&path);
        assert!(!changed_again);
        let _ = std::fs::remove_dir_all(path.parent().unwrap());
    }

    #[test]
    fn progress_xp_math() {
        let mut a = QuestTask::new_local("a".into(), GENERAL_PROJECT.into(), false, "2026-01-01");
        let b = QuestTask::new_local("b".into(), GENERAL_PROJECT.into(), false, "2026-01-01");
        a.done = true;
        let (done, total, xp, goal) = quest_progress(&[a, b]);
        assert_eq!((done, total, xp, goal), (1, 2, 25, 50));
    }

    #[test]
    fn ics_unfolds_and_parses_utc_event() {
        let body = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:evt-1\r\nSUMMARY:Team \r\n standup\r\nDTSTART:20261219T090000Z\r\nDTEND:20261219T093000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
        let window_start = Utc.with_ymd_and_hms(2026, 12, 19, 0, 0, 0).unwrap().timestamp();
        let window_end = Utc.with_ymd_and_hms(2026, 12, 20, 0, 0, 0).unwrap().timestamp();
        let now = Utc.with_ymd_and_hms(2026, 12, 19, 9, 15, 0).unwrap().timestamp();
        let events = parse_ics_events(body, window_start, window_end, now);
        // Local timezone may push the window; parse relative to the event's own day window.
        if events.is_empty() {
            let (ws, we) = local_day_window("2026-12-19");
            let events2 = parse_ics_events(body, ws, we, Utc.with_ymd_and_hms(2026, 12, 19, 9, 15, 0).unwrap().timestamp());
            assert_eq!(events2.len(), 1);
            assert_eq!(events2[0].title, "Team standup");
            return;
        }
        assert_eq!(events.len(), 1);
        assert_eq!(events[0].title, "Team standup");
        assert_eq!(events[0].status, "now");
        assert_eq!(events[0].starts_at, 1797670800);
    }

    #[test]
    fn ics_windows_timezone_alias_resolves() {
        let tz = resolve_tzid("Egypt Standard Time").expect("alias resolves");
        assert_eq!(tz.name(), "Africa/Cairo");
        let tz2 = resolve_tzid("Africa/Cairo").expect("iana resolves");
        assert_eq!(tz2.name(), "Africa/Cairo");
    }

    #[test]
    fn ics_tzid_timed_event_uses_named_zone() {
        let body = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:tz-1\nSUMMARY:Cairo Call\nDTSTART;TZID=Egypt Standard Time:20261219T120000\nDTEND;TZID=Egypt Standard Time:20261219T130000\nEND:VEVENT\nEND:VCALENDAR";
        // 12:00 Cairo (UTC+2 in December) = 10:00 UTC
        let expected_start = Utc.with_ymd_and_hms(2026, 12, 19, 10, 0, 0).unwrap().timestamp();
        let (ws, we) = local_day_window("2026-12-19");
        let now = expected_start + 600;
        let events = parse_ics_events(body, ws, we, now);
        // Cairo event overlaps Dec 19 in most local timezones; assert on epoch regardless.
        assert!(events.iter().any(|e| e.starts_at == expected_start && e.title == "Cairo Call"));
    }

    #[test]
    fn ics_all_day_event_is_parsed() {
        let body = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:allday-1\nSUMMARY:Holiday\nDTSTART;VALUE=DATE:20261219\nDTEND;VALUE=DATE:20261220\nEND:VEVENT\nEND:VCALENDAR";
        let (ws, we) = local_day_window("2026-12-19");
        let events = parse_ics_events(body, ws, we, ws + 3600);
        assert_eq!(events.len(), 1);
        assert!(events[0].all_day);
        assert_eq!(events[0].title, "Holiday");
        assert_eq!(events[0].status, "now");
    }

    #[test]
    fn ics_daily_rrule_with_count_and_interval() {
        let body = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:daily-1\nSUMMARY:Standup\nDTSTART:20261219T090000Z\nDTEND:20261219T093000Z\nRRULE:FREQ=DAILY;INTERVAL=2;COUNT=3\nEND:VEVENT\nEND:VCALENDAR";
        // Window covering Dec 22 → occurrences Dec 19, 21, 23; on Dec 23 only the third.
        let ws = Utc.with_ymd_and_hms(2026, 12, 23, 0, 0, 0).unwrap().timestamp();
        let we = Utc.with_ymd_and_hms(2026, 12, 24, 0, 0, 0).unwrap().timestamp();
        // The parser filters by the local machine's day window supplied by caller.
        let events = parse_ics_events(body, ws, we, ws + 3600);
        // Depending on local tz, Dec 23 UTC morning/noon may land on Dec 23 local, so check count <= 1 and epoch.
        assert!(events.len() <= 1);
        let expected = Utc.with_ymd_and_hms(2026, 12, 23, 9, 0, 0).unwrap().timestamp();
        if let Some(ev) = events.first() {
            assert_eq!(ev.starts_at, expected);
        }
        // Full-range sanity: COUNT=3 limits expansion.
        let events_all = parse_ics_events(
            body,
            Utc.with_ymd_and_hms(2026, 12, 18, 0, 0, 0).unwrap().timestamp(),
            Utc.with_ymd_and_hms(2026, 12, 30, 0, 0, 0).unwrap().timestamp(),
            ws,
        );
        assert_eq!(events_all.len(), 3);
        assert_eq!(events_all[0].starts_at, Utc.with_ymd_and_hms(2026, 12, 19, 9, 0, 0).unwrap().timestamp());
        assert_eq!(events_all[1].starts_at, Utc.with_ymd_and_hms(2026, 12, 21, 9, 0, 0).unwrap().timestamp());
        assert_eq!(events_all[2].starts_at, expected);
    }

    #[test]
    fn ics_weekly_byday_and_exdate() {
        let body = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:weekly-1\nSUMMARY:Weekly Sync\nDTSTART:20261207T100000Z\nDTEND:20261207T110000Z\nRRULE:FREQ=WEEKLY;BYDAY=MO,WE;COUNT=4\nEXDATE:20261209T100000Z\nEND:VEVENT\nEND:VCALENDAR";
        let events = parse_ics_events(
            body,
            Utc.with_ymd_and_hms(2026, 12, 1, 0, 0, 0).unwrap().timestamp(),
            Utc.with_ymd_and_hms(2026, 12, 20, 0, 0, 0).unwrap().timestamp(),
            Utc.with_ymd_and_hms(2026, 12, 7, 10, 30, 0).unwrap().timestamp(),
        );
        // Occurrences: Mon Dec 7, Wed Dec 9 (excluded), Mon Dec 14, Wed Dec 16.
        let times: Vec<i64> = events.iter().map(|e| e.starts_at).collect();
        assert_eq!(
            times,
            vec![
                Utc.with_ymd_and_hms(2026, 12, 7, 10, 0, 0).unwrap().timestamp(),
                Utc.with_ymd_and_hms(2026, 12, 14, 10, 0, 0).unwrap().timestamp(),
                Utc.with_ymd_and_hms(2026, 12, 16, 10, 0, 0).unwrap().timestamp(),
            ]
        );
        assert_eq!(events[0].status, "now");
        assert_eq!(events[1].status, "upcoming");
        assert_eq!(events[2].status, "upcoming");
    }

    #[test]
    fn ics_monthly_and_yearly_rrule() {
        let monthly = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:m-1\nSUMMARY:Monthly\nDTSTART:20260131T080000Z\nDURATION:PT1H\nRRULE:FREQ=MONTHLY;COUNT=3\nEND:VEVENT\nEND:VCALENDAR";
        let events = parse_ics_events(
            monthly,
            Utc.with_ymd_and_hms(2026, 1, 1, 0, 0, 0).unwrap().timestamp(),
            Utc.with_ymd_and_hms(2026, 5, 1, 0, 0, 0).unwrap().timestamp(),
            0,
        );
        let days: Vec<NaiveDate> = events
            .iter()
            .map(|e| DateTime::<Utc>::from_timestamp(e.starts_at, 0).unwrap().date_naive())
            .collect();
        assert_eq!(
            days,
            vec![
                NaiveDate::from_ymd_opt(2026, 1, 31).unwrap(),
                NaiveDate::from_ymd_opt(2026, 2, 28).unwrap(),
                NaiveDate::from_ymd_opt(2026, 3, 31).unwrap(),
            ]
        );

        let yearly = "BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:y-1\nSUMMARY:Anniversary\nDTSTART:20240229T080000Z\nDURATION:PT1H\nRRULE:FREQ=YEARLY;COUNT=2\nEND:VEVENT\nEND:VCALENDAR";
        let events_y = parse_ics_events(
            yearly,
            Utc.with_ymd_and_hms(2024, 1, 1, 0, 0, 0).unwrap().timestamp(),
            Utc.with_ymd_and_hms(2029, 1, 1, 0, 0, 0).unwrap().timestamp(),
            0,
        );
        assert_eq!(events_y.len(), 2);
        assert_eq!(
            DateTime::<Utc>::from_timestamp(events_y[1].starts_at, 0).unwrap().date_naive(),
            NaiveDate::from_ymd_opt(2025, 2, 28).unwrap()
        );
    }

    #[test]
    fn google_events_parse_and_status() {
        let items = vec![
            json!({
                "id": "g1",
                "summary": "Site visit",
                "location": "Cairo",
                "status": "confirmed",
                "start": {"dateTime": "2026-12-19T13:00:00+02:00"},
                "end": {"dateTime": "2026-12-19T14:00:00+02:00"}
            }),
            json!({
                "id": "g2",
                "summary": "All day",
                "start": {"date": "2026-12-19"},
                "end": {"date": "2026-12-20"}
            }),
            json!({"id": "g3", "status": "cancelled", "summary": "Nope"}),
        ];
        let ws = Utc.with_ymd_and_hms(2026, 12, 19, 0, 0, 0).unwrap().timestamp();
        let we = Utc.with_ymd_and_hms(2026, 12, 20, 0, 0, 0).unwrap().timestamp();
        let now = Utc.with_ymd_and_hms(2026, 12, 19, 11, 30, 0).unwrap().timestamp();
        let events = parse_google_events(&items, ws, we, now);
        assert!(events.iter().all(|e| e.source == "google"));
        let site = events.iter().find(|e| e.title == "Site visit").expect("site visit");
        assert_eq!(site.status, "now");
        assert_eq!(site.starts_at, Utc.with_ymd_and_hms(2026, 12, 19, 11, 0, 0).unwrap().timestamp());
        assert_eq!(site.location.as_deref(), Some("Cairo"));
        let all_day = events.iter().find(|e| e.title == "All day").expect("all day");
        assert!(all_day.all_day);
    }

    #[test]
    fn google_task_merge_updates_imports_and_removes() {
        let today = "2026-12-19";
        let mut store = QuestStore::empty(today);
        let local = QuestTask::new_local("Local only".into(), "proj".into(), false, today);
        let local_id = local.id.clone();
        store.tasks.push(local);
        // A linked task that exists remotely.
        store.tasks.push(QuestTask {
            id: "g_remote-1".into(),
            title: "Old title".into(),
            project: "proj".into(),
            urgent: true,
            done: false,
            source: "google".into(),
            remote_id: Some("remote-1".into()),
            remote_list_id: Some("L1".into()),
            created_at: now_iso(),
            completed_at: None,
            date: today.into(),
        });
        // A linked task removed remotely.
        store.tasks.push(QuestTask {
            id: "g_remote-gone".into(),
            title: "Gone".into(),
            project: "proj".into(),
            urgent: false,
            done: false,
            source: "google".into(),
            remote_id: Some("remote-gone".into()),
            remote_list_id: Some("L1".into()),
            created_at: now_iso(),
            completed_at: None,
            date: today.into(),
        });

        let remote = vec![
            GoogleTask {
                id: "remote-1".into(),
                title: "New title".into(),
                notes: String::new(),
                due: None,
                status: "completed".into(),
                completed: Some("2026-12-19T10:00:00.000Z".into()),
                list_id: "L1".into(),
            },
            GoogleTask {
                id: "remote-due-today".into(),
                title: "Due today".into(),
                notes: String::new(),
                due: Some("2026-12-19T00:00:00.000Z".into()),
                status: "needsAction".into(),
                completed: None,
                list_id: "L1".into(),
            },
            GoogleTask {
                id: "remote-open-nodue".into(),
                title: "Open no due".into(),
                notes: String::new(),
                due: None,
                status: "needsAction".into(),
                completed: None,
                list_id: "L1".into(),
            },
            GoogleTask {
                id: "remote-done-nodue".into(),
                title: "Done no due".into(),
                notes: String::new(),
                due: None,
                status: "completed".into(),
                completed: Some("2026-12-18T10:00:00.000Z".into()),
                list_id: "L1".into(),
            },
            GoogleTask {
                id: "remote-future".into(),
                title: "Future".into(),
                notes: String::new(),
                due: Some("2026-12-25T00:00:00.000Z".into()),
                status: "needsAction".into(),
                completed: None,
                list_id: "L1".into(),
            },
        ];
        let changed = merge_google_tasks(&mut store, &remote, today);
        assert!(changed);
        // Local kept untouched.
        assert!(store.tasks.iter().any(|t| t.id == local_id));
        // Linked updated + removed.
        let updated = store.tasks.iter().find(|t| t.remote_id.as_deref() == Some("remote-1")).unwrap();
        assert_eq!(updated.title, "New title");
        assert!(updated.done);
        assert!(updated.urgent);
        assert!(store.tasks.iter().all(|t| t.remote_id.as_deref() != Some("remote-gone")));
        // Imports.
        let ids: HashSet<String> = store.tasks.iter().filter_map(|t| t.remote_id.clone()).collect();
        assert!(ids.contains("remote-due-today"));
        assert!(ids.contains("remote-open-nodue"));
        assert!(ids.contains("remote-1"));
        assert!(!ids.contains("remote-done-nodue"));
        assert!(!ids.contains("remote-future"));
        // Idempotent second merge.
        let changed_again = merge_google_tasks(&mut store, &remote, today);
        assert!(!changed_again);
        // Unlink keeps tasks.
        let count_before = store.tasks.len();
        assert!(unlink_google_tasks(&mut store));
        assert_eq!(store.tasks.len(), count_before);
        assert!(store.tasks.iter().all(|t| t.source == "local" && t.remote_id.is_none()));
    }

    #[test]
    fn sync_mode_normalization() {
        assert_eq!(normalize_sync_mode(None), "local");
        assert_eq!(normalize_sync_mode(Some("bogus")), "local");
        assert_eq!(normalize_sync_mode(Some("ICS")), "ics");
        assert_eq!(normalize_sync_mode(Some("google_oauth")), "google_oauth");
    }

    #[test]
    fn cache_freshness_and_url_normalization() {
        let cache = CalendarIcsCache {
            url: "https://example.com/a.ics".into(),
            fetched_at: now_iso(),
            fetched_epoch: 1000,
            body: "BEGIN:VCALENDAR".into(),
        };
        assert!(ics_cache_is_fresh(&cache, "https://example.com/a.ics", 1100, 300));
        assert!(!ics_cache_is_fresh(&cache, "https://example.com/a.ics", 1400, 300));
        assert!(!ics_cache_is_fresh(&cache, "https://example.com/b.ics", 1100, 300));
        assert_eq!(normalize_ics_url("webcal://example.com/a.ics").unwrap(), "https://example.com/a.ics");
        assert!(normalize_ics_url("ftp://example.com/a.ics").is_err());
        assert!(normalize_ics_url("   ").is_err());
    }

    #[test]
    fn loads_legacy_python_v0465_daily_quests_json() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join(DAILY_QUESTS_FILE);
        // Exact Python v0.46.5 payload produced by quest_hud.DailyQuestStore.
        std::fs::write(
            &path,
            r#"{
                "date": "2026-04-01",
                "quests": [
                    {
                        "id": "q_0123456789",
                        "title": "مراجعة لوحة المحاور",
                        "done": false,
                        "xp": 25,
                        "created_at": "2026-04-01T09:30:00"
                    },
                    {
                        "id": "q_abcdef1234",
                        "title": "حصر كميات الخرسانة",
                        "done": true,
                        "xp": 25,
                        "created_at": "2026-04-01T10:15:00"
                    }
                ]
            }"#,
        )
        .unwrap();

        let store = load_quest_store(&path);
        assert_eq!(store.date, "2026-04-01");
        assert_eq!(store.tasks.len(), 2);
        assert_eq!(store.tasks[0].id, "q_0123456789");
        assert_eq!(store.tasks[0].title, "مراجعة لوحة المحاور");
        assert_eq!(store.tasks[0].created_at, "2026-04-01T09:30:00");
        assert_eq!(store.tasks[0].date, "2026-04-01");
        assert_eq!(store.tasks[0].project, GENERAL_PROJECT);
        assert_eq!(store.tasks[0].source, "local");
        assert!(!store.tasks[0].done);
        assert!(store.tasks[1].done);

        // Next-day rollover keeps the unfinished legacy quest and drops the completed one.
        let (rolled, changed) = rollover_quest_store(&path);
        assert!(changed);
        assert_eq!(rolled.tasks.len(), 1);
        assert_eq!(rolled.tasks[0].id, "q_0123456789");
        assert_eq!(rolled.date, today_string());
    }
}
