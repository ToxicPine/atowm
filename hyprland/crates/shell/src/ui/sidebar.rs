//! The workspaces, in four sections.

use super::{guide, label, labels, painted::Painted, set_class, surface};
use crate::{
    app::Msg,
    session::{Entry, View},
    shell::Shell,
};
use atowm_core::model::{Action, Section};
use atowm_i18n::tr;
use atowm_services::Subscription;
use atowm_theme::{Band, Icon};
use gtk::{gdk, gio, glib, prelude::*};
use gtk4_layer_shell::{Edge, Layer, LayerShell};
use relm4::{ComponentParts, ComponentSender, SimpleComponent};
use std::{cell::Cell, collections::HashMap, rc::Rc};

const GRIP: (i32, i32) = (22, 74);

fn section_name(section: Section) -> String {
    match section {
        Section::Pinned => tr!("Pinned"),
        Section::Active => tr!("Active"),
        Section::Working => tr!("Working"),
        Section::Snoozed => tr!("Snoozed"),
    }
}

#[derive(Debug)]
pub enum Input {
    View(View),
    Collapse(bool),
    Monitor(Option<gdk::Monitor>),
    /// Number the rows from this one, and mark the one to switch to.
    Guide(Option<(usize, Option<String>)>),
}

struct Row {
    entry: Rc<Entry>,
    root: gtk::ListBoxRow,
    stripe: gtk::Box,
    digit: gtk::Label,
}

/// A header that stays put and rows that scroll under it.
struct Group {
    section: Section,
    root: gtk::Box,
    header: gtk::ToggleButton,
    count: gtk::Label,
    list: gtk::ListBox,
    scroll: gtk::ScrolledWindow,
    rows: Vec<Row>,
}

pub struct Sidebar {
    shell: Shell,
    window: gtk::Window,
    /// The button that brings a collapsed sidebar back.
    edge: Option<gtk::Window>,
    groups: Vec<Group>,
    collapsed: bool,
    guide: Option<(usize, Option<String>)>,
    /// The workspace that has the keyboard.
    current: Option<String>,
    colors: HashMap<usize, gtk::CssProvider>,
    monitor: Option<gdk::Monitor>,
    _view: Option<Subscription>,
}

impl SimpleComponent for Sidebar {
    type Init = (Shell, bool);
    type Input = Input;
    type Output = ();
    type Root = gtk::Window;
    type Widgets = ();

    fn init_root() -> gtk::Window {
        surface("sidebar", Layer::Top, &[Edge::Top, Edge::Bottom, Edge::Left])
    }

    fn init(
        (shell, collapsed): Self::Init,
        window: gtk::Window,
        sender: ComponentSender<Self>,
    ) -> ComponentParts<Self> {
        let metrics = &shell.theme.metrics;
        let body = Painted::new(gtk::Orientation::Vertical);
        body.add_css_class("sidebar-body");
        body.set_size_request(metrics.sidebar_width, -1);
        let groups: Vec<Group> = Section::ALL.iter().map(|section| Group::new(&shell, *section)).collect();
        for group in &groups {
            body.append(&group.root);
        }
        let handle = shell.settings.sidebar.show_toggle_button.then(|| grip(&shell, false));
        body.append(&footer(&shell, handle.as_ref()));
        if let Some(painter) = shell.theme.painter.clone() {
            let headers: Vec<_> = groups.iter().map(|group| group.header.clone()).collect();
            for header in &headers {
                let body = body.downgrade();
                header.connect_state_flags_changed(move |_, _| {
                    if let Some(body) = body.upgrade() {
                        body.queue_draw();
                    }
                });
            }
            body.paint(move |body, snapshot| {
                let (_, top) = body.origin();
                let bands: Vec<Band> = headers
                    .iter()
                    .filter(|header| header.is_mapped())
                    .filter_map(|header| {
                        let bounds = header.compute_bounds(body)?;
                        let hover = header.state_flags().contains(gtk::StateFlags::PRELIGHT);
                        Some(Band { y: bounds.y() - top, height: bounds.height(), hover })
                    })
                    .collect();
                let (width, height) = body.size();
                painter.sidebar(snapshot, width, height, &bands);
            });
        }
        window.set_child(Some(&body));

        let edge = shell.settings.sidebar.show_toggle_button.then(|| {
            let edge = surface("sidebar-edge", Layer::Top, &[Edge::Bottom, Edge::Left]);
            edge.set_child(Some(&grip(&shell, true)));
            edge.set_margin(Edge::Bottom, 10);
            edge
        });
        let input = sender.input_sender().clone();
        let view = shell.view.subscribe(move |view| input.emit(Input::View(view.clone())));
        let mut model = Self {
            shell,
            window,
            edge,
            groups,
            collapsed,
            guide: None,
            current: None,
            colors: HashMap::new(),
            monitor: None,
            _view: Some(view),
        };
        model.arrange();
        ComponentParts { model, widgets: () }
    }

