//! A list to search and choose from with the keyboard.
//!
//! Only the rows on screen exist as widgets, so a long history opens as fast as a short menu.

use super::frame::{self, Width};
use crate::shell::Shell;
use adw::prelude::*;
use atowm_services::Subscription;
use gtk::{gdk, gio, glib};
use std::{
    cell::Cell,
    rc::{Rc, Weak},
};

/// One row. `draw` runs when it scrolls into view.
pub struct Choice {
    pub name: String,
    pub draw: Rc<dyn Fn() -> gtk::Widget>,
    pub choose: Rc<dyn Fn(gdk::ModifierType)>,
    /// What Delete does to it.
    pub remove: Option<Rc<dyn Fn()>>,
}

/// Lists the choices for a search.
type List = Box<dyn Fn(&str) -> Vec<Choice>>;

pub struct Options {
    pub title: String,
    /// The search field's hint. A menu without one has no search field.
    pub placeholder: Option<String>,
    /// Shown when nothing matches.
    pub empty: String,
    pub hints: Vec<(&'static str, String)>,
    pub list: List,
}

/// Its widgets only hold weak references to it, so keep it for as long as they are open.
pub struct Picker {
    title: String,
    pub root: adw::ToolbarView,
    pub header: adw::HeaderBar,
    pub search: Option<gtk::SearchEntry>,
    pub scroll: gtk::ScrolledWindow,
    model: gio::ListStore,
    selection: gtk::SingleSelection,
    view: gtk::ListView,
    pages: gtk::Stack,
    list: List,
}

fn choice(object: Option<glib::Object>) -> Option<glib::BoxedAnyObject> {
    object?.downcast().ok()
}

impl Picker {
    pub fn new(shell: &Shell, options: Options) -> Rc<Self> {
        let model = gio::ListStore::new::<glib::BoxedAnyObject>();
        let selection = gtk::SingleSelection::builder().model(&model).autoselect(true).build();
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
        content.append(&pages);
        let footer = frame::footer(&options.hints, &[]);
        let (root, header) = frame::page(shell, &options.title, "", &content, &footer);
        root.add_css_class("picker-page");
        super::set_class(&root, "menu", search.is_none());
        let list = options.list;
        let picker = Rc::new(Self {
            title: options.title,
            root,
            header,
            search,
            scroll,
            model,
            selection,
            view,
            pages,
            list,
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
        if let Some(search) = &self.search {
            // The entry keeps Escape to itself, so the dialog never sees it.
            let shell = shell.clone();
            search.connect_stop_search(move |_| shell.dismiss());
            // Typing from a button continues the search.
            search.set_key_capture_widget(Some(&self.root));
            let this = Rc::downgrade(self);
            search.connect_search_changed(move |_| {
                if let Some(this) = this.upgrade() {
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
        if position != gtk::INVALID_LIST_POSITION && count > 0 {
            self.select(position.min(count - 1));
        }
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

    /// Rows that fit on screen, less one to keep some context.
    fn page(&self) -> i32 {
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
            gdk::Key::Page_Up | gdk::Key::KP_Page_Up => now - self.page(),
            gdk::Key::Page_Down | gdk::Key::KP_Page_Down => now + self.page(),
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
    let text = gtk::Box::builder()
        .orientation(gtk::Orientation::Vertical)
        .valign(gtk::Align::Center)
        .hexpand(true)
        .build();
    text.append(&super::label(title, &["title"]));
    if !detail.is_empty() {
        text.append(&super::label(detail, &["caption", "dimmed"]));
    }
    line.append(&text);
    if !end.is_empty() {
        line.append(&super::label(end, &["caption", "dimmed"]));
    }
    line.upcast()
}

/// Every word of the query, in any order.
pub fn matches(haystack: &str, query: &str) -> bool {
    let haystack = haystack.to_lowercase();
    query.to_lowercase().split_whitespace().all(|word| haystack.contains(word))
}
