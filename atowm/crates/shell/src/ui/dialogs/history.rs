//! Search the saved launches.

use crate::{
    app::Msg,
    shell::Shell,
    ui::kit::{
        frame::Width,
        picker::{self, Choice, Options, Picker},
        workspace,
    },
};
use adw::prelude::*;
use atowm_core::model::Launch;
use atowm_i18n::tr;
use std::rc::Rc;

pub fn dialog(shell: &Shell, history: &[Launch]) -> adw::Dialog {
    let source = shell.clone();
    let entries: Vec<(String, Rc<Launch>)> =
        history.iter().map(|launch| (launch.haystack(), Rc::new(launch.clone()))).collect();
    let empty = if entries.is_empty() { tr!("No saved workspaces") } else { tr!("No matching workspaces") };
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Workspace History"),
            placeholder: Some(tr!("Search workspace history")),
            empty,
            enter: tr!("Restore"),
            list: Box::new(move |query| {
                let found = entries.iter().filter(|(haystack, _)| picker::matches(haystack, query));
                found.map(|(_, launch)| choice(&source, Rc::clone(launch))).collect()
            }),
            ..Options::default()
        },
    );
    picker.dialog(shell, Width::Regular, Vec::new())
}

fn choice(shell: &Shell, launch: Rc<Launch>) -> Choice {
    let (drawn, sender, chosen) = (shell.clone(), shell.clone(), Rc::clone(&launch));
    Choice::line(
        launch.origin.clone(),
        launch.title.clone(),
        move || workspace::saved(&drawn, &launch).upcast(),
        move |_| {
            sender.send(Msg::Restore(Box::new((*chosen).clone())));
            sender.dismiss();
        },
    )
}
