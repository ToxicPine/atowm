//! A list to search and choose from with the keyboard.
//!
//! Only the rows on screen exist as widgets, so a long history opens as fast as a short menu.

use super::{
    frame::{self, Hints, MainAction, Width},
    unfolding::{self, Entry, Row},
};
use crate::shell::Shell;
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::Subscription;
use gtk::{gdk, gio, glib};
use std::{
    cell::{Cell, RefCell},
    collections::HashMap,
    rc::{Rc, Weak},
    time::{Duration, Instant},
};

/// How far a list can make its open dialog grow.
const GROWN: i32 = 320;
/// How far the pointer has to go before it opens another entry. Opening one moves the others.
const REACH: f64 = 16.0;

/// What a row looks like.
#[derive(Clone)]
pub enum Shape {
    /// Makes the widget when the row scrolls into view.
    Line(Rc<dyn Fn() -> gtk::Widget>),
    /// The selected one opens in place.
    Entry(Rc<Entry>),
}

/// One row.
pub struct Choice {
    /// Tells it from the others when the list changes.
    pub key: String,
    /// What a screen reader calls it.
    pub name: String,
    /// The heading above this row and those after it with the same one. Often empty.
    pub section: String,
    pub shape: Shape,
    pub choose: Rc<dyn Fn(gdk::ModifierType)>,
    /// What Delete does to it.
    pub remove: Option<Rc<dyn Fn()>>,
}

impl Choice {
    /// A plain line. `draw` makes it when it scrolls into view.
    pub fn line(
        key: impl Into<String>,
        name: impl Into<String>,
        draw: impl Fn() -> gtk::Widget + 'static,
        choose: impl Fn(gdk::ModifierType) + 'static,
    ) -> Self {
        Self {
            key: key.into(),
            name: name.into(),
            section: String::new(),
            shape: Shape::Line(Rc::new(draw)),
            choose: Rc::new(choose),
            remove: None,
        }
    }

    /// Nothing about the row has to change.
    fn is_same(&self, other: &Self) -> bool {
        let same = |one: &Rc<Entry>, other: &Rc<Entry>| Rc::ptr_eq(&one.data, &other.data);
        self.key == other.key
            && matches!((&self.shape, &other.shape), (Shape::Entry(one), Shape::Entry(other)) if same(one, other))
    }

    /// Whether Enter does something.
    fn acts(&self) -> bool {
        match &self.shape {
            Shape::Line(_) => true,
            Shape::Entry(entry) => entry.main.is_some(),
        }
    }
}

/// Lists the choices for a search.
type List = Box<dyn Fn(&str) -> Vec<Choice>>;
/// Keys that only one list has, for a search and for whether anything is selected.
type Keys = Box<dyn Fn(&str, bool) -> Vec<(&'static str, String)>>;

/// The entries on screen.
#[derive(Default)]
struct Entries {
    rows: RefCell<HashMap<gtk::ListItem, Rc<Row>>>,
    /// The list itself is changing, so nothing should move.
    still: Cell<bool>,
}

pub struct Options {
    pub title: String,
    /// The search field's hint. A menu without one has no search field.
    pub placeholder: Option<String>,
    /// Shown when nothing matches.
    pub empty: String,
    /// What Enter does.
    pub enter: String,
    pub keys: Keys,
    /// Show the headings of the choices.
    pub sections: bool,
    /// The rows are entries that open in place.
    pub entries: bool,
    pub list: List,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            title: String::new(),
            placeholder: None,
            empty: String::new(),
            enter: tr!("Open"),
            keys: Box::new(|_, _| Vec::new()),
            sections: false,
            entries: false,
            list: Box::new(|_| Vec::new()),
        }
    }
}

