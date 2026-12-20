//! Password protection — 100% compatible with Python Rasd v0.46.5.
//!
//! Storage (table `app_settings`):
//! - `password_salt`       : 16 random bytes as lowercase hex (32 chars)
//! - `password_hash`       : PBKDF2-HMAC-SHA256 hex digest
//! - `password_iterations` : "310000"
//!
//! Verification uses a constant-time comparison (`subtle::ConstantTimeEq`).

use crate::CoreResult;
use rand::RngCore;
use rusqlite::{params, Connection, OptionalExtension};
use sha2::Sha256;
use subtle::ConstantTimeEq;

pub const DEFAULT_ITERATIONS: u32 = 310_000;
pub const SALT_LEN: usize = 16;
pub const DK_LEN: usize = 32;

const KEY_SALT: &str = "password_salt";
const KEY_HASH: &str = "password_hash";
const KEY_ITERATIONS: &str = "password_iterations";

/// Stored password record read from `app_settings`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PasswordRecord {
    pub salt: String,
    pub hash: String,
    pub iterations: u32,
}

/// Computes PBKDF2-HMAC-SHA256 and returns the lowercase hex digest.
pub fn hash_password_hex(password: &str, salt: &[u8], iterations: u32) -> String {
    let mut out = [0u8; DK_LEN];
    pbkdf2::pbkdf2_hmac::<Sha256>(password.as_bytes(), salt, iterations, &mut out);
    hex::encode(out)
}

/// Constant-time comparison of two strings (compares raw bytes).
pub fn constant_time_eq(a: &str, b: &str) -> bool {
    let ab = a.as_bytes();
    let bb = b.as_bytes();
    if ab.len() != bb.len() {
        // Still perform a comparison to avoid trivially leaking length via timing branch,
        // then return false.
        let _ = ab.ct_eq(ab);
        return false;
    }
    bool::from(ab.ct_eq(bb))
}

/// Reads the stored password record, or `None` when password protection is disabled.
pub fn password_record(conn: &Connection) -> Option<PasswordRecord> {
    let mut stmt = conn
        .prepare(
            "SELECT key, value FROM app_settings \
             WHERE key IN ('password_salt','password_hash','password_iterations')",
        )
        .ok()?;
    let rows = stmt
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))
        .ok()?;
    let mut salt = None;
    let mut hash = None;
    let mut iterations = None;
    for row in rows.flatten() {
        match row.0.as_str() {
            KEY_SALT => salt = Some(row.1),
            KEY_HASH => hash = Some(row.1),
            KEY_ITERATIONS => iterations = row.1.trim().parse::<u32>().ok(),
            _ => {}
        }
    }
    Some(PasswordRecord {
        salt: salt?,
        hash: hash?,
        iterations: iterations?,
    })
}

/// `true` when a complete password record exists.
pub fn password_enabled(conn: &Connection) -> bool {
    password_record(conn).is_some()
}

/// Verifies `password` against the stored PBKDF2 record using constant-time compare.
pub fn verify_password(conn: &Connection, password: &str) -> bool {
    let Some(record) = password_record(conn) else {
        return false;
    };
    let Ok(salt) = hex::decode(record.salt.trim()) else {
        return false;
    };
    if record.iterations == 0 {
        return false;
    }
    let candidate = hash_password_hex(password, &salt, record.iterations);
    constant_time_eq(&candidate, &record.hash.trim().to_ascii_lowercase())
}

/// Generates a new 16-byte salt, derives the hash and upserts the three `app_settings` keys.
pub fn store_password(conn: &Connection, password: &str) -> CoreResult<PasswordRecord> {
    let mut salt_bytes = [0u8; SALT_LEN];
    rand::rngs::OsRng.fill_bytes(&mut salt_bytes);
    let salt = hex::encode(salt_bytes);
    let digest = hash_password_hex(password, &salt_bytes, DEFAULT_ITERATIONS);
    let iterations = DEFAULT_ITERATIONS.to_string();

    let tx = conn.unchecked_transaction()?;
    for (key, value) in [
        (KEY_SALT, salt.as_str()),
        (KEY_HASH, digest.as_str()),
        (KEY_ITERATIONS, iterations.as_str()),
    ] {
        tx.execute(
            "INSERT INTO app_settings(key, value) VALUES(?1, ?2) \
             ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            params![key, value],
        )?;
    }
    tx.commit()?;

    Ok(PasswordRecord {
        salt,
        hash: digest,
        iterations: DEFAULT_ITERATIONS,
    })
}

/// Removes password protection (deletes the three `app_settings` keys).
pub fn clear_password(conn: &Connection) -> CoreResult<()> {
    conn.execute(
        "DELETE FROM app_settings WHERE key IN ('password_salt','password_hash','password_iterations')",
        [],
    )?;
    Ok(())
}

/// Reads one arbitrary setting (helper kept close to the password logic).
#[allow(dead_code)]
pub fn read_setting(conn: &Connection, key: &str) -> Option<String> {
    conn.query_row(
        "SELECT value FROM app_settings WHERE key=?1",
        params![key],
        |r| r.get::<_, String>(0),
    )
    .optional()
    .ok()
    .flatten()
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Python v0.46.5 reference vector (computed with hashlib.pbkdf2_hmac):
    /// salt = 00112233445566778899aabbccddeeff, iterations = 310000.
    #[test]
    fn pbkdf2_matches_python_v0465_vectors() {
        let salt = hex::decode("00112233445566778899aabbccddeeff").unwrap();
        assert_eq!(
            hash_password_hex("secret123", &salt, 310_000),
            "75d59a2d820c998b612de321dbea1a689b17a3b78c7606d12cf2439e12dbdf3f"
        );
        assert_eq!(
            hash_password_hex("Rasd@2026", &salt, 310_000),
            "d9cee85148aa8cb3ba21f61e641600a00742cb8ccaad1d462eec04c0fd374a44"
        );
    }

    #[test]
    fn constant_time_eq_behaves_like_equality() {
        assert!(constant_time_eq("abc123", "abc123"));
        assert!(!constant_time_eq("abc123", "abc124"));
        assert!(!constant_time_eq("abc", "abcd"));
    }

    #[test]
    fn store_verify_clear_roundtrip() {
        let conn = Connection::open_in_memory().unwrap();
        conn.execute(
            "CREATE TABLE app_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL)",
            [],
        )
        .unwrap();

        assert!(!password_enabled(&conn));
        assert!(!verify_password(&conn, "anything"));

        let rec = store_password(&conn, "secret123").unwrap();
        assert_eq!(rec.salt.len(), 32, "16-byte hex salt");
        assert_eq!(rec.iterations, 310_000);
        assert_eq!(rec.hash.len(), 64);
        assert!(password_enabled(&conn));
        assert!(verify_password(&conn, "secret123"));
        assert!(!verify_password(&conn, "wrong"));
        assert!(!verify_password(&conn, "Secret123"));

        // Stored layout matches Python exactly.
        assert_eq!(read_setting(&conn, "password_salt").unwrap(), rec.salt);
        assert_eq!(read_setting(&conn, "password_hash").unwrap(), rec.hash);
        assert_eq!(
            read_setting(&conn, "password_iterations").unwrap(),
            "310000"
        );

        clear_password(&conn).unwrap();
        assert!(!password_enabled(&conn));
        assert!(password_record(&conn).is_none());
    }
}
