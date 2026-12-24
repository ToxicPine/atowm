//! One application's icon, kept current by its own signals.

use super::{Link, Menu};
use crate::{State, Work};
use futures_channel::mpsc;
use futures_util::StreamExt;
use glib::{
    VariantDict, VariantTy,
    variant::{ObjectPath, ToVariant, Variant},
};
use std::{
    cell::{Cell, RefCell},
    path::PathBuf,
    rc::{Rc, Weak},
    time::Duration,
};

const INTERFACE: &str = "org.kde.StatusNotifierItem";
const PROPERTIES: &str = "org.freedesktop.DBus.Properties";
pub(super) const TIMEOUT: i32 = 2000;
/// An application can register its item shortly before it exports the object.
const ATTEMPTS: u32 = 3;
const RETRY: Duration = Duration::from_secs(1);
/// Applications announce the icon, title and tooltip separately, and can animate them.
const BURST: Duration = Duration::from_millis(50);
const LARGEST_PIXELS: i32 = 1024;
const MOST_PIXELS: usize = 32;
/// Sharp enough for a bar icon on any monitor.
const ENOUGH: i32 = 64;

/// An image in ARGB32 with the alpha byte first.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pixels {
    pub width: i32,
    pub height: i32,
    pub data: glib::Bytes,
}

/// Where to find an icon. Try the file or name first, then the pixels.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Picture {
    /// An icon name, or the path of a file.
    pub name: String,
    /// The application's own folder of icons.
    pub folder: Option<PathBuf>,
    pub pixels: Option<Pixels>,
}

impl Picture {
    pub fn is_empty(&self) -> bool {
        self.name.is_empty() && self.pixels.is_none()
    }

    fn read(properties: &VariantDict, kind: &str) -> Self {
        let folder = text(properties, "IconThemePath");
        Self {
            name: text(properties, &format!("{kind}Name")),
            folder: (!folder.is_empty()).then(|| folder.into()),
            pixels: pixels(properties, &format!("{kind}Pixmap")),
        }
    }
}

/// The smallest image that is large enough, or the largest one.
fn pixels(properties: &VariantDict, key: &str) -> Option<Pixels> {
    let images = properties.lookup_value(key, Some(VariantTy::new("a(iiay)").expect("valid")))?;
    let valid = images.iter().take(MOST_PIXELS).filter_map(|image| {
        let (width, height): (i32, i32) = (image.child_value(0).get()?, image.child_value(1).get()?);
        let data = image.child_value(2);
        let sides = 1..=LARGEST_PIXELS;
        let fits = sides.contains(&width) && sides.contains(&height);
        (fits && data.n_children() == (width * height * 4) as usize).then_some((width, height, data))
    });
    let mut valid: Vec<_> = valid.collect();
    valid.sort_by_key(|(width, height, _)| width * height);
    let best = valid.iter().position(|(width, height, _)| *width.min(height) >= ENOUGH);
    let (width, height, data) = valid.swap_remove(best.or(valid.len().checked_sub(1))?);
    Some(Pixels { width, height, data: data.data_as_bytes() })
}

#[derive(Clone, Debug, PartialEq)]
pub struct Look {
    pub title: String,
    pub tooltip: String,
    pub visible: bool,
    pub attention: bool,
    pub icon: Picture,
    pub emblem: Picture,
    /// Where the application exports its menu.
    pub(super) menu: Option<String>,
    /// A click opens the menu and nothing else.
    pub only_menu: bool,
}

pub(super) fn text(properties: &VariantDict, key: &str) -> String {
    // Some applications send the wrong type.
    properties.lookup::<String>(key).ok().flatten().unwrap_or_default()
}

