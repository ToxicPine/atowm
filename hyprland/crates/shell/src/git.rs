//! Repositories, branches and worktrees. Git runs in the background, never through a shell.

use anyhow::{Context, Result, anyhow, bail, ensure};
use atowm_core::short_path;
use atowm_i18n::tr;
use futures_util::future::{Either, select};
use gtk::{gio, glib};
use std::{
    collections::{BTreeMap, BTreeSet},
    ffi::OsStr,
    path::{Path, PathBuf},
    pin::pin,
    time::Duration,
};

/// Reading the repository itself is quick. Its servers may not be.
const LOCAL: Duration = Duration::from_secs(10);
const LISTING: Duration = Duration::from_secs(30);
const FETCH: Duration = Duration::from_secs(60);

/// A branch on a server. Its name can look like a local one.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub struct RemoteBranch {
    pub remote: String,
    pub branch: String,
}

/// What a new worktree starts from.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Base {
    Local(String),
    Remote(RemoteBranch),
}

impl Base {
    pub fn name(&self) -> String {
        match self {
            Self::Local(branch) => branch.clone(),
            Self::Remote(RemoteBranch { remote, branch }) => format!("{remote}/{branch}"),
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Repository {
    /// The top folder of the current checkout.
    pub root: PathBuf,
    /// Empty when no branch is checked out.
    pub current: String,
    /// Other checkouts of the repository.
    pub worktrees: Vec<PathBuf>,
    /// The current branch first, then the others from the most recent on.
    pub branches: Vec<String>,
    pub remotes: Vec<String>,
    /// Branches of the servers as of the last fetch, and the refs that keep them.
    pub tracking: BTreeMap<RemoteBranch, String>,
}

impl Repository {
    /// The branch that a user means: a local one, `origin/main` or a full ref. Empty means the
    /// current branch. Two branches can share a short name, and this never guesses between them.
    pub fn base(&self, name: &str) -> Result<Base> {
        let name = if name.is_empty() { &self.current } else { name };
        let local = name.strip_prefix("refs/heads/").unwrap_or(name);
        let mut found: Vec<Base> = Vec::new();
        if self.branches.iter().any(|branch| branch == local) {
            found.push(Base::Local(local.into()));
        }
        found.extend(self.tracking.iter().filter_map(|(branch, tracking)| {
            let base = Base::Remote(branch.clone());
            (*tracking == name || base.name() == name).then_some(base)
        }));
        let base = found.pop().with_context(|| {
            let folder = short_path(&self.root.to_string_lossy());
            tr!("There is no such branch in {folder}. Name another one.", folder = folder)
        })?;
        ensure!(found.is_empty(), tr!("Several branches match {name}. Write the full Git ref.", name = name));
        Ok(base)
    }

    /// Fail unless a revision has the same subfolder that `folder` is in this checkout.
    pub async fn within(&self, folder: &Path, revision: &str) -> Result<PathBuf> {
        let relative = folder.strip_prefix(&self.root).unwrap_or(Path::new(""));
        if !relative.as_os_str().is_empty() {
            let object = format!("{revision}:{}", relative.display());
            let kind = git(&self.root, &["cat-file", "-t", &object], Some(LOCAL)).await;
            ensure!(
                kind.is_ok_and(|kind| kind.trim() == "tree"),
                tr!("Choose a branch that contains {folder}.", folder = relative.display())
            );
        }
        Ok(relative.into())
    }
}

/// Why there is no new worktree to open.
#[derive(Debug)]
pub enum Failure {
    /// Somebody removed the base branch.
    Missing(Base),
    /// The checkout exists, but a later step such as a hook failed.
    Saved(PathBuf, String),
    Other(String),
}

impl From<anyhow::Error> for Failure {
    fn from(error: anyhow::Error) -> Self {
        Self::Other(format!("{error:#}"))
    }
}

impl std::fmt::Display for Failure {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str(&match self {
            Self::Missing(base) => {
                tr!("{branch} was removed. Choose another base branch.", branch = base.name())
            }
            Self::Saved(folder, reason) => tr!(
                "The worktree is in {folder}, but its setup failed: {reason}",
                folder = short_path(&folder.to_string_lossy()),
                reason = reason
            ),
            Self::Other(reason) => reason.clone(),
        })
    }
}

async fn git(folder: &Path, arguments: &[&str], limit: Option<Duration>) -> Result<String> {
    let launcher =
        gio::SubprocessLauncher::new(gio::SubprocessFlags::STDOUT_PIPE | gio::SubprocessFlags::STDERR_PIPE);
    launcher.setenv("GIT_TERMINAL_PROMPT", "0", true);
    // The error text decides whether a folder is a repository.
    launcher.setenv("LC_ALL", "C.UTF-8", true);
    let mut command = vec![OsStr::new("git"), OsStr::new("-C"), folder.as_os_str()];
    command.extend(arguments.iter().map(OsStr::new));
    let process = launcher.spawn(&command).context("Cannot run git")?;
    // Git passes on the signal to its transport when it ends by itself.
    let guard = Guard(process.clone());
    let answer = pin!(process.communicate_future(None));
    let (output, errors) = match limit {
        None => answer.await?,
        Some(limit) => match select(answer, pin!(glib::timeout_future(limit))).await {
            Either::Left((answer, _)) => answer?,
            Either::Right(_) => bail!("timed out"),
        },
    };
    drop(guard);
    // Lists with NUL between their entries only survive as bytes.
    let text = |bytes: Option<glib::Bytes>| {
        bytes.map(|bytes| String::from_utf8_lossy(&bytes).into_owned()).unwrap_or_default()
    };
    if process.is_successful() {
        return Ok(text(output));
    }
    let errors = text(errors);
    let reason = errors.trim().trim_start_matches("fatal: ").trim_start_matches("error: ");
    bail!("{}", if reason.is_empty() { "Git failed" } else { reason })
}

/// Nobody waits for the answer any more, so stop asking.
struct Guard(gio::Subprocess);

impl Drop for Guard {
    fn drop(&mut self) {
        if !self.0.has_exited() {
            self.0.send_signal(15);
        }
    }
}

/// Advice for a failed request to a server. Git's own text can contain credentials.
fn explain(error: &anyhow::Error) -> String {
    let reason = error.to_string().to_lowercase();
    let mentions = |texts: &[&str]| texts.iter().any(|text| reason.contains(text));
    if mentions(&[
        "could not resolve",
        "failed to connect",
        "timed out",
        "connection refused",
        "network is unreachable",
    ]) {
        tr!("Check the network and the server.")
    } else if mentions(&[
        "authentication failed",
        "permission denied",
        "could not read username",
        "could not read password",
    ]) {
        tr!("Check your Git credentials or SSH access.")
    } else if reason.contains("cannot lock ref") {
        tr!("Check for another Git operation or a stale lock.")
    } else {
        tr!("Check its address and your access.")
    }
}

/// The checked out branch, or an empty name if there is none. Nothing for an ordinary folder.
pub async fn branch(folder: &Path) -> Result<Option<String>> {
    match git(folder, &["branch", "--show-current"], Some(LOCAL)).await {
        Ok(branch) => Ok(Some(branch.trim().to_owned())),
        Err(error) if error.to_string().contains("not a git repository") => Ok(None),
        Err(error) => Err(error),
    }
}

/// Fail if a worktree that atowm made is not on its own branch any more.
pub async fn verify(worktree: &Path, branch: &str) -> Result<()> {
    let command = ["rev-parse", "--show-toplevel", "--symbolic-full-name", "HEAD"];
    let found = git(worktree, &command, Some(LOCAL)).await?;
    ensure!(
        found == format!("{}\nrefs/heads/{branch}\n", worktree.display()),
        tr!("The saved worktree changed. Check its branch, then try again.")
    );
    Ok(())
}

/// Read a repository, or nothing for an ordinary folder.
pub async fn inspect(folder: &Path) -> Result<Option<Repository>> {
    let root = match git(folder, &["rev-parse", "--show-toplevel"], Some(LOCAL)).await {
        Ok(root) => PathBuf::from(root.trim_end_matches('\n')),
        Err(error) if error.to_string().contains("not a git repository") => return Ok(None),
        Err(error) => return Err(error),
    };
    let current = git(&root, &["branch", "--show-current"], Some(LOCAL)).await?.trim().to_owned();
    let list = git(&root, &["worktree", "list", "--porcelain", "-z"], Some(LOCAL)).await?;
    let worktrees = list.split("\0\0").filter_map(|record| {
        let mut fields = record.split('\0');
        let folder = PathBuf::from(fields.next()?.strip_prefix("worktree ")?);
        (!fields.any(|field| field == "bare") && folder != root && folder.is_dir()).then_some(folder)
    });
    let remotes: Vec<String> =
        git(&root, &["remote"], Some(LOCAL)).await?.lines().map(String::from).collect();
    let format = "--format=%(refname)%09%(symref)";
    let command = ["for-each-ref", "--sort=-committerdate", format, "refs/heads", "refs/remotes"];
    let refs = git(&root, &command, Some(LOCAL)).await?;
    // Leave out pointers such as origin/HEAD.
    let refs: Vec<&str> = refs.lines().filter_map(|line| line.strip_suffix('\t')).collect();
    let mut branches: Vec<String> =
        refs.iter().filter_map(|name| name.strip_prefix("refs/heads/")).map(String::from).collect();
    branches.sort_by_key(|branch| *branch != current);
    let tracked: Vec<&str> = refs.into_iter().filter(|name| !name.starts_with("refs/heads/")).collect();
    let tracking = if remotes.is_empty() || tracked.is_empty() {
        BTreeMap::new()
    } else {
        let pattern = r"^remote\..*\.fetch$";
        // It fails without a word if nothing matches.
        let rules = git(&root, &["config", "--null", "--get-regexp", pattern], Some(LOCAL)).await;
        track(&rules.unwrap_or_default(), &tracked)
    };
    Ok(Some(Repository { worktrees: worktrees.collect(), root, current, branches, remotes, tracking }))
}

/// The part of `name` that a pattern's single wildcard stands for.
fn wildcard<'a>(pattern: &str, name: &'a str) -> Option<&'a str> {
    match pattern.split_once('*') {
        Some((before, after)) => name.strip_prefix(before)?.strip_suffix(after),
        None => (pattern == name).then_some(""),
    }
}

