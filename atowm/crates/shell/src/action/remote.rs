//! The same steps on a server, through `atowm-action-host`. A draft only goes there on Start.

use super::{Host, Location, Pending, Place, Plan, Problem, Staged, Tree, sentence};
use crate::{
    git::{Base, RemoteBranch},
    problems,
    shell::Shell,
};
use atowm_core::target::Target;
use atowm_i18n::tr;
use atowm_services::{codex::Skill, remote};
use serde::de::DeserializeOwned;
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    path::{Path, PathBuf},
    time::Duration,
};

const LOOK: Duration = Duration::from_secs(40);
/// It can include a fetch and a large checkout.
const PREPARE: Duration = Duration::from_secs(150);
/// The server's helper gives up a little earlier, so that it never stays behind.
const WATCH: Duration = Duration::from_secs(330);

fn odd() -> Problem {
    Problem::Other(tr!("The server sent no usable answer."))
}

fn read<T: DeserializeOwned>(value: &Value) -> Result<T, Problem> {
    T::deserialize(value).map_err(|_| odd())
}

/// A server can only name folders, never options or control characters.
fn folder(value: &Value) -> Result<PathBuf, Problem> {
    let text = value.as_str().filter(|text| text.starts_with('/') && !text.chars().any(char::is_control));
    text.map(PathBuf::from).ok_or_else(odd)
}

/// The base of a new worktree as the server writes it: a full local ref, or a remote's branch.
fn encode(base: &Option<Base>) -> Value {
    match base {
        None => Value::Null,
        Some(Base::Local(branch)) => format!("refs/heads/{branch}").into(),
        Some(Base::Remote(RemoteBranch { remote, branch })) => json!({ "remote": remote, "branch": branch }),
    }
}

fn decode(value: &Value) -> Result<Option<Base>, Problem> {
    Ok(match value {
        Value::Null => None,
        Value::String(name) => Some(Base::Local(name.strip_prefix("refs/heads/").ok_or_else(odd)?.into())),
        _ => Some(Base::Remote(RemoteBranch {
            remote: read(&value["remote"])?,
            branch: read(&value["branch"])?,
        })),
    })
}

fn tree(value: &Value) -> Result<Option<Tree>, Problem> {
    if value.is_null() {
        return Ok(None);
    }
    let tree: Tree = read(value)?;
    folder(&value["path"]).and(folder(&value["source_root"]))?;
    let inside = tree
        .subdir
        .components()
        .all(|part| matches!(part, std::path::Component::Normal(_) | std::path::Component::CurDir));
    if inside { Ok(Some(tree)) } else { Err(odd()) }
}

async fn ask(shell: &Shell, target: &Target, message: &Value, patience: Duration) -> Result<Value, Problem> {
    let control = shell.remotes.get(target).and_then(|connection| connection.control());
    let reply = remote::action(target, control.as_deref(), message, patience).await;
    reply.map_err(|problem| Problem::Other(problems::server(&problem, "atowm-action-host")))
}

/// For questions, which change nothing.
async fn question(shell: &Shell, target: &Target, message: Value) -> Result<Value, Problem> {
    let reply = ask(shell, target, &message, LOOK).await?;
    let error = || reply["error"].as_str().map(String::from);
    match reply["status"].as_str() {
        Some("ok") => Ok(reply),
        Some("taken") => Err(Problem::Taken),
        Some("draft") => Err(error().map_or_else(odd, Problem::Draft)),
        _ => Err(error().map_or_else(odd, Problem::Other)),
    }
}

impl Host {
    pub(super) async fn remote_home(&self, target: &Target) -> Result<Place, Problem> {
        let reply = question(&self.shell, target, json!({ "op": "home", "path": target.path })).await?;
        Ok(Place { folder: folder(&reply["folder"])?, detail: read(&reply["detail"])? })
    }

    pub(super) async fn remote_folder(&self, target: &Target, path: &str) -> Result<bool, Problem> {
        let reply = question(&self.shell, target, json!({ "op": "directory", "path": path })).await?;
        Ok(reply["directory"] == true)
    }

