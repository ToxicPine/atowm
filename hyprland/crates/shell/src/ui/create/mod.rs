//! Create a workspace: choose a place, then choose a checkout if it is a Git repository.

mod checkout;

use super::{
    frame::{self, Width},
    picker::{self, Choice, Options, Picker, Shape},
};
use crate::{
    app::Msg,
    git,
    session::{Start, local_command},
    shell::Shell,
};
use adw::prelude::*;
use anyhow::{Result, bail};
use atowm_core::{
    expand_path, home,
    model::{Catalogue, Task},
    short_path,
    target::Target,
};
use atowm_i18n::tr;
use atowm_services::remote::{self, FolderProblem};
use atowm_theme::Icon;
use gtk::{gdk, gio, glib};
use std::{
    cell::{Cell, OnceCell, RefCell},
    path::{Path, PathBuf},
    rc::{Rc, Weak},
};

/// Enough completions to choose from. Typing narrows them.
const COMPLETIONS: usize = 50;

/// Titles that new workspaces get if the user leaves the name empty.
type Titles = Rc<dyn Fn(&str, Option<&str>) -> String>;

struct Create {
    shell: Shell,
    titles: Titles,
    projects: Vec<String>,
    dialog: adw::Dialog,
    pages: adw::NavigationView,
    picker: OnceCell<Rc<Picker>>,
    /// The folder that the typed path is in, and what it contains.
    folder: RefCell<(PathBuf, Vec<PathBuf>)>,
    /// Git is working, so a second Enter does nothing.
    busy: Cell<bool>,
}

pub fn dialog(shell: &Shell, catalogue: &Catalogue) -> adw::Dialog {
    let pages = adw::NavigationView::new();
    let dialog = frame::dialog(shell, &tr!("New Workspace"), Width::Regular, &pages);
    let taken: Vec<(String, String)> =
        catalogue.tasks().iter().map(|task| (task.project.clone(), task.title.clone())).collect();
    let titles: Titles = Rc::new(move |project, preset| {
        let base = match preset {
            Some(preset) if !project.starts_with("ssh://") => preset.into(),
            None if !project.starts_with("ssh://") => tr!("Workspace"),
            _ => Task::project_name_of(project),
        };
        atowm_core::model::free_title(
            &base,
            taken.iter().filter(|(other, _)| other == project).map(|(_, title)| title.as_str()),
        )
    });
    let create = Rc::new(Create {
        shell: shell.clone(),
        titles,
        projects: catalogue.projects().to_vec(),
        dialog: dialog.clone(),
        pages,
        picker: OnceCell::new(),
        folder: RefCell::default(),
        busy: Cell::new(false),
    });
    create.start();
    dialog
}

impl Create {
    fn start(self: &Rc<Self>) {
        let this = Rc::downgrade(self);
        let settings = &self.shell.settings;
        let mut hints = vec![
            ("↑↓", tr!("Select")),
            ("Tab", tr!("Complete")),
            ("Enter", tr!("Open")),
            ("Ctrl+Enter", tr!("Skip options")),
        ];
        if settings.default_preset(false).or(settings.default_preset(true)).is_some() {
            hints.push(("Shift+Enter", tr!("Open empty")));
        }
        hints.push(("Esc", tr!("Close")));
        let picker = Picker::new(
            &self.shell,
            Options {
                title: tr!("New Workspace"),
                placeholder: Some(tr!("Project, folder or ssh:// address")),
                empty: tr!("No matching folders"),
                hints,
                sections: false,
                entries: false,
                list: Box::new(move |query| this.upgrade().map(|this| this.list(query)).unwrap_or_default()),
            },
        );
        let page = adw::NavigationPage::new(&picker.root, &tr!("New Workspace"));
        self.pages.add(&page);
        let keys = gtk::EventControllerKey::new();
        keys.set_propagation_phase(gtk::PropagationPhase::Capture);
        let this = Rc::downgrade(self);
        keys.connect_key_pressed(move |_, key, _, _| match this.upgrade() {
            Some(this) if key == gdk::Key::Tab && this.complete() => glib::Propagation::Stop,
            _ => glib::Propagation::Proceed,
        });
        if let Some(search) = &picker.search {
            search.add_controller(keys);
            self.dialog.set_focus(Some(search));
        }
        let browse = gtk::Button::builder()
            .icon_name(self.shell.theme.icon(Icon::Browse))
            .tooltip_text(format!("{}  ·  Ctrl+O", tr!("Browse")))
            .build();
        let this = Rc::downgrade(self);
        browse.connect_clicked(move |_| {
            if let Some(this) = this.upgrade() {
                this.go_to(&home());
            }
        });
        picker.page.navigation(&browse);
        let shortcuts = gtk::ShortcutController::new();
        shortcuts.set_propagation_phase(gtk::PropagationPhase::Capture);
        shortcuts.add_shortcut(gtk::Shortcut::new(
            gtk::ShortcutTrigger::parse_string("<Control>o"),
            Some(gtk::CallbackAction::new(move |_, _| {
                browse.emit_clicked();
                glib::Propagation::Stop
            })),
        ));
        picker.root.add_controller(shortcuts);
        let _ = self.picker.set(Rc::clone(&picker));
        picker.refresh();
        // The dialog owns this state, and drops it once it has closed.
        let owner = RefCell::new(Some(Rc::clone(self)));
        self.dialog.connect_closed(move |_| {
            owner.take();
        });
    }

