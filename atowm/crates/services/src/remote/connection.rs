//! One SSH connection for each server that a visible workspace uses.
//!
//! It shows whether the server answers, even one without any other support for atowm. Requests to
//! the server share it, so they need no login of their own.

use super::{Kind, Problem, RemoteApp};
use crate::{State, Work, process};
use anyhow::{Context, Result};
use atowm_core::target::Target;
use futures_channel::mpsc;
use futures_util::{FutureExt, StreamExt, future::Either, pin_mut};
use gio::prelude::*;
use std::{
    cell::{Cell, RefCell},
    collections::{HashMap, HashSet},
    path::{Path, PathBuf},
    rc::{Rc, Weak},
    time::Duration,
};

const LOGIN: Duration = Duration::from_secs(10);
/// How long a server can be silent before it counts as unreachable.
const UNREACHABLE: Duration = Duration::from_secs(15);
const SLOWEST_RETRY: Duration = Duration::from_secs(15);
/// Keep a connection for a short visit to another workspace.
const IDLE: Duration = Duration::from_secs(30);
const MOST_ICONS: usize = 512;
const ICONS_PER_REQUEST: usize = 24;
const TERMINALS_PER_REQUEST: usize = 32;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Link {
    #[default]
    Connecting,
    Connected,
    Unreachable,
}

/// The applications that a server offers.
#[derive(Clone, Debug, Default, PartialEq)]
pub enum Menu {
    #[default]
    Checking,
    Failed(Problem),
    Ready(Vec<Rc<RemoteApp>>),
}

/// Applications and the revision that names this list, if the server supports that.
type Known = (Vec<Rc<RemoteApp>>, Option<String>);

/// Compressed pictures by key. Shared, because they can take a few megabytes.
#[derive(Clone, Debug, Default)]
pub struct Icons(Rc<HashMap<String, glib::Bytes>>);

impl PartialEq for Icons {
    fn eq(&self, other: &Self) -> bool {
        Rc::ptr_eq(&self.0, &other.0)
    }
}

impl Icons {
    pub fn get(&self, key: &str) -> Option<&glib::Bytes> {
        self.0.get(key)
    }
}

pub struct Connection {
    /// The server, without a folder.
    pub target: Target,
    /// The login name and the server's name.
    pub login: State<String>,
    pub link: State<Link>,
    pub menu: State<Menu>,
    pub icons: State<Icons>,
    control: RefCell<Option<String>>,
    /// The last good list. An unreachable server keeps it.
    known: RefCell<Option<Known>>,
    reading: RefCell<Option<Work>>,
    busy: Cell<bool>,
    /// Someone installed an application while the list was on its way.
    again: Cell<bool>,
    work: RefCell<Option<Work>>,
    /// Calls the server unreachable unless it answers in time.
    alarm: RefCell<Option<Work>>,
}

impl Connection {
    fn open(target: Target, login: State<String>, pending: Pending) -> Rc<Self> {
        let this = Rc::new(Self {
            target,
            login,
            link: State::default(),
            menu: State::default(),
            icons: State::default(),
            control: RefCell::default(),
            known: RefCell::default(),
            reading: RefCell::default(),
            busy: Cell::default(),
            again: Cell::default(),
            work: RefCell::default(),
            alarm: RefCell::default(),
        });
        this.set_alarm();
        this.work.replace(Some(Work::spawn(follow(Rc::downgrade(&this), pending))));
        this
    }

    fn set_alarm(self: &Rc<Self>) {
        let this = Rc::downgrade(self);
        self.alarm.replace(Some(Work::spawn(async move {
            glib::timeout_future(UNREACHABLE).await;
            if let Some(this) = this.upgrade()
                && this.link.get() == Link::Connecting
            {
                this.link.set(Link::Unreachable);
            }
        })));
    }

    /// The socket of the shared connection, while there is one.
    pub fn control(&self) -> Option<String> {
        self.control.borrow().clone()
    }

