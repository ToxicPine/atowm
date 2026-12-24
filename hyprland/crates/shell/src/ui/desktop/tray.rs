//! Icons of running applications, in the bar and in a list for the keyboard.

use crate::{
    app::Msg,
    shell::Shell,
    ui::kit::{
        activation_token,
        frame::Width,
        keep,
        picker::{self, Choice, Options, Picker},
        pictures, set_class,
    },
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::{
    Reading, Subscription,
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
/// The room for one button, and the part of a bar that they can take.
const BUTTON: i32 = 34;
const SHARE: i32 = 3;
/// What the rest of the bar needs at least.
const REST: i32 = 240;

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

/// Open the application's menu below its button. `secondary` is a right click.
fn open(shell: &Shell, item: &Rc<Item>, button: &gtk::Button, secondary: bool) {
    let Some(menu) = item.menu() else {
        let act = if secondary { Item::context_menu } else { Item::activate };
        return act(item, position(button), activation_token());
    };
    if let Some(loading) = button.last_child().and_downcast::<gtk::PopoverMenu>() {
        // A second click that was faster than the menu.
        return loading.emit_by_name::<()>("closed", &[]);
    }
    let popover = gtk::PopoverMenu::from_model(gio::MenuModel::NONE);
    popover.set_parent(button);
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
        let popover = popover.clone();
        // GTK closes the menu before it runs the chosen action.
        glib::idle_add_local_once(move || {
            popover.unparent();
            drop(state);
        });
    });
}

