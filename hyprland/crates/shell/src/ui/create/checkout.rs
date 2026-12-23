//! The second page: which checkout of a repository to use, and what to open in it.

use super::{Create, short};
use crate::{
    app::Msg,
    git::{self, Base, Failure, RemoteBranch, Repository},
    ui::frame::{Hints, MainAction, Page},
};
use adw::prelude::*;
use atowm_core::{model::Task, short_path};
use atowm_i18n::{tr, trn};
use atowm_theme::Icon;
use futures_util::future::join_all;
use gtk::glib;
use std::{
    cell::{Cell, RefCell},
    path::PathBuf,
    rc::{Rc, Weak},
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Mode {
    Current,
    Existing,
    New,
}

struct Form {
    create: Weak<Create>,
    project: String,
    repository: RefCell<Repository>,
    /// What the rows of the lists stand for.
    modes: RefCell<Vec<Mode>>,
    bases: RefCell<Vec<Base>>,
    presets: Vec<Option<String>>,
    /// Where a new worktree goes. Its name is also the name of its branch.
    folder: RefCell<PathBuf>,
    /// The lists are being filled, so their signals mean nothing.
    filling: Cell<bool>,
    fields: gtk::Box,
    name: adw::EntryRow,
    checkout: adw::ComboRow,
    worktree: adw::ComboRow,
    base: adw::ComboRow,
    refresh: gtk::Button,
    preset: adw::ComboRow,
    status: gtk::Label,
    submit: MainAction,
}

/// What a key does.
type Run = fn(&Rc<Form>);

fn combo(title: &str) -> adw::ComboRow {
    let row = adw::ComboRow::builder()
        .title(title)
        .expression(gtk::PropertyExpression::new(
            gtk::StringObject::static_type(),
            gtk::Expression::NONE,
            "string",
        ))
        .build();
    row.set_search_match_mode(gtk::StringFilterMatchMode::Substring);
    row
}

fn fill(row: &adw::ComboRow, names: &[String], selected: Option<usize>) {
    let names: Vec<&str> = names.iter().map(String::as_str).collect();
    row.set_model(Some(&gtk::StringList::new(&names)));
    row.set_selected(selected.map_or(gtk::INVALID_LIST_POSITION, |index| index as u32));
}

pub(super) fn page(create: &Rc<Create>, project: String, repository: Repository) -> adw::NavigationPage {
    let settings = &create.shell.settings;
    let presets: Vec<Option<String>> =
        std::iter::once(None).chain(settings.preset_names().map(|name| Some(name.into()))).collect();
    let refresh = gtk::Button::builder()
        .icon_name(create.shell.theme.icon(Icon::Refresh))
        .css_classes(["flat"])
        .valign(gtk::Align::Center)
        .tooltip_text(format!("{}  ·  F5", tr!("Look for new branches on the server")))
        .visible(!repository.remotes.is_empty())
        .build();
    let form = Rc::new(Form {
        create: Rc::downgrade(create),
        project,
        repository: RefCell::new(repository),
        modes: RefCell::default(),
        bases: RefCell::default(),
        presets,
        folder: RefCell::new(git::new_folder()),
        filling: Cell::new(false),
        fields: gtk::Box::builder().orientation(gtk::Orientation::Vertical).css_classes(["form"]).build(),
        name: adw::EntryRow::builder().title(tr!("Name")).build(),
        checkout: combo(&tr!("Checkout")),
        worktree: combo(&tr!("Worktree")),
        base: combo(&tr!("Base branch")),
        refresh,
        preset: combo(&tr!("Preset")),
        status: gtk::Label::builder()
            .wrap(true)
            .wrap_mode(gtk::pango::WrapMode::WordChar)
            .xalign(0.0)
            .css_classes(["caption", "dimmed", "create-status"])
            .build(),
        submit: MainAction::new(&tr!("Create")),
    });
    form.build(create)
}

impl Form {
    fn build(self: &Rc<Self>, create: &Rc<Create>) -> adw::NavigationPage {
        self.base.set_enable_search(true);
        self.worktree.set_enable_search(true);
        self.base.add_suffix(&self.refresh);
        let group = adw::PreferencesGroup::new();
        group.add(&self.name);
        for row in [&self.checkout, &self.worktree, &self.base, &self.preset] {
            group.add(row);
        }
        self.fields.append(&group);
        self.fields.append(&self.status);

        let names: Vec<String> =
            self.presets.iter().map(|name| name.clone().unwrap_or_else(|| tr!("None"))).collect();
        let default = create.shell.settings.default_preset(false);
        fill(&self.preset, &names, self.presets.iter().position(|name| name.as_deref() == default));
        self.preset.set_visible(names.len() > 1);
        self.fill(Mode::Current);

        let (hints, title) = (Hints::default(), Task::project_name_of(&self.project));
        let place = short_path(&self.project);
        let view = Page::new(&create.shell, &title, &place, &self.fields, &hints, Some(&self.submit)).root;
        hints.set(&[("Ctrl+Enter", tr!("Create")), ("Tab", tr!("Move")), ("Esc", tr!("Back"))]);

        // The widgets hold the form weakly. The page holds it for as long as it is open.
        for row in [&self.checkout, &self.worktree, &self.base] {
            let this = Rc::downgrade(self);
            row.connect_selected_notify(move |_| {
                if let Some(this) = this.upgrade().filter(|this| !this.filling.get()) {
                    this.describe();
                }
            });
        }
        let this = Rc::downgrade(self);
        self.refresh.connect_clicked(move |_| {
            if let Some(this) = this.upgrade() {
                this.refresh();
            }
        });
        let this = Rc::downgrade(self);
        self.submit.connect_clicked(move |_| {
            if let Some(this) = this.upgrade() {
                this.run();
            }
        });
        let this = Rc::downgrade(self);
        self.name.connect_entry_activated(move |_| {
            if let Some(this) = this.upgrade() {
                this.run();
            }
        });
        let shortcuts = gtk::ShortcutController::new();
        shortcuts.set_propagation_phase(gtk::PropagationPhase::Capture);
        let actions: [(&str, Run); 3] =
            [("<Control>Return", Self::run), ("<Control>KP_Enter", Self::run), ("F5", Self::refresh)];
        for (key, action) in actions {
            let this = Rc::downgrade(self);
            shortcuts.add_shortcut(gtk::Shortcut::new(
                gtk::ShortcutTrigger::parse_string(key),
                Some(gtk::CallbackAction::new(move |_, _| {
                    if let Some(this) = this.upgrade() {
                        action(&this);
                    }
                    glib::Propagation::Stop
                })),
            ));
        }
        view.add_controller(shortcuts);
        let page = adw::NavigationPage::new(&view, &title);
        let name = self.name.clone();
        page.connect_shown(move |_| {
            name.grab_focus();
        });
        let owner = RefCell::new(Some(Rc::clone(self)));
        page.connect_hidden(move |_| {
            owner.take();
        });
        page
    }

    fn mode(&self) -> Mode {
        self.modes.borrow().get(self.checkout.selected() as usize).copied().unwrap_or(Mode::Current)
    }

    fn chosen(&self) -> Option<Base> {
        self.bases.borrow().get(self.base.selected() as usize).cloned()
    }

    /// List what the repository has, and select `mode`.
    fn fill(&self, mode: Mode) {
        self.filling.set(true);
        let chosen = self.chosen();
        let repository = self.repository.borrow();
        let mut modes = vec![(Mode::Current, tr!("Current checkout"))];
        if !repository.worktrees.is_empty() {
            modes.push((Mode::Existing, tr!("Existing worktree")));
        }
        // A repository without a commit has nothing to base a worktree on.
        if !repository.branches.is_empty() || !repository.remotes.is_empty() {
            modes.push((Mode::New, tr!("New worktree")));
        }
        let (modes, names): (Vec<_>, Vec<_>) = modes.into_iter().unzip();
        fill(&self.checkout, &names, modes.iter().position(|other| *other == mode).or(Some(0)));
        self.modes.replace(modes);

        let worktrees: Vec<String> = repository.worktrees.iter().map(|folder| short(folder)).collect();
        // One that was just made comes last.
        fill(&self.worktree, &worktrees, worktrees.len().checked_sub(1));

        let bases: Vec<Base> = repository
            .branches
            .iter()
            .cloned()
            .map(Base::Local)
            .chain(repository.tracking.keys().cloned().map(Base::Remote))
            .collect();
        let names: Vec<String> = bases.iter().map(Base::name).collect();
        let selected = match &chosen {
            Some(chosen) => bases.iter().position(|base| base == chosen),
            None => (!bases.is_empty()).then_some(0),
        };
        fill(&self.base, &names, selected);
        self.bases.replace(bases);
        drop(repository);
        self.filling.set(false);
        self.describe();
    }

    /// Say what Create does.
    fn describe(&self) {
        let (mode, base) = (self.mode(), self.chosen());
        self.worktree.set_visible(mode == Mode::Existing);
        self.base.set_visible(mode == Mode::New);
        self.submit.set_sensitive(mode != Mode::New || base.is_some());
        let repository = self.repository.borrow();
        let folder = self.folder.borrow();
        let (branch, folder) = (git::own_branch(&folder), short(&folder));
        self.say(&match (mode, base) {
            (Mode::Current, _) if repository.current.is_empty() => tr!("No branch is checked out"),
            (Mode::Current, _) => tr!("On branch {branch}", branch = repository.current),
            (Mode::Existing, _) => tr!("Opens the worktree as it is"),
            (Mode::New, None) => tr!("Choose a base branch"),
            (Mode::New, Some(Base::Local(_))) => {
                tr!("Creates branch {branch} in {folder}", branch = branch, folder = folder)
            }
            (Mode::New, Some(base)) => tr!(
                "Fetches the latest {base} and creates branch {branch} in {folder}",
                base = base.name(),
                branch = branch,
                folder = folder
            ),
        });
    }

    fn say(&self, text: &str) {
        self.status.remove_css_class("error");
        self.status.set_text(text);
    }

    fn complain(&self, text: &str) {
        self.status.add_css_class("error");
        self.status.set_text(text);
    }

    /// Ask every server for its branches. The lists stay usable in the meantime.
    fn refresh(self: &Rc<Self>) {
        let (root, remotes) = {
            let repository = self.repository.borrow();
            (repository.root.clone(), repository.remotes.clone())
        };
        if self.mode() != Mode::New || remotes.is_empty() || !self.refresh.is_sensitive() {
            return;
        }
        self.refresh.set_sensitive(false);
        self.say(&trn!("Asking the server…", "Asking {n} servers…", remotes.len()));
        // Closing the page ends the requests with it.
        let this = Rc::downgrade(self);
        let work = glib::spawn_future_local(async move {
            let lists = join_all(remotes.iter().map(|remote| git::list_remote(&root, remote))).await;
            let Some(this) = this.upgrade() else { return };
            this.refresh.set_sensitive(true);
            let mut problems = Vec::new();
            for (remote, list) in remotes.iter().zip(lists) {
                match list {
                    Ok(list) => this.replace(remote, list),
                    Err(error) => problems.push(error.to_string()),
                }
            }
            this.fill(this.mode());
            if !problems.is_empty() {
                this.complain(&problems.join("\n"));
            }
        });
        let work = Cell::new(Some(work));
        self.refresh.connect_unmap(move |_| {
            if let Some(work) = work.take() {
                work.abort();
            }
        });
    }

    fn replace(&self, remote: &str, list: Vec<RemoteBranch>) {
        let mut repository = self.repository.borrow_mut();
        let known = std::mem::take(&mut repository.tracking);
        let (old, mut all): (Vec<_>, _) = known.into_iter().partition(|(branch, _)| branch.remote == remote);
        // An empty name means that no ref keeps the branch here yet.
        all.extend(list.into_iter().map(|branch| {
            let name = old.iter().find(|(other, _)| *other == branch).map(|(_, name)| name.clone());
            (branch, name.unwrap_or_default())
        }));
        repository.tracking = all.into_iter().collect();
    }

    fn run(self: &Rc<Self>) {
        let Some(create) = self.create.upgrade() else { return };
        if create.busy.get() || !self.submit.is_sensitive() {
            return;
        }
        let title = self.name.text().trim().to_owned();
        let preset = self.presets.get(self.preset.selected() as usize).cloned().flatten();
        // Find out before Git makes anything.
        if let Err(error) = create.check(preset.as_deref()) {
            return self.complain(&format!("{error:#}"));
        }
        let open = |folder: &str| create.create(&title, &self.project, folder, preset.as_deref());
        let base = match self.mode() {
            Mode::Current => return open(&self.project),
            Mode::Existing => {
                let worktree = self.worktree.selected() as usize;
                let folder = self.repository.borrow().worktrees.get(worktree).cloned();
                return folder.into_iter().for_each(|folder| open(&folder.to_string_lossy()));
            }
            Mode::New => self.chosen(),
        };
        let Some(base) = base else { return };
        create.busy.set(true);
        self.fields.set_sensitive(false);
        self.submit.set_sensitive(false);
        self.say(&match &base {
            Base::Local(_) => tr!("Creating the worktree…"),
            Base::Remote(_) => tr!("Fetching {branch}…", branch = base.name()),
        });
        // This finishes even if the dialog closes, and then it still opens the workspace.
        let (this, folder, repository) =
            (Rc::clone(self), self.folder.borrow().clone(), self.repository.borrow().clone());
        glib::spawn_future_local(async move {
            let result =
                git::add_worktree(&repository, &repository.root, &folder, &git::own_branch(&folder), &base)
                    .await;
            create.busy.set(false);
            this.fields.set_sensitive(true);
            this.submit.set_sensitive(true);
            match result {
                Ok(()) => create.create(&title, &this.project, &folder.to_string_lossy(), preset.as_deref()),
                Err(error) => this.failed(&create, error),
            }
        });
    }

    fn failed(&self, create: &Create, error: Failure) {
        let reason = error.to_string();
        if !create.dialog.is_mapped() {
            return create.shell.send(Msg::Problem(tr!("Cannot create the worktree"), reason));
        }
        match error {
            Failure::Missing(base) => {
                {
                    let mut repository = self.repository.borrow_mut();
                    match &base {
                        Base::Local(name) => repository.branches.retain(|branch| branch != name),
                        Base::Remote(branch) => {
                            repository.tracking.remove(branch);
                        }
                    }
                }
                self.fill(Mode::New);
                self.base.grab_focus();
            }
            Failure::Saved(folder, _) => {
                // Trying again opens this one. The next one needs a name of its own.
                self.repository.borrow_mut().worktrees.push(folder);
                self.folder.replace(git::new_folder());
                self.fill(Mode::Existing);
                self.worktree.grab_focus();
            }
            Failure::Other(_) => {}
        }
        self.complain(&reason);
    }
}