/// Tooltips allow a little HTML. Never render an application's markup.
fn plain(markup: &str) -> String {
    let mut out = String::new();
    let mut rest = markup;
    while let Some(start) = rest.find('<') {
        out.push_str(&rest[..start]);
        let Some(end) = rest[start..].find('>') else { break };
        let tag = rest[start + 1..start + end].trim_start_matches('/');
        if tag.starts_with("br") {
            out.push('\n');
        } else if !tag.starts_with(|first: char| first.is_ascii_alphabetic()) {
            out.push_str(&rest[start..=start + end]);
        }
        rest = &rest[start + end + 1..];
    }
    out.push_str(rest);
    for (entity, letter) in [("&lt;", "<"), ("&gt;", ">"), ("&quot;", "\""), ("&#39;", "'"), ("&amp;", "&")] {
        out = out.replace(entity, letter);
    }
    out.trim().chars().take(1024).collect()
}

impl Look {
    fn read(properties: &VariantDict) -> Self {
        let status = text(properties, "Status");
        let attention = status == "NeedsAttention";
        let tip = properties.lookup_value("ToolTip", Some(VariantTy::new("(sa(iiay)ss)").expect("valid")));
        let mut lines: Vec<String> = tip
            .iter()
            .flat_map(|tip| [tip.child_value(2), tip.child_value(3)])
            .filter_map(|line| line.get::<String>())
            .map(|line| plain(&line))
            .filter(|line| !line.is_empty())
            .collect();
        // Electron applications leave the title empty and name themselves in the tooltip.
        let id = text(properties, "Id");
        let first = lines.first().and_then(|line| line.lines().next()).unwrap_or_default();
        let title =
            [text(properties, "Title").trim(), first, id.split("_status_icon_").next().unwrap_or_default()]
                .into_iter()
                .find(|name| !name.is_empty())
                .unwrap_or(&id)
                .to_owned();
        if lines.first().is_none_or(|line| !line.to_lowercase().contains(&title.to_lowercase())) {
            lines.insert(0, title.clone());
        }
        // Text for beside the icon, such as a network speed.
        let label = text(properties, "XAyatanaLabel").trim().to_owned();
        if !label.is_empty() && !lines.contains(&label) {
            lines.push(label);
        }
        let menu = match properties.lookup::<ObjectPath>("Menu") {
            Ok(Some(path)) => path.as_str().to_owned(),
            _ => text(properties, "Menu"),
        };
        let icon = attention.then(|| Picture::read(properties, "AttentionIcon")).filter(|it| !it.is_empty());
        Self {
            title,
            tooltip: lines.join("\n"),
            visible: status != "Passive",
            attention,
            icon: icon.unwrap_or_else(|| Picture::read(properties, "Icon")),
            emblem: Picture::read(properties, "OverlayIcon"),
            menu: Some(menu)
                .filter(|path| Variant::is_object_path(path) && path != "/" && path != "/NO_DBUSMENU"),
            only_menu: properties.lookup("ItemIsMenu").ok().flatten().unwrap_or(false),
        }
    }
}

pub struct Item {
    pub look: State<Option<Look>>,
    pub(super) bus: gio::DBusConnection,
    pub(super) name: String,
    path: String,
    pub(super) link: Link,
    process: Cell<Option<u32>>,
    changed: mpsc::UnboundedSender<()>,
    signals: RefCell<Vec<gio::SignalSubscription>>,
    watch: RefCell<Option<gio::WatcherId>>,
    work: RefCell<Option<Work>>,
}

impl PartialEq for Item {
    fn eq(&self, other: &Self) -> bool {
        std::ptr::eq(self, other)
    }
}

impl Drop for Item {
    fn drop(&mut self) {
        if let Some(watch) = self.watch.take() {
            gio::bus_unwatch_name(watch);
        }
    }
}

impl Item {
    /// Its address on the bus, which no other item has.
    pub fn key(&self) -> String {
        format!("{}{}", self.name, self.path)
    }