/// Its widgets only hold weak references to it, so keep it for as long as they are open.
pub struct Picker {
    title: String,
    pub page: frame::Page,
    pub search: Option<gtk::SearchEntry>,
    scroll: gtk::ScrolledWindow,
    model: gio::ListStore,
    selection: gtk::SingleSelection,
    view: gtk::ListView,
    pages: gtk::Stack,
    empty: gtk::Label,
    /// What the empty list says when there is nothing to tell.
    nothing: RefCell<String>,
    /// Something to know about the list, such as that it is still growing, and its details.
    told: RefCell<(String, Option<String>)>,
    notice: gtk::Label,
    counter: gtk::Label,
    list: List,
    /// None if the rows are plain lines.
    entries: Option<Rc<Entries>>,
    hints: Hints,
    enter: String,
    keys: Keys,
    /// Where the pointer was last, and where it was when an entry was selected.
    pointer: Cell<Option<(f64, f64)>>,
    reached: Cell<Option<(f64, f64)>>,
    /// The wheel moved the entries under a resting pointer.
    wheel: Cell<bool>,
    /// Keep the selected entry in view until it has opened.
    follow: Cell<bool>,
    settled: Cell<Option<Instant>>,
    /// The button of the open entry that waits for the focus.
    button: Cell<Option<usize>>,
    /// The Delete key, for as long as it is down.
    held: Cell<Option<u32>>,
}

/// The field at the top of a dialog that says what to search.
pub fn search(text: &str) -> gtk::SearchEntry {
    let classes = ["picker-search"];
    let entry =
        gtk::SearchEntry::builder().placeholder_text(text).search_delay(0).css_classes(classes).build();
    entry.update_property(&[gtk::accessible::Property::Label(text)]);
    entry
}

fn choice(object: Option<glib::Object>) -> Option<glib::BoxedAnyObject> {
    object?.downcast().ok()
}

fn factory(shell: &Shell, view: &gtk::ListView, entries: Option<&Rc<Entries>>) -> gtk::SignalListItemFactory {
    let factory = gtk::SignalListItemFactory::new();
    let as_item = |item: &glib::Object| item.downcast_ref::<gtk::ListItem>().expect("a list item").clone();
    // The width of the list, or the most it can get while the dialog has none.
    let (view, here) = (view.downgrade(), shell.clone());
    let width = move || match view.upgrade() {
        Some(view) if view.width() > 0 => view.width(),
        Some(view) => Width::Regular.on(super::monitor_of(&view).or_else(|| here.focused_monitor()).as_ref()),
        None => 0,
    };
    if let Some(entries) = entries {
        let (entries, width) = (Rc::downgrade(entries), width.clone());
        factory.connect_setup(move |_, item| {
            let item = as_item(item);
            item.set_focusable(false);
            item.set_activatable(false);
            let (entries, width) = (entries.clone(), width.clone());
            item.connect_selected_notify(move |item| {
                let Some(entries) = entries.upgrade() else { return };
                let row = entries.rows.borrow().get(item).cloned();
                if let Some(row) = row {
                    row.open(item.is_selected(), !entries.still.get(), width());
                }
            });
        });
    }
    let (shell, shown) = (shell.clone(), entries.map(Rc::downgrade));
    factory.connect_bind(move |_, item| {
        let item = as_item(item);
        let Some(object) = choice(item.item()) else { return };
        let choice = object.borrow::<Choice>();
        item.set_accessible_label(&choice.name);
        match &choice.shape {
            Shape::Line(draw) => item.set_child(Some(&draw())),
            Shape::Entry(entry) => {
                let choose = Rc::clone(&choice.choose);
                let choose = Rc::new(move || choose(gdk::ModifierType::empty()));
                let row = Row::new(&shell, Rc::clone(entry), choose, choice.remove.clone());
                row.open(item.is_selected(), false, width());
                item.set_child(Some(&row.root));
                if let Some(entries) = shown.as_ref().and_then(Weak::upgrade) {
                    entries.rows.borrow_mut().insert(item, Rc::new(row));
                }
            }
        }
    });
    let shown = entries.map(Rc::downgrade);
    factory.connect_unbind(move |_, item| {
        let item = as_item(item);
        item.set_child(gtk::Widget::NONE);
        if let Some(entries) = shown.as_ref().and_then(Weak::upgrade) {
            entries.rows.borrow_mut().remove(&item);
        }
    });
    factory
}

impl Picker {
    pub fn new(shell: &Shell, options: Options) -> Rc<Self> {
        Self::with_action(shell, options, None)
    }

