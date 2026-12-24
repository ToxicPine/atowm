//! Tells one local reader about the desktop, over a private socket.
//!
//! The first packet has everything. Each later one has a single change. A reader that falls behind
//! is disconnected, and starts over from a complete packet. `atowm_common.events` reads them.

use crate::{
    Reading, State, Subscription,
    audio::{Audio, Direction},
    battery::{Battery, Charge},
    network::Link,
    notifications::{Change, Notice, Notifications, Origin, Urgency},
    waterfall::{Phase, Status},
};
use anyhow::{Context, Result, ensure};
use blake2::{Blake2s, Digest, digest::consts::U8};
use glib::IOCondition;
use rustix::{
    io::Errno,
    net::{
        AddressFamily, SendFlags, SocketAddrUnix, SocketFlags, SocketType, accept_with, bind, listen, send,
        socket_with,
    },
    time::{ClockId, clock_gettime},
};
use serde_json::{Value, json};
use std::{
    cell::RefCell,
    collections::BTreeMap,
    os::{
        fd::{AsRawFd, OwnedFd},
        unix::{
            ffi::OsStrExt,
            fs::{FileTypeExt, PermissionsExt},
        },
    },
    path::{Path, PathBuf},
    rc::{Rc, Weak},
};

const MAX_PACKET: usize = 128 << 10;
const MAX_WAITING: usize = 128;

/// What a reader hears about.
pub struct Sources {
    pub battery: State<Reading<Battery>>,
    pub camera: State<Reading<bool>>,
    pub link: State<Reading<Link>>,
    pub notifications: Notifications,
    /// Something records the screen.
    pub screen: State<bool>,
    pub sound: State<Reading<Audio>>,
    /// It can see the screen as well.
    pub waterfall: State<Status>,
}

/// Every reader of a display's events derives the same path.
pub fn path(runtime: &Path, display: &str) -> PathBuf {
    let digest = Blake2s::<U8>::digest(runtime.join(display).as_os_str().as_bytes());
    let key: String = digest.iter().map(|byte| format!("{byte:02x}")).collect();
    runtime.join(format!("atowm-events-{key}"))
}

fn now() -> f64 {
    let time = clock_gettime(ClockId::Monotonic);
    time.tv_sec as f64 + time.tv_nsec as f64 / 1e9
}

fn reading<T>(reading: &Reading<T>, encode: impl FnOnce(&T) -> Value) -> Value {
    match reading {
        Reading::Unknown => json!({"state": "checking"}),
        Reading::Unavailable => json!({"state": "absent"}),
        Reading::Failed(_) => json!({"state": "failed"}),
        Reading::Ready(value) => json!({"state": "ready", "value": encode(value)}),
    }
}

/// UPower's own numbers, as the reader expects.
fn battery(battery: &Battery) -> Value {
    let state = match battery.charge {
        Charge::Unknown => 0,
        Charge::Charging => 1,
        Charge::Discharging => 2,
        Charge::Full => 4,
        Charge::Idle => 5,
    };
    json!({"percent": battery.percent, "state": state, "warning": if battery.low() { 3 } else { 1 }})
}

fn volume(audio: &Audio) -> Value {
    audio.current(Direction::Output).map_or(json!({"state": "absent"}), |output| {
        let percent = (output.volume * 100.0).round() as u32;
        json!({"state": "ready", "value": {"percent": percent, "muted": output.muted, "maximum": 100}})
    })
}

fn network(link: &Link) -> Value {
    let strength = if let Link::Wireless { strength, .. } = link { *strength } else { None };
    json!({"online": !matches!(link, Link::Offline | Link::Connecting), "strength": strength})
}

fn arrival(notice: &Notice) -> Value {
    let clip = |text: &str, limit| text.chars().take(limit).collect::<String>();
    let source = match &notice.origin {
        Origin::Shell => "atowm",
        _ => &notice.app,
    };
    json!({
        "id": notice.id, "source": clip(source, 128), "title": clip(&notice.summary, 512),
        "body": clip(&notice.body.text(), 16384), "urgent": notice.urgency == Urgency::Critical,
    })
}

type Changed = Rc<dyn Fn()>;
type Watch = dyn Fn(&Changed) -> Vec<Subscription>;