/// Find the server's branch behind each tracking ref from the fetch rules. A ref that more than
/// one branch could update is left out. The server lists such branches by their own names.
fn track(config: &str, refs: &[&str]) -> BTreeMap<RemoteBranch, String> {
    let (mut rules, mut excluded) = (Vec::new(), Vec::new());
    for (key, value) in config.split('\0').filter_map(|record| record.split_once('\n')) {
        let remote = key.trim_start_matches("remote.").trim_end_matches(".fetch");
        if let Some(pattern) = value.strip_prefix('^') {
            excluded.push((remote, pattern));
        } else if let Some((source, target)) = value.trim_start_matches('+').split_once(':') {
            rules.push((remote, source, target));
        }
    }
    let mut found = BTreeMap::new();
    for name in refs {
        let heads: BTreeSet<(&str, String)> = rules
            .iter()
            .filter_map(|(remote, source, target)| {
                Some((*remote, source.replace('*', wildcard(target, name)?)))
            })
            .filter(|(remote, head)| {
                !excluded.iter().any(|(other, rule)| other == remote && wildcard(rule, head).is_some())
            })
            .collect();
        let mut heads = heads.into_iter();
        if let (Some((remote, head)), None) = (heads.next(), heads.next())
            && let Some(branch) = head.strip_prefix("refs/heads/")
        {
            let branch = RemoteBranch { remote: remote.into(), branch: branch.into() };
            found.insert(branch, (*name).to_owned());
        }
    }
    found
}

