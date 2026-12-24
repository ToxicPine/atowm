//! Skydive's sharing status, from the Waterfall provider on the session bus.

use crate::State;
use gio::prelude::*;
use std::{cell::RefCell, rc::Rc};

const NAME: &str = "io.github.ToxicPine.Waterfall";
const PATH: &str = "/io/github/ToxicPine/Waterfall";

/// Text from the bus is never shown. Anything unexpected is `Unavailable`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Phase {
    /// The provider is not running.
    #[default]
    Offline,
    Checking,
    SignedOut,
    Idle,
    Listening,
    Connecting,
    Sharing,
    Stopping,
    Blocked,
    Unavailable,
}

impl Phase {
    fn parse(text: &str) -> Self {
        match text {
            "checking" => Self::Checking,
            "signed-out" => Self::SignedOut,
            "idle" => Self::Idle,
            "listening" => Self::Listening,
            "connecting" => Self::Connecting,
            "sharing" => Self::Sharing,
            "stopping" => Self::Stopping,
            "blocked" => Self::Blocked,
            _ => Self::Unavailable,
        }
    }

    /// What a click does, in order of preference. The directions stay safe if another monitor
    /// acts on the same status.
    fn actions(self) -> &'static [Step] {
        match self {
            Self::Idle | Self::Listening => &[Step::Start],
            Self::Sharing => &[Step::Stop],
            // A pending device code is in the settings.
            Self::SignedOut => &[Step::SignIn, Step::Settings],
            Self::Blocked | Self::Unavailable => &[Step::Settings],
            Self::Offline | Self::Checking | Self::Connecting | Self::Stopping => &[],
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Step {
    Start,
    Stop,
    SignIn,
    Settings,
}

impl Step {
    fn action(self) -> &'static str {
        match self {
            Self::Start => "start",
            Self::Stop => "disconnect",
            Self::SignIn => "signin",
            Self::Settings => "settings",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Microphone {
    Muted,
    Open,
    Disabled,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Status {
    pub phase: Phase,
    /// A remote program is connected to the provider.
    pub attached: bool,
    /// Known while sharing.
    pub microphone: Option<Microphone>,
    /// What a click does now.
    pub step: Option<Step>,
    /// The provider's preferred shortcut for its prompt, in GTK's syntax.
    pub prompt: Option<String>,
}

#[derive(Clone, Default)]
pub struct Waterfall {
    pub status: State<Status>,
    actions: Rc<RefCell<Option<gio::DBusActionGroup>>>,
}

impl Waterfall {
    /// Wait for the provider. This never starts it.
    pub fn follow(&self) {
        let (here, gone) = (self.clone(), self.clone());
        // The shell watches for as long as it runs.
        let _ = gio::bus_watch_name(
            gio::BusType::Session,
            NAME,
            gio::BusNameWatcherFlags::NONE,
            move |bus, _, owner| here.appeared(&bus, owner),
            move |_, _| {
                gone.actions.take();
                gone.status.set(Status::default());
            },
        );
    }

    fn appeared(&self, bus: &gio::DBusConnection, owner: &str) {
        let group = gio::DBusActionGroup::get(bus, Some(owner), PATH);
        for signal in ["action-added", "action-removed", "action-enabled-changed", "action-state-changed"] {
            let this = self.clone();
            group.connect_local(signal, false, move |values| {
                let group = values[0].get().expect("the signal's group");
                // A provider that was replaced can still have signals in flight.
                if this.actions.borrow().as_ref() == Some(&group) {
                    this.status.set(read(&group));
                }
                None
            });
        }
        // Listing the actions asks for their states, which then arrive as signals.
        group.list_actions();
        self.status.set(read(&group));
        self.actions.replace(Some(group));
    }

    /// Do what the status offers.
    pub fn activate(&self) {
        let step = self.status.with(|status| status.step);
        if let (Some(group), Some(step)) = (self.actions.borrow().as_ref(), step) {
            group.activate_action(step.action(), None);
        }
    }
}

fn read(group: &gio::DBusActionGroup) -> Status {
    let text = |name| group.action_state(name).and_then(|state| state.get::<String>());
    let (phase, attached) = match group.action_state("status") {
        // The provider has not answered yet.
        None => (Phase::Checking, false),
        Some(state) => match state.get::<(String, bool)>() {
            Some((phase, attached)) => (Phase::parse(&phase), attached),
            None => (Phase::Unavailable, false),
        },
    };
    let microphone = text("mic").filter(|_| phase == Phase::Sharing).and_then(|state| {
        Some(match state.as_str() {
            "muted" => Microphone::Muted,
            "unmuted" => Microphone::Open,
            "disabled" => Microphone::Disabled,
            _ => return None,
        })
    });
    let step = phase.actions().iter().copied().find(|step| group.is_action_enabled(step.action()));
    Status { phase, attached, microphone, step, prompt: text("command-shortcut") }
}
