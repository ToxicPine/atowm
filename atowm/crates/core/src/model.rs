//! Persistent workspaces and saved launches.
//!
//! The catalogue is `tasks.json` in the user's state folder.

use crate::{home, random_hex, short_path, target::Target};
use anyhow::{Context, Result, bail, ensure};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    fs,
    io::Write,
    path::{Path, PathBuf},
    rc::Rc,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

pub const TERMINAL: &str = "kitty";
const PREFIX: &str = "atowm-";

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Section {
    Pinned,
    Active,
    Working,
    Snoozed,
}

impl Section {
    pub const ALL: [Self; 4] = [Self::Pinned, Self::Active, Self::Working, Self::Snoozed];

    /// Docked sections stay at the bottom of the sidebar, with a limited height.
    pub fn docked(self) -> bool {
        matches!(self, Self::Working | Self::Snoozed)
    }

    /// The name controllers receive after a report.
    pub fn name(self) -> &'static str {
        match self {
            Self::Pinned => "Pinned",
            Self::Active => "Active",
            Self::Working => "Working",
            Self::Snoozed => "Snoozed",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Outcome {
    Complete,
    Stopped,
    Failed,
}

/// A running timer belongs to the live session. Only outcomes reach the disk.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Run {
    Idle,
    Working { since: Instant, started_at: u64 },
    Ended(Outcome),
}

/// What the status glyph shows. Attention outranks the run.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Status {
    Attention,
    Running,
    Complete,
    Stopped,
    Failed,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Action {
    Title(String),
    Working,
    Idle,
    End(Outcome),
    Attention(String),
    Acknowledge,
    Pin,
    Snooze,
    Wake,
    /// Focus reached the workspace.
    Activate,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Task {
    pub id: String,
    pub title: String,
    pub project: String,
    pub cwd: String,
    pub command: Vec<String>,
    pub snoozed: bool,
    pub pinned: bool,
    pub attention: String,
    pub run: Run,
}

fn clip(text: &str, limit: usize) -> String {
    text.trim().chars().take(limit).collect()
}

/// Keep unnamed workspaces distinguishable under the same project.
pub fn free_title<'a>(base: &str, used: impl Iterator<Item = &'a str> + Clone) -> String {
    let mut title = base.to_owned();
    let mut number = 2;
    while used.clone().any(|other| other.eq_ignore_ascii_case(&title)) {
        title = format!("{base} {number}");
        number += 1;
    }
    title
}

/// A terminal in a project. On a server it can run a command there instead of a login shell.
/// Kitty owns a local SSH session, even if the remote host also has Kitty.
pub fn terminal_command(project: &str, command: &[String]) -> Vec<String> {
    if !project.starts_with("ssh://") {
        return vec![TERMINAL.into()];
    }
    let mut out =
        [TERMINAL, "-o", "close_on_child_death=yes", "atowm-ssh", project].map(String::from).to_vec();
    if !command.is_empty() {
        out.push("--".into());
        out.extend_from_slice(command);
    }
    out
}

impl Task {
    pub fn new(title: String, project: String, cwd: String) -> Result<Self> {
        Ok(Self {
            id: random_hex(6)?,
            command: terminal_command(&project, &[]),
            title,
            project,
            cwd,
            snoozed: false,
            pinned: false,
            attention: String::new(),
            run: Run::Idle,
        })
    }

    /// The compositor's name for this workspace. Both sessions use the same one.
    pub fn workspace(&self) -> String {
        format!("{PREFIX}{}", self.id)
    }

    pub fn remote(&self) -> Option<Target> {
        Target::parse(&self.project).ok()
    }

    pub fn is_home(&self) -> bool {
        self.project.is_empty() && Path::new(&self.cwd) == home()
    }

    /// The line above the title.
    pub fn project_name(&self) -> String {
        Self::project_name_of(&self.project)
    }

    pub fn project_name_of(project: &str) -> String {
        if project.is_empty() {
            return "~".into();
        }
        if let Ok(remote) = Target::parse(project) {
            return if remote.path.is_empty() { "~".into() } else { remote.path };
        }
        Path::new(project).file_name().map_or_else(|| "/".into(), |name| name.to_string_lossy().into_owned())
    }

