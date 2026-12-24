//! What a draft could say next: the ghost text after it, and the list of commands and skills.

use super::{Composer, MARGIN};
use crate::{
    action::draft::{self, Command},
    ui::kit::label,
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::Work;
use gtk::pango;
use std::rc::Rc;

/// The most that the list takes before it scrolls.
pub(super) const SUGGESTIONS: i32 = 190;

/// Something to insert at the cursor.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(super) struct Match {
    pub(super) word: String,
    pub(super) hint: String,
}

impl Composer {
    pub(super) fn highlight(&self) {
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
    pub(super) fn suffix(&self) -> String {
        let at_end = self.typed().is_some_and(|typed| typed == self.text());
        let plan = self.plan.borrow();
        let plan = plan.as_ref().filter(|_| at_end && !self.hidden.get() && self.matches.borrow().is_empty());
        plan.map(|plan| plan.suffix.clone()).unwrap_or_default()
    }

    pub(super) fn show_ghost(&self) {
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

    pub(super) fn suggest(self: &Rc<Self>) {
        let matches = self.find_matches();
        if *self.matches.borrow() != matches {
            self.list.remove_all();
            for found in &matches {
                let line = gtk::Box::builder().css_classes(["suggestion"]).build();
                let word = label(&found.word, &["heading"]);
                word.set_ellipsize(pango::EllipsizeMode::None);
                line.append(&word);
                line.append(&label(&found.hint, &["dimmed"]));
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
        let token = draft::token(&typed);
        if !token.is_some_and(|token| token.starts_with('$')) {
            // The next word asks again if this one got no answer.
            self.listing.take();
        }
        let Some(token) = token else { return Vec::new() };
        let found: Vec<Match> = if token.starts_with('$') {
            self.list_skills();
            let skills = self.skills.borrow();
            let skills = skills.iter().flat_map(|(_, skills)| skills);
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
        let host = Rc::clone(&self.host.borrow());
        let saved = self.plan.borrow().as_ref().and_then(|plan| host.saved(plan));
        let folder = saved.unwrap_or_else(|| self.place.borrow().folder.clone());
        self.skills.borrow_mut().take_if(|(other, _)| *other != folder);
        let asked = self.listing.borrow().as_ref().is_some_and(|(other, _)| *other == folder);
        if asked || self.skills.borrow().is_some() {
            return;
        }
        let this = Rc::downgrade(self);
        let wanted = folder.clone();
        let work = Work::spawn(async move {
            let skills = host.skills(&folder).await;
            let Some(this) = this.upgrade() else { return };
            match skills {
                Ok(skills) => {
                    this.skills.replace(Some((folder, skills)));
                    this.suggest();
                }
                Err(problem) => this.failed(tr!("Cannot list the skills"), &problem),
            }
        });
        self.listing.replace(Some((wanted, work)));
    }

    pub(super) fn insert(&self, index: usize) {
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
            && let Some(skill) = self.skills.borrow().as_ref().and_then(|(_, skills)| skills.get(name))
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
}
