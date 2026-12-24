//! The clipboard over `ext-data-control`, on a thread and connection of its own.
//!
//! GTK only sees the clipboard while one of its windows has the focus.

use super::history::{Clip, PICTURES, TEXT};
use anyhow::{Context, Result};
use atowm_core::settings::Clipboard as Policy;
use futures_channel::mpsc as async_mpsc;
use rustix::{
    event::{PollFd, PollFlags, Timespec, poll},
    io::Errno,
};
use std::{
    collections::HashMap,
    io::{PipeReader, PipeWriter, Read, Write},
    os::fd::{AsFd, OwnedFd},
    sync::mpsc,
    time::{Duration, Instant},
};
use wayland_client::{
    Connection as Display, Dispatch, EventQueue, Proxy, QueueHandle,
    backend::ObjectId,
    event_created_child,
    globals::{GlobalListContents, registry_queue_init},
    protocol::{wl_registry::WlRegistry, wl_seat::WlSeat},
};
use wayland_protocols::ext::data_control::v1::client::{
    ext_data_control_device_v1::{self as device, ExtDataControlDeviceV1},
    ext_data_control_manager_v1::ExtDataControlManagerV1,
    ext_data_control_offer_v1::{self as offer, ExtDataControlOfferV1},
    ext_data_control_source_v1::{self as source, ExtDataControlSourceV1},
};

const LONGEST_TEXT: usize = 256 << 10;
const LARGEST_PICTURE: usize = 8 << 20;
const PATIENCE: Duration = Duration::from_secs(5);
/// Marks entries that come from the history itself.
const OURS: &str = "application/x-atowm-clip";
/// Password managers add this to what nobody should keep.
const SECRET: &str = "x-kde-passwordManagerHint";
const TEXTS: [&str; 5] = [TEXT, "text/plain;charset=UTF-8", "UTF8_STRING", "text/plain", "STRING"];

