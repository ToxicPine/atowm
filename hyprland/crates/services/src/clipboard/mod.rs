//! What the user copied. It stays in memory and ends with the session.

mod history;
mod wayland;

pub use history::{Clip, Kind};

use crate::{Reading, State, Work};
use atowm_core::settings::Clipboard as Policy;
use futures_util::StreamExt;
use history::History;
use std::{cell::RefCell, rc::Rc, time::Instant};

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Board {
    /// Newest first.
    pub clips: Vec<Rc<Clip>>,
    pub paused: bool,
}

struct Inner {
    history: RefCell<History>,
    connection: wayland::Connection,
    expiry: RefCell<Option<Work>>,
}

#[derive(Clone, Default)]
pub struct Clipboard {
    /// Unavailable while the history is off.
    pub board: State<Reading<Board>>,
    inner: Option<Rc<Inner>>,
}

impl Clipboard {
    pub fn follow(policy: Policy) -> Self {
        let mut this = Self::default();
        if !policy.enable {
            this.board.set(Reading::Unavailable);
            return this;
        }
        let (connection, mut copies) = match wayland::connect(policy) {
            Ok(connection) => connection,
            Err(error) => {
                this.board.set(Reading::Failed(format!("{error:#}")));
                return this;
            }
        };
        this.inner = Some(Rc::new(Inner {
            history: RefCell::new(History::new(policy)),
            connection,
            expiry: RefCell::default(),
        }));
        this.board.set(Reading::Ready(Board::default()));
        let owner = this.clone();
        glib::spawn_future_local(async move {
            while let Some(clip) = copies.next().await {
                owner.change(|history| history.add(clip));
            }
            // The compositor ended the connection. The thread has logged why.
            owner.board.set(Reading::Failed(String::new()));
        });
        this
    }

    fn change(&self, change: impl FnOnce(&mut History)) {
        let Some(inner) = self.inner.as_ref().filter(|_| self.board.with(|board| board.ready().is_some()))
        else {
            return;
        };
        let (board, next) = {
            let mut history = inner.history.borrow_mut();
            change(&mut history);
            history.prune(Instant::now());
            (Board { clips: history.clips.clone(), paused: history.paused }, history.next_expiry())
        };
        self.board.set(Reading::Ready(board));
        // Wake only when an entry is due.
        *inner.expiry.borrow_mut() = next.map(|at| self.clone().expire(at));
    }

    fn expire(self, at: Instant) -> Work {
        Work::spawn(async move {
            glib::timeout_future(at.saturating_duration_since(Instant::now())).await;
            // The next one takes the place of this one, so let it end first.
            glib::idle_add_local_once(move || self.change(|_| {}));
        })
    }

    /// Copy an entry again.
    pub fn restore(&self, clip: &Rc<Clip>) {
        if let Some(inner) = &self.inner {
            inner.connection.offer(clip.mime, clip.data.clone());
        }
        self.change(|history| history.touch(clip.id));
    }

    pub fn delete(&self, id: u64) {
        self.change(|history| history.clips.retain(|clip| clip.id != id));
    }

    pub fn pause(&self, paused: bool) {
        self.change(|history| history.pause(paused));
    }

    pub fn clear(&self) {
        self.change(History::clear);
    }
}