/// Something that has a state.
struct Topic {
    name: &'static str,
    value: Box<dyn Fn() -> Value>,
    /// Runs the callback for each change of what the value depends on.
    watch: Box<Watch>,
}

impl Topic {
    fn new(
        name: &'static str,
        value: impl Fn() -> Value + 'static,
        watch: impl Fn(&Changed) -> Vec<Subscription> + 'static,
    ) -> Self {
        Self { name, value: Box::new(value), watch: Box::new(watch) }
    }

    /// One that shows a single state.
    fn of<T: Clone + PartialEq + 'static>(
        name: &'static str,
        state: &State<T>,
        encode: impl Fn(&T) -> Value + 'static,
    ) -> Self {
        let source = state.clone();
        let watched = state.clone();
        Self::new(name, move || source.with(&encode), move |changed| vec![on(&watched, changed)])
    }
}

fn on<T: Clone + PartialEq + 'static>(state: &State<T>, changed: &Changed) -> Subscription {
    let changed = Rc::clone(changed);
    state.subscribe(move |_| changed())
}

struct Reader {
    socket: OwnedFd,
    /// When each state changed since the last packet.
    changed: BTreeMap<&'static str, f64>,
    messages: Vec<(f64, Value)>,
    last: BTreeMap<&'static str, Value>,
    flushing: bool,
    watch: Option<glib::SourceId>,
    subscriptions: Vec<Subscription>,
}

impl Drop for Reader {
    fn drop(&mut self) {
        if let Some(watch) = self.watch.take() {
            watch.remove();
        }
    }
}

struct Shared {
    path: PathBuf,
    sources: Sources,
    topics: Vec<Topic>,
    reader: RefCell<Option<Reader>>,
}

/// Serves until the shell exits.
pub struct Events(Rc<Shared>);

impl Drop for Events {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0.path);
    }
}

impl Events {
    /// The caller holds the session lock, so nobody else serves this path.
    pub fn serve(path: PathBuf, sources: Sources) -> Result<Self> {
        if path.symlink_metadata().is_ok_and(|found| found.file_type().is_socket()) {
            std::fs::remove_file(&path)?;
        }
        let flags = SocketFlags::NONBLOCK | SocketFlags::CLOEXEC;
        let listener = socket_with(AddressFamily::UNIX, SocketType::SEQPACKET, flags, None)?;
        bind(&listener, &SocketAddrUnix::new(&path)?).context("Cannot open the event socket")?;
        std::fs::set_permissions(&path, PermissionsExt::from_mode(0o600))?;
        listen(&listener, 1)?;
        let shared = Rc::new(Shared { path, topics: topics(&sources), sources, reader: RefCell::default() });
        let weak = Rc::downgrade(&shared);
        shared.sources.notifications.observe(move |change| {
            if let (Some(shared), Change::Posted(id)) = (weak.upgrade(), change)
                && let Some(notice) = shared.sources.notifications.find(id)
            {
                shared.queue(|reader| {
                    // Read it now. It can be replaced before the packet goes out.
                    reader.messages.push((now(), arrival(&notice)));
                });
            }
        });
        watch(Rc::downgrade(&shared), listener);
        Ok(Self(shared))
    }
}

fn topics(sources: &Sources) -> Vec<Topic> {
    let (camera, screen) = (sources.camera.clone(), sources.screen.clone());
    let (sound, waterfall) = (sources.sound.clone(), sources.waterfall.clone());
    let watched = (camera.clone(), screen.clone(), sound.clone(), waterfall.clone());
    let capture = Topic::new(
        "capture",
        move || {
            let mic = sound.with(|audio| reading(audio, |audio| audio.recording.into()));
            let camera = camera.with(|live| reading(live, |live| (*live).into()));
            let screen = screen.get() || waterfall.with(|status| status.phase == Phase::Sharing);
            json!({"screen": {"state": "ready", "value": screen}, "mic": mic, "camera": camera})
        },
        move |changed| {
            let (camera, screen, sound, waterfall) = &watched;
            vec![on(camera, changed), on(screen, changed), on(sound, changed), on(waterfall, changed)]
        },
    );
    vec![
        Topic::of("quiet", &sources.notifications.quiet, |quiet| (*quiet).into()),
        Topic::of("network", &sources.link, |link| reading(link, network)),
        capture,
        Topic::of("volume", &sources.sound, |audio| {
            audio.ready().map_or_else(|| reading(audio, |_| Value::Null), volume)
        }),
        Topic::of("battery", &sources.battery, |level| reading(level, battery)),
    ]
}

