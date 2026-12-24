//! Take Action: turn a draft into a Codex chat in a workspace of its own.
//!
//! A preview only reads. Nothing changes on disk until the user starts the request.

pub mod draft;
mod local;
mod remote;

use crate::{git::Base, shell::Shell};
use anyhow::{Context, Result};
use atowm_core::{
    home,
    model::{TERMINAL, Task, terminal_command},
    settings::TakeAction,
    target::Target,
};
use atowm_i18n::tr;
use atowm_services::codex::{self, Chat, Question, Skill};
use draft::{Command, Mistake, parse};
use gtk::glib;
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    cell::{Cell, RefCell},
    collections::BTreeMap,
    fmt,
    path::{Path, PathBuf},
    rc::Rc,
    time::Instant,
};

const ROUTING: &str =
    "folder: the directory or project actually requested, preserving explicit paths. Use an empty
string when no location is mentioned. Do not invent a directory. Use a project name for a
named repo. Set ambiguous if the location is unclear or more than one is requested.
fresh: whether the user wants a NEW isolated Git worktree. Default false. Use true for
independent implementation work in a repo if isolation is appropriate, never for inspecting
or editing existing uncommitted changes. base: the requested base branch, preserving
remote prefixes and exact refs, or an empty string.";
const FIELDS: [(&str, &str); 4] =
    [("folder", "string"), ("ambiguous", "boolean"), ("fresh", "boolean"), ("base", "string")];

/// Why there is no plan or no chat.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Problem {
    /// Another wording helps.
    Draft(String),
    /// The account of this Codex configuration needs a new sign-in.
    SignedOut {
        home: Option<String>,
        rejected: bool,
        started: Instant,
        saved: Option<String>,
    },
    /// Something else uses the dialog's chat.
    Taken,
    Other(String),
}

impl fmt::Display for Problem {
    fn fmt(&self, out: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Draft(reason) | Self::Other(reason) => out.write_str(reason),
            Self::Taken => out.write_str(&tr!("Open Take Action again to use a new one.")),
            Self::SignedOut { saved, .. } => {
                out.write_str(&tr!("Codex needs a new sign-in."))?;
                saved.iter().try_for_each(|saved| write!(out, " {saved}"))
            }
        }
    }
}

impl From<anyhow::Error> for Problem {
    fn from(error: anyhow::Error) -> Self {
        Self::Other(format!("{error:#}"))
    }
}

impl From<Mistake> for Problem {
    fn from(mistake: Mistake) -> Self {
        Self::Draft(mistake.to_string())
    }
}

impl Problem {
    /// `home` is the configuration that the failed request used.
    pub fn codex(problem: codex::Problem, home: &Option<String>) -> Self {
        Self::Other(match problem {
            codex::Problem::SignedOut { rejected, started } => {
                return Self::SignedOut { home: home.clone(), rejected, started, saved: None };
            }
            codex::Problem::Skill(name) => {
                return Self::Draft(tr!("Choose ${name} again. This folder has another one.", name = name));
            }
            codex::Problem::Taken => return Self::Taken,
            other => explain(&other),
        })
    }
}

pub fn explain(problem: &codex::Problem) -> String {
    match problem {
        codex::Problem::SignedOut { .. } | codex::Problem::Skill(_) => tr!("Codex needs a new sign-in."),
        codex::Problem::Missing => tr!("Install the Codex CLI."),
        codex::Problem::TimedOut => tr!("Codex took too long to answer. Try again."),
        codex::Problem::Stopped => tr!("Codex stopped. Check its installation and your sign-in."),
        codex::Problem::Unexpected => tr!("Codex gave no usable answer. Try again."),
        codex::Problem::Question => tr!("Codex asked something. Run it in a terminal to answer."),
        codex::Problem::Taken => tr!("Another app is using this chat."),
        codex::Problem::Failed(reason) => reason.clone(),
    }
}

/// A folder that exists, and the worktree that would be made from it.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Place {
    pub folder: PathBuf,
    pub detail: String,
}

