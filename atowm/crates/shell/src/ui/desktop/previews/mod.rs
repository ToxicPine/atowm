//! New notifications, in the corner of the focused monitor.
//!
//! A few have a card. The rest wait, and the ends of their cards show how many there are. Time only
//! passes for the notifications on screen, and stands still under the pointer or behind a dialog.
//!
//! ```text
//! .preview-stack   the canvas, which places its children itself
//!   .stack-edge    .above and .below, with up to three .sheet
//!   .notice        a card
//! ```

mod edge;
mod queue;

use self::{edge::Edge, queue::Queue};
use crate::{
    app::Msg,
    shell::Shell,
    ui::{
        dialogs::inbox,
        kit::{Headline, filler, paragraph, set_class, surface},
    },
};
use adw::prelude::*;
use atowm_i18n::tr;
use atowm_services::notifications::{Change, Lifetime, Notice, Notifications, Origin, Urgency};
use atowm_theme::Icon;
use gtk::{cairo, gdk, glib};
use gtk4_layer_shell::{Edge as Side, Layer, LayerShell};
use std::{
    cell::{Cell, RefCell},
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

/// A notification that has not run out, whether or not it has a card.
struct Item {
    /// Total and remaining time. None waits for the user.
    time: Option<(Duration, Cell<Duration>)>,
    /// Stays above the dialog, which it can be about.
    above: Cell<bool>,
}

struct Card {
    id: u32,
    root: gtk::Box,
    gauge: gtk::ProgressBar,
    close: gtk::Button,
    height: i32,
    /// Its place and opacity now, and at both ends of a transition.
    now: Cell<(f64, f64)>,
    ends: Cell<((f64, f64), (f64, f64))>,
}

impl Card {
    fn aim(&self, y: f64, opacity: f64) {
        self.ends.set((self.now.get(), (y, opacity)));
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
    /// A dialog covers the previews that came before it.
    covered: Cell<bool>,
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
            covered: Cell::default(),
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
                    Change::Removed(id) => previews.drop_item(id),
                }
            }
        });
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
        let (enter, leave) = (self.clone(), self.clone());
        pointer.connect_enter(move |_, _, _| {
            enter.pause();
            enter.0.hovered.set(true);
        });
        pointer.connect_leave(move |_| {
            leave.0.hovered.set(false);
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
        if self.feed().quiet.get() && notice.urgency != Urgency::Critical && !own {
            return self.feed().expire(id);
        }
        self.pause();
        let default = Duration::from_secs(self.0.shell.settings.notifications.timeout.into());
        let time = match notice.lifetime {
            Lifetime::Default => Some(default),
            Lifetime::Milliseconds(time) => Some(Duration::from_millis(time.max(1000).into())),
            Lifetime::UntilDismissed => None,
        };
        let item = Item {
            time: time.map(|time| (time, Cell::new(time))),
            above: Cell::new(self.0.covered.get() && own),
        };
        self.0.items.borrow_mut().insert(id, Rc::new(item));
        {
            let mut queue = self.0.queue.borrow_mut();
            queue.push(id);
            if own {
                queue.show(id);
            }
        }
        // A new version takes the place of the old one.
        let old = self.0.cards.borrow().iter().position(|card| card.id == id);
        if let Some(index) = old {
            let card = self.card(&notice);
            let old = std::mem::replace(&mut self.0.cards.borrow_mut()[index], Rc::clone(&card));
            card.now.set(old.now.get());
            self.0.canvas.remove(&old.root);
        }
        self.arrange(1.0, MOVE);
    }

    fn scroll(&self, step: isize) {
        self.pause();
        if !self.0.covered.get() && self.0.queue.borrow_mut().scroll(step) {
            self.arrange(step.signum() as f64, MOVE);
        } else {
            self.run();
        }
    }

    /// What has a card now. A dialog leaves only what it caused.
    fn wanted(&self) -> Vec<u32> {
        let queue = self.0.queue.borrow();
        if self.0.covered.get() {
            let items = self.0.items.borrow();
            queue.ids().iter().filter(|id| items.get(id).is_some_and(|it| it.above.get())).copied().collect()
        } else {
            queue.next(self.0.shell.settings.notifications.visible).to_vec()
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
            if !cards.is_empty() && used + card.height > space {
                old.push(card);
                full = true;
                break;
            }
            used += card.height + GAP;
            cards.push(card);
        }
        let (mut above, mut below) = (0, 0);
        if !inner.covered.get() {
            let mut queue = inner.queue.borrow_mut();
            queue.fit(cards.len(), full);
            (above, below) = (queue.above(), queue.below());
        }

        let mut y = if above > 0 { edge::DEPTH } else { 0 };
        inner.edges[0].aim(above);
        inner.canvas.move_(&inner.edges[0].root, 0.0, inner.edges[0].top(y.into()));
        for card in &cards {
            if card.now.get().1 == 0.0 {
                card.now.set((f64::from(y) + SLIDE * direction, 0.0));
            }
            card.aim(y.into(), 1.0);
            y += card.height + GAP;
        }
        let bottom = (y - GAP).max(0);
        inner.edges[1].aim(below);
        inner.canvas.move_(&inner.edges[1].root, 0.0, inner.edges[1].top(bottom.into()));
        for card in old {
            if card.now.get().1 == 0.0 {
                inner.canvas.remove(&card.root);
                continue;
            }
            card.root.set_sensitive(false);
            card.aim(card.now.get().0 - SLIDE * direction, 0.0);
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
            let ((from, fade), (to, opacity)) = card.ends.get();
            let y = from + (to - from) * progress;
            let opacity = fade + (opacity - fade) * progress;
            card.now.set((y, opacity));
            inner.canvas.move_(&card.root, 0.0, y.round());
            card.root.set_opacity(opacity);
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
    }

    fn card(&self, notice: &Notice) -> Rc<Card> {
        let shell = &self.0.shell;
        let counts = shell.theme.layout.countdown_steps > 0 && notice.lifetime != Lifetime::UntilDismissed;
        let body = gtk::Box::builder().css_classes(["notice"]).build();
        set_class(&body, "urgent", notice.urgency == Urgency::Critical);
        let gauge = gtk::ProgressBar::builder()
            .orientation(gtk::Orientation::Vertical)
            .inverted(true)
            .css_classes(["gauge"])
            .visible(counts)
            .build();
        body.append(&gauge);
        let icon = inbox::icon(shell, notice);
        let Headline { root: lines, first, .. } = Headline::new(
            icon.as_deref(),
            &inbox::source(notice),
            &inbox::time(notice),
            &one_line(&notice.summary),
        );
        if !notice.body.is_empty() {
            let text = one_line(&notice.body);
            // The inbox has the whole message. An error can be about an open dialog, which the inbox
            // would close, so it is whole here.
            let message = if notice.origin == Origin::Shell {
                let message = paragraph(&text, &["message"]);
                message.set_ellipsize(gtk::pango::EllipsizeMode::End);
                message.set_lines(ERROR);
                message
            } else {
                filler(&text, &["message"])
            };
            lines.append(&message);
        }
        body.append(&lines);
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
        let opens = notice.opens();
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
        self.0.canvas.put(&body, 0.0, 0.0);
        body.set_opacity(0.0);
        let width = body.measure(gtk::Orientation::Horizontal, -1).1.max(self.0.width.get());
        self.0.width.set(width);
        body.set_size_request(width, -1);
        let height = body.measure(gtk::Orientation::Vertical, width).0;
        let card = Card { id, root: body, gauge, close, height, now: Cell::default(), ends: Cell::default() };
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

fn one_line(text: &str) -> String {
    text.split_whitespace().collect::<Vec<_>>().join(" ")
}