fn watch(shared: Weak<Shared>, listener: OwnedFd) {
    let descriptor = listener.as_raw_fd();
    glib_unix::unix_fd_add_local(descriptor, IOCondition::IN, move |_, _| {
        let Some(shared) = shared.upgrade() else { return glib::ControlFlow::Break };
        match accept_with(&listener, SocketFlags::NONBLOCK | SocketFlags::CLOEXEC) {
            // One reader at a time.
            Ok(socket) if shared.reader.borrow().is_none() => shared.start(socket),
            Ok(_) | Err(Errno::AGAIN | Errno::INTR | Errno::CONNABORTED) => {}
            Err(error) => {
                // Without free descriptors the socket stays readable. Do not spin on it.
                tracing::warn!(%error, "cannot accept a reader of desktop events");
                let (shared, listener) = (Rc::downgrade(&shared), listener.try_clone());
                glib::timeout_add_seconds_local_once(1, move || {
                    if let Ok(listener) = listener {
                        watch(shared, listener);
                    }
                });
                return glib::ControlFlow::Break;
            }
        }
        glib::ControlFlow::Continue
    });
}

impl Shared {
    fn start(self: &Rc<Self>, socket: OwnedFd) {
        let weak = Rc::downgrade(self);
        let ends = IOCondition::IN | IOCondition::HUP | IOCondition::ERR;
        let watch = glib_unix::unix_fd_add_local(socket.as_raw_fd(), ends, move |_, _| {
            // Readers never send anything, so any input means that this one left.
            if let Some(shared) = weak.upgrade() {
                let reader = shared.reader.take();
                if let Some(mut reader) = reader {
                    reader.watch = None;
                }
            }
            glib::ControlFlow::Break
        });
        let time = now();
        *self.reader.borrow_mut() = Some(Reader {
            socket,
            changed: BTreeMap::new(),
            messages: Vec::new(),
            last: BTreeMap::new(),
            flushing: false,
            watch: Some(watch),
            subscriptions: Vec::new(),
        });
        let first: BTreeMap<_, _> = self.topics.iter().map(|topic| (topic.name, (topic.value)())).collect();
        let sent = self.send(json!({"time": time, "event": "shell", "state": first}));
        if let Some(reader) = &mut *self.reader.borrow_mut() {
            reader.last = first;
        }
        if sent.is_err() {
            return self.stop();
        }
        // Subscribing repeats the current value. That is not a change.
        let subscriptions = self.subscribe();
        if let Some(reader) = &mut *self.reader.borrow_mut() {
            reader.subscriptions = subscriptions;
        }
    }

    fn subscribe(self: &Rc<Self>) -> Vec<Subscription> {
        let watch = |topic: &Topic| {
            let (weak, name) = (Rc::downgrade(self), topic.name);
            let changed: Changed = Rc::new(move || {
                if let Some(shared) = weak.upgrade() {
                    shared.queue(|reader| {
                        reader.changed.insert(name, now());
                    });
                }
            });
            (topic.watch)(&changed)
        };
        self.topics.iter().flat_map(watch).collect()
    }

    fn queue(self: &Rc<Self>, add: impl FnOnce(&mut Reader)) {
        let mut slot = self.reader.borrow_mut();
        let Some(reader) = &mut *slot else { return };
        add(reader);
        if !std::mem::replace(&mut reader.flushing, true) {
            let weak = Rc::downgrade(self);
            glib::idle_add_local_once(move || {
                if let Some(shared) = weak.upgrade()
                    && let Err(error) = shared.flush()
                {
                    tracing::debug!(%error, "disconnected the reader of desktop events");
                    shared.stop();
                }
            });
        }
    }

