//! Take Action: describe a task for Codex and see where it will run.
//!
//! The draft stays editable while a preview is on its way. An answer for an older draft never
//! arrives, because every change ends the work that would bring it.

use super::frame::{self, Hints, MainAction, Page, Width};
use crate::{
    action::{
        self, Host, Place, Plan, Prepared, Problem,
        draft::{self, Command},
    },
    app::Msg,
    shell::Shell,
};
use adw::prelude::*;
use atowm_core::{model::Task, short_path, target::Target};
use atowm_i18n::tr;
use atowm_services::{
    Subscription, Work,
    codex::{Access, Codex, Skill},
};
use gtk::{gdk, glib, pango};
use std::{
    cell::{Cell, RefCell},
    collections::BTreeMap,
    path::PathBuf,
    rc::{Rc, Weak},
    time::Duration,
};

/// Space between the text and the edges of the editor.
const MARGIN: i32 = 12;
const EDITOR: i32 = 94;
const SUGGESTIONS: i32 = 190;

/// Why Codex cannot work, and what to do about it.
pub fn problem(access: &Access) -> Option<(String, String)> {
    Some(match access {
        Access::Ready => return None,
        Access::Checking => (tr!("Still checking your Codex sign-in"), tr!("Try again in a moment.")),
        Access::SignedOut { command } => {
            (tr!("You are signed out of Codex"), tr!("Run {command}", command = command))
        }
        Access::Failed(problem) => (tr!("Cannot check your Codex sign-in"), action::explain(problem)),
    })
}

/// Something to insert at the cursor.
#[derive(Clone, Debug, PartialEq, Eq)]
struct Match {
    word: String,
    hint: String,
}

struct Composer {
    shell: Shell,
    codex: Rc<Codex>,
    dialog: adw::Dialog,
    projects: Vec<String>,
    /// One for each row of the list. The last row, which asks for an address, has none.
    hosts: RefCell<Vec<Rc<Host>>>,
    host: RefCell<Rc<Host>>,
    /// Where a draft without a location runs, once that is certain.
    home: RefCell<Option<Place>>,
    /// The last place that was right.
    place: RefCell<Place>,
    plan: RefCell<Option<Plan>>,
    skills: RefCell<Option<BTreeMap<String, Skill>>>,
    /// Skills chosen from the list, and the files they named then.
    picked: RefCell<BTreeMap<String, PathBuf>>,
    matches: RefCell<Vec<Match>>,
    /// The user hid the list for this word.
    hidden: Cell<bool>,
    /// Start as soon as the preview arrives.
    requested: Cell<bool>,
    /// The preview has begun, so another request would only repeat it.
    looking: Cell<bool>,
    busy: Cell<bool>,
    opening: RefCell<Option<Work>>,
    preview: RefCell<Option<Work>>,
    listing: RefCell<Option<Work>>,

    fields: gtk::Box,
    target: adw::ComboRow,
    address: adw::EntryRow,
    editor: gtk::TextView,
    /// What the editor could say, drawn after its text.
    ghost: gtk::Label,
    token: gtk::TextTag,
    scroll: gtk::ScrolledWindow,
    list: gtk::ListBox,
    detail: gtk::Label,
    path: gtk::Label,
    status: gtk::Label,
    hints: Hints,
    start: MainAction,
}