    pub(super) fn new(bus: &gio::DBusConnection, link: Link, name: String, path: String) -> Rc<Self> {
        let (changed, changes) = mpsc::unbounded();
        let this = Rc::new(Self {
            look: State::default(),
            bus: bus.clone(),
            name,
            path,
            link,
            process: Cell::default(),
            changed,
            signals: RefCell::default(),
            watch: RefCell::default(),
            work: RefCell::default(),
        });
        for (interface, member) in [(INTERFACE, None), (PROPERTIES, Some("PropertiesChanged"))] {
            let changed = this.changed.clone();
            let signal = bus.subscribe_to_signal(
                Some(&this.name),
                Some(interface),
                member,
                Some(&this.path),
                None,
                gio::DBusSignalFlags::NONE,
                move |_| {
                    let _ = changed.unbounded_send(());
                },
            );
            this.signals.borrow_mut().push(signal);
        }
        let gone = Rc::downgrade(&this);
        *this.watch.borrow_mut() = Some(gio::bus_watch_name_on_connection(
            bus,
            &this.name,
            gio::BusNameWatcherFlags::NONE,
            |_, _, _| {},
            move |_, _| {
                if let Some(item) = gone.upgrade() {
                    item.link.gone(&item.bus, &item.address());
                }
            },
        ));
        this.work.replace(Some(Work::spawn(follow(Rc::downgrade(&this), changes))));
        this
    }

    pub(super) fn is(&self, name: &str, path: &str) -> bool {
        self.name == name && self.path == path
    }

    pub(super) fn address(&self) -> String {
        format!("{}{}", self.name, self.path)
    }

    pub(super) fn refresh(&self) {
        let _ = self.changed.unbounded_send(());
    }

    pub fn title(&self) -> String {
        self.look.with(|look| look.as_ref().map(|look| look.title.clone())).unwrap_or_default()
    }

    async fn read(&self) -> Result<(), glib::Error> {
        let reply = self
            .bus
            .call_future(
                Some(&self.name),
                &self.path,
                PROPERTIES,
                "GetAll",
                Some(&(INTERFACE,).to_variant()),
                Some(VariantTy::new("(a{sv})").expect("valid")),
                gio::DBusCallFlags::NO_AUTO_START,
                TIMEOUT,
            )
            .await?;
        self.look.set(Some(Look::read(&VariantDict::new(Some(&reply.child_value(0))))));
        Ok(())
    }

    async fn identify(&self) {
        let reply = self
            .bus
            .call_future(
                Some("org.freedesktop.DBus"),
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "GetConnectionUnixProcessID",
                Some(&(&self.name,).to_variant()),
                None,
                gio::DBusCallFlags::NONE,
                TIMEOUT,
            )
            .await;
        if let Some((process,)) = reply.ok().and_then(|reply| reply.get()) {
            self.process.set(Some(process));
        }
    }

    /// Ask the application for something. It can raise its window in response, with the token.
    pub(super) fn request(
        self: &Rc<Self>,
        path: &str,
        interface: &'static str,
        method: &'static str,
        arguments: Variant,
        token: Option<String>,
    ) {
        self.link.used(self.process.get());
        let (this, path) = (Rc::clone(self), path.to_owned());
        glib::spawn_future_local(async move {
            let call = |path: String, interface: &'static str, method: &'static str, arguments: Variant| {
                let (bus, name) = (this.bus.clone(), this.name.clone());
                async move {
                    let flags = gio::DBusCallFlags::NO_AUTO_START;
                    bus.call_future(
                        Some(&name),
                        &path,
                        interface,
                        method,
                        Some(&arguments),
                        None,
                        flags,
                        TIMEOUT,
                    )
                    .await
                }
            };
            if let Some(token) = token {
                // Few applications have this. The rest answer with an error at once.
                let _ =
                    call(this.path.clone(), INTERFACE, "ProvideXdgActivationToken", (token,).to_variant())
                        .await;
            }
            if let Err(error) = call(path, interface, method, arguments).await {
                this.link.complain(this.title(), &error);
            }
        });
    }

    fn point(self: &Rc<Self>, method: &'static str, at: (i32, i32), token: Option<String>) {
        self.request(&self.path, INTERFACE, method, at.to_variant(), token);
    }