type Copy = (&'static str, glib::Bytes);

/// Lets the main thread copy something.
pub struct Connection {
    copies: mpsc::Sender<Copy>,
    wake: PipeWriter,
}

impl Connection {
    pub fn offer(&self, mime: &'static str, data: glib::Bytes) {
        // Both fail only after the thread has ended, which it logs.
        if self.copies.send((mime, data)).is_ok() {
            let _ = (&self.wake).write_all(b".");
        }
    }
}

struct Client {
    manager: ExtDataControlManagerV1,
    device: ExtDataControlDeviceV1,
    display: Display,
    images: bool,
    offers: HashMap<ObjectId, Vec<String>>,
    source: Option<(ExtDataControlSourceV1, Copy)>,
    found: async_mpsc::UnboundedSender<Clip>,
}

pub fn connect(policy: Policy) -> Result<(Connection, async_mpsc::UnboundedReceiver<Clip>)> {
    let display = Display::connect_to_env()?;
    let (globals, queue) = registry_queue_init::<Client>(&display)?;
    let handle = queue.handle();
    let seat: WlSeat = globals.bind(&handle, 1..=1, ()).context("no seat")?;
    let manager: ExtDataControlManagerV1 =
        globals.bind(&handle, 1..=1, ()).context("the compositor has no ext-data-control")?;
    let device = manager.get_data_device(&seat, &handle, ());
    let (found, clips) = async_mpsc::unbounded();
    let (copies, wanted) = mpsc::channel();
    let (woken, wake) = std::io::pipe()?;
    let client = Client {
        manager,
        device,
        display,
        images: policy.images,
        offers: HashMap::new(),
        source: None,
        found,
    };
    std::thread::Builder::new().name("clipboard".into()).spawn(move || {
        if let Err(error) = run(client, queue, &wanted, woken) {
            tracing::error!(error = %format!("{error:#}"), "the clipboard history stopped");
        }
    })?;
    Ok((Connection { copies, wake }, clips))
}

fn run(
    mut client: Client,
    mut queue: EventQueue<Client>,
    wanted: &mpsc::Receiver<Copy>,
    mut woken: PipeReader,
) -> Result<()> {
    let handle = queue.handle();
    loop {
        queue.dispatch_pending(&mut client)?;
        queue.flush()?;
        let Some(events) = queue.prepare_read() else { continue };
        let readable = {
            let display = events.connection_fd();
            let mut waiting = [PollFd::new(&display, PollFlags::IN), PollFd::new(&woken, PollFlags::IN)];
            match poll(&mut waiting, None) {
                Err(Errno::INTR) => continue,
                result => result?,
            };
            waiting.map(|it| !it.revents().is_empty())
        };
        if readable[0] {
            events.read()?;
        } else {
            drop(events);
        }
        if readable[1] {
            if woken.read(&mut [0; 64])? == 0 {
                return Ok(());
            }
            if let Some(copy) = wanted.try_iter().last() {
                client.offer(copy, &handle);
            }
        }
    }
}

impl Client {
    fn offer(&mut self, copy: Copy, handle: &QueueHandle<Self>) {
        let source = self.manager.create_data_source(handle, ());
        source.offer(OURS.into());
        if copy.0 == TEXT {
            for name in TEXTS {
                source.offer(name.into());
            }
        } else {
            source.offer(copy.0.into());
        }
        self.device.set_selection(Some(&source));
        self.source = Some((source, copy));
    }

    fn selected(&mut self, offer: &ExtDataControlOfferV1) -> Result<Option<Clip>> {
        let copied = Instant::now();
        let names = self.offers.remove(&offer.id()).unwrap_or_default();
        let has = |name: &str| names.iter().any(|other| other == name);
        if has(OURS) || has(SECRET) {
            return Ok(None);
        }
        // A picture copied with some text, such as from a spreadsheet, is mostly about the text.
        let text = TEXTS.into_iter().find(|name| has(name)).map(|name| (name, TEXT, LONGEST_TEXT));
        let picture = PICTURES.into_iter().find(|name| self.images && has(name));
        let Some((name, mime, limit)) = text.or(picture.map(|name| (name, name, LARGEST_PICTURE))) else {
            return Ok(None);
        };
        let (reader, writer) = std::io::pipe()?;
        offer.receive(name.into(), writer.as_fd());
        self.display.flush()?;
        drop(writer);
        let data = read(reader, limit)?;
        Ok(data.and_then(|data| Clip::read(mime, data, copied)))
    }
}

/// Read until the end, or give up on an application that sends too much or too slowly.
fn read(mut pipe: PipeReader, limit: usize) -> Result<Option<Vec<u8>>> {
    let deadline = Instant::now() + PATIENCE;
    let (mut data, mut part) = (Vec::new(), vec![0; 64 << 10]);
    loop {
        let left = deadline.saturating_duration_since(Instant::now());
        let left = Timespec { tv_sec: left.as_secs() as i64, tv_nsec: left.subsec_nanos().into() };
        match poll(&mut [PollFd::new(&pipe, PollFlags::IN)], Some(&left)) {
            Err(Errno::INTR) => continue,
            Ok(0) => return Ok(None),
            result => result?,
        };
        let count = pipe.read(&mut part)?;
        if count == 0 {
            return Ok(Some(data));
        }
        data.extend_from_slice(&part[..count]);
        if data.len() > limit {
            return Ok(None);
        }
    }
}

fn send(target: OwnedFd, data: glib::Bytes) {
    // The other application can take its time.
    std::thread::spawn(move || {
        // It can also close the pipe early.
        let _ = PipeWriter::from(target).write_all(&data);
    });
}

impl Dispatch<ExtDataControlDeviceV1, ()> for Client {
    fn event(
        client: &mut Self,
        _: &ExtDataControlDeviceV1,
        event: device::Event,
        (): &(),
        _: &Display,
        _: &QueueHandle<Self>,
    ) {
        match event {
            device::Event::DataOffer { id } => {
                client.offers.insert(id.id(), Vec::new());
            }
            device::Event::Selection { id: Some(offer) } => {
                match client.selected(&offer) {
                    Ok(Some(clip)) => {
                        let _ = client.found.unbounded_send(clip);
                    }
                    Ok(None) => {}
                    Err(error) => tracing::debug!(%error, "cannot read the clipboard"),
                }
                offer.destroy();
            }
            device::Event::PrimarySelection { id: Some(offer) } => {
                client.offers.remove(&offer.id());
                offer.destroy();
            }
            _ => {}
        }
    }

    event_created_child!(Client, ExtDataControlDeviceV1, [
        device::EVT_DATA_OFFER_OPCODE => (ExtDataControlOfferV1, ()),
    ]);
}

impl Dispatch<ExtDataControlOfferV1, ()> for Client {
    fn event(
        client: &mut Self,
        offer: &ExtDataControlOfferV1,
        event: offer::Event,
        (): &(),
        _: &Display,
        _: &QueueHandle<Self>,
    ) {
        if let (offer::Event::Offer { mime_type }, Some(names)) = (event, client.offers.get_mut(&offer.id()))
        {
            names.push(mime_type);
        }
    }
}

impl Dispatch<ExtDataControlSourceV1, ()> for Client {
    fn event(
        client: &mut Self,
        source: &ExtDataControlSourceV1,
        event: source::Event,
        (): &(),
        _: &Display,
        _: &QueueHandle<Self>,
    ) {
        match event {
            source::Event::Send { fd, .. } => {
                if let Some((_, (_, data))) = client.source.as_ref().filter(|(ours, _)| ours == source) {
                    send(fd, data.clone());
                }
            }
            source::Event::Cancelled => {
                source.destroy();
                client.source.take_if(|(ours, _)| ours == source);
            }
            _ => {}
        }
    }
}

wayland_client::delegate_noop!(Client: ignore WlSeat);
wayland_client::delegate_noop!(Client: ExtDataControlManagerV1);

impl Dispatch<WlRegistry, GlobalListContents> for Client {
    fn event(
        _: &mut Self,
        _: &WlRegistry,
        _: <WlRegistry as Proxy>::Event,
        _: &GlobalListContents,
        _: &Display,
        _: &QueueHandle<Self>,
    ) {
    }
}