/// What the draft says about the place.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
struct Location {
    folder: String,
    fresh: bool,
    base: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Plan {
    pub place: Place,
    /// Start in a new worktree from here.
    base: Option<Base>,
    prompt: String,
    /// How the draft could go on.
    pub suffix: String,
}

/// A worktree that an earlier attempt made. Trying again uses it instead of making another.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
struct Tree {
    task_id: String,
    path: PathBuf,
    source_root: PathBuf,
    /// The part of the repository to work in.
    subdir: PathBuf,
}

impl Tree {
    /// Where the chat works. Collecting the parts drops an empty or `.` subfolder.
    fn folder(&self) -> PathBuf {
        self.path.join(&self.subdir).components().collect()
    }
}

/// A chat that waits for its terminal.
struct Staged {
    folder: PathBuf,
    thread: String,
}

/// A saved chat and the workspace to show it in.
#[derive(Debug)]
pub struct Prepared {
    pub task: Task,
    /// The project to remember. The chat itself can be in a new worktree.
    pub project: String,
    pub command: Vec<String>,
}

/// A request to a server whose answer got lost. Asking again with the same key is safe.
struct Pending {
    key: String,
    request: serde_json::Value,
}

/// Where a request can run: here, or on one server. All attempts of a dialog share one chat.
pub struct Host {
    shell: Shell,
    pub target: Option<Target>,
    pub start: PathBuf,
    /// Folders of saved projects on this host.
    projects: Vec<String>,
    trees: RefCell<Vec<(PathBuf, Base, Tree)>>,
    chat: Chat,
    /// The server may have made the chat.
    asked: Cell<bool>,
    pending: RefCell<Option<Pending>>,
    staging: Cell<bool>,
}

impl Host {
    pub fn local(shell: &Shell, folder: &Path, projects: &[String]) -> Self {
        let projects = projects.iter().filter(|project| !project.starts_with("ssh://"));
        Self::new(shell, None, folder.into(), projects.cloned().collect())
    }

    pub fn remote(shell: &Shell, target: Target, projects: &[String]) -> Self {
        let near = |target: &Target, uri: &String| {
            Target::parse(uri)
                .ok()
                .filter(|other| other.endpoint() == target.endpoint() && !other.path.is_empty())
                .map(|other| other.path)
        };
        let projects = projects.iter().filter_map(|uri| near(&target, uri)).collect();
        let start = if target.path.is_empty() { "~".into() } else { target.path.clone().into() };
        Self::new(shell, Some(target), start, projects)
    }

    fn new(shell: &Shell, target: Option<Target>, start: PathBuf, projects: Vec<String>) -> Self {
        Self {
            shell: shell.clone(),
            target,
            start,
            projects,
            trees: RefCell::default(),
            chat: Chat::new(shell.settings.take_action.codex_home.clone()),
            asked: Cell::default(),
            pending: RefCell::default(),
            staging: Cell::default(),
        }
    }

    fn options(&self) -> &TakeAction {
        &self.shell.settings.take_action
    }

    /// The place that a draft without a location means.
    pub async fn home(&self) -> Result<Place, Problem> {
        match &self.target {
            Some(target) => self.remote_home(target).await,
            None => local::place(&self.start).await,
        }
    }

    pub async fn skills(&self, folder: &Path) -> Result<BTreeMap<String, Skill>, Problem> {
        match &self.target {
            Some(target) => self.remote_skills(target, folder).await,
            None => {
                let home = &self.options().codex_home;
                let skills = codex::skills(folder, home.as_deref()).await;
                skills.map_err(|problem| Problem::codex(problem, home))
            }
        }
    }

    /// Read a draft whose commands already say everything about the place.
    pub fn immediate(text: &str, place: &Place) -> Option<Plan> {
        let (commands, prompt) = parse(text, None).ok()?;
        let here = commands.contains(&Command::Here);
        here.then(|| Plan { place: place.clone(), base: None, prompt, suffix: String::new() })
    }

    /// Work out what a draft means. `previous` is the last place that was right.
    pub async fn infer(&self, text: &str, current: &Path, previous: &Path) -> Result<Plan, Problem> {
        let (commands, prompt) = match parse(text, None) {
            Err(Mistake::Unknown(word)) => {
                let exists = match &self.target {
                    Some(target) => self.remote_folder(target, &word).await?,
                    None => Path::new(&word).is_dir(),
                };
                parse(text, exists.then_some(word.as_str()))?
            }
            other => other?,
        };
        let (location, suffix) = if commands.contains(&Command::Here) {
            (Location::default(), String::new())
        } else {
            self.recommend(text, &commands, current).await?
        };
        let (place, base) = match &self.target {
            Some(target) => self.remote_resolve(target, &location, current, previous).await?,
            None => local::resolve(&location, current, previous, &self.projects).await?,
        };
        Ok(Plan { place, base, prompt, suffix })
    }

    async fn recommend(
        &self,
        text: &str,
        commands: &[Command],
        current: &Path,
    ) -> Result<(Location, String), Problem> {
        let settings = &self.shell.settings.autocomplete;
        let folder = if self.target.is_some() { home() } else { current.into() };
        let question =
            Question { instructions: ROUTING, fields: &FIELDS, context: json!({ "current": current }) };
        let found = codex::complete(settings, &folder, text, &question).await;
        let found = found.map_err(|problem| match Problem::codex(problem, &settings.codex_home) {
            Problem::Other(reason) => Problem::Other(tr!(
                "{reason} Start with /here to use this folder.",
                reason = sentence(&reason)
            )),
            other => other,
        })?;
        let text = |name: &str| found.fields[name].as_str().unwrap_or_default().trim().to_owned();
        if found.fields["ambiguous"] == true {
            return Err(Problem::Draft(tr!("Name one project, or give its full path.")));
        }
        let fresh = commands.contains(&Command::Worktree)
            || (found.fields["fresh"] == true && !commands.contains(&Command::Review));
        Ok((Location { folder: text("folder"), fresh, base: text("base") }, found.suffix))
    }

