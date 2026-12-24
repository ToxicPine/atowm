//! Requests to `atowm-remote` on a server. One JSON line each way over SSH.

mod connection;

pub use connection::{Connection, Connections, Icons, Link, Menu};

use crate::process::{self, Failure};
use anyhow::Result;
use atowm_core::target::{RemoteSession, Target};
use gio::prelude::*;
use serde_json::{Value, json};
use std::{collections::HashSet, fmt, time::Duration};

const PATIENCE: Duration = Duration::from_secs(12);
/// A project check must not hold up a new workspace.
const GLANCE: Duration = Duration::from_secs(2);
const LONGEST: usize = 8192;
pub const ICON_SIZE: i32 = 144;
const ICON_BYTES: usize = 4 * (ICON_SIZE * ICON_SIZE) as usize;

/// Why a server did not do what it was asked.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// SSH itself failed.
    Connection,
    /// The server has no `atowm-remote`.
    Missing,
    TimedOut,
    /// The server refused, so nothing happened.
    Refused,
    /// The reply made no sense, or did not say whether anything happened.
    Unclear,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Problem {
    pub kind: Kind,
    /// What SSH or the server said. Often empty.
    pub detail: String,
}

impl fmt::Display for Problem {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        if self.detail.is_empty() { write!(out, "{:?}", self.kind) } else { out.write_str(&self.detail) }
    }
}

impl std::error::Error for Problem {}

impl From<Failure> for Problem {
    fn from(failure: Failure) -> Self {
        match failure {
            Failure::NotStarted(reason) => problem(Kind::Refused, reason),
            Failure::TimedOut => problem(Kind::TimedOut, ""),
            Failure::TooLong => problem(Kind::Unclear, ""),
            Failure::Broken(reason) => problem(Kind::Connection, reason),
        }
    }
}

fn problem(kind: Kind, detail: impl Into<String>) -> Problem {
    Problem { kind, detail: detail.into() }
}

/// An application that a server offers.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RemoteApp {
    pub desktop: String,
    pub name: String,
    pub detail: String,
    /// Lowercase text to search.
    pub search: String,
    /// Names its picture. Applications can share one.
    pub icon: Option<String>,
}

fn read(text: &str) -> Result<Value, Problem> {
    let unclear = |detail: &str| problem(Kind::Unclear, detail);
    let reply: Value = serde_json::from_str(text).map_err(|_| unclear("Invalid reply from atowm-remote"))?;
    match reply["status"].as_str() {
        Some("ok" | "ready") => Ok(reply),
        Some("error") => Err(match reply["error"].as_str().filter(|text| valid(text)) {
            Some(message) => problem(Kind::Refused, message),
            None => unclear("Invalid reply from atowm-remote"),
        }),
        _ => Err(unclear("The server could not confirm the request")),
    }
}

/// Run one of atowm's helpers on a server, and return what it answered.
async fn ask(
    target: &Target,
    control: Option<&str>,
    helper: &str,
    message: &Value,
    patience: Duration,
) -> Result<String, Problem> {
    let command = target.ssh(&[], control, Some(helper));
    let output = process::run(&command, &[], &format!("{message}\n"), Some(patience)).await?;
    let detail: String = output.errors.chars().take(512).collect();
    match output.code {
        0 => Ok(output.text),
        126 | 127 => Err(problem(Kind::Missing, detail)),
        255 => Err(problem(Kind::Connection, detail)),
        _ => Err(problem(Kind::Unclear, detail)),
    }
}

/// Ask once. Only `Refused` and `Missing` prove that nothing happened.
async fn request(target: &Target, control: Option<&str>, message: Value) -> Result<Value, Problem> {
    read(&ask(target, control, "atowm-remote", &message, PATIENCE).await?)
}

/// Ask Take Action's helper. The reply says itself what became of the request.
pub async fn action(
    target: &Target,
    control: Option<&str>,
    message: &Value,
    patience: Duration,
) -> Result<Value, Problem> {
    let answer = ask(target, control, "atowm-action-host", message, patience).await?;
    serde_json::from_str(&answer).map_err(|_| problem(Kind::Unclear, "Invalid reply from atowm-action-host"))
}