    /// `main` acts on the whole list.
    pub fn with_action(shell: &Shell, options: Options, main: Option<&MainAction>) -> Rc<Self> {
        let model = gio::ListStore::new::<glib::BoxedAnyObject>();
        // The list is in order already. This only tells GTK where a section starts.
        let sections = gtk::CustomSorter::new(|a, b| {
            let section = |object: &glib::Object| {
                choice(Some(object.clone())).map(|it| it.borrow::<Choice>().section.clone())
            };
            if section(a) == section(b) { gtk::Ordering::Equal } else { gtk::Ordering::Smaller }
        });
        let sorted = gtk::SortListModel::builder().model(&model).section_sorter(&sections).build();
        let selection = gtk::SingleSelection::builder().model(&sorted).autoselect(true).build();
        let entries = options.entries.then(Rc::<Entries>::default);
        let view = gtk::ListView::builder()
            .model(&selection)
            // GTK also selects the row that comes to be under the pointer when others change their size.
            .single_click_activate(entries.is_none())
            .css_classes(["picker", "navigation-sidebar"])
            .build();
        if entries.is_some() {
            view.add_css_class("entries");
            // Otherwise a row that scrolls gets no more than its smallest height.
            view.set_vscroll_policy(gtk::ScrollablePolicy::Natural);
        }
        view.set_factory(Some(&factory(shell, &view, entries.as_ref())));
        if options.sections {
            let headers = gtk::SignalListItemFactory::new();
            headers.connect_bind(|_, header| {
                let header = header.downcast_ref::<gtk::ListHeader>().expect("a list header");
                let section = choice(header.item()).map(|it| it.borrow::<Choice>().section.clone());
                let title =
                    super::label(&section.unwrap_or_default(), &["picker-section", "caption-heading"]);
                header.set_child(Some(&title));
            });
            view.set_header_factory(Some(&headers));
        }
        view.connect_activate(|view, index| {
            if let Some(object) = choice(view.model().and_then(|model| model.item(index))) {
                let run = Rc::clone(&object.borrow::<Choice>().choose);
                run(gdk::ModifierType::empty());
            }
        });
        let scroll = gtk::ScrolledWindow::builder()
            .hscrollbar_policy(gtk::PolicyType::Never)
            .propagate_natural_height(true)
            .max_content_height(480)
            .min_content_height(56)
            .child(&view)
            .build();
        let pages = gtk::Stack::builder().vhomogeneous(false).css_classes(["picker-pages"]).build();
        pages.add_named(&scroll, Some("list"));
        let empty = super::empty(&options.empty);
        pages.add_named(&empty, Some("empty"));

        let content = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let search = options.placeholder.map(|text| {
            let entry = search(&text);
            content.append(&entry);
            entry
        });
        let notice = super::label("", &["picker-notice", "caption", "dimmed"]);
        notice.set_visible(false);
        content.append(&notice);
        content.append(&pages);
        let hints = Hints::default();
        let page = frame::Page::new(shell, &options.title, "", &content, &hints, main);
        page.root.add_css_class("picker-page");
        let counter = super::label("", &["picker-counter", "caption", "dimmed", "numeric"]);
        page.note(&counter);
        super::set_class(&page.root, "menu", search.is_none());
        let list = options.list;
        let picker = Rc::new(Self {
            title: options.title,
            page,
            search,
            scroll,
            model,
            selection,
            view,
            pages,
            empty,
            nothing: RefCell::new(options.empty),
            told: RefCell::default(),
            notice,
            counter,
            list,
            entries,
            hints,
            enter: options.enter,
            keys: options.keys,
            pointer: Cell::default(),
            reached: Cell::default(),
            wheel: Cell::default(),
            follow: Cell::default(),
            settled: Cell::default(),
            button: Cell::default(),
            held: Cell::default(),
        });
        picker.connect(shell);
        picker.refresh();
        picker
    }

    /// Put the picker in a dialog of its own. The subscriptions end when it closes.
    pub fn dialog(self: &Rc<Self>, shell: &Shell, width: Width, watches: Vec<Subscription>) -> adw::Dialog {
        let dialog = frame::dialog(shell, &self.title, width, &self.page.root);
        let (picker, watches) = (Rc::clone(self), Cell::new(watches));
        dialog.connect_closed(move |_| {
            drop(watches.take());
            picker.model.remove_all();
        });
        dialog.set_focus(Some(&self.start()));
        dialog
    }

