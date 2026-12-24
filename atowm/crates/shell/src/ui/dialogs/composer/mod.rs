//! Take Action: describe a task for Codex. The target's row says where it will run.
//!
//! The draft stays editable while a preview is on its way. An answer for an older draft never
//! arrives, because every change ends the work that would bring it.

mod suggestions;

use self::suggestions::{Match, SUGGESTIONS};
use crate::{
    action::{Host, Place, Plan, Prepared, Problem, draft},
    app::Msg,
    shell::Shell,
    ui::kit::{
        frame::{self, Hints, MainAction, Page, Width},
        label, on_key,
    },
};
use adw::prelude::*;
use atowm_core::{model::Task, short_path, target::Target};
use atowm_i18n::tr;
use atowm_services::{
    Subscription, Work,
    codex::{Access, Codex, Skill},
};
use atowm_theme::Icon;
use futures_channel::oneshot;
use gtk::{gdk, glib, pango};
use std::{
    cell::{Cell, RefCell},
    collections::BTreeMap,
    path::{Path, PathBuf},
    rc::{Rc, Weak},
    time::Duration,
};

/// Space between the text and the edges of the editor.
const MARGIN: i32 = 12;
const EDITOR: i32 = 94;

/// Why Codex cannot work, and what to do about it.
pub fn problem(access: &Access) -> Option<(String, String)> {
    Some(match access {
        Access::Ready => return None,
        Access::Checking => (tr!("Still checking your Codex sign-in"), tr!("Try again in a moment.")),
        Access::SignedOut { command } => {
            (tr!("You are signed out of Codex"), tr!("Run {command}", command = command))
        }
        Access::Failed(problem) => (tr!("Cannot check your Codex sign-in"), crate::problems::codex(problem)),
    })
}

struct Composer {
    shell: Shell,
    codex: Rc<Codex>,
    dialog: adw::Dialog,
    projects: Vec<String>,
    /// One for each row: this computer, the user's servers, and at most one other that is in use.
    /// The last row, which asks for another, has none.
    hosts: RefCell<Vec<(String, Rc<Host>)>>,
    row: Cell<usize>,
    filling: Cell<bool>,
    host: RefCell<Rc<Host>>,
    /// Where a draft without a location runs, once that is certain.
    home: RefCell<Option<Place>>,
    /// The last place that was right.
    place: RefCell<Place>,
    plan: RefCell<Option<Plan>>,
    /// The skills of a folder.
    skills: RefCell<Option<(PathBuf, BTreeMap<String, Skill>)>>,
    /// The server has not answered yet.
    connecting: Cell<bool>,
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
    /// Something else uses the chat, so nothing here can continue it.
    taken: Cell<bool>,
    /// Notices that, once an attempt has failed.
    guard: RefCell<Option<Work>>,
    opening: RefCell<Option<Work>>,
    preview: RefCell<Option<Work>>,
    listing: RefCell<Option<(PathBuf, Work)>>,

    fields: gtk::Box,
    target: adw::ComboRow,
    editor: gtk::TextView,
    /// What the editor could say, drawn after its text.
    ghost: gtk::Label,
    token: gtk::TextTag,
    scroll: gtk::ScrolledWindow,
    list: gtk::ListBox,
    page: Page,
    hints: Hints,
    start: MainAction,
}

