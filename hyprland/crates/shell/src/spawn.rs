//! Start applications in their own process group and learn when they exit.

use anyhow::{Context, Result};
use gtk::glib;
use std::{
    os::unix::process::CommandExt,
    path::Path,
    process::{Command, Stdio},
};

/// Variables that belong to the shell and would mislead its children.
const PRIVATE: [&str; 3] = ["ATOWM_THEME_PATH", "ATOWM_LOG", "GSK_RENDERER"];

pub fn start(
    command: &[String],
    directory: &Path,
    environment: &[(&'static str, String)],
    exited: impl FnOnce(u32) + 'static,
) -> Result<u32> {
    let (program, arguments) = command.split_first().context("There is nothing to run")?;
    let mut process = Command::new(program);
    process.args(arguments).current_dir(directory).env("PWD", directory);
    process.stdin(Stdio::null()).process_group(0);
    for name in PRIVATE {
        process.env_remove(name);
    }
    process.envs(environment.iter().map(|(name, value)| (*name, value)));
    let child = process.spawn().with_context(|| format!("Cannot start {program}"))?;
    let id = child.id();
    let mut exited = Some(exited);
    glib::child_watch_add_local(glib::Pid(id as _), move |_, _| {
        if let Some(exited) = exited.take() {
            exited(id);
        }
    });
    Ok(id)
}

/// Whether `process` is `ancestor`, or a descendant of it.
pub fn descends(process: u32, ancestor: u32) -> bool {
    let mut current = process;
    for _ in 0..16 {
        if current == ancestor {
            return true;
        }
        let Ok(status) = std::fs::read_to_string(format!("/proc/{current}/stat")) else {
            return false;
        };
        // The name can contain spaces and brackets. The parent is the second field after it.
        let parent = status
            .rsplit_once(')')
            .and_then(|(_, rest)| rest.split_whitespace().nth(1))
            .and_then(|text| text.parse().ok());
        match parent {
            Some(parent) if parent > 1 => current = parent,
            _ => return false,
        }
    }
    false
}