    fn flush(&self) -> Result<()> {
        let (changed, messages) = {
            let mut slot = self.reader.borrow_mut();
            let Some(reader) = &mut *slot else { return Ok(()) };
            reader.flushing = false;
            (std::mem::take(&mut reader.changed), std::mem::take(&mut reader.messages))
        };
        ensure!(messages.len() <= MAX_WAITING, "too many messages at once");
        let mut packets: Vec<_> =
            messages.into_iter().map(|(time, value)| (time, "notification", value)).collect();
        for Topic { name, value, .. } in &self.topics {
            let Some(time) = changed.get(name) else { continue };
            let value = value();
            let mut slot = self.reader.borrow_mut();
            let Some(reader) = &mut *slot else { return Ok(()) };
            if reader.last.get(name) != Some(&value) {
                reader.last.insert(name, value.clone());
                packets.push((*time, name, value));
            }
        }
        packets.sort_by(|one, other| one.0.total_cmp(&other.0));
        for (time, name, value) in packets {
            self.send(json!({"time": time, "event": name, "value": value}))?;
        }
        Ok(())
    }

    fn send(&self, packet: Value) -> Result<()> {
        let data = serde_json::to_vec(&packet)?;
        ensure!(data.len() <= MAX_PACKET, "the packet is too large");
        if let Some(reader) = &*self.reader.borrow() {
            // A full socket is an error too: the reader is too slow.
            send(&reader.socket, &data, SendFlags::NOSIGNAL)?;
        }
        Ok(())
    }

    fn stop(&self) {
        let reader = self.reader.take();
        drop(reader);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rustix::net::{RecvFlags, Shutdown, connect, recv, shutdown};

    #[test]
    fn a_reader_gets_everything_once_and_then_the_changes() {
        // What Python's `event_path` returns for the same arguments.
        let named = path(Path::new("/run/user/1000"), "wayland-1");
        assert_eq!(named, Path::new("/run/user/1000/atowm-events-29c0a0b54f3d6b9e"));

        let context = glib::MainContext::default();
        context
            .with_thread_default(|| {
                let folder = std::env::temp_dir().join(format!("atowm-events-{}", std::process::id()));
                std::fs::create_dir_all(&folder).unwrap();
                let sources = Sources {
                    battery: State::default(),
                    camera: State::default(),
                    link: State::default(),
                    notifications: Notifications::new(5),
                    screen: State::default(),
                    sound: State::default(),
                    waterfall: State::default(),
                };
                let (link, notifications) = (sources.link.clone(), sources.notifications.clone());
                let events = Events::serve(folder.join("socket"), sources).unwrap();
                let flags = SocketFlags::NONBLOCK | SocketFlags::CLOEXEC;
                let client = socket_with(AddressFamily::UNIX, SocketType::SEQPACKET, flags, None).unwrap();
                connect(&client, &SocketAddrUnix::new(folder.join("socket")).unwrap()).unwrap();
                let turn = || while context.iteration(false) {};
                let read = || -> Vec<Value> {
                    turn();
                    let mut buffer = vec![0; MAX_PACKET];
                    let mut packets = Vec::new();
                    while let Ok((size, _)) = recv(&client, &mut buffer, RecvFlags::empty()) {
                        packets.push(serde_json::from_slice(&buffer[..size]).unwrap());
                    }
                    packets
                };
                let first = read();
                assert_eq!(first.len(), 1);
                assert_eq!(first[0]["state"]["network"], json!({"state": "checking"}));
                link.set(Reading::Ready(Link::Offline));
                link.set(Reading::Ready(Link::Wireless { ssid: "Home".into(), strength: Some(70) }));
                notifications.post(Notice::new(Origin::Shell, "Title".to_owned(), "Body".to_owned()));
                let next = read();
                assert_eq!(next.len(), 2);
                assert_eq!(next[0]["value"]["value"], json!({"online": true, "strength": 70}));
                assert_eq!(next[1]["value"]["title"], "Title");
                shutdown(&client, Shutdown::Both).unwrap();
                turn();
                assert!(events.0.reader.borrow().is_none());
                drop(events);
                assert!(!folder.join("socket").exists());
                std::fs::remove_dir_all(folder).unwrap();
            })
            .unwrap();
    }
}
