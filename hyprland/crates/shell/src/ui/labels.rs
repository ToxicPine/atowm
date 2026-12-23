//! How a workspace is described, in the sidebar and in dialogs alike.

use super::label;
use crate::{session::Entry, shell::Shell};
use atowm_core::model::{Launch, Status, Task};
use atowm_i18n::tr;
use atowm_theme::Icon;
use gtk::{pango::EllipsizeMode, prelude::*};

pub fn status_name(status: Status) -> String {
    match status {
        Status::Attention => tr!("Needs input"),
        Status::Running => tr!("Working"),
        Status::Complete => tr!("Done"),
        Status::Stopped => tr!("Stopped"),
        Status::Failed => tr!("Failed"),
    }
}

/// The status glyph, with the running time beside it.
fn status(shell: &Shell, task: &Task) -> Option<gtk::Box> {
    let status = task.status()?;
    let (icon, class) = match status {
        Status::Attention => (Icon::Attention, "attention"),
        Status::Running => (Icon::Running, "running"),
        Status::Complete => (Icon::Complete, "complete"),
        Status::Stopped => (Icon::Stopped, "stopped"),
        Status::Failed => (Icon::Failed, "failed"),
    };
    let group = gtk::Box::builder().css_classes(["status", class]).build();
    let name = status_name(status);
    let tooltip = if task.attention.is_empty() { &name } else { &task.attention };
    group.set_tooltip_text(Some(tooltip));
    let image = shell.icon(icon);
    image.update_property(&[gtk::accessible::Property::Label(&name)]);
    group.append(&image);
    if status == Status::Running {
        group.append(&shell.clocks.label(task));
    }
    Some(group)
}

/// A small icon and one line, shortened in the middle so both ends stay readable.
fn detail(shell: &Shell, icon: Icon, text: &str) -> gtk::Box {
    let line = gtk::Box::builder().css_classes(["detail"]).build();
    line.append(&shell.icon(icon));
    let label = label(text, &["caption", "dimmed"]);
    label.set_ellipsize(EllipsizeMode::Middle);
    line.append(&label);
    line
}

fn frame(project: &str, title: &str) -> (gtk::Box, gtk::Box) {
    let lines = gtk::Box::builder()
        .orientation(gtk::Orientation::Vertical)
        .hexpand(true)
        .valign(gtk::Align::Center)
        .css_classes(["workspace-labels"])
        .build();
    let first = gtk::Box::builder().css_classes(["metadata"]).build();
    let project = label(project, &["project", "caption", "dimmed"]);
    project.set_ellipsize(EllipsizeMode::Middle);
    project.set_hexpand(true);
    first.append(&project);
    lines.append(&first);
    lines.append(&label(title, &["title", "heading"]));
    (lines, first)
}

pub fn workspace(shell: &Shell, entry: &Entry) -> gtk::Box {
    let task = &entry.task;
    let (lines, first) = frame(&task.project_name(), &task.title);
    if let Some(status) = status(shell, task) {
        first.append(&status);
    }
    if let Some(remote) = task.remote() {
        lines.append(&detail(shell, Icon::Server, &remote.command_line()));
    } else if let Some(branch) = &entry.branch {
        lines.append(&detail(shell, Icon::Branch, branch));
    }
    if !task.attention.is_empty() {
        lines.append(&label(&task.attention, &["request", "caption", "warning"]));
    }
    lines
}

pub fn saved(shell: &Shell, launch: &Launch) -> gtk::Box {
    let remote = atowm_core::target::Target::parse(&launch.project).ok();
    let project = Task::project_name_of(&launch.project);
    let (lines, first) = frame(&project, &launch.title);
    let time = gtk::glib::DateTime::from_unix_local(launch.saved as i64);
    // The locale decides the order of the day and month.
    let time = time.and_then(|time| time.format(&tr!("%d %b  %H:%M"))).unwrap_or_default();
    first.append(&label(&time, &["time", "caption", "dimmed", "numeric"]));
    if let Some(remote) = remote {
        lines.append(&detail(shell, Icon::Server, &remote.command_line()));
    } else if !launch.branch.is_empty() {
        lines.append(&detail(shell, Icon::Branch, &launch.branch));
    }
    lines
}
