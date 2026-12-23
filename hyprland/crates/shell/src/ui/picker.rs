//! A list to search and choose from with the keyboard.
//!
//! Only the rows on screen exist as widgets, so a long history opens as fast as a short menu.

use super::frame::{self, Hints, MainAction, Width};
use crate::shell::Shell;
use adw::prelude::*;
use atowm_services::Subscription;
use gtk::{gdk, gio, glib};
use std::{
    cell::{Cell, RefCell},
    rc::{Rc, Weak},
};

/// How far a list can make its open dialog grow.
const GROWN: i32 = 320;

/// One row. `draw` runs when it scrolls into view.
pub struct Choice {
    pub name: String,
    /// The heading above this row and those after it with the same one. Often empty.
    pub section: String,
    pub draw: Rc<dyn Fn() -> gtk::Widget>,
    pub choose: Rc<dyn Fn(gdk::ModifierType)>,
    /// What Delete does to it.
    pub remove: Option<Rc<dyn Fn()>>,
}

/// Lists the choices for a search.
type List = Box<dyn Fn(&str) -> Vec<Choice>>;

/// Hears which choice is selected.
type Follower = Box<dyn Fn(u32)>;

pub struct Options {
    pub title: String,
    /// The search field's hint. A menu without one has no search field.
    pub placeholder: Option<String>,
    /// Shown when nothing matches.
    pub empty: String,
    pub hints: Vec<(&'static str, String)>,
    /// Show the headings of the choices.
    pub sections: bool,
    pub list: List,
}

/// Its widgets only hold weak references to it, so keep it for as long as they are open.
pub struct Picker {
    title: String,
    pub root: adw::ToolbarView,
    pub page: frame::Page,
    pub search: Option<gtk::SearchEntry>,
    pub scroll: gtk::ScrolledWindow,
    model: gio::ListStore,
    selection: gtk::SingleSelection,
    view: gtk::ListView,
    pages: gtk::Stack,
    empty: gtk::Label,
    /// What the empty list says when there is no notice.
    nothing: RefCell<String>,
    /// Something to know about the list, such as that it is still growing.
    notice: gtk::Label,
    counter: gtk::Label,
    list: List,
    content: gtk::Box,
    selected: RefCell<Option<Follower>>,
}

fn choice(object: Option<glib::Object>) -> Option<glib::BoxedAnyObject> {
    object?.downcast().ok()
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
        let factory = gtk::SignalListItemFactory::new();
        factory.connect_bind(|_, item| {
            let item = item.downcast_ref::<gtk::ListItem>().expect("a list item");
            if let Some(object) = choice(item.item()) {
                let choice = object.borrow::<Choice>();
                item.set_child(Some(&(choice.draw)()));
                item.set_accessible_label(&choice.name);
            }
        });
        factory.connect_unbind(|_, item| {
            item.downcast_ref::<gtk::ListItem>().expect("a list item").set_child(gtk::Widget::NONE);
        });
        let view = gtk::ListView::builder()
            .model(&selection)
            .factory(&factory)
            .single_click_activate(true)
            .css_classes(["picker", "navigation-sidebar"])
            .build();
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
        let empty = gtk::Label::builder()
            .label(&options.empty)
            .css_classes(["picker-empty", "dimmed"])
            .wrap(true)
            .build();
        pages.add_named(&empty, Some("empty"));

        let content = gtk::Box::new(gtk::Orientation::Vertical, 0);
        let search = options.placeholder.map(|text| {
            let entry = gtk::SearchEntry::builder()
                .placeholder_text(&text)
                .search_delay(0)
                .css_classes(["picker-search"])
                .build();
            entry.update_property(&[gtk::accessible::Property::Label(&text)]);
            content.append(&entry);
            entry
        });
        let notice = super::label("", &["picker-notice", "caption", "dimmed"]);
        notice.set_visible(false);
        content.append(&notice);
        content.append(&pages);
        let hints = Hints::default();
        let page = frame::Page::new(shell, &options.title, "", &content, &hints, main);
        hints.set(&options.hints);
        let root = page.root.clone();
        root.add_css_class("picker-page");
        let counter = super::label("", &["picker-counter", "caption", "dimmed", "numeric"]);
        page.note(&counter);
        super::set_class(&root, "menu", search.is_none());
        let list = options.list;
        let picker = Rc::new(Self {
            title: options.title,
            root,
            page,
            search,
            scroll,
            model,
            selection,
            view,
            pages,
            empty,
            nothing: RefCell::new(options.empty),
            notice,
            counter,
            list,
            content,
            selected: RefCell::default(),
        });
        picker.connect(shell);
        picker.refresh();
        picker
    }

