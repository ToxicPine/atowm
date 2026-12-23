//! Earlier copies, to copy again.

use super::{
    frame::{MainAction, Width},
    label,
    picker::{self, Choice, Options, Picker},
};
use crate::shell::Shell;
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::clipboard::{Clip, Kind};
use atowm_theme::Icon;
use gtk::{gdk, glib};
use std::{cell::RefCell, rc::Rc};

const PREVIEW_LINES: i32 = 4;
const PREVIEW_HEIGHT: i32 = 112;
/// Enough for the lines of a preview, without laying out a whole log.
const PREVIEW_TEXT: usize = 1024;

/// None if the history is off.
pub fn dialog(shell: &Shell) -> Option<adw::Dialog> {
    if !shell.clipboard.works() {
        return None;
    }
    let (source, shown) = (shell.clone(), Rc::new(RefCell::new(Vec::<Rc<Clip>>::new())));
    let found = Rc::clone(&shown);
    let clear = MainAction::for_list(&tr!("Clear All"));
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
                ("Delete", tr!("Remove")),
                ("Esc", tr!("Close")),
            ],
            sections: false,
            list: Box::new(move |query| {
                let clips = source.clipboard.board.get().clips.into_iter();
                *found.borrow_mut() = clips.filter(|clip| clip.matches(query, &kind(clip))).collect();
                found.borrow().iter().map(|clip| choice(&source, clip)).collect()
            }),
        },
        Some(&clear),
    );

    let preview = gtk::Box::builder().css_classes(["picker-preview", "card"]).visible(false).build();
    picker.append(&preview);
    let clips = Rc::clone(&shown);
    picker.on_select(move |index| {
        while let Some(child) = preview.first_child() {
            preview.remove(&child);
        }
        let content = clips.borrow().get(index as usize).and_then(|clip| content(clip));
        preview.set_visible(content.is_some());
        if let Some(content) = content {
            preview.append(&content);
        }
    });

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

fn choice(shell: &Shell, clip: &Rc<Clip>) -> Choice {
    let title = match clip.kind {
        Kind::Image => tr!("Image, {width} × {height}", width = clip.size.0, height = clip.size.1),
        _ => clip.title.trim().to_owned(),
    };
    let (drawn, shown, name) = (shell.clone(), Rc::clone(clip), title.clone());
    let (sender, chosen) = (shell.clone(), Rc::clone(clip));
    let (clipboard, id) = (shell.clipboard.clone(), clip.id);
    Choice {
        name: title,
        section: String::new(),
        draw: Rc::new(move || {
            let icon = match shown.kind {
                Kind::Link => Icon::Link,
                Kind::Code => Icon::Terminal,
                Kind::Text => Icon::Text,
                Kind::Image => Icon::Image,
            };
            let detail = format!("{} · {}", kind(&shown), age(&shown));
            picker::row(&drawn.icon(icon), &name, &detail, "")
        }),
        choose: Rc::new(move |_| {
            sender.clipboard.restore(&chosen);
            sender.dismiss();
        }),
        remove: Some(Rc::new(move || clipboard.delete(id))),
    }
}

/// What a row does not show already.
fn content(clip: &Clip) -> Option<gtk::Widget> {
    if clip.kind == Kind::Image {
        let texture = gdk::Texture::from_bytes(&clip.data).ok()?;
        let picture = gtk::Picture::for_paintable(&texture);
        picture.set_content_fit(gtk::ContentFit::ScaleDown);
        picture.set_halign(gtk::Align::Start);
        let clamp = adw::Clamp::builder().orientation(gtk::Orientation::Vertical).child(&picture).build();
        clamp.set_maximum_size(PREVIEW_HEIGHT);
        clamp.set_tightening_threshold(PREVIEW_HEIGHT);
        return Some(clamp.upcast());
    }
    let text = clip.text().trim_end();
    if text.lines().count() < 2 && text.chars().count() < 60 {
        return None;
    }
    let end = text.char_indices().nth(PREVIEW_TEXT).map_or(text.len(), |(at, _)| at);
    let body =
        label(&text[..end], if clip.kind == Kind::Code { &["monospace", "caption"] } else { &["caption"] });
    body.set_wrap(true);
    body.set_wrap_mode(gtk::pango::WrapMode::WordChar);
    body.set_lines(PREVIEW_LINES);
    body.set_hexpand(true);
    Some(body.upcast())
}