    fn update(&mut self, input: Input, _sender: ComponentSender<Self>) {
        match input {
            Input::View(view) => self.sync(&view),
            Input::Collapse(collapsed) => {
                self.collapsed = collapsed;
                self.arrange();
            }
            Input::Monitor(monitor) => {
                // The sidebar stays on the first monitor it opened on.
                let gone = self.monitor.as_ref().is_none_or(|monitor| !monitor.is_valid());
                if gone && monitor.is_some() {
                    self.monitor = monitor;
                    for window in std::iter::once(&self.window).chain(&self.edge) {
                        window.set_monitor(self.monitor.as_ref());
                    }
                    self.arrange();
                }
            }
            Input::Guide(guide) => {
                self.guide = guide;
                self.number();
                self.arrange();
            }
        }
    }
}

impl Sidebar {
    fn arrange(&mut self) {
        // The guide borrows a collapsed sidebar without moving any window.
        let borrowed = self.collapsed && self.guide.is_some();
        self.window.set_exclusive_zone(if self.collapsed {
            0
        } else {
            self.shell.theme.metrics.sidebar_width
        });
        self.window.set_layer(if borrowed { Layer::Overlay } else { Layer::Top });
        // Moving an open surface would close and reopen it, so wait for the monitor.
        let placed = self.monitor.is_some();
        self.window.set_visible(placed && (!self.collapsed || borrowed));
        if let Some(edge) = &self.edge {
            edge.set_visible(placed && self.collapsed && !borrowed);
        }
    }

    fn sync(&mut self, view: &View) {
        set_class(&self.window, "several-outputs", view.outputs.len() > 1);
        for output in view.entries.iter().filter_map(|entry| entry.output) {
            let (window, shell) = (&self.window, &self.shell);
            self.colors.entry(output).or_insert_with(|| {
                let provider = gtk::CssProvider::new();
                let color = shell.theme.output_color(output);
                provider.load_from_string(&format!(".output-{output} {{ --output-accent: {color}; }}"));
                gtk::style_context_add_provider_for_display(
                    &gtk::prelude::WidgetExt::display(window),
                    &provider,
                    gtk::STYLE_PROVIDER_PRIORITY_APPLICATION + 2,
                );
                provider
            });
        }
        for group in &mut self.groups {
            group.sync(&self.shell, view);
        }
        let current = view.entries.iter().find(|entry| entry.focused).map(|entry| entry.task.id.clone());
        let moved = current != self.current;
        self.current = current;
        self.number();
        let mut rows = self.groups.iter().flat_map(|group| group.rows.iter().map(move |row| (group, row)));
        if let Some((group, row)) = rows.find(|(_, row)| moved && row.entry.focused) {
            group.reveal(&row.root, &row.root);
        }
    }

    fn number(&mut self) {
        let rows = self.groups.iter().flat_map(|group| &group.rows);
        for (index, row) in rows.enumerate() {
            let (text, target) = match &self.guide {
                Some((first, target)) => {
                    let number = (index + 1).saturating_sub(*first);
                    let text = if (1..=9).contains(&number) { self.shell.keys.badge(number) } else { "" };
                    (text, target.as_ref() == Some(&row.entry.task.id))
                }
                None => ("", false),
            };
            row.digit.set_text(text);
            row.digit.set_visible(!text.is_empty());
            set_class(&row.root, "target", target);
        }
        let limit = match self.guide {
            Some(_) => guide::PAGE,
            None => self.shell.settings.sidebar.max_docked_rows,
        };
        for group in &self.groups {
            // Open the sections that hold a number, and leave the rest as they are.
            let numbered: Vec<_> = group.rows.iter().filter(|row| row.digit.get_visible()).collect();
            set_class(&group.root, "numbered", self.guide.is_some());
            group.fold(!numbered.is_empty());
            group.fit(limit);
            if let (Some(first), Some(last)) = (numbered.first(), numbered.last()) {
                group.reveal(&first.root, &last.root);
            }
        }
    }
}

