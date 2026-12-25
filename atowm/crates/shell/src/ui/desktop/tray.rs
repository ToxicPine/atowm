//! Icons of running applications, in the bar and in the menu for those that do not fit.

use super::bar::Room;
use crate::{
    app::Msg,
    shell::{Shell, TrayMenu},
    ui::kit::{activation_token, children, keep, label, pictures, set_class},
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::{
    Reading, State, Subscription,
    tray::{Item, Look, Menu, Picture, Row, Toggle},
};
use atowm_theme::Icon;
use gtk::{
    gdk, gio,
    glib::{self, variant::ToVariant},
};
use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

const SIZE: i32 = 16;
const EMBLEM: i32 = 10;

// Pictures.

/// Find a picture as other desktops do: the application's own files, the icon theme, then pixels.
fn load(picture: &Picture, image: &gtk::Image, size: i32) {
    let display = image.display();
    let scale = image.scale_factor();
    let (direction, flags) = (image.direction(), gtk::IconLookupFlags::PRELOAD);
    let name = picture.name.trim_end_matches(".svg").trim_end_matches(".png");
    let theme = gtk::IconTheme::for_display(&display);
    let file = gio::File::for_path(&picture.name);
    let own = picture.folder.as_ref().map(|folder| {
        let theme = gtk::IconTheme::new();
        theme.set_search_path(&[folder]);
        theme
    });
    if picture.name.starts_with('/') && file.query_exists(gio::Cancellable::NONE) {
        let icon = theme.lookup_by_gicon(&gio::FileIcon::new(&file), size, scale, direction, flags);
        image.set_paintable(Some(&icon));
    } else if let Some((own, name)) = own.as_ref().and_then(|own| Some((own, pictures::small(own, name)?))) {
        image.set_paintable(Some(&own.lookup_icon(&name, &[], size, scale, direction, flags)));
    } else if let Some(name) = pictures::small(&theme, name) {
        image.set_icon_name(Some(&name));
    } else if let Some(pixels) = &picture.pixels {
        let format = gdk::MemoryFormat::A8r8g8b8;
        let stride = 4 * pixels.width as usize;
        let texture = gdk::MemoryTexture::new(pixels.width, pixels.height, format, &pixels.data, stride);
        image.set_paintable(Some(&texture));
    } else {
        image.set_icon_name(None);
    }
    image.set_pixel_size(size);
}

/// An item's icon with its emblem. It follows the item for as long as it exists.
fn icon(shell: &Shell, item: &Rc<Item>, size: i32) -> gtk::Overlay {
    let image = gtk::Image::new();
    let emblem =
        gtk::Image::builder().halign(gtk::Align::End).valign(gtk::Align::End).css_classes(["emblem"]).build();
    let overlay = gtk::Overlay::builder().child(&image).valign(gtk::Align::Center).build();
    overlay.add_overlay(&emblem);
    let (fallback, last) = (shell.theme.icon(Icon::Application).to_owned(), RefCell::new(None));
    let (image, emblem) = (image.downgrade(), emblem.downgrade());
    let draw = Rc::new(move |look: &Option<Look>| {
        let (Some(image), Some(emblem), Some(look)) = (image.upgrade(), emblem.upgrade(), look) else {
            return;
        };
        let drawn = (look.icon.clone(), look.emblem.clone(), image.scale_factor());
        if last.borrow().as_ref() == Some(&drawn) {
            return;
        }
        load(&look.icon, &image, size);
        if image.storage_type() == gtk::ImageType::Empty {
            image.set_icon_name(Some(&fallback));
        }
        emblem.set_visible(!look.emblem.is_empty());
        if !look.emblem.is_empty() {
            load(&look.emblem, &emblem, EMBLEM);
        }
        *last.borrow_mut() = Some(drawn);
    });
    let again = Rc::clone(&draw);
    let watch = item.look.subscribe(move |look| draw(look));
    let item = Rc::clone(item);
    overlay.connect_scale_factor_notify(move |_| again(&item.look.get()));
    keep(&overlay, watch);
    overlay
}

// Buttons.

/// What a menu shows, apart from the state of its rows.
fn shape(rows: &[Row]) -> Vec<Row> {
    let plain = |row: &Row| Row {
        enabled: true,
        toggle: row.toggle.map(|toggle| match toggle {
            Toggle::Check(_) => Toggle::Check(false),
            Toggle::Radio(_) => Toggle::Radio(false),
        }),
        submenu: row.submenu.as_deref().map(shape),
        ..row.clone()
    };
    rows.iter().map(plain).collect()
}

fn model(rows: &[Row]) -> gio::Menu {
    let menu = gio::Menu::new();
    let mut section = gio::Menu::new();
    for row in rows {
        if row.separated {
            menu.append_section(None, &section);
            section = gio::Menu::new();
        }
        match &row.submenu {
            Some(rows) if !rows.is_empty() => section.append_submenu(Some(&row.label), &model(rows)),
            _ => {
                let item = gio::MenuItem::new(Some(&row.label), None);
                let target = matches!(row.toggle, Some(Toggle::Radio(_))).then(|| "on".to_variant());
                item.set_action_and_target_value(Some(&format!("tray.{}", row.id)), target.as_ref());
                section.append_item(&item);
            }
        }
    }
    menu.append_section(None, &section);
    menu
}

fn update(actions: &gio::SimpleActionGroup, menu: &Rc<Menu>, rows: &[Row]) {
    for row in rows {
        let state = match row.toggle {
            None => None,
            Some(Toggle::Check(on)) => Some(on.to_variant()),
            Some(Toggle::Radio(on)) => Some(if on { "on" } else { "off" }.to_variant()),
        };
        let name = row.id.to_string();
        let known = actions.lookup_action(&name).and_downcast::<gio::SimpleAction>();
        let known =
            known.filter(|action| action.state_type().as_deref() == state.as_ref().map(|it| it.type_()));
        let action = known.unwrap_or_else(|| {
            let radio = matches!(row.toggle, Some(Toggle::Radio(_)));
            let target = radio.then_some(glib::VariantTy::STRING);
            let action = match &state {
                Some(state) => gio::SimpleAction::new_stateful(&name, target, state),
                None => gio::SimpleAction::new(&name, None),
            };
            let (menu, id) = (Rc::downgrade(menu), row.id);
            // The application decides whether its state changes.
            action.connect_activate(move |_, _| {
                if let Some(menu) = menu.upgrade() {
                    menu.choose(id, activation_token());
                }
            });
            actions.add_action(&action);
            action
        });
        action.set_enabled(row.enabled);
        if let Some(state) = &state {
            action.set_state(state);
        }
        update(actions, menu, row.submenu.as_deref().unwrap_or_default());
    }
}

/// The middle of the button's lower edge, in the layout of all monitors.
fn position(button: &gtk::Button) -> (i32, i32) {
    let place = || {
        let window = button.root()?;
        let at = gtk::graphene::Point::new(button.width() as f32 / 2.0, button.height() as f32);
        let at = button.compute_point(&window, &at)?;
        let monitor = button.display().monitor_at_surface(&window.native()?.surface()?)?.geometry();
        // A tall sidebar pushes the bar in from the left, never from the right.
        let left = monitor.x() + monitor.width() - window.width();
        Some((left + at.x() as i32, monitor.y() + at.y() as i32))
    };
    place().unwrap_or_default()
}

fn failed(shell: &Shell, item: &Item, reason: &str) {
    let title = tr!("Cannot open the menu of {name}", name = item.title());
    shell.send(Msg::Problem(title, reason.to_owned()));
}

/// Whether the pointer is over a button. An open menu takes the pointer, so GTK doesn't mark the button.
fn pointed(button: &gtk::Button) -> bool {
    let inside = || {
        let native = button.native()?;
        let pointer = button.display().default_seat()?.pointer()?;
        let (x, y, _) = native.surface()?.device_position(&pointer)?;
        let (left, top) = native.surface_transform();
        let point = gtk::graphene::Point::new((x - left) as f32, (y - top) as f32);
        let point = native.upcast_ref::<gtk::Widget>().compute_point(button, &point)?;
        Some(button.contains(point.x().into(), point.y().into()))
    };
    inside().unwrap_or(false)
}

/// Open the application's menu below its icon, or beside its line. `secondary` is a right click.
fn open(shell: &Shell, item: &Rc<Item>, button: &gtk::Button, secondary: bool) {
    // The menu of all icons, if the button is in it.
    let outer = button.ancestor(gtk::Popover::static_type()).and_downcast::<gtk::Popover>();
    let Some(menu) = item.menu() else {
        let act = if secondary { Item::context_menu } else { Item::activate };
        act(item, position(button), activation_token());
        return outer.iter().for_each(PopoverExt::popdown);
    };
    if let Some(loading) = button.last_child().and_downcast::<gtk::PopoverMenu>() {
        // A second click that was faster than the menu.
        return loading.emit_by_name::<()>("closed", &[]);
    }
    let popover = gtk::PopoverMenu::from_model_full(&gio::Menu::new(), gtk::PopoverMenuFlags::NESTED);
    popover.set_parent(button);
    if outer.is_some() {
        popover.set_position(gtk::PositionType::Left);
        popover.set_valign(gtk::Align::Start);
        popover.set_has_arrow(false);
    }
    lead_back(&popover);
    let actions = gio::SimpleActionGroup::new();
    popover.insert_action_group("tray", Some(&actions));
    button.set_state_flags(gtk::StateFlags::CHECKED, false);
    let clicked = std::time::Instant::now();
    let (opened, useless) = (Cell::new(false), Rc::new(Cell::new(false)));
    let watch = {
        let (shell, item, button) = (shell.clone(), Rc::clone(item), button.downgrade());
        let (popover, owner, useless) = (popover.downgrade(), Rc::downgrade(&menu), Rc::clone(&useless));
        let last = RefCell::new(None);
        menu.rows.subscribe(move |rows| {
            let (Some(popover), Some(menu)) = (popover.upgrade(), owner.upgrade()) else { return };
            let rows = match rows {
                Reading::Ready(rows) if rows.is_empty() && !opened.get() => {
                    useless.set(true);
                    // Some applications export a menu without anything in it.
                    if let Some(button) = button.upgrade().filter(|_| !secondary) {
                        item.activate(position(&button), activation_token());
                    }
                    return popover.emit_by_name::<()>("closed", &[]);
                }
                Reading::Ready(rows) => rows,
                Reading::Failed(reason) => {
                    useless.set(true);
                    failed(&shell, &item, reason);
                    return popover.emit_by_name::<()>("closed", &[]);
                }
                Reading::Unknown | Reading::Unavailable => return,
            };
            update(&actions, &menu, rows);
            let shape = shape(rows);
            if last.borrow().as_ref() != Some(&shape) {
                popover.set_menu_model(Some(&model(rows)));
                lead_submenus_back(&popover);
                *last.borrow_mut() = Some(shape);
            }
            if !opened.replace(true) {
                // Many applications only fill a submenu after they hear that it opens.
                for row in rows.iter().filter(|row| row.submenu.as_ref().is_some_and(Vec::is_empty)) {
                    menu.open_submenu(row.id);
                }
                popover.popup();
            }
        })
    };
    let state = Cell::new(Some((menu, watch)));
    let (item, owner) = (Rc::clone(item), button.downgrade());
    popover.connect_closed(move |popover| {
        let Some(state) = state.take() else { return };
        let Some(button) = owner.upgrade() else { return };
        button.unset_state_flags(gtk::StateFlags::CHECKED);
        // The second click of a double click closes the menu.
        let interval = button.settings().gtk_double_click_time().unsigned_abs();
        let doubled = !useless.get() && clicked.elapsed().as_millis() < interval.into();
        let only_menu = item.look.with(|look| look.as_ref().is_some_and(|look| look.only_menu));
        if doubled && !secondary && !only_menu && pointed(&button) {
            item.activate(position(&button), activation_token());
        }
        if let Some(outer) = outer.as_ref().filter(|_| useless.get()) {
            outer.popdown();
        }
        let popover = popover.clone();
        // GTK closes the menu before it runs the chosen action.
        glib::idle_add_local_once(move || {
            popover.unparent();
            drop(state);
        });
    });
}

/// Let a key lead from a menu back to the one it opened from. GTK's own closes them all.
fn lead_back(menu: &gtk::PopoverMenu) {
    let keys = gtk::EventControllerKey::new();
    keys.set_propagation_phase(gtk::PropagationPhase::Capture);
    keys.connect_key_pressed(move |keys, key, _, _| {
        let step = || {
            let menu = keys.widget()?;
            let origin = menu.parent()?;
            let outer = origin.ancestor(gtk::Popover::static_type())?;
            // Unlike `popdown`, this leaves the others open.
            menu.set_visible(false);
            origin.grab_focus();
            // Now GTK's own key only makes the outer menu forget this one.
            outer.child_focus(gtk::DirectionType::Left);
            Some(())
        };
        if key == gdk::Key::Left && step().is_some() {
            glib::Propagation::Stop
        } else {
            glib::Propagation::Proceed
        }
    });
    menu.add_controller(keys);
}

/// The same for every submenu. Each of them has the keyboard to itself while it is open.
fn lead_submenus_back(widget: &impl IsA<gtk::Widget>) {
    for child in children(widget) {
        if let Some(menu) = child.downcast_ref() {
            lead_back(menu);
        }
        lead_submenus_back(&child);
    }
}

/// Let a button stand for an application.
fn follow(shell: &Shell, item: &Rc<Item>, button: &gtk::Button) {
    let target = button.downgrade();
    keep(
        button,
        item.look.subscribe(move |look| {
            if let (Some(button), Some(look)) = (target.upgrade(), look) {
                button.set_tooltip_text(Some(&look.tooltip));
                button.update_property(&[gtk::accessible::Property::Label(&look.title)]);
                set_class(&button, "attention", look.attention);
            }
        }),
    );
    let (owner, clicked) = (shell.clone(), Rc::clone(item));
    button.connect_clicked(move |button| open(&owner, &clicked, button, false));
    let click = gtk::GestureClick::builder().button(0).build();
    let (owner, clicked, target) = (shell.clone(), Rc::clone(item), button.downgrade());
    click.connect_pressed(move |click, _, _, _| {
        let Some(button) = target.upgrade() else { return };
        match click.current_button() {
            gdk::BUTTON_MIDDLE => clicked.activate_secondary(position(&button), activation_token()),
            gdk::BUTTON_SECONDARY => open(&owner, &clicked, &button, true),
            _ => {}
        }
    });
    button.add_controller(click);
}

fn button(shell: &Shell, item: &Rc<Item>) -> gtk::Button {
    let button = gtk::Button::builder()
        .child(&icon(shell, item, SIZE))
        .css_classes(["flat", "bar-item", "tray-item"])
        .focusable(false)
        .build();
    follow(shell, item, &button);
    let wheel = gtk::EventControllerScroll::new(
        gtk::EventControllerScrollFlags::VERTICAL | gtk::EventControllerScrollFlags::DISCRETE,
    );
    let scrolled = Rc::clone(item);
    wheel.connect_scroll(move |_, _, steps| {
        if steps != 0.0 {
            scrolled.scroll(steps as i32);
        }
        glib::Propagation::Stop
    });
    button.add_controller(wheel);
    button
}

/// A line in the menu, which looks like one in any other.
fn line(shell: &Shell, item: &Rc<Item>) -> gtk::Button {
    let content = gtk::Box::builder().css_classes(["tray-line"]).build();
    let title = label("", &[]);
    title.set_hexpand(true);
    title.set_max_width_chars(32);
    let more = shell.icon(Icon::Next);
    content.append(&icon(shell, item, SIZE));
    content.append(&title);
    content.append(&more);
    let line =
        gtk::Button::builder().css_name("modelbutton").css_classes(["tray-item"]).child(&content).build();
    follow(shell, item, &line);
    let shown = Rc::downgrade(item);
    let look = item.look.subscribe(move |look| {
        if let (Some(item), Some(look)) = (shown.upgrade(), look) {
            title.set_text(&look.title);
            more.set_opacity(if item.has_menu() { 1.0 } else { 0.0 });
        }
    });
    keep(&line, look);
    let keys = gtk::EventControllerKey::new();
    let opened = Rc::clone(item);
    keys.connect_key_pressed(move |keys, key, _, _| {
        let line = keys.widget().and_downcast::<gtk::Button>();
        let Some(line) = line.filter(|it| key == gdk::Key::Right && it.has_focus() && opened.has_menu())
        else {
            return glib::Propagation::Proceed;
        };
        line.emit_clicked();
        glib::Propagation::Stop
    });
    line.add_controller(keys);
    line
}

/// An application's icon in the bar and its line in the menu.
struct Entry {
    item: Rc<Item>,
    button: gtk::Button,
    line: gtk::Button,
}

/// The icons in one bar, first registered at the right, and the button for those that do not fit.
/// Its menu has them all.
pub struct Area {
    shell: Shell,
    pub root: gtk::Box,
    more: gtk::Button,
    menu: gtk::Popover,
    lines: gtk::Box,
    entries: RefCell<Vec<Entry>>,
    room: Cell<usize>,
    open: RefCell<Option<TrayMenu>>,
    watches: RefCell<Vec<Subscription>>,
}

impl Area {
    pub fn new(shell: &Shell, more: gtk::Button, room: &State<Room>) -> Rc<Self> {
        let lines = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let menu = gtk::Popover::builder()
            .css_classes(["menu", "tray-menu"])
            .cascade_popdown(true)
            .child(&lines)
            .build();
        menu.set_parent(&more);
        let orphan = menu.downgrade();
        more.connect_destroy(move |_| orphan.upgrade().iter().for_each(WidgetExt::unparent));
        let this = Rc::new(Self {
            shell: shell.clone(),
            root: super::bar::section(&[more.upcast_ref()]),
            more,
            menu,
            lines,
            entries: RefCell::default(),
            room: Cell::new(room.get().icons),
            open: RefCell::default(),
            watches: RefCell::default(),
        });
        let area = Rc::downgrade(&this);
        this.menu.connect_closed(move |_| {
            // Unless the bar closed it.
            if let Some(area) = area.upgrade().filter(|area| area.open.borrow().is_some()) {
                area.shell.tray_menu.set(None);
            }
        });
        let area = Rc::downgrade(&this);
        let items = shell.tray.items.subscribe(move |items| {
            if let Some(area) = area.upgrade() {
                area.fill(items.ready().map(Vec::as_slice).unwrap_or_default());
            }
        });
        let area = Rc::downgrade(&this);
        let fit = room.subscribe(move |room| {
            if let Some(area) = area.upgrade() {
                area.room.set(room.icons);
                area.arrange();
            }
        });
        this.watches.replace(vec![items, fit]);
        this
    }

    fn fill(&self, items: &[Rc<Item>]) {
        self.entries.borrow_mut().retain(|Entry { item, button, line }| {
            let keep = items.contains(item);
            if !keep {
                self.root.remove(button);
                self.lines.remove(line);
            }
            keep
        });
        for item in items {
            let known = self.entries.borrow().iter().any(|entry| entry.item == *item);
            if !known {
                let (button, line) = (button(&self.shell, item), line(&self.shell, item));
                self.root.insert_child_after(&button, Some(&self.more));
                self.lines.append(&line);
                self.entries.borrow_mut().push(Entry { item: Rc::clone(item), button, line });
            }
        }
        if items.is_empty() {
            self.menu.popdown();
        }
        self.arrange();
    }

    fn arrange(&self) {
        let (entries, open) = (self.entries.borrow(), self.open.borrow());
        let all = entries.len();
        let limit = self.shell.settings.top_bar.tray.max_icons.unwrap_or(all);
        let count = match self.room.get() {
            _ if open.as_ref().is_some_and(|menu| menu.folded) => 0,
            room if all <= limit.min(room) => all,
            room => limit.min(room - 1),
        };
        for (index, entry) in entries.iter().enumerate() {
            entry.button.set_visible(index < count);
        }
        self.more.set_visible(count < all || open.is_some());
    }

    /// Open or close the menu.
    pub fn show(&self, menu: Option<TrayMenu>) {
        let open = menu.is_some();
        if self.open.replace(menu).is_some() == open {
            return;
        }
        self.arrange();
        if !open {
            self.more.unset_state_flags(gtk::StateFlags::CHECKED);
            return self.menu.popdown();
        }
        self.more.set_state_flags(gtk::StateFlags::CHECKED, false);
        // The button may only get its place with the next frame, and the menu goes below it.
        let (placed, menu) = (Cell::new(false), self.menu.downgrade());
        self.more.add_tick_callback(move |more, _| {
            if !placed.replace(true) {
                return glib::ControlFlow::Continue;
            }
            // It can close before that.
            if let Some(menu) =
                menu.upgrade().filter(|_| more.state_flags().contains(gtk::StateFlags::CHECKED))
            {
                menu.popup();
            }
            glib::ControlFlow::Break
        });
    }
}

/// Why there is no menu to open.
pub fn nothing(shell: &Shell) -> Option<String> {
    match shell.tray.items.get() {
        _ if !shell.settings.top_bar.tray.enable => {
            Some(tr!("Turn them on with programs.atowm.topBar.tray.enable."))
        }
        Reading::Ready(items) => items.is_empty().then(|| tr!("No running app has one.")),
        Reading::Unknown => Some(tr!("The service has not answered yet. Try again in a moment.")),
        Reading::Unavailable => Some(tr!("Another program shows them.")),
        Reading::Failed(reason) => Some(reason),
    }
}