    pub(super) async fn remote_resolve(
        &self,
        target: &Target,
        location: &Location,
        current: &Path,
        previous: &Path,
    ) -> Result<(Place, Option<Base>), Problem> {
        let message = json!({
            "op": "resolve", "path": current, "previous": previous,
            "projects": self.projects, "location": location,
        });
        let reply = question(&self.shell, target, message).await?;
        let place = Place { folder: folder(&reply["folder"])?, detail: read(&reply["detail"])? };
        Ok((place, decode(&reply["base"])?))
    }

    pub(super) async fn remote_skills(
        &self,
        target: &Target,
        folder: &Path,
    ) -> Result<BTreeMap<String, Skill>, Problem> {
        let reply = question(&self.shell, target, json!({ "op": "skills", "path": folder })).await?;
        read(&reply["skills"])
    }

    pub(super) async fn remote_stage(
        &self,
        target: &Target,
        plan: &Plan,
        picked: &BTreeMap<String, PathBuf>,
    ) -> Result<Staged, Problem> {
        let request = json!({
            "plan": {
                "folder": plan.place.folder, "detail": plan.place.detail, "base": encode(&plan.base),
                "prompt": plan.prompt,
            },
            "picked": picked,
            "tree": self.tree(plan),
        });
        let known =
            self.pending.borrow().as_ref().filter(|it| it.request == request).map(|it| it.key.clone());
        let key = match known {
            Some(key) => key,
            None => atowm_core::random_hex(16).map_err(anyhow::Error::from)?,
        };
        self.pending.replace(Some(Pending { key: key.clone(), request: request.clone() }));
        let mut message = request;
        (message["op"], message["key"], message["chat"]) =
            ("prepare".into(), key.into(), self.chat.key.as_str().into());
        self.asked.set(true);
        // The same key gives the same answer, so another Start cannot send the request twice.
        let again = |reason: &str| {
            Problem::Other(tr!("{reason} Start again to ask for the result.", reason = sentence(reason)))
        };
        let reply =
            ask(&self.shell, target, &message, PREPARE).await.map_err(|error| again(&error.to_string()))?;
        let error = reply["error"].as_str();
        match reply["status"].as_str() {
            Some("ok") => {
                let staged = Staged { folder: folder(&reply["cwd"])?, thread: read(&reply["session"])? };
                let tree = tree(&reply["tree"])?;
                // Until the whole reply makes sense, another Start must ask about the same request.
                self.pending.take();
                if let Some(tree) = tree {
                    self.keep(plan, tree);
                }
                Ok(staged)
            }
            Some(status @ ("error" | "taken")) => {
                self.pending.take();
                if let Some(tree) = tree(&reply["tree"])? {
                    self.keep(plan, tree);
                }
                if status == "taken" {
                    return Err(Problem::Taken);
                }
                Err(error.map_or_else(odd, |error| Problem::Other(error.into())))
            }
            Some("pending") => Err(again(&tr!("The server is still working on it."))),
            _ => Err(again(error.unwrap_or(&tr!("The server did not confirm the request.")))),
        }
    }

    pub(super) async fn remote_taken(&self, target: &Target) {
        let message = json!({ "op": "watch", "chat": self.chat.key });
        loop {
            match ask(&self.shell, target, &message, WATCH).await {
                Ok(reply) if reply["status"] == "taken" => return,
                Ok(reply) if reply["status"] == "ok" => {}
                // The next request looks again.
                _ => std::future::pending().await,
            }
        }
    }

    pub(super) async fn remote_withdraw(&self, target: &Target) -> Result<(), Problem> {
        let message = json!({ "op": "withdraw", "chat": self.chat.key });
        question(&self.shell, target, message).await.map(drop)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_server_cannot_send_paths_that_leave_the_checkout() {
        let make = |path: &str, subdir: &str| {
            tree(&json!({ "task_id": "a", "path": path, "source_root": "/src", "subdir": subdir })).is_ok()
        };
        assert!(make("/home/me/tree", ".") && make("/home/me/tree", "a/b"));
        assert!(
            !make("tree", ".") && !make("/tree\n", ".") && !make("/tree", "../x") && !make("/tree", "/x")
        );
        let base = Some(Base::Remote(RemoteBranch { remote: "origin".into(), branch: "main".into() }));
        assert_eq!(decode(&encode(&base)).unwrap(), base);
        assert!(decode(&json!("main")).is_err());
    }
}
