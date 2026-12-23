//! Repositories, branches and worktrees. Git runs in the background, never through a shell.

use anyhow::{Context, Result, bail};
use gtk::gio;
use std::{
    ffi::OsStr,
    path::{Path, PathBuf},
};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Repository {
    /// The top folder of the current checkout.
    pub root: PathBuf,
    /// Empty when no branch is checked out.
    pub current: String,
    /// Local branches first, then remote ones. Most recent first in each group.
    pub branches: Vec<String>,
}

async fn git(folder: &Path, arguments: &[&OsStr]) -> Result<String> {
    let launcher =
        gio::SubprocessLauncher::new(gio::SubprocessFlags::STDOUT_PIPE | gio::SubprocessFlags::STDERR_PIPE);
    launcher.setenv("GIT_TERMINAL_PROMPT", "0", true);
    // The error text decides whether a folder is a repository.
    launcher.setenv("LC_ALL", "C.UTF-8", true);
    let mut command = vec![OsStr::new("git"), OsStr::new("-C"), folder.as_os_str()];
    command.extend(arguments);
    let process = launcher.spawn(&command).context("Cannot run git")?;
    let (output, errors) = process.communicate_utf8_future(None).await?;
    if process.is_successful() {
        return Ok(output.map(String::from).unwrap_or_default());
    }
    let errors = errors.map(String::from).unwrap_or_default();
    let reason = errors.trim().trim_start_matches("fatal: ").trim_start_matches("error: ");
    bail!("{}", if reason.is_empty() { "Git failed" } else { reason })
}

fn arguments<'a>(list: &[&'a str]) -> Vec<&'a OsStr> {
    list.iter().copied().map(OsStr::new).collect()
}

/// Read a repository, or nothing for an ordinary folder.
pub async fn inspect(folder: &Path) -> Result<Option<Repository>> {
    let root = match git(folder, &arguments(&["rev-parse", "--show-toplevel"])).await {
        Ok(root) => PathBuf::from(root.trim_end_matches('\n')),
        Err(error) if error.to_string().contains("not a git repository") => return Ok(None),
        Err(error) => return Err(error),
    };
    let current = git(folder, &arguments(&["branch", "--show-current"])).await?;
    let list = |pattern: &'static str| async move {
        let format = "--format=%(refname:short)%09%(symref)";
        git(folder, &arguments(&["for-each-ref", "--sort=-committerdate", format, pattern])).await
    };
    let mut branches = Vec::new();
    for text in [list("refs/heads").await?, list("refs/remotes").await?] {
        // Leave out pointers such as origin/HEAD.
        let names = text.lines().filter_map(|line| line.strip_suffix('\t'));
        branches.extend(names.map(String::from));
    }
    Ok(Some(Repository { root, current: current.trim().into(), branches }))
}

/// Create a branch and check it out in its own folder.
pub async fn add_worktree(repository: &Path, folder: &Path, branch: &str, base: &str) -> Result<()> {
    let parent = folder.parent().context("Invalid worktree folder")?;
    std::fs::create_dir_all(parent).with_context(|| format!("Cannot create {}", parent.display()))?;
    let mut command = arguments(&["worktree", "add", "--no-track", "-b", branch, "--"]);
    command.push(folder.as_os_str());
    command.push(OsStr::new(base));
    git(repository, &command).await?;
    Ok(())
}
