//! Skills of a folder, and the chat of one Take Action dialog.
//!
//! The request waits in the chat's queue. Codex starts it as soon as a terminal opens the chat.
//! Until then the dialog can take it back and queue another one.

use super::{
    PATIENCE, Problem,
    client::{Server, with_server},
};
use futures_channel::mpsc;
use futures_util::StreamExt;
use gio::prelude::*;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    cell::RefCell,
    collections::BTreeMap,
    path::{Path, PathBuf},
    time::Duration,
};

/// Longer names of chats would not fit in a list.
const TITLE: usize = 72;
/// Codex writes several lines at a time.
const PAUSE: Duration = Duration::from_millis(200);

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Skill {
    pub description: String,
    pub path: PathBuf,
}

/// One line for a request, as the name of its chat and its workspace.
pub fn title(prompt: &str) -> String {
    prompt.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(TITLE).collect()
}

async fn list(server: &Server, folder: &Path) -> Result<BTreeMap<String, Skill>, Problem> {
    let found = server.call("skills/list", json!({ "cwds": [folder] })).await?;
    let groups = found["data"].as_array().ok_or(Problem::Unexpected)?;
    let skills = groups.iter().filter_map(|group| group["skills"].as_array()).flatten();
    let skills = skills.filter(|skill| skill["enabled"] == true).filter_map(|skill| {
        let text = |name: &str| skill[name].as_str().filter(|text| !text.is_empty());
        let description = text("shortDescription").or(text("description")).unwrap_or_default();
        let description = description.split_whitespace().collect::<Vec<_>>().join(" ");
        Some((text("name")?.to_owned(), Skill { description, path: text("path")?.into() }))
    });
    Ok(skills.collect())
}

pub async fn skills(folder: &Path, home: Option<&str>) -> Result<BTreeMap<String, Skill>, Problem> {
    with_server(folder, home, PATIENCE, async |server| list(server, folder).await).await
}

/// What the dialog left in its chat.
struct Contents {
    waiting: Vec<String>,
    /// Our request ran, but ended without an answer.
    turn: Option<String>,
}

pub struct Chat {
    /// Marks our own requests. It also names the chat to a server, whose reply can get lost.
    pub key: String,
    home: Option<String>,
    thread: RefCell<Option<String>>,
}

impl Chat {
    pub fn new(home: Option<String>) -> Self {
        Self { key: glib::uuid_string_random().replace('-', ""), home, thread: RefCell::default() }
    }

    pub fn started(&self) -> bool {
        self.thread.borrow().is_some()
    }

    fn thread(&self) -> Result<String, Problem> {
        self.thread.borrow().clone().ok_or(Problem::Unexpected)
    }

    async fn on_server<T>(
        &self,
        folder: &Path,
        work: impl AsyncFnOnce(&Server) -> Result<T, Problem>,
    ) -> Result<T, Problem> {
        with_server(folder, self.home.as_deref(), PATIENCE, work).await
    }

    async fn contents(&self, server: &Server) -> Result<Contents, Problem> {
        let thread = self.thread()?;
        let waiting = queue(server, &thread).await?;
        let turns =
            server.call("thread/turns/list", json!({ "threadId": thread, "itemsView": "full" })).await?;
        let turns = turns["data"].as_array().ok_or(Problem::Unexpected)?;
        let items: Vec<&Value> = turns.iter().filter_map(|turn| turn["items"].as_array()).flatten().collect();
        let ours = waiting.iter().all(|request| request["clientUserMessageId"] == self.key)
            && items.iter().all(|item| item["type"] == "userMessage" && item["clientId"] == self.key)
            && turns.len() == items.len()
            && turns.len() <= 1;
        if !ours {
            return Err(Problem::Taken);
        }
        Ok(Contents {
            waiting: waiting.iter().map(id).collect::<Result<_, _>>()?,
            turn: turns.first().map(id).transpose()?,
        })
    }

    /// Empty the chat, provided that it holds nothing but our unanswered request.
    async fn take_back(&self, server: &Server) -> Result<(), Problem> {
        let thread = self.thread()?;
        let Contents { waiting, turn } = self.contents(server).await?;
        for request in waiting {
            let request = json!({ "threadId": thread, "queuedSubmissionId": request });
            if server.call("thread/queue/delete", request).await?["deleted"] != true {
                return Err(Problem::Taken);
            }
        }
        let Some(turn) = turn else { return Ok(()) };
        // Only one server at a time can open a chat for writing.
        let opened = server.call("thread/resume", json!({ "threadId": thread, "excludeTurns": true })).await;
        opened.map_err(|problem| match problem {
            Problem::Failed(reason) if reason.contains("active writer") => Problem::Taken,
            other => other,
        })?;
        server.call("thread/revert", json!({ "threadId": thread, "beforeTurnId": turn })).await.map(drop)
    }