    pub fn section(&self) -> Section {
        if self.snoozed {
            Section::Snoozed
        } else if self.pinned {
            Section::Pinned
        } else if matches!(self.run, Run::Working { .. }) && self.attention.is_empty() {
            Section::Working
        } else {
            Section::Active
        }
    }

    pub fn status(&self) -> Option<Status> {
        if !self.attention.is_empty() {
            return Some(Status::Attention);
        }
        match self.run {
            Run::Idle => None,
            Run::Working { .. } => Some(Status::Running),
            Run::Ended(Outcome::Complete) => Some(Status::Complete),
            Run::Ended(Outcome::Stopped) => Some(Status::Stopped),
            Run::Ended(Outcome::Failed) => Some(Status::Failed),
        }
    }

    /// How long the task has been running, and how long until that text changes.
    pub fn elapsed(&self, now: Instant) -> Option<(Elapsed, Duration)> {
        let Run::Working { since, .. } = self.run else {
            return None;
        };
        Some(Elapsed::of(now.saturating_duration_since(since)))
    }

    pub fn apply(&mut self, action: Action) -> Result<()> {
        match action {
            Action::Title(title) => {
                let title = clip(&title, 160);
                ensure!(!title.is_empty(), "A task needs a title");
                self.title = title;
            }
            Action::Working => {
                if !matches!(self.run, Run::Working { .. }) {
                    self.run = Run::Working { since: Instant::now(), started_at: unix_time() as u64 };
                }
            }
            Action::Idle => self.run = Run::Idle,
            Action::End(outcome) => self.run = Run::Ended(outcome),
            Action::Attention(message) => {
                self.attention = match clip(&message, 240) {
                    text if text.is_empty() => "Needs attention".into(),
                    text => text,
                };
                self.snoozed = false;
            }
            Action::Acknowledge => self.attention.clear(),
            Action::Pin => self.pinned = !self.pinned,
            Action::Snooze => self.snoozed = true,
            Action::Wake => self.snoozed = false,
            Action::Activate => {
                self.snoozed = false;
                self.attention.clear();
            }
        }
        Ok(())
    }

    /// The reply to `atowmctl`'s status request.
    pub fn snapshot(&self) -> serde_json::Value {
        let state = match self.run {
            Run::Idle => serde_json::json!({"kind": "idle"}),
            Run::Working { started_at, .. } => {
                serde_json::json!({"kind": "working", "started_at": started_at})
            }
            Run::Ended(outcome) => serde_json::json!({"kind": outcome_name(outcome)}),
        };
        let mut reply = serde_json::json!({
            "title": self.title, "pinned": self.pinned, "snoozed": self.snoozed, "state": state,
        });
        if !self.attention.is_empty() {
            reply["attention"] = self.attention.clone().into();
        }
        reply
    }
}

fn outcome_name(outcome: Outcome) -> &'static str {
    match outcome {
        Outcome::Complete => "complete",
        Outcome::Stopped => "stopped",
        Outcome::Failed => "failed",
    }
}

fn unix_time() -> f64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0.0, |time| time.as_secs_f64())
}

/// Elapsed time in the units the sidebar shows. The shell supplies translated unit names.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Elapsed {
    Seconds(u64),
    Minutes(u64),
    Hours(u64, u64),
}

impl Elapsed {
    fn of(time: Duration) -> (Self, Duration) {
        let seconds = time.as_secs();
        if seconds < 60 {
            return (Self::Seconds(seconds), Duration::from_secs(seconds + 1) - time);
        }
        let minutes = seconds / 60;
        let next = Duration::from_secs((minutes + 1) * 60) - time;
        let text =
            if minutes < 60 { Self::Minutes(minutes) } else { Self::Hours(minutes / 60, minutes % 60) };
        (text, next)
    }
}

/// One saved launch, independent of the workspace it came from.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Launch {
    pub origin: String,
    pub title: String,
    pub project: String,
    pub cwd: String,
    pub command: Vec<String>,
    pub saved: f64,
    pub branch: String,
}

impl Launch {
    pub fn from_task(task: &Task) -> Self {
        Self {
            origin: task.id.clone(),
            title: task.title.clone(),
            project: task.project.clone(),
            cwd: task.cwd.clone(),
            command: task.command.clone(),
            saved: unix_time(),
            branch: String::new(),
        }
    }

