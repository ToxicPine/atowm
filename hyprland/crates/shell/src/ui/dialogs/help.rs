//! Every shortcut.

use crate::{
    shell::Shell,
    ui::{
        desktop::skydive,
        kit::{
            empty,
            frame::{self, Hints, Page, Width},
            label,
            picker::search,
        },
    },
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_theme::Icon;
use gtk::{gdk, glib};
use std::rc::Rc;

/// All pages are as high as this if there is room, so the names below them stay in place.
const HEIGHT: i32 = 600;

/// What to press for something. Any of its keys will do.
struct Shortcut {
    keys: Vec<String>,
    text: String,
}

type Group = (String, Vec<Shortcut>);

/// One page: its groups, each with a heading. A page with a single group needs none.
struct Section {
    icon: Icon,
    title: String,
    groups: Vec<Group>,
}

fn sections(shell: &Shell) -> Vec<Section> {
    // An action without a key is left out, and so is what has no actions left.
    let group = |title: String, rows: &[(&str, String)]| {
        let rows = rows
            .iter()
            .map(|(action, text)| Shortcut { keys: shell.keys.all(action).to_vec(), text: text.clone() });
        (title, rows.filter(|row| !row.keys.is_empty()).collect())
    };
    let session = if shell.settings.nested { tr!("Close this desktop") } else { tr!("Power and session") };
    let mut sections = vec![
        Section {
            icon: Icon::Workspaces,
            title: tr!("Workspaces"),
            groups: vec![
                group(
                    tr!("Open"),
                    &[
                        ("new", tr!("New workspace")),
                        ("home", tr!("New Home workspace")),
                        ("history", tr!("Workspace history")),
                        ("recover", tr!("Recover remote windows")),
                        ("closeWorkspace", tr!("Close workspace")),
                    ],
                ),
                group(
                    tr!("Switch"),
                    &[
                        ("switch", tr!("Search workspaces")),
                        ("back", tr!("Previous workspace")),
                        ("previousWorkspace", tr!("Browse upwards")),
                        ("nextWorkspace", tr!("Browse downwards")),
                        ("guideHold", tr!("Hold to show workspace numbers")),
                        ("workspace1", tr!("Select workspace 1, and so on up to 9")),
                        ("nextPage", tr!("Next nine workspaces")),
                    ],
                ),
            ],
        },
        Section {
            icon: Icon::Launch,
            title: tr!("Launch"),
            groups: vec![group(
                String::new(),
                &[
                    ("terminal", tr!("Terminal")),
                    ("horizontal", tr!("Terminal beside")),
                    ("vertical", tr!("Terminal below")),
                    ("tab", tr!("Terminal in a tab")),
                    ("launcher", tr!("Applications")),
                    ("takeAction", tr!("Give Codex a task")),
                ],
            )],
        },
        Section {
            icon: Icon::Windows,
            title: tr!("Windows"),
            groups: vec![
                group(
                    tr!("Focus"),
                    &[
                        ("focusLeft", tr!("Focus left")),
                        ("focusRight", tr!("Focus right")),
                        ("focusUp", tr!("Focus above")),
                        ("focusDown", tr!("Focus below")),
                        ("previousTab", tr!("Previous tab")),
                        ("nextTab", tr!("Next tab")),
                        ("panes", tr!("Number the windows")),
                        ("tabs", tr!("Number the tabs")),
                        ("focusParent", tr!("Select the group around")),
                        ("focusChild", tr!("Select the window inside")),
                    ],
                ),
                group(
                    tr!("Move and Resize"),
                    &[
                        ("moveLeft", tr!("Move left")),
                        ("moveRight", tr!("Move right")),
                        ("moveUp", tr!("Move up")),
                        ("moveDown", tr!("Move down")),
                        ("resizeLeft", tr!("Make narrower")),
                        ("resizeRight", tr!("Make wider")),
                        ("resizeUp", tr!("Make shorter")),
                        ("resizeDown", tr!("Make taller")),
                    ],
                ),
                group(
                    tr!("Arrange"),
                    &[
                        ("split", tr!("Split side by side or above each other")),
                        ("tabbed", tr!("Arrange as tabs")),
                        ("stacking", tr!("Arrange as a stack")),
                        ("floating", tr!("Float or tile")),
                        ("fullscreen", tr!("Fullscreen")),
                        ("closeWindow", tr!("Close window")),
                    ],
                ),
            ],
        },
        Section {
            icon: Icon::Display,
            title: tr!("Desktop"),
            groups: vec![
                group(
                    tr!("Show"),
                    &[
                        ("sidebar", tr!("Show or hide the sidebar")),
                        ("inbox", tr!("Notifications")),
                        ("hideNotifications", tr!("Hide notification previews")),
                        ("clipboard", tr!("Clipboard history")),
                        ("tray", tr!("Icons of running applications")),
                        ("nestedFullscreen", tr!("Fill the screen with this desktop")),
                        ("help", tr!("Keyboard shortcuts")),
                    ],
                ),
                group(
                    tr!("System"),
                    &[
                        ("controls", tr!("System controls")),
                        ("microphone", tr!("Mute or unmute the microphone")),
                        ("camera", tr!("Allow or block cameras")),
                        ("keyboard", tr!("Keyboard layout")),
                        ("power", tr!("Power mode")),
                        ("session", session),
                    ],
                ),
            ],
        },
    ];
    if skydive::enabled(shell) {
        let rows = skydive::shortcuts(shell).into_iter();
        let rows = rows.map(|(key, text)| Shortcut { keys: vec![key.into()], text }).collect();
        let groups = vec![(String::new(), rows)];
        sections.push(Section { icon: Icon::Screencast, title: "Skydive".into(), groups });
    }
    for section in &mut sections {
        section.groups.retain(|(_, rows)| !rows.is_empty());
    }
    sections.retain(|section| !section.groups.is_empty());
    sections
}

/// Draw keys such as `Super+Shift+Q` one by one, in the order that the rest of the desktop writes them.
fn keys(keys: &[String]) -> gtk::Box {
    let line = gtk::Box::builder().css_classes(["shortcut-keys"]).valign(gtk::Align::Center).build();
    for (index, chord) in keys.iter().enumerate() {
        if index > 0 {
            line.append(&label("/", &["dimmed"]));
        }
        let (modifiers, key) = chord.rsplit_once('+').unwrap_or(("", chord));
        for key in modifiers.split('+').filter(|key| !key.is_empty()).chain([key]) {
            let key = label(key, &["key"]);
            key.set_xalign(0.5);
            line.append(&key);
        }
    }
    line
}

/// Lists groups of shortcuts, one below the other.
fn list<'a>(groups: impl Iterator<Item = (&'a str, Vec<&'a Shortcut>)>) -> gtk::ScrolledWindow {
    let content =
        gtk::Box::builder().orientation(gtk::Orientation::Vertical).css_classes(["shortcuts"]).build();
    for (title, rows) in groups {
        let group = adw::PreferencesGroup::builder().title(title).build();
        for shortcut in rows {
            let row = adw::ActionRow::builder().title(&shortcut.text).use_markup(false).build();
            row.set_focusable(false);
            row.add_suffix(&keys(&shortcut.keys));
            group.add(&row);
        }
        content.append(&group);
    }
    gtk::ScrolledWindow::builder()
        .hscrollbar_policy(gtk::PolicyType::Never)
        .vexpand(true)
        .child(&content)
        .build()
}