    fn list(self: &Rc<Self>, query: &str) -> Vec<Choice> {
        if query.starts_with("ssh://") {
            let mut places: Vec<String> =
                self.projects.iter().filter(|uri| uri.starts_with(query)).cloned().collect();
            if Target::parse(query).is_ok() && !places.iter().any(|uri| uri == query) {
                places.insert(0, query.to_owned());
            }
            return places.into_iter().map(|uri| self.place(uri)).collect();
        }
        if query.starts_with(['/', '~']) {
            return self.folders(query);
        }
        let mut list = Vec::new();
        if query.is_empty() || picker::matches(&tr!("Home"), query) {
            list.push(self.home());
        }
        let projects = self.projects.iter().filter(|path| picker::matches(path, query));
        list.extend(projects.map(|path| self.place(path.clone())));
        list
    }

    /// Browse a folder, by typing its name.
    fn go_to(&self, folder: &Path) {
        if let Some(search) = self.picker.get().and_then(|picker| picker.search.as_ref()) {
            let text = short_path(&folder.to_string_lossy());
            search.set_text(&format!("{}/", text.trim_end_matches('/')));
            search.grab_focus();
            search.set_position(-1);
        }
    }

    fn home(self: &Rc<Self>) -> Choice {
        let shell = self.shell.clone();
        let drawn = shell.clone();
        Choice {
            name: tr!("Home"),
            section: String::new(),
            shape: Shape::Line(Rc::new(move || {
                let preset = drawn.settings.default_preset(false).unwrap_or_default();
                picker::row(&drawn.icon(Icon::Home), &tr!("Home"), "~", preset)
            })),
            choose: Rc::new(move |modifiers| {
                let empty = modifiers.contains(gdk::ModifierType::SHIFT_MASK);
                shell.shortcut(if empty { "empty-home" } else { "home" });
            }),
            remove: None,
        }
    }

    /// A folder to choose, with a button to look inside it.
    fn folder(self: &Rc<Self>, path: PathBuf) -> Choice {
        let (this, shell) = (Rc::downgrade(self), self.shell.clone());
        let mut choice = self.place(path.to_string_lossy().into_owned());
        let title = Task::project_name_of(&path.to_string_lossy());
        choice.shape = Shape::Line(Rc::new(move || {
            let button = gtk::Button::builder()
                .icon_name(shell.theme.icon(Icon::Next))
                .css_classes(["flat", "circular"])
                .valign(gtk::Align::Center)
                .focusable(false)
                .tooltip_text(format!("{}  ·  Tab", tr!("Look inside")))
                .build();
            let (this, path) = (this.clone(), path.clone());
            button.connect_clicked(move |_| {
                if let Some(this) = this.upgrade() {
                    this.go_to(&path);
                }
            });
            picker::row_with(&shell.icon(Icon::Folder), &title, "", &button)
        }));
        choice
    }

