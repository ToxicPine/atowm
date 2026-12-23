//! Create a workspace: choose a place, then choose a checkout if it is a Git repository.

use super::{
    frame::{self, Width},
    picker::{self, Choice, Options, Picker},
};
use crate::{
    app::Msg,
    git::{self, Repository},
    shell::Shell,
};
use adw::prelude::*;
use atowm_core::{
    expand_path, home,
    model::{Catalogue, Task},
    short_path,
    target::Target,
};
use atowm_i18n::tr;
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
type Titles = Rc<dyn Fn(&str) -> String>;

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
    let titles: Titles = Rc::new(move |project| {
        atowm_core::model::free_title(
            &tr!("Workspace"),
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
        let picker = Picker::new(
            &self.shell,
            Options {
                title: tr!("New Workspace"),
                placeholder: Some(tr!("Project, folder or ssh:// address")),
                empty: tr!("No matching folders"),
                hints: vec![
                    ("↑↓", tr!("Select")),
                    ("Tab", tr!("Complete")),
                    ("Enter", tr!("Open")),
                    ("Ctrl+Enter", tr!("Skip options")),
                    ("Esc", tr!("Close")),
                ],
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
            return self.folders(query).into_iter().map(|path| self.place(path)).collect();
        }
        let mut list = Vec::new();
        if query.is_empty() || picker::matches(&tr!("Home"), query) {
            list.push(self.home());
        }
        let projects = self.projects.iter().filter(|path| picker::matches(path, query));
        list.extend(projects.map(|path| self.place(path.clone())));
        list
    }

    fn home(self: &Rc<Self>) -> Choice {
        let shell = self.shell.clone();
        let drawn = shell.clone();
        Choice {
            name: tr!("Home"),
            draw: Rc::new(move || picker::row(&drawn.icon(Icon::Home), &tr!("Home"), "~", "")),
            choose: Rc::new(move |_| {
                shell.shortcut("home");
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
            draw: Rc::new(move || picker::row(&shell.icon(icon), &title, &detail, "")),
            choose: Rc::new(move |modifiers| {
                if let Some(this) = this.upgrade() {
                    let direct = modifiers.contains(gdk::ModifierType::CONTROL_MASK);
                    this.choose(&place, remote.is_some() || direct);
                }
            }),
            remove: None,
        }
    }

    /// The typed folder first, then the folders that its last part could still become.
    fn folders(self: &Rc<Self>, query: &str) -> Vec<String> {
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
            list.push(if path == Path::new("/") { "/".into() } else { text(&path) });
        }
        let matching = folder.1.iter().filter(|child| {
            let name = child.file_name().unwrap_or_default().to_string_lossy().to_lowercase();
            // Hidden folders appear once the user types the dot.
            **child != path
                && name.starts_with(&prefix)
                && (prefix.starts_with('.') || !name.starts_with('.'))
        });
        list.extend(matching.take(COMPLETIONS).map(|child| text(child)));
        list
    }

    /// Complete the typed path with the selected folder, ready for the next part.
    fn complete(&self) -> bool {
        let Some(picker) = self.picker.get() else { return false };
        let query = picker.query();
        if !query.starts_with(['/', '~']) {
            return false;
        }
        let folder = self.folder.borrow();
        let prefix = query.rsplit('/').next().unwrap_or_default().to_lowercase();
        let named = |path: &&PathBuf| {
            let name = path.file_name().unwrap_or_default().to_string_lossy().to_lowercase();
            name.starts_with(&prefix)
        };
        let Some(next) = folder.1.iter().find(named).cloned() else { return false };
        drop(folder);
        if let Some(search) = &picker.search {
            search.set_text(&format!("{}/", short_path(&next.to_string_lossy())));
            search.set_position(-1);
        }
        true
    }

    fn choose(self: &Rc<Self>, place: &str, direct: bool) {
        if self.busy.get() {
            return;
        }
        if direct {
            return self.create(String::new(), place.into(), place.into());
        }
        self.busy.set(true);
        let (this, place) = (Rc::clone(self), place.to_owned());
        glib::spawn_future_local(async move {
            let result = git::inspect(Path::new(&place)).await;
            this.busy.set(false);
            match result {
                Ok(Some(repository)) => this.details(place, repository),
                Ok(None) => this.create(String::new(), place.clone(), place),
                Err(error) => {
                    this.shell.send(Msg::Problem(tr!("Cannot open the project"), error.to_string()))
                }
            }
        });
    }

    fn create(&self, title: String, project: String, cwd: String) {
        let remote = project.starts_with("ssh://");
        let title = if title.is_empty() { (self.titles)(&project) } else { title };
        // An SSH workspace starts on the server, so its local folder is only a place to be.
        let cwd = if remote { home().to_string_lossy().into_owned() } else { cwd };
        match Task::new(title, project, cwd) {
            Ok(task) => {
                self.shell.send(Msg::Create(task, remote));
                self.shell.dismiss();
            }
            Err(error) => self.shell.send(Msg::Problem(tr!("Cannot create a workspace"), error.to_string())),
        }
    }

    fn details(self: &Rc<Self>, project: String, repository: Repository) {
        let name = adw::EntryRow::builder().title(tr!("Name")).build();
        let checkouts = gtk::StringList::new(&[&tr!("Current checkout"), &tr!("New worktree")]);
        let checkout = adw::ComboRow::builder().title(tr!("Checkout")).model(&checkouts).build();
        let names: Vec<&str> = repository.branches.iter().map(String::as_str).collect();
        let base = adw::ComboRow::builder()
            .title(tr!("Base branch"))
            .model(&gtk::StringList::new(&names))
            .enable_search(true)
            .expression(gtk::PropertyExpression::new(
                gtk::StringObject::static_type(),
                gtk::Expression::NONE,
                "string",
            ))
            .build();
        base.set_search_match_mode(gtk::StringFilterMatchMode::Substring);
        let group = adw::PreferencesGroup::new();
        group.add(&name);
        group.add(&checkout);
        group.add(&base);
        // A repository without a commit has nothing to base a worktree on.
        checkout.set_sensitive(!names.is_empty());
        let status = gtk::Label::builder()
            .wrap(true)
            .wrap_mode(gtk::pango::WrapMode::WordChar)
            .xalign(0.0)
            .css_classes(["caption", "dimmed", "create-status"])
            .build();
        let content =
            gtk::Box::builder().orientation(gtk::Orientation::Vertical).css_classes(["form"]).build();
        content.append(&group);
        content.append(&status);

        let submit = gtk::Button::builder()
            .label(tr!("Create"))
            .css_classes(["suggested-action"])
            .receives_default(true)
            .build();
        let hints = [("Ctrl+Enter", tr!("Create")), ("Tab", tr!("Move")), ("Esc", tr!("Back"))];
        let title = Task::project_name_of(&project);
        let (view, _) = {
            let footer = frame::footer(&hints, &[&submit]);
            frame::page(&self.shell, &title, &short_path(&project), &content, &footer)
        };

        let folder = Rc::new(tree());
        let describe = {
            let (base, status, folder) = (base.clone(), status.clone(), Rc::clone(&folder));
            let current = repository.current.clone();
            move |checkout: &adw::ComboRow| {
                let new = checkout.selected() == 1;
                base.set_visible(new);
                status.remove_css_class("error");
                status.set_text(&match (new, current.is_empty()) {
                    (true, _) => {
                        tr!(
                            "Creates branch {branch} in {folder}",
                            branch = branch(&folder),
                            folder = short(&folder)
                        )
                    }
                    (false, true) => tr!("No branch is checked out"),
                    (false, false) => tr!("On branch {branch}", branch = current),
                });
            }
        };
        describe(&checkout);
        checkout.connect_selected_notify(describe);

        let page = adw::NavigationPage::new(&view, &title);
        let this = Rc::downgrade(self);
        let run = {
            let (name, form) = (name.clone(), content.clone());
            Rc::new(move || {
                let Some(this) = this.upgrade() else { return };
                if this.busy.get() {
                    return;
                }
                let title = name.text().trim().to_owned();
                let base =
                    repository.branches.get(base.selected() as usize).filter(|_| checkout.selected() == 1);
                let Some(base) = base.cloned() else {
                    return this.create(title, project.clone(), project.clone());
                };
                this.busy.set(true);
                form.set_sensitive(false);
                status.remove_css_class("error");
                status.set_text(&tr!("Creating the worktree…"));
                let (form, status, folder) = (form.clone(), status.clone(), Rc::clone(&folder));
                let (root, project) = (repository.root.clone(), project.clone());
                glib::spawn_future_local(async move {
                    let result = git::add_worktree(&root, &folder, &branch(&folder), &base).await;
                    this.busy.set(false);
                    form.set_sensitive(true);
                    match result {
                        Ok(()) => this.create(title, project, folder.to_string_lossy().into_owned()),
                        Err(error) => {
                            status.add_css_class("error");
                            status.set_text(&error.to_string());
                        }
                    }
                });
            })
        };
        let click = Rc::clone(&run);
        submit.connect_clicked(move |_| click());
        // The form belongs to `run`, so its own signals cannot keep it alive.
        let enter = Rc::downgrade(&run);
        name.connect_entry_activated(move |_| {
            if let Some(run) = enter.upgrade() {
                run();
            }
        });
        let shortcuts = gtk::ShortcutController::new();
        shortcuts.set_propagation_phase(gtk::PropagationPhase::Capture);
        for key in ["<Control>Return", "<Control>KP_Enter"] {
            let run = Rc::clone(&run);
            shortcuts.add_shortcut(gtk::Shortcut::new(
                gtk::ShortcutTrigger::parse_string(key),
                Some(gtk::CallbackAction::new(move |_, _| {
                    run();
                    glib::Propagation::Stop
                })),
            ));
        }
        view.add_controller(shortcuts);
        page.connect_shown(move |_| {
            name.grab_focus();
        });
        self.pages.push(&page);
    }
}

/// Every worktree gets a folder of its own, which also names its branch.
fn tree() -> PathBuf {
    let id = glib::uuid_string_random().replace('-', "");
    home().join(".atowm/worktrees").join(&id[..12])
}

fn branch(folder: &Path) -> String {
    format!("atowm/{}", folder.file_name().unwrap_or_default().to_string_lossy())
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
