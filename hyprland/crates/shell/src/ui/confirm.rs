//! Questions with a destructive answer.

use crate::{app::Msg, shell::Shell};
use adw::prelude::*;
use atowm_core::model::Task;
use atowm_i18n::{tr, trn};

pub fn close(shell: &Shell, task: &Task, windows: usize) -> adw::Dialog {
    let detail = if windows == 0 {
        tr!("It has no open windows.")
    } else {
        trn!("Its open window will close.", "Its {n} open windows will close.", windows)
    };
    let dialog = adw::AlertDialog::new(Some(&tr!("Close “{title}”?", title = task.title)), Some(&detail));
    dialog.add_responses(&[("cancel", &tr!("Cancel")), ("close", &tr!("Close Workspace"))]);
    dialog.set_response_appearance("close", adw::ResponseAppearance::Destructive);
    dialog.set_default_response(Some("cancel"));
    dialog.set_close_response("cancel");
    let (shell, id) = (shell.clone(), task.id.clone());
    dialog.connect_response(Some("close"), move |_, _| shell.send(Msg::Close(id.clone())));
    dialog.upcast()
}