    fn connected(self: &Rc<Self>, control: String) {
        *self.control.borrow_mut() = Some(control);
        self.link.set(Link::Connected);
        self.menu.set(Menu::Checking);
        self.read_menu();
    }

    fn disconnected(self: &Rc<Self>, problem: Problem) {
        self.reading.take();
        self.busy.set(false);
        self.again.set(false);
        if self.control.take().is_some() {
            // Later failures belong to the same outage.
            self.link.set(Link::Connecting);
            self.set_alarm();
        }
        self.menu.set(Menu::Failed(problem));
    }

    /// Read the list again. Requests during a read cause one more read, not one each.
    pub fn refresh(self: &Rc<Self>) -> Result<()> {
        self.control.borrow().as_ref().context("SSH is not connected")?;
        if self.busy.get() {
            self.again.set(true);
        } else {
            self.read_menu();
        }
        Ok(())
    }

    fn read_menu(self: &Rc<Self>) {
        let Some(control) = self.control() else { return };
        self.busy.set(true);
        let this = Rc::downgrade(self);
        let work = Work::spawn(async move {
            loop {
                let Some(connection) = this.upgrade() else { return };
                connection.load(&control).await;
                if !connection.again.take() {
                    return connection.busy.set(false);
                }
            }
        });
        self.reading.replace(Some(work));
    }

    async fn load(&self, control: &str) {
        let revision = self.known.borrow().as_ref().and_then(|(_, revision)| revision.clone());
        match super::applications(&self.target, control, revision.as_deref()).await {
            Ok(Some((apps, revision))) => {
                *self.known.borrow_mut() = Some((apps.into_iter().map(Rc::new).collect(), revision));
            }
            Ok(None) => {}
            Err(problem) => {
                tracing::info!(server = %self.target.destination, %problem, "no remote applications");
                return self.menu.set(Menu::Failed(problem));
            }
        }
        let apps = self.known.borrow().as_ref().map(|(apps, _)| apps.clone()).unwrap_or_default();
        self.menu.set(Menu::Ready(apps.clone()));
        self.load_icons(control, &apps).await;
    }

    async fn load_icons(&self, control: &str, apps: &[Rc<RemoteApp>]) {
        let mut wanted = HashSet::new();
        let sources: Vec<(String, String)> = apps
            .iter()
            .filter(|app| !app.desktop.contains('\n'))
            .filter_map(|app| Some((app.icon.clone()?, app.desktop.clone())))
            .filter(|(key, _)| wanted.insert(key.clone()))
            .take(MOST_ICONS)
            .collect();
        let mut icons = (*self.icons.get().0).clone();
        icons.retain(|key, _| wanted.contains(key));
        let missing: Vec<_> = sources.into_iter().filter(|(key, _)| !icons.contains_key(key)).collect();
        for batch in missing.chunks(ICONS_PER_REQUEST) {
            // A batch that fails is read again next time. Later ones can still arrive.
            if let Ok(found) = super::icons(&self.target, control, batch).await {
                icons.extend(found);
                self.icons.set(Icons(Rc::new(icons.clone())));
            }
        }
    }
}

/// Terminals whose window closed while their server was out of reach. `atowm-ssh` leaves one
/// file for each.
struct Pending {
    folder: PathBuf,
    changes: mpsc::UnboundedReceiver<()>,
    _monitor: Option<gio::FileMonitor>,
}

impl Pending {
    fn new(folder: &Path, target: &Target) -> Self {
        let port = target.port.map_or_else(|| "None".into(), |port| port.to_string());
        let key = format!("{}\0{port}", target.destination);
        let name = glib::compute_checksum_for_data(glib::ChecksumType::Sha256, key.as_bytes())
            .expect("SHA-256 is always there");
        let folder = folder.join(name);
        glib::mkdir_with_parents(&folder, 0o700);
        let (changed, changes) = mpsc::unbounded();
        let monitor = gio::File::for_path(&folder)
            .monitor_directory(gio::FileMonitorFlags::NONE, gio::Cancellable::NONE)
            .ok();
        if let Some(monitor) = &monitor {
            monitor.connect_changed(move |_, _, _, event| {
                if event == gio::FileMonitorEvent::Created {
                    let _ = changed.unbounded_send(());
                }
            });
        }
        Self { folder, changes, _monitor: monitor }
    }