/// Ask a server for its branches, without changing the repository.
pub async fn list_remote(repository: &Path, remote: &str) -> Result<Vec<RemoteBranch>> {
    let list = git(repository, &["ls-remote", "--heads", "--", remote], Some(LISTING)).await;
    let list = list.map_err(|error| anyhow!("{remote}: {}", explain(&error)))?;
    let heads = list.lines().filter_map(|line| line.split_once('\t')?.1.strip_prefix("refs/heads/"));
    Ok(heads.map(|branch| RemoteBranch { remote: remote.into(), branch: branch.into() }).collect())
}

/// Fetch one branch, and return the commit that this fetch found.
async fn fetch(repository: &Repository, base: &RemoteBranch) -> Result<String, Failure> {
    let source = format!("refs/heads/{}", base.branch);
    // Not every clone keeps a ref for this branch. Never make one up under a real name.
    let tracking = repository.tracking.get(base).filter(|name| !name.is_empty());
    let own = format!("refs/atowm/fetch/{}", glib::uuid_string_random().replace('-', ""));
    let target = tracking.unwrap_or(&own);
    let rule = format!("+{source}:{target}");
    let command = [
        "fetch",
        "--porcelain",
        // Even a ref that is up to date gets a line this way.
        "--verbose",
        "--no-tags",
        "--no-prune",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--refmap=",
        "--",
        &base.remote,
        &rule,
    ];
    let output = git(&repository.root, &command, Some(FETCH)).await.map_err(|error| {
        if error.to_string().contains(&format!("couldn't find remote ref {source}")) {
            return Failure::Missing(Base::Remote(base.clone()));
        }
        Failure::Other(format!("{}/{}: {}", base.remote, base.branch, explain(&error)))
    })?;
    // Another fetch can move the ref at any time, so take the commit from this one's report.
    let commit = output.lines().find_map(|line| {
        // The first character is a flag, which is a space for an ordinary update.
        let mut fields = line.get(1..)?.split_whitespace();
        let (_, new, name) = (fields.next()?, fields.next()?, fields.next()?);
        (name == target).then(|| new.to_owned())
    });
    let commit = commit.with_context(|| tr!("Git did not report a commit. Try again."))?;
    if tracking.is_none() {
        git(&repository.root, &["update-ref", "-d", &own, &commit], Some(LOCAL)).await?;
    }
    Ok(commit)
}

