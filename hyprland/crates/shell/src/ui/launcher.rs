//! Search the installed applications.

use super::{
    frame::Width,
    picker::{self, Choice, Options, Picker},
};
use crate::{app::Msg, apps::App, shell::Shell};
use atowm_i18n::tr;
use atowm_theme::Icon;
use std::rc::Rc;

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let source = shell.clone();
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Applications"),
            placeholder: Some(tr!("Search applications")),
            empty: tr!("No matching applications"),
            hints: vec![("↑↓", tr!("Select")), ("Enter", tr!("Open")), ("Esc", tr!("Close"))],
            list: Box::new(move |query| {
                let query = query.to_lowercase();
                let mut found: Vec<_> = source.apps.list.with(|apps| {
                    apps.iter().filter_map(|app| Some((app.rank(&query)?, Rc::clone(app)))).collect()
                });
                // The list is already in alphabetical order, which a stable sort keeps.
                found.sort_by_key(|(rank, _)| *rank);
                found.into_iter().map(|(_, app)| choice(&source, app)).collect()
            }),
        },
    );
    let watch = shell.apps.list.subscribe(picker.refresher());
    picker.dialog(shell, Width::Regular, vec![watch])
}

fn choice(shell: &Shell, app: Rc<App>) -> Choice {
    let (sender, chosen, drawn) = (shell.clone(), Rc::clone(&app), shell.clone());
    Choice {
        name: app.name.clone(),
        draw: Rc::new(move || {
            let image = match &app.icon {
                Some(icon) => gtk::Image::from_gicon(icon),
                None => drawn.icon(Icon::Application),
            };
            image.set_pixel_size(32);
            picker::row(&image, &app.name, &app.description, "")
        }),
        choose: Rc::new(move |_| {
            match chosen.command() {
                Some(command) => sender.send(Msg::Launch(command)),
                None => sender.send(Msg::Problem(
                    tr!("Cannot open {name}", name = chosen.name),
                    tr!("Its desktop entry has no command."),
                )),
            }
            sender.dismiss();
        }),
        remove: None,
    }
}
