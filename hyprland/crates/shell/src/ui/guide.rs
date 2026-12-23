//! Workspace numbers while Super is held, shown on the sidebar itself.

use super::sidebar::Input;
use crate::shell::Shell;

/// How many workspaces have a number at once.
pub const PAGE: usize = 9;

pub struct Guide {
    shell: Shell,
    sidebar: relm4::Sender<Input>,
    /// The first number's position in the list.
    page: Option<usize>,
    target: Option<String>,
}

impl Guide {
    pub fn new(shell: &Shell, sidebar: relm4::Sender<Input>) -> Self {
        Self { shell: shell.clone(), sidebar, page: None, target: None }
    }

    pub fn active(&self) -> bool {
        self.page.is_some()
    }

    fn show(&self) {
        self.sidebar.emit(Input::Guide(self.page.map(|page| (page, self.target.clone()))));
    }

    pub fn start(&mut self) {
        if !self.active() {
            self.page = Some(0);
            self.show();
        }
    }

    pub fn end(&mut self) {
        if self.page.take().is_some() {
            self.target = None;
            self.show();
        }
    }

    /// Returns the workspace to switch to, if the user browsed to one.
    pub fn accept(&mut self) -> Option<String> {
        let target = self.target.take();
        self.end();
        target
    }

    /// Browse without switching yet. Releasing Super switches.
    pub fn step(&mut self, step: isize) {
        let ids: Vec<(String, bool)> = self
            .shell
            .view
            .with(|view| view.entries.iter().map(|entry| (entry.task.id.clone(), entry.focused)).collect());
        if ids.is_empty() {
            return;
        }
        let now = self
            .target
            .as_ref()
            .and_then(|target| ids.iter().position(|(id, _)| id == target))
            .or_else(|| ids.iter().position(|(_, focused)| *focused))
            .unwrap_or(0);
        let next = (now as isize + step).rem_euclid(ids.len() as isize) as usize;
        self.target = Some(ids[next].0.clone());
        self.page = Some(next / PAGE * PAGE);
        self.show();
    }

    pub fn next_page(&mut self) {
        let count = self.shell.view.with(|view| view.entries.len());
        let next = self.page.map_or(PAGE, |page| page + PAGE);
        self.page = Some(if next < count { next } else { 0 });
        self.target = None;
        self.show();
    }

    /// The workspace with this number on the current page.
    pub fn pick(&mut self, number: usize) -> Option<String> {
        let index = self.page.unwrap_or(0) + number - 1;
        self.end();
        self.shell.view.with(|view| view.entries.get(index).map(|entry| entry.task.id.clone()))
    }
}
