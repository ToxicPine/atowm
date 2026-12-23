//! Search the open workspaces.

use super::{
    frame::Width,
    labels,
    picker::{self, Choice, Options, Picker, Shape},
};
use crate::{app::Msg, shell::Shell};
use adw::prelude::*;
use atowm_i18n::tr;
use std::rc::Rc;

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let source = shell.clone();
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Switch Workspace"),
            placeholder: Some(tr!("Search workspaces")),
            empty: tr!("No matching workspaces"),
            hints: vec![("↑↓", tr!("Select")), ("Enter", tr!("Open")), ("Esc", tr!("Close"))],
            sections: false,
            entries: false,
            list: Box::new(move |query| {
                let entries = source.view.with(|view| view.entries.clone());
                entries
                    .into_iter()
                    .filter(|entry| found(entry, query))
                    .map(|entry| choice(&source, entry))
                    .collect()
            }),
        },
    );
    let current = shell.view.with(|view| view.entries.iter().position(|entry| entry.focused));
    picker.select(current.unwrap_or(0) as u32);
    let watch = shell.view.subscribe(picker.refresher());
    picker.dialog(shell, Width::Regular, vec![watch])
}

fn found(entry: &crate::session::Entry, query: &str) -> bool {
    let task = &entry.task;
    let branch = entry.branch.as_deref().unwrap_or_default();
    let status = task.status().map(labels::status_name).unwrap_or_default();
    let place = atowm_core::short_path(&task.cwd);
    picker::matches(&format!("{} {} {branch} {status} {place}", task.title, task.project), query)
}

fn choice(shell: &Shell, entry: Rc<crate::session::Entry>) -> Choice {
    let (drawn, sender, id) = (shell.clone(), shell.clone(), entry.task.id.clone());
    Choice {
        name: format!("{}, {}", entry.task.project_name(), entry.task.title),
        section: String::new(),
        shape: Shape::Line(Rc::new(move || labels::listed(&drawn, &entry).upcast())),
        choose: Rc::new(move |_| {
            sender.send(Msg::Open(id.clone()));
            sender.dismiss();
        }),
        remove: None,
    }
}