fn button(shell: &Shell, item: &Rc<Item>) -> gtk::Button {
    let button = gtk::Button::builder()
        .child(&icon(shell, item, SIZE))
        .css_classes(["flat", "bar-item", "tray-item"])
        .focusable(false)
        .build();
    let target = button.downgrade();
    keep(
        &button,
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

type Buttons = Vec<(Rc<Item>, gtk::Button)>;

/// The icons, first registered at the right. Those that do not fit are in the list of all.
pub struct Area {
    pub root: gtk::Box,
    more: gtk::Button,
    limit: Option<usize>,
    room: Rc<Cell<usize>>,
    buttons: Rc<RefCell<Buttons>>,
    _watch: Subscription,
}

impl Area {
    pub fn new(shell: &Shell, more: gtk::Button) -> Self {
        let root = super::bar::section(&[more.upcast_ref()]);
        let limit = shell.settings.top_bar.tray.max_icons;
        let room = Rc::new(Cell::new(usize::MAX));
        let buttons: Rc<RefCell<Buttons>> = Rc::default();
        let (shell2, area, last, shown, space) =
            (shell.clone(), root.clone(), more.clone(), Rc::clone(&buttons), Rc::clone(&room));
        let watch = shell.tray.items.subscribe(move |items| {
            let items = items.ready().cloned().unwrap_or_default();
            let mut shown = shown.borrow_mut();
            shown.retain(|(item, button)| {
                let keep = items.contains(item);
                if !keep {
                    area.remove(button);
                }
                keep
            });
            for item in items {
                if !shown.iter().any(|(other, _)| *other == item) {
                    let button = button(&shell2, &item);
                    area.insert_child_after(&button, Some(&last));
                    shown.push((item, button));
                }
            }
            arrange(&shown, &last, limit, space.get());
        });
        Self { root, more, limit, room, buttons, _watch: watch }
    }

    pub fn fit(&self, width: i32) {
        self.room.set(((width - REST) / SHARE / BUTTON).max(1) as usize);
        arrange(&self.buttons.borrow(), &self.more, self.limit, self.room.get());
    }
}

fn arrange(buttons: &[(Rc<Item>, gtk::Button)], more: &gtk::Button, limit: Option<usize>, room: usize) {
    let all = buttons.len();
    let limit = limit.unwrap_or(all);
    let count = if all <= limit.min(room) { all } else { limit.min(room - 1) };
    for (index, (_, button)) in buttons.iter().enumerate() {
        button.set_visible(index < count);
    }
    more.set_visible(count < all);
}

// The list.

/// Where the user is: at the applications, or in the menu of one.
struct Place {
    menu: Rc<Menu>,
    /// The submenus on the way, from the outside in.
    path: Vec<i32>,
}

impl Place {
    fn rows(&self) -> Reading<Vec<Row>> {
        self.menu.rows.get().map(|mut rows| {
            for id in &self.path {
                let next = rows.into_iter().find(|row| row.id == *id).and_then(|row| row.submenu);
                rows = next.unwrap_or_default();
            }
            rows
        })
    }
}

#[derive(Default)]
struct List {
    place: RefCell<Option<Place>>,
    watch: RefCell<Option<Subscription>>,
    picker: RefCell<std::rc::Weak<Picker>>,
}

impl List {
    fn show(&self) {
        if let Some(picker) = self.picker.borrow().upgrade() {
            picker.refresh();
            picker.select(0);
        }
    }

    /// Leave a submenu, a menu, or nothing.
    fn back(&self) -> bool {
        let mut place = self.place.borrow_mut();
        let Some(current) = place.as_mut() else { return false };
        if current.path.pop().is_none() {
            *place = None;
            self.watch.take();
        }
        drop(place);
        self.show();
        true
    }

    fn choices(self: &Rc<Self>, shell: &Shell) -> Vec<Choice> {
        let place = self.place.borrow();
        let picker = self.picker.borrow().upgrade();
        let tell = |text: String| {
            if let Some(picker) = &picker {
                picker.when_empty(text);
            }
        };
        let Some(place) = place.as_ref() else {
            let items = match shell.tray.items.get() {
                Reading::Ready(items) => items,
                Reading::Unavailable => {
                    tell(tr!("Another program shows the icons of applications"));
                    return Vec::new();
                }
                Reading::Failed(reason) => {
                    tell(reason);
                    return Vec::new();
                }
                Reading::Unknown => Vec::new(),
            };
            tell(tr!("No running application has an icon"));
            return items.into_iter().map(|item| self.item(shell, item)).collect();
        };
        match place.rows() {
            Reading::Ready(rows) => {
                tell(tr!("This menu is empty"));
                rows.into_iter().filter(|row| row.enabled).map(|row| self.row(shell, row)).collect()
            }
            Reading::Failed(reason) => {
                tell(reason);
                Vec::new()
            }
            Reading::Unknown | Reading::Unavailable => {
                tell(tr!("Checking…"));
                Vec::new()
            }
        }
    }

    fn item(self: &Rc<Self>, shell: &Shell, item: Rc<Item>) -> Choice {
        let (drawn, shown) = (shell.clone(), Rc::clone(&item));
        let (this, sender) = (Rc::clone(self), shell.clone());
        Choice::line(
            item.key(),
            item.title(),
            move || {
                let look = shown.look.get();
                let (title, tip) = look.map(|look| (look.title, look.tooltip)).unwrap_or_default();
                let detail = tip.lines().find(|line| *line != title).unwrap_or_default().to_owned();
                let end = shown.has_menu().then(|| drawn.icon(Icon::Next));
                picker::row(&icon(&drawn, &shown, 24), &title, &detail, end)
            },
            move |_| {
                let Some(menu) = item.menu() else {
                    item.activate((0, 0), activation_token());
                    return sender.dismiss();
                };
                let list = Rc::downgrade(&this);
                let watch = menu.rows.subscribe(move |_| {
                    if let Some(picker) = list.upgrade().and_then(|list| list.picker.borrow().upgrade()) {
                        picker.refresh();
                    }
                });
                *this.place.borrow_mut() = Some(Place { menu, path: Vec::new() });
                *this.watch.borrow_mut() = Some(watch);
                this.show();
            },
        )
    }

    fn row(self: &Rc<Self>, shell: &Shell, row: Row) -> Choice {
        let (drawn, title, toggle) = (shell.clone(), row.label.clone(), row.toggle);
        let nested = row.submenu.is_some();
        let (this, sender) = (Rc::clone(self), shell.clone());
        Choice::line(
            row.id.to_string(),
            row.label,
            move || {
                let end = match toggle {
                    Some(Toggle::Check(true) | Toggle::Radio(true)) => Some(Icon::Complete),
                    _ => nested.then_some(Icon::Next),
                };
                picker::row(&gtk::Box::default(), &title, "", end.map(|icon| drawn.icon(icon)))
            },
            move |_| {
                let mut place = this.place.borrow_mut();
                let Some(place) = place.as_mut() else { return };
                if nested {
                    place.menu.open_submenu(row.id);
                    place.path.push(row.id);
                    let this = Rc::clone(&this);
                    glib::idle_add_local_once(move || this.show());
                } else {
                    place.menu.choose(row.id, activation_token());
                    sender.dismiss();
                }
            },
        )
    }
}

/// Every application, shown or hidden, and its menu. Returns nothing after telling the user why
/// there is nothing to show.
pub fn dialog(shell: &Shell) -> Option<adw::Dialog> {
    let reason = match shell.tray.items.get() {
        _ if !shell.settings.top_bar.tray.enable => {
            Some(tr!("Turn them on with programs.atowm.topBar.tray.enable."))
        }
        Reading::Ready(items) => items.is_empty().then(|| tr!("No running app has one.")),
        Reading::Unknown => Some(tr!("The service has not answered yet. Try again in a moment.")),
        Reading::Unavailable => Some(tr!("Another program shows them.")),
        Reading::Failed(reason) => Some(reason),
    };
    if let Some(reason) = reason {
        shell.send(Msg::Problem(tr!("No tray icons"), reason));
        return None;
    }
    let list: Rc<List> = Rc::default();
    let (source, owner, inside) = (shell.clone(), Rc::clone(&list), Rc::clone(&list));
    let picker = Picker::new(
        shell,
        Options {
            title: tr!("Tray Icons"),
            keys: Box::new(move |_, _| {
                let back = inside.place.borrow().is_some().then(|| ("←", tr!("Back")));
                back.into_iter().collect()
            }),
            list: Box::new(move |_| owner.choices(&source)),
            ..Options::default()
        },
    );
    *list.picker.borrow_mut() = Rc::downgrade(&picker);
    let keys = gtk::EventControllerKey::new();
    keys.set_propagation_phase(gtk::PropagationPhase::Capture);
    let owner = Rc::clone(&list);
    keys.connect_key_pressed(move |_, key, _, _| {
        let back = matches!(key, gdk::Key::Left | gdk::Key::BackSpace);
        if back && owner.back() { glib::Propagation::Stop } else { glib::Propagation::Proceed }
    });
    picker.page.root.add_controller(keys);
    let dialog = picker.dialog(shell, Width::Compact, vec![shell.tray.items.subscribe(picker.refresher())]);
    dialog.connect_closed(move |_| {
        list.place.take();
        list.watch.take();
    });
    Some(dialog)
}
