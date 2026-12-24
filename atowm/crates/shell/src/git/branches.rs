//! The branch of each linked worktree in the catalogue, from its HEAD file.

use gtk::{gio, prelude::*};
use std::{
    cell::RefCell,
    collections::HashMap,
    path::{Path, PathBuf},
    rc::Rc,
};

struct Watch {
    branch: Rc<RefCell<Option<String>>>,
    _monitor: Option<gio::FileMonitor>,
}

/// Follows HEAD for as long as a workspace uses the folder.
pub struct Branches {
    watches: HashMap<PathBuf, Watch>,
    changed: Rc<dyn Fn()>,
}

/// The HEAD of the linked worktree around a folder. Its `.git` is a file that names its Git folder.
/// So is a submodule's, but only a worktree shares the rest of its repository.
fn head(folder: &Path) -> Option<PathBuf> {
    let root = folder.ancestors().find(|folder| folder.join(".git").exists())?;
    let link = std::fs::read_to_string(root.join(".git")).ok()?;
    let own = root.join(link.trim().strip_prefix("gitdir: ")?);
    own.join("commondir").exists().then(|| own.join("HEAD"))
}

fn read(head: &Path) -> Option<String> {
    let text = std::fs::read_to_string(head).ok()?;
    let text = text.trim();
    match text.strip_prefix("ref: refs/heads/") {
        Some(branch) => Some(branch.to_owned()),
        None => Some(text.chars().take(8).collect()),
    }
    .filter(|branch| !branch.is_empty())
}

impl Branches {
    pub fn new(changed: impl Fn() + 'static) -> Self {
        Self { watches: HashMap::new(), changed: Rc::new(changed) }
    }

    pub fn sync<'a>(&mut self, folders: impl Iterator<Item = &'a Path>) {
        let mut old = std::mem::take(&mut self.watches);
        for folder in folders {
            if self.watches.contains_key(folder) {
                continue;
            }
            let watch = old.remove(folder).unwrap_or_else(|| self.watch(folder));
            self.watches.insert(folder.to_owned(), watch);
        }
    }

    fn watch(&self, folder: &Path) -> Watch {
        let Some(head) = head(folder) else {
            return Watch { branch: Rc::default(), _monitor: None };
        };
        let branch = Rc::new(RefCell::new(read(&head)));
        let file = gio::File::for_path(&head);
        let monitor = file.monitor_file(gio::FileMonitorFlags::NONE, gio::Cancellable::NONE).ok();
        if let Some(monitor) = &monitor {
            let (branch, changed) = (Rc::clone(&branch), Rc::clone(&self.changed));
            monitor.connect_changed(move |_, _, _, _| {
                let next = read(&head);
                if *branch.borrow() != next {
                    *branch.borrow_mut() = next;
                    changed();
                }
            });
        }
        Watch { branch, _monitor: monitor }
    }

    pub fn get(&self, folder: &str) -> Option<String> {
        self.watches.get(Path::new(folder))?.branch.borrow().clone()
    }
}