/// Where a new worktree goes. Its name is also the name of its branch.
pub fn new_folder() -> PathBuf {
    let id = glib::uuid_string_random().replace('-', "");
    atowm_core::home().join(".atowm/worktrees").join(&id[..12])
}

pub fn own_branch(worktree: &Path) -> String {
    format!("atowm/{}", worktree.file_name().unwrap_or_default().to_string_lossy())
}

/// Create a branch from the latest commit of `base`, and check it out in its own folder. The
/// commit must have everything that `source`, a folder of the current checkout, needs.
pub async fn add_worktree(
    repository: &Repository,
    source: &Path,
    folder: &Path,
    branch: &str,
    base: &Base,
) -> Result<(), Failure> {
    let commit = match base {
        Base::Remote(base) => fetch(repository, base).await?,
        Base::Local(name) => {
            let name = format!("refs/heads/{name}");
            match git(&repository.root, &["show-ref", "--hash", "--verify", &name], Some(LOCAL)).await {
                Ok(commit) => commit.trim().to_owned(),
                Err(error) => {
                    let list = ["for-each-ref", "--count=1", &name];
                    let gone = git(&repository.root, &list, Some(LOCAL)).await?.is_empty();
                    return Err(if gone { Failure::Missing(base.clone()) } else { error.into() });
                }
            }
        }
    };
    repository.within(source, &commit).await?;
    let parent = folder.parent().context("Invalid worktree folder")?;
    std::fs::create_dir_all(parent).with_context(|| format!("Cannot create {}", parent.display()))?;
    let path = folder.to_str().context("Invalid worktree folder")?;
    // A checkout that has begun may already have its branch, so it can take as long as it needs.
    let command = ["worktree", "add", "--quiet", "--no-track", "-b", branch, "--", path, &commit];
    if let Err(error) = git(&repository.root, &command, None).await {
        // A hook can fail after Git finished the checkout. Only offer that one again.
        return Err(match git(folder, &["branch", "--show-current"], Some(LOCAL)).await {
            Ok(current) if current.trim() == branch => Failure::Saved(folder.into(), error.to_string()),
            _ => error.into(),
        });
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn never_guesses_between_branches_with_the_same_name() {
        let remote =
            |remote: &str, branch: &str| RemoteBranch { remote: remote.into(), branch: branch.into() };
        let repository = Repository {
            current: "main".into(),
            branches: vec!["main".into(), "origin/main".into()],
            tracking: BTreeMap::from([
                (remote("origin", "main"), "refs/remotes/origin/main".into()),
                (remote("origin", "next"), "refs/remotes/origin/next".into()),
            ]),
            ..Repository::default()
        };
        let base = |name| repository.base(name).ok();
        assert_eq!(base(""), Some(Base::Local("main".into())));
        assert_eq!(base("origin/next"), Some(Base::Remote(remote("origin", "next"))));
        assert_eq!(base("origin/main"), None);
        assert_eq!(base("refs/heads/origin/main"), Some(Base::Local("origin/main".into())));
        assert_eq!(base("refs/remotes/origin/main"), Some(Base::Remote(remote("origin", "main"))));
        assert_eq!(base("missing"), None);
    }

    #[test]
    fn finds_the_branch_behind_a_tracking_ref() {
        let config = "remote.origin.fetch\n+refs/heads/*:refs/remotes/origin/*\0\
                      remote.origin.fetch\n^refs/heads/wip/*\0\
                      remote.fork.fetch\n+refs/heads/main:refs/remotes/upstream\0\
                      remote.a.fetch\n+refs/heads/*:refs/remotes/shared/*\0\
                      remote.b.fetch\n+refs/heads/*:refs/remotes/shared/*\0";
        let names = ["origin/x/y", "origin/wip/z", "upstream", "shared/main", "unknown"];
        let refs = names.map(|name| format!("refs/remotes/{name}"));
        let found = track(config, &refs.each_ref().map(String::as_str));
        let names: Vec<_> = found.iter().map(|(it, name)| (&*it.remote, &*it.branch, &**name)).collect();
        assert_eq!(
            names,
            [("fork", "main", "refs/remotes/upstream"), ("origin", "x/y", "refs/remotes/origin/x/y")]
        );
    }
}
