//! Requests from `atowmctl` and `atowm`, checked before they reach the session.
//!
//! The wire format is the Sway desktop's: one JSON object per line, one reply per connection.

use crate::model::{Action, Outcome};
use anyhow::{Context, Result, bail, ensure};
use serde_json::{Map, Value};
use std::{fmt, time::Duration};

pub const MAX_REQUEST_BYTES: usize = 1024 * 1024;
const LAST_ID: u64 = u32::MAX as u64;
/// Status requests wait at most this long, so their reply arrives before the client gives up.
const MAX_WAIT: u64 = 20;

/// Why a request that changes windows failed, as far as its sender needs to know.
#[derive(Debug, PartialEq, Eq)]
pub enum Refusal {
    /// It may still have happened. Repeating it could do it twice.
    Unknown(String),
    /// The application started, but no window opened, and it was stopped again.
    NotPlaced(String),
}

impl Refusal {
    pub fn outcome(&self) -> &'static str {
        match self {
            Self::Unknown(_) => "unknown",
            Self::NotPlaced(_) => "not_placed",
        }
    }
}

impl fmt::Display for Refusal {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        let (Self::Unknown(text) | Self::NotPlaced(text)) = self;
        out.write_str(text)
    }
}

impl std::error::Error for Refusal {}

/// Where a new window opens, relative to another.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Side {
    Tab,
    Right,
    Below,
}

/// Open beside this window, without focus, and report the new window.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Anchor {
    pub window: u64,
    /// The launcher exits before its window opens.
    pub fork: bool,
    /// Let a dialog open first.
    pub wait_for_tiled: bool,
}

/// A command for one window, in the words that the layout plugin uses.
#[derive(Debug, PartialEq, Eq)]
pub enum WindowCommand {
    /// Actions that could take the user's focus need it to be in the workspace already.
    Act {
        action: String,
        foreground: bool,
    },
    Edit(String),
    Input(String),
}

#[derive(Debug, PartialEq, Eq)]
pub enum CloseStep {
    Begin,
    Status { wait: Option<Duration> },
    Finish { force: bool },
    Cancel,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Operation {
    Lock,
    Unlock,
    Status,
    Tree,
    RefreshApps,
    Update(Action),
    Remember {
        command: Vec<String>,
        cwd: Option<String>,
        title: Option<String>,
        remote: bool,
    },
    /// Take Action's Codex account needs a new sign-in. `started` is on the monotonic clock.
    CodexSignIn {
        started: Duration,
        rejected: bool,
    },
    Close,
    /// The controller resolves close prompts itself. `begun` allows a forced finish on its own.
    Cooperate {
        step: CloseStep,
        begun: bool,
    },
    Open {
        side: Side,
        command: Vec<String>,
        anchor: Option<Anchor>,
    },
    Capture(u64),
    Window(u64, WindowCommand),
}

#[derive(Debug, PartialEq, Eq)]
pub struct Request {
    pub token: String,
    pub operation: Operation,
}

/// The fields that nothing has asked for yet.
struct Fields(Map<String, Value>);

fn valid_text(text: &str) -> bool {
    !text.contains('\0')
}

impl Fields {
    fn take<T>(&mut self, name: &str, read: impl FnOnce(&Value) -> Option<T>) -> Result<Option<T>> {
        match self.0.remove(name) {
            None => Ok(None),
            Some(value) => read(&value).with_context(|| format!("Invalid {name} field")).map(Some),
        }
    }

    fn text(&mut self, name: &str) -> Result<Option<String>> {
        self.take(name, |value| value.as_str().filter(|text| valid_text(text)).map(String::from))
    }

    fn number(&mut self, name: &str, first: u64, last: u64) -> Result<Option<u64>> {
        self.take(name, |value| value.as_u64().filter(|number| (first..=last).contains(number)))
    }

    fn flag(&mut self, name: &str) -> Result<bool> {
        Ok(self.take(name, Value::as_bool)?.unwrap_or(false))
    }

