//! Skydive in the top bar, in the shortcut list and on the keyboard.

use super::bar::{self, Room};
use crate::{
    shell::Shell,
    ui::kit::{label, set_class},
};
use atowm_hypr::{Hyprland, quote};
use atowm_i18n::tr;
use atowm_services::{
    State, Subscription,
    waterfall::{Microphone, Phase, Status, Step},
};
use atowm_theme::Icon;
use gtk::{glib, prelude::*};
use std::cell::RefCell;

/// The name of this integration in the settings' `statusItems`.
pub const ITEM: &str = "waterfall";

/// A shortcut that the user chose in Waterfall: its GTK name, ours and Hyprland's. Only these
/// reach the compositor.
const PROMPT: [(&str, &str, &str); 3] = [
    ("<Super><Shift>k", "Super+Shift+K", "SUPER + SHIFT + K"),
    ("<Super><Shift>Return", "Super+Shift+Enter", "SUPER + SHIFT + Return"),
    ("<Control><Alt>k", "Ctrl+Alt+K", "CTRL + ALT + K"),
];

pub fn enabled(shell: &Shell) -> bool {
    shell.settings.status_items.iter().any(|item| item == ITEM)
}

fn name(phase: Phase) -> String {
    match phase {
        Phase::Offline => tr!("Offline"),
        Phase::Checking => tr!("Checking"),
        Phase::SignedOut => tr!("Login"),
        Phase::Idle => tr!("Idle"),
        Phase::Listening => tr!("Listening"),
        Phase::Connecting => tr!("Connecting"),
        Phase::Sharing => tr!("Skydiving"),
        Phase::Stopping => tr!("Stopping"),
        Phase::Blocked => tr!("Blocked"),
        Phase::Unavailable => tr!("Unavailable"),
    }
}

fn tone(phase: Phase) -> &'static str {
    match phase {
        Phase::Offline | Phase::Checking | Phase::SignedOut | Phase::Idle => "idle",
        Phase::Listening | Phase::Connecting | Phase::Stopping => "pending",
        Phase::Sharing => "live",
        Phase::Blocked | Phase::Unavailable => "warning",
    }
}

fn describe(status: &Status) -> String {
    let mut detail = match status.step {
        _ if status.phase == Phase::Offline => name(status.phase),
        Some(Step::Start) => tr!("Start sharing with control"),
        Some(Step::Stop) => tr!("Stop sharing"),
        Some(Step::SignIn) => tr!("Sign in with ChatGPT"),
        Some(Step::Settings) if status.phase == Phase::SignedOut => tr!("Finish signing in"),
        Some(Step::Settings) => tr!("Open its preferences"),
        None => name(status.phase),
    };
    if status.attached {
        detail = format!("{detail}  ·  {}", tr!("A program is connected"));
    }
    let microphone = match status.microphone {
        Some(Microphone::Muted) => tr!("Its microphone is muted"),
        Some(Microphone::Open) => tr!("Its microphone is on"),
        Some(Microphone::Disabled) => tr!("Its microphone is off"),
        None => return format!("Skydive  ·  {detail}"),
    };
    format!("Skydive  ·  {detail}\n{microphone}")
}

/// The state in a word. Without room for one, the word is in the tooltip.
pub fn button(shell: &Shell, room: &State<Room>) -> (gtk::Button, [Subscription; 2]) {
    let text = label("", &[]);
    // One word, which says nothing once it is cut.
    text.set_ellipsize(gtk::pango::EllipsizeMode::None);
    let picture = shell.icon(Icon::Sharing);
    let muted = shell.icon(Icon::MicrophoneMuted);
    let button = gtk::Button::builder()
        .css_classes(["flat", "bar-item", "skydive"])
        .focusable(false)
        .child(&bar::line(&[picture.upcast_ref(), text.upcast_ref(), muted.upcast_ref()]))
        .build();
    let clicked = shell.clone();
    button.connect_clicked(move |_| clicked.waterfall.activate());
    let word = text.clone();
    let fit = room.subscribe(move |room| {
        word.set_visible(room.names);
        picture.set_visible(!room.names);
    });
    let (root, themed) = (button.clone(), shell.clone());
    let state = shell.waterfall.status.subscribe(move |status| {
        text.set_text(&name(status.phase));
        muted.set_visible(status.microphone == Some(Microphone::Muted));
        for class in ["idle", "pending", "live", "warning"] {
            set_class(&root, class, class == tone(status.phase));
        }
        root.set_sensitive(status.step.is_some());
        bar::describe(&themed, &root, "", &describe(status));
    });
    (button, [state, fit])
}

/// The entry of [`PROMPT`] to use now.
fn prompt(shell: &Shell) -> Option<(&'static str, &'static str)> {
    let wanted = shell.waterfall.status.with(|status| status.prompt.clone())?;
    let (_, label, chord) = PROMPT.into_iter().find(|(name, ..)| *name == wanted)?;
    // A preference of another program never takes a shortcut away from the desktop.
    let taken = shell.keys.0.values().flatten().any(|key| key == label);
    (!taken).then_some((label, chord))
}

/// Shortcuts as labels, with what they do.
pub fn shortcuts(shell: &Shell) -> Vec<(&'static str, String)> {
    let mut rows = vec![
        ("Super+Shift+G", tr!("Start or stop sharing")),
        ("Super+Shift+X", tr!("Stop at once and revoke control")),
        ("Super+Shift+M", tr!("Mute or unmute its microphone")),
        ("Super+Shift+,", tr!("Preferences")),
    ];
    rows.extend(prompt(shell).map(|(label, _)| (label, tr!("Send a prompt"))));
    rows
}

/// Keeps the prompt's shortcut bound while the provider runs.
pub struct PromptKey {
    hyprland: Hyprland,
    bound: RefCell<Option<&'static str>>,
}

impl PromptKey {
    pub fn new(hyprland: Hyprland) -> Self {
        Self { hyprland, bound: RefCell::default() }
    }

    /// Hyprland drops the binding when it reads its configuration again.
    pub fn forget(&self) {
        self.bound.take();
    }

    pub fn sync(&self, shell: &Shell) {
        let wanted = prompt(shell).map(|(_, chord)| chord);
        let bound = self.bound.replace(wanted);
        if bound == wanted {
            return;
        }
        let mut code = String::new();
        if let Some(chord) = bound {
            code += &format!("hl.unbind({}) ", quote(chord));
        }
        if let Some(chord) = wanted {
            code += &format!("hl.bind({}, hl.dsp.exec_cmd(\"waterfall command\"))", quote(chord));
        }
        let hyprland = self.hyprland.clone();
        glib::spawn_future_local(async move {
            if let Err(error) = hyprland.eval(&code).await {
                tracing::warn!(%error, "cannot change Waterfall's prompt shortcut");
            }
        });
    }
}