    /// Refresh whenever a state changes.
    pub fn refresher<T>(self: &Rc<Self>) -> impl Fn(&T) + 'static {
        let picker = Rc::downgrade(self);
        move |_| {
            if let Some(picker) = picker.upgrade() {
                picker.refresh();
            }
        }
    }

    fn connect(self: &Rc<Self>, shell: &Shell) {
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let this: Weak<Self> = Rc::downgrade(self);
        keys.connect_key_pressed(move |_, key, code, modifiers| {
            this.upgrade().map_or(glib::Propagation::Proceed, |this| {
                if matches!(key, gdk::Key::Delete | gdk::Key::KP_Delete) {
                    this.delete(code, modifiers)
                } else {
                    this.key(key, modifiers)
                }
            })
        });
        let this = Rc::downgrade(self);
        keys.connect_key_released(move |_, _, code, _| {
            if let Some(this) = this.upgrade().filter(|this| this.held.get() == Some(code)) {
                this.held.set(None);
            }
        });
        self.page.root.add_controller(keys);
        // A row that appears under a resting pointer must not take the selection.
        self.view.set_can_target(false);
        let motion = gtk::EventControllerMotion::new();
        let this = Rc::downgrade(self);
        motion.connect_motion(move |motion, _, _| {
            // The position on the surface. The one in the list changes as the dialog opens.
            let Some(position) = motion.current_event().and_then(|event| event.position()) else { return };
            let Some(this) = this.upgrade() else { return };
            if this.pointer.replace(Some(position)).is_some_and(|last| last != position) {
                this.view.set_can_target(true);
            }
        });
        self.page.root.add_controller(motion);
        if self.entries.is_some() {
            self.open_entries();
        }
        let this = Rc::downgrade(self);
        self.selection.connect_selected_notify(move |_| {
            if let Some(this) = this.upgrade() {
                this.count();
                this.hint();
            }
        });
        if let Some(search) = &self.search {
            // The entry keeps Escape to itself, so the dialog never sees it.
            let shell = shell.clone();
            search.connect_stop_search(move |_| shell.dismiss());
            // Typing from a button continues the search.
            search.set_key_capture_widget(Some(&self.page.root));
            // GTK also announces the empty search that a new entry has.
            let (this, last) = (Rc::downgrade(self), RefCell::new(self.query()));
            search.connect_search_changed(move |_| {
                let Some(this) = this.upgrade() else { return };
                let query = this.query();
                if last.replace(query.clone()) != query {
                    this.refresh();
                    this.select(0);
                }
            });
        }
    }

    /// Open the entry that the pointer or the wheel reaches.
    fn open_entries(self: &Rc<Self>) {
        let motion = gtk::EventControllerMotion::new();
        let this = Rc::downgrade(self);
        motion.connect_motion(move |motion, _, y| {
            let position = motion.current_event().and_then(|event| event.position());
            if let (Some(this), Some(position)) = (this.upgrade(), position) {
                this.point(position, y);
            }
        });
        self.view.add_controller(motion);
        let wheel = gtk::EventControllerScroll::new(gtk::EventControllerScrollFlags::VERTICAL);
        wheel.set_propagation_phase(gtk::PropagationPhase::Capture);
        let this = Rc::downgrade(self);
        wheel.connect_scroll(move |_, _, _| {
            if let Some(this) = this.upgrade() {
                this.view.set_can_target(true);
                this.wheel.set(true);
                this.follow.set(false);
            }
            glib::Propagation::Proceed
        });
        self.scroll.add_controller(wheel);
        let this = Rc::downgrade(self);
        self.selection.connect_selected_notify(move |_| {
            if let Some(this) = this.upgrade() {
                this.settle();
            }
        });
    }

    fn point(&self, position: (f64, f64), y: f64) {
        let wheel = self.wheel.take();
        // GTK also reports a resting pointer when the rows below it move.
        let moved = self.pointer.get() != Some(position);
        let reached = self.reached.get().is_none_or(|(x, y)| (x - position.0).hypot(y - position.1) >= REACH);
        if !(wheel || moved && reached) {
            return;
        }
        let Some(entries) = &self.entries else { return };
        let below = entries.rows.borrow().iter().find_map(|(item, row)| {
            let bounds = row.root.compute_bounds(&self.view)?;
            (f64::from(bounds.y())..f64::from(bounds.y() + bounds.height()))
                .contains(&y)
                .then(|| item.position())
        });
        if let Some(index) = below.filter(|index| *index != self.selection.selected()) {
            self.reached.set(Some(position));
            self.follow.set(!wheel);
            self.selection.set_selected(index);
        }
    }

    /// Follow an entry while it opens.
    fn settle(self: &Rc<Self>) {
        let end = Instant::now() + Duration::from_millis(u64::from(unfolding::TIME) + 50);
        if self.settled.replace(Some(end)).is_some() {
            return;
        }
        let this = Rc::downgrade(self);
        self.view.add_tick_callback(move |view, _| {
            let Some(this) = this.upgrade() else { return glib::ControlFlow::Break };
            this.grow();
            let index = this.selection.selected();
            if this.follow.get() && index < this.model.n_items() {
                view.scroll_to(index, gtk::ListScrollFlags::empty(), None);
            }
            if let Some(button) = this.button.get()
                && this.opened().is_some_and(|row| row.focus_button(button))
            {
                this.button.set(None);
            }
            if this.settled.get().is_some_and(|end| Instant::now() < end) {
                return glib::ControlFlow::Continue;
            }
            this.settled.set(None);
            this.button.set(None);
            this.hint();
            glib::ControlFlow::Break
        });
    }

    /// Show the keys that do something now.
    pub fn hint(&self) {
        let (query, selected) = (self.query(), self.selected());
        let mut keys = Vec::new();
        if let Some(selected) = &selected {
            let choice = selected.borrow::<Choice>();
            keys.push(("↑↓", tr!("Select")));
            if self.opened().is_some_and(|row| row.overflow().is_some()) {
                keys.push(("Ctrl+↑↓", tr!("Scroll")));
            }
            if choice.acts() {
                keys.push(("Enter", self.enter.clone()));
            }
            if self.entries.is_some() {
                keys.push(("Tab", tr!("Actions")));
            }
            if choice.remove.is_some() {
                keys.push(("Delete", tr!("Remove")));
            }
        }
        keys.extend((self.keys)(&query, selected.is_some()));
        keys.push(("Esc", tr!("Close")));
        self.hints.set(keys);
    }

    /// The entry that is open.
    fn opened(&self) -> Option<Rc<Row>> {
        let rows = self.entries.as_ref()?.rows.borrow();
        // A row that is about to go can still say that it is selected.
        let selected = self.selection.selected_item()?;
        rows.iter().find_map(|(item, row)| (item.item()? == selected).then(|| Rc::clone(row)))
    }

    pub fn query(&self) -> String {
        self.search.as_ref().map(|entry| entry.text().trim().to_owned()).unwrap_or_default()
    }

    /// List the choices again, and keep the selection where it was.
    pub fn refresh(self: &Rc<Self>) {
        let key = self.key_of_selected();
        let choices = (self.list)(&self.query());
        let same = choices.iter().position(|choice| Some(&choice.key) == key.as_ref());
        let position = same.map_or(self.selection.selected(), |index| index as u32);
        let count = choices.len() as u32;
        let old: Vec<_> = self.model.iter::<glib::BoxedAnyObject>().flatten().collect();
        // Rows that stay keep their focus.
        let is_kept = |(old, new): &(&glib::BoxedAnyObject, &Choice)| old.borrow::<Choice>().is_same(new);
        let start = old.iter().zip(&choices).take_while(is_kept).count();
        let end = old[start..].iter().rev().zip(choices[start..].iter().rev()).take_while(is_kept).count();
        let changed = (old.len() - start - end) as u32;
        let new: Vec<_> = choices
            .into_iter()
            .take(count as usize - end)
            .skip(start)
            .map(glib::BoxedAnyObject::new)
            .collect();
        let had_focus = self.view.focus_child().is_some() || self.empty.has_focus();
        let button = self.opened().and_then(|row| row.focused());
        self.keep_still(true);
        self.model.splice(start as u32, changed, &new);
        self.pages.set_visible_child_name(if count == 0 { "empty" } else { "list" });
        self.grow();
        let moved = start + end == 0 || self.selection.selected() != position;
        if position != gtk::INVALID_LIST_POSITION && count > 0 && moved {
            self.select(position.min(count - 1));
        }
        // The new version of an entry has the same buttons, but only once it is on screen.
        self.button.set(button.filter(|_| same.is_some()));
        if button.is_some() || had_focus && self.view.focus_child().is_none() {
            self.focus();
        }
        self.keep_still(false);
        self.explain();
        self.count();
        self.hint();
        if self.entries.is_some() {
            self.settle();
        }
    }

    /// What has the keyboard first. Without any focus, the dialog would not even see Escape.
    fn start(&self) -> gtk::Widget {
        match &self.search {
            Some(search) => search.clone().upcast(),
            None if self.model.n_items() == 0 => self.empty.clone().upcast(),
            None => self.view.clone().upcast(),
        }
    }

    fn focus(&self) {
        self.start().grab_focus();
        if let Some(search) = &self.search {
            search.set_position(-1);
        }
    }

    fn keep_still(&self, still: bool) {
        if let Some(entries) = &self.entries {
            entries.still.set(still);
        }
    }

    /// An open dialog only makes room for a larger minimum, so ask for one when more rows arrive.
    fn grow(&self) {
        let width = if self.view.width() > 0 { self.view.width() } else { -1 };
        let (_, height, _, _) = self.view.measure(gtk::Orientation::Vertical, width);
        // `GtkListView` measures its rows as if no text wrapped, then shows them at full height.
        let shown = self.scroll.vadjustment();
        let height = if shown.upper() > shown.page_size() { shown.upper() as i32 } else { height };
        if self.page.root.is_mapped() && height > self.scroll.min_content_height() {
            self.scroll.set_min_content_height(height.min(GROWN));
        }
    }

    /// Say where in a searchable list the selection is.
    fn count(&self) {
        let (now, all) = (self.selection.selected(), self.model.n_items());
        let shown = self.search.is_some() && all > 0 && now < all;
        self.counter.set_text(&if shown { format!("{}/{all}", now + 1) } else { String::new() });
    }

    /// Show a message above the list, or in its place while it is empty. `detail` is a tooltip.
    pub fn tell(&self, text: String, detail: Option<String>) {
        self.told.replace((text, detail));
        self.explain();
    }

    /// What to say while the list is empty.
    pub fn when_empty(&self, text: String) {
        self.nothing.replace(text);
        self.explain();
    }

    fn explain(&self) {
        let (told, nothing) = (self.told.borrow(), self.nothing.borrow());
        let (text, detail) = (told.0.as_str(), told.1.as_deref());
        self.notice.set_text(text);
        self.notice.set_visible(self.model.n_items() > 0 && !text.is_empty());
        self.notice.set_tooltip_text(detail);
        self.empty.set_text(if text.is_empty() { &nothing } else { text });
        self.empty.set_tooltip_text(detail);
    }

    pub fn select(&self, index: u32) {
        if index < self.model.n_items() {
            // The search field keeps the focus if there is one.
            let focus = match self.search {
                Some(_) => gtk::ListScrollFlags::empty(),
                None => gtk::ListScrollFlags::FOCUS,
            };
            self.view.scroll_to(index, gtk::ListScrollFlags::SELECT | focus, None);
        }
    }

    fn selected(&self) -> Option<glib::BoxedAnyObject> {
        choice(self.selection.selected_item())
    }

    pub fn key_of_selected(&self) -> Option<String> {
        self.selected().map(|object| object.borrow::<Choice>().key.clone())
    }

    /// Rows that fit on screen, less one to keep some context.
    fn screenful(&self) -> i32 {
        let rows = self.model.n_items().max(1) as f64;
        let adjustment = self.view.vadjustment();
        let height = adjustment.as_ref().map_or(0.0, |it| it.page_size());
        let total = adjustment.as_ref().map_or(1.0, |it| it.upper().max(1.0));
        ((height / total * rows) as i32 - 1).max(1)
    }

    fn key(&self, key: gdk::Key, modifiers: gdk::ModifierType) -> glib::Propagation {
        let last = self.model.n_items() as i32 - 1;
        let now = self.selection.selected() as i32;
        let typing = !self.query().is_empty();
        let editing = self.search.as_ref().is_some_and(|entry| {
            // The entry's own text widget has the focus.
            entry.focus_child().is_some()
        });
        if let Some(done) = self.entry_key(key, modifiers) {
            return done;
        }
        let to = match key {
            gdk::Key::Up | gdk::Key::KP_Up => now - 1,
            gdk::Key::Down | gdk::Key::KP_Down => now + 1,
            gdk::Key::Page_Up | gdk::Key::KP_Page_Up => now - self.screenful(),
            gdk::Key::Page_Down | gdk::Key::KP_Page_Down => now + self.screenful(),
            gdk::Key::Home | gdk::Key::KP_Home if !typing => 0,
            gdk::Key::End | gdk::Key::KP_End if !typing => last,
            gdk::Key::Return | gdk::Key::KP_Enter if editing || self.search.is_none() => {
                if let Some(selected) = self.selected() {
                    let run = Rc::clone(&selected.borrow::<Choice>().choose);
                    run(modifiers);
                }
                return glib::Propagation::Stop;
            }
            _ => return glib::Propagation::Proceed,
        };
        if last >= 0 {
            self.view.set_can_target(false);
            self.reached.set(self.pointer.get());
            self.follow.set(true);
            // The button that had the focus closes with its entry.
            if self.view.focus_child().is_some() {
                self.focus();
            }
            self.select(to.clamp(0, last) as u32);
        }
        glib::Propagation::Stop
    }

    /// Delete edits the search first. Holding it down never goes on to the rows.
    fn delete(&self, code: u32, modifiers: gdk::ModifierType) -> glib::Propagation {
        use gdk::ModifierType as Held;
        let others = Held::SHIFT_MASK | Held::CONTROL_MASK | Held::ALT_MASK | Held::SUPER_MASK;
        let editing = self.search.as_ref().is_some_and(|entry| {
            let more = entry.position() < entry.text().chars().count() as i32;
            entry.focus_child().is_some() && (more || entry.selection_bounds().is_some())
        });
        let repeated = self.held.replace(Some(code)) == Some(code);
        if editing || modifiers.intersects(others) {
            return glib::Propagation::Proceed;
        }
        let remove = self.selected().and_then(|it| it.borrow::<Choice>().remove.clone());
        if let Some(remove) = remove.filter(|_| !repeated) {
            remove();
        }
        glib::Propagation::Stop
    }

    /// The keys that only an open entry has.
    fn entry_key(&self, key: gdk::Key, modifiers: gdk::ModifierType) -> Option<glib::Propagation> {
        let row = self.opened()?;
        if modifiers.contains(gdk::ModifierType::CONTROL_MASK) {
            let (text, step) = (row.overflow(), f64::from(unfolding::LINE));
            let (page, all) = text.as_ref().map_or((0.0, 0.0), |text| (text.page_size(), text.upper()));
            let by = match key {
                gdk::Key::Up | gdk::Key::KP_Up => -step,
                gdk::Key::Down | gdk::Key::KP_Down => step,
                gdk::Key::Page_Up | gdk::Key::KP_Page_Up => -page,
                gdk::Key::Page_Down | gdk::Key::KP_Page_Down => page,
                gdk::Key::Home | gdk::Key::KP_Home => -all,
                gdk::Key::End | gdk::Key::KP_End => all,
                _ => return None,
            };
            // They never select another entry, even if there is nothing to scroll.
            if let Some(text) = text {
                text.set_value(text.value() + by);
            }
            return Some(glib::Propagation::Stop);
        }
        let leaving = key == gdk::Key::Tab && self.view.focus_child().is_none();
        (leaving && row.focus()).then_some(glib::Propagation::Stop)
    }
}

/// Something at the start, a title, an optional second line and perhaps something at the end.
pub fn row(
    start: &impl IsA<gtk::Widget>,
    title: &str,
    detail: &str,
    end: Option<impl IsA<gtk::Widget>>,
) -> gtk::Widget {
    let line = gtk::Box::builder().css_classes(["choice"]).build();
    line.append(start);
    line.append(&labels(title, detail));
    if let Some(end) = end {
        line.append(&end);
    }
    line.upcast()
}

/// For a row with nothing at its end.
pub const NOTHING: Option<gtk::Widget> = None;

/// A short text for the end of a row.
pub fn remark(text: &str) -> Option<gtk::Label> {
    (!text.is_empty()).then(|| super::label(text, &["caption", "dimmed"]))
}

fn labels(title: &str, detail: &str) -> gtk::Box {
    let text = super::lines();
    text.append(&super::label(title, &["title"]));
    if !detail.is_empty() {
        text.append(&super::label(detail, &["caption", "dimmed"]));
    }
    text
}

/// Every word of the query, in any order.
pub fn matches(haystack: &str, query: &str) -> bool {
    let haystack = haystack.to_lowercase();
    query.to_lowercase().split_whitespace().all(|word| haystack.contains(word))
}
