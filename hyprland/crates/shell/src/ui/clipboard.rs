//! Earlier copies, to copy again.

use super::{
    frame::{MainAction, Width},
    picker::{Choice, Options, Picker, Shape},
    unfolding::{self, Entry},
};
use crate::shell::Shell;
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::clipboard::{Clip, Kind};
use gtk::{gdk, glib};
use std::rc::Rc;

/// None if the history is off.
pub fn dialog(shell: &Shell) -> Option<adw::Dialog> {
    if !shell.clipboard.works() {
        return None;
    }
    let source = shell.clone();
    let clear = MainAction::destructive(&tr!("Clear All"));
    clear.set_tooltip_text(Some("Ctrl+Shift+Del"));
    let picker = Picker::with_action(
        shell,
        Options {
            title: tr!("Clipboard"),
            placeholder: Some(tr!("Search clipboard")),
            empty: tr!("Nothing copied yet"),
            hints: vec![
                ("↑↓", tr!("Select")),
                ("Enter", tr!("Copy")),
                ("Tab", tr!("Actions")),
                ("Delete", tr!("Remove")),
                ("Esc", tr!("Close")),
            ],
            sections: false,
            entries: true,
            list: Box::new(move |query| {
                let clips = source.clipboard.board.get().clips.into_iter();
                clips
                    .filter(|clip| clip.matches(query, &kind(clip)))
                    .map(|clip| choice(&source, clip))
                    .collect()
            }),
        },
        Some(&clear),
    );

    let record = gtk::Switch::builder().active(!shell.clipboard.board.with(|board| board.paused)).build();
    let clipboard = shell.clipboard.clone();
    record.connect_active_notify(move |switch| clipboard.pause(!switch.is_active()));
    picker.page.switch(&record, &tr!("Save new copies"), "Ctrl+Shift+P");
    let (sender, root) = (shell.clone(), picker.root.downgrade());
    clear.connect_clicked(move |_| {
        if let Some(root) = root.upgrade() {
            confirm(&sender).present(Some(&root));
        }
    });

    let keys = gtk::EventControllerKey::new();
    keys.set_propagation_phase(gtk::PropagationPhase::Capture);
    let (switch, button) = (record.downgrade(), clear.downgrade());
    keys.connect_key_pressed(move |_, key, _, modifiers| {
        if !modifiers.contains(gdk::ModifierType::CONTROL_MASK | gdk::ModifierType::SHIFT_MASK) {
            return glib::Propagation::Proceed;
        }
        match (key, switch.upgrade(), button.upgrade()) {
            (gdk::Key::P, Some(switch), _) => switch.set_active(!switch.is_active()),
            (gdk::Key::Delete | gdk::Key::KP_Delete, _, Some(button)) => button.emit_clicked(),
            _ => return glib::Propagation::Proceed,
        }
        glib::Propagation::Stop
    });
    picker.root.add_controller(keys);

    let view = Rc::downgrade(&picker);
    let watch = shell.clipboard.board.subscribe(move |board| {
        let Some(picker) = view.upgrade() else { return };
        clear.set_sensitive(!board.clips.is_empty());
        picker.when_empty(&if board.clips.is_empty() {
            tr!("Nothing copied yet")
        } else {
            tr!("No matching copies")
        });
        picker.refresh();
    });
    Some(picker.dialog(shell, Width::Regular, vec![watch]))
}

fn confirm(shell: &Shell) -> adw::AlertDialog {
    let dialog = adw::AlertDialog::new(Some(&tr!("Clear the clipboard history?")), None);
    dialog.add_responses(&[("cancel", &tr!("Cancel")), ("clear", &tr!("Clear All"))]);
    dialog.set_response_appearance("clear", adw::ResponseAppearance::Destructive);
    dialog.set_default_response(Some("cancel"));
    dialog.set_close_response("cancel");
    let clipboard = shell.clipboard.clone();
    dialog.connect_response(Some("clear"), move |_, _| clipboard.clear());
    dialog
}

fn kind(clip: &Clip) -> String {
    match clip.kind {
        Kind::Link => tr!("Link"),
        Kind::Code => tr!("Code"),
        Kind::Text => tr!("Text"),
        Kind::Image => tr!("Image"),
    }
}

fn age(clip: &Clip) -> String {
    match clip.copied.elapsed().as_secs() {
        seconds @ 0..60 => tr!("{n}s ago", n = seconds),
        seconds => tr!("{n}m ago", n = seconds / 60),
    }
}

fn choice(shell: &Shell, clip: Rc<Clip>) -> Choice {
    let title = match clip.kind {
        Kind::Image => format!("{} × {}", clip.size.0, clip.size.1),
        _ => clip.title.trim().to_owned(),
    };
    let (sender, chosen) = (shell.clone(), Rc::clone(&clip));
    let (clipboard, id) = (shell.clipboard.clone(), clip.id);
    Choice {
        name: format!("{}, {title}", kind(&clip)),
        section: String::new(),
        shape: Shape::Entry(Rc::new(Entry {
            key: id,
            data: Rc::<Clip>::clone(&clip),
            source: kind(&clip),
            time: age(&clip),
            title,
            more: rest(&clip).is_some(),
            classes: if clip.kind == Kind::Code { vec!["code"] } else { Vec::new() },
            content: Box::new(move |clipped| content(&clip, clipped)),
            main: Some(tr!("Copy")),
            actions: Vec::new(),
            opened: None,
        })),
        choose: Rc::new(move |_| {
            sender.clipboard.restore(&chosen);
            sender.dismiss();
        }),
        remove: Some(Rc::new(move || clipboard.delete(id))),
    }
}

/// The lines after the first.
fn rest(clip: &Clip) -> Option<&str> {
    let (_, rest) = clip.text().trim_end().split_once('\n')?;
    Some(rest)
}

/// What the title does not show already.
fn content(clip: &Clip, clipped: bool) -> Option<gtk::Widget> {
    if clip.kind == Kind::Image {
        return Some(unfolding::picture(&clip.data, clip.size));
    }
    let text = if clipped { clip.text().trim_end() } else { rest(clip)? };
    Some(unfolding::text(text))
}
