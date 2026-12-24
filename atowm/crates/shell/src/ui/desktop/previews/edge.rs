//! The ends of up to three more cards, which look out from behind the first or the last one.

use gtk::prelude::*;
use std::cell::Cell;

/// For each sheet, from front to back: how much narrower it is on each side, and how far it reaches.
const SHEETS: [(i32, i32); 3] = [(9, 10), (18, 17), (28, 22)];
/// How far all three reach.
pub const DEPTH: i32 = 22;
/// The part behind the card, so nothing shows between its corners and the sheets.
const TUCK: i32 = 30;

pub struct Edge {
    pub root: gtk::Button,
    above: bool,
    canvas: gtk::Fixed,
    sheets: [gtk::Box; 3],
    /// The number of sheets now, and at both ends of a transition.
    now: Cell<f64>,
    ends: Cell<(f64, f64)>,
}

impl Edge {
    pub fn new(name: &str, above: bool) -> Self {
        let canvas = gtk::Fixed::new();
        let sheets = std::array::from_fn(|index| {
            gtk::Box::builder().css_classes(["sheet", ["first", "second", "third"][index]]).build()
        });
        for sheet in sheets.iter().rev() {
            canvas.put(sheet, 0.0, 0.0);
        }
        let root = gtk::Button::builder()
            .child(&canvas)
            .css_classes(["stack-edge", if above { "above" } else { "below" }])
            .focusable(false)
            .visible(false)
            .build();
        root.update_property(&[gtk::accessible::Property::Label(name)]);
        Self { root, above, canvas, sheets, now: Cell::default(), ends: Cell::default() }
    }

    pub fn aim(&self, count: usize) {
        self.ends.set((self.now.get(), count.min(SHEETS.len()) as f64));
    }

    /// The top of the widget beside this edge of a card.
    pub fn top(&self, card: f64) -> f64 {
        card - f64::from(if self.above { DEPTH } else { TUCK })
    }

    pub fn draw(&self, width: i32, progress: f64) {
        let (from, to) = self.ends.get();
        let count = from + (to - from) * progress;
        self.now.set(count);
        self.root.set_visible(count > 0.0);
        for (index, (sheet, (inset, reach))) in self.sheets.iter().zip(SHEETS).enumerate() {
            let shown = (count - index as f64).clamp(0.0, 1.0);
            let before = if index == 0 { 0 } else { SHEETS[index - 1].1 };
            let reach = before + (f64::from(reach - before) * shown).round() as i32;
            sheet.set_visible(shown > 0.0);
            // Before the first card there is no width.
            sheet.set_size_request((width - 2 * inset).max(0), reach + TUCK);
            let y = if self.above { DEPTH - reach } else { 0 };
            self.canvas.move_(sheet, inset.into(), y.into());
        }
        self.canvas.set_size_request(width, DEPTH + TUCK);
    }
}
