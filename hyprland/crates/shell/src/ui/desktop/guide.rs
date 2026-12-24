//! Numbers to switch by. Workspaces get theirs in the sidebar, windows on the desktop.

use super::targets::Targets;
use crate::shell::Shell;

/// How many targets have a number at once.
pub const PAGE: usize = 9;

/// The page of workspaces that have numbers now.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Browse {
    /// The first number's position in the list.
    page: usize,
    /// Where the user browsed to.
    pub target: Option<String>,
}

impl Browse {
    /// The number of the workspace at this position in the list.
    pub fn number(&self, index: usize) -> Option<usize> {
        index.checked_sub(self.page).map(|index| index + 1).filter(|number| *number <= PAGE)
    }
}

/// What the user chose.
#[derive(Debug)]
pub enum Goal {
    Workspace(String),
    Window(u64),
}

enum Mode {
    Off,
    /// The compositor is still describing the windows for the request with this number.
    Waiting(u32),
    Workspaces(Browse),
    Windows(Targets),
}

pub struct Guide {
    shell: Shell,
    mode: Mode,
    serial: u32,
}

impl Guide {
    pub fn new(shell: &Shell) -> Self {
        Self { shell: shell.clone(), mode: Mode::Off, serial: 0 }
    }

    pub fn active(&self) -> bool {
        !matches!(self.mode, Mode::Off)
    }

    pub fn shows_windows(&self) -> bool {
        matches!(self.mode, Mode::Windows(_))
    }

    fn set(&mut self, mode: Mode) {
        self.mode = mode;
        self.shell.guide.set(match &self.mode {
            Mode::Workspaces(browse) => Some(browse.clone()),
            _ => None,
        });
    }

    pub fn start(&mut self) {
        if !self.active() {
            self.set(Mode::Workspaces(Browse::default()));
        }
    }

    /// Returns the number that the answer needs.
    pub fn wait(&mut self) -> u32 {
        self.serial += 1;
        self.set(Mode::Waiting(self.serial));
        self.serial
    }

    /// Whether this answer is still wanted. Super may be up again already.
    pub fn expects(&self, serial: u32) -> bool {
        matches!(self.mode, Mode::Waiting(waiting) if waiting == serial)
    }

    pub fn show(&mut self, targets: Option<Targets>) {
        self.set(targets.map_or(Mode::Off, Mode::Windows));
    }

    pub fn end(&mut self) {
        if self.active() {
            self.set(Mode::Off);
        }
    }

    /// Super was released. Only go somewhere if the user browsed.
    pub fn release(&mut self) -> Option<Goal> {
        let goal = match &self.mode {
            Mode::Workspaces(browse) => browse.target.clone().map(Goal::Workspace),
            Mode::Windows(targets) => targets.moved().then(|| Goal::Window(targets.chosen())),
            Mode::Off | Mode::Waiting(_) => None,
        };
        self.end();
        goal
    }

    pub fn accept(&mut self) -> Option<Goal> {
        if let Mode::Windows(targets) = &self.mode {
            let goal = Goal::Window(targets.chosen());
            self.end();
            return Some(goal);
        }
        self.release()
    }

    /// Browse without switching yet. Releasing Super switches.
    pub fn step(&mut self, step: isize) {
        let target = match &mut self.mode {
            Mode::Windows(targets) => return targets.step(step),
            Mode::Waiting(_) => return,
            Mode::Workspaces(browse) => browse.target.take(),
            Mode::Off => None,
        };
        let ids: Vec<(String, bool)> = self
            .shell
            .view
            .with(|view| view.entries.iter().map(|entry| (entry.task.id.clone(), entry.focused)).collect());
        if ids.is_empty() {
            return;
        }
        let now = target
            .and_then(|target| ids.iter().position(|(id, _)| *id == target))
            .or_else(|| ids.iter().position(|(_, focused)| *focused))
            .unwrap_or(0);
        let next = (now as isize + step).rem_euclid(ids.len() as isize) as usize;
        self.set(Mode::Workspaces(Browse { page: next / PAGE * PAGE, target: Some(ids[next].0.clone()) }));
    }

    pub fn next_page(&mut self) {
        let next = match &mut self.mode {
            Mode::Windows(targets) => return targets.next_page(),
            Mode::Waiting(_) => return,
            Mode::Workspaces(browse) => browse.page + PAGE,
            Mode::Off => PAGE,
        };
        let count = self.shell.view.with(|view| view.entries.len());
        self.set(Mode::Workspaces(Browse { page: if next < count { next } else { 0 }, target: None }));
    }

    /// The target with this number on the current page.
    pub fn pick(&mut self, number: usize) -> Option<Goal> {
        let page = match &self.mode {
            Mode::Windows(targets) => {
                let goal = targets.numbered(number).map(Goal::Window);
                if goal.is_some() {
                    self.end();
                }
                return goal;
            }
            Mode::Workspaces(browse) => browse.page,
            Mode::Off | Mode::Waiting(_) => 0,
        };
        self.end();
        let index = page + number - 1;
        let id = self.shell.view.with(|view| view.entries.get(index).map(|entry| entry.task.id.clone()));
        id.map(Goal::Workspace)
    }
}