    fn tree(&self, plan: &Plan) -> Option<Tree> {
        let base = plan.base.as_ref()?;
        let trees = self.trees.borrow();
        trees
            .iter()
            .find(|(folder, other, _)| *folder == plan.place.folder && other == base)
            .map(|it| it.2.clone())
    }

    fn keep(&self, plan: &Plan, tree: Tree) {
        let Some(base) = &plan.base else { return };
        let mut trees = self.trees.borrow_mut();
        trees.retain(|(folder, other, _)| *folder != plan.place.folder || other != base);
        trees.push((plan.place.folder.clone(), base.clone(), tree));
    }

    /// The folder that an earlier attempt already made for this plan.
    pub fn saved(&self, plan: &Plan) -> Option<PathBuf> {
        self.tree(plan).map(|tree| tree.folder())
    }

    /// Leave the request in the chat, in a new worktree if the plan wants one.
    pub async fn prepare(
        &self,
        plan: &Plan,
        picked: &BTreeMap<String, PathBuf>,
    ) -> Result<Prepared, Problem> {
        self.staging.set(true);
        let staged = match &self.target {
            Some(target) => self.remote_stage(target, plan, picked).await,
            None => self.stage(plan, picked).await,
        };
        self.staging.set(false);
        self.prepared(plan, staged?).map_err(Problem::from)
    }

    fn prepared(&self, plan: &Plan, staged: Staged) -> Result<Prepared> {
        let options = self.options();
        let title = codex::title(&plan.prompt);
        let folder = staged.folder.to_str().context("Invalid folder name")?.to_owned();
        let source = plan.place.folder.to_string_lossy().into_owned();
        let program = [
            "atowm-take-action".to_owned(),
            staged.thread.clone(),
            // A server uses its own Codex configuration.
            match &self.target {
                Some(_) => json!({ "enable": false }),
                None => {
                    json!({ "enable": true, "codexHome": options.codex_home, "profile": options.profile })
                }
            }
            .to_string(),
        ];
        let resume = [codex::executable().to_owned()]
            .into_iter()
            .chain(options.profile.iter().map(|profile| format!("--profile={profile}")))
            .chain(["resume".to_owned(), staged.thread.clone()]);
        let (mut task, project, mut command) = match &self.target {
            Some(target) => {
                let uri = |folder: &str| Target { path: folder.into(), ..target.clone() }.uri();
                let place = uri(&folder);
                let command = terminal_command(&place, &program);
                let mut task = Task::new(title, place, home().to_string_lossy().into_owned())?;
                let words =
                    ["on-remote", "--cwd", &folder, "--", "atowm-action-codex", "resume", &staged.thread];
                task.command = words.map(String::from).to_vec();
                (task, uri(&source), command)
            }
            None => {
                let mut task = Task::new(title, source.clone(), folder)?;
                let home =
                    options.codex_home.iter().flat_map(|home| ["env".into(), format!("CODEX_HOME={home}")]);
                task.command =
                    [TERMINAL.to_owned(), "--".into()].into_iter().chain(home).chain(resume).collect();
                let command = [TERMINAL.to_owned(), "--".into()].into_iter().chain(program).collect();
                (task, source, command)
            }
        };
        command.splice(1..1, ["--class".to_owned(), "atowm-action".to_owned()]);
        task.title = task.title.trim().into();
        Ok(Prepared { task, project, command })
    }

    pub fn unconfirmed(&self) -> bool {
        self.pending.borrow().is_some()
    }

    /// Whether an earlier attempt may have left a request in the chat.
    pub fn begun(&self) -> bool {
        self.chat.started() || self.asked.get()
    }

    /// Wait until something else uses the chat.
    pub async fn taken(&self) {
        match &self.target {
            Some(target) => self.remote_taken(target).await,
            None => self.chat.taken().await,
        }
    }

    /// Nobody will open the chat, so do not leave it in Codex.
    pub fn withdraw(self: Rc<Self>) {
        if self.staging.get() || !self.begun() {
            return;
        }
        glib::spawn_future_local(async move {
            let withdrawn = match &self.target {
                Some(target) => self.remote_withdraw(target).await,
                None => {
                    let home = &self.options().codex_home;
                    self.chat.withdraw().await.map_err(|problem| Problem::codex(problem, home))
                }
            };
            if let Err(problem) = withdrawn
                && problem != Problem::Taken
            {
                tracing::warn!(%problem, "cannot delete an unstarted chat");
            }
        });
    }
}

fn sentence(text: &str) -> String {
    format!("{}.", text.trim_end_matches('.'))
}