pub fn dialog(shell: &Shell, task: &Task, projects: &[String]) -> adw::Dialog {
    let codex = shell.codex.clone().expect("Take Action is on");
    let (start, hints) = (MainAction::new(&tr!("Start")), Hints::default());
    let fields = gtk::Box::builder().orientation(gtk::Orientation::Vertical).css_classes(["form"]).build();
    let page = Page::new(shell, &tr!("Take Action"), "", &fields, &hints, Some(&start));
    let dialog = frame::dialog(shell, &tr!("Take Action"), Width::Regular, &page.root);

    // On each server, start in the current workspace's folder or in the last project there.
    let known: Vec<Target> =
        std::iter::once(&task.project).chain(projects).filter_map(|uri| Target::parse(uri).ok()).collect();
    let servers = &shell.settings.ssh_hosts;
    let folder = if task.remote().is_some() { atowm_core::home() } else { Path::new(&task.cwd) };
    let mut hosts = vec![(tr!("This computer"), Rc::new(Host::local(shell, folder, projects)))];
    hosts.extend(servers.iter().map(|host| {
        let start = known.iter().find(|target| target.endpoint() == *host).unwrap_or(host);
        (host.name(), Rc::new(Host::remote(shell, start.clone(), projects)))
    }));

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
    let composer = Rc::new(Composer {
        shell: shell.clone(),
        codex,
        dialog: dialog.clone(),
        projects: projects.to_vec(),
        host: RefCell::new(Rc::clone(&hosts[0].1)),
        hosts: RefCell::new(hosts),
        row: Cell::new(0),
        filling: Cell::new(false),
        home: RefCell::default(),
        place: RefCell::default(),
        plan: RefCell::default(),
        skills: RefCell::default(),
        connecting: Cell::default(),
        picked: RefCell::default(),
        matches: RefCell::default(),
        hidden: Cell::default(),
        requested: Cell::default(),
        looking: Cell::default(),
        busy: Cell::default(),
        taken: Cell::default(),
        guard: RefCell::default(),
        opening: RefCell::default(),
        preview: RefCell::default(),
        listing: RefCell::default(),
        fields,
        target: adw::ComboRow::builder().title(tr!("Target")).use_markup(false).subtitle_lines(2).build(),
        editor,
        ghost: label("", &["ghost"]),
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
        page,
        hints,
        start,
    });
    composer.build();
    // The dialog owns this state, and drops it once it has closed.
    let watch = composer.watch();
    let owner = RefCell::new(Some((Rc::clone(&composer), watch)));
    dialog.connect_closed(move |_| {
        if let Some((composer, _)) = owner.take() {
            composer.guard.take();
            if !composer.busy.get() {
                composer.leave();
            }
        }
    });
    match task.remote() {
        Some(target) => composer.use_target(target),
        None => composer.list_targets(0),
    }
    dialog.set_focus(Some(&composer.editor));
    dialog
}

/// Ask for a server that is not in the list.
fn ask_target(run: impl Fn(Target) + 'static) -> adw::AlertDialog {
    let address = adw::EntryRow::builder().title(tr!("SSH host or address")).activates_default(true).build();
    let group = adw::PreferencesGroup::new();
    group.add(&address);
    let dialog = adw::AlertDialog::new(Some(&tr!("Other Host")), None);
    dialog.set_extra_child(Some(&group));
    dialog.add_responses(&[("cancel", &tr!("Cancel")), ("use", &tr!("Use Host"))]);
    dialog.set_response_appearance("use", adw::ResponseAppearance::Suggested);
    dialog.set_response_enabled("use", false);
    dialog.set_default_response(Some("use"));
    dialog.set_close_response("cancel");
    dialog.set_focus(Some(&address));
    let this = dialog.downgrade();
    address.connect_changed(move |address| {
        if let Some(this) = this.upgrade() {
            this.set_response_enabled("use", Target::typed(&address.text()).is_ok());
        }
    });
    dialog.connect_response(Some("use"), move |_, _| {
        if let Ok(target) = Target::typed(&address.text()) {
            run(target);
        }
    });
    dialog
}

/// The default rows cut a folder off at the end, where addresses differ most.
fn target_rows(shell: &Shell, row: &adw::ComboRow, chosen: bool) -> gtk::SignalListItemFactory {
    let factory = gtk::SignalListItemFactory::new();
    let (shell, row) = (shell.clone(), row.downgrade());
    factory.connect_bind(move |_, item| {
        let item = item.downcast_ref::<gtk::ListItem>().expect("a list item");
        let Some(name) = item.item().and_downcast::<gtk::StringObject>() else { return };
        let label = label(&name.string(), &[]);
        label.set_ellipsize(pango::EllipsizeMode::Middle);
        label.set_max_width_chars(44);
        label.set_hexpand(true);
        let line = gtk::Box::builder().css_classes(["target"]).build();
        line.append(&label);
        if !chosen && row.upgrade().is_some_and(|row| row.selected() == item.position()) {
            line.append(&shell.icon(Icon::Complete));
        }
        item.set_child(Some(&line));
    });
    factory
}

