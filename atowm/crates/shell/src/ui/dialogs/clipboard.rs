//! Earlier copies, to copy again.

use crate::{
    shell::Shell,
    ui::kit::{
        confirm,
        frame::{MainAction, Width},
        on_key,
        picker::{Choice, Options, Picker, Shape},
        unfolding::{self, Entry},
    },
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::{
    Reading,
    clipboard::{Clip, Kind},
};
use std::rc::Rc;

/// None unless the history works.
pub fn dialog(shell: &Shell) -> Option<adw::Dialog> {
    let paused = shell.clipboard.board.with(|board| board.ready().map(|board| board.paused))?;
    let source = shell.clone();
    let clear = MainAction::destructive(&tr!("Clear All"));
    let picker = Picker::with_action(
        shell,
        Options {
            title: tr!("Clipboard"),
            placeholder: Some(tr!("Search clipboard")),
            empty: tr!("Nothing copied yet"),
            enter: tr!("Copy"),
            entries: true,
            list: Box::new(move |query| {
                let board = source.clipboard.board.get();
                let clips = board.ready().map(|board| board.clips.clone()).unwrap_or_default();
                clips
                    .into_iter()
                    .filter(|clip| clip.matches(query, &kind(clip)))
                    .map(|clip| choice(&source, clip))
                    .collect()
            }),
            ..Options::default()
        },
        Some(&clear),
    );

    let record = gtk::Switch::builder().active(!paused).build();
    let clipboard = shell.clipboard.clone();
    record.connect_active_notify(move |switch| clipboard.pause(!switch.is_active()));
    picker.page.switch(&record, &tr!("Save new copies"), "Ctrl+Shift+P");
    let switch = record.downgrade();
    on_key(&picker.page.root, "<Control><Shift>p", move || {
        if let Some(switch) = switch.upgrade() {
            switch.set_active(!switch.is_active());
        }
    });
    let clipboard = shell.clipboard.clone();
    clear.connect_clicked(move |button| {
        let clipboard = clipboard.clone();
        let run = move || clipboard.clear();
        let question = tr!("Clear the clipboard history?");
        confirm::ask(&question, None, &tr!("Clear All"), run).present(Some(button));
    });
    clear.on_delete(&picker.page.root);

    let view = Rc::downgrade(&picker);
    let watch = shell.clipboard.board.subscribe(move |board| {
        let Some(picker) = view.upgrade() else { return };
        let empty = board.ready().is_none_or(|board| board.clips.is_empty());
        clear.set_sensitive(!empty);
        record.set_sensitive(board.ready().is_some());
        picker.when_empty(match board {
            Reading::Failed(_) => tr!("The clipboard history stopped"),
            _ if empty => tr!("Nothing copied yet"),
            _ => tr!("No matching copies"),
        });
        picker.refresh();
    });
    Some(picker.dialog(shell, Width::Regular, vec![watch]))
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
        key: id.to_string(),
        name: format!("{}, {title}", kind(&clip)),
        section: String::new(),
        shape: Shape::Entry(Rc::new(Entry {
            icon: None,
            data: Rc::<Clip>::clone(&clip),
            source: kind(&clip),
            time: age(&clip),
            title,
            heading: false,
            more: rest(&clip).is_some(),
            classes: if clip.kind == Kind::Code { vec!["clip", "code"] } else { vec!["clip"] },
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