    /// Put the picker in a dialog of its own. The subscriptions end when it closes.
    pub fn dialog(self: &Rc<Self>, shell: &Shell, width: Width, watches: Vec<Subscription>) -> adw::Dialog {
        let dialog = frame::dialog(shell, &self.title, width, &self.root);
        let (picker, watches) = (Rc::clone(self), Cell::new(watches));
        dialog.connect_closed(move |_| {
            drop(watches.take());
            picker.model.remove_all();
        });
        match &self.search {
            Some(search) => dialog.set_focus(Some(search)),
            None => dialog.set_focus(Some(&self.view)),
        }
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
        keys.connect_key_pressed(move |_, key, _, modifiers| {
            this.upgrade().map_or(glib::Propagation::Proceed, |this| this.key(key, modifiers))
        });
        self.root.add_controller(keys);
        // A row that appears under a resting pointer must not take the selection.
        self.view.set_can_target(false);
        let motion = gtk::EventControllerMotion::new();
        let (this, rest) = (Rc::downgrade(self), Cell::new(None));
        motion.connect_motion(move |motion, _, _| {
            // The position on the surface. The one in the list changes as the dialog opens.
            let Some(position) = motion.current_event().and_then(|event| event.position()) else { return };
            let moved = rest.replace(Some(position)).is_some_and(|last| last != position);
            if let (true, Some(this)) = (moved, this.upgrade()) {
                this.view.set_can_target(true);
            }
        });
        self.root.add_controller(motion);
        let this = Rc::downgrade(self);
        self.selection.connect_selected_notify(move |_| {
            if let Some(this) = this.upgrade() {
                this.count();
            }
        });
        if let Some(search) = &self.search {
            // The entry keeps Escape to itself, so the dialog never sees it.
            let shell = shell.clone();
            search.connect_stop_search(move |_| shell.dismiss());
            // Typing from a button continues the search.
            search.set_key_capture_widget(Some(&self.root));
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

    pub fn query(&self) -> String {
        self.search.as_ref().map(|entry| entry.text().trim().to_owned()).unwrap_or_default()
    }

    /// List the choices again, and keep the selection where it was.
    pub fn refresh(&self) {
        let position = self.selection.selected();
        let choices: Vec<_> = (self.list)(&self.query()).into_iter().map(glib::BoxedAnyObject::new).collect();
        let count = choices.len() as u32;
        self.model.splice(0, self.model.n_items(), &choices);
        self.pages.set_visible_child_name(if count == 0 { "empty" } else { "list" });
        self.grow();
        if position != gtk::INVALID_LIST_POSITION && count > 0 {
            self.select(position.min(count - 1));
        }
        self.count();
    }

    /// An open dialog only makes room for a larger minimum, so ask for one when more rows arrive.
    fn grow(&self) {
        let (_, height, _, _) = self.view.measure(gtk::Orientation::Vertical, -1);
        if self.root.is_mapped() && height > self.scroll.min_content_height() {
            self.scroll.set_min_content_height(height.min(GROWN));
        }
    }

    /// Add something below the list.
    pub fn append(&self, widget: &impl IsA<gtk::Widget>) {
        self.content.append(widget);
    }

    /// Call this whenever another choice, or the same one again, is selected.
    pub fn on_select(&self, run: impl Fn(u32) + 'static) {
        run(self.selection.selected());
        *self.selected.borrow_mut() = Some(Box::new(run));
    }

    /// Follow the selection, and say where in a searchable list it is.
    fn count(&self) {
        if let Some(run) = self.selected.borrow().as_ref() {
            run(self.selection.selected());
        }
        let (now, all) = (self.selection.selected(), self.model.n_items());
        let shown = self.search.is_some() && all > 0 && now < all;
        self.counter.set_text(&if shown { format!("{}/{all}", now + 1) } else { String::new() });
    }

    /// Show a message above the list, or in its place while it is empty. `detail` is a tooltip.
    pub fn tell(&self, text: &str, detail: Option<&str>) {
        let (rows, nothing) = (self.model.n_items() > 0, self.nothing.borrow());
        self.notice.set_text(text);
        self.notice.set_visible(rows && !text.is_empty());
        self.notice.set_tooltip_text(detail);
        self.empty.set_text(if text.is_empty() { &nothing } else { text });
        self.empty.set_tooltip_text(detail);
    }

    /// What to say while the list is empty.
    pub fn when_empty(&self, text: &str) {
        self.nothing.replace(text.to_owned());
        self.empty.set_text(text);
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

    /// The selected choice's name.
    pub fn name(&self) -> Option<String> {
        self.selected().map(|object| object.borrow::<Choice>().name.clone())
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
            gdk::Key::Delete | gdk::Key::KP_Delete if !typing => {
                let remove = self.selected().and_then(|it| it.borrow::<Choice>().remove.clone());
                if let Some(remove) = remove {
                    remove();
                }
                return glib::Propagation::Stop;
            }
            _ => return glib::Propagation::Proceed,
        };
        if last >= 0 {
            self.view.set_can_target(false);
            self.select(to.clamp(0, last) as u32);
        }
        glib::Propagation::Stop
    }
}

/// An icon, a title, an optional second line and optional text at the end.
pub fn row(icon: &gtk::Image, title: &str, detail: &str, end: &str) -> gtk::Widget {
    let line = gtk::Box::builder().css_classes(["choice"]).build();
    line.append(icon);
    line.append(&labels(title, detail));
    if !end.is_empty() {
        line.append(&super::label(end, &["caption", "dimmed"]));
    }
    line.upcast()
}

/// The same with any widget before and after the text.
pub fn row_with(
    start: &impl IsA<gtk::Widget>,
    title: &str,
    detail: &str,
    end: &impl IsA<gtk::Widget>,
) -> gtk::Widget {
    let line = gtk::Box::builder().css_classes(["choice"]).build();
    line.append(start);
    line.append(&labels(title, detail));
    line.append(end);
    line.upcast()
}

fn labels(title: &str, detail: &str) -> gtk::Box {
    let text = gtk::Box::builder()
        .orientation(gtk::Orientation::Vertical)
        .valign(gtk::Align::Center)
        .hexpand(true)
        .build();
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