    /// Leave a request in the chat, in place of an earlier one without an answer. `names` are the
    /// skills that the request mentions, and `picked` those chosen from the list.
    pub async fn submit(
        &self,
        folder: &Path,
        prompt: &str,
        names: &[String],
        picked: &BTreeMap<String, PathBuf>,
    ) -> Result<String, Problem> {
        let mut message = vec![json!({ "type": "text", "text": prompt })];
        let skills = self.on_server(folder, async |server| {
            server.require_access().await?;
            let available = if names.is_empty() { BTreeMap::new() } else { list(server, folder).await? };
            for (name, path) in picked {
                if available.get(name).is_none_or(|skill| skill.path != *path) {
                    return Err(Problem::Skill(name.clone()));
                }
            }
            if self.started() {
                self.take_back(server).await?;
            } else {
                // The server already runs in the folder. Naming it again could mark it as trusted,
                // and a sandbox set here would stay with the chat. Only paginated chats can be
                // reverted.
                let thread = server.call("thread/start", json!({ "historyMode": "paginated" })).await?;
                let thread = id(&thread["thread"])?;
                // Codex saves a chat once it has a name or a turn.
                rename(server, &thread, &title(prompt)).await?;
                self.thread.replace(Some(thread));
            }
            Ok(names
                .iter()
                .filter_map(|name| {
                    let skill = available.get(name)?;
                    Some(json!({ "type": "skill", "name": name, "path": skill.path }))
                })
                .collect::<Vec<_>>())
        });
        message.extend(skills.await?);
        let thread = self.thread()?;
        // A server that has opened the chat would start the request at once.
        self.on_server(folder, async |server| {
            rename(server, &thread, &title(prompt)).await?;
            let request = json!({ "threadId": thread, "clientUserMessageId": self.key, "input": message });
            server.call("thread/queue/add", request).await
        })
        .await?;
        Ok(thread)
    }

    /// Wait until something else opens the chat or writes to it.
    pub async fn taken(&self) {
        let look = async || {
            let home = atowm_core::home();
            let path = self.on_server(&home, async |server| {
                let found = server.call("thread/read", json!({ "threadId": self.thread()? })).await?;
                if self.contents(server).await?.turn.is_some() {
                    return Err(Problem::Taken);
                }
                found["thread"]["path"].as_str().map(PathBuf::from).ok_or(Problem::Unexpected)
            });
            path.await
        };
        let (changed, mut changes) = mpsc::unbounded();
        let mut watch: Option<gio::FileMonitor> = None;
        loop {
            match look().await {
                Err(Problem::Taken) => return,
                Ok(path) if watch.is_none() => {
                    let file = gio::File::for_path(path);
                    let monitor = file.monitor_file(gio::FileMonitorFlags::NONE, gio::Cancellable::NONE).ok();
                    let changed = changed.clone();
                    monitor.iter().for_each(|monitor| {
                        let changed = changed.clone();
                        monitor.connect_changed(move |_, _, _, _| drop(changed.unbounded_send(())));
                    });
                    watch = monitor;
                    // Something may have happened just before.
                    continue;
                }
                // The next request looks again.
                Err(problem) => tracing::warn!(%problem, "cannot watch the chat"),
                Ok(_) => {}
            }
            changes.next().await;
            glib::timeout_future(PAUSE).await;
            while changes.try_recv().is_ok() {}
        }
    }

    /// Delete the chat unless something has happened in it.
    pub async fn withdraw(&self) -> Result<(), Problem> {
        let thread = self.thread()?;
        self.on_server(&atowm_core::home(), async |server| {
            if self.contents(server).await?.turn.is_none() {
                server.call("thread/delete", json!({ "threadId": thread })).await?;
            }
            Ok(())
        })
        .await
    }
}

fn id(entry: &Value) -> Result<String, Problem> {
    entry["id"].as_str().map(String::from).ok_or(Problem::Unexpected)
}

async fn queue(server: &Server, thread: &str) -> Result<Vec<Value>, Problem> {
    let mut found = server.call("thread/queue/list", json!({ "threadId": thread })).await?;
    match found["data"].take() {
        Value::Array(requests) => Ok(requests),
        _ => Err(Problem::Unexpected),
    }
}

async fn rename(server: &Server, thread: &str, name: &str) -> Result<(), Problem> {
    server.call("thread/name/set", json!({ "threadId": thread, "name": name })).await.map(drop)
}