    pub fn recreate(&self) -> Result<Task> {
        if self.project.starts_with("ssh://") {
            Target::parse(&self.project)?;
        }
        Ok(Task {
            command: self.command.clone(),
            ..Task::new(self.title.clone(), self.project.clone(), self.cwd.clone())?
        })
    }

    /// Lowercase text that a search has to match.
    pub fn haystack(&self) -> String {
        format!("{} {} {} {}", self.title, self.branch, short_path(&self.cwd), short_path(&self.project))
            .to_lowercase()
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct SavedTask {
    id: String,
    title: String,
    project: String,
    cwd: String,
    command: Vec<String>,
    status: String,
    pinned: bool,
    attention: String,
    outcome: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Saved {
    projects: Vec<String>,
    history: Vec<Launch>,
    appearance: BTreeMap<String, bool>,
    tasks: Vec<SavedTask>,
}

impl From<&Task> for SavedTask {
    fn from(task: &Task) -> Self {
        Self {
            id: task.id.clone(),
            title: task.title.clone(),
            project: task.project.clone(),
            cwd: task.cwd.clone(),
            command: task.command.clone(),
            status: if task.snoozed { "snoozed" } else { "active" }.into(),
            pinned: task.pinned,
            attention: task.attention.clone(),
            outcome: match task.run {
                Run::Ended(outcome) => outcome_name(outcome).into(),
                _ => String::new(),
            },
        }
    }
}

impl TryFrom<SavedTask> for Task {
    type Error = anyhow::Error;

    fn try_from(saved: SavedTask) -> Result<Self> {
        // The ID becomes part of compositor commands.
        ensure!(
            saved.id.len() == 12 && saved.id.bytes().all(|b| b.is_ascii_hexdigit()),
            "Invalid workspace ID: {:?}",
            saved.id
        );
        Ok(Self {
            run: match saved.outcome.as_str() {
                "" | "idle" => Run::Idle,
                "complete" => Run::Ended(Outcome::Complete),
                "stopped" => Run::Ended(Outcome::Stopped),
                "failed" => Run::Ended(Outcome::Failed),
                other => bail!("Unknown outcome: {other}"),
            },
            snoozed: match saved.status.as_str() {
                "active" => false,
                "snoozed" => true,
                other => bail!("Unknown status: {other}"),
            },
            id: saved.id,
            title: saved.title,
            project: saved.project,
            cwd: saved.cwd,
            command: saved.command,
            pinned: saved.pinned,
            attention: saved.attention,
        })
    }
}

/// What the catalogue keeps for the user to open again.
#[derive(Clone, Debug)]
pub struct Limits {
    pub history: usize,
    pub projects: usize,
    /// The SSH hosts whose folders count as projects. Another host is used once.
    pub hosts: Vec<Target>,
}

impl Limits {
    pub fn is_project(&self, project: &str) -> bool {
        Target::parse(project).map_or(!project.is_empty(), |target| self.hosts.contains(&target.endpoint()))
    }
}

/// What the user can open again, starting with the newest.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Remembered {
    pub projects: Vec<String>,
    pub history: Vec<Launch>,
}

#[derive(Clone, Debug, Default)]
struct Contents {
    /// Most changes leave it alone, so they share it.
    remembered: Rc<Remembered>,
    appearance: BTreeMap<String, bool>,
    tasks: Vec<Task>,
}

#[derive(Debug)]
pub struct Catalogue {
    file: PathBuf,
    limits: Limits,
    now: Contents,
}

impl Catalogue {
    /// Refuse a file this version did not write. Saving over it would lose workspaces.
    pub fn open(directory: &Path, limits: Limits) -> Result<Self> {
        let file = directory.join("tasks.json");
        let now = match fs::read(&file) {
            Ok(bytes) => Self::restore(&bytes)
                .with_context(|| format!("Cannot read workspaces from {}", file.display()))?,
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => Contents::default(),
            Err(error) => return Err(error).with_context(|| format!("Cannot open {}", file.display())),
        };
        Ok(Self { file, limits, now })
    }

    fn restore(bytes: &[u8]) -> Result<Contents> {
        let saved: Saved = serde_json::from_slice(bytes)?;
        Ok(Contents {
            remembered: Rc::new(Remembered { projects: saved.projects, history: saved.history }),
            appearance: saved.appearance,
            tasks: saved.tasks.into_iter().map(Task::try_from).collect::<Result<_>>()?,
        })
    }

    pub fn tasks(&self) -> &[Task] {
        &self.now.tasks
    }

    pub fn task(&self, id: &str) -> Option<&Task> {
        self.now.tasks.iter().find(|task| task.id == id)
    }

    pub fn by_workspace(&self, name: &str) -> Option<&Task> {
        self.task(name.strip_prefix(PREFIX)?)
    }

    pub fn projects(&self) -> &[String] {
        &self.now.remembered.projects
    }

    pub fn remembered(&self) -> &Rc<Remembered> {
        &self.now.remembered
    }

    /// Workspaces in the order the sidebar and the number shortcuts use.
    pub fn ordered(&self) -> Vec<&Task> {
        let mut tasks: Vec<_> = self.now.tasks.iter().collect();
        tasks.sort_by_key(|task| task.section());
        tasks
    }

    pub fn preference(&self, name: &str, default: bool) -> bool {
        self.now.appearance.get(name).copied().unwrap_or(default)
    }

    pub fn set_preference(&mut self, name: &str, value: bool) -> Result<()> {
        self.commit(|now| {
            now.appearance.insert(name.into(), value);
            Ok(())
        })
    }

    pub fn default_title(&self, project: &str, base: &str) -> String {
        let tasks = self.now.tasks.iter().filter(|task| task.project == project);
        free_title(base, tasks.map(|task| task.title.as_str()))
    }

    pub fn new_home(&self, name: &str) -> Result<Task> {
        Task::new(self.default_title("", name), String::new(), home().to_string_lossy().into_owned())
    }

    pub fn add(&mut self, task: Task) -> Result<()> {
        let project = task.project.clone();
        self.add_from(task, project, None)
    }

    /// Add a workspace that is in another checkout than the project to remember, perhaps together
    /// with its entry in the history.
    pub fn add_from(&mut self, task: Task, project: String, entry: Option<Launch>) -> Result<()> {
        let keep = self.limits.is_project(&project);
        self.commit(|now| {
            let remembered = Rc::make_mut(&mut now.remembered);
            remembered.history.splice(0..0, entry);
            if keep {
                remembered.projects.retain(|path| *path != project);
                remembered.projects.insert(0, project);
            }
            now.tasks.insert(0, task);
            Ok(())
        })
    }

    /// The workspace already exists on screen. Keep it usable even if it cannot be saved.
    pub fn adopt(&mut self, task: Task) -> Result<()> {
        let saved = self.commit(|now| {
            now.tasks.insert(0, task.clone());
            Ok(())
        });
        if saved.is_err() {
            self.now.tasks.insert(0, task);
        }
        saved
    }

    /// Returns whether anything changed.
    pub fn update(&mut self, id: &str, action: Action) -> Result<bool> {
        let Some(index) = self.now.tasks.iter().position(|task| task.id == id) else {
            bail!("This workspace has closed");
        };
        let mut task = self.now.tasks[index].clone();
        task.apply(action)?;
        if task == self.now.tasks[index] {
            return Ok(false);
        }
        self.commit(|now| {
            now.tasks[index] = task;
            Ok(())
        })?;
        Ok(true)
    }

    pub fn remember(&mut self, entry: Launch) -> Result<()> {
        self.commit(|now| {
            let history = &mut Rc::make_mut(&mut now.remembered).history;
            history.retain(|old| old.origin != entry.origin);
            history.insert(0, entry);
            Ok(())
        })
    }

    pub fn forget_launch(&mut self, origin: &str) -> Result<()> {
        self.commit(|now| {
            Rc::make_mut(&mut now.remembered).history.retain(|entry| entry.origin != origin);
            Ok(())
        })
    }

    pub fn forget_project(&mut self, project: &str) -> Result<()> {
        self.commit(|now| {
            Rc::make_mut(&mut now.remembered).projects.retain(|path| path != project);
            Ok(())
        })
    }

    pub fn close(&mut self, id: &str) -> Result<()> {
        self.commit(|now| {
            ensure!(now.tasks.len() > 1, "Create another workspace first");
            now.tasks.retain(|task| task.id != id);
            Ok(())
        })
    }

    /// Apply a change only once it is on disk, so memory and the file never disagree.
    fn commit(&mut self, change: impl FnOnce(&mut Contents) -> Result<()>) -> Result<()> {
        let mut next = self.now.clone();
        change(&mut next)?;
        let Limits { history, projects, .. } = self.limits;
        if next.remembered.history.len() > history || next.remembered.projects.len() > projects {
            let remembered = Rc::make_mut(&mut next.remembered);
            remembered.history.truncate(history);
            remembered.projects.truncate(projects);
        }
        self.save(&next)?;
        self.now = next;
        Ok(())
    }

    fn save(&self, contents: &Contents) -> Result<()> {
        let data = serde_json::to_vec(&Saved {
            projects: contents.remembered.projects.clone(),
            history: contents.remembered.history.clone(),
            appearance: contents.appearance.clone(),
            tasks: contents.tasks.iter().map(SavedTask::from).collect(),
        })?;
        // A started timer is not saved, so most reports change nothing on disk.
        if fs::read(&self.file).is_ok_and(|old| old == data) {
            return Ok(());
        }
        let directory = self.file.parent().context("The state file has no folder")?;
        create_private(directory)?;
        let pending = directory.join(format!(".tasks.{}", std::process::id()));
        let result = (|| {
            let mut file = private_file(&pending)?;
            file.write_all(&data)?;
            file.sync_all()?;
            fs::rename(&pending, &self.file)
        })();
        if result.is_err() {
            let _ = fs::remove_file(&pending);
        }
        result.with_context(|| format!("Cannot write {}", self.file.display()))
    }
}

fn create_private(directory: &Path) -> std::io::Result<()> {
    use std::os::unix::fs::DirBuilderExt;
    fs::DirBuilder::new().recursive(true).mode(0o700).create(directory)
}

fn private_file(path: &Path) -> std::io::Result<fs::File> {
    use std::os::unix::fs::OpenOptionsExt;
    fs::OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Folder(PathBuf);

    impl Folder {
        fn new() -> Self {
            crate::set_home("/home/test".into());
            let path = std::env::temp_dir().join(format!("atowm-test-{}", random_hex(6).unwrap()));
            fs::create_dir(&path).unwrap();
            Self(path)
        }
    }

    fn limits(history: usize, projects: usize) -> Limits {
        Limits { history, projects, hosts: vec![Target::parse("ssh://dev").unwrap()] }
    }

    fn open(folder: &Folder) -> Result<Catalogue> {
        Catalogue::open(&folder.0, limits(2, 3))
    }

    fn task(project: &str) -> Task {
        Task::new("Build".into(), project.into(), "/".into()).unwrap()
    }

    impl Drop for Folder {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    // Every version since the first has written this.
    const SAVED: &str = r#"{"projects":["/src/atowm"],"history":[{"origin":"0123456789ab","title":"Docs","project":"/src/atowm","cwd":"/src/atowm","command":["kitty"],"saved":1766448000.5,"branch":"main"}],"appearance":{"collapsed":false},"tasks":[{"id":"0123456789ab","title":"Docs","project":"/src/atowm","cwd":"/src/atowm","command":["kitty"],"status":"snoozed","pinned":true,"attention":"","outcome":"complete"}]}"#;

    #[test]
    fn round_trips_an_existing_catalogue() {
        let folder = Folder::new();
        fs::write(folder.0.join("tasks.json"), SAVED).unwrap();
        let mut catalogue = open(&folder).unwrap();
        let task = &catalogue.tasks()[0];
        assert_eq!(task.section(), Section::Snoozed);
        assert_eq!(task.status(), Some(Status::Complete));
        assert!(catalogue.by_workspace("atowm-0123456789ab").is_some());
        catalogue.set_preference("collapsed", false).unwrap();
        assert_eq!(fs::read_to_string(folder.0.join("tasks.json")).unwrap(), SAVED);
    }

    #[test]
    fn refuses_unknown_data_instead_of_overwriting_it() {
        let folder = Folder::new();
        for bad in [
            SAVED.replace("complete", "exploded"),
            SAVED.replace("\"projects\"", "\"extra\":1,\"projects\""),
            SAVED.replace("\"id\":\"0123456789ab\"", "\"id\":\"0123456789a;\""),
        ] {
            fs::write(folder.0.join("tasks.json"), &bad).unwrap();
            assert!(open(&folder).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_failed_save_leaves_memory_unchanged() {
        let folder = Folder::new();
        let mut catalogue = open(&folder).unwrap();
        catalogue.add(catalogue.new_home("Home").unwrap()).unwrap();
        let id = catalogue.tasks()[0].id.clone();
        // Block the pending file with a directory.
        fs::create_dir(folder.0.join(format!(".tasks.{}", std::process::id()))).unwrap();
        assert!(catalogue.update(&id, Action::Pin).is_err());
        assert!(!catalogue.tasks()[0].pinned);
        // Starting a timer needs no write.
        assert!(catalogue.update(&id, Action::Working).unwrap());
        assert_eq!(catalogue.tasks()[0].section(), Section::Working);
    }

    #[test]
    fn limits_keep_the_newest_entries_and_wait_for_a_successful_save() {
        let folder = Folder::new();
        let file = folder.0.join("tasks.json");
        let launch = |origin: &str| Launch { origin: origin.into(), ..Launch::from_task(&task("/")) };
        let kept = |catalogue: &Catalogue| {
            let saved = catalogue.remembered();
            (saved.history.iter().map(|it| it.origin.as_str()).collect::<String>(), saved.projects.concat())
        };
        let kept_as = |history: &str, projects: &str| (history.to_owned(), projects.to_owned());
        let mut catalogue = Catalogue::open(&folder.0, limits(9, 9)).unwrap();
        for name in ["a", "b", "c", "d"] {
            catalogue.add_from(task("/"), format!("/{name}"), Some(launch(name))).unwrap();
        }
        let text = fs::read(&file).unwrap();

        let mut catalogue = open(&folder).unwrap();
        assert_eq!(fs::read(&file).unwrap(), text);
        let blocked = folder.0.join(format!(".tasks.{}", std::process::id()));
        fs::create_dir(&blocked).unwrap();
        assert!(catalogue.remember(launch("e")).is_err());
        assert_eq!(kept(&catalogue), kept_as("dcba", "/d/c/b/a"));
        fs::remove_dir(&blocked).unwrap();
        catalogue.adopt(task("/")).unwrap();
        assert_eq!(kept(&catalogue), kept_as("dc", "/d/c/b"));
        catalogue.remember(launch("e")).unwrap();
        catalogue.add(task("/f")).unwrap();
        assert_eq!(kept(&catalogue), kept_as("ed", "/f/d/c"));
        assert_eq!(kept(&open(&folder).unwrap()), kept_as("ed", "/f/d/c"));

        // A host that is not listed opens a workspace, and is not offered again.
        catalogue.add(task("ssh://other/srv")).unwrap();
        catalogue.add(task("ssh://dev/srv")).unwrap();
        assert_eq!(kept(&catalogue), kept_as("ed", "ssh://dev/srv/f/d"));
    }

    #[test]
    fn attention_wakes_a_task_and_outranks_its_timer() {
        let mut task = Task::new("Build".into(), String::new(), "/".into()).unwrap();
        task.apply(Action::Working).unwrap();
        task.apply(Action::Snooze).unwrap();
        task.apply(Action::Attention("  ".into())).unwrap();
        assert_eq!(task.section(), Section::Active);
        assert_eq!(task.status(), Some(Status::Attention));
        task.apply(Action::Activate).unwrap();
        assert_eq!(task.section(), Section::Working);
        assert!(task.apply(Action::Title(" ".into())).is_err());
    }

    #[test]
    fn elapsed_time_reports_when_it_next_changes() {
        let of = |ms| Elapsed::of(Duration::from_millis(ms));
        assert_eq!(of(1_250), (Elapsed::Seconds(1), Duration::from_millis(750)));
        assert_eq!(of(60_000), (Elapsed::Minutes(1), Duration::from_secs(60)));
        assert_eq!(of(3_661_000).0, Elapsed::Hours(1, 1));
    }

    #[test]
    fn the_last_workspace_stays_and_titles_stay_distinct() {
        let folder = Folder::new();
        let mut catalogue = open(&folder).unwrap();
        catalogue.add(catalogue.new_home("Home").unwrap()).unwrap();
        assert_eq!(catalogue.new_home("Home").unwrap().title, "Home 2");
        let id = catalogue.tasks()[0].id.clone();
        assert!(catalogue.close(&id).is_err());
        assert_eq!(catalogue.tasks().len(), 1);
    }
}
