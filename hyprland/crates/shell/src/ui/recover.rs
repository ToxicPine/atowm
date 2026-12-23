//! Windows of remote applications that survived a lost connection or a closed viewer.

use super::{
    frame::Width,
    picker::{self, Choice, Options, Picker},
    pictures,
};
use crate::{app::Msg, session::Session, shell::Shell};
use adw::prelude::*;
use atowm_core::target::{RemoteSession, Target};
use atowm_i18n::{tr, trn};
use atowm_services::remote::{self, Problem};
use futures_util::StreamExt;
use gtk::glib;
use std::{cell::RefCell, collections::HashMap, rc::Rc};

const PICTURE: i32 = 32;
/// Servers to ask at the same time.
const AT_ONCE: usize = 4;

struct Scan {
    shell: Shell,
    /// The project of an SSH workspace. Its windows come first.
    project: Option<Target>,
    /// Names of the workspaces that windows return to.
    homes: HashMap<Target, String>,
    /// Displays that already have a window here.
    viewed: Vec<String>,
    found: RefCell<Vec<Rc<RemoteSession>>>,
    problems: RefCell<Vec<(Target, Problem)>>,
}

pub fn dialog(shell: &Shell, session: &Session) -> adw::Dialog {
    let project = session.current().and_then(|task| task.remote());
    let servers = match &project {
        Some(target) => vec![target.endpoint()],
        None => session.servers(),
    };
    let known = session.catalogue.tasks().iter().filter_map(|task| task.remote());
    let homes = known.filter_map(|target| {
        let title = session.workspace_for(&target)?.title.clone();
        Some((target, title))
    });
    let scan = Rc::new(Scan {
        shell: shell.clone(),
        project,
        homes: homes.collect(),
        viewed: session.viewed(),
        found: RefCell::default(),
        problems: RefCell::default(),
    });
    let source = Rc::clone(&scan);
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Recover Remote Windows"),
            placeholder: Some(tr!("Search by application, folder or ID")),
            empty: String::new(),
            hints: vec![("↑↓", tr!("Select")), ("Enter", tr!("Recover")), ("Esc", tr!("Close"))],
            sections: true,
            list: Box::new(move |query| source.list(query)),
        },
    );
    let summary = scan.summary(&picker, servers.len(), servers.len());
    picker.tell(&summary.0, summary.1.as_deref());
    let (view, state) = (Rc::downgrade(&picker), Rc::clone(&scan));
    let count = servers.len();
    // Ends with the dialog, and so do its SSH processes.
    let work = glib::spawn_future_local(async move {
        let shell = state.shell.clone();
        let mut replies = futures_util::stream::iter(servers)
            .map(|server| {
                let control = shell.remotes.get(&server).and_then(|connection| connection.control());
                async move { (remote::sessions(&server, control.as_deref()).await, server) }
            })
            .buffer_unordered(AT_ONCE);
        let mut left = count;
        while let Some((reply, server)) = replies.next().await {
            left -= 1;
            match reply {
                Ok(windows) => state.add(windows),
                Err(problem) => state.problems.borrow_mut().push((server, problem)),
            }
            let Some(picker) = view.upgrade() else { return };
            picker.refresh();
            let (text, detail) = state.summary(&picker, count, left);
            picker.tell(&text, detail.as_deref());
        }
    });
    let dialog = picker.dialog(shell, Width::Regular, Vec::new());
    dialog.connect_closed(move |_| work.abort());
    dialog
}

impl Scan {
    fn add(&self, windows: Vec<RemoteSession>) {
        let mut found = self.found.borrow_mut();
        for window in windows {
            // Two addresses can lead to one server. The first one stays.
            let known = found.iter().any(|other| other.session == window.session);
            if !known && !self.viewed.contains(&window.session) {
                found.push(Rc::new(window));
            }
        }
        found.sort_by_cached_key(|window| {
            let target = &window.target;
            let elsewhere = self.project.as_ref().is_some_and(|project| project != target);
            let name = glib::casefold(&window.name);
            (
                elsewhere,
                target.destination.clone(),
                target.port,
                target.path.clone(),
                name,
                window.session.clone(),
            )
        });
    }

    fn summary(&self, picker: &Picker, servers: usize, left: usize) -> (String, Option<String>) {
        let problems = self.problems.borrow();
        let explain = |(server, problem): &(Target, Problem)| {
            format!("{}\n{}", server.command_line(), crate::server::explain(problem, "atowm-remote"))
        };
        let detail = problems.iter().map(explain).collect::<Vec<_>>().join("\n\n");
        let text = if left > 0 {
            tr!("Looking for windows…")
        } else if let [(server, _)] = problems.as_slice() {
            tr!("Cannot check {server}. Point here to see why.", server = server.host())
        } else if !problems.is_empty() {
            trn!("Cannot check {n} server", "Cannot check {n} servers", problems.len())
        } else if servers == 0 {
            tr!("No SSH servers yet. Create a workspace with an SSH project first.")
        } else if self.found.borrow().is_empty() {
            tr!("No windows to recover")
        } else if picker.query().is_empty() {
            String::new()
        } else {
            tr!("No matching windows")
        };
        (text, Some(detail).filter(|detail| !detail.is_empty()))
    }

    fn section(&self, target: &Target) -> String {
        match &self.project {
            Some(project) if project == target => tr!("This Project"),
            Some(project) => tr!("Other Projects on {server}", server = project.host()),
            None => self.shell.remotes.login(target).get(),
        }
    }

    fn list(self: &Rc<Self>, query: &str) -> Vec<Choice> {
        let found = self.found.borrow();
        let matching = found.iter().filter(|window| {
            let target = &window.target;
            let login = self.shell.remotes.login(target).get();
            let home = self.homes.get(target).map_or("", String::as_str);
            picker::matches(
                &format!("{} {} {} {login} {home}", window.name, window.session, target.path),
                query,
            )
        });
        matching.map(|window| self.choice(Rc::clone(window))).collect()
    }

    fn choice(self: &Rc<Self>, window: Rc<RemoteSession>) -> Choice {
        let (shell, chosen) = (self.shell.clone(), Rc::clone(&window));
        let place = match self.homes.get(&window.target) {
            Some(title) => tr!("Opens in {workspace}", workspace = title),
            None => tr!("Opens in a new workspace"),
        };
        let folder = if window.target.path.is_empty() { "~".to_owned() } else { window.target.path.clone() };
        let drawn = self.shell.clone();
        Choice {
            name: window.name.clone(),
            section: self.section(&window.target),
            draw: Rc::new(move || {
                let image = pictures::window(&drawn, "", Some(&window), PICTURE);
                picker::row(&image, &window.name, &format!("{folder} · {place}"), &window.session[..8])
            }),
            choose: Rc::new(move |_| {
                shell.send(Msg::Recover(Box::new((*chosen).clone())));
                shell.dismiss();
            }),
            remove: None,
        }
    }
}
