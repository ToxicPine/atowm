//! Start applications in their own process group and learn when they exit.

use anyhow::{Context, Result};
use gtk::glib;
use std::{
    os::unix::process::CommandExt,
    path::Path,
    process::{Command, Stdio},
};

/// The login screen sets this to 1 when it animates.
pub const ARRIVAL: &str = "ATOWM_LOGIN_ANIMATION";

/// Variables that belong to the shell and would mislead its children.
const PRIVATE: [&str; 4] = ["ATOWM_THEME_PATH", "ATOWM_LOG", "GSK_RENDERER", ARRIVAL];

pub fn start(
    command: &[String],
    directory: &Path,
    environment: &[(&'static str, String)],
    without: &[&str],
    exited: impl FnOnce(u32) + 'static,
) -> Result<u32> {
    let (program, arguments) = command.split_first().context("There is nothing to run")?;
    let mut process = Command::new(program);
    process.args(arguments).current_dir(directory).env("PWD", directory);
    process.stdin(Stdio::null()).process_group(0);
    for name in PRIVATE.iter().chain(without) {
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

/// Ask a process group that [`start`] made to end, or force it to.
pub fn stop(leader: u32, force: bool) {
    use rustix::process::{Pid, Signal, kill_process_group};
    let signal = if force { Signal::KILL } else { Signal::TERM };
    if let Some(group) = i32::try_from(leader).ok().and_then(Pid::from_raw) {
        // It may have ended on its own.
        let _ = kill_process_group(group, signal);
    }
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