/// Every shortcut, a page for each kind, and a search through all of them.
struct Help {
    sections: Vec<Section>,
    search: gtk::SearchEntry,
    /// The pages, or what the search found.
    content: gtk::Stack,
    /// A page has its list once it has been in sight, so the dialog opens at once.
    pages: adw::ViewStack,
    found: adw::Bin,
    names: adw::ViewSwitcherBar,
    hints: Hints,
}

pub fn dialog(shell: &Shell) -> adw::Dialog {
    let title = tr!("Keyboard Shortcuts");
    let sections = sections(shell);
    let pages = adw::ViewStack::new();
    for section in &sections {
        pages.add_titled_with_icon(&adw::Bin::new(), None, &section.title, shell.theme.icon(section.icon));
    }
    let found = adw::Bin::new();
    let content = gtk::Stack::new();
    content.add_child(&pages);
    content.add_child(&found);
    let search = search(&tr!("Search shortcuts"));
    let body = gtk::Box::new(gtk::Orientation::Vertical, 0);
    body.append(&search);
    body.append(&content);
    let hints = Hints::default();
    let page = Page::new(shell, &title, "", &body, &hints, None);
    let names = page.pages(&pages);
    let dialog = frame::dialog(shell, &title, Width::Regular, &page.root);
    dialog.set_content_height(HEIGHT);
    dialog.set_focus(Some(&search));

    let help = Rc::new(Help { sections, search, content, pages, found, names, hints });
    help.fill();
    help.show();
    help.search.set_key_capture_widget(Some(&page.root));
    let closed = shell.clone();
    help.search.connect_stop_search(move |_| closed.dismiss());
    let this = Rc::downgrade(&help);
    help.search.connect_search_changed(move |_| {
        if let Some(this) = this.upgrade() {
            this.show();
        }
    });
    let this = Rc::downgrade(&help);
    help.pages.connect_visible_child_notify(move |_| {
        if let Some(this) = this.upgrade() {
            this.fill();
        }
    });
    let keys = gtk::EventControllerKey::new();
    keys.set_propagation_phase(gtk::PropagationPhase::Capture);
    // The dialog's own widgets keep the rest.
    keys.connect_key_pressed(move |_, key, _, modifiers| help.key(key, modifiers));
    page.root.add_controller(keys);
    dialog
}

