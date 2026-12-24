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

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let source = shell.clone();
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Workspace History"),
            placeholder: Some(tr!("Search workspace history")),
            empty: tr!("No saved workspaces"),
            enter: tr!("Restore"),
            list: Box::new(move |query| {
                source.remembered.with(|saved| {
                    let found = saved.history.iter().filter(|it| picker::matches(&it.haystack(), query));
                    found.map(|launch| choice(&source, Rc::new(launch.clone()))).collect()
                })
            }),
            ..Options::default()
        },
    );
    let view = Rc::downgrade(&picker);
    let watch = shell.remembered.subscribe(move |saved| {
        let Some(picker) = view.upgrade() else { return };
        let empty = saved.history.is_empty();
        picker.when_empty(if empty { tr!("No saved workspaces") } else { tr!("No matching workspaces") });
        picker.refresh();
    });
    picker.dialog(shell, Width::Regular, vec![watch])
}

fn choice(shell: &Shell, launch: Rc<Launch>) -> Choice {
    let (drawn, sender, chosen) = (shell.clone(), shell.clone(), Rc::clone(&launch));
    let (remover, origin) = (shell.clone(), launch.origin.clone());
    let line = Choice::line(
        launch.origin.clone(),
        launch.title.clone(),
        move || workspace::saved(&drawn, &launch).upcast(),
        move |_| {
            sender.send(Msg::Restore(Box::new((*chosen).clone())));
            sender.dismiss();
        },
    );
    let remove = move || remover.send(Msg::ForgetLaunch(origin.clone()));
    Choice { remove: Some(Rc::new(remove)), ..line }
}