impl Group {
    fn new(shell: &Shell, section: Section) -> Self {
        let name = section_name(section);
        let line = gtk::Box::new(gtk::Orientation::Horizontal, 0);
        let arrow = gtk::Image::from_icon_name(shell.theme.icon(Icon::Fold));
        arrow.add_css_class("fold");
        arrow.set_valign(gtk::Align::Center);
        line.append(&arrow);
        let title = label(&name, &["section-title", "caption-heading"]);
        title.set_hexpand(true);
        line.append(&title);
        let count = label("", &["count", "caption", "numeric", "dimmed"]);
        count.set_xalign(0.5);
        line.append(&count);
        let header = gtk::ToggleButton::builder()
            .child(&line)
            .css_classes(["section", "flat"])
            .focusable(false)
            .active(section == Section::Active)
            .build();
        header.update_property(&[gtk::accessible::Property::Label(&name)]);

        let list = gtk::ListBox::builder()
            .css_classes(["workspaces", "navigation-sidebar"])
            .selection_mode(gtk::SelectionMode::None)
            .build();
        let scroll = gtk::ScrolledWindow::builder()
            .hscrollbar_policy(gtk::PolicyType::Never)
            .propagate_natural_height(true)
            .child(&list)
            .margin_end(shell.theme.metrics.sidebar_inset)
            .build();
        let root = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .css_classes(["group"])
            .visible(section == Section::Active)
            .vexpand(section == Section::Active)
            .build();
        set_class(&root, "docked", section.docked());
        root.append(&header);
        root.append(&scroll);

        let sender = shell.clone();
        list.connect_row_activated(move |_, row| {
            sender.send(Msg::Open(row.widget_name().into()));
        });
        let icons = shell.clone();
        let turn = move |header: &gtk::ToggleButton| {
            let icon = if header.is_active() { Icon::Unfold } else { Icon::Fold };
            arrow.set_icon_name(Some(icons.theme.icon(icon)));
        };
        turn(&header);
        header.connect_toggled(turn);
        let (area, rows) = (scroll.clone(), list.clone());
        header.connect_toggled(move |header| show_rows(&area, &rows, header.is_active()));
        Self { section, root, header, count, list, scroll, rows: Vec::new() }
    }

    fn sync(&mut self, shell: &Shell, view: &View) {
        let entries: Vec<_> = view.section(self.section).cloned().collect();
        let mut old: HashMap<String, Row> =
            self.rows.drain(..).map(|row| (row.entry.task.id.clone(), row)).collect();
        for (index, entry) in entries.iter().enumerate() {
            let row = match old.remove(&entry.task.id) {
                Some(mut row) => {
                    row.update(shell, entry);
                    row
                }
                None => Row::new(shell, entry),
            };
            if row.root.index() != index as i32 {
                if row.root.parent().is_some() {
                    self.list.remove(&row.root);
                }
                self.list.insert(&row.root, index as i32);
            }
            self.rows.push(row);
        }
        for row in old.into_values() {
            self.list.remove(&row.root);
        }
        self.root.set_visible(!self.rows.is_empty() || self.section == Section::Active);
        self.count.set_text(&format!(
            "{:0width$}",
            self.rows.len(),
            width = shell.theme.metrics.count_digits
        ));
        self.fold(false);
    }

    /// Workspaces on screen stay visible in a folded section.
    fn fold(&self, reveal: bool) {
        show_rows(&self.scroll, &self.list, reveal || self.header.is_active());
    }

    /// Scroll to these rows once they have their places.
    fn reveal(&self, first: &gtk::ListBoxRow, last: &gtk::ListBoxRow) {
        let (scroll, list) = (self.scroll.clone(), self.list.clone());
        let (first, last) = (first.clone(), last.clone());
        // The first tick comes before the new layout.
        let waited = Cell::new(false);
        scroll.clone().add_tick_callback(move |_, _| {
            if !waited.replace(true) {
                return glib::ControlFlow::Continue;
            }
            let adjustment = scroll.vadjustment();
            for row in [&last, &first] {
                if let Some(bounds) = row.compute_bounds(&list) {
                    let (top, bottom) = (f64::from(bounds.y()), f64::from(bounds.y() + bounds.height()));
                    adjustment.clamp_page(top, bottom);
                }
            }
            glib::ControlFlow::Break
        });
    }

