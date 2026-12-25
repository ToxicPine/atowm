//! New notifications, in the corner of the focused monitor.
//!
//! A few have a card. The rest wait, and the ends of their cards show how many there are. Time only
//! passes for the notifications on screen, and stands still under the pointer or behind a dialog.
//! A card unfolds under the pointer. An urgent one is always open.
//!
//! ```text
//! .preview-stack        the canvas, which places its children itself
//!   .stack-edge         .above and .below, with up to three .sheet
//!   .notice             a card. It has no padding of its own
//!     .gauge            the time that is left
//!     .face             what always shows
//!     .unfolded-actions
//! ```

mod edge;
mod fold;
mod queue;

use self::{edge::Edge, fold::Fold, queue::Queue};
use crate::{
    app::Msg,
    shell::Shell,
    ui::{
        dialogs::inbox,
        kit::{Headline, lines, paragraph, set_class, surface, unfolding},
    },
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::{
    Subscription,
    notifications::{Change, Lifetime, Notice, Notifications, Origin, Urgency},
};
use atowm_theme::Icon;
use gtk::{cairo, gdk, glib};
use gtk4_layer_shell::{Edge as Side, Layer, LayerShell};
use std::{
    cell::{Cell, OnceCell, RefCell},
    collections::HashMap,
    rc::Rc,
    time::{Duration, Instant},
};

const MOVE: u32 = 200;
/// How far a card travels as it comes and goes.
const SLIDE: f64 = 20.0;
const GAP: i32 = 8;
/// The most lines of an error.
const ERROR: i32 = 6;
/// The most notifications to show after a window that filled the monitor. The inbox has the others.
const HELD: usize = 3;
/// How far the pointer moves before it means a card, and not whatever was there before it.
const NUDGE: f64 = 4.0;

/// A notification that has not run out, whether or not it has a card.
struct Item {
    /// Total and remaining time. None waits for the user.
    time: Option<(Duration, Cell<Duration>)>,
    /// Stays above the dialog, which it can be about.
    above: Cell<bool>,
    /// Even a window that fills the monitor does not hold it back.
    pressing: bool,
}

/// Where a card is, or on its way to.
#[derive(Clone, Copy, Default)]
struct Place {
    y: f64,
    opacity: f64,
    height: f64,
}

impl Place {
    fn between(from: Self, to: Self, progress: f64) -> Self {
        let mix = |from: f64, to: f64| from + (to - from) * progress;
        Self {
            y: mix(from.y, to.y),
            opacity: mix(from.opacity, to.opacity),
            height: mix(from.height, to.height),
        }
    }
}

struct Card {
    id: u32,
    root: gtk::Box,
    fold: Fold,
    gauge: gtk::ProgressBar,
    close: gtk::Button,
    /// One line of its text, and all of it with the actions.
    parts: [Vec<gtk::Widget>; 2],
    /// Its height without and with all of it.
    heights: [i32; 2],
    urgent: bool,
    open: Cell<bool>,
    /// Now, and at both ends of a transition.
    now: Cell<Place>,
    ends: Cell<(Place, Place)>,
}

impl Card {
    fn height(&self) -> i32 {
        self.heights[usize::from(self.open.get())]
    }

    fn unfolds(&self) -> bool {
        self.heights[1] > self.heights[0]
    }

    /// Which parts show.
    fn show(&self, open: bool) {
        for (parts, visible) in self.parts.iter().zip([!open, open]) {
            parts.iter().for_each(|part| part.set_visible(visible));
        }
    }

    fn aim(&self, y: f64, opacity: f64) {
        let place = Place { y, opacity, height: self.height().into() };
        self.ends.set((self.now.get(), place));
    }
}

struct Inner {
    shell: Shell,
    window: gtk::Window,
    canvas: gtk::Fixed,
    edges: [Edge; 2],
    queue: RefCell<Queue>,
    items: RefCell<HashMap<u32, Rc<Item>>>,
    /// From top to bottom.
    cards: RefCell<Vec<Rc<Card>>>,
    /// On their way out.
    leaving: RefCell<Vec<Rc<Card>>>,
    motion: RefCell<Option<adw::TimedAnimation>>,
    width: Cell<i32>,
    height: Cell<i32>,
    /// Since when time passes for the cards.
    started: Cell<Option<Instant>>,
    timer: RefCell<Option<glib::SourceId>>,
    hovered: Cell<bool>,
    /// Where the pointer came in.
    entrance: Cell<(f64, f64)>,
    /// A dialog covers the previews that came before it.
    covered: Cell<bool>,
    /// A window fills the monitor.
    held: Cell<bool>,
    _view: OnceCell<Subscription>,
}

#[derive(Clone)]
pub struct Previews(Rc<Inner>);

impl Previews {
    pub fn new(shell: &Shell) -> Self {
        let window = surface("previews", Layer::Overlay, &[Side::Top, Side::Right]);
        window.set_exclusive_zone(0);
        let canvas = gtk::Fixed::builder().css_classes(["preview-stack"]).build();
        window.set_child(Some(&canvas));
        let edges =
            [Edge::new(&tr!("Earlier Notifications"), true), Edge::new(&tr!("Later Notifications"), false)];
        for edge in &edges {
            canvas.put(&edge.root, 0.0, 0.0);
        }
        let this = Self(Rc::new(Inner {
            shell: shell.clone(),
            window,
            canvas,
            edges,
            queue: RefCell::new(Queue::with_room(shell.settings.notifications.visible)),
            items: RefCell::default(),
            cards: RefCell::default(),
            leaving: RefCell::default(),
            motion: RefCell::default(),
            width: Cell::default(),
            height: Cell::default(),
            started: Cell::default(),
            timer: RefCell::default(),
            hovered: Cell::default(),
            entrance: Cell::default(),
            covered: Cell::default(),
            held: Cell::default(),
            _view: OnceCell::new(),
        }));
        this.listen();
        this
    }

    fn listen(&self) {
        let feed = Rc::downgrade(&self.0);
        self.feed().observe(move |change| {
            if let Some(inner) = feed.upgrade() {
                let previews = Self(inner);
                match change {
                    Change::Posted(id) => previews.post(id),
                    Change::Orphaned(id) => {
                        previews.replace(id);
                        previews.arrange(1.0, MOVE);
                    }
                    Change::Removed(id) => previews.drop_item(id),
                }
            }
        });
        let weak = Rc::downgrade(&self.0);
        let view = self.0.shell.view.subscribe(move |_| {
            if let Some(inner) = weak.upgrade() {
                let held = inner.shell.fullscreen(inner.shell.focused_monitor().as_ref());
                if inner.held.replace(held) != held {
                    Self(inner).arrange(1.0, MOVE);
                }
            }
        });
        let _ = self.0._view.set(view);
        for (edge, step) in self.0.edges.iter().zip([-1, 1]) {
            let this = self.clone();
            edge.root.connect_clicked(move |_| this.scroll(step));
        }
        let wheel = gtk::EventControllerScroll::new(
            gtk::EventControllerScrollFlags::VERTICAL | gtk::EventControllerScrollFlags::DISCRETE,
        );
        let this = self.clone();
        wheel.connect_scroll(move |_, _, steps| {
            this.scroll(steps.round() as isize);
            glib::Propagation::Stop
        });
        self.0.canvas.add_controller(wheel);
        // Reading one stops the time.
        let pointer = gtk::EventControllerMotion::new();
        let (enter, over, leave) = (self.clone(), self.clone(), self.clone());
        pointer.connect_enter(move |_, x, y| {
            enter.pause();
            enter.0.hovered.set(true);
            enter.0.entrance.set((x, y));
        });
        pointer.connect_motion(move |_, x, y| {
            let (from_x, from_y) = over.0.entrance.get();
            if (x - from_x).hypot(y - from_y) >= NUDGE {
                over.unfold(y);
            }
        });
        pointer.connect_leave(move |_| {
            leave.0.hovered.set(false);
            leave.fold();
            leave.run();
        });
        self.0.canvas.add_controller(pointer);
        let hide = gtk::GestureClick::builder().button(gdk::BUTTON_SECONDARY).build();
        let this = self.clone();
        hide.connect_released(move |_, _, _, _| this.hide());
        self.0.canvas.add_controller(hide);
    }

    fn feed(&self) -> &Notifications {
        &self.0.shell.notifications
    }

    fn post(&self, id: u32) {
        let Some(notice) = self.feed().find(id) else { return };
        // Do Not Disturb still lets urgent messages through, and what this session could not do.
        let own = notice.origin == Origin::Shell;
        let pressing = own || notice.urgency == Urgency::Critical;
        let shell = &self.0.shell;
        // Someone looking at the application already sees what a resident notification has to say.
        let watched = || {
            let app = shell.focused_app.get();
            inbox::sender(shell, &notice).is_some_and(|sender| sender.has_window(&app))
        };
        let quiet = notice.urgency == Urgency::Low
            || self.feed().quiet.get() && !pressing
            || notice.resident && !self.0.items.borrow().contains_key(&id) && watched();
        if quiet {
            return self.expire(id);
        }
        self.pause();
        let held = self.0.held.get() && !pressing;
        if let Some(sound) = notice.sound.as_ref().filter(|_| shell.settings.notifications.sounds && !held) {
            shell.sounds.play(sound);
        }
        let default = Duration::from_secs(shell.settings.notifications.timeout.into());
        let time = match notice.lifetime {
            Lifetime::Default => Some(default),
            Lifetime::Milliseconds(time) => Some(Duration::from_millis(time.max(1000).into())),
            Lifetime::UntilDismissed => None,
        };
        let item = Item {
            time: time.map(|time| (time, Cell::new(time))),
            above: Cell::new(self.0.covered.get() && own),
            pressing,
        };
        self.0.items.borrow_mut().insert(id, Rc::new(item));
        {
            let mut queue = self.0.queue.borrow_mut();
            if own {
                queue.push(id);
                queue.show(id);
            } else if pressing {
                queue.push_ahead(id, self.0.cards.borrow().len());
            } else {
                queue.push(id);
            }
        }
        self.replace(id);
        self.arrange(1.0, MOVE);
        if held {
            let waiting = self.filtered(|item| !item.pressing);
            waiting.iter().rev().skip(HELD).for_each(|id| self.expire(*id));
        }
    }

    /// A new version takes the place of the old one.
    fn replace(&self, id: u32) {
        let index = self.0.cards.borrow().iter().position(|card| card.id == id);
        let (Some(index), Some(notice)) = (index, self.feed().find(id)) else { return };
        let card = self.card(&notice);
        let old = std::mem::replace(&mut self.0.cards.borrow_mut()[index], Rc::clone(&card));
        card.now.set(old.now.get());
        if old.open.get() && card.unfolds() {
            card.open.set(true);
            card.show(true);
        }
        self.0.canvas.remove(&old.root);
    }

    /// Open the card below the pointer. Those above stay open, so that nothing moves up from under it.
    fn unfold(&self, y: f64) {
        let card = {
            let cards = self.0.cards.borrow();
            let below = |card: &&Rc<Card>| {
                let Place { y: top, height, .. } = card.now.get();
                (top..top + height).contains(&y)
            };
            let Some(card) = cards.iter().find(below) else { return };
            let used: i32 = cards.iter().map(|card| card.height() + GAP).sum();
            let more = card.heights[1] - card.heights[0];
            if card.open.get() || !card.unfolds() || used + more > self.space() {
                return;
            }
            Rc::clone(card)
        };
        card.open.set(true);
        card.show(true);
        self.arrange(1.0, MOVE);
    }

    fn fold(&self) {
        let cards = self.0.cards.borrow().clone();
        let open: Vec<_> = cards.iter().filter(|card| card.open.get() && !card.urgent).collect();
        if !open.is_empty() {
            open.iter().for_each(|card| card.open.set(false));
            self.arrange(1.0, MOVE);
        }
    }

    fn scroll(&self, step: isize) {
        self.pause();
        if !self.0.covered.get() && self.0.queue.borrow_mut().scroll(step) {
            self.arrange(step.signum() as f64, MOVE);
        } else {
            self.run();
        }
    }

    /// What waits here and fits a description, in order.
    fn filtered(&self, which: impl Fn(&Item) -> bool) -> Vec<u32> {
        let (queue, items) = (self.0.queue.borrow(), self.0.items.borrow());
        queue.ids().iter().filter(|id| items.get(id).is_some_and(|item| which(item))).copied().collect()
    }

    /// What has a card now. A dialog leaves only what it caused.
    fn wanted(&self) -> Vec<u32> {
        let limit = self.0.shell.settings.notifications.visible;
        if self.0.covered.get() {
            self.filtered(|item| item.above.get())
        } else if self.0.held.get() {
            let mut pressing = self.filtered(|item| item.pressing);
            pressing.truncate(limit);
            pressing
        } else {
            self.0.queue.borrow().next(limit).to_vec()
        }
    }

    /// Give everything its place. New cards come from below if the direction is positive, and from
    /// above if it is negative.
    fn arrange(&self, direction: f64, milliseconds: u32) {
        let inner = &self.0;
        self.pause();
        if let Some(motion) = inner.motion.take() {
            motion.pause();
        }
        let showing = inner.window.is_visible();
        if !showing {
            // Moving an open surface would close and reopen it.
            inner.window.set_monitor(inner.shell.focused_monitor().as_ref());
        }
        let mut old = std::mem::take(&mut *inner.cards.borrow_mut());
        let mut cards: Vec<Rc<Card>> = Vec::new();
        let space = self.space();
        let (mut used, mut full) = (0, false);
        for id in self.wanted() {
            let card = match old.iter().position(|card| card.id == id) {
                Some(index) => old.remove(index),
                None => match self.feed().find(id) {
                    Some(notice) => self.card(&notice),
                    None => continue,
                },
            };
            if !cards.is_empty() && used + card.height() > space {
                old.push(card);
                full = true;
                break;
            }
            used += card.height() + GAP;
            cards.push(card);
        }
        let (mut above, mut below) = (0, 0);
        if !inner.covered.get() && !inner.held.get() {
            let mut queue = inner.queue.borrow_mut();
            queue.fit(cards.len(), full);
            (above, below) = (queue.above(), queue.below());
        }

        let mut y = if above > 0 { edge::DEPTH } else { 0 };
        inner.edges[0].aim(above);
        inner.canvas.move_(&inner.edges[0].root, 0.0, inner.edges[0].top(y.into()));
        for card in &cards {
            if card.now.get().opacity == 0.0 {
                let y = f64::from(y) + SLIDE * direction;
                card.now.set(Place { y, opacity: 0.0, height: card.height().into() });
            }
            card.aim(y.into(), 1.0);
            y += card.height() + GAP;
        }
        let bottom = (y - GAP).max(0);
        inner.edges[1].aim(below);
        inner.canvas.move_(&inner.edges[1].root, 0.0, inner.edges[1].top(bottom.into()));
        for card in old {
            if card.now.get().opacity == 0.0 {
                inner.canvas.remove(&card.root);
                continue;
            }
            card.root.set_sensitive(false);
            card.aim(card.now.get().y - SLIDE * direction, 0.0);
            inner.leaving.borrow_mut().push(card);
        }
        for card in &cards {
            // A dialog keeps the pointer to itself. What is above it goes away by itself.
            card.close.set_opacity(if inner.covered.get() { 0.0 } else { 1.0 });
        }
        let empty = cards.is_empty();
        *inner.cards.borrow_mut() = cards;

        let height = bottom + if below > 0 { edge::DEPTH } else { 0 };
        inner.canvas.set_size_request(inner.width.get(), height.max(inner.height.get()));
        inner.height.set(height);
        if milliseconds == 0 || !showing && empty {
            self.draw(1.0);
            return self.settle();
        }
        inner.window.set_visible(true);
        // The pointer can already be where a card grows.
        if let Some(surface) = inner.window.surface() {
            surface.set_input_region(None);
        }
        self.draw(0.0);
        let this = self.clone();
        let target = adw::CallbackAnimationTarget::new(move |progress| this.draw(progress));
        let motion = adw::TimedAnimation::new(&inner.canvas, 0.0, 1.0, milliseconds, target);
        motion.set_easing(adw::Easing::EaseOutCubic);
        let this = self.clone();
        motion.connect_done(move |_| this.settle());
        motion.play();
        *inner.motion.borrow_mut() = Some(motion);
        self.run();
    }

    /// The height that the cards can take on this monitor.
    fn space(&self) -> i32 {
        let monitor = self.0.window.monitor().or_else(|| self.0.shell.focused_monitor());
        let height = monitor.map_or(i32::MAX, |monitor| monitor.geometry().height());
        height.saturating_sub(self.0.shell.theme.layout.bar_height + 3 * edge::DEPTH)
    }

    fn draw(&self, progress: f64) {
        let inner = &self.0;
        for card in inner.cards.borrow().iter().chain(&*inner.leaving.borrow()) {
            let (from, to) = card.ends.get();
            let place = Place::between(from, to, progress);
            card.now.set(place);
            card.fold.set_height(Some(place.height.round() as i32));
            inner.canvas.move_(&card.root, 0.0, place.y.round());
            card.root.set_opacity(place.opacity);
        }
        for edge in &inner.edges {
            edge.draw(inner.width.get(), progress);
        }
    }

    /// Everything has its place.
    fn settle(&self) {
        let inner = &self.0;
        for card in inner.leaving.take() {
            inner.canvas.remove(&card.root);
        }
        // Text that is on its way out of sight stays until it is.
        inner.cards.borrow().iter().for_each(|card| card.show(card.open.get()));
        inner.canvas.set_size_request(inner.width.get(), inner.height.get());
        let empty = inner.cards.borrow().is_empty();
        inner.window.set_visible(!empty);
        // Let the surface shrink to what remains.
        inner.window.set_default_size(-1, -1);
        if empty {
            inner.hovered.set(false);
        } else {
            let this = self.clone();
            glib::idle_add_local_once(move || this.accept());
        }
        self.run();
    }

    /// Clicks between the cards belong to the windows below.
    fn accept(&self) {
        let inner = &self.0;
        let Some(surface) = inner.window.surface() else { return };
        let region = cairo::Region::create();
        let edges = inner.edges.iter().map(|edge| edge.root.clone().upcast::<gtk::Widget>());
        let cards: Vec<_> = inner.cards.borrow().iter().map(|card| card.root.clone().upcast()).collect();
        for widget in edges.chain(cards).filter(|widget| widget.is_visible()) {
            if let Some(bounds) = widget.compute_bounds(&inner.window) {
                let (x, y) = (bounds.x().round() as i32, bounds.y().round() as i32);
                let size = (bounds.width().round() as i32, bounds.height().round() as i32);
                let _ = region.union_rectangle(&cairo::RectangleInt::new(x, y, size.0, size.1));
            }
        }
        surface.set_input_region(Some(&region));
        // The compositor hears of it with the next frame.
        inner.canvas.queue_draw();
    }

    fn card(&self, notice: &Notice) -> Rc<Card> {
        let shell = &self.0.shell;
        let counts = shell.theme.layout.countdown_steps > 0 && notice.lifetime != Lifetime::UntilDismissed;
        let urgent = notice.urgency == Urgency::Critical;
        let root = gtk::Box::builder().css_classes(["notice"]).build();
        set_class(&root, "urgent", urgent);
        let content = gtk::Box::default();
        root.append(&content);
        let gauge = gtk::ProgressBar::builder()
            .orientation(gtk::Orientation::Vertical)
            .inverted(true)
            .css_classes(["gauge"])
            .visible(counts)
            .build();
        content.append(&gauge);
        let column = gtk::Box::builder().orientation(gtk::Orientation::Vertical).hexpand(true).build();
        content.append(&column);
        let icon = inbox::icon(shell, notice);
        let Headline { root: rows, first, title } = Headline::new(
            icon.as_deref(),
            &inbox::source(shell, notice),
            &inbox::time(notice),
            &one_line(&notice.summary),
        );
        // Nothing moves as the card opens.
        rows.set_valign(gtk::Align::Start);
        rows.add_css_class("face");
        column.append(&rows);
        let mut texts = rows.clone();
        if let Some(picture) = inbox::picture(shell, notice) {
            rows.remove(&title);
            texts = lines();
            texts.set_valign(gtk::Align::Start);
            texts.append(&title);
            let row = gtk::Box::builder().css_classes(["illustrated"]).build();
            row.append(&picture);
            row.append(&texts);
            rows.append(&row);
        }

        let mut parts = [Vec::new(), Vec::new()];
        if notice.origin == Origin::Shell && !notice.body.is_empty() {
            // It can be about an open dialog, which the inbox would close, so it is whole here.
            texts.append(&clipped(&one_line(&notice.body.text()), ERROR));
        } else if !notice.body.is_empty() {
            let brief = clipped("", 1);
            brief.set_markup(&notice.body.line());
            texts.append(&brief);
            let whole = unfolding::marked_up(shell, &notice.body.markup());
            texts.append(&whole);
            parts[0].push(brief.upcast());
            parts[1].push(whole);
        }
        let actions = inbox::actions(shell, notice);
        if !actions.is_empty() {
            let strip = unfolding::actions(None, &actions);
            column.append(&strip);
            parts[1].push(strip.upcast());
        }
        // On the first line, so it is level with the source and the time.
        let close = gtk::Button::builder()
            .icon_name(shell.theme.icon(Icon::Close))
            .css_classes(["flat", "circular", "close"])
            .valign(gtk::Align::Center)
            .focusable(false)
            .tooltip_text(shell.keys.hint("hideNotifications", &tr!("Hide")))
            .build();
        first.append(&close);

        let hide = self.clone();
        let id = notice.id;
        close.connect_clicked(move |_| hide.expire(id));
        let opens = inbox::opens(shell, notice);
        let click = gtk::GestureClick::new();
        let this = self.clone();
        click.connect_released(move |_, _, _, _| {
            if opens {
                this.0.shell.send(Msg::Notice(id, None));
            } else {
                this.expire(id);
            }
        });
        rows.add_controller(click);

        self.0.canvas.put(&root, 0.0, 0.0);
        root.set_opacity(0.0);
        let fold = Fold::of(&root);
        let mut card = Card {
            id,
            root,
            fold,
            gauge,
            close,
            parts,
            heights: [0; 2],
            urgent,
            open: Cell::default(),
            now: Cell::default(),
            ends: Cell::default(),
        };
        card.show(false);
        let width = card.root.measure(gtk::Orientation::Horizontal, -1).1.max(self.0.width.get());
        self.0.width.set(width);
        card.root.set_size_request(width, -1);
        card.heights = [false, true].map(|open| {
            card.show(open);
            card.root.measure(gtk::Orientation::Vertical, width).0
        });
        card.open.set(urgent && card.unfolds());
        card.show(card.open.get());
        Rc::new(card)
    }

    fn pause(&self) {
        if let Some(timer) = self.0.timer.take() {
            timer.remove();
        }
        let Some(started) = self.0.started.take() else { return };
        let items = self.0.items.borrow();
        for card in &*self.0.cards.borrow() {
            if let Some((_, left)) = items.get(&card.id).and_then(|item| item.time.as_ref()) {
                left.set(left.get().saturating_sub(started.elapsed()));
            }
        }
    }

    /// Sleep until the first card runs out, or until a countdown loses a step.
    fn run(&self) {
        self.pause();
        let steps = self.0.shell.theme.layout.countdown_steps;
        let mut next: Option<Duration> = None;
        let mut over = Vec::new();
        for card in &*self.0.cards.borrow() {
            let item = self.0.items.borrow().get(&card.id).cloned();
            let Some((total, left)) = item.as_ref().and_then(|item| item.time.as_ref()) else { continue };
            let left = left.get();
            if left.is_zero() {
                over.push(card.id);
                continue;
            }
            let mut wait = left;
            if steps > 0 {
                let lit = (left.as_secs_f64() / total.as_secs_f64() * f64::from(steps)).ceil();
                card.gauge.set_fraction(lit / f64::from(steps));
                wait = left.saturating_sub(total.mul_f64((lit - 1.0) / f64::from(steps)));
            }
            next = Some(next.map_or(wait, |next| next.min(wait)));
        }
        if self.0.hovered.get() {
            return;
        }
        if !over.is_empty() {
            return over.into_iter().for_each(|id| self.expire(id));
        }
        let Some(wait) = next else { return };
        self.0.started.set(Some(Instant::now()));
        let this = self.clone();
        let wake = glib::timeout_add_local_once(wait.max(Duration::from_millis(16)), move || {
            this.0.timer.take();
            this.run();
        });
        *self.0.timer.borrow_mut() = Some(wake);
    }

    fn expire(&self, id: u32) {
        self.drop_item(id);
        self.feed().expire(id);
    }

    fn drop_item(&self, id: u32) {
        self.pause();
        if self.0.items.borrow_mut().remove(&id).is_some() {
            self.0.queue.borrow_mut().remove(id);
            self.arrange(1.0, MOVE);
        }
    }

    pub fn hide(&self) {
        self.expire_all(|_| true);
    }

    /// Hide what a dialog does not cover. Returns whether there was anything.
    pub fn hide_above(&self) -> bool {
        self.0.covered.get() && self.expire_all(|item| item.above.get())
    }

    fn expire_all(&self, which: fn(&Item) -> bool) -> bool {
        self.pause();
        let ids: Vec<u32> =
            self.0.items.borrow().iter().filter(|(_, item)| which(item)).map(|(id, _)| *id).collect();
        for id in &ids {
            self.0.items.borrow_mut().remove(id);
            self.0.queue.borrow_mut().remove(*id);
        }
        self.arrange(1.0, MOVE);
        ids.iter().for_each(|id| self.feed().expire(*id));
        !ids.is_empty()
    }

    pub fn cover(&self, covered: bool) {
        if self.0.covered.replace(covered) == covered {
            return;
        }
        self.pause();
        self.0.items.borrow().values().for_each(|item| item.above.set(false));
        // One frame. A fade would keep the compositor busy while a dialog opens.
        self.arrange(1.0, 0);
    }
}

/// Text that ends with dots if it has more lines.
fn clipped(text: &str, lines: i32) -> gtk::Label {
    let message = paragraph(text, &["message"]);
    message.set_ellipsize(gtk::pango::EllipsizeMode::End);
    message.set_lines(lines);
    message
}

fn one_line(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}