impl Composer {
    fn build(self: &Rc<Self>) {
        self.target.set_factory(Some(&target_rows(&self.shell, &self.target, true)));
        self.target.set_list_factory(Some(&target_rows(&self.shell, &self.target, false)));
        let group = adw::PreferencesGroup::new();
        group.add(&self.target);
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

        // The widgets hold the composer weakly. The dialog holds it for as long as it is open.
        let buffer = self.editor.buffer();
        buffer.connect_changed(self.run(Self::changed));
        buffer.connect_cursor_position_notify(self.run(Self::suggest));
        self.start.connect_clicked(self.run(Self::submit));
        self.target.connect_selected_notify(self.run(Self::target_changed));
        self.editor.connect_has_focus_notify(self.run(|this| this.show_hints()));
        let this = Rc::downgrade(self);
        self.list.connect_row_activated(move |_, row| {
            if let Some(this) = this.upgrade() {
                this.insert(row.index() as usize);
            }
        });
        // The ghost text fits the space that is left on its line.
        if let Some(across) = self.editor.hadjustment() {
            let this = Rc::downgrade(self);
            across.connect_page_size_notify(move |_| {
                // The size changes in the middle of a layout, which must not start another.
                let this = this.clone();
                glib::idle_add_local_once(move || {
                    if let Some(this) = this.upgrade() {
                        this.show_ghost();
                    }
                });
            });
        }

        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let this = Rc::downgrade(self);
        keys.connect_key_pressed(move |_, key, _, modifiers| {
            let used = this.upgrade().is_some_and(|this| this.key(key, modifiers));
            if used { glib::Propagation::Stop } else { glib::Propagation::Proceed }
        });
        self.editor.add_controller(keys);
        let recheck = self.run::<()>(Self::recheck);
        on_key(&self.fields, "F5", move || recheck(&()));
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
        self.ready() && !self.taken.get() && known
    }