pub fn dialog(shell: &Shell, task: &Task, projects: &[String]) -> adw::Dialog {
    let codex = shell.codex.clone().expect("Take Action is on");
    let (start, hints) = (MainAction::new(&tr!("Start")), Hints::default());
    let fields = gtk::Box::builder().orientation(gtk::Orientation::Vertical).css_classes(["form"]).build();
    let view = Page::new(shell, &tr!("Take Action"), "", &fields, &hints, Some(&start)).root;
    let dialog = frame::dialog(shell, &tr!("Take Action"), Width::Regular, &view);

    let known = std::iter::once(&task.project).chain(projects);
    let mut targets: Vec<Target> = Vec::new();
    for target in known.filter_map(|uri| Target::parse(uri).ok()) {
        if !targets.contains(&target) {
            targets.push(target);
        }
    }
    let folder = if task.remote().is_some() { atowm_core::home() } else { task.cwd.clone().into() };
    let mut hosts = vec![Rc::new(Host::local(shell, &folder, projects))];
    hosts.extend(targets.into_iter().map(|target| Rc::new(Host::remote(shell, target, projects))));

    let editor = gtk::TextView::builder()
        .accepts_tab(false)
        .wrap_mode(gtk::WrapMode::WordChar)
        .left_margin(MARGIN)
        .right_margin(MARGIN)
        .top_margin(MARGIN)
        .bottom_margin(MARGIN)
        .css_classes(["composer-text"])
        .build();
    let token = gtk::TextTag::builder().weight(700).build();
    editor.buffer().tag_table().add(&token);
    let caption = |classes: &[&str]| super::label("", classes);
    let composer = Rc::new(Composer {
        shell: shell.clone(),
        codex,
        dialog: dialog.clone(),
        projects: projects.to_vec(),
        host: RefCell::new(Rc::clone(&hosts[0])),
        hosts: RefCell::new(hosts),
        home: RefCell::default(),
        place: RefCell::default(),
        plan: RefCell::default(),
        skills: RefCell::default(),
        picked: RefCell::default(),
        matches: RefCell::default(),
        hidden: Cell::default(),
        requested: Cell::default(),
        looking: Cell::default(),
        busy: Cell::default(),
        opening: RefCell::default(),
        preview: RefCell::default(),
        listing: RefCell::default(),
        fields,
        target: adw::ComboRow::builder().title(tr!("Target")).build(),
        address: adw::EntryRow::builder()
            .title(tr!("SSH address, such as ssh://me@server/folder"))
            .show_apply_button(true)
            .visible(false)
            .build(),
        editor,
        ghost: caption(&["ghost"]),
        token,
        scroll: gtk::ScrolledWindow::builder()
            .hscrollbar_policy(gtk::PolicyType::Never)
            .propagate_natural_height(true)
            .max_content_height(SUGGESTIONS)
            .css_classes(["suggestions"])
            .focusable(false)
            .visible(false)
            .build(),
        list: gtk::ListBox::builder().css_classes(["boxed-list"]).build(),
        detail: caption(&["heading"]),
        path: caption(&["caption", "dimmed"]),
        status: gtk::Label::builder()
            .wrap(true)
            .wrap_mode(pango::WrapMode::WordChar)
            .xalign(0.0)
            .css_classes(["caption", "composer-status"])
            .visible(false)
            .build(),
        hints,
        start,
    });
    composer.build();
    // The dialog owns this state, and drops it once it has closed.
    let watch = composer.watch();
    let owner = RefCell::new(Some((Rc::clone(&composer), watch)));
    dialog.connect_closed(move |_| {
        if let Some((composer, _)) = owner.take() {
            composer.host.borrow().abandon();
        }
    });
    composer.list_targets(task.remote().map_or(0, |_| 1));
    dialog.set_focus(Some(&composer.editor));
    dialog
}

fn target_name(target: &Target) -> String {
    let server = target.endpoint().uri();
    let server = server.trim_start_matches("ssh://");
    if target.path.is_empty() { server.into() } else { format!("{server}  ·  {}", target.path) }
}

