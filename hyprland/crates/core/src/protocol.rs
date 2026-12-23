//! Requests from `atowmctl` and `atowm`, checked before they reach the session.
//!
//! The wire format is the Sway desktop's: one JSON object per line, one reply per connection.

use crate::model::{Action, Outcome};
use anyhow::{Result, bail, ensure};
use serde::Deserialize;
use std::collections::BTreeMap;

pub const MAX_REQUEST_BYTES: usize = 1024 * 1024;

#[derive(Debug, Default, Deserialize)]
#[serde(default)]
struct Fields {
    op: String,
    token: String,
    value: Option<String>,
    cwd: Option<String>,
    title: Option<String>,
    axis: Option<String>,
    command: Option<Vec<String>>,
    window: Option<u64>,
    action: Option<String>,
    remote: Option<bool>,
    /// Options that only the Sway desktop has.
    #[serde(flatten)]
    other: BTreeMap<String, serde::de::IgnoredAny>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Axis {
    Horizontal,
    Vertical,
}

/// Actions on one window in the controller's workspace.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WindowAction {
    Focus,
    Kill,
    Fullscreen,
    Float,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Operation {
    Lock,
    Unlock,
    Status,
    Windows,
    Close,
    Update(Action),
    Remember { command: Vec<String>, cwd: Option<String>, title: Option<String>, remote: bool },
    Tab(Vec<String>),
    Split(Axis, Vec<String>),
    Window(u64, WindowAction),
}

#[derive(Debug, PartialEq, Eq)]
pub struct Request {
    pub token: String,
    pub operation: Operation,
}

fn command(argv: Option<Vec<String>>) -> Result<Vec<String>> {
    match argv {
        Some(argv) if argv.first().is_some_and(|program| !program.is_empty()) => Ok(argv),
        _ => bail!("Provide an application command"),
    }
}

impl Request {
    pub fn parse(line: &[u8]) -> Result<Self> {
        ensure!(line.len() <= MAX_REQUEST_BYTES, "Request too large");
        let mut fields: Fields = serde_json::from_slice(line)?;
        let strings = [&fields.value, &fields.cwd, &fields.title]
            .into_iter()
            .flatten()
            .chain(fields.command.iter().flatten());
        for text in strings {
            ensure!(!text.contains('\0'), "Text cannot contain a null byte");
        }
        let op = std::mem::take(&mut fields.op);
        let value = fields.value.take();
        let operation = match op.as_str() {
            "lock" => Operation::Lock,
            "unlock" => Operation::Unlock,
            "status" => Operation::Status,
            "windows" | "tree" => Operation::Windows,
            "close" if fields.action.is_some() => {
                bail!("Cooperative close is not available in the Hyprland session")
            }
            "close" => Operation::Close,
            "title" => match value {
                Some(title) => Operation::Update(Action::Title(title)),
                None => bail!("Incomplete request"),
            },
            "working" => Operation::Update(Action::Working),
            "idle" => Operation::Update(Action::Idle),
            "complete" => Operation::Update(Action::End(Outcome::Complete)),
            "stopped" => Operation::Update(Action::End(Outcome::Stopped)),
            "failed" => Operation::Update(Action::End(Outcome::Failed)),
            "attention" => Operation::Update(Action::Attention(value.unwrap_or_default())),
            "ack" => Operation::Update(Action::Acknowledge),
            "remember" => Operation::Remember {
                command: fields.command.unwrap_or_default(),
                cwd: fields.cwd,
                title: fields.title,
                remote: fields.remote.unwrap_or(false),
            },
            "tab" => Operation::Tab(command(fields.command)?),
            "split" => {
                let axis = match fields.axis.as_deref() {
                    Some("horizontal") => Axis::Horizontal,
                    Some("vertical") => Axis::Vertical,
                    _ => bail!("Invalid split direction"),
                };
                Operation::Split(axis, command(fields.command)?)
            }
            "wm" => {
                let (Some(window), Some(action)) = (fields.window, fields.action) else {
                    bail!("Incomplete request")
                };
                let action = match action.as_str() {
                    "focus" => WindowAction::Focus,
                    "kill" => WindowAction::Kill,
                    "fullscreen toggle" => WindowAction::Fullscreen,
                    "floating toggle" => WindowAction::Float,
                    _ => bail!("“{action}” is not available in the Hyprland session"),
                };
                Operation::Window(window, action)
            }
            _ => bail!("“{op}” is not available in the Hyprland session"),
        };
        if let Some(name) = fields.other.keys().next() {
            bail!("“{name}” is not available in the Hyprland session");
        }
        Ok(Self { token: fields.token, operation })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_the_existing_cli_and_rejects_malformed_requests() {
        let parse = |text: &str| Request::parse(text.as_bytes()).map(|r| r.operation);
        assert_eq!(
            parse(r#"{"op":"attention","token":"t","value":"Pick one"}"#).unwrap(),
            Operation::Update(Action::Attention("Pick one".into()))
        );
        assert_eq!(
            parse(r#"{"op":"split","token":"t","axis":"vertical","command":["kitty","--","a b"]}"#).unwrap(),
            Operation::Split(Axis::Vertical, vec!["kitty".into(), "--".into(), "a b".into()])
        );
        for bad in [
            r#"{"op":"title","token":"t"}"#,
            r#"{"op":"tab","token":"t","command":[""]}"#,
            r#"{"op":"split","token":"t","axis":"diagonal","command":["kitty"]}"#,
            r#"{"op":"lock","token":"t","extra":1}"#,
            r#"{"op":"title","token":"t","value":"a\u0000b"}"#,
            r#"{"op":"wm","token":"t","window":-1,"action":"kill"}"#,
            r#"{"op":"launch-missiles","token":"t"}"#,
            "[]",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
    }
}
