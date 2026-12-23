//! New notifications, in the corner of the focused monitor.

use super::{inbox, label, set_class, surface};
use crate::{app::Msg, shell::Shell};
use atowm_services::notifications::{Change, Lifetime, Notice, Notifications, Origin, Urgency};
use atowm_theme::Icon;
use gtk::{gdk, gio, glib, prelude::*};
use gtk4_layer_shell::{Edge, Layer, LayerShell};
use std::{
    cell::{Cell, RefCell},
    path::Path,
    rc::Rc,
    time::{Duration, Instant},
};

const REVEAL: u32 = 165;
/// The most lines of an error.
const ERROR: i32 = 6;

struct Card {
    id: u32,
    root: gtk::Revealer,
    gauge: gtk::ProgressBar,
    close: gtk::Button,
    /// Total and remaining time. None waits for the user.
    time: Option<(Duration, Cell<Duration>)>,
    started: Cell<Option<Instant>>,
    timer: RefCell<Option<glib::SourceId>>,
    /// Stays above the dialog, which it can be about.
    above: Cell<bool>,
}

struct Inner {
    shell: Shell,
    window: gtk::Window,
    stack: gtk::Box,
    cards: RefCell<Vec<Rc<Card>>>,
    /// A dialog covers the previews that came before it, so their time stands still.
    covered: Cell<bool>,
}

#[derive(Clone)]
pub struct Previews(Rc<Inner>);

impl Previews {
    pub fn new(shell: &Shell) -> Self {
        let window = surface("previews", Layer::Overlay, &[Edge::Top, Edge::Right]);
        window.set_exclusive_zone(0);
        let stack = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .css_classes(["preview-stack"])
            .build();
        window.set_child(Some(&stack));
        let this = Self(Rc::new(Inner {
            shell: shell.clone(),
            window,
            stack,
            cards: RefCell::default(),
            covered: Cell::new(false),
        }));
        let feed = Rc::downgrade(&this.0);
        shell.notifications.observe(move |change| {
            if let Some(inner) = feed.upgrade() {
                let previews = Self(inner);
                match change {
                    Change::Posted(id) => previews.post(id),
                    Change::Removed(id) => previews.drop_card(id),
                }
            }
        });
        this
    }

    fn feed(&self) -> &Notifications {
        &self.0.shell.notifications
    }

    fn post(&self, id: u32) {
        let Some(notice) = self.feed().find(id) else { return };
        // Do Not Disturb still lets urgent messages through, and what this session could not do.
        let urgent = notice.urgency == Urgency::Critical || notice.origin == Origin::Shell;
        if self.feed().quiet.get() && !urgent {
            return self.feed().expire(id);
        }
        self.drop_card(id);
        let limit = self.0.shell.settings.notifications.visible;
        while self.0.cards.borrow().len() >= limit {
            let oldest = self.0.cards.borrow().last().map(|card| card.id);
            if let Some(oldest) = oldest {
                self.expire(oldest);
            }
        }
        let card = self.card(&notice);
        self.0.stack.prepend(&card.root);
        self.0.cards.borrow_mut().insert(0, Rc::clone(&card));
        self.place();
        card.above.set(self.0.covered.get() && notice.origin == Origin::Shell);
        self.reveal();
        // Start the transition after the first frame has the card's size.
        let root = card.root.clone();
        glib::idle_add_local_once(move || root.set_reveal_child(true));
        if self.shown(&card) {
            self.run(&card);
        }
    }

    fn shown(&self, card: &Card) -> bool {
        !self.0.covered.get() || card.above.get()
    }

    /// Show the cards that no dialog covers. Closing the surface is one frame. A fade would keep
    /// the compositor busy.
    fn reveal(&self) {
        let cards = self.0.cards.borrow();
        for card in &*cards {
            card.root.set_visible(self.shown(card));
            // A dialog keeps the pointer to itself. What is above it goes away by itself.
            card.close.set_opacity(if self.0.covered.get() { 0.0 } else { 1.0 });
        }
        self.0.window.set_visible(cards.iter().any(|card| self.shown(card)));
    }