/// Text from a server can become a label or a program argument.
fn valid(text: &str) -> bool {
    text.len() < LONGEST && !text.contains('\0')
}

fn key(value: &Value) -> Option<String> {
    let text = value.as_str()?;
    let hex = text.len() == 32 && text.bytes().all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'));
    hex.then(|| text.to_owned())
}

/// The applications of a server, in alphabetical order. None if they are still those of `revision`.
pub(crate) async fn applications(
    target: &Target,
    control: &str,
    revision: Option<&str>,
) -> Result<Option<(Vec<RemoteApp>, Option<String>)>, Problem> {
    // The list belongs to the login. Older servers want a folder anyway.
    let mut message = json!({ "op": "list", "path": "" });
    if let Some(revision) = revision {
        message["revision"] = revision.into();
    }
    let reply = request(target, Some(control), message).await?;
    let now = key(&reply["revision"]);
    if revision.is_some() && now.as_deref() == revision && reply.get("apps").is_none() {
        return Ok(None);
    }
    let rows = reply["apps"].as_array().ok_or_else(|| problem(Kind::Unclear, "Missing application list"))?;
    let mut seen = HashSet::new();
    let mut apps: Vec<RemoteApp> = rows
        .iter()
        // Older servers also listed running applications.
        .filter(|row| row.get("session").is_none())
        .filter_map(|row| {
            let text = |name: &str| row[name].as_str().filter(|text| valid(text)).map(String::from);
            let detail = row.get("detail").map_or(Some(String::new()), |_| text("detail"))?;
            let search = row.get("search").map_or(Some(String::new()), |_| text("search"))?;
            Some(RemoteApp {
                desktop: text("desktop").filter(|text| !text.is_empty())?,
                name: text("name").filter(|text| !text.is_empty())?,
                detail,
                search: search.to_lowercase(),
                icon: key(&row["icon"]),
            })
        })
        .filter(|app| seen.insert(app.desktop.clone()))
        .collect();
    apps.sort_by_cached_key(|app| glib::casefold(&app.name));
    Ok(Some((apps, now)))
}

/// Pictures by key, still compressed.
pub(crate) async fn icons(
    target: &Target,
    control: &str,
    apps: &[(String, String)],
) -> Result<Vec<(String, glib::Bytes)>, Problem> {
    let desktops: Vec<&str> = apps.iter().map(|(_, desktop)| desktop.as_str()).collect();
    let message = json!({ "op": "icons", "desktops": desktops.join("\n") });
    let reply = request(target, Some(control), message).await?;
    let found = apps.iter().filter_map(|(key, _)| {
        let text = reply["icons"][key].as_str().filter(|text| text.len() <= 2 * ICON_BYTES)?;
        Some((key.clone(), glib::Bytes::from_owned(glib::base64_decode(text))))
    });
    Ok(found.collect())
}

/// Straight RGBA pixels, `ICON_SIZE` in both directions.
pub fn unpack(picture: &glib::Bytes) -> Option<glib::Bytes> {
    let source = gio::MemoryInputStream::from_bytes(picture);
    let inflate = gio::ZlibDecompressor::new(gio::ZlibCompressorFormat::Zlib);
    let stream = gio::ConverterInputStream::new(&source, &inflate);
    // One byte more, so a picture that is too large does not pass for a complete one.
    let mut pixels = vec![0; ICON_BYTES + 1];
    let (size, _) = stream.read_all(&mut pixels, gio::Cancellable::NONE).ok()?;
    pixels.truncate(size);
    (size == ICON_BYTES).then(|| glib::Bytes::from_owned(pixels))
}

