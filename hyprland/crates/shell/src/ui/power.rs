//! Choose a power mode.

use super::{
    frame::Width,
    picker::{self, Choice, Options, Picker},
};
use crate::{app::Msg, shell::Shell};
use atowm_i18n::tr;
use atowm_services::power::{Profile, Profiles};
use atowm_theme::Icon;
use gtk::glib;
use std::rc::Rc;

fn name(profile: Profile) -> String {
    match profile {
        Profile::Performance => tr!("Performance"),
        Profile::Balanced => tr!("Balanced"),
        Profile::PowerSaver => tr!("Power Saver"),
    }
}

fn detail(profile: Profile, profiles: &Profiles) -> String {
    match profile {
        Profile::Performance if profiles.degraded => tr!("Limited by the hardware at the moment"),
        Profile::Performance => tr!("Uses more power"),
        Profile::Balanced => tr!("Suits everyday work"),
        Profile::PowerSaver => tr!("Extends battery life"),
    }
}

/// Returns nothing after telling the user why there is no choice.
pub fn dialog(shell: &Shell) -> Option<adw::Dialog> {
    let Some(profiles) = shell.power.state.get().ready().cloned() else {
        shell.send(Msg::Problem(
            tr!("Power modes are unavailable"),
            tr!("Start power-profiles-daemon to choose one."),
        ));
        return None;
    };
    let source = shell.clone();
    let active = profiles.active;
    let mut order = profiles.available.clone();
    order.reverse();
    let index = order.iter().position(|profile| *profile == active).unwrap_or(0);
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Power Mode"),
            placeholder: None,
            empty: String::new(),
            hints: vec![("↑↓", tr!("Select")), ("Enter", tr!("Apply")), ("Esc", tr!("Close"))],
            sections: false,
            list: Box::new(move |_| {
                order.iter().map(|profile| choice(&source, *profile, &profiles)).collect()
            }),
        },
    );
    picker.select(index as u32);
    Some(picker.dialog(shell, Width::Compact, Vec::new()))
}

fn choice(shell: &Shell, profile: Profile, profiles: &Profiles) -> Choice {
    let (drawn, sender) = (shell.clone(), shell.clone());
    let (detail, active) = (detail(profile, profiles), profiles.active == profile);
    Choice {
        name: name(profile),
        section: String::new(),
        draw: Rc::new(move || {
            let image = gtk::Image::from_icon_name(profile.icon());
            let row = picker::row(&image, &name(profile), &detail, "");
            if active {
                use gtk::prelude::*;
                let line = row.downcast_ref::<gtk::Box>().expect("a row is a box");
                line.append(&drawn.icon(Icon::Complete));
            }
            row
        }),
        choose: Rc::new(move |_| {
            let shell = sender.clone();
            glib::spawn_future_local(async move {
                if let Err(error) = shell.power.select(profile).await {
                    shell.send(Msg::Problem(tr!("Cannot change the power mode"), error.to_string()));
                }
            });
            sender.dismiss();
        }),
        remove: None,
    }
}
