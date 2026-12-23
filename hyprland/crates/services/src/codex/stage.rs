//! Skills of a folder, and chats that hold a request until a terminal opens them.

use super::{
    PATIENCE, Problem,
    client::{Server, failed, with_server},
};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    cell::RefCell,
    collections::BTreeMap,
    path::{Path, PathBuf},
};

/// Longer names of chats would not fit in a list.
const TITLE: usize = 72;

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Skill {
    pub description: String,
    pub path: PathBuf,
}

/// A skill as part of a request.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct SkillInput {
    #[serde(rename = "type")]
    kind: String,
    name: String,
    path: PathBuf,
}

/// One line for a request, as the name of its chat and its workspace.
pub fn title(prompt: &str) -> String {
    prompt.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(TITLE).collect()
}

async fn list(server: &Server, folder: &Path) -> Result<BTreeMap<String, Skill>, Problem> {
    let found = server.call("skills/list", json!({ "cwds": [folder] })).await?;
    let groups = found["data"].as_array().ok_or_else(|| failed("Unexpected list of skills"))?;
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

pub async fn archive(folder: &Path, thread: &str, home: Option<&str>) -> Result<(), Problem> {
    let archived = with_server(folder, home, PATIENCE, async |server| {
        server.call("thread/archive", json!({ "threadId": thread })).await
    });
    archived.await.map(drop)
}

/// Save a request in a new chat without starting it. Returns the chat and the skills it uses.
/// `names` are the skills that the request mentions, and `picked` those chosen from the list.
pub async fn stage(
    folder: &Path,
    prompt: &str,
    names: &[String],
    picked: &BTreeMap<String, PathBuf>,
    home: Option<&str>,
) -> Result<(String, Vec<SkillInput>), Problem> {
    let created = RefCell::new(None);
    let staged = with_server(folder, home, PATIENCE, async |server| {
        server.require_access().await?;
        let available = if names.is_empty() { BTreeMap::new() } else { list(server, folder).await? };
        for (name, path) in picked {
            if available.get(name).is_none_or(|skill| skill.path != *path) {
                return Err(Problem::Skill(name.clone()));
            }
        }
        let skills = names.iter().filter_map(|name| {
            let skill = available.get(name)?;
            Some(SkillInput { kind: "skill".into(), name: name.clone(), path: skill.path.clone() })
        });
        // The server already runs in the folder. Naming it again could mark it as trusted, and a
        // sandbox set here would stay with the chat.
        let thread = server.call("thread/start", json!({})).await?;
        let thread = thread["thread"]["id"].as_str().ok_or_else(|| failed("Codex made no chat"))?.to_owned();
        *created.borrow_mut() = Some(thread.clone());
        let message = json!({
            "type": "message", "role": "user", "content": [{ "type": "input_text", "text": prompt }],
        });
        server.call("thread/inject_items", json!({ "threadId": thread, "items": [message] })).await?;
        server.call("thread/name/set", json!({ "threadId": thread, "name": title(prompt) })).await?;
        Ok((thread, skills.collect()))
    });
    let staged = staged.await;
    // The failed server has gone, so tidy up through another one.
    let left = created.take().filter(|_| staged.is_err());
    if let Some(thread) = left
        && let Err(error) = archive(folder, &thread, home).await
    {
        tracing::warn!(thread, %error, "cannot archive an unstarted chat");
    }
    staged
}