    pub fn activate(self: &Rc<Self>, at: (i32, i32), token: Option<String>) {
        let only_menu = self.look.with(|look| look.as_ref().is_some_and(|look| look.only_menu));
        self.point(if only_menu { "ContextMenu" } else { "Activate" }, at, token);
    }

    pub fn activate_secondary(self: &Rc<Self>, at: (i32, i32), token: Option<String>) {
        self.point("SecondaryActivate", at, token);
    }

    pub fn context_menu(self: &Rc<Self>, at: (i32, i32), token: Option<String>) {
        self.point("ContextMenu", at, token);
    }

    pub fn scroll(self: &Rc<Self>, steps: i32) {
        self.request(&self.path, INTERFACE, "Scroll", (steps, "vertical").to_variant(), None);
    }

    /// Open the application's menu, if it has one.
    pub fn menu(self: &Rc<Self>) -> Option<Rc<Menu>> {
        let path = self.look.with(|look| look.as_ref()?.menu.clone())?;
        Some(Menu::open(self, path))
    }

    pub fn has_menu(&self) -> bool {
        self.look.with(|look| look.as_ref().is_some_and(|look| look.menu.is_some()))
    }
}

/// Read the item now and after its signals, with at most one read at a time.
async fn follow(item: Weak<Item>, mut changes: mpsc::UnboundedReceiver<()>) {
    let mut attempts = ATTEMPTS;
    if let Some(item) = item.upgrade() {
        item.identify().await;
    }
    loop {
        let Some(current) = item.upgrade() else { return };
        match current.read().await {
            Ok(()) => current.link.changed(),
            Err(_) if current.look.with(Option::is_none) && attempts > 1 => {
                attempts -= 1;
                drop(current);
                glib::timeout_future(RETRY).await;
                continue;
            }
            Err(error) => {
                tracing::info!(item = current.address(), %error, "cannot read a tray icon");
                // A busy application keeps its last icon until the next change.
                if current.look.with(Option::is_none) || is_gone(&error) {
                    return current.link.gone(&current.bus, &current.address());
                }
            }
        }
        drop(current);
        if changes.next().await.is_none() {
            return;
        }
        glib::timeout_future(BURST).await;
        while changes.try_recv().is_ok() {}
    }
}

fn is_gone(error: &glib::Error) -> bool {
    use gio::DBusError::{NameHasNoOwner, ServiceUnknown, UnknownInterface, UnknownMethod, UnknownObject};
    [UnknownObject, UnknownInterface, UnknownMethod, ServiceUnknown, NameHasNoOwner]
        .into_iter()
        .any(|kind| error.matches(kind))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn names_an_application_that_leaves_its_title_empty() {
        let properties = VariantDict::new(None);
        properties.insert("Id", "chrome_status_icon_1");
        assert_eq!(Look::read(&properties).title, "chrome");
        let tip = ("", Vec::<(i32, i32, Vec<u8>)>::new(), "<b>Signal</b><br/>2 &lt; 3", "");
        properties.insert("ToolTip", tip.to_variant());
        let look = Look::read(&properties);
        assert_eq!((look.title.as_str(), look.tooltip.as_str()), ("Signal", "Signal\n2 < 3"));
        assert!(look.visible && look.menu.is_none());
    }

    #[test]
    fn picks_the_smallest_sharp_image() {
        let image = |side: i32| (side, side, vec![0u8; (side * side * 4) as usize]);
        let choose = |images: Vec<(i32, i32, Vec<u8>)>| {
            let properties = VariantDict::new(None);
            properties.insert_value("IconPixmap", &images.to_variant());
            pixels(&properties, "IconPixmap").map(|image| image.width)
        };
        assert_eq!(choose(vec![image(128), image(64), image(16)]), Some(64));
        assert_eq!(choose(vec![image(16), image(24)]), Some(24));
        assert_eq!(choose(vec![(9, 9, vec![0; 3])]), None);
    }
}
