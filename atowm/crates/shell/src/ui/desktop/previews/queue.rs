//! Which notifications have a card. They keep the order they came in, and wait for their turn.

#[derive(Debug, Default)]
pub struct Queue {
    ids: Vec<u32>,
    offset: usize,
    room: usize,
}

impl Queue {
    pub fn with_room(room: usize) -> Self {
        Self { room, ..Self::default() }
    }

    pub fn push(&mut self, id: u32) {
        if !self.ids.contains(&id) {
            self.ids.push(id);
        }
    }

    /// Put an urgent one ahead of those that wait, after the `shown` ones that have a card now.
    pub fn push_ahead(&mut self, id: u32, shown: usize) {
        if !self.ids.contains(&id) {
            self.ids.insert((self.offset + shown).min(self.ids.len()), id);
        }
    }

    pub fn remove(&mut self, id: u32) {
        if let Some(index) = self.ids.iter().position(|other| *other == id) {
            self.ids.remove(index);
            // The cards on screen stay where they are.
            if index < self.offset {
                self.offset -= 1;
            }
            self.scroll(0);
        }
    }

    /// Returns whether there was anything to scroll to.
    pub fn scroll(&mut self, step: isize) -> bool {
        let before = self.offset;
        let last = self.ids.len().saturating_sub(self.room);
        self.offset = before.saturating_add_signed(step).min(last);
        self.offset != before
    }

    pub fn show(&mut self, id: u32) {
        if let Some(index) = self.ids.iter().position(|other| *other == id)
            && !self.visible().contains(&id)
        {
            self.offset = index;
            self.scroll(0);
        }
    }

    /// The first ones to have a card, if this many fit.
    pub fn next(&self, limit: usize) -> &[u32] {
        &self.ids[self.offset..self.ids.len().min(self.offset + limit)]
    }

    /// So many did fit. `full` means that the monitor had no room for another.
    pub fn fit(&mut self, count: usize, full: bool) {
        self.room = if full { count } else { self.room.max(count) };
        self.scroll(0);
    }

    pub fn ids(&self) -> &[u32] {
        &self.ids
    }

    pub fn visible(&self) -> &[u32] {
        self.next(self.room)
    }

    pub fn above(&self) -> usize {
        self.offset
    }

    pub fn below(&self) -> usize {
        self.ids.len() - self.offset - self.visible().len()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn later_notifications_wait_and_earlier_ones_stay_in_reach() {
        let mut queue = Queue::with_room(2);
        (1..=5).for_each(|id| queue.push(id));
        assert_eq!((queue.visible(), queue.above(), queue.below()), (&[1, 2][..], 0, 3));
        queue.remove(1);
        assert_eq!((queue.visible(), queue.below()), (&[2, 3][..], 2));
        queue.push_ahead(9, 2);
        assert_eq!(queue.ids(), [2, 3, 9, 4, 5]);
        queue.remove(9);
        assert!(queue.scroll(9) && !queue.scroll(1));
        assert_eq!((queue.visible(), queue.above(), queue.below()), (&[4, 5][..], 2, 0));
        // What goes away out of sight moves nothing.
        queue.remove(2);
        assert_eq!((queue.visible(), queue.above()), (&[4, 5][..], 1));
        queue.show(3);
        assert_eq!(queue.visible(), [3, 4]);
        // A small monitor can still reach the last one.
        queue.fit(1, true);
        assert!(queue.scroll(2));
        queue.fit(1, false);
        assert_eq!((queue.visible(), queue.above()), (&[5][..], 2));
    }
}
