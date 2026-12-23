//! Search the installed applications, and those of an SSH workspace's server.

use super::{
    frame::Width,
    picker::{self, Choice, Options, Picker, Shape},
    pictures,
};
use crate::{app::Msg, apps::App, server::explain, shell::Shell};
use atowm_i18n::tr;
use atowm_services::{
    remote::RemoteApp,
    ssh::{Connection, Menu},
};
use atowm_theme::Icon;
use std::{cell::RefCell, rc::Rc};

const PICTURE: i32 = 32;

/// Where applications open.
struct Place {
    shell: Shell,
    task: String,
    server: Option<Rc<Connection>>,
    /// The server's applications. An outage leaves them in an open launcher.
    remote: RefCell<Vec<Rc<RemoteApp>>>,
}

enum Found {
    Here(Rc<App>),
    There(Rc<RemoteApp>),
}

/// None without a workspace to open anything in.
pub fn dialog(shell: &Shell) -> Option<adw::Dialog> {
    let entry = shell.view.with(|view| view.entries.iter().find(|entry| entry.focused).cloned())?;
    let target = entry.task.remote();
    let place = Rc::new(Place {
        shell: shell.clone(),
        task: entry.task.id.clone(),
        server: target.as_ref().and_then(|target| shell.remotes.get(target)),
        remote: RefCell::default(),
    });
    let source = Rc::clone(&place);
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Applications"),
            placeholder: Some(tr!("Search applications")),
            empty: tr!("No matching applications"),
            hints: vec![("↑↓", tr!("Select")), ("Enter", tr!("Open")), ("Esc", tr!("Close"))],
            sections: false,
            entries: false,
            list: Box::new(move |query| {
                let query = query.to_lowercase();
                let on_server = target.is_some();
                let mut found: Vec<(u8, gtk::glib::GString, Found)> = source.shell.apps.list.with(|apps| {
                    let usable = apps.iter().filter(|app| !on_server || app.works_remotely());
                    usable
                        .filter_map(|app| {
                            Some((
                                app.rank(&query)?,
                                gtk::glib::casefold(&app.name),
                                Found::Here(app.clone()),
                            ))
                        })
                        .collect()
                });
                found.extend(source.remote.borrow().iter().filter_map(|app| {
                    let rank = crate::apps::rank(&app.name, &app.search, &query)?;
                    Some((rank, gtk::glib::casefold(&app.name), Found::There(app.clone())))
                }));
                found.sort_by(|a, b| (a.0, &a.1).cmp(&(b.0, &b.1)));
                let rows = found.into_iter().map(|(_, _, app)| match app {
                    Found::Here(app) => source.local(app, on_server),
                    Found::There(app) => source.remote(app),
                });
                rows.collect()
            }),
        },
    );
    let mut watches = vec![shell.apps.list.subscribe(picker.refresher())];
    if let Some(server) = place.server.clone() {
        let refresh = picker.refresher();
        watches.push(server.menu.subscribe(move |menu| {
            if let Menu::Ready(apps) = menu {
                *place.remote.borrow_mut() = apps.clone();
                refresh(menu);
            }
        }));
    }
    Some(picker.dialog(shell, Width::Regular, watches))
}

impl Place {
    fn local(&self, app: Rc<App>, on_server: bool) -> Choice {
        let (sender, chosen, drawn, task) =
            (self.shell.clone(), Rc::clone(&app), self.shell.clone(), self.task.clone());
        Choice {
            name: app.name.clone(),
            section: String::new(),
            shape: Shape::Line(Rc::new(move || {
                let image = match &app.icon {
                    Some(icon) => gtk::Image::from_gicon(icon),
                    None => drawn.icon(Icon::Application),
                };
                image.set_pixel_size(PICTURE);
                let detail = match on_server {
                    true => tr!("This computer · {detail}", detail = app.description),
                    false => app.description.clone(),
                };
                picker::row(&image, &app.name, &detail, "")
            })),
            choose: Rc::new(move |_| {
                match chosen.command() {
                    Some(command) => {
                        sender.send(Msg::Launch { task: task.clone(), command, folder: chosen.folder() })
                    }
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

    fn remote(&self, app: Rc<RemoteApp>) -> Choice {
        let (sender, chosen, drawn, task) =
            (self.shell.clone(), Rc::clone(&app), self.shell.clone(), self.task.clone());
        let (server, link) = (self.server.clone(), self.server.clone());
        Choice {
            name: app.name.clone(),
            section: String::new(),
            shape: Shape::Line(Rc::new(move || {
                let image = drawn.icon(Icon::Display);
                image.set_pixel_size(PICTURE);
                if let (Some(server), Some(key)) = (&server, &app.icon) {
                    pictures::follow(&image, server, key, PICTURE);
                }
                picker::row(&image, &app.name, &tr!("On the server · {detail}", detail = app.detail), "")
            })),
            choose: Rc::new(move |_| {
                let reason = match link.as_ref().map(|server| server.menu.get()) {
                    Some(Menu::Ready(_)) => None,
                    Some(Menu::Failed(problem)) => Some(explain(&problem, "atowm-remote")),
                    Some(Menu::Checking) | None => {
                        Some(tr!("The server is not connected yet. Try again shortly."))
                    }
                };
                if let Some(reason) = reason {
                    let title = tr!("Cannot open {name}", name = chosen.name);
                    return sender.send(Msg::Problem(title, reason));
                }
                sender.send(Msg::LaunchRemote {
                    task: task.clone(),
                    desktop: chosen.desktop.clone(),
                    name: chosen.name.clone(),
                });
                sender.dismiss();
            }),
            remove: None,
        }
    }
}
