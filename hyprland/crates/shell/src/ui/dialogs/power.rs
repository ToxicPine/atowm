//! Choose a power mode.

use crate::{
    app::Msg,
    shell::Shell,
    ui::kit::{
        frame::Width,
        picker::{self, Choice, Options, Picker},
    },
};
use atowm_i18n::tr;
use atowm_services::{Reading, power::Profile};
use atowm_theme::Icon;
use gtk::glib;

fn name(profile: Profile) -> String {
    match profile {
        Profile::Performance => tr!("Performance"),
        Profile::Balanced => tr!("Balanced"),
        Profile::PowerSaver => tr!("Power Saver"),
    }
}

/// Returns nothing after telling the user why there is no choice.
pub fn dialog(shell: &Shell) -> Option<adw::Dialog> {
    let profiles = match shell.power.state.get() {
        Reading::Ready(profiles) => profiles,
        other => {
            let detail = match other {
                Reading::Failed(reason) => reason,
                Reading::Unknown => tr!("The service has not answered yet. Try again in a moment."),
                _ => tr!("Start power-profiles-daemon to choose one."),
            };
            shell.send(Msg::Problem(tr!("Power modes are unavailable"), detail));
            return None;
        }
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
            enter: tr!("Apply"),
            list: Box::new(move |_| {
                order.iter().map(|profile| choice(&source, *profile, *profile == active)).collect()
            }),
            ..Options::default()
        },
    );
    picker.select(index as u32);
    Some(picker.dialog(shell, Width::Compact, Vec::new()))
}

fn choice(shell: &Shell, profile: Profile, active: bool) -> Choice {
    let (drawn, sender) = (shell.clone(), shell.clone());
    Choice::line(
        profile.icon(),
        name(profile),
        move || {
            let image = gtk::Image::from_icon_name(profile.icon());
            picker::row(&image, &name(profile), "", active.then(|| drawn.icon(Icon::Complete)))
        },
        move |_| {
            let shell = sender.clone();
            glib::spawn_future_local(async move {
                if let Err(error) = shell.power.select(profile).await {
                    shell.report(tr!("Cannot change the power mode"), &error);
                }
            });
            sender.dismiss();
        },
    )
}
