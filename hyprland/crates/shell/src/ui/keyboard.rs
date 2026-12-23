//! Choose a keyboard layout.

use super::{
    frame::Width,
    picker::{self, Choice, Options, Picker, Shape},
};
use crate::{app::Msg, shell::Shell};
use atowm_hypr::Keyboard;
use atowm_i18n::tr;
use atowm_theme::Icon;
use gtk::prelude::*;
use std::rc::Rc;

/// Returns nothing after telling the user why there is no choice.
pub fn dialog(shell: &Shell, keyboards: &[Keyboard]) -> Option<adw::Dialog> {
    let keyboard = keyboards.iter().find(|keyboard| keyboard.main);
    let codes: Vec<String> = keyboard
        .map(|keyboard| keyboard.layout.split(',').map(|code| code.trim().to_owned()).collect())
        .unwrap_or_default();
    let (Some(keyboard), true) = (keyboard, codes.len() > 1) else {
        shell.send(Msg::Problem(
            tr!("There is only one keyboard layout"),
            tr!("Add another in the Hyprland input settings."),
        ));
        return None;
    };
    let source = shell.clone();
    let (active, name) = (keyboard.active_layout_index, keyboard.active_keymap.clone());
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Keyboard Layout"),
            placeholder: None,
            empty: String::new(),
            hints: vec![("↑↓", tr!("Select")), ("Enter", tr!("Apply")), ("Esc", tr!("Close"))],
            sections: false,
            entries: false,
            list: Box::new(move |_| {
                let codes = codes.iter().enumerate();
                codes
                    .map(|(index, code)| {
                        let active = index == active;
                        choice(&source, index, code, if active { &name } else { "" }, active)
                    })
                    .collect()
            }),
        },
    );
    picker.select(active as u32);
    Some(picker.dialog(shell, Width::Compact, Vec::new()))
}

fn choice(shell: &Shell, index: usize, code: &str, detail: &str, active: bool) -> Choice {
    let (drawn, sender) = (shell.clone(), shell.clone());
    let (name, detail) = (code.to_uppercase(), detail.to_owned());
    Choice {
        name: name.clone(),
        section: String::new(),
        shape: Shape::Line(Rc::new(move || {
            let row = picker::row(&drawn.icon(Icon::Keyboard), &name, &detail, "");
            if active {
                let line = row.downcast_ref::<gtk::Box>().expect("a row is a box");
                line.append(&drawn.icon(Icon::Complete));
            }
            row
        })),
        choose: Rc::new(move |_| {
            sender.send(Msg::Layout(index));
            sender.dismiss();
        }),
        remove: None,
    }
}