/// The default rows cut a folder off at the end, where addresses differ most.
fn target_rows(row: &adw::ComboRow, chosen: bool) -> gtk::SignalListItemFactory {
    let factory = gtk::SignalListItemFactory::new();
    let row = row.downgrade();
    factory.connect_bind(move |_, item| {
        let item = item.downcast_ref::<gtk::ListItem>().expect("a list item");
        let Some(name) = item.item().and_downcast::<gtk::StringObject>() else { return };
        let label = super::label(&name.string(), &[]);
        label.set_ellipsize(pango::EllipsizeMode::Middle);
        label.set_max_width_chars(44);
        label.set_hexpand(true);
        let line = gtk::Box::builder().css_classes(["target"]).build();
        line.append(&label);
        if !chosen && row.upgrade().is_some_and(|row| row.selected() == item.position()) {
            line.append(&gtk::Image::from_icon_name("object-select-symbolic"));
        }
        item.set_child(Some(&line));
    });
    factory
}

impl Composer {
    fn build(self: &Rc<Self>) {
        self.target.set_factory(Some(&target_rows(&self.target, true)));
        self.target.set_list_factory(Some(&target_rows(&self.target, false)));
        let group = adw::PreferencesGroup::new();
        group.add(&self.target);
        group.add(&self.address);
        self.fields.append(&group);
        self.editor.update_property(&[gtk::accessible::Property::Label(&tr!("Task for Codex"))]);
        self.ghost.set_can_target(false);
        self.editor.add_overlay(&self.ghost, MARGIN, MARGIN);
        let frame = gtk::ScrolledWindow::builder()
            .hscrollbar_policy(gtk::PolicyType::Never)
            .propagate_natural_height(true)
            .min_content_height(EDITOR)
            .max_content_height(2 * EDITOR)
            .css_classes(["card", "composer"])
            .overflow(gtk::Overflow::Hidden)
            .focusable(false)
            .child(&self.editor)
            .build();
        self.fields.append(&frame);
        self.scroll.set_child(Some(&self.list));
        self.fields.append(&self.scroll);
        let place = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .css_classes(["composer-place"])
            .build();
        self.path.set_ellipsize(pango::EllipsizeMode::Middle);
        for line in [&self.detail, &self.path, &self.status] {
            place.append(line);
        }
        self.fields.append(&place);

        // The widgets hold the composer weakly. The dialog holds it for as long as it is open.
        let buffer = self.editor.buffer();
        buffer.connect_changed(self.run(|this| {
            this.host.borrow().abandon();
            this.changed();
        }));
        buffer.connect_cursor_position_notify(self.run(Self::suggest));
        self.start.connect_clicked(self.run(Self::submit));
        self.target.connect_selected_notify(self.run(Self::select_target));
        self.address.connect_apply(self.run(Self::add_target));
        self.editor.connect_has_focus_notify(self.run(|this| this.show_hints()));
        let this = Rc::downgrade(self);
        self.list.connect_row_activated(move |_, row| {
            if let Some(this) = this.upgrade() {
                this.insert(row.index() as usize);
            }
        });
        // The ghost text fits the space that is left on its line.
        let (this, width) = (Rc::downgrade(self), Cell::new(0));
        self.editor.add_tick_callback(move |editor, _| {
            let Some(this) = this.upgrade() else { return glib::ControlFlow::Break };
            if width.replace(editor.width()) != editor.width() {
                this.show_ghost();
            }
            glib::ControlFlow::Continue
        });

        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let this = Rc::downgrade(self);
        keys.connect_key_pressed(move |_, key, _, modifiers| {
            let used = this.upgrade().is_some_and(|this| this.key(key, modifiers));
            if used { glib::Propagation::Stop } else { glib::Propagation::Proceed }
        });
        self.editor.add_controller(keys);
        let shortcuts = gtk::ShortcutController::new();
        let recheck = self.run::<()>(Self::recheck);
        shortcuts.add_shortcut(gtk::Shortcut::new(
            gtk::ShortcutTrigger::parse_string("F5"),
            Some(gtk::CallbackAction::new(move |_, _| {
                recheck(&());
                glib::Propagation::Stop
            })),
        ));
        self.fields.add_controller(shortcuts);
    }

