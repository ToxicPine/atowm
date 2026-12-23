//! Windows of applications that run on a server.

use super::{Session, launch::Job};
use crate::app::Msg;
use anyhow::{Context, Result};
use atowm_core::{
    model::Task,
    target::{RemoteSession, Target},
};
use atowm_i18n::tr;
use std::{fs, io::Read};

fn new_session() -> Result<String> {
    let mut bytes = [0; 16];
    fs::File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    Ok(bytes.iter().map(|byte| format!("{byte:02x}")).collect())
}

impl Session {
    /// The command that starts an application on the workspace's server and shows it here.
    pub(super) fn new_viewer(
        &self,
        task: &Task,
        desktop: &str,
        name: &str,
    ) -> Result<(Vec<String>, RemoteSession)> {
        let target = task.remote().context("A remote application needs an SSH workspace")?;
        let session =
            RemoteSession { desktop: desktop.into(), name: name.into(), session: new_session()?, target };
        Ok((session.viewer(&task.project, true), session))
    }

    pub fn launch_remote(&mut self, task: &str, desktop: &str, name: &str) {
        let Some(task) = self.catalogue.task(task).cloned() else { return };
        self.cancel_cooperation(&task.id, false);
        match self.new_viewer(&task, desktop, name) {
            Ok((command, viewer)) => {
                self.launch(Job { viewer: Some(viewer), ..Job::new(&task.id, command) });
            }
            Err(error) => self.problem(tr!("Cannot open {name}", name = name), &error),
        }
    }

    /// The workspace that windows of a project on a server belong to: the last one used.
    pub fn workspace_for(&self, target: &Target) -> Option<&Task> {
        let recent = self.recent.iter().filter_map(|id| self.catalogue.task(id));
        recent
            .chain(self.catalogue.tasks())
            .find(|task| !self.closing.contains_key(&task.id) && task.remote().as_ref() == Some(target))
    }

    /// Show a surviving window again, in its own workspace or in a new one.
    pub fn recover(&mut self, window: RemoteSession) {
        if self.is_viewed(&window.session) {
            return;
        }
        let id = match self.workspace_for(&window.target) {
            Some(task) => task.id.clone(),
            None if self
                .catalogue
                .tasks()
                .iter()
                .any(|task| task.remote().as_ref() == Some(&window.target)) =>
            {
                let title = tr!("Cannot recover {name}", name = window.name);
                return self
                    .shell
                    .send(Msg::Problem(title, tr!("Its workspace is closing. Try again shortly.")));
            }
            None => {
                let title = window.target.folder().map_or_else(|| tr!("Home"), String::from);
                let home = atowm_core::home().to_string_lossy().into_owned();
                let task = Task::new(title, self.project_uri(&window.target), home).and_then(|task| {
                    self.catalogue.add(task.clone())?;
                    Ok(task.id)
                });
                match task {
                    Ok(id) => id,
                    Err(error) => return self.problem(tr!("Cannot create a workspace"), &error),
                }
            }
        };
        self.open(&id);
        let Some(project) = self.catalogue.task(&id).map(|task| task.project.clone()) else { return };
        let command = window.viewer(&project, false);
        self.launch(Job { viewer: Some(window), ..Job::new(&id, command) });
    }

    /// Every server that a workspace, a project or the history mentions.
    pub fn servers(&self) -> Vec<Target> {
        let tasks = self.catalogue.tasks().iter().map(|task| &task.project);
        let saved = self.catalogue.history().iter().map(|launch| &launch.project);
        let mut servers: Vec<Target> = Vec::new();
        for uri in tasks.chain(self.catalogue.projects()).chain(saved) {
            if let Ok(target) = Target::parse(uri).map(|target| target.endpoint())
                && !servers.contains(&target)
            {
                servers.push(target);
            }
        }
        servers
    }

    /// The address as the user wrote it, if the project is known.
    fn project_uri(&self, target: &Target) -> String {
        let known =
            self.catalogue.projects().iter().find(|uri| Target::parse(uri).as_ref().ok() == Some(target));
        known.cloned().unwrap_or_else(|| target.uri())
    }

    /// The remote application behind a window.
    pub fn viewer(&self, window: u64) -> Option<RemoteSession> {
        self.launches.values().find(|launch| launch.window == Some(window))?.viewer.clone()
    }

    /// Displays that already have a window here.
    pub fn viewed(&self) -> Vec<String> {
        self.launches.values().filter_map(|launch| Some(launch.viewer.as_ref()?.session.clone())).collect()
    }
}