    /// Limit a docked section to a few rows. The rest scroll.
    fn fit(&self, limit: usize) {
        if !self.section.docked() {
            return;
        }
        let heights = self.rows.iter().filter(|row| row.root.get_visible());
        let height: i32 =
            heights.take(limit).map(|row| row.root.measure(gtk::Orientation::Vertical, -1).1).sum();
        self.scroll.set_max_content_height(height.max(1));
        let shown = self.rows.iter().filter(|row| row.root.get_visible()).count();
        let policy = if shown > limit { gtk::PolicyType::Automatic } else { gtk::PolicyType::Never };
        self.scroll.set_policy(gtk::PolicyType::Never, policy);
    }
}

fn show_rows(scroll: &gtk::ScrolledWindow, list: &gtk::ListBox, open: bool) {
    let (mut child, mut any) = (list.first_child(), false);
    while let Some(row) = child {
        let show = open || row.has_css_class("shown");
        row.set_visible(show);
        any |= show;
        child = row.next_sibling();
    }
    // An empty scrolled window still takes the height of a scrollbar.
    scroll.set_visible(any);
}

impl Row {
    fn new(shell: &Shell, entry: &Rc<Entry>) -> Self {
        let line = gtk::Box::builder().css_classes(["workspace-row"]).build();
        let stripe = gtk::Box::builder().css_classes(["stripe"]).build();
        line.append(&stripe);
        let root = gtk::ListBoxRow::builder()
            .name(&entry.task.id)
            .css_classes(["workspace"])
            .child(&line)
            .focusable(false)
            .build();
        let digit = gtk::Label::builder()
            .css_classes(["digit", "title-4", "numeric"])
            .visible(false)
            .valign(gtk::Align::Center)
            .build();
        let mut row = Self { entry: Rc::clone(entry), root, stripe, digit };
        row.fill(shell);
        row
    }

    fn update(&mut self, shell: &Shell, entry: &Rc<Entry>) {
        if self.entry != *entry {
            let labels = self.entry.task != entry.task || self.entry.branch != entry.branch;
            self.entry = Rc::clone(entry);
            if labels {
                self.fill(shell);
            } else {
                self.mark();
            }
        }
    }

    fn fill(&mut self, shell: &Shell) {
        let line = self.stripe.parent().and_downcast::<gtk::Box>().expect("the row's line");
        while let Some(next) = self.stripe.next_sibling() {
            line.remove(&next);
        }
        let overlay = gtk::Overlay::builder().hexpand(true).build();
        overlay.set_child(Some(&labels::workspace(shell, &self.entry)));
        overlay.add_overlay(&menu(shell, &self.entry));
        line.append(&overlay);
        line.append(&self.digit);
        self.mark();
    }

    fn mark(&self) {
        let entry = &self.entry;
        set_class(&self.root, "shown", entry.output.is_some());
        set_class(&self.root, "current", entry.focused);
        for class in self.stripe.css_classes() {
            if class.starts_with("output-") {
                self.stripe.remove_css_class(&class);
            }
        }
        if let Some(output) = entry.output {
            self.stripe.add_css_class(&format!("output-{output}"));
        }
        let text = format!("{}, {}", entry.task.project_name(), entry.task.title);
        self.root.update_property(&[gtk::accessible::Property::Label(&text)]);
    }
}

/// Everything a row can do, in the desktop's usual menu. It is built when it first opens.
fn menu(shell: &Shell, entry: &Rc<Entry>) -> gtk::MenuButton {
    let button = gtk::MenuButton::builder()
        .icon_name(shell.theme.icon(Icon::Menu))
        .tooltip_text(tr!("Workspace Actions"))
        .css_classes(["flat", "row-menu"])
        .halign(gtk::Align::End)
        .valign(gtk::Align::End)
        .focusable(false)
        .build();
    let (shell, entry) = (shell.clone(), Rc::clone(entry));
    button.set_create_popup_func(move |button| {
        let (popover, actions) = popover(&shell, &entry);
        button.insert_action_group("row", Some(&actions));
        button.set_popover(Some(&popover));
    });
    button
}

