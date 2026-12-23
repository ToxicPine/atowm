//! A private Codex app-server for one operation. It speaks JSON Lines on its standard streams.

use gio::prelude::*;
use serde_json::{Value, json};
use std::{
    cell::Cell,
    ffi::OsStr,
    fmt,
    path::Path,
    time::{Duration, Instant},
};

/// Codex saves a new chat after its input ends.
const FAREWELL: Duration = Duration::from_secs(3);

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Problem {
    /// Codex needs a new sign-in. The server may have rejected one that is still saved here.
    SignedOut {
        rejected: bool,
        started: Instant,
    },
    /// There is no Codex CLI.
    Missing,
    TimedOut,
    /// It ended before it answered.
    Stopped,
    /// It asked something that only its terminal can show.
    Question,
    /// This chosen skill is not the one that the folder has now.
    Skill(String),
    /// What Codex said.
    Failed(String),
}

impl fmt::Display for Problem {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Failed(reason) => out.write_str(reason),
            other => write!(out, "{other:?}"),
        }
    }
}

impl std::error::Error for Problem {}

pub(super) fn failed(reason: impl fmt::Display) -> Problem {
    Problem::Failed(reason.to_string())
}

fn unauthorized(error: &Value) -> bool {
    let info = &error["codexErrorInfo"];
    info == "unauthorized"
        || error["code"] == 401
        || info
            .as_object()
            .is_some_and(|info| info.values().any(|detail| detail["httpStatusCode"] == 401))
        // Some failures only carry the server's status in their text.
        || error["message"].as_str().is_some_and(|text| text.contains("401 Unauthorized"))
}

/// Packaged desktops bring their own version under a name of its own.
pub fn executable() -> &'static str {
    const PACKAGED: &str = "atowm-action-codex";
    if glib::find_program_in_path(PACKAGED).is_some() { PACKAGED } else { "codex" }
}

pub struct Server {
    input: gio::OutputStream,
    output: gio::DataInputStream,
    /// This account belongs to OpenAI, so a refusal means that it needs a new sign-in.
    openai: Cell<bool>,
    calls: Cell<u64>,
    started: Instant,
}

/// Abandoning an operation also ends its server.
struct Child(gio::Subprocess);

impl Drop for Child {
    fn drop(&mut self) {
        self.0.force_exit();
    }
}

/// Start a server in a folder, run one operation on it and let it finish.
pub(super) async fn with_server<T>(
    folder: &Path,
    home: Option<&str>,
    patience: Duration,
    operation: impl AsyncFnOnce(&Server) -> Result<T, Problem>,
) -> Result<T, Problem> {
    let launcher = gio::SubprocessLauncher::new(
        gio::SubprocessFlags::STDIN_PIPE
            | gio::SubprocessFlags::STDOUT_PIPE
            | gio::SubprocessFlags::STDERR_SILENCE,
    );
    launcher.set_cwd(folder);
    // Tools that Codex runs must never hold a grant for a workspace.
    for name in glib::listenv().iter().filter(|name| name.to_string_lossy().starts_with("ATOWM_")) {
        launcher.unsetenv(name);
    }
    if let Some(home) = home {
        launcher.setenv("CODEX_HOME", home, true);
    }
    let command = [executable(), "app-server", "--stdio"].map(OsStr::new);
    if glib::find_program_in_path(command[0]).is_none() {
        return Err(Problem::Missing);
    }
    let child = Child(launcher.spawn(&command).map_err(|error| failed(error.message()))?);
    let (Some(input), Some(output)) = (child.0.stdin_pipe(), child.0.stdout_pipe()) else {
        return Err(failed("Codex has no standard streams"));
    };
    let server = Server {
        input,
        output: gio::DataInputStream::new(&output),
        openai: Cell::new(false),
        calls: Cell::new(0),
        started: Instant::now(),
    };
    let work = async {
        let client = json!({ "name": "atowm", "version": "1" });
        let hello = json!({ "clientInfo": client, "capabilities": { "experimentalApi": true } });
        server.call("initialize", hello).await?;
        server.send(&json!({ "method": "initialized" })).await?;
        operation(&server).await
    };
    let result = glib::future_with_timeout(patience, work).await.unwrap_or_else(|_| Err(Problem::TimedOut));
    let _ = server.input.close_future(glib::Priority::DEFAULT).await;
    let _ = glib::future_with_timeout(FAREWELL, child.0.wait_future()).await;
    result
}

impl Server {
    async fn send(&self, message: &Value) -> Result<(), Problem> {
        let line = format!("{message}\n").into_bytes();
        let written = self.input.write_all_future(line, glib::Priority::DEFAULT).await;
        written.map(drop).map_err(|(_, error)| failed(error.message()))
    }

    async fn receive(&self) -> Result<Value, Problem> {
        let line = self.output.read_line_future(glib::Priority::DEFAULT).await;
        let line = line.map_err(|error| failed(error.message()))?.ok_or(Problem::Stopped)?;
        let message: Value = serde_json::from_slice(&line).map_err(failed)?;
        if message.get("method").is_some() && message.get("id").is_some() {
            return Err(Problem::Question);
        }
        Ok(message)
    }

    pub(super) async fn call(&self, method: &str, params: Value) -> Result<Value, Problem> {
        let id = self.calls.get() + 1;
        self.calls.set(id);
        self.send(&json!({ "id": id, "method": method, "params": params })).await?;
        loop {
            let mut reply = self.receive().await?;
            if reply["id"] != id {
                continue;
            }
            return match reply.get("error") {
                Some(error) => Err(self.explain(error)),
                None => Ok(reply["result"].take()),
            };
        }
    }

    fn explain(&self, error: &Value) -> Problem {
        if self.openai.get() && unauthorized(error) {
            return Problem::SignedOut { rejected: true, started: self.started };
        }
        failed(error["message"].as_str().filter(|text| !text.is_empty()).unwrap_or("Codex could not do this"))
    }

    /// Fail unless Codex has the account that its provider needs. This never uses the network.
    pub(super) async fn require_access(&self) -> Result<(), Problem> {
        let account = self.call("account/read", json!({ "refreshToken": false })).await?;
        let Some(required) = account["requiresOpenaiAuth"].as_bool() else {
            return Err(failed("Unexpected answer to account/read"));
        };
        self.openai.set(required);
        if required && account["account"].is_null() {
            return Err(Problem::SignedOut { rejected: false, started: self.started });
        }
        Ok(())
    }

    /// Wait for the last message of a turn.
    pub(super) async fn answer(&self, thread: &str, turn: &str) -> Result<String, Problem> {
        let mut answer = String::new();
        loop {
            let message = self.receive().await?;
            let params = &message["params"];
            if params["threadId"] != thread {
                continue;
            }
            match message["method"].as_str() {
                Some("item/completed") if params["turnId"] == turn => {
                    let item = &params["item"];
                    if item["type"] == "agentMessage" {
                        answer = item["text"].as_str().unwrap_or_default().to_owned();
                    }
                }
                Some("turn/completed") if params["turn"]["id"] == turn => {
                    let done = params["turn"]["status"] == "completed" && !answer.is_empty();
                    return if done { Ok(answer) } else { Err(self.explain(&params["turn"]["error"])) };
                }
                _ => {}
            }
        }
    }
}