    fn words(&mut self, name: &str) -> Result<Option<Vec<String>>> {
        self.take(name, |value| {
            let texts = value.as_array()?.iter().map(|item| item.as_str().filter(|text| valid_text(text)));
            texts.map(|text| text.map(String::from)).collect()
        })
    }

    fn window(&mut self, name: &str) -> Result<u64> {
        required(self.number(name, 1, LAST_ID)?)
    }

    fn command(&mut self) -> Result<Vec<String>> {
        let command = required(self.words("command")?)?;
        ensure!(command.first().is_some_and(|program| !program.is_empty()), "Provide an application command");
        Ok(command)
    }

    fn one_of(&mut self, name: &str, choices: &[&str]) -> Result<Option<String>> {
        self.take(name, |value| value.as_str().filter(|text| choices.contains(text)).map(String::from))
    }

    fn point(&mut self, x: &str, y: &str) -> Result<String> {
        let limit = i32::MAX as u64;
        Ok(format!("{} {}", required(self.number(x, 0, limit)?)?, required(self.number(y, 0, limit)?)?))
    }

    fn button(&mut self) -> Result<String> {
        Ok(self.one_of("button", &["left", "middle", "right"])?.unwrap_or_else(|| "left".into()))
    }

    fn end(self, op: &str) -> Result<()> {
        ensure!(self.0.is_empty(), "Unexpected field for {op}");
        Ok(())
    }
}

fn required<T>(value: Option<T>) -> Result<T> {
    value.context("Incomplete request")
}

fn action(name: &str) -> Result<WindowCommand> {
    let foreground = match name {
        "kill" | "split h" | "split v" | "layout tabbed" | "layout toggle split" => false,
        "focus" | "fullscreen toggle" | "floating toggle" | "move left" | "move right" | "move up"
        | "move down" => true,
        _ => bail!("Invalid window action"),
    };
    Ok(WindowCommand::Act { action: name.into(), foreground })
}

/// Key names, or the Unicode names of characters. Nothing else can reach the compositor.
fn keys(names: Vec<String>) -> Result<WindowCommand> {
    let valid = |name: &String| {
        (1..=64).contains(&name.len())
            && name.bytes().all(|byte| byte.is_ascii_alphanumeric() || b"_+".contains(&byte))
    };
    ensure!((1..=256).contains(&names.len()) && names.iter().all(valid), "Expected 1–256 XKB key names");
    Ok(WindowCommand::Input(format!("key {}", names.join(" "))))
}

fn close(fields: &mut Fields) -> Result<Operation> {
    let step = fields.text("action")?;
    let wait = fields.number("wait", 1, MAX_WAIT)?.map(Duration::from_secs);
    let force = fields.flag("force")?;
    ensure!(wait.is_none() || step.as_deref() == Some("status"), "--wait requires close status");
    ensure!(
        !force || step.as_deref().is_none_or(|step| step == "finish"),
        "--force requires close or close finish"
    );
    let step = match step.as_deref() {
        None if force => {
            return Ok(Operation::Cooperate { step: CloseStep::Finish { force }, begun: false });
        }
        None => return Ok(Operation::Close),
        Some("begin") => CloseStep::Begin,
        Some("status") => CloseStep::Status { wait },
        Some("finish") => CloseStep::Finish { force },
        Some("cancel") => CloseStep::Cancel,
        Some(_) => bail!("Invalid close action"),
    };
    Ok(Operation::Cooperate { step, begun: true })
}

fn open(fields: &mut Fields, side: Side) -> Result<Operation> {
    let command = fields.command()?;
    let anchor = match fields.number("anchor", 1, LAST_ID)? {
        Some(window) => Some(Anchor {
            window,
            fork: fields.flag("fork")?,
            wait_for_tiled: fields.flag("wait_for_tiled")?,
        }),
        None => None,
    };
    Ok(Operation::Open { side, command, anchor })
}

fn operation(op: &str, fields: &mut Fields) -> Result<Operation> {
    let report = |fields: &mut Fields, action| -> Result<Operation> {
        // Older clients also send the text of the last report.
        fields.text("value")?;
        Ok(Operation::Update(action))
    };
    Ok(match op {
        "lock" => Operation::Lock,
        "unlock" => Operation::Unlock,
        "status" => Operation::Status,
        "windows" | "tree" => Operation::Tree,
        "refresh-apps" => Operation::RefreshApps,
        "close" => close(fields)?,
        "title" => Operation::Update(Action::Title(required(fields.text("value")?)?)),
        "working" => report(fields, Action::Working)?,
        "idle" => report(fields, Action::Idle)?,
        "complete" => report(fields, Action::End(Outcome::Complete))?,
        "stopped" => report(fields, Action::End(Outcome::Stopped))?,
        "failed" => report(fields, Action::End(Outcome::Failed))?,
        "ack" => report(fields, Action::Acknowledge)?,
        "attention" => Operation::Update(Action::Attention(fields.text("value")?.unwrap_or_default())),
        "remember" => {
            let command = fields.words("command")?.unwrap_or_default();
            ensure!(
                command.first().is_none_or(|program| !program.is_empty()),
                "Provide an application command"
            );
            Operation::Remember {
                command,
                cwd: fields.text("cwd")?,
                title: fields.text("title")?,
                remote: fields.flag("remote")?,
            }
        }
        "codex-sign-in" => {
            let started =
                fields.take("started", |value| Duration::try_from_secs_f64(value.as_f64()?).ok())?;
            let rejected = required(fields.take("rejected", Value::as_bool)?)?;
            Operation::CodexSignIn { started: required(started)?, rejected }
        }
        "tab" => open(fields, Side::Tab)?,
        "split" => {
            let axis = required(fields.text("axis")?)?;
            let side = match axis.as_str() {
                "horizontal" => Side::Right,
                "vertical" => Side::Below,
                _ => bail!("Invalid split direction"),
            };
            open(fields, side)?
        }
        "capture" => Operation::Capture(fields.window("window")?),
        _ => Operation::Window(fields.window("window")?, window(op, fields)?),
    })
}

fn window(op: &str, fields: &mut Fields) -> Result<WindowCommand> {
    Ok(match op {
        "wm" => action(&required(fields.text("action")?)?)?,
        "swap" => WindowCommand::Edit(format!("swap {}", fields.window("other")?)),
        "place" => {
            let positions = ["left", "right", "above", "below", "tab"];
            let position = fields.one_of("position", &positions).context("Invalid window position")?;
            WindowCommand::Edit(format!("place {} {}", required(position)?, fields.window("anchor")?))
        }
        "resize" => WindowCommand::Edit(format!("resize {}", required(fields.number("percent", 1, 99)?)?)),
        "key" => keys(required(fields.words("command")?)?)?,
        "type" => {
            let text = required(fields.text("value")?)?;
            ensure!(!text.chars().any(char::is_control), "Expected 1–256 printable characters");
            let names = text.chars().map(|character| format!("U{:04X}", character as u32)).collect();
            keys(names).context("Expected 1–256 printable characters")?
        }
        "click" => {
            let (point, button) = (fields.point("x", "y")?, fields.button()?);
            let count = fields.number("count", 1, 2)?.unwrap_or(1);
            WindowCommand::Input(format!("click {point} {button} {count}"))
        }
        "drag" => {
            let (from, to) = (fields.point("x", "y")?, fields.point("end_x", "end_y")?);
            WindowCommand::Input(format!("drag {from} {to} {}", fields.button()?))
        }
        "scroll" => {
            let point = fields.point("x", "y")?;
            let direction = required(fields.one_of("direction", &["up", "down", "left", "right"])?)?;
            let steps = required(fields.number("steps", 1, 100)?)?;
            WindowCommand::Input(format!("scroll {point} {direction} {steps}"))
        }
        _ => bail!("Unknown operation"),
    })
}

/// Names whose other requirements would otherwise hide that the operation does not exist.
const WINDOW_OPERATIONS: [&str; 9] =
    ["wm", "swap", "place", "resize", "key", "type", "click", "drag", "scroll"];
const OPERATIONS: [&str; 19] = [
    "lock",
    "unlock",
    "status",
    "windows",
    "tree",
    "refresh-apps",
    "close",
    "title",
    "working",
    "idle",
    "complete",
    "stopped",
    "failed",
    "ack",
    "attention",
    "remember",
    "codex-sign-in",
    "tab",
    "split",
];

impl Request {
    pub fn parse(line: &[u8]) -> Result<Self> {
        ensure!(line.len() <= MAX_REQUEST_BYTES, "Request too large");
        let Value::Object(fields) = serde_json::from_slice(line)? else {
            bail!("Expected a request object");
        };
        let mut fields = Fields(fields);
        let op = fields.text("op")?.unwrap_or_default();
        let known = OPERATIONS.contains(&op.as_str()) || WINDOW_OPERATIONS.contains(&op.as_str());
        ensure!(known || op == "capture", "Unknown operation");
        let token = fields.text("token")?.unwrap_or_default();
        let operation = operation(&op, &mut fields)?;
        fields.end(&op)?;
        if let Operation::Window(window, WindowCommand::Edit(edit)) = &operation {
            let other = edit.rsplit(' ').next().filter(|_| !edit.starts_with("resize"));
            ensure!(other != Some(window.to_string().as_str()), "Expected two different windows");
        }
        Ok(Self { token, operation })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn parse(text: &str) -> Result<Operation> {
        Request::parse(text.as_bytes()).map(|request| request.operation)
    }

    #[test]
    fn accepts_the_existing_cli() {
        let open = |side, anchor| Operation::Open {
            side,
            command: vec!["kitty".into(), "--".into(), "a b".into()],
            anchor,
        };
        let input = |text: &str| Operation::Window(7, WindowCommand::Input(text.into()));
        let edit = |text: &str| Operation::Window(7, WindowCommand::Edit(text.into()));
        let finish = Operation::Cooperate { step: CloseStep::Finish { force: true }, begun: false };
        for (text, wanted) in [
            (
                r#"{"op":"attention","value":"Pick one"}"#,
                Operation::Update(Action::Attention("Pick one".into())),
            ),
            (r#"{"op":"working","value":""}"#, Operation::Update(Action::Working)),
            (r#"{"op":"split","axis":"vertical","command":["kitty","--","a b"]}"#, open(Side::Below, None)),
            (
                r#"{"op":"tab","command":["kitty","--","a b"],"anchor":7,"fork":true}"#,
                open(Side::Tab, Some(Anchor { window: 7, fork: true, wait_for_tiled: false })),
            ),
            (r#"{"op":"type","window":7,"value":"aé"}"#, input("key U0061 U00E9")),
            (r#"{"op":"click","window":7,"x":1,"y":2}"#, input("click 1 2 left 1")),
            (r#"{"op":"place","window":7,"anchor":8,"position":"below"}"#, edit("place below 8")),
            (r#"{"op":"close"}"#, Operation::Close),
            (r#"{"op":"close","force":true}"#, finish),
        ] {
            assert_eq!(parse(text).unwrap(), wanted, "{text}");
        }
    }

    #[test]
    fn rejects_malformed_requests() {
        for bad in [
            r#"{"op":"title"}"#,
            r#"{"op":"tab","command":[""]}"#,
            r#"{"op":"tab","command":["kitty"],"fork":true}"#,
            r#"{"op":"split","axis":"diagonal","command":["kitty"]}"#,
            r#"{"op":"lock","extra":1}"#,
            r#"{"op":"title","value":"a\u0000b"}"#,
            r#"{"op":"wm","window":-1,"action":"kill"}"#,
            r#"{"op":"wm","window":7,"action":"exit"}"#,
            r#"{"op":"key","window":7,"command":["a; exit"]}"#,
            r#"{"op":"type","window":7,"value":"a\nb"}"#,
            r#"{"op":"swap","window":7,"other":7}"#,
            r#"{"op":"resize","window":7,"percent":100}"#,
            r#"{"op":"close","action":"begin","wait":3}"#,
            r#"{"op":"launch-missiles"}"#,
            "[]",
        ] {
            assert!(parse(bad).is_err(), "{bad}");
        }
    }
}