impl Help {
    /// The page in sight, and its place among the others.
    fn page(&self) -> Option<(usize, adw::Bin)> {
        let page = self.pages.visible_child()?.downcast().ok()?;
        let pages = self.pages.pages();
        let index = (0..pages.n_items()).find(|index| pages.is_selected(*index))?;
        Some((index as usize, page))
    }

    /// Give the page in sight its list.
    fn fill(&self) {
        let Some((index, page)) = self.page().filter(|(_, page)| page.child().is_none()) else { return };
        let groups = self.sections[index].groups.iter();
        page.set_child(Some(&list(groups.map(|(title, rows)| (title.as_str(), rows.iter().collect())))));
    }

    /// Show the pages, or what matches the search.
    fn show(&self) {
        let query = self.search.text().trim().to_lowercase();
        let searching = !query.is_empty();
        if searching {
            let words: Vec<_> = query.split_whitespace().collect();
            let found = self.sections.iter().filter_map(|section| {
                let rows = section.groups.iter().flat_map(|(_, rows)| rows);
                let rows: Vec<_> = rows
                    .filter(|row| {
                        let text = row.text.to_lowercase();
                        words.iter().all(|word| text.contains(word))
                    })
                    .collect();
                (!rows.is_empty()).then_some((section.title.as_str(), rows))
            });
            let found: Vec<_> = found.collect();
            if found.is_empty() {
                self.found.set_child(Some(&empty(&tr!("No matching shortcuts"))));
            } else {
                self.found.set_child(Some(&list(found.into_iter())));
            }
            self.content.set_visible_child(&self.found);
        } else {
            self.content.set_visible_child(&self.pages);
        }
        self.names.set_reveal(!searching);
        let mut keys = Vec::new();
        if self.shown().is_some() {
            keys.push(("↑↓", tr!("Scroll")));
        }
        if !searching {
            keys.push(("←→", tr!("Page")));
        }
        keys.push(("Esc", tr!("Close")));
        self.hints.set(keys);
    }

    fn key(&self, key: gdk::Key, modifiers: gdk::ModifierType) -> glib::Propagation {
        if modifiers.intersects(gdk::ModifierType::CONTROL_MASK | gdk::ModifierType::ALT_MASK) {
            return glib::Propagation::Proceed;
        }
        let searching = !self.search.text().is_empty();
        match key {
            gdk::Key::Up | gdk::Key::KP_Up => self.scroll(gtk::ScrollType::StepUp),
            gdk::Key::Down | gdk::Key::KP_Down => self.scroll(gtk::ScrollType::StepDown),
            gdk::Key::Page_Up | gdk::Key::KP_Page_Up => self.scroll(gtk::ScrollType::PageUp),
            gdk::Key::Page_Down | gdk::Key::KP_Page_Down => self.scroll(gtk::ScrollType::PageDown),
            gdk::Key::Left | gdk::Key::KP_Left if !searching => self.turn(-1),
            gdk::Key::Right | gdk::Key::KP_Right if !searching => self.turn(1),
            _ => return glib::Propagation::Proceed,
        }
        glib::Propagation::Stop
    }

    fn scroll(&self, step: gtk::ScrollType) {
        if let Some(list) = self.shown() {
            list.emit_scroll_child(step, false);
        }
    }

    /// The list in sight, unless the search found nothing.
    fn shown(&self) -> Option<gtk::ScrolledWindow> {
        let page = if self.names.reveals() { self.page()?.1 } else { self.found.clone() };
        page.child().and_downcast()
    }

    fn turn(&self, by: isize) {
        let Some((now, _)) = self.page() else { return };
        let last = self.sections.len().saturating_sub(1);
        self.pages.pages().select_item(now.saturating_add_signed(by).min(last) as u32, true);
    }
}
