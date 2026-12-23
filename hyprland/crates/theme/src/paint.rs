//! Pixel-aligned strokes, plates and ramps as GSK render nodes.

use gtk::{gdk, graphene, gsk, prelude::*};

pub type Point = (f32, f32);

#[derive(Clone)]
pub enum Paint {
    Solid(gdk::RGBA),
    /// A gradient along a line. A repeating one starts over past its end.
    Ramp {
        from: Point,
        to: Point,
        stops: Vec<gsk::ColorStop>,
        repeat: bool,
    },
}

impl From<gdk::RGBA> for Paint {
    fn from(color: gdk::RGBA) -> Self {
        Self::Solid(color)
    }
}

impl Paint {
    pub fn ramp(from: Point, to: Point, stops: &[(f32, gdk::RGBA)], repeat: bool) -> Self {
        let stops = stops.iter().map(|(offset, color)| gsk::ColorStop::new(*offset, *color)).collect();
        Self::Ramp { from, to, stops, repeat }
    }

    /// Fill the current clip.
    fn append(&self, snapshot: &gtk::Snapshot, bounds: &graphene::Rect) {
        let point = |(x, y): Point| graphene::Point::new(x, y);
        match self {
            Self::Solid(color) => snapshot.append_color(color, bounds),
            Self::Ramp { from, to, stops, repeat: false } => {
                snapshot.append_linear_gradient(bounds, &point(*from), &point(*to), stops);
            }
            Self::Ramp { from, to, stops, repeat: true } => {
                snapshot.append_repeating_linear_gradient(bounds, &point(*from), &point(*to), stops);
            }
        }
    }
}

pub fn rect(x: f32, y: f32, w: f32, h: f32) -> graphene::Rect {
    graphene::Rect::new(x, y, w.max(0.0), h.max(0.0))
}

pub fn fill(snapshot: &gtk::Snapshot, paint: &Paint, x: f32, y: f32, w: f32, h: f32) {
    paint.append(snapshot, &rect(x, y, w, h));
}

pub fn path(points: &[Point], close: bool) -> gsk::Path {
    let builder = gsk::PathBuilder::new();
    builder.move_to(points[0].0, points[0].1);
    for (x, y) in &points[1..] {
        builder.line_to(*x, *y);
    }
    if close {
        builder.close();
    }
    builder.to_path()
}

pub fn fill_path(snapshot: &gtk::Snapshot, shape: &gsk::Path, paint: &Paint) {
    let Some(bounds) = shape.bounds() else { return };
    snapshot.push_fill(shape, gsk::FillRule::Winding);
    paint.append(snapshot, &bounds);
    snapshot.pop();
}

pub fn stroke(snapshot: &gtk::Snapshot, shape: &gsk::Path, paint: &Paint, width: f32) {
    let stroke = gsk::Stroke::new(width);
    let Some(bounds) = shape.stroke_bounds(&stroke) else { return };
    snapshot.push_stroke(shape, &stroke);
    paint.append(snapshot, &bounds);
    snapshot.pop();
}

/// Run `draw` with its output clipped to a shape.
pub fn clipped(snapshot: &gtk::Snapshot, shape: &gsk::Path, draw: impl FnOnce()) {
    snapshot.push_fill(shape, gsk::FillRule::Winding);
    draw();
    snapshot.pop();
}
