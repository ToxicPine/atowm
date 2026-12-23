//! Folders, worktrees and chats on this computer.

use super::{Host, Location, Place, Plan, Problem, Staged, Tree, draft};
use crate::git::{self, Base, Failure};
use atowm_core::{expand_path, home, short_path};
use atowm_i18n::tr;
use atowm_services::codex;
use gtk::gio;
use std::{
    collections::{BTreeMap, BTreeSet},
    io::ErrorKind,
    path::{Path, PathBuf},
};

#[derive(Debug, PartialEq, Eq)]
enum Lookup {
    Missing(PathBuf),
    Other(Problem),
}

fn short(path: &Path) -> String {
    short_path(&path.to_string_lossy())
}

impl From<Lookup> for Problem {
    fn from(lookup: Lookup) -> Self {
        match lookup {
            Lookup::Missing(path) => Self::Other(tr!("{folder} does not exist", folder = short(&path))),
            Lookup::Other(problem) => problem,
        }
    }
}

/// The real path of a folder that can be used.
fn directory(path: &Path) -> Result<PathBuf, Lookup> {
    let path = expand_path(&path.to_string_lossy());
    let refuse = |text| Err(Lookup::Other(Problem::Other(text)));
    match path.canonicalize() {
        Ok(found) if !found.is_dir() => refuse(tr!("{folder} is not a folder", folder = short(&path))),
        Ok(found) => match std::fs::read_dir(&found) {
            Err(error) if error.kind() == ErrorKind::PermissionDenied => {
                refuse(tr!("You may not open {folder}", folder = short(&path)))
            }
            _ => Ok(found),
        },
        Err(error) => match error.kind() {
            ErrorKind::NotFound => Err(Lookup::Missing(path)),
            ErrorKind::NotADirectory => refuse(tr!("{folder} is not a folder", folder = short(&path))),
            ErrorKind::PermissionDenied => refuse(tr!("You may not open {folder}", folder = short(&path))),
            _ => refuse(tr!("{folder} cannot be opened", folder = short(&path))),
        },
    }
}

/// Find the folder that a draft names. A bare name can be a saved project or a folder beside one.
fn locate(name: &str, current: &Path, projects: &[String]) -> Result<PathBuf, Lookup> {
    if name.is_empty() {
        return directory(current);
    }
    if name.chars().any(char::is_control) || name.contains("://") {
        return Err(Lookup::Other(Problem::Draft(tr!("Name a folder on this computer."))));
    }
    if name.starts_with(['/', '~']) {
        return directory(Path::new(name));
    }
    if name.contains('/') || name == "." || name == ".." {
        return directory(&current.join(name));
    }
    let wanted = name.to_lowercase();
    let named =
        |path: &Path| path.file_name().is_some_and(|it| it.to_string_lossy().to_lowercase() == wanted);
    let known: BTreeSet<PathBuf> = projects.iter().map(PathBuf::from).chain([current.to_owned()]).collect();
    let mut found: BTreeSet<PathBuf> = known.iter().filter(|path| named(path)).cloned().collect();
    if found.is_empty() {
        let home = home();
        let beside = known.iter().filter(|path| **path != home).filter_map(|path| path.parent());
        let parents: BTreeSet<&Path> = beside.chain([current, &home]).collect();
        for parent in parents {
            let children = std::fs::read_dir(parent).into_iter().flatten().flatten();
            found.extend(children.map(|child| child.path()).filter(|path| named(path)));
        }
    }
    // The same folder can have several names.
    let mut found: BTreeSet<PathBuf> =
        found.iter().filter(|path| path.is_dir()).filter_map(|path| path.canonicalize().ok()).collect();
    if found.len() > 1 {
        let text = tr!("Several folders are named {name}. Give the full path.", name = name);
        return Err(Lookup::Other(Problem::Draft(text)));
    }
    directory(&found.pop_first().unwrap_or_else(|| current.join(name)))
}

/// Slow disks must not hold up the desktop.
async fn blocking<T: Send + 'static>(work: impl FnOnce() -> T + Send + 'static) -> T {
    gio::spawn_blocking(work).await.expect("looking for folders cannot panic")
}

async fn describe(folder: PathBuf) -> Result<Place, Problem> {
    let detail = match git::branch(&folder).await? {
        None => tr!("Folder"),
        Some(branch) if branch.is_empty() => tr!("No branch is checked out"),
        Some(branch) => tr!("On branch {branch}", branch = branch),
    };
    Ok(Place { folder, detail })
}

pub(super) async fn place(folder: &Path) -> Result<Place, Problem> {
    let folder = folder.to_owned();
    describe(blocking(move || directory(&folder)).await?).await
}

