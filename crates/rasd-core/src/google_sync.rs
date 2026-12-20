//! Phase 7 — pure-Rust Google OAuth2 (PKCE S256 + loopback) and Google
//! Calendar API v3 / Tasks API v1 helpers. Zero OS-specific imports.

use crate::config::write_json_atomic;
use crate::quest::{describe_ureq_error, google_task_from_value, GoogleTask};
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use base64::Engine;
use chrono::{DateTime, Duration as ChronoDuration, Utc};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::io::{Cursor, Read};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::{Duration, Instant};
use tiny_http::{Header, Response, Server};

pub const GOOGLE_OAUTH_CLIENT_FILE: &str = "google_oauth_client.json";
pub const GOOGLE_OAUTH_TOKENS_FILE: &str = "google_oauth_tokens.json";

pub const GOOGLE_AUTH_URL: &str = "https://accounts.google.com/o/oauth2/v2/auth";
pub const GOOGLE_TOKEN_URL: &str = "https://oauth2.googleapis.com/token";
pub const GOOGLE_USERINFO_URL: &str = "https://openidconnect.googleapis.com/v1/userinfo";
pub const GOOGLE_REVOKE_URL: &str = "https://oauth2.googleapis.com/revoke";
pub const GOOGLE_TASKS_API: &str = "https://tasks.googleapis.com/tasks/v1";
pub const GOOGLE_CALENDAR_API: &str = "https://www.googleapis.com/calendar/v3";

pub const GOOGLE_SCOPES: [&str; 4] = [
    "openid",
    "email",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/tasks",
];

const MAX_API_BODY: u64 = 4 * 1024 * 1024;