    /// The chosen server did not answer.
    fn is_lost(&self) -> bool {
        !self.connecting.get() && self.home.borrow().is_none()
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

    fn list_targets(self: &Rc<Self>, row: usize) {
        let names: Vec<String> = {
            let hosts = self.hosts.borrow();
            hosts.iter().map(|(name, _)| name.clone()).chain([tr!("Other Host…")]).collect()
        };
        let names: Vec<&str> = names.iter().map(String::as_str).collect();
        // A new model selects its first row for a moment.
        self.filling.set(true);
        self.target.set_model(Some(&gtk::StringList::new(&names)));
        self.target.set_selected(row as u32);
        self.filling.set(false);
        self.row.set(row);
        self.select_target();
    }

    fn target_changed(self: &Rc<Self>) {
        let row = self.target.selected() as usize;
        if self.filling.get() || row == self.row.get() {
            return;
        }
        if row < self.hosts.borrow().len() {
            self.row.set(row);
            return self.select_target();
        }
        // The list keeps its choice until there is another.
        self.target.set_selected(self.row.get() as u32);
        let this = Rc::downgrade(self);
        let ask = ask_target(move |target| {
            if let Some(this) = this.upgrade() {
                this.use_target(target);
                this.editor.grab_focus();
            }
        });
        ask.present(Some(&self.dialog));
    }

    /// Work on this server, whether or not it is one of the user's.
    fn use_target(self: &Rc<Self>, target: Target) {
        let listed = 1 + self.shell.settings.ssh_hosts.len();
        let server = Some(target.endpoint());
        let row = {
            let mut hosts = self.hosts.borrow_mut();
            let same = |(_, host): &(String, Rc<Host>)| host.target.as_ref().map(Target::endpoint) == server;
            let row = hosts.iter().take(listed).position(same).unwrap_or(listed);
            // Another folder on the server replaces its first one.
            if hosts.get(row).is_none_or(|(_, host)| host.target.as_ref() != Some(&target)) {
                let host = (target.name(), Rc::new(Host::remote(&self.shell, target, &self.projects)));
                match hosts.get_mut(row) {
                    Some(entry) => std::mem::replace(entry, host).1.withdraw(),
                    None => hosts.push(host),
                }
            }
            row
        };
        self.list_targets(row);
    }

    fn select_target(self: &Rc<Self>) {
        let host = Rc::clone(&self.hosts.borrow()[self.row.get()].1);
        self.opening.take();
        self.home.take();
        self.skills.take();
        self.listing.take();
        self.picked.borrow_mut().clear();
        self.connecting.set(host.target.is_some());
        self.place.replace(Place { folder: host.start.clone(), detail: String::new() });
        self.host.replace(Rc::clone(&host));
        self.watch_chat();
        self.changed();
        let this = Rc::downgrade(self);
        self.opening.replace(Some(Work::spawn(async move {
            let home = host.home().await;
            if let Some(this) = this.upgrade() {
                this.opened(home);
            }
        })));
    }

    fn opened(self: &Rc<Self>, home: Result<Place, Problem>) {
        self.connecting.set(false);
        match home {
            Ok(home) => {
                // A preview that has begun already knows this folder.
                let undecided = self.plan.borrow().is_none() && !self.looking.get();
                if undecided {
                    self.place.replace(home.clone());
                }
                self.home.replace(Some(home));
                if undecided {
                    self.changed();
                } else {
                    self.show();
                }
            }
            Err(problem) => {
                self.place.take();
                self.show();
                self.failed(tr!("Cannot use this target"), &problem);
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
        self.preview.replace(Some(Work::spawn(async move {
            if !pause.is_zero() {
                glib::timeout_future(pause).await;
            }
            this.upgrade().inspect(|this| this.looking.set(true));
            let plan = host.infer(&text, &current, &previous).await;
            if let Some(this) = this.upgrade() {
                this.looking.set(false);
                this.previewed(plan);
            }
        })));
    }

    fn previewed(self: &Rc<Self>, plan: Result<Plan, Problem>) {
        let requested = self.requested.take();
        match plan {
            Ok(plan) => {
                let same = *self.place.borrow() == plan.place;
                self.place.replace(plan.place.clone());
                self.plan.replace(Some(plan));
                self.show();
                self.suggest();
                if requested && same {
                    self.submit();
                } else if requested {
                    // The user has not seen this place yet.
                    let detail = tr!("Check the target, then start again.");
                    self.report(tr!("Codex would run somewhere else"), detail);
                }
            }
            Err(problem) => {
                self.show();
                // Half a request is not a mistake. Starting it asks again.
                if requested {
                    self.failed(tr!("Cannot start Codex"), &problem);
                } else {
                    self.signed_out(&problem);
                }
            }
        }
    }

    fn report(&self, title: String, reason: String) {
        self.shell.send(Msg::Problem(title, reason));
    }

    fn failed(&self, title: String, problem: &Problem) {
        if !self.signed_out(problem) {
            self.report(title, problem.to_string());
        }
    }

    /// Whether the problem is the sign-in, which has a notification of its own.
    fn signed_out(&self, problem: &Problem) -> bool {
        let Problem::SignedOut { home, rejected, started, .. } = problem else { return false };
        self.codex.signed_out(home, *rejected, *started);
        !self.ready()
    }

    fn access_changed(self: &Rc<Self>) {
        self.shell.send(Msg::CodexChanged);
        if self.busy.get() || self.taken.get() {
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
    }

    fn recheck(self: &Rc<Self>) {
        if self.busy.get() || self.taken.get() {
            return;
        }
        if !self.ready() {
            self.codex.recheck();
        } else if self.is_lost() {
            self.select_target();
        }
    }

    fn submit(self: &Rc<Self>) {
        if self.busy.get() || self.requested.get() || !self.start.is_sensitive() {
            return;
        }
        let Some(plan) = self.plan.borrow().clone() else {
            self.requested.set(true);
            self.show();
            if !self.looking.get() {
                self.preview(Duration::ZERO);
            }
            return;
        };
        self.guard.take();
        self.busy.set(true);
        self.fields.set_sensitive(false);
        self.show();
        // This finishes even if the dialog closes, and then it still opens the workspace.
        let (this, host, picked) =
            (Rc::clone(self), Rc::clone(&self.host.borrow()), self.picked.borrow().clone());
        glib::spawn_future_local(async move {
            let result = match host.prepare(&plan, &picked).await {
                Ok(prepared) => this.open(prepared).await,
                Err(problem) => Err(problem),
            };
            this.busy.set(false);
            this.fields.set_sensitive(true);
            this.finished(host, result);
        });
    }

    /// Open the workspace. Until it exists, the request can still be taken back.
    async fn open(&self, prepared: Prepared) -> Result<(), Problem> {
        let (reply, opened) = oneshot::channel();
        self.shell.send(Msg::Action(Box::new(prepared), reply));
        opened.await.unwrap_or_else(|_| Err(anyhow::anyhow!("The desktop is closing"))).map_err(Problem::from)
    }

    fn finished(self: &Rc<Self>, host: Rc<Host>, result: Result<(), Problem>) {
        let open = self.dialog.is_mapped();
        match result {
            Ok(()) => {
                // The workspace has the chat now.
                self.hosts.borrow_mut().retain(|(_, other)| !Rc::ptr_eq(other, &host));
                if open {
                    self.shell.dismiss();
                } else {
                    self.leave();
                }
            }
            Err(Problem::Taken) if open => self.freeze(),
            Err(problem) if open => {
                let saved = self.plan.borrow().as_ref().is_some_and(|plan| host.saved(plan).is_some());
                if !saved && !host.unconfirmed() {
                    // Look again. What was true for the last preview is not any more.
                    self.changed();
                }
                self.editor.grab_focus();
                self.show();
                self.failed(tr!("Cannot start Codex"), &problem);
                self.watch_chat();
            }
            Err(problem) => {
                self.leave();
                self.shell.send(Msg::Problem(tr!("Cannot start Codex"), problem.to_string()));
            }
        }
    }

    /// The dialog has closed, so nobody will open its unstarted chats.
    fn leave(&self) {
        self.hosts.take().into_iter().for_each(|(_, host)| host.withdraw());
    }

    /// Notice if something else uses the chat before the next attempt.
    fn watch_chat(self: &Rc<Self>) {
        let (this, host) = (Rc::downgrade(self), Rc::clone(&self.host.borrow()));
        let work = host.begun().then(|| {
            Work::spawn(async move {
                host.taken().await;
                if let Some(this) = this.upgrade() {
                    this.freeze();
                }
            })
        });
        self.guard.replace(work);
    }

    /// The draft can still be copied, but not sent.
    fn freeze(self: &Rc<Self>) {
        self.taken.set(true);
        self.target.set_sensitive(false);
        self.editor.set_editable(false);
        self.changed();
        self.report(tr!("Another app is using this chat"), Problem::Taken.to_string());
    }

    // What the user sees.

    fn show(&self) {
        let saved = self.plan.borrow().as_ref().and_then(|plan| self.host.borrow().saved(plan));
        let place = self.place.borrow();
        let detail = if saved.is_some() { &tr!("Saved worktree") } else { &place.detail };
        let folder = saved.as_ref().unwrap_or(&place.folder).to_string_lossy().into_owned();
        // `~` stands for the home folder here, not for the one on a server.
        let path = if self.host.borrow().target.is_some() { folder.clone() } else { short_path(&folder) };
        let place = if detail.is_empty() { path } else { format!("{path}  ·  {detail}") };
        self.target.set_subtitle(&place);
        self.target.set_tooltip_text(Some(folder.as_str()).filter(|folder| !folder.is_empty()));
        self.page.working(&if self.busy.get() {
            tr!("Starting…")
        } else if self.requested.get() {
            tr!("Checking the folder…")
        } else if self.connecting.get() {
            tr!("Connecting…")
        } else if self.codex.access.with(|access| *access == Access::Checking) {
            tr!("Still checking your Codex sign-in")
        } else {
            String::new()
        });
        let written = !self.text().trim().is_empty();
        self.start.set_sensitive(self.available() && written && !self.busy.get() && !self.requested.get());
        self.show_hints();
    }

    fn show_hints(&self) {
        let mut hints = Vec::new();
        if !self.ready() || self.is_lost() {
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
            if self.editor.is_editable() {
                hints.push(("Shift+Enter", tr!("New line")));
            }
            hints.push(("Esc", tr!("Close")));
        }
        self.hints.set(hints);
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