/// Windows of applications that still run on a server, in every folder.
pub async fn sessions(target: &Target, control: Option<&str>) -> Result<Vec<RemoteSession>, Problem> {
    let reply = request(target, control, json!({ "op": "sessions", "scope": "device" })).await?;
    let rows = reply["sessions"].as_array().ok_or_else(|| problem(Kind::Unclear, "Missing window list"))?;
    let mut seen = HashSet::new();
    let found = rows.iter().filter_map(|row| {
        let text =
            |name: &str| row[name].as_str().filter(|text| !text.is_empty() && valid(text)).map(String::from);
        let path = row["path"].as_str().filter(|path| {
            path.is_empty() || (path.starts_with('/') && valid(path) && !path.chars().any(char::is_control))
        })?;
        Some(RemoteSession {
            desktop: text("desktop")?,
            name: text("name")?,
            session: key(&row["session"])?,
            // A server names a folder, never another server.
            target: Target { path: path.into(), ..target.clone() },
        })
    });
    Ok(found.filter(|window| seen.insert(window.session.clone())).collect())
}

/// What is wrong with a project's folder.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FolderProblem {
    Missing,
    NotAFolder,
    Denied,
    Unavailable,
}

/// Look only after `cd` failed. Without search permission on a parent, a child looks missing.
const ENTER: &str = r#"IFS= read -r dir || exit 1; echo atowm-check
if ! cd "$dir" 2>/dev/null; then
    parent=$dir
    while [ ! -e "$parent" ] && [ "$parent" != / ]; do
        parent=${parent%/*}
        parent=${parent:-/}
    done
    [ -d "$parent" ] || exit 71
    [ -x "$parent" ] || exit 72
    [ "$parent" = "$dir" ] || exit 70
    exit 73
fi"#;

/// Find a known problem with a project's folder. A server that cannot answer is still usable.
pub async fn check_folder(target: &Target, control: Option<&str>) -> Option<FolderProblem> {
    if target.path.is_empty() {
        return None;
    }
    let script = format!("sh -c '{ENTER}'");
    let command = target.ssh(&[], control, Some(&script));
    let output = process::run(&command, &[], &format!("{}\n", target.path), Some(GLANCE)).await.ok()?;
    if output.text.trim() != "atowm-check" {
        return None;
    }
    match output.code {
        70 => Some(FolderProblem::Missing),
        71 => Some(FolderProblem::NotAFolder),
        72 => Some(FolderProblem::Denied),
        73 => Some(FolderProblem::Unavailable),
        _ => None,
    }
}

/// Ask a server to end these terminals. Returns whether the message arrived.
pub(crate) async fn end_terminals(target: &Target, control: &str, sessions: &[String]) -> bool {
    // One that has already ended must not keep the others alive.
    let commands: Vec<String> = sessions.iter().map(|name| format!("zmx kill {name}")).collect();
    let script = format!("sh -c '{}'", commands.join("; "));
    let command = target.ssh(&[], Some(control), Some(&script));
    let result = process::run(&command, &[], "", Some(PATIENCE)).await;
    result.is_ok_and(|output| (0..255).contains(&output.code))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tells_a_refusal_from_a_reply_that_proves_nothing() {
        let kind = |text| read(text).map(drop).map_err(|problem| problem.kind);
        assert_eq!(kind(r#"{"status":"ok","apps":[]}"#), Ok(()));
        assert_eq!(kind(r#"{"status":"error","error":"No such application"}"#), Err(Kind::Refused));
        for unclear in ["", "[]", r#"{"status":"unknown"}"#, r#"{"status":"error"}"#] {
            assert_eq!(kind(unclear), Err(Kind::Unclear), "{unclear}");
        }
    }

    #[test]
    fn a_picture_must_have_the_right_size() {
        let pack = |size: usize| {
            let target = gio::MemoryOutputStream::new_resizable();
            let deflate = gio::ZlibCompressor::new(gio::ZlibCompressorFormat::Zlib, -1);
            let stream = gio::ConverterOutputStream::new(&target, &deflate);
            stream.write_all(&vec![7; size], gio::Cancellable::NONE).unwrap();
            stream.close(gio::Cancellable::NONE).unwrap();
            target.steal_as_bytes()
        };
        assert_eq!(unpack(&pack(ICON_BYTES)).map(|pixels| pixels.len()), Some(ICON_BYTES));
        for size in [0, ICON_BYTES - 1, ICON_BYTES + 1, 20 * ICON_BYTES] {
            assert_eq!(unpack(&pack(size)), None, "{size}");
        }
        assert_eq!(unpack(&glib::Bytes::from_static(b"not compressed")), None);
    }
}