    fn place(&self) {
        let name = self.0.shell.view.with(|view| view.focused_output().map(|output| output.name.clone()));
        let display = gtk::prelude::WidgetExt::display(&self.0.window);
        let monitor = display
            .monitors()
            .iter::<gdk::Monitor>()
            .flatten()
            .find(|monitor| monitor.connector().map(String::from) == name);
        // Moving an open surface would close and reopen it.
        if !self.0.window.is_visible() {
            self.0.window.set_monitor(monitor.as_ref());
        }
    }

    fn card(&self, notice: &Notice) -> Rc<Card> {
        let shell = &self.0.shell;
        let body = gtk::Box::builder().css_classes(["notice"]).build();
        set_class(&body, "urgent", notice.urgency == Urgency::Critical);
        body.set_size_request(shell.theme.metrics.preview_width, -1);
        let gauge = gtk::ProgressBar::builder()
            .orientation(gtk::Orientation::Vertical)
            .inverted(true)
            .css_classes(["gauge"])
            .visible(false)
            .build();
        body.append(&gauge);
        if let Some(image) = image(notice) {
            image.set_pixel_size(32);
            image.set_valign(gtk::Align::Start);
            image.add_css_class("notice-icon");
            body.append(&image);
        }
        let lines = gtk::Box::builder()
            .orientation(gtk::Orientation::Vertical)
            .valign(gtk::Align::Center)
            .hexpand(true)
            .css_classes(["notice-text"])
            .build();
        let first = gtk::Box::builder().css_classes(["metadata"]).build();
        let source = label(&inbox::source(notice), &["source", "caption-heading"]);
        source.set_hexpand(true);
        first.append(&source);
        let time = glib::DateTime::from_unix_local(notice.time).and_then(|time| time.format("%H:%M"));
        first.append(&label(&time.unwrap_or_default(), &["time", "caption", "dimmed", "numeric"]));
        lines.append(&first);
        // One line each. The inbox has the whole message. An error can be about an open dialog, which
        // the inbox would close, so it is whole here.
        let line = |text: &str, classes: &[&str], most: i32| {
            let label = label(&text.split_whitespace().collect::<Vec<_>>().join(" "), classes);
            // The card decides the width, not its longest line.
            label.set_max_width_chars(1);
            if most > 1 {
                label.set_wrap(true);
                label.set_wrap_mode(gtk::pango::WrapMode::WordChar);
                label.set_lines(most);
            }
            lines.append(&label);
        };
        line(&notice.summary, &["subject", "heading"], 1);
        if !notice.body.is_empty() {
            line(&notice.body, &["message"], if notice.origin == Origin::Shell { ERROR } else { 1 });
        }
        body.append(&lines);
        let close = gtk::Button::builder()
            .icon_name(shell.theme.icon(Icon::Close))
            .css_classes(["flat", "circular", "notice-close"])
            .valign(gtk::Align::Start)
            .focusable(false)
            .tooltip_text(shell.keys.hint("hideNotifications", &atowm_i18n::tr!("Hide")))
            .build();
        body.append(&close);

        let root = gtk::Revealer::builder()
            .transition_type(gtk::RevealerTransitionType::Crossfade)
            .transition_duration(REVEAL)
            .child(&body)
            .build();
        let default = Duration::from_secs(shell.settings.notifications.timeout.into());
        let time = match notice.lifetime {
            Lifetime::Default => Some(default),
            Lifetime::Milliseconds(time) => Some(Duration::from_millis(time.max(1000).into())),
            Lifetime::UntilDismissed => None,
        };
        let card = Rc::new(Card {
            id: notice.id,
            root,
            gauge,
            close: close.clone(),
            time: time.map(|time| (time, Cell::new(time))),
            started: Cell::new(None),
            timer: RefCell::default(),
            above: Cell::default(),
        });

        let hide = self.clone();
        let id = notice.id;
        close.connect_clicked(move |_| hide.expire(id));
        let opens = notice.default_action().is_some() || matches!(notice.origin, Origin::Workspace(_));
        let click = gtk::GestureClick::new();
        let this = self.clone();
        click.connect_released(move |_, _, _, _| {
            if opens {
                this.0.shell.send(Msg::Notice(id, "default".into()));
            } else {
                this.expire(id);
            }
        });
        lines.add_controller(click);
        // Reading one stops its time.
        let motion = gtk::EventControllerMotion::new();
        let (enter, leave) = (self.clone(), self.clone());
        let (first, second) = (Rc::downgrade(&card), Rc::downgrade(&card));
        motion.connect_enter(move |_, _, _| {
            if let Some(card) = first.upgrade() {
                enter.pause(&card);
            }
        });
        motion.connect_leave(move |_| {
            if let Some(card) = second.upgrade().filter(|card| leave.shown(card)) {
                leave.run(&card);
            }
        });
        body.add_controller(motion);
        card
    }