    fn parent(self: &Rc<Self>, parent: PathBuf) -> Choice {
        let (this, shell) = (Rc::downgrade(self), self.shell.clone());
        Choice {
            name: tr!("Up to {folder}", folder = short(&parent)),
            section: String::new(),
            shape: Shape::Line(Rc::new({
                let title = tr!("Up to {folder}", folder = short(&parent));
                move || picker::row(&shell.icon(Icon::Up), &title, "", "")
            })),
            choose: Rc::new(move |_| {
                if let Some(this) = this.upgrade() {
                    this.go_to(&parent);
                }
            }),
            remove: None,
        }
    }

    fn place(self: &Rc<Self>, place: String) -> Choice {
        let remote = Target::parse(&place).ok();
        let (icon, title, detail) = match &remote {
            Some(target) => (Icon::Server, Task::project_name_of(&place), target.command_line()),
            None => (Icon::Folder, Task::project_name_of(&place), short_path(&place)),
        };
        let (shell, this) = (self.shell.clone(), Rc::downgrade(self));
        Choice {
            name: format!("{title}, {detail}"),
            section: String::new(),
            shape: Shape::Line(Rc::new(move || {
                let preset = shell.settings.default_preset(remote.is_some()).unwrap_or_default();
                picker::row(&shell.icon(icon), &title, &detail, preset)
            })),
            choose: Rc::new(move |modifiers| {
                if let Some(this) = this.upgrade() {
                    this.choose(&place, modifiers);
                }
            }),
            remove: None,
        }
    }

    /// The typed folder first, then the folders that its last part could still become.
    fn folders(self: &Rc<Self>, query: &str) -> Vec<Choice> {
        let path = expand_path(query);
        let (parent, prefix) = if query.ends_with('/') || query == "~" {
            (path.clone(), String::new())
        } else {
            let prefix = path.file_name().map(|name| name.to_string_lossy().to_lowercase());
            (path.parent().unwrap_or(Path::new("/")).to_owned(), prefix.unwrap_or_default())
        };
        let text = |path: &Path| path.to_string_lossy().trim_end_matches('/').to_owned();
        let mut list = Vec::new();
        if self.folder.borrow().0 != parent {
            // The folder can be on a slow disk or a network, so read it in the background.
            *self.folder.borrow_mut() = (parent.clone(), Vec::new());
            glib::spawn_future_local(read(Rc::downgrade(self), parent.clone()));
        }
        let folder = self.folder.borrow();
        if prefix.is_empty() || folder.1.contains(&path) {
            list.push(self.place(if path == Path::new("/") { "/".into() } else { text(&path) }));
        }
        let above = path.parent().filter(|_| prefix.is_empty());
        list.extend(above.map(|above| self.parent(above.to_owned())));
        let matching = folder.1.iter().filter(|child| {
            let name = child.file_name().unwrap_or_default().to_string_lossy().to_lowercase();
            // Hidden folders appear once the user types the dot.
            **child != path
                && name.starts_with(&prefix)
                && (prefix.starts_with('.') || !name.starts_with('.'))
        });
        list.extend(matching.take(COMPLETIONS).map(|child| self.folder(child.clone())));
        list
    }

    /// Look inside the selected folder, or inside the first one if none is selected.
    fn complete(&self) -> bool {
        let Some(picker) = self.picker.get() else { return false };
        let query = picker.query();
        if !query.starts_with(['/', '~']) {
            return false;
        }
        let folder = self.folder.borrow();
        let prefix = query.rsplit('/').next().unwrap_or_default().to_lowercase();
        let selected = picker.name();
        let named =
            |path: &PathBuf| format!("{}, {}", Task::project_name_of(&path.to_string_lossy()), short(path));
        let first = |path: &&PathBuf| {
            let name = path.file_name().unwrap_or_default().to_string_lossy().to_lowercase();
            name.starts_with(&prefix) && !name.starts_with('.')
        };
        let chosen = folder.1.iter().find(|path| Some(named(path)) == selected);
        let Some(next) = chosen.or_else(|| folder.1.iter().find(first)).cloned() else { return false };
        drop(folder);
        self.go_to(&next);
        true
    }