fn popover(shell: &Shell, entry: &Entry) -> (gtk::PopoverMenu, gio::SimpleActionGroup) {
    let task = &entry.task;
    let edits = gio::Menu::new();
    let mut actions: Vec<(&str, Msg)> = Vec::new();
    let edit = |action| Msg::Edit(task.id.clone(), action);
    let pin = if task.pinned { tr!("Unpin") } else { tr!("Pin") };
    edits.append(Some(&pin), Some("row.pin"));
    actions.push(("pin", edit(Action::Pin)));
    if !task.attention.is_empty() {
        edits.append(Some(&tr!("Dismiss Attention")), Some("row.acknowledge"));
        actions.push(("acknowledge", edit(Action::Acknowledge)));
    }
    if task.snoozed {
        edits.append(Some(&tr!("Wake")), Some("row.snooze"));
        actions.push(("snooze", edit(Action::Wake)));
    } else {
        edits.append(Some(&tr!("Snooze")), Some("row.snooze"));
        actions.push(("snooze", edit(Action::Snooze)));
    }
    let close = gio::Menu::new();
    close.append(Some(&tr!("Close Workspace…")), Some("row.close"));
    actions.push(("close", Msg::ConfirmClose(task.id.clone())));
    let model = gio::Menu::new();
    model.append_section(None, &edits);
    model.append_section(None, &close);

    let group = gio::SimpleActionGroup::new();
    for (name, message) in actions {
        let action = gio::SimpleAction::new(name, None);
        let (shell, message) = (shell.clone(), Cell::new(Some(message)));
        action.connect_activate(move |_, _| {
            // The menu closes with its first choice.
            if let Some(message) = message.take() {
                shell.send(message);
            }
        });
        group.add_action(&action);
    }
    let popover = gtk::PopoverMenu::from_model(Some(&model));
    popover.set_position(gtk::PositionType::Right);
    (popover, group)
}

fn grip(shell: &Shell, collapsed: bool) -> gtk::Button {
    let text = if collapsed { tr!("Expand Sidebar") } else { tr!("Collapse Sidebar") };
    let button = gtk::Button::builder()
        .css_classes(["grip", "flat"])
        .focusable(false)
        .tooltip_text(shell.keys.hint("sidebar", &text))
        .halign(gtk::Align::End)
        .valign(gtk::Align::Center)
        .build();
    button.update_property(&[gtk::accessible::Property::Label(&text)]);
    if let Some(painter) = shell.theme.painter.clone() {
        let face = Painted::new(gtk::Orientation::Horizontal);
        face.set_size_request(GRIP.0, GRIP.1);
        let owner = button.downgrade();
        face.paint(move |face, snapshot| {
            let hover = owner
                .upgrade()
                .is_some_and(|button| button.state_flags().contains(gtk::StateFlags::PRELIGHT));
            let (width, height) = face.size();
            painter.grip(snapshot, width, height, hover, collapsed);
        });
        let target = face.downgrade();
        button.connect_state_flags_changed(move |_, _| {
            if let Some(face) = target.upgrade() {
                face.queue_draw();
            }
        });
        button.set_child(Some(&face));
    } else {
        button.set_icon_name(shell.theme.icon(Icon::Collapse));
    }
    let sender = shell.clone();
    button.connect_clicked(move |_| sender.shortcut("sidebar"));
    button
}

/// The most useful shortcuts, and the button that hides the sidebar.
fn footer(shell: &Shell, grip: Option<&gtk::Button>) -> gtk::Widget {
    let hints: Vec<(String, &str)> = [
        ("new", tr!("Workspace")),
        ("terminal", tr!("Terminal")),
        ("launcher", tr!("Apps")),
        ("help", tr!("Help")),
    ]
    .into_iter()
    .filter_map(|(action, title)| Some((title, shell.keys.first(action)?)))
    .collect();
    let area = gtk::Overlay::builder().css_classes(["sidebar-footer"]).build();
    if shell.settings.sidebar.show_shortcut_hints && !hints.is_empty() {
        let legend = Painted::new(gtk::Orientation::Vertical);
        legend.add_css_class("legend");
        set_class(&legend, "notched", grip.is_some());
        for (title, key) in hints {
            let line = gtk::Box::new(gtk::Orientation::Horizontal, 7);
            line.append(&label(&title, &["caption", "dimmed"]));
            line.append(&gtk::Separator::builder().hexpand(true).valign(gtk::Align::Center).build());
            line.append(&label(key, &["shortcut", "caption", "dimmed"]));
            legend.append(&line);
        }
        if let Some(painter) = shell.theme.painter.clone() {
            let notched = grip.is_some();
            legend.paint(move |legend, snapshot| {
                let (width, height) = legend.size();
                painter.legend(snapshot, width, height, notched);
            });
        }
        area.set_child(Some(&legend));
        if let Some(grip) = grip {
            area.add_overlay(grip);
        }
    } else if let Some(grip) = grip {
        area.set_child(Some(grip));
    }
    glib::object::Cast::upcast(area)
}
