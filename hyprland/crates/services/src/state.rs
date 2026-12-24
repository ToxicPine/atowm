//! Values that notify their observers.

use std::{
    cell::{Cell, RefCell},
    rc::Rc,
};

/// What is known about a service. Only `Failed` is worth reporting.
#[derive(Clone, Debug, Default, PartialEq)]
pub enum Reading<T> {
    /// No answer yet.
    #[default]
    Unknown,
    /// This machine does not have it.
    Unavailable,
    Failed(String),
    Ready(T),
}

impl<T> Reading<T> {
    pub fn ready(&self) -> Option<&T> {
        match self {
            Self::Ready(value) => Some(value),
            _ => None,
        }
    }

    /// Why there is nothing to show.
    pub fn reason(&self) -> Option<&str> {
        match self {
            Self::Failed(reason) => Some(reason),
            _ => None,
        }
    }

    pub fn map<U>(self, change: impl FnOnce(T) -> U) -> Reading<U> {
        match self {
            Self::Unknown => Reading::Unknown,
            Self::Unavailable => Reading::Unavailable,
            Self::Failed(reason) => Reading::Failed(reason),
            Self::Ready(value) => Reading::Ready(change(value)),
        }
    }
}

type Watcher<T> = Rc<dyn Fn(&T)>;

struct Inner<T> {
    /// Shared, so that telling an observer does not copy a long list.
    value: RefCell<Rc<T>>,
    next: Cell<u64>,
    watchers: RefCell<Vec<(u64, Watcher<T>)>>,
}

/// A shared value on the main thread. Clones refer to the same value.
pub struct State<T>(Rc<Inner<T>>);

impl<T> Clone for State<T> {
    fn clone(&self) -> Self {
        Self(Rc::clone(&self.0))
    }
}

impl<T: Default> Default for State<T> {
    fn default() -> Self {
        Self::new(T::default())
    }
}

impl<T> State<T> {
    pub fn new(value: T) -> Self {
        Self(Rc::new(Inner {
            value: RefCell::new(Rc::new(value)),
            next: Cell::new(0),
            watchers: RefCell::new(Vec::new()),
        }))
    }

    pub fn with<R>(&self, read: impl FnOnce(&T) -> R) -> R {
        read(&self.now())
    }

    /// Observers can set the value again while they look at this one.
    fn now(&self) -> Rc<T> {
        Rc::clone(&self.0.value.borrow())
    }
}

impl<T: Clone + PartialEq + 'static> State<T> {
    pub fn get(&self) -> T {
        T::clone(&self.now())
    }

    /// Notify observers if the value changed.
    pub fn set(&self, value: T) {
        if *self.now() == value {
            return;
        }
        self.0.value.replace(Rc::new(value));
        self.notify();
    }

    pub fn update(&self, change: impl FnOnce(&mut T)) {
        let mut value = self.get();
        change(&mut value);
        self.set(value);
    }

    fn notify(&self) {
        // Observers can subscribe, unsubscribe or set the value again.
        let watchers = self.0.watchers.borrow().clone();
        for (id, watcher) in watchers {
            if self.0.watchers.borrow().iter().any(|(other, _)| *other == id) {
                watcher(&self.now());
            }
        }
    }

    /// Call `watcher` now and after each change, until the subscription is dropped.
    #[must_use = "dropping the subscription stops the updates"]
    pub fn subscribe(&self, watcher: impl Fn(&T) + 'static) -> Subscription {
        watcher(&self.now());
        let id = self.0.next.get();
        self.0.next.set(id + 1);
        self.0.watchers.borrow_mut().push((id, Rc::new(watcher)));
        let inner = Rc::downgrade(&self.0);
        Subscription(Some(Box::new(move || {
            if let Some(inner) = inner.upgrade() {
                inner.watchers.borrow_mut().retain(|(other, _)| *other != id);
            }
        })))
    }
}

/// Changes that a service could not make, for a notification. A reason counts again each time.
#[derive(Clone, Default)]
pub struct Refusals(State<(u32, String)>);

impl Refusals {
    pub(crate) fn report(&self, reason: impl std::fmt::Display) {
        self.0.update(|(count, last)| {
            *count = count.wrapping_add(1);
            *last = reason.to_string();
        });
    }

    pub fn subscribe(&self, watcher: impl Fn(&str) + 'static) -> Subscription {
        let seen = Cell::new(self.0.with(|(count, _)| *count));
        self.0.subscribe(move |(count, reason)| {
            if seen.replace(*count) != *count {
                watcher(reason);
            }
        })
    }
}

/// Ends its observer when dropped.
pub struct Subscription(Option<Box<dyn FnOnce()>>);

impl Drop for Subscription {
    fn drop(&mut self) {
        if let Some(end) = self.0.take() {
            end();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn observers_see_changes_only_while_subscribed() {
        let state = State::new(1);
        let seen = Rc::new(RefCell::new(Vec::new()));
        let log = Rc::clone(&seen);
        let first = state.subscribe(move |value| log.borrow_mut().push(*value));
        state.set(1);
        state.set(2);
        drop(first);
        state.set(3);
        assert_eq!(*seen.borrow(), [1, 2]);
    }

    #[test]
    fn an_observer_can_set_the_value_and_end_another_observer() {
        let state = State::new(0);
        let other: Rc<RefCell<Option<Subscription>>> = Rc::default();
        let (inner, target) = (state.clone(), Rc::clone(&other));
        let _first = state.subscribe(move |value| {
            if *value == 1 {
                target.borrow_mut().take();
                inner.set(2);
            }
        });
        *other.borrow_mut() = Some(state.subscribe(|value| assert_eq!(*value, 0)));
        state.set(1);
        assert_eq!(state.get(), 2);
    }
}