    fn names(&self) -> Vec<String> {
        let valid = |name: &String| {
            name.strip_prefix("atowm-").is_some_and(|id| {
                id.len() == 16 && id.bytes().all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
            })
        };
        let entries = std::fs::read_dir(&self.folder).into_iter().flatten().flatten();
        entries.filter_map(|entry| entry.file_name().into_string().ok()).filter(valid).collect()
    }

    async fn deliver(&self, target: &Target, control: &str) -> bool {
        for batch in self.names().chunks(TERMINALS_PER_REQUEST) {
            if !super::end_terminals(target, control, batch).await {
                return false;
            }
            for name in batch {
                let _ = std::fs::remove_file(self.folder.join(name));
            }
        }
        true
    }

    /// Deliver now and after every change. Never returns.
    async fn follow(&mut self, target: &Target, control: &str) {
        loop {
            if self.deliver(target, control).await {
                if self.changes.next().await.is_none() {
                    std::future::pending::<()>().await;
                }
            } else {
                glib::timeout_future(SLOWEST_RETRY).await;
            }
            while self.changes.try_recv().is_ok() {}
        }
    }
}

/// A private folder for one attempt's socket.
struct Folder(PathBuf);

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// Resolves once `path` exists. OpenSSH makes the socket only after a successful login.
async fn appears(path: &Path) -> Result<()> {
    let (changed, mut changes) = mpsc::unbounded();
    let folder = gio::File::for_path(path.parent().context("no folder")?);
    let monitor = folder.monitor_directory(gio::FileMonitorFlags::WATCH_MOVES, gio::Cancellable::NONE)?;
    monitor.connect_changed(move |_, _, _, _| {
        let _ = changed.unbounded_send(());
    });
    while !path.exists() {
        changes.next().await;
    }
    Ok(())
}

/// Connect, and keep the connection until it fails. Returns whether it worked, and what ended it.
async fn connect(
    connection: &Weak<Connection>,
    target: &Target,
    pending: &mut Pending,
) -> Result<(bool, Problem)> {
    let folder = Folder(
        glib::mkdtemp(glib::tmp_dir().join("atowm-ssh-XXXXXX")).context("Cannot make a folder for SSH")?,
    );
    let control = folder.0.join("master");
    let path = control.to_string_lossy().into_owned();
    let options = ["-M", "-N", "-oControlPersist=no", "-oForkAfterAuthentication=no"];
    let flags = gio::SubprocessFlags::STDOUT_SILENCE | gio::SubprocessFlags::STDERR_PIPE;
    let command = target.ssh(&options, Some(&path), None);
    let child = process::spawn(&process::launcher(flags), &command)?;
    let errors = child.0.stderr_pipe().context("no error output")?;
    let ended = async {
        let said = process::last_words(&errors).await;
        let _ = child.0.wait_future().await;
        Problem { kind: Kind::Connection, detail: said }
    }
    .fuse();
    pin_mut!(ended);
    {
        let login = glib::future_with_timeout(LOGIN, appears(&control));
        pin_mut!(login);
        match futures_util::future::select(&mut ended, login).await {
            Either::Left((problem, _)) => return Ok((false, problem)),
            Either::Right((Ok(result), _)) => result?,
            Either::Right((Err(_), _)) => {
                return Ok((false, Problem { kind: Kind::TimedOut, detail: String::new() }));
            }
        }
    }
    if let Some(connection) = connection.upgrade() {
        connection.connected(path.clone());
    }
    let deliver = pending.follow(target, &path);
    pin_mut!(deliver);
    match futures_util::future::select(ended, deliver).await {
        Either::Left((problem, _)) => Ok((true, problem)),
        Either::Right(_) => unreachable!("it never returns"),
    }
}