    fn pause(&self, card: &Card) {
        if let Some(timer) = card.timer.take() {
            timer.remove();
        }
        if let (Some(started), Some((_, left))) = (card.started.take(), &card.time) {
            left.set(left.get().saturating_sub(started.elapsed()));
        }
    }

    /// Sleep until the preview ends, or until its countdown loses a step.
    fn run(&self, card: &Rc<Card>) {
        let Some((total, left)) = &card.time else { return };
        self.pause(card);
        let left = left.get();
        if left.is_zero() {
            return self.expire(card.id);
        }
        let steps = self.0.shell.theme.metrics.preview_steps;
        let wait = if steps == 0 {
            left
        } else {
            let lit = (left.as_secs_f64() / total.as_secs_f64() * f64::from(steps)).ceil();
            card.gauge.set_visible(true);
            card.gauge.set_fraction(lit / f64::from(steps));
            left.saturating_sub(total.mul_f64((lit - 1.0) / f64::from(steps))).max(Duration::from_millis(16))
        };
        card.started.set(Some(Instant::now()));
        let (this, next) = (self.clone(), Rc::downgrade(card));
        *card.timer.borrow_mut() = Some(glib::timeout_add_local_once(wait, move || {
            if let Some(card) = next.upgrade() {
                card.timer.take();
                this.run(&card);
            }
        }));
    }

    fn expire(&self, id: u32) {
        self.drop_card(id);
        self.feed().expire(id);
    }

    fn drop_card(&self, id: u32) {
        let mut cards = self.0.cards.borrow_mut();
        let Some(index) = cards.iter().position(|card| card.id == id) else { return };
        let card = cards.remove(index);
        drop(cards);
        self.pause(&card);
        self.reveal();
        self.0.stack.remove(&card.root);
        // Let the surface shrink back to the cards that remain.
        self.0.window.set_default_size(-1, -1);
    }

    pub fn hide(&self) {
        self.expire_all(|_| true);
    }

    /// Hide what a dialog does not cover. Returns whether there was anything.
    pub fn hide_above(&self) -> bool {
        self.0.covered.get() && self.expire_all(|card| card.above.get())
    }

    fn expire_all(&self, which: fn(&Card) -> bool) -> bool {
        let ids: Vec<u32> =
            self.0.cards.borrow().iter().filter(|card| which(card)).map(|card| card.id).collect();
        ids.iter().for_each(|id| self.expire(*id));
        !ids.is_empty()
    }

    pub fn cover(&self, covered: bool) {
        if self.0.covered.replace(covered) == covered {
            return;
        }
        let cards = self.0.cards.borrow().clone();
        cards.iter().for_each(|card| card.above.set(false));
        self.reveal();
        for card in cards {
            if covered {
                self.pause(&card);
            } else {
                self.run(&card);
            }
        }
    }
}

fn image(notice: &Notice) -> Option<gtk::Image> {
    let icon = notice.icon.strip_prefix("file://").unwrap_or(&notice.icon);
    if icon.is_empty() {
        return None;
    }
    if icon.starts_with('/') {
        return Path::new(icon)
            .is_file()
            .then(|| gtk::Image::from_gicon(&gio::FileIcon::new(&gio::File::for_path(icon))));
    }
    Some(gtk::Image::from_icon_name(icon))
}
