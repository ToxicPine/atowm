//! Questions with a destructive answer.

use crate::{app::Msg, shell::Shell};
use adw::prelude::*;
use atowm_core::model::Task;
use atowm_i18n::{tr, trn};

/// Ask before something that cannot be undone. Only the button called `action` runs it.
pub fn ask(title: &str, detail: Option<&str>, action: &str, run: impl Fn() + 'static) -> adw::AlertDialog {
    let dialog = adw::AlertDialog::new(Some(title), detail);
    dialog.add_responses(&[("cancel", &tr!("Cancel")), ("act", action)]);
    dialog.set_response_appearance("act", adw::ResponseAppearance::Destructive);
    dialog.set_default_response(Some("cancel"));
    dialog.set_close_response("cancel");
    dialog.connect_response(Some("act"), move |_, _| run());
    dialog
}

pub fn close(shell: &Shell, task: &Task, windows: usize) -> adw::Dialog {
    let detail = (windows > 0)
        .then(|| trn!("Its open window will close.", "Its {n} open windows will close.", windows));
    let title = tr!("Close “{title}”?", title = task.title);
    let (shell, id) = (shell.clone(), task.id.clone());
    let run = move || shell.send(Msg::Close(id.clone()));
    ask(&title, detail.as_deref(), &tr!("Close Workspace"), run).upcast()
}