    /// Open a place with a preset. `None` stands for an empty workspace.
    fn choose(self: &Rc<Self>, place: &str, modifiers: gdk::ModifierType) {
        if self.busy.get() {
            return;
        }
        let empty = modifiers.contains(gdk::ModifierType::SHIFT_MASK);
        let remote = Target::parse(place).ok();
        let preset = self.shell.settings.default_preset(remote.is_some()).filter(|_| !empty);
        let preset = preset.map(String::from);
        if remote.is_none() && (empty || modifiers.contains(gdk::ModifierType::CONTROL_MASK)) {
            return self.create("", place, place, preset.as_deref());
        }
        self.busy.set(true);
        let (this, place) = (Rc::clone(self), place.to_owned());
        glib::spawn_future_local(async move {
            let work = this.open(place, remote, preset.as_deref());
            let result = work.await;
            this.busy.set(false);
            if let Err(error) = result {
                this.shell.send(Msg::Problem(tr!("Cannot open the project"), format!("{error:#}")));
            }
        });
    }

    async fn open(
        self: &Rc<Self>,
        place: String,
        remote: Option<Target>,
        preset: Option<&str>,
    ) -> Result<()> {
        if let Some(target) = remote {
            let connection = self.shell.remotes.get(&target);
            let control = connection.and_then(|connection| connection.control());
            // Reject a folder that is known to be wrong. A server that is away can come back.
            if let Some(problem) = remote::check_folder(&target, control.as_deref()).await {
                bail!(match problem {
                    FolderProblem::Missing => tr!("{folder} does not exist", folder = target.path),
                    FolderProblem::NotAFolder => tr!("{folder} is not a folder", folder = target.path),
                    FolderProblem::Denied => tr!("You may not open {folder}", folder = target.path),
                    FolderProblem::Unavailable => tr!("{folder} cannot be opened", folder = target.path),
                });
            }
            self.create("", &place, &place, preset);
            return Ok(());
        }
        match git::inspect(Path::new(&place)).await? {
            Some(repository) => self.pages.push(&checkout::page(self, place, repository)),
            None => self.create("", &place, &place, preset),
        }
        Ok(())
    }

    /// Whether the first window of a preset can open here.
    fn check(&self, preset: Option<&str>) -> Result<()> {
        match self.shell.settings.preset(preset, false).first() {
            Some(entry) => local_command(entry).map(drop),
            None => Ok(()),
        }
    }

    fn create(&self, title: &str, project: &str, cwd: &str, preset: Option<&str>) {
        let remote = Target::parse(project).is_ok();
        let title = if title.is_empty() { (self.titles)(project, preset) } else { title.into() };
        // An SSH workspace starts on the server, so its local folder is only a place to be.
        let cwd = if remote { home().to_string_lossy().into_owned() } else { cwd.into() };
        let task = if remote { Ok(()) } else { self.check(preset) }
            .and_then(|()| Task::new(title, project.into(), cwd));
        match task {
            Ok(task) => {
                let windows = self.shell.settings.preset(preset, remote);
                self.shell.send(Msg::Create(Box::new(task), Start::Preset(windows)));
                // Git can finish after the user has gone on to something else.
                if self.dialog.is_mapped() {
                    self.shell.dismiss();
                }
            }
            Err(error) => self.refuse(&error),
        }
    }

    fn refuse(&self, error: &anyhow::Error) {
        self.shell.send(Msg::Problem(tr!("Cannot create a workspace"), format!("{error:#}")));
    }
}

fn short(folder: &Path) -> String {
    short_path(&folder.to_string_lossy())
}

/// List the folders inside a folder.
async fn read(create: Weak<Create>, parent: PathBuf) {
    let attributes = "standard::name,standard::type";
    let file = gio::File::for_path(&parent);
    let query =
        file.enumerate_children_future(attributes, gio::FileQueryInfoFlags::NONE, glib::Priority::DEFAULT);
    let Ok(children) = query.await else { return };
    let mut found = Vec::new();
    while let Ok(batch) = children.next_files_future(256, glib::Priority::DEFAULT).await {
        if batch.is_empty() {
            break;
        }
        let folders = batch.iter().filter(|info| info.file_type() == gio::FileType::Directory);
        found.extend(folders.map(|info| parent.join(info.name())));
    }
    found.sort();
    let Some(create) = create.upgrade() else { return };
    // The user may have moved on to another folder.
    if create.folder.borrow().0 != parent {
        return;
    }
    create.folder.borrow_mut().1 = found;
    if let Some(picker) = create.picker.get() {
        picker.refresh();
    }
}
