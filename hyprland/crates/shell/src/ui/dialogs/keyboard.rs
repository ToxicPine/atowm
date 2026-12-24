//! Choose a keyboard layout.

use crate::{
    app::Msg,
    shell::Shell,
    ui::kit::{
        frame::Width,
        picker::{self, Choice, Options, Picker},
    },
};
use atowm_hypr::Keyboard;
use atowm_i18n::tr;
use atowm_theme::Icon;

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
            enter: tr!("Apply"),
            list: Box::new(move |_| {
                let codes = codes.iter().enumerate();
                codes
                    .map(|(index, code)| {
                        let active = index == active;
                        choice(&source, index, code, if active { &name } else { "" }, active)
                    })
                    .collect()
            }),
            ..Options::default()
        },
    );
    picker.select(active as u32);
    Some(picker.dialog(shell, Width::Compact, Vec::new()))
}

fn choice(shell: &Shell, index: usize, code: &str, detail: &str, active: bool) -> Choice {
    let (drawn, sender) = (shell.clone(), shell.clone());
    let (name, detail) = (code.to_uppercase(), detail.to_owned());
    Choice::line(
        index.to_string(),
        name.clone(),
        move || {
            let chosen = active.then(|| drawn.icon(Icon::Complete));
            picker::row(&drawn.icon(Icon::Keyboard), &name, &detail, chosen)
        },
        move |_| {
            sender.send(Msg::Layout(index));
            sender.dismiss();
        },
    )
}