    /// A signal handler that does nothing once the dialog has closed.
    fn run<T: ?Sized>(self: &Rc<Self>, work: fn(&Rc<Self>)) -> impl Fn(&T) + 'static {
        let this: Weak<Self> = Rc::downgrade(self);
        move |_| {
            if let Some(this) = this.upgrade() {
                work(&this);
            }
        }
    }

    fn watch(self: &Rc<Self>) -> Subscription {
        let changed = self.run::<Access>(Self::access_changed);
        self.codex.access.subscribe(move |access| changed(access))
    }

    fn ready(&self) -> bool {
        self.codex.access.with(|access| *access == Access::Ready)
    }

    /// Whether a draft can be previewed and started now.
    fn available(&self) -> bool {
        let known = self.host.borrow().target.is_none() || self.home.borrow().is_some();
        self.ready() && !self.address.is_visible() && known
    }

    fn text(&self) -> String {
        let buffer = self.editor.buffer();
        buffer.text(&buffer.start_iter(), &buffer.end_iter(), false).into()
    }

    /// The text before the cursor, if nothing is selected.
    fn typed(&self) -> Option<String> {
        let buffer = self.editor.buffer();
        let cursor = buffer.iter_at_mark(&buffer.get_insert());
        (!buffer.has_selection()).then(|| buffer.text(&buffer.start_iter(), &cursor, false).into())
    }

    // Targets.

    fn list_targets(self: &Rc<Self>, selected: usize) {
        let names: Vec<String> = {
            let hosts = self.hosts.borrow();
            let names = hosts.iter().map(|host| host.target.as_ref().map(target_name));
            names
                .map(|name| name.unwrap_or_else(|| tr!("This computer")))
                .chain([tr!("Add a server…")])
                .collect()
        };
        let names: Vec<&str> = names.iter().map(String::as_str).collect();
        self.target.set_model(Some(&gtk::StringList::new(&names)));
        self.target.set_selected(selected as u32);
        self.select_target();
    }

    fn add_target(self: &Rc<Self>) {
        let target = match Target::parse(self.address.text().trim()) {
            Ok(target) => target,
            Err(error) => return self.complain(&error.to_string()),
        };
        let known = self.hosts.borrow().iter().position(|host| host.target.as_ref() == Some(&target));
        let index = known.unwrap_or_else(|| {
            let mut hosts = self.hosts.borrow_mut();
            hosts.push(Rc::new(Host::remote(&self.shell, target, &self.projects)));
            hosts.len() - 1
        });
        self.address.set_text("");
        self.list_targets(index);
        self.editor.grab_focus();
    }

    fn select_target(self: &Rc<Self>) {
        let chosen = self.hosts.borrow().get(self.target.selected() as usize).cloned();
        self.host.borrow().abandon();
        self.opening.take();
        self.home.take();
        self.skills.take();
        self.listing.take();
        self.picked.borrow_mut().clear();
        self.address.set_visible(chosen.is_none());
        self.say("");
        let Some(host) = chosen else {
            self.place.take();
            self.changed();
            self.address.grab_focus();
            return;
        };
        let detail = if host.target.is_some() { tr!("Connecting…") } else { String::new() };
        self.place.replace(Place { folder: host.start.clone(), detail });
        self.host.replace(Rc::clone(&host));
        self.changed();
        let this = Rc::downgrade(self);
        let work = glib::spawn_future_local(async move {
            let home = host.home().await;
            if let Some(this) = this.upgrade() {
                this.opened(home);
            }
        });
        *self.opening.borrow_mut() = Some(Work(work));
    }

    fn opened(self: &Rc<Self>, home: Result<Place, Problem>) {
        match home {
            Ok(home) => {
                if self.plan.borrow().is_none() && !self.looking.get() {
                    self.place.replace(home.clone());
                }
                self.home.replace(Some(home));
                // A preview that has begun already knows this folder.
                if self.plan.borrow().is_none() && !self.looking.get() {
                    self.changed();
                }
            }
            Err(problem) => {
                self.place.borrow_mut().detail = tr!("Not available");
                self.show();
                self.failed(&problem);
            }
        }
    }

    // The draft.

    /// The text, the target or the sign-in changed, so an earlier plan does not count any more.
    fn changed(self: &Rc<Self>) {
        self.preview.take();
        self.looking.set(false);
        self.plan.take();
        self.requested.set(false);
        self.hidden.set(false);
        self.highlight();
        if self.available() {
            self.say("");
            self.look();
        }
        self.suggest();
        self.show();
    }

    fn look(self: &Rc<Self>) {
        let text = self.text();
        let draft = text.trim();
        let only_a_word = matches!(draft, "/" | "$") || draft::token(draft) == Some(draft);
        let home = self.home.borrow().clone();
        if draft.is_empty() || only_a_word {
            if let Some(home) = home {
                self.place.replace(home);
            }
        } else if let Some(plan) = home.and_then(|home| Host::immediate(&text, &home)) {
            self.place.replace(plan.place.clone());
            self.plan.replace(Some(plan));
        } else {
            self.preview(Duration::from_millis(self.shell.settings.autocomplete.debounce_ms));
        }
    }

    /// Work out what the draft means after a pause.
    fn preview(self: &Rc<Self>, pause: Duration) {
        let (this, host, text) = (Rc::downgrade(self), Rc::clone(&self.host.borrow()), self.text());
        let current =
            self.home.borrow().as_ref().map_or_else(|| host.start.clone(), |home| home.folder.clone());
        let previous = self.place.borrow().folder.clone();
        let work = glib::spawn_future_local(async move {
            if !pause.is_zero() {
                glib::timeout_future(pause).await;
            }
            this.upgrade().inspect(|this| this.looking.set(true));
            let plan = host.infer(&text, &current, &previous).await;
            if let Some(this) = this.upgrade() {
                this.looking.set(false);
                this.previewed(plan);
            }
        });
        *self.preview.borrow_mut() = Some(Work(work));
    }

    fn previewed(self: &Rc<Self>, plan: Result<Plan, Problem>) {
        let requested = self.requested.take();
        match plan {
            Ok(plan) => {
                let same = *self.place.borrow() == plan.place;
                self.place.replace(plan.place.clone());
                self.plan.replace(Some(plan));
                self.say("");
                self.show();
                self.suggest();
                if requested && same {
                    self.submit();
                } else if requested {
                    // The user has not seen this place yet.
                    self.say(&tr!("Check the folder, then start again."));
                }
            }
            Err(problem) => {
                self.show();
                self.failed(&problem);
            }
        }
    }

    fn failed(self: &Rc<Self>, problem: &Problem) {
        if let Problem::SignedOut { home, rejected, started, .. } = problem {
            self.codex.signed_out(home, *rejected, *started);
        }
        match problem {
            // Half a request is not a mistake.
            Problem::Draft(text) => self.say(text),
            other => self.complain(&other.to_string()),
        }
    }

    fn access_changed(self: &Rc<Self>) {
        if self.busy.get() {
            return;
        }
        let saved = self.plan.borrow().as_ref().is_some_and(|plan| self.host.borrow().saved(plan).is_some());
        self.target.set_sensitive(self.ready());
        if saved {
            // Keep the worktree that exists, even if its base has moved on since.
            self.show();
        } else {
            self.skills.take();
            self.listing.take();
            self.changed();
        }
        if let Some((title, detail)) = self.codex.access.with(problem) {
            self.complain(&format!("{title}. {detail}"));
        }
    }

    fn recheck(self: &Rc<Self>) {
        if !self.ready() && !self.busy.get() {
            self.codex.recheck();
        }
    }

    fn submit(self: &Rc<Self>) {
        if self.busy.get() || self.requested.get() || !self.start.is_sensitive() {
            return;
        }
        let Some(plan) = self.plan.borrow().clone() else {
            self.requested.set(true);
            self.say(&tr!("Checking the folder…"));
            self.show();
            if !self.looking.get() {
                self.preview(Duration::ZERO);
            }
            return;
        };
        self.busy.set(true);
        self.fields.set_sensitive(false);
        self.say(&tr!("Starting…"));
        self.show();
        // This finishes even if the dialog closes, and then it still opens the workspace.
        let (this, host, picked) =
            (Rc::clone(self), Rc::clone(&self.host.borrow()), self.picked.borrow().clone());
        glib::spawn_future_local(async move {
            let result = host.prepare(&plan, &picked).await;
            this.busy.set(false);
            this.fields.set_sensitive(true);
            this.finished(&host, result);
        });
    }

    fn finished(self: &Rc<Self>, host: &Host, result: Result<Prepared, Problem>) {
        let open = self.dialog.is_mapped();
        match result {
            Ok(prepared) => {
                self.shell.send(Msg::Action(Box::new(prepared)));
                if open {
                    self.shell.dismiss();
                }
            }
            Err(problem) if open => {
                let saved = self.plan.borrow().as_ref().is_some_and(|plan| host.saved(plan).is_some());
                if !saved && !host.unconfirmed() {
                    // Look again. What was true for the last preview is not any more.
                    self.changed();
                }
                self.show();
                self.failed(&problem);
                self.editor.grab_focus();
            }
            Err(problem) => {
                host.abandon();
                self.shell.send(Msg::Problem(tr!("Cannot start Codex"), problem.to_string()));
            }
        }
    }

    // What the user sees.

    fn say(&self, text: &str) {
        self.status.remove_css_class("error");
        self.status.set_text(text);
        self.status.set_visible(!text.is_empty());
    }

    fn complain(&self, text: &str) {
        self.say(text);
        self.status.add_css_class("error");
    }

    fn show(&self) {
        let saved = self.plan.borrow().as_ref().and_then(|plan| self.host.borrow().saved(plan));
        let place = self.place.borrow();
        let detail = if saved.is_some() { tr!("Saved worktree") } else { place.detail.clone() };
        let folder = saved.as_ref().unwrap_or(&place.folder).to_string_lossy().into_owned();
        let asking = self.address.is_visible();
        self.detail.set_text(&if asking { tr!("Enter an SSH address") } else { detail });
        // `~` stands for the home folder here, not for the one on a server.
        let path = if self.host.borrow().target.is_some() { folder.clone() } else { short_path(&folder) };
        self.path.set_text(if asking { "" } else { &path });
        self.path.set_tooltip_text(Some(&folder).filter(|_| !asking).map(String::as_str));
        let written = !self.text().trim().is_empty();
        self.start.set_sensitive(self.available() && written && !self.busy.get() && !self.requested.get());
        self.show_hints();
    }

    fn show_hints(&self) {
        let mut hints = Vec::new();
        if !self.ready() {
            hints.push(("F5", tr!("Check again")));
        }
        if !self.editor.is_focus() {
            hints.extend([("Tab", tr!("Move")), ("Esc", tr!("Close"))]);
        } else if !self.matches.borrow().is_empty() {
            hints.extend([("↑↓", tr!("Select")), ("Tab", tr!("Insert")), ("Esc", tr!("Hide"))]);
        } else {
            if !self.suffix().is_empty() {
                hints.push(("Tab", tr!("Complete")));
            }
            if self.available() {
                hints.push(("Enter", tr!("Start")));
            }
            hints.extend([("Shift+Enter", tr!("New line")), ("Esc", tr!("Close"))]);
        }
        self.hints.set(&hints);
    }

    fn highlight(&self) {
        let (buffer, text) = (self.editor.buffer(), self.text());
        buffer.remove_tag(&self.token, &buffer.start_iter(), &buffer.end_iter());
        let position = |byte: usize| buffer.iter_at_offset(text[..byte].chars().count() as i32);
        let skills: Vec<_> = draft::skills(&text).collect();
        for range in draft::commands(&text).into_iter().chain(skills.iter().map(|(range, _)| range.clone())) {
            buffer.apply_tag(&self.token, &position(range.start), &position(range.end));
        }
        self.picked.borrow_mut().retain(|name, _| skills.iter().any(|(_, other)| other == name));
    }

    /// How the draft could go on. Only at its end, where the text would go.
    fn suffix(&self) -> String {
        let at_end = self.typed().is_some_and(|typed| typed == self.text());
        let plan = self.plan.borrow();
        let plan = plan.as_ref().filter(|_| at_end && !self.hidden.get() && self.matches.borrow().is_empty());
        plan.map(|plan| plan.suffix.clone()).unwrap_or_default()
    }

    fn show_ghost(&self) {
        let buffer = self.editor.buffer();
        let empty = buffer.char_count() == 0;
        let text = if empty { tr!("Describe a task for Codex…") } else { self.suffix() };
        self.ghost.set_visible(!text.is_empty());
        self.ghost.set_text(&text);
        let end = self.editor.iter_location(&buffer.end_iter());
        let space = self.editor.width() - end.x() - MARGIN;
        self.ghost.set_width_request(-1);
        let (_, natural, _, _) = self.ghost.measure(gtk::Orientation::Horizontal, -1);
        self.ghost.set_width_request(if space > 0 { natural.min(space) } else { natural });
        self.editor.move_overlay(&self.ghost, end.x(), end.y());
    }

    // The list of commands and skills.

    fn suggest(self: &Rc<Self>) {
        let matches = self.find_matches();
        if *self.matches.borrow() != matches {
            self.list.remove_all();
            for found in &matches {
                let line = gtk::Box::builder().css_classes(["suggestion"]).build();
                let word = super::label(&found.word, &["heading"]);
                word.set_ellipsize(pango::EllipsizeMode::None);
                line.append(&word);
                line.append(&super::label(&found.hint, &["dimmed"]));
                self.list.append(&line);
            }
            self.list.select_row(self.list.row_at_index(0).as_ref());
            self.scroll.set_visible(!matches.is_empty());
            // A dialog gives a scrolling list no more than its minimum.
            let (_, height, _, _) = self.list.measure(gtk::Orientation::Vertical, -1);
            // Without a scroll bar it asks for all of its rows.
            let (least, bar) = match height > SUGGESTIONS {
                true => (SUGGESTIONS, gtk::PolicyType::Automatic),
                false => (-1, gtk::PolicyType::Never),
            };
            self.scroll.set_min_content_height(least);
            self.scroll.set_vscrollbar_policy(bar);
            self.matches.replace(matches);
        }
        self.show_ghost();
        self.show_hints();
    }

    fn find_matches(self: &Rc<Self>) -> Vec<Match> {
        let typed = self.typed().filter(|_| self.available() && !self.hidden.get()).unwrap_or_default();
        let Some(token) = draft::token(&typed) else { return Vec::new() };
        let found: Vec<Match> = if token.starts_with('$') {
            self.list_skills();
            let skills = self.skills.borrow();
            let skills = skills.iter().flatten();
            skills
                .map(|(name, it)| Match { word: format!("${name}"), hint: it.description.clone() })
                .collect()
        } else {
            let before = &typed[..typed.len() - token.len()];
            let words: Vec<&str> = before.split_whitespace().collect();
            let used: Vec<Command> =
                Command::ALL.into_iter().filter(|command| words.contains(&command.word())).collect();
            if used.len() != words.len() {
                return Vec::new();
            }
            draft::choices(&used).map(|it| Match { word: it.word().into(), hint: it.hint() }).collect()
        };
        let prefix = token.to_lowercase();
        found
            .into_iter()
            .filter(|it| it.word != token && it.word.to_lowercase().starts_with(&prefix))
            .collect()
    }

    /// Ask for the skills of the folder that is on screen, once.
    fn list_skills(self: &Rc<Self>) {
        if self.listing.borrow().is_some() || self.skills.borrow().is_some() {
            return;
        }
        let host = Rc::clone(&self.host.borrow());
        let saved = self.plan.borrow().as_ref().and_then(|plan| host.saved(plan));
        let folder = saved.unwrap_or_else(|| self.place.borrow().folder.clone());
        let this = Rc::downgrade(self);
        let work = glib::spawn_future_local(async move {
            let skills = host.skills(&folder).await;
            let Some(this) = this.upgrade() else { return };
            match skills {
                Ok(skills) => {
                    this.skills.replace(Some(skills));
                    this.suggest();
                }
                Err(problem) => this.failed(&problem),
            }
        });
        *self.listing.borrow_mut() = Some(Work(work));
    }

    fn insert(&self, index: usize) {
        let Some(found) = self.matches.borrow().get(index).cloned() else { return };
        let Some(typed) = self.typed() else { return };
        let Some(token) = draft::token(&typed) else { return };
        let text = self.text();
        // Replace the whole word, even if the cursor is inside it.
        let rest = &text[typed.len()..];
        let end =
            rest.find(|it: char| !(it.is_alphanumeric() || matches!(it, '-' | '_'))).unwrap_or(rest.len());
        let (from, to) = (typed.len() - token.len(), typed.len() + end);
        if let Some(name) = found.word.strip_prefix('$')
            && let Some(skill) = self.skills.borrow().as_ref().and_then(|skills| skills.get(name))
        {
            self.picked.borrow_mut().insert(name.into(), skill.path.clone());
        }
        let buffer = self.editor.buffer();
        let position = |byte: usize| buffer.iter_at_offset(text[..byte].chars().count() as i32);
        let space = if to == text.len() { " " } else { "" };
        buffer.begin_user_action();
        // Inserting first keeps the chosen skill in the text all the time.
        buffer.insert(&mut position(to), &format!("{}{space}", found.word));
        buffer.delete(&mut position(from), &mut position(to));
        buffer.end_user_action();
        self.editor.grab_focus();
    }

    fn key(self: &Rc<Self>, key: gdk::Key, modifiers: gdk::ModifierType) -> bool {
        let held = gdk::ModifierType::SHIFT_MASK
            | gdk::ModifierType::CONTROL_MASK
            | gdk::ModifierType::ALT_MASK
            | gdk::ModifierType::SUPER_MASK;
        if modifiers.intersects(held) {
            return false;
        }
        let count = self.matches.borrow().len() as i32;
        let now = self.list.selected_row().map_or(0, |row| row.index());
        if count > 0 {
            let to = match key {
                gdk::Key::Escape => {
                    self.hidden.set(true);
                    self.suggest();
                    return true;
                }
                gdk::Key::Tab | gdk::Key::Return | gdk::Key::KP_Enter => {
                    self.insert(now as usize);
                    return true;
                }
                gdk::Key::Up | gdk::Key::KP_Up => now - 1,
                gdk::Key::Down | gdk::Key::KP_Down => now + 1,
                gdk::Key::Page_Up => now - 5,
                gdk::Key::Page_Down => now + 5,
                _ => return false,
            };
            let row = self.list.row_at_index(to.clamp(0, count - 1));
            self.list.select_row(row.as_ref());
            if let Some((row, view)) = row.zip(self.scroll.child().and_downcast::<gtk::Viewport>()) {
                view.scroll_to(&row, None);
            }
            return true;
        }
        match key {
            gdk::Key::Tab => {
                let suffix = self.suffix();
                self.editor.buffer().insert_at_cursor(&suffix);
                !suffix.is_empty()
            }
            gdk::Key::Return | gdk::Key::KP_Enter => {
                self.submit();
                true
            }
            _ => false,
        }
    }
}
