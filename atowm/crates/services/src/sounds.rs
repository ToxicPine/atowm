//! Short sounds, such as that of a new message.

use crate::process::{self, Child};
use std::{
    cell::RefCell,
    path::{Path, PathBuf},
};

/// Below a folder for data.
const THEME: &str = "sounds/freedesktop/stereo";
const KINDS: [&str; 3] = ["oga", "ogg", "wav"];

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Sound {
    /// From the freedesktop.org sound theme.
    Named(String),
    File(PathBuf),
}

pub struct Sounds {
    folders: Vec<PathBuf>,
    playing: RefCell<Option<Child>>,
}

impl Sounds {
    /// `data` has the folders for data, the user's own first.
    pub fn new(data: &[PathBuf]) -> Self {
        Self { folders: data.iter().map(|folder| folder.join(THEME)).collect(), playing: RefCell::default() }
    }

    /// Play a sound. It ends the one before, which can be of any length.
    pub fn play(&self, sound: &Sound) {
        let file = match sound {
            Sound::File(file) => Some(file.clone()),
            Sound::Named(name) => find(&self.folders, name),
        };
        let Some(file) = file else {
            return tracing::info!(?sound, "there is no such sound");
        };
        let quiet = gio::SubprocessFlags::STDOUT_SILENCE | gio::SubprocessFlags::STDERR_SILENCE;
        let command = ["pw-play".as_ref(), "--media-role=Notification".as_ref(), file.as_os_str()];
        match process::spawn(&process::launcher(quiet), &command) {
            Ok(child) => drop(self.playing.replace(Some(child))),
            Err(error) => tracing::warn!(%error, "cannot play a sound"),
        }
    }
}

/// The file of a sound. Like `message-new-email`, a name goes from the general to the specific, and
/// a theme does not need to have the last part.
fn find(folders: &[PathBuf], name: &str) -> Option<PathBuf> {
    let safe = |character: char| character.is_ascii_alphanumeric() || "-_".contains(character);
    let mut name = Some(name).filter(|name| name.chars().all(safe) && !name.is_empty())?;
    loop {
        let file = |folder: &PathBuf| {
            KINDS.iter().map(|kind| folder.join(format!("{name}.{kind}"))).find(|file| Path::is_file(file))
        };
        if let Some(file) = folders.iter().find_map(file) {
            return Some(file);
        }
        name = name.rsplit_once('-')?.0;
    }
}
