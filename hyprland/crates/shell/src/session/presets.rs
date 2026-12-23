//! A preset opens its windows once, one after the other, around the windows it opened before.
//! It never follows the keyboard focus.

use super::{
    Session,
    launch::{Goal, Job},
};
use anyhow::{Context, Result};
use atowm_core::{
    model::{Task, terminal_command},
    protocol::{Anchor, Side},
    settings::PresetWindow,
};
use atowm_i18n::tr;
use gtk::glib;
use std::collections::HashMap;

pub(super) struct Preset {
    task: String,
    entries: Vec<PresetWindow>,
    /// The windows that opened, by their position in the preset, starting at 1.
    windows: HashMap<usize, u64>,
    /// The position of the entry that is opening.
    at: usize,
}

/// The command of a preset's window on this computer.
pub fn local_command(entry: &PresetWindow) -> Result<Vec<String>> {
    if let Some(command) = &entry.local_command {
        return Ok(command.clone());
    }
    let id = entry.local_app.as_deref().unwrap_or_default();
    crate::apps::command(id).with_context(|| tr!("{name} is not installed", name = id))
}

impl Session {
    /// Open the first window. The others follow as each one appears.
    pub(super) fn start_preset(&mut self, task: &Task, entries: Vec<PresetWindow>) {
        if entries.is_empty() {
            return;
        }
        let id = self.next_id();
        let preset = Preset { task: task.id.clone(), entries, windows: HashMap::new(), at: 1 };
        self.presets.insert(id, preset);
        self.open_entry(id, None);
    }

    fn entry_job(&self, task: &Task, entry: &PresetWindow) -> Result<Job> {
        let mut job = Job::new(&task.id, Vec::new());
        if let Some(desktop) = &entry.remote_app {
            // The server checks the name. Its list of applications may still be on the way.
            let name = desktop.trim_end_matches(".desktop");
            let (command, viewer) = self.new_viewer(task, desktop, name)?;
            (job.command, job.viewer) = (command, Some(viewer));
        } else if let Some(command) = &entry.remote_command {
            task.remote().context("A remote command needs an SSH workspace")?;
            job.command = terminal_command(&task.project, command);
        } else {
            job.command = local_command(entry)?;
        }
        Ok(job)
    }

    fn open_entry(&mut self, id: u64, anchor: Option<(u64, Side)>) {
        let Some(preset) = self.presets.get(&id) else { return };
        let (at, entry) = (preset.at, preset.entries[preset.at - 1].clone());
        let job = self
            .catalogue
            .task(&preset.task)
            .context("This workspace has closed")
            .and_then(|task| self.entry_job(task, &entry));
        match job {
            Ok(mut job) => {
                job.goal = Goal::Preset(id);
                if let Some((window, side)) = anchor {
                    job.side = Some(side);
                    job.anchor = Some((Anchor { window, fork: false, wait_for_tiled: true }, None));
                }
                self.launch(job);
            }
            Err(error) if at == 1 => {
                self.presets.remove(&id);
                self.problem(tr!("Cannot open the application"), &error);
            }
            Err(error) => self.preset_failed(id, &error),
        }
    }

    pub(super) fn preset_opened(&mut self, id: u64, window: u64) {
        let Some(preset) = self.presets.get_mut(&id) else { return };
        preset.windows.insert(preset.at, window);
        let size = preset.entries[preset.at - 1].size;
        let task = self.catalogue.task(&preset.task);
        if let (Some(size), Some(task)) = (size, task) {
            let resized = self.commands.layout(format!("edit {} {window} resize {size}", task.workspace()));
            let (shell, title) = (self.shell.clone(), arrange_title(preset.at, &task.title));
            glib::spawn_future_local(async move {
                if let Err(error) = resized.await {
                    shell.send(crate::app::Msg::Problem(title, error.to_string()));
                }
            });
        }
        self.advance(id);
    }

    /// The other windows still open, except those that belong beside this one.
    pub(super) fn preset_failed(&mut self, id: u64, error: &anyhow::Error) {
        let Some(preset) = self.presets.get(&id) else { return };
        let (first, task) = (preset.at == 1, preset.task.clone());
        if self.closing.contains_key(&task) {
            self.presets.remove(&id);
            return;
        }
        if let Some(task) = self.catalogue.task(&task) {
            self.problem(arrange_title(preset.at, &task.title), error);
        }
        if first {
            self.presets.remove(&id);
        } else {
            self.advance(id);
        }
    }

    fn advance(&mut self, id: u64) {
        let Some(preset) = self.presets.get_mut(&id) else { return };
        while preset.at < preset.entries.len() && !self.closing.contains_key(&preset.task) {
            preset.at += 1;
            let entry = &preset.entries[preset.at - 1];
            let (position, side) = entry.place();
            // Without its neighbour, a window has no place of its own.
            if let Some(window) = preset.windows.get(&position).copied() {
                return self.open_entry(id, Some((window, side)));
            }
        }
        self.presets.remove(&id);
    }
}

fn arrange_title(position: usize, workspace: &str) -> String {
    tr!("Cannot open window {n} in “{title}”", n = position, title = workspace)
}