async fn follow(connection: Weak<Connection>, mut pending: Pending) {
    let Some(target) = connection.upgrade().map(|connection| connection.target.clone()) else { return };
    let mut delay = Duration::from_secs(1);
    loop {
        let result = connect(&connection, &target, &mut pending).await;
        let (worked, problem) = result.unwrap_or_else(|error| {
            (false, Problem { kind: Kind::Connection, detail: format!("{error:#}") })
        });
        let Some(current) = connection.upgrade() else { return };
        current.disconnected(problem);
        drop(current);
        if worked {
            delay = Duration::from_secs(1);
        }
        glib::timeout_future(delay).await;
        delay = SLOWEST_RETRY.min(delay * 2);
    }
}

/// The connections of the whole session.
pub struct Connections {
    /// Has a folder for each server, with the terminals to end there.
    pending: PathBuf,
    open: RefCell<HashMap<Target, Rc<Connection>>>,
    idle: RefCell<HashMap<Target, Work>>,
    names: RefCell<HashMap<Target, State<String>>>,
}

impl Connections {
    /// `runtime` is where `atowm-ssh` leaves the terminals that it could not end.
    pub fn new(runtime: &Path) -> Self {
        Self {
            pending: runtime.join("atowm-zmx"),
            open: RefCell::default(),
            idle: RefCell::default(),
            names: RefCell::default(),
        }
    }

    /// The name to show for a server. OpenSSH's configuration can supply the user.
    pub fn login(&self, target: &Target) -> State<String> {
        let endpoint = target.endpoint();
        if let Some(name) = self.names.borrow().get(&endpoint) {
            return name.clone();
        }
        let name = State::new(endpoint.destination.clone());
        self.names.borrow_mut().insert(endpoint.clone(), name.clone());
        if !endpoint.destination.contains('@') {
            let name = name.clone();
            glib::spawn_future_local(async move {
                name.set(format!("{}@{}", user(&endpoint).await, endpoint.destination));
            });
        }
        name
    }

    pub fn get(&self, target: &Target) -> Option<Rc<Connection>> {
        self.open.borrow().get(&target.endpoint()).cloned()
    }

    pub fn refresh(&self, target: &Target) -> Result<()> {
        self.get(target).context("SSH is not connected")?.refresh()
    }

    /// Connect to the servers in use, and leave the others after a while.
    pub fn sync<'a>(self: &Rc<Self>, targets: impl Iterator<Item = &'a Target>) {
        let active: HashSet<Target> = targets.map(Target::endpoint).collect();
        for target in &active {
            self.idle.borrow_mut().remove(target);
            if !self.open.borrow().contains_key(target) {
                let connection =
                    Connection::open(target.clone(), self.login(target), Pending::new(&self.pending, target));
                self.open.borrow_mut().insert(target.clone(), connection);
            }
        }
        let unused: Vec<Target> = {
            let idle = self.idle.borrow();
            let open = self.open.borrow();
            open.keys().filter(|it| !active.contains(it) && !idle.contains_key(it)).cloned().collect()
        };
        for target in unused {
            let (this, server) = (Rc::downgrade(self), target.clone());
            let work = Work::spawn(async move {
                glib::timeout_future(IDLE).await;
                if let Some(this) = this.upgrade() {
                    this.open.borrow_mut().remove(&server);
                    this.idle.borrow_mut().remove(&server);
                }
            });
            self.idle.borrow_mut().insert(target, work);
        }
    }
}

async fn user(target: &Target) -> String {
    let output = process::run(&target.ssh(&["-G"], None, None), &[], "", Some(LOGIN)).await;
    let found = output
        .ok()
        .and_then(|output| output.text.lines().find_map(|line| line.strip_prefix("user ")).map(String::from));
    found.unwrap_or_else(|| glib::user_name().to_string_lossy().into_owned())
}
