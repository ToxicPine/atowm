//! A menu that an application exports over D-Bus, while it is open.

use super::item::{Item, TIMEOUT, text};
use crate::{Reading, State, Work, bus};
use futures_channel::mpsc;
use futures_util::StreamExt;
use glib::{
    VariantDict, VariantTy,
    variant::{ToVariant, Variant},
};
use std::{
    cell::RefCell,
    rc::{Rc, Weak},
    time::Duration,
};

const INTERFACE: &str = "com.canonical.dbusmenu";
const MOST_ROWS: usize = 500;
const BURST: Duration = Duration::from_millis(30);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Toggle {
    Check(bool),
    Radio(bool),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Row {
    pub id: i32,
    pub label: String,
    pub enabled: bool,
    /// A line above this row.
    pub separated: bool,
    pub toggle: Option<Toggle>,
    pub submenu: Option<Vec<Row>>,
}

/// Its rows follow the application's changes. Dropping it tells the application that it closed.
pub struct Menu {
    pub rows: State<Reading<Vec<Row>>>,
    item: Rc<Item>,
    path: String,
    shown: RefCell<Vec<i32>>,
    signal: RefCell<Option<gio::SignalSubscription>>,
    work: RefCell<Option<Work>>,
}

impl Menu {
    pub(super) fn open(item: &Rc<Item>, path: String) -> Rc<Self> {
        let this = Rc::new(Self {
            rows: State::default(),
            item: Rc::clone(item),
            path,
            shown: RefCell::default(),
            signal: RefCell::default(),
            work: RefCell::default(),
        });
        let (changed, changes) = mpsc::unbounded();
        let signal = item.bus.subscribe_to_signal(
            Some(&item.name),
            Some(INTERFACE),
            None,
            Some(&this.path),
            None,
            gio::DBusSignalFlags::NONE,
            move |signal| {
                if matches!(signal.signal_name, "LayoutUpdated" | "ItemsPropertiesUpdated") {
                    let _ = changed.unbounded_send(());
                }
            },
        );
        *this.signal.borrow_mut() = Some(signal);
        *this.work.borrow_mut() = Some(Work(glib::spawn_future_local(follow(Rc::downgrade(&this), changes))));
        this
    }

    async fn call(
        &self,
        method: &str,
        arguments: Variant,
        reply: Option<&str>,
    ) -> Result<Variant, glib::Error> {
        self.item
            .bus
            .call_future(
                Some(&self.item.name),
                &self.path,
                INTERFACE,
                method,
                Some(&arguments),
                reply.map(|reply| VariantTy::new(reply).expect("valid")),
                gio::DBusCallFlags::NO_AUTO_START,
                TIMEOUT,
            )
            .await
    }

    /// Many applications only fill a menu after this.
    async fn show(&self, id: i32) {
        self.shown.borrow_mut().push(id);
        let _ = self.call("Event", event(id, "opened"), None).await;
        let _ = self.call("AboutToShow", (id,).to_variant(), None).await;
    }

    async fn read(&self) -> Result<(), glib::Error> {
        let arguments = (0i32, -1i32, Vec::<String>::new()).to_variant();
        let reply = self.call("GetLayout", arguments, Some("(u(ia{sv}av))")).await?;
        let mut room = MOST_ROWS;
        self.rows.set(Reading::Ready(rows(&reply.child_value(1), &mut room)));
        Ok(())
    }

    pub fn open_submenu(self: &Rc<Self>, id: i32) {
        let this = Rc::clone(self);
        glib::spawn_future_local(async move {
            this.show(id).await;
            if let Err(error) = this.read().await {
                tracing::debug!(%error, "cannot read a submenu");
            }
        });
    }

    pub fn choose(&self, id: i32, token: Option<String>) {
        self.item.request(&self.path, INTERFACE, "Event", event(id, "clicked"), token);
    }
}

impl Drop for Menu {
    fn drop(&mut self) {
        let (item, path) = (Rc::clone(&self.item), std::mem::take(&mut self.path));
        let shown = self.shown.take();
        // An application can discard its rows on close, so a click has to arrive first.
        glib::idle_add_local_once(move || {
            for id in shown.into_iter().rev() {
                let flags = gio::DBusCallFlags::NO_AUTO_START;
                let arguments = event(id, "closed");
                let done = |_: Result<Variant, glib::Error>| {};
                let (name, bus) = (Some(item.name.as_str()), &item.bus);
                bus.call(
                    name,
                    &path,
                    INTERFACE,
                    "Event",
                    Some(&arguments),
                    None,
                    flags,
                    TIMEOUT,
                    gio::Cancellable::NONE,
                    done,
                );
            }
        });
    }
}

fn event(id: i32, kind: &str) -> Variant {
    (id, kind, 0i32.to_variant(), 0u32).to_variant()
}

async fn follow(menu: Weak<Menu>, mut changes: mpsc::UnboundedReceiver<()>) {
    if let Some(menu) = menu.upgrade() {
        menu.show(0).await;
    }
    loop {
        let Some(current) = menu.upgrade() else { return };
        if let Err(error) = current.read().await
            && current.rows.with(|rows| rows.ready().is_none())
        {
            current.rows.set(Reading::Failed(bus::explain(&error)));
        }
        drop(current);
        if changes.next().await.is_none() {
            return;
        }
        glib::timeout_future(BURST).await;
        while changes.try_recv().is_ok() {}
    }
}

/// Drop the markers of mnemonics. A doubled underscore stands for a literal one.
fn caption(label: &str) -> String {
    label.split("__").map(|part| part.replace('_', "")).collect::<Vec<_>>().join("_")
}

fn rows(layout: &Variant, room: &mut usize) -> Vec<Row> {
    let mut rows = Vec::new();
    let mut separated = false;
    for child in layout.child_value(2).iter() {
        if *room == 0 {
            break;
        }
        *room -= 1;
        let Some(child) = child.as_variant().filter(|child| child.type_().as_str() == "(ia{sv}av)") else {
            continue;
        };
        let properties = VariantDict::new(Some(&child.child_value(1)));
        let flag = |name: &str| properties.lookup::<bool>(name).ok().flatten().unwrap_or(true);
        if !flag("visible") {
            continue;
        }
        if text(&properties, "type") == "separator" {
            separated = !rows.is_empty();
            continue;
        }
        let on = properties.lookup::<i32>("toggle-state").ok().flatten() == Some(1);
        let nested = rows_of(&child, &properties, room);
        rows.push(Row {
            id: child.child_value(0).get().unwrap_or_default(),
            label: caption(&text(&properties, "label")),
            enabled: flag("enabled"),
            separated: std::mem::take(&mut separated),
            toggle: match text(&properties, "toggle-type").as_str() {
                "checkmark" => Some(Toggle::Check(on)),
                "radio" => Some(Toggle::Radio(on)),
                _ => None,
            },
            submenu: nested,
        });
    }
    rows
}

fn rows_of(child: &Variant, properties: &VariantDict, room: &mut usize) -> Option<Vec<Row>> {
    let nested = rows(child, room);
    (!nested.is_empty() || text(properties, "children-display") == "submenu").then_some(nested)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_nested_rows_and_joins_separators() {
        let node = |id: i32, properties: &[(&str, Variant)], children: Vec<Variant>| {
            let all = VariantDict::new(None);
            for (name, value) in properties {
                all.insert_value(name, value);
            }
            Variant::tuple_from_iter([id.to_variant(), all.end(), children.to_variant()])
        };
        let line = || node(9, &[("type", "separator".to_variant())], Vec::new());
        let layout = node(
            0,
            &[],
            vec![
                line(),
                node(1, &[("label", "_Open __x".to_variant())], Vec::new()),
                line(),
                node(2, &[("visible", false.to_variant())], Vec::new()),
                line(),
                node(
                    3,
                    &[("label", "Mode".to_variant())],
                    vec![node(
                        4,
                        &[("toggle-type", "radio".to_variant()), ("toggle-state", 1i32.to_variant())],
                        Vec::new(),
                    )],
                ),
            ],
        );
        let rows = rows(&layout, &mut 100);
        assert_eq!(
            rows.iter().map(|row| (row.id, row.separated)).collect::<Vec<_>>(),
            [(1, false), (3, true)]
        );
        assert_eq!(rows[0].label, "Open _x");
        assert_eq!(rows[1].submenu.as_ref().unwrap()[0].toggle, Some(Toggle::Radio(true)));
    }
}