fn deserialize_epoch_secs<'de, D>(deserializer: D) -> Result<i64, D::Error>
where
    D: serde::Deserializer<'de>,
{
    let val = Value::deserialize(deserializer)?;
    match val {
        Value::Number(n) => {
            if let Some(i) = n.as_i64() {
                Ok(i)
            } else if let Some(f) = n.as_f64() {
                Ok(f.trunc() as i64)
            } else {
                Ok(0)
            }
        }
        Value::String(s) => Ok(s
            .trim()
            .parse::<i64>()
            .or_else(|_| s.trim().parse::<f64>().map(|f| f.trunc() as i64))
            .unwrap_or(0)),
        _ => Ok(0),
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct GoogleOAuthClient {
    #[serde(alias = "client_id")]
    pub client_id: String,
    #[serde(default, alias = "client_secret")]
    pub client_secret: String,
    #[serde(default)]
    pub source: String,
    #[serde(default, alias = "saved_at")]
    pub saved_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct GoogleOAuthTokens {
    #[serde(default, alias = "access_token")]
    pub access_token: String,
    #[serde(default, alias = "refresh_token")]
    pub refresh_token: String,
    #[serde(default, alias = "token_type")]
    pub token_type: String,
    #[serde(default)]
    pub scope: String,
    #[serde(default, alias = "expires_at", deserialize_with = "deserialize_epoch_secs")]
    pub expires_at: i64,
    #[serde(default, alias = "account_email")]
    pub email: String,
    #[serde(default, alias = "updated_at")]
    pub updated_at: String,
}

pub fn client_path(dir: &Path) -> PathBuf {
    dir.join(GOOGLE_OAUTH_CLIENT_FILE)
}

pub fn tokens_path(dir: &Path) -> PathBuf {
    dir.join(GOOGLE_OAUTH_TOKENS_FILE)
}

pub fn load_client(dir: &Path) -> Option<GoogleOAuthClient> {
    let text = std::fs::read_to_string(client_path(dir)).ok()?;
    if let Ok(client) = serde_json::from_str::<GoogleOAuthClient>(&text) {
        if !client.client_id.trim().is_empty() {
            return Some(client);
        }
    }
    // Fallback for Python v0.46.5 wrapped `{installed: {...}}` / `{web: {...}}` files.
    parse_credentials_json(&text, "legacy").ok()
}

pub fn save_client(dir: &Path, client: &GoogleOAuthClient) -> Result<(), String> {
    let value = serde_json::to_value(client).map_err(|e| e.to_string())?;
    write_json_atomic(&client_path(dir), &value).map_err(|e| e.to_string())
}

pub fn load_tokens(dir: &Path) -> Option<GoogleOAuthTokens> {
    let text = std::fs::read_to_string(tokens_path(dir)).ok()?;
    let tokens = serde_json::from_str::<GoogleOAuthTokens>(&text).ok()?;
    if tokens.access_token.trim().is_empty() && tokens.refresh_token.trim().is_empty() {
        None
    } else {
        Some(tokens)
    }
}

pub fn save_tokens(dir: &Path, tokens: &GoogleOAuthTokens) -> Result<(), String> {
    let value = serde_json::to_value(tokens).map_err(|e| e.to_string())?;
    write_json_atomic(&tokens_path(dir), &value).map_err(|e| e.to_string())
}

pub fn delete_tokens(dir: &Path) -> Result<(), String> {
    let path = tokens_path(dir);
    match std::fs::remove_file(&path) {
        Ok(()) => Ok(()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(e) => Err(format!("تعذر حذف ملف رموز Google: {e}")),
    }
}

/// Parses a Google Cloud `credentials.json` (installed / web / flat) or manual values.
pub fn parse_credentials_json(text: &str, source: &str) -> Result<GoogleOAuthClient, String> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return Err("ملف بيانات Google فارغ.".into());
    }
    let value: Value = serde_json::from_str(trimmed)
        .map_err(|e| format!("ملف JSON غير صالح لبيانات Google: {e}"))?;
    let inner = value
        .get("installed")
        .or_else(|| value.get("web"))
        .unwrap_or(&value);
    let read = |camel: &str, snake: &str| -> String {
        inner
            .get(camel)
            .or_else(|| inner.get(snake))
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_string()
    };
    let client_id = read("clientId", "client_id");
    let client_secret = read("clientSecret", "client_secret");
    validate_client_fields(&client_id, &client_secret)?;
    Ok(GoogleOAuthClient {
        client_id,
        client_secret,
        source: source.to_string(),
        saved_at: crate::quest::now_iso(),
    })
}

pub fn validate_client_fields(client_id: &str, client_secret: &str) -> Result<(), String> {
    let id = client_id.trim();
    if id.is_empty() {
        return Err("Client ID مطلوب.".into());
    }
    if id.chars().any(|c| c.is_whitespace()) {
        return Err("Client ID يحتوي على مسافات غير صالحة.".into());
    }
    if client_secret.chars().any(|c| c.is_whitespace()) {
        return Err("Client Secret يحتوي على مسافات غير صالحة.".into());
    }
    Ok(())
}

pub fn manual_client(client_id: &str, client_secret: &str) -> Result<GoogleOAuthClient, String> {
    let id = client_id.trim();
    let secret = client_secret.trim();
    validate_client_fields(id, secret)?;
    Ok(GoogleOAuthClient {
        client_id: id.to_string(),
        client_secret: secret.to_string(),
        source: "manual".to_string(),
        saved_at: crate::quest::now_iso(),
    })
}

// ---------------------------------------------------------------------------
// PKCE S256 + authorize URL
// ---------------------------------------------------------------------------

const PKCE_ALPHABET: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~";

pub fn generate_code_verifier() -> String {
    let mut out = String::with_capacity(64);
    for _ in 0..64 {
        let byte: u8 = rand::random();
        out.push(PKCE_ALPHABET[(byte as usize) % PKCE_ALPHABET.len()] as char);
    }
    out
}

pub fn pkce_challenge(verifier: &str) -> String {
    let digest = Sha256::digest(verifier.as_bytes());
    URL_SAFE_NO_PAD.encode(digest)
}

pub fn generate_pkce_pair() -> (String, String) {
    let verifier = generate_code_verifier();
    let challenge = pkce_challenge(&verifier);
    (verifier, challenge)
}

pub fn generate_state() -> String {
    let bytes: [u8; 16] = rand::random();
    bytes.iter().map(|b| format!("{:02x}", b)).collect()
}

pub fn build_auth_url(client_id: &str, redirect_uri: &str, state: &str, code_challenge: &str) -> String {
    let mut url = url::Url::parse(GOOGLE_AUTH_URL).expect("valid Google auth URL");
    {
        let mut pairs = url.query_pairs_mut();
        pairs.append_pair("client_id", client_id);
        pairs.append_pair("redirect_uri", redirect_uri);
        pairs.append_pair("response_type", "code");
        pairs.append_pair("scope", &GOOGLE_SCOPES.join(" "));
        pairs.append_pair("access_type", "offline");
        pairs.append_pair("prompt", "consent");
        pairs.append_pair("include_granted_scopes", "true");
        pairs.append_pair("state", state);
        pairs.append_pair("code_challenge", code_challenge);
        pairs.append_pair("code_challenge_method", "S256");
    }
    url.to_string()
}

// ---------------------------------------------------------------------------
// Loopback OAuth flow (127.0.0.1:<ephemeral>/callback)
// ---------------------------------------------------------------------------

pub struct OAuthSession {
    server: Server,
    pub redirect_uri: String,
    pub state: String,
    pub code_verifier: String,
    pub auth_url: String,
    pub client: GoogleOAuthClient,
}

impl OAuthSession {
    pub fn start(client: GoogleOAuthClient) -> Result<Self, String> {
        let server = Server::http("127.0.0.1:0")
            .map_err(|e| format!("تعذر تشغيل خادم الاتصال المحلي: {e}"))?;
        let addr = server
            .server_addr()
            .to_ip()
            .ok_or_else(|| "تعذر تحديد منفذ خادم الاتصال المحلي.".to_string())?;
        let redirect_uri = format!("http://127.0.0.1:{}/callback", addr.port());
        let (code_verifier, code_challenge) = generate_pkce_pair();
        let state = generate_state();
        let auth_url = build_auth_url(&client.client_id, &redirect_uri, &state, &code_challenge);
        Ok(Self {
            server,
            redirect_uri,
            state,
            code_verifier,
            auth_url,
            client,
        })
    }

    /// Blocks until Google redirects to the loopback callback, `cancel` is raised,
    /// or `timeout` elapses. Responds with an RTL Arabic HTML page.
    pub fn wait_for_code(&self, cancel: &AtomicBool, timeout: Duration) -> Result<String, String> {
        let deadline = Instant::now() + timeout;
        loop {
            if cancel.load(Ordering::SeqCst) {
                return Err("تم إلغاء الاتصال بحساب Google.".into());
            }
            if Instant::now() >= deadline {
                return Err("انتهت مهلة الاتصال بحساب Google. حاول مرة أخرى.".into());
            }
            let remaining = deadline.saturating_duration_since(Instant::now());
            let wait = remaining.min(Duration::from_millis(200));
            match self.server.recv_timeout(wait) {
                Ok(Some(request)) => {
                    let raw_url = request.url().to_string();
                    let (path, query) = match raw_url.split_once('?') {
                        Some((p, q)) => (p, q),
                        None => (raw_url.as_str(), ""),
                    };
                    if path != "/callback" {
                        let page = callback_html(
                            false,
                            "راصد — Google",
                            "الصفحة غير معروفة",
                            "هذا العنوان ليس مسار اتصال Google في راصد.",
                        );
                        let _ = request.respond(html_response(page, 404));
                        continue;
                    }
                    let params: HashMap<String, String> =
                        url::form_urlencoded::parse(query.as_bytes()).into_owned().collect();
                    if let Some(err) = params.get("error") {
                        let message = if err == "access_denied" {
                            "تم رفض منح الصلاحيات لحساب Google.".to_string()
                        } else {
                            format!("رفض Google الاتصال: {err}")
                        };
                        let page = callback_html(
                            false,
                            "راصد — لم يكتمل الاتصال",
                            "لم يكتمل الاتصال بحساب Google",
                            &message,
                        );
                        let _ = request.respond(html_response(page, 200));
                        return Err(message);
                    }
                    let state_ok = params
                        .get("state")
                        .map(|s| s == &self.state)
                        .unwrap_or(false);
                    if !state_ok {
                        let page = callback_html(
                            false,
                            "راصد — طلب غير صالح",
                            "فشل التحقق من حالة الطلب",
                            "أعد المحاولة من إعدادات راصد.",
                        );
                        let _ = request.respond(html_response(page, 400));
                        return Err("فشل التحقق من حالة طلب Google (state mismatch).".into());
                    }
                    let Some(code) = params.get("code").filter(|c| !c.trim().is_empty()) else {
                        let page = callback_html(
                            false,
                            "راصد — لم يكتمل الاتصال",
                            "لم يصل رمز التفويض من Google",
                            "أعد المحاولة من إعدادات راصد.",
                        );
                        let _ = request.respond(html_response(page, 400));
                        return Err("لم يصل رمز التفويض من Google.".into());
                    };
                    let page = callback_html(
                        true,
                        "راصد — تم الاتصال",
                        "تم الاتصال بحساب Google بنجاح",
                        "يمكنك إغلاق هذه النافذة والعودة إلى تطبيق راصد.",
                    );
                    let _ = request.respond(html_response(page, 200));
                    return Ok(code.clone());
                }
                Ok(None) => continue,
                Err(e) => return Err(format!("تعذر استقبال رد Google: {e}")),
            }
        }
    }

    /// Exchanges the authorization code and builds persisted tokens.
    pub fn exchange_code(&self, code: &str) -> Result<GoogleOAuthTokens, String> {
        exchange_code(&self.client, code, &self.redirect_uri, &self.code_verifier)
    }
}

fn html_response(html: String, status: u16) -> Response<Cursor<Vec<u8>>> {
    let mut response = Response::from_string(html).with_status_code(status);
    if let Ok(header) = Header::from_bytes(&b"Content-Type"[..], &b"text/html; charset=utf-8"[..]) {
        response = response.with_header(header);
    }
    if let Ok(header) = Header::from_bytes(&b"Cache-Control"[..], &b"no-store"[..]) {
        response = response.with_header(header);
    }
    response
}

/// Self-contained RTL Arabic callback page (no external fonts/scripts).
pub fn callback_html(ok: bool, title: &str, heading: &str, detail: &str) -> String {
    let accent = if ok { "#16a34a" } else { "#dc2626" };
    let mark = if ok { "✓" } else { "✕" };
    format!(
        r#"<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; min-height: 100vh; display: flex; align-items: center; justify-content: center;
    background: #0f1419; color: #e6edf3; font-family: "Segoe UI", Tahoma, "IBM Plex Sans Arabic", sans-serif; }}
  .card {{ width: min(480px, 92vw); background: #161b22; border: 1px solid #30363d; border-radius: 16px;
    padding: 32px 28px; text-align: center; box-shadow: 0 18px 50px rgba(0,0,0,.45); }}
  .mark {{ width: 64px; height: 64px; margin: 0 auto 18px; border-radius: 50%; display: flex;
    align-items: center; justify-content: center; font-size: 34px; font-weight: 700; color: #fff;
    background: {accent}; }}
  h1 {{ font-size: 21px; margin: 0 0 10px; }}
  p {{ color: #9da7b3; font-size: 15px; line-height: 1.8; margin: 0; }}
  .brand {{ margin-top: 22px; color: #6e7681; font-size: 12px; letter-spacing: .5px; }}
</style>
</head>
<body>
  <main class="card" role="main">
    <div class="mark" aria-hidden="true">{mark}</div>
    <h1>{heading}</h1>
    <p>{detail}</p>
    <div class="brand">راصد — Rasd</div>
  </main>
</body>
</html>"#
    )
}

// ---------------------------------------------------------------------------
// HTTP helpers + token exchange/refresh
// ---------------------------------------------------------------------------

fn http_agent() -> ureq::Agent {
    ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(20))
        .build()
}

fn read_limited(response: ureq::Response) -> Result<String, String> {
    let mut body = String::new();
    response
        .into_reader()
        .take(MAX_API_BODY)
        .read_to_string(&mut body)
        .map_err(|e| format!("تعذر قراءة رد Google: {e}"))?;
    Ok(body)
}

fn post_token_form(params: &[(&str, &str)]) -> Result<Value, String> {
    let agent = http_agent();
    let response = agent
        .post(GOOGLE_TOKEN_URL)
        .set("Accept", "application/json")
        .send_form(params)
        .map_err(|e| describe_ureq_error(e, "Google OAuth"))?;
    let body = read_limited(response)?;
    serde_json::from_str::<Value>(&body)
        .map_err(|e| format!("رد Google OAuth غير صالح: {e}"))
}

fn jwt_payload(id_token: &str) -> Option<Value> {
    let mut parts = id_token.split('.');
    let _header = parts.next()?;
    let payload = parts.next()?;
    let bytes = URL_SAFE_NO_PAD.decode(payload.as_bytes()).ok()?;
    serde_json::from_slice::<Value>(&bytes).ok()
}

pub fn email_from_id_token(id_token: &str) -> Option<String> {
    jwt_payload(id_token)?
        .get("email")
        .and_then(|v| v.as_str())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
}

pub fn fetch_userinfo_email(access_token: &str) -> Result<Option<String>, String> {
    let response = http_agent()
        .get(GOOGLE_USERINFO_URL)
        .set("Authorization", &format!("Bearer {access_token}"))
        .set("Accept", "application/json")
        .call()
        .map_err(|e| describe_ureq_error(e, "Google UserInfo"))?;
    let body = read_limited(response)?;
    let value: Value =
        serde_json::from_str(&body).map_err(|e| format!("رد Google UserInfo غير صالح: {e}"))?;
    Ok(value
        .get("email")
        .and_then(|v| v.as_str())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty()))
}

fn tokens_from_response(
    value: &Value,
    previous: Option<&GoogleOAuthTokens>,
    allow_userinfo: bool,
) -> Result<GoogleOAuthTokens, String> {
    if let Some(err) = value.get("error").and_then(|v| v.as_str()) {
        let desc = value
            .get("error_description")
            .and_then(|v| v.as_str())
            .unwrap_or("");
        return Err(if desc.is_empty() {
            format!("رفض Google OAuth الطلب: {err}")
        } else {
            format!("رفض Google OAuth الطلب: {err} — {desc}")
        });
    }
    let access_token = value
        .get("access_token")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim()
        .to_string();
    if access_token.is_empty() {
        return Err("لم يُرجع Google رمز وصول صالح.".into());
    }
    let now = Utc::now().timestamp();
    let expires_in = value
        .get("expires_in")
        .and_then(|v| v.as_i64())
        .unwrap_or(3600);
    let expires_at = now + (expires_in - 60).max(30);
    let refresh_token = value
        .get("refresh_token")
        .and_then(|v| v.as_str())
        .filter(|s| !s.is_empty())
        .map(|s| s.to_string())
        .or_else(|| previous.map(|p| p.refresh_token.clone()))
        .unwrap_or_default();
    let token_type = value
        .get("token_type")
        .and_then(|v| v.as_str())
        .filter(|s| !s.is_empty())
        .map(|s| s.to_string())
        .or_else(|| previous.map(|p| p.token_type.clone()))
        .unwrap_or_else(|| "Bearer".to_string());
    let scope = value
        .get("scope")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string())
        .or_else(|| previous.map(|p| p.scope.clone()))
        .unwrap_or_else(|| GOOGLE_SCOPES.join(" "));
    let mut email = previous.map(|p| p.email.clone()).unwrap_or_default();
    if let Some(id_token) = value.get("id_token").and_then(|v| v.as_str()) {
        if let Some(found) = email_from_id_token(id_token) {
            email = found;
        }
    }
    if email.is_empty() && allow_userinfo {
        if let Ok(Some(found)) = fetch_userinfo_email(&access_token) {
            email = found;
        }
    }
    Ok(GoogleOAuthTokens {
        access_token,
        refresh_token,
        token_type,
        scope,
        expires_at,
        email,
        updated_at: Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string(),
    })
}

pub fn exchange_code(
    client: &GoogleOAuthClient,
    code: &str,
    redirect_uri: &str,
    code_verifier: &str,
) -> Result<GoogleOAuthTokens, String> {
    let mut params: Vec<(&str, &str)> = vec![
        ("code", code),
        ("client_id", client.client_id.as_str()),
        ("redirect_uri", redirect_uri),
        ("grant_type", "authorization_code"),
        ("code_verifier", code_verifier),
    ];
    if !client.client_secret.is_empty() {
        params.push(("client_secret", client.client_secret.as_str()));
    }
    let value = post_token_form(&params)?;
    tokens_from_response(&value, None, true)
}

pub fn refresh_access_token(
    client: &GoogleOAuthClient,
    tokens: &GoogleOAuthTokens,
) -> Result<GoogleOAuthTokens, String> {
    if tokens.refresh_token.trim().is_empty() {
        return Err("انتهت صلاحية رمز Google ولا يوجد Refresh Token. أعد الاتصال بالحساب.".into());
    }
    let mut params: Vec<(&str, &str)> = vec![
        ("grant_type", "refresh_token"),
        ("refresh_token", tokens.refresh_token.as_str()),
        ("client_id", client.client_id.as_str()),
    ];
    if !client.client_secret.is_empty() {
        params.push(("client_secret", client.client_secret.as_str()));
    }
    let value = post_token_form(&params)?;
    tokens_from_response(&value, Some(tokens), false)
}

pub fn tokens_need_refresh(tokens: &GoogleOAuthTokens, now_epoch: i64) -> bool {
    tokens.access_token.trim().is_empty() || tokens.expires_at <= now_epoch + 60
}

pub fn revoke_token_best_effort(token: &str) {
    if token.trim().is_empty() {
        return;
    }
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(3))
        .timeout(Duration::from_secs(6))
        .build();
    let _ = agent
        .post(GOOGLE_REVOKE_URL)
        .set("Content-Type", "application/x-www-form-urlencoded")
        .send_string(&format!("token={}", enc(token)));
}

// ---------------------------------------------------------------------------
// Google Tasks API v1
// ---------------------------------------------------------------------------

fn enc(segment: &str) -> String {
    url::form_urlencoded::byte_serialize(segment.as_bytes()).collect()
}

fn get_json(url: &str, access_token: &str, label: &str) -> Result<Value, String> {
    let response = http_agent()
        .get(url)
        .set("Authorization", &format!("Bearer {access_token}"))
        .set("Accept", "application/json")
        .call()
        .map_err(|e| describe_ureq_error(e, label))?;
    let body = read_limited(response)?;
    serde_json::from_str::<Value>(&body).map_err(|e| format!("{label}: رد JSON غير صالح ({e})"))
}

fn send_json(
    method: &str,
    url: &str,
    access_token: &str,
    body: &Value,
    label: &str,
) -> Result<Value, String> {
    let payload = body.to_string();
    let request = http_agent()
        .request(method, url)
        .set("Authorization", &format!("Bearer {access_token}"))
        .set("Content-Type", "application/json")
        .set("Accept", "application/json");
    let response = request
        .send_string(&payload)
        .map_err(|e| describe_ureq_error(e, label))?;
    let text = read_limited(response)?;
    if text.trim().is_empty() {
        return Ok(Value::Null);
    }
    serde_json::from_str::<Value>(&text).map_err(|e| format!("{label}: رد JSON غير صالح ({e})"))
}

/// Picks the first task list of the account (`@default` equivalent).
pub fn fetch_primary_task_list(access_token: &str) -> Result<Option<String>, String> {
    let url = format!("{GOOGLE_TASKS_API}/users/@me/lists?maxResults=100");
    let value = get_json(&url, access_token, "Google Tasks")?;
    let list_id = value
        .get("items")
        .and_then(|items| items.as_array())
        .and_then(|arr| arr.first())
        .and_then(|first| first.get("id"))
        .and_then(|id| id.as_str())
        .map(|s| s.to_string())
        .filter(|s| !s.trim().is_empty());
    Ok(list_id)
}

pub fn fetch_google_tasks(access_token: &str, list_id: &str) -> Result<Vec<GoogleTask>, String> {
    let url = format!(
        "{GOOGLE_TASKS_API}/users/@me/lists/{}/tasks?showCompleted=true&showHidden=true&maxResults=100",
        enc(list_id)
    );
    let value = get_json(&url, access_token, "Google Tasks")?;
    let tasks = value
        .get("items")
        .and_then(|items| items.as_array())
        .map(|items| {
            items
                .iter()
                .map(|item| google_task_from_value(item, list_id))
                .filter(|t| !t.id.trim().is_empty())
                .collect::<Vec<_>>()
        })
        .unwrap_or_default();
    Ok(tasks)
}

pub fn create_google_task(
    access_token: &str,
    list_id: &str,
    title: &str,
    notes: &str,
    due: Option<&str>,
) -> Result<GoogleTask, String> {
    let url = format!("{GOOGLE_TASKS_API}/users/@me/lists/{}/tasks", enc(list_id));
    let body = crate::quest::google_task_create_body(title, notes, due);
    let value = send_json("POST", &url, access_token, &body, "Google Tasks")?;
    Ok(google_task_from_value(&value, list_id))
}

pub fn toggle_google_task(
    access_token: &str,
    list_id: &str,
    task_id: &str,
    done: bool,
) -> Result<GoogleTask, String> {
    let url = format!(
        "{GOOGLE_TASKS_API}/users/@me/lists/{}/tasks/{}",
        enc(list_id),
        enc(task_id)
    );
    let body = crate::quest::google_task_toggle_body(done);
    let value = send_json("PATCH", &url, access_token, &body, "Google Tasks")?;
    Ok(google_task_from_value(&value, list_id))
}

pub fn delete_google_task(access_token: &str, list_id: &str, task_id: &str) -> Result<(), String> {
    let url = format!(
        "{GOOGLE_TASKS_API}/users/@me/lists/{}/tasks/{}",
        enc(list_id),
        enc(task_id)
    );
    let response = http_agent()
        .request("DELETE", &url)
        .set("Authorization", &format!("Bearer {access_token}"))
        .call()
        .map_err(|e| describe_ureq_error(e, "Google Tasks"))?;
    // Drain any body so the connection closes cleanly.
    let _ = read_limited(response);
    Ok(())
}

// ---------------------------------------------------------------------------
// Google Calendar API v3
// ---------------------------------------------------------------------------

pub fn fetch_google_events(
    access_token: &str,
    window_start: i64,
    window_end: i64,
) -> Result<Vec<Value>, String> {
    let fmt = |epoch: i64| -> String {
        DateTime::<Utc>::from_timestamp(epoch, 0)
            .unwrap_or_else(Utc::now)
            .format("%Y-%m-%dT%H:%M:%SZ")
            .to_string()
    };
    let time_min = fmt(window_start);
    let time_max = fmt(window_end);
    let url = format!(
        "{GOOGLE_CALENDAR_API}/calendars/primary/events?timeMin={}&timeMax={}&singleEvents=true&orderBy=startTime&maxResults=10",
        enc(&time_min),
        enc(&time_max)
    );
    let value = get_json(&url, access_token, "Google Calendar")?;
    Ok(value
        .get("items")
        .and_then(|items| items.as_array())
        .cloned()
        .unwrap_or_default())
}

/// Keeps unused-import warnings quiet for `ChronoDuration` helper used below.
pub fn expiry_from_now(seconds: i64) -> i64 {
    (Utc::now() + ChronoDuration::seconds(seconds.max(0))).timestamp()
}

/// Helper used by tests and token UI: parse RFC3339 date or return raw error.
pub fn parse_rfc3339_utc(raw: &str) -> Option<i64> {
    DateTime::parse_from_rfc3339(raw)
        .ok()
        .map(|d| d.with_timezone(&Utc).timestamp())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn temp_dir(tag: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "rasd_google_test_{}_{}_{}",
            tag,
            std::process::id(),
            rand::random::<u32>()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn pkce_s256_matches_rfc7636_vector() {
        let verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk";
        assert_eq!(
            pkce_challenge(verifier),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        );
        let (v, c) = generate_pkce_pair();
        assert_eq!(v.len(), 64);
        assert!(v.bytes().all(|b| PKCE_ALPHABET.contains(&b)));
        assert_eq!(c, pkce_challenge(&v));
        assert_eq!(URL_SAFE_NO_PAD.decode(c.as_bytes()).unwrap().len(), 32);
    }

    #[test]
    fn auth_url_contains_pkce_and_scopes() {
        let url = build_auth_url("cid.apps.googleusercontent.com", "http://127.0.0.1:43210/callback", "state123", "chal456");
        let parsed = url::Url::parse(&url).unwrap();
        let pairs: HashMap<String, String> = parsed.query_pairs().into_owned().collect();
        assert_eq!(parsed.host_str(), Some("accounts.google.com"));
        assert_eq!(pairs.get("client_id").map(String::as_str), Some("cid.apps.googleusercontent.com"));
        assert_eq!(pairs.get("response_type").map(String::as_str), Some("code"));
        assert_eq!(pairs.get("code_challenge_method").map(String::as_str), Some("S256"));
        assert_eq!(pairs.get("code_challenge").map(String::as_str), Some("chal456"));
        assert_eq!(pairs.get("state").map(String::as_str), Some("state123"));
        assert_eq!(pairs.get("access_type").map(String::as_str), Some("offline"));
        assert_eq!(pairs.get("prompt").map(String::as_str), Some("consent"));
        let scope = pairs.get("scope").cloned().unwrap_or_default();
        assert!(scope.contains("calendar.readonly"));
        assert!(scope.contains("/auth/tasks"));
        assert_eq!(pairs.get("redirect_uri").map(String::as_str), Some("http://127.0.0.1:43210/callback"));
    }

    #[test]
    fn credentials_json_shapes_parse() {
        let installed = r#"{"installed":{"client_id":"abc.apps.googleusercontent.com","client_secret":"s3cr3t","redirect_uris":["http://localhost"]}}"#;
        let c = parse_credentials_json(installed, "credentials_file").unwrap();
        assert_eq!(c.client_id, "abc.apps.googleusercontent.com");
        assert_eq!(c.client_secret, "s3cr3t");
        assert_eq!(c.source, "credentials_file");

        let web = r#"{"web":{"client_id":"web.apps.googleusercontent.com","client_secret":"wsec"}}"#;
        let c2 = parse_credentials_json(web, "credentials_file").unwrap();
        assert_eq!(c2.client_id, "web.apps.googleusercontent.com");
        assert_eq!(c2.client_secret, "wsec");

        let flat = r#"{"clientId":"flat.apps.googleusercontent.com","clientSecret":"fsec"}"#;
        let c3 = parse_credentials_json(flat, "manual").unwrap();
        assert_eq!(c3.client_id, "flat.apps.googleusercontent.com");
        assert!(parse_credentials_json("{}", "manual").is_err());
        assert!(parse_credentials_json("not json", "manual").is_err());
        assert!(manual_client("", "sec").is_err());
        assert!(manual_client("id with space", "sec").is_err());
        assert!(manual_client("ok-id", "sec").is_ok());
    }

    #[test]
    fn client_and_tokens_roundtrip() {
        let dir = temp_dir("roundtrip");
        let client = manual_client("cid.apps.googleusercontent.com", "secret").unwrap();
        save_client(&dir, &client).unwrap();
        assert_eq!(load_client(&dir).unwrap(), client);

        let tokens = GoogleOAuthTokens {
            access_token: "access".into(),
            refresh_token: "refresh".into(),
            token_type: "Bearer".into(),
            scope: "s".into(),
            expires_at: 123,
            email: "user@example.com".into(),
            updated_at: crate::quest::now_iso(),
        };
        save_tokens(&dir, &tokens).unwrap();
        assert_eq!(load_tokens(&dir).unwrap(), tokens);
        delete_tokens(&dir).unwrap();
        assert!(load_tokens(&dir).is_none());
        delete_tokens(&dir).unwrap(); // idempotent
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn token_response_parses_id_token_email_and_expiry() {
        let header = URL_SAFE_NO_PAD.encode(br#"{"alg":"none","typ":"JWT"}"#);
        let payload = URL_SAFE_NO_PAD.encode(br#"{"email":"eng@example.com"}"#);
        let jwt = format!("{header}.{payload}.sig");
        let value = json!({
            "access_token": "ya29.token",
            "expires_in": 3600,
            "refresh_token": "1//refresh",
            "scope": "openid email",
            "token_type": "Bearer",
            "id_token": jwt
        });
        let tokens = tokens_from_response(&value, None, false).unwrap();
        assert_eq!(tokens.access_token, "ya29.token");
        assert_eq!(tokens.refresh_token, "1//refresh");
        assert_eq!(tokens.email, "eng@example.com");
        assert_eq!(tokens.token_type, "Bearer");
        let now = Utc::now().timestamp();
        assert!(tokens.expires_at > now + 3000 && tokens.expires_at <= now + 3600);
        assert!(!tokens_need_refresh(&tokens, now));
        assert!(tokens_need_refresh(&tokens, tokens.expires_at - 30));

        // Error payloads surface honestly.
        let err = tokens_from_response(&json!({"error":"invalid_grant","error_description":"Bad Request"}), None, false);
        assert!(err.is_err());
        assert!(err.unwrap_err().contains("invalid_grant"));
    }

    #[test]
    fn token_refresh_preserves_refresh_token_and_email() {
        let previous = GoogleOAuthTokens {
            access_token: "old".into(),
            refresh_token: "keep-refresh".into(),
            token_type: "Bearer".into(),
            scope: "scope".into(),
            expires_at: 10,
            email: "keep@example.com".into(),
            updated_at: "old".into(),
        };
        let value = json!({"access_token":"new-access","expires_in":1800});
        let refreshed = tokens_from_response(&value, Some(&previous), false).unwrap();
        assert_eq!(refreshed.access_token, "new-access");
        assert_eq!(refreshed.refresh_token, "keep-refresh");
        assert_eq!(refreshed.email, "keep@example.com");
        assert!(refreshed.expires_at > Utc::now().timestamp() + 1500);
    }

    #[test]
    fn callback_html_is_rtl_arabic_and_self_contained() {
        let ok_page = callback_html(true, "راصد — تم الاتصال", "تم الاتصال بحساب Google بنجاح", "يمكنك إغلاق هذه النافذة والعودة إلى تطبيق راصد.");
        assert!(ok_page.contains("dir=\"rtl\""));
        assert!(ok_page.contains("lang=\"ar\""));
        assert!(ok_page.contains("تم الاتصال بحساب Google بنجاح"));
        assert!(ok_page.contains("✓"));
        assert!(!ok_page.contains("http://"));
        assert!(!ok_page.contains("https://"));
        assert!(!ok_page.contains("<script"));
        let err_page = callback_html(false, "t", "h", "d");
        assert!(err_page.contains("✕"));
        assert!(err_page.contains("dir=\"rtl\""));
    }

    #[test]
    fn oauth_session_starts_and_cancels() {
        let client = manual_client("cid.apps.googleusercontent.com", "secret").unwrap();
        let session = OAuthSession::start(client).unwrap();
        assert!(session.redirect_uri.starts_with("http://127.0.0.1:"));
        assert!(session.redirect_uri.ends_with("/callback"));
        assert!(session.auth_url.contains("code_challenge_method=S256"));
        assert!(session.auth_url.contains(&url::form_urlencoded::byte_serialize(session.redirect_uri.as_bytes()).collect::<String>()));
        let cancel = AtomicBool::new(true);
        let err = session.wait_for_code(&cancel, Duration::from_millis(500)).unwrap_err();
        assert!(err.contains("إلغاء"));
    }

    #[test]
    fn api_url_encoding_and_parse_helpers() {
        assert_eq!(enc("a b/c"), "a+b%2Fc");
        assert_eq!(parse_rfc3339_utc("2026-12-19T10:00:00Z"), Some(Utc.with_ymd_and_hms(2026, 12, 19, 10, 0, 0).unwrap().timestamp()));
        assert!(parse_rfc3339_utc("nope").is_none());
        assert!(expiry_from_now(60) > Utc::now().timestamp());
    }

    #[test]
    fn loads_legacy_python_v0465_oauth_client_and_tokens() {
        let dir = tempfile::tempdir().unwrap();
        // Exact Python v0.46.5 google_oauth_client.json (snake_case).
        std::fs::write(
            client_path(dir.path()),
            r#"{
                "client_id": "12345.apps.googleusercontent.com",
                "client_secret": "GOCSPX-legacy-secret"
            }"#,
        )
        .unwrap();
        let client = load_client(dir.path()).expect("legacy python client must load");
        assert_eq!(client.client_id, "12345.apps.googleusercontent.com");
        assert_eq!(client.client_secret, "GOCSPX-legacy-secret");

        // Wrapped installed credentials stored directly in google_oauth_client.json.
        std::fs::write(
            client_path(dir.path()),
            r#"{"installed":{"client_id":"wrapped.apps.googleusercontent.com","client_secret":"sec2"}}"#,
        )
        .unwrap();
        let wrapped = load_client(dir.path()).expect("wrapped legacy client must load");
        assert_eq!(wrapped.client_id, "wrapped.apps.googleusercontent.com");
        assert_eq!(wrapped.client_secret, "sec2");

        // Exact Python v0.46.5 google_oauth_tokens.json (snake_case, float expires_at, account_email).
        std::fs::write(
            tokens_path(dir.path()),
            r#"{
                "access_token": "ya29.legacy-access",
                "refresh_token": "1//legacy-refresh",
                "expires_at": 1775001234.789,
                "account_email": "eng.amr@example.com",
                "token_type": "Bearer",
                "scope": "https://www.googleapis.com/auth/calendar.readonly https://www.googleapis.com/auth/tasks"
            }"#,
        )
        .unwrap();
        let tokens = load_tokens(dir.path()).expect("legacy python tokens must load");
        assert_eq!(tokens.access_token, "ya29.legacy-access");
        assert_eq!(tokens.refresh_token, "1//legacy-refresh");
        assert_eq!(tokens.expires_at, 1_775_001_234);
        assert_eq!(tokens.email, "eng.amr@example.com");
        assert_eq!(tokens.token_type, "Bearer");
    }

    use chrono::TimeZone;
}
