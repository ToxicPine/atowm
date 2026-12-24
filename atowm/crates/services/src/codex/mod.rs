//! Codex: whether it can work, inline suggestions, and chats that wait for their terminal.

mod chat;
mod client;
mod complete;

use crate::{State, Work};
use atowm_core::settings::Settings;
use client::with_server;
use gio::prelude::*;
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    path::{Path, PathBuf},
    rc::Rc,
    time::{Duration, Instant},
};

pub use chat::{Chat, Skill, skills, title};
pub use client::{Problem, executable};
pub use complete::{Completion, Question, complete};

const PATIENCE: Duration = Duration::from_secs(25);
/// A keyring can take a new sign-in without changing a file.
const RETRY: Duration = Duration::from_secs(60);

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Access {
    #[default]
    Checking,
    /// The command signs in.
    SignedOut {
        command: String,
    },
    Failed(Problem),
    Ready,
}

type Home = Option<String>;

fn sign_in(home: &Home) -> Access {
    let home = home.as_ref().map(|home| format!("CODEX_HOME={} ", glib::shell_quote(home).to_string_lossy()));
    Access::SignedOut { command: format!("{}{} login", home.unwrap_or_default(), client::executable()) }
}

/// Whether Codex is signed in, for every configuration that atowm uses. The check never starts a
/// chat and never sees a draft.
pub struct Codex {
    pub access: State<Access>,
    homes: Vec<Home>,
    /// The folder of a configuration without one of its own.
    usual: PathBuf,
    changed: RefCell<HashMap<PathBuf, Instant>>,
    /// A server refused the saved account. It counts as signed out until the files change.
    rejected: RefCell<Option<Home>>,
    work: RefCell<Option<Work>>,
    busy: Cell<bool>,
    monitors: RefCell<Vec<gio::FileMonitor>>,
}

impl Codex {
    /// None if Take Action is off. `usual` is the folder that Codex uses by itself.
    pub fn follow(settings: &Settings, usual: &Path) -> Option<Rc<Self>> {
        if !settings.take_action.enable {
            return None;
        }
        let mut homes = vec![settings.take_action.codex_home.clone()];
        homes.extend(Some(settings.autocomplete.codex_home.clone()).filter(|home| *home != homes[0]));
        let this = Rc::new(Self {
            access: State::default(),
            homes,
            usual: usual.into(),
            changed: RefCell::default(),
            rejected: RefCell::default(),
            work: RefCell::default(),
            busy: Cell::default(),
            monitors: RefCell::default(),
        });
        for home in &this.homes {
            for name in ["auth.json", "config.toml"] {
                let file = gio::File::for_path(this.folder(home).join(name));
                let Ok(monitor) = file.monitor_file(gio::FileMonitorFlags::NONE, gio::Cancellable::NONE)
                else {
                    continue;
                };
                let (codex, home) = (Rc::downgrade(&this), home.clone());
                monitor.connect_changed(move |_, _, _, _| {
                    if let Some(codex) = codex.upgrade() {
                        codex.touched(&home);
                    }
                });
                this.monitors.borrow_mut().push(monitor);
            }
        }
        this.refresh();
        Some(this)
    }

    fn folder(&self, home: &Home) -> PathBuf {
        home.as_ref().map_or_else(|| self.usual.clone(), PathBuf::from)
    }

    fn touched(self: &Rc<Self>, home: &Home) {
        let folder = self.folder(home);
        self.rejected.borrow_mut().take_if(|rejected| self.folder(rejected) == folder);
        self.changed.borrow_mut().insert(folder, Instant::now());
        self.refresh();
    }

    /// Look again, even if no file changed.
    pub fn recheck(self: &Rc<Self>) {
        self.access.set(Access::Checking);
        self.rejected.take();
        let now = Instant::now();
        self.changed.borrow_mut().extend(self.homes.iter().map(|home| (self.folder(home), now)));
        self.refresh();
    }

    /// Check again. A newer check replaces one that is still running.
    fn refresh(self: &Rc<Self>) {
        self.watch(Duration::ZERO);
    }

    /// Look after a pause, and again until Codex is ready.
    fn watch(self: &Rc<Self>, mut pause: Duration) {
        self.busy.set(pause.is_zero());
        let this = Rc::downgrade(self);
        let work = Work::spawn(async move {
            loop {
                if !std::mem::replace(&mut pause, RETRY).is_zero() {
                    glib::timeout_future(RETRY).await;
                }
                let Some(homes) = this.upgrade().map(|this| {
                    this.busy.set(true);
                    this.homes.clone()
                }) else {
                    return;
                };
                let access = look(&homes).await;
                let Some(codex) = this.upgrade() else { return };
                let rejected = codex.rejected.borrow().as_ref().map(sign_in);
                codex.busy.set(false);
                // Only a changed file can bring back a rejected account, so looking again is no use.
                let settled = access == Access::Ready;
                codex.access.set(rejected.filter(|_| settled).unwrap_or(access));
                if settled {
                    return;
                }
            }
        });
        self.work.replace(Some(work));
    }

    /// Something that used Codex found out that it is signed out.
    pub fn signed_out(self: &Rc<Self>, home: &Option<String>, rejected: bool, started: Instant) {
        let stale = self.changed.borrow().get(&self.folder(home)).is_some_and(|changed| started < *changed);
        if rejected && stale {
            // That was the account before the current one.
            return self.refresh();
        }
        if rejected {
            *self.rejected.borrow_mut() = Some(home.clone());
        }
        self.access.set(sign_in(home));
        if stale || self.busy.get() {
            self.refresh();
        } else if !rejected {
            self.watch(RETRY);
        }
    }
}

async fn look(homes: &[Home]) -> Access {
    for home in homes {
        match check(atowm_core::home(), home).await {
            Ok(()) => {}
            Err(Problem::SignedOut { .. }) => return sign_in(home),
            Err(problem) => return Access::Failed(problem),
        }
    }
    Access::Ready
}

/// Fail unless Codex is signed in.
pub async fn check(folder: &Path, home: &Option<String>) -> Result<(), Problem> {
    with_server(folder, home.as_deref(), PATIENCE, async |server| server.require_access().await).await
}