pub(super) async fn resolve(
    location: &Location,
    current: &Path,
    previous: &Path,
    projects: &[String],
) -> Result<(Place, Option<Base>), Problem> {
    let (name, projects) = (location.folder.clone(), projects.to_vec());
    let (current, previous) = (current.to_owned(), previous.to_owned());
    let folder = blocking(move || match locate(&name, &current, &projects) {
        // Half a name is normal while someone types. Stay at the last good place.
        Err(Lookup::Missing(_)) if !name.is_empty() => directory(&previous).or_else(|_| directory(&current)),
        other => other,
    });
    let folder = folder.await?;
    if !location.fresh {
        return Ok((describe(folder).await?, None));
    }
    let Some(repository) = git::inspect(&folder).await? else {
        let folder = short(&folder);
        return Err(Problem::Draft(tr!("{folder} is not in a Git repository.", folder = folder)));
    };
    let base = repository.base(&location.base).map_err(|error| Problem::Draft(error.to_string()))?;
    // What a server's branch contains is only certain after the fetch.
    if let Base::Local(branch) = &base {
        let checked = repository.within(&folder, &format!("refs/heads/{branch}")).await;
        checked.map_err(|error| Problem::Draft(error.to_string()))?;
    }
    let detail = match &base {
        Base::Local(branch) => tr!("New worktree from {branch}", branch = branch),
        Base::Remote(_) => tr!("New worktree from the latest {branch}", branch = base.name()),
    };
    Ok((Place { folder, detail }, Some(base)))
}

impl Host {
    async fn worktree(&self, plan: &Plan, base: &Base) -> Result<Tree, Problem> {
        if let Some(tree) = self.tree(plan) {
            git::verify(&tree.path, &git::own_branch(&tree.path)).await?;
            return Ok(tree);
        }
        let folder = &plan.place.folder;
        // Never fetch or make a checkout for a request that cannot start.
        let home = &self.options().codex_home;
        codex::check(folder, home).await.map_err(|problem| Problem::codex(problem, home))?;
        let repository = git::inspect(folder).await?;
        let repository = repository.ok_or_else(changed)?;
        let path = git::new_folder();
        let tree = Tree {
            task_id: path.file_name().unwrap_or_default().to_string_lossy().into_owned(),
            subdir: folder.strip_prefix(&repository.root).unwrap_or(Path::new("")).into(),
            source_root: repository.root.clone(),
            path,
        };
        match git::add_worktree(&repository, folder, &tree.path, &git::own_branch(&tree.path), base).await {
            Ok(()) => {
                self.keep(plan, tree.clone());
                Ok(tree)
            }
            Err(failure) => {
                if matches!(failure, Failure::Saved(..)) {
                    self.keep(plan, tree);
                }
                Err(Problem::Other(failure.to_string()))
            }
        }
    }

    pub(super) async fn stage(
        &self,
        plan: &Plan,
        picked: &BTreeMap<String, PathBuf>,
    ) -> Result<Staged, Problem> {
        let mut picked = picked.clone();
        let tree = match &plan.base {
            Some(base) => {
                let tree = self.worktree(plan, base).await?;
                // The repository's own skills move with the checkout.
                for path in picked.values_mut() {
                    if let Ok(relative) = path.strip_prefix(&tree.source_root) {
                        *path = tree.path.join(relative);
                    }
                }
                Some(tree)
            }
            None if place(&plan.place.folder).await? != plan.place => return Err(changed()),
            None => None,
        };
        let folder = match &tree {
            Some(tree) => tree.folder(),
            None => plan.place.folder.clone(),
        };
        let mut names: Vec<String> = draft::skills(&plan.prompt).map(|(_, name)| name.to_owned()).collect();
        names.sort();
        names.dedup();
        let home = &self.options().codex_home;
        let staged = codex::stage(&folder, &plan.prompt, &names, &picked, home.as_deref()).await;
        match staged {
            Ok((thread, skills)) => Ok(Staged { folder, thread, skills }),
            Err(problem) => Err(remember(Problem::codex(problem, home), tree.as_ref())),
        }
    }
}

/// Tell the user about the worktree that the failed attempt leaves behind.
fn remember(problem: Problem, tree: Option<&Tree>) -> Problem {
    let Some(tree) = tree else { return problem };
    let text = tr!("The worktree is in {folder}.", folder = short(&tree.path));
    match problem {
        Problem::SignedOut { home, rejected, started, .. } => {
            Problem::SignedOut { home, rejected, started, saved: Some(text) }
        }
        Problem::Draft(reason) => Problem::Draft(reason),
        Problem::Other(reason) => Problem::Other(format!("{} {text}", super::sentence(&reason))),
    }
}

fn changed() -> Problem {
    Problem::Other(tr!("The folder has changed. Check it, then start again."))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_bare_name_must_match_exactly_one_folder() {
        let root = std::env::temp_dir().join(format!("atowm-locate-{}", std::process::id()));
        for name in ["one/App", "one/here", "two/app", "two/tool"] {
            std::fs::create_dir_all(root.join(name)).unwrap();
        }
        let root = root.canonicalize().unwrap();
        let current = root.join("one/here");
        let find = |name: &str, projects: &[&str]| {
            let projects: Vec<String> =
                projects.iter().map(|path| root.join(path).to_string_lossy().into_owned()).collect();
            locate(name, &current, &projects)
        };
        assert_eq!(find("app", &[]), Ok(root.join("one/App")));
        assert_eq!(find("App", &["two/app"]), Ok(root.join("two/app")));
        assert_eq!(find("tool", &["two/app"]), Ok(root.join("two/tool")));
        assert!(matches!(find("app", &["two/tool"]), Err(Lookup::Other(Problem::Draft(_)))));
        assert_eq!(find("../App", &[]), Ok(root.join("one/App")));
        assert!(matches!(find("nothing", &[]), Err(Lookup::Missing(_))));
        std::fs::remove_dir_all(root).unwrap();
    }
}
