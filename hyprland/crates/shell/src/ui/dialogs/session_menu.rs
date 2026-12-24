//! Suspend, log out, restart and power off.

use crate::{
    app::Msg,
    shell::Shell,
    ui::kit::{
        confirm,
        frame::Width,
        picker::{self, Choice, Options, Picker},
    },
};
use atowm_i18n::tr;
use atowm_services::session::PowerAction;
use atowm_theme::Icon;

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let source = shell.clone();
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Power and Session"),
            enter: tr!("Continue"),
            list: Box::new(move |_| {
                let mut list = Vec::new();
                let mut add = |icon, title, question| list.push(choice(&source, icon, title, question));
                let can = |action| source.login.available.with(|list| list.contains(&action));
                if can(PowerAction::Suspend) {
                    add(Icon::Suspend, tr!("Suspend"), (Leave::Power(PowerAction::Suspend), None));
                }
                let (leave, question) = if source.settings.nested {
                    (tr!("Close This Desktop"), tr!("Close this desktop?"))
                } else {
                    (tr!("Log Out"), tr!("Log out?"))
                };
                add(Icon::LogOut, leave, (Leave::LogOut, Some(question)));
                if can(PowerAction::Restart) {
                    let question = Some(tr!("Restart?"));
                    add(Icon::Restart, tr!("Restart"), (Leave::Power(PowerAction::Restart), question));
                }
                if can(PowerAction::PowerOff) {
                    let question = Some(tr!("Power off?"));
                    add(Icon::PowerOff, tr!("Power Off"), (Leave::Power(PowerAction::PowerOff), question));
                }
                list
            }),
            ..Options::default()
        },
    );
    picker.dialog(shell, Width::Compact, Vec::new())
}

/// What ends or suspends the session.
#[derive(Clone, Copy, Debug)]
enum Leave {
    LogOut,
    Power(PowerAction),
}

impl Leave {
    fn send(self, shell: &Shell) {
        shell.send(match self {
            Self::LogOut => Msg::LogOut,
            Self::Power(action) => Msg::Power(action),
        });
    }
}

/// Everything that closes applications asks its question first.
fn choice(shell: &Shell, icon: Icon, title: String, (leave, question): (Leave, Option<String>)) -> Choice {
    let (drawn, sender, name) = (shell.clone(), shell.clone(), title.clone());
    Choice::line(
        title.clone(),
        title.clone(),
        move || picker::row(&drawn.icon(icon), &title, "", picker::NOTHING),
        move |_| match &question {
            Some(question) => {
                let shell = sender.clone();
                let dialog = confirm::ask(question, None, &name, move || leave.send(&shell));
                sender.send(Msg::Confirm(dialog));
            }
            None => {
                sender.dismiss();
                leave.send(&sender);
            }
        },
    )
}
