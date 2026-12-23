//! Suspend, log out, restart and power off.

use super::{
    frame::Width,
    picker::{self, Choice, Options, Picker, Shape},
};
use crate::{app::Msg, shell::Shell};
use atowm_i18n::tr;
use atowm_services::session::PowerAction;
use atowm_theme::Icon;
use std::rc::Rc;

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let source = shell.clone();
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Power and Session"),
            placeholder: None,
            empty: String::new(),
            hints: vec![("↑↓", tr!("Select")), ("Enter", tr!("Confirm")), ("Esc", tr!("Close"))],
            sections: false,
            entries: false,
            list: Box::new(move |_| {
                let can = |action| source.login.available.with(|list| list.contains(&action));
                let choice = |icon, title, make: fn() -> Msg| choice(&source, icon, title, make);
                let mut list = Vec::new();
                if can(PowerAction::Suspend) {
                    list.push(choice(Icon::Suspend, tr!("Suspend"), || Msg::Power(PowerAction::Suspend)));
                }
                let leave = if source.settings.nested { tr!("Close This Desktop") } else { tr!("Log Out") };
                list.push(choice(Icon::LogOut, leave, || Msg::LogOut));
                if can(PowerAction::Restart) {
                    list.push(choice(Icon::Restart, tr!("Restart"), || Msg::Power(PowerAction::Restart)));
                }
                if can(PowerAction::PowerOff) {
                    list.push(choice(Icon::PowerOff, tr!("Power Off"), || Msg::Power(PowerAction::PowerOff)));
                }
                list
            }),
        },
    );
    picker.dialog(shell, Width::Compact, Vec::new())
}

fn choice(shell: &Shell, icon: Icon, title: String, make: fn() -> Msg) -> Choice {
    let (drawn, sender, name) = (shell.clone(), shell.clone(), title.clone());
    Choice {
        name,
        section: String::new(),
        shape: Shape::Line(Rc::new(move || picker::row(&drawn.icon(icon), &title, "", ""))),
        choose: Rc::new(move |_| {
            sender.dismiss();
            sender.send(make());
        }),
        remove: None,
    }
}
