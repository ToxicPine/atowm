//! Default speakers and microphone, from PipeWire's or PulseAudio's sound server.

use crate::{Reading, State};
use libpulse_binding as pulse;
use libpulse_glib_binding::Mainloop;
use pulse::{
    callbacks::ListResult,
    context::{Context, FlagSet, State as ContextState, subscribe::InterestMaskSet},
    volume::{ChannelVolumes, Volume},
};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
    time::Duration,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Direction {
    Output,
    Input,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Endpoint {
    /// The server's name, used in requests.
    pub name: String,
    /// The name to show.
    pub label: String,
    /// From 0 to 1, or higher if another program amplifies it.
    pub volume: f64,
    pub muted: bool,
    channels: u8,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Audio {
    pub outputs: Vec<Endpoint>,
    pub inputs: Vec<Endpoint>,
    default_output: String,
    default_input: String,
    /// An application is recording from a microphone.
    pub recording: bool,
}

impl Audio {
    pub fn all(&self, direction: Direction) -> &[Endpoint] {
        match direction {
            Direction::Output => &self.outputs,
            Direction::Input => &self.inputs,
        }
    }

    pub fn current(&self, direction: Direction) -> Option<&Endpoint> {
        let name = match direction {
            Direction::Output => &self.default_output,
            Direction::Input => &self.default_input,
        };
        self.all(direction).iter().find(|endpoint| endpoint.name == *name)
    }
}

struct Connection {
    // Field order matters: the context must close before its main loop.
    context: Context,
    _mainloop: Mainloop,
}

/// The answers to one round of questions.
struct Draft {
    audio: RefCell<Audio>,
    waiting: Cell<u32>,
}

#[derive(Default)]
struct Inner {
    connection: RefCell<Option<Connection>>,
    ready: Cell<bool>,
    reading: Cell<bool>,
    dirty: Cell<bool>,
    failures: Cell<u32>,
}

#[derive(Clone, Default)]
pub struct Sound {
    pub state: State<Reading<Audio>>,
    inner: Rc<Inner>,
}

fn fraction(volume: &ChannelVolumes) -> f64 {
    f64::from(volume.max().0) / f64::from(Volume::NORMAL.0)
}

impl Sound {
    pub fn follow() -> Self {
        let this = Self::default();
        this.connect();
        this
    }

    fn connect(&self) {
        let Some(mainloop) = Mainloop::new(None) else {
            return self.lost();
        };
        let Some(mut context) = Context::new(&mainloop, "atowm") else {
            return self.lost();
        };
        // libpulse can run this while a call into the context is still on the stack.
        let changed = self.clone();
        context.set_state_callback(Some(Box::new(move || {
            let this = changed.clone();
            glib::idle_add_local_once(move || this.state_changed());
        })));
        let started = context.connect(None, FlagSet::NOAUTOSPAWN, None);
        *self.inner.connection.borrow_mut() = Some(Connection { context, _mainloop: mainloop });
        if started.is_err() {
            self.lost();
        }
    }

    fn state_changed(&self) {
        let state = match &*self.inner.connection.borrow() {
            Some(connection) => connection.context.get_state(),
            None => return,
        };
        match state {
            // Several state changes can pass before the first is handled.
            ContextState::Ready if !self.inner.ready.replace(true) => {
                self.inner.failures.set(0);
                self.with(|context| {
                    let this = self.clone();
                    context.set_subscribe_callback(Some(Box::new(move |_, _, _| this.changed())));
                    context.subscribe(
                        InterestMaskSet::SINK
                            | InterestMaskSet::SOURCE
                            | InterestMaskSet::SOURCE_OUTPUT
                            | InterestMaskSet::SERVER,
                        |_| {},
                    );
                });
                self.read();
            }
            ContextState::Failed | ContextState::Terminated => self.lost(),
            _ => {}
        }
    }

    fn lost(&self) {
        if let Some(mut connection) = self.inner.connection.take() {
            connection.context.set_state_callback(None);
            connection.context.set_subscribe_callback(None);
        }
        self.inner.ready.set(false);
        self.inner.reading.set(false);
        self.state.set(Reading::Unavailable);
        let failures = (self.inner.failures.get() + 1).min(5);
        self.inner.failures.set(failures);
        let this = self.clone();
        glib::timeout_add_local_once(Duration::from_secs(1 << failures), move || this.connect());
    }

    fn with(&self, run: impl FnOnce(&mut Context)) {
        if let Some(connection) = &mut *self.inner.connection.borrow_mut() {
            run(&mut connection.context);
        }
    }

    /// One read at a time, plus one more for events that arrive during it.
    fn changed(&self) {
        if self.inner.reading.replace(true) {
            self.inner.dirty.set(true);
        } else {
            let this = self.clone();
            glib::idle_add_local_once(move || this.read());
        }
    }

    fn read(&self) {
        self.inner.reading.set(true);
        self.inner.dirty.set(false);
        let round = Rc::new(Draft { audio: RefCell::default(), waiting: Cell::new(5) });
        self.with(|context| {
            let introspect = context.introspect();
            // PipeWire can leave the default's name out of its server information, but it always
            // finds the device behind this alias.
            let (this, draft) = (self.clone(), Rc::clone(&round));
            introspect.get_sink_info_by_name("@DEFAULT_SINK@", move |entry| match entry {
                ListResult::Item(sink) => {
                    draft.audio.borrow_mut().default_output = sink.name.as_deref().unwrap_or_default().into();
                }
                _ => this.answered(&draft),
            });
            let (this, draft) = (self.clone(), Rc::clone(&round));
            introspect.get_source_info_by_name("@DEFAULT_SOURCE@", move |entry| match entry {
                ListResult::Item(source) => {
                    draft.audio.borrow_mut().default_input =
                        source.name.as_deref().unwrap_or_default().into();
                }
                _ => this.answered(&draft),
            });
            let (this, draft) = (self.clone(), Rc::clone(&round));
            introspect.get_sink_info_list(move |entry| match entry {
                ListResult::Item(sink) => draft.audio.borrow_mut().outputs.push(Endpoint {
                    name: sink.name.as_deref().unwrap_or_default().into(),
                    label: sink.description.as_deref().unwrap_or_default().into(),
                    volume: fraction(&sink.volume),
                    muted: sink.mute,
                    channels: sink.volume.len(),
                }),
                _ => this.answered(&draft),
            });
            let (this, draft) = (self.clone(), Rc::clone(&round));
            introspect.get_source_info_list(move |entry| match entry {
                // Every output also has a monitor source. It is not a microphone.
                ListResult::Item(source) if source.monitor_of_sink.is_none() => {
                    draft.audio.borrow_mut().inputs.push(Endpoint {
                        name: source.name.as_deref().unwrap_or_default().into(),
                        label: source.description.as_deref().unwrap_or_default().into(),
                        volume: fraction(&source.volume),
                        muted: source.mute,
                        channels: source.volume.len(),
                    });
                }
                ListResult::Item(_) => {}
                _ => this.answered(&draft),
            });
            let (this, draft) = (self.clone(), Rc::clone(&round));
            introspect.get_source_output_info_list(move |entry| match entry {
                ListResult::Item(stream) => {
                    // Level meters listen to every source without recording it.
                    let meter = stream.proplist.get_str("application.id").is_some_and(|id| {
                        matches!(id.as_str(), "org.PulseAudio.pavucontrol" | "org.gnome.VolumeControl")
                    });
                    if !stream.corked && !meter {
                        draft.audio.borrow_mut().recording = true;
                    }
                }
                _ => this.answered(&draft),
            });
        });
    }

    fn answered(&self, draft: &Draft) {
        draft.waiting.set(draft.waiting.get() - 1);
        if draft.waiting.get() > 0 {
            return;
        }
        self.inner.reading.set(false);
        self.state.set(Reading::Ready(draft.audio.take()));
        if self.inner.dirty.get() {
            self.changed();
        }
    }

    pub fn set_volume(&self, direction: Direction, volume: f64) {
        self.on_default(direction, |context, endpoint| {
            let mut volumes = ChannelVolumes::default();
            let level = Volume((volume.clamp(0.0, 1.0) * f64::from(Volume::NORMAL.0)) as u32);
            volumes.set(endpoint.channels.max(1), level);
            let mut introspect = context.introspect();
            match direction {
                Direction::Output => introspect.set_sink_volume_by_name(&endpoint.name, &volumes, None),
                Direction::Input => introspect.set_source_volume_by_name(&endpoint.name, &volumes, None),
            };
        });
    }

    pub fn mute(&self, direction: Direction, muted: bool) {
        self.on_default(direction, |context, endpoint| {
            let mut introspect = context.introspect();
            match direction {
                Direction::Output => introspect.set_sink_mute_by_name(&endpoint.name, muted, None),
                Direction::Input => introspect.set_source_mute_by_name(&endpoint.name, muted, None),
            };
        });
    }

    pub fn select(&self, direction: Direction, name: &str) {
        self.with(|context| {
            match direction {
                Direction::Output => context.set_default_sink(name, |_| {}),
                Direction::Input => context.set_default_source(name, |_| {}),
            };
        });
    }

    fn on_default(&self, direction: Direction, run: impl FnOnce(&mut Context, &Endpoint)) {
        let endpoint =
            self.state.with(|reading| reading.ready().and_then(|audio| audio.current(direction)).cloned());
        if let Some(endpoint) = endpoint {
            self.with(|context| run(context, &endpoint));
        }
    }
}
