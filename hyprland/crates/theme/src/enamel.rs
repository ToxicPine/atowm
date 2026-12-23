//! Prophecy's painted metal: burgundy enamel, steel and glass.
//!
//! The section headers' trim turns into the ribbed edge of the sidebar and back, across widgets.
//! CSS cannot draw that join.

use crate::{
    Band, Painter, Palette,
    paint::{Paint, Point, clipped, fill, fill_path, path, rect, stroke},
};
use anyhow::Result;
use gtk::{gdk, graphene, prelude::*};

/// The ribbed edge of the sidebar.
const RIM: f32 = 8.0;
/// How far a header's trim reaches along the rim.
const JOIN: f32 = 10.0;
/// The steel strip above the first header.
const LIP: f32 = 30.0;
/// Keep the grip's full hit area behind its narrower face.
const GRIP_INSET: f32 = 4.0;
const GRIP_SHOULDER: f32 = 20.0;
const GRIP_HEIGHT: f32 = 74.0;

struct Colors {
    shadow: gdk::RGBA,
    steel: [gdk::RGBA; 5],
    enamel_deep: gdk::RGBA,
    enamel: gdk::RGBA,
    enamel_raised: gdk::RGBA,
    enamel_edge: gdk::RGBA,
    enamel_light: gdk::RGBA,
    glass_deep: gdk::RGBA,
    glass: gdk::RGBA,
    glass_edge: gdk::RGBA,
    glass_light: gdk::RGBA,
    accent: gdk::RGBA,
    accent_muted: gdk::RGBA,
    accent_bright: gdk::RGBA,
    accent_highlight: gdk::RGBA,
    canvas_inset: gdk::RGBA,
    highlight: gdk::RGBA,
    reflection: gdk::RGBA,
}

pub struct Enamel {
    colors: Colors,
    brush: Paint,
    rim: Paint,
    ribs: Paint,
}

fn faded(color: gdk::RGBA, alpha: f32) -> gdk::RGBA {
    gdk::RGBA::new(color.red(), color.green(), color.blue(), alpha)
}

impl Enamel {
    pub fn new(palette: &Palette) -> Result<Self> {
        let get = |role: &str| palette.color(role);
        let colors = Colors {
            shadow: get("shadow")?,
            steel: [
                get("steelLight")?,
                get("steel")?,
                get("steelShade")?,
                get("steelDeep")?,
                get("steelEdge")?,
            ],
            enamel_deep: get("enamelDeep")?,
            enamel: get("enamel")?,
            enamel_raised: get("enamelRaised")?,
            enamel_edge: get("enamelEdge")?,
            enamel_light: get("enamelLight")?,
            glass_deep: get("glassDeep")?,
            glass: get("glass")?,
            glass_edge: get("glassEdge")?,
            glass_light: get("glassLight")?,
            accent: get("accent")?,
            accent_muted: get("accentMuted")?,
            accent_bright: get("accentBright")?,
            accent_highlight: get("accentHighlight")?,
            canvas_inset: get("canvasInset")?,
            highlight: get("primaryHighlight")?,
            reflection: get("reflection")?,
        };
        let (surface, raised) = (get("surface")?, get("surfaceRaised")?);
        let c = &colors;
        Ok(Self {
            brush: Paint::ramp(
                (0.0, 0.0),
                (0.0, 4.0),
                &[(0.0, raised), (0.25, surface), (0.5, surface), (1.0, raised)],
                true,
            ),
            rim: Paint::ramp(
                (0.0, 0.0),
                (3.0, 3.0),
                &[(0.0, c.enamel_deep), (0.28, c.enamel_edge), (0.52, c.enamel_raised), (1.0, c.enamel)],
                true,
            ),
            ribs: Paint::ramp(
                (0.0, 0.0),
                (0.0, 4.0),
                &[(0.0, c.glass_deep), (0.34, c.glass_edge), (0.6, c.glass), (1.0, c.glass_deep)],
                true,
            ),
            colors,
        })
    }

    /// One pixel of shadow along each side of the highlight.
    fn bevel(&self, snapshot: &gtk::Snapshot, light: &Paint, points: &[Point], width: f32) {
        let shape = path(points, false);
        stroke(snapshot, &shape, &self.colors.shadow.into(), width + 2.0);
        stroke(snapshot, &shape, light, width);
    }

    fn plate(&self, snapshot: &gtk::Snapshot, face: &Paint, edge: &Paint, points: &[Point], outline: bool) {
        let shape = path(points, true);
        if outline {
            stroke(snapshot, &shape, &self.colors.shadow.into(), 3.0);
        }
        fill_path(snapshot, &shape, face);
        stroke(snapshot, &shape, edge, 1.0);
    }

    /// Turn a header's trim into the ribbed edge, if both bevels fit between two headers.
    fn join(&self, snapshot: &gtk::Snapshot, x: f32, y: f32, gap: Option<f32>, upper: bool) {
        let c = &self.colors;
        snapshot.save();
        snapshot.translate(&graphene::Point::new(x, y));
        if !upper {
            snapshot.scale(1.0, -1.0);
        }
        let light = if upper {
            Paint::ramp((0.0, 1.0), (0.0, -6.0), &[(0.0, c.enamel_light), (1.0, c.enamel_edge)], false)
        } else {
            c.enamel_edge.into()
        };
        let glass = c.glass_light.into();
        if gap.is_some_and(|gap| gap < 2.0 * JOIN) {
            self.bevel(snapshot, &light, &[(-x, 1.5), (RIM - 2.0, 1.5)], 1.0);
            if upper {
                self.bevel(snapshot, &glass, &[(-x, 4.0), (RIM - 2.0, 4.0)], 2.0);
            }
        } else {
            // Mirror the bevel, but keep the cut parallel to the ribs on both sides.
            let (left, right) = if upper { (-4.0, -JOIN) } else { (-JOIN, -4.0) };
            let cut = path(&[(-x, 0.0), (0.0, 0.0), (0.0, left), (6.0, right), (6.0, 6.0), (-x, 6.0)], true);
            clipped(snapshot, &cut, || {
                fill(snapshot, &c.enamel_deep.into(), 1.0, -JOIN, RIM - 3.0, JOIN);
                self.bevel(snapshot, &light, &[(-x, 1.5), (-1.5, 1.5), (1.5, -1.5), (1.5, -JOIN)], 1.0);
                if upper {
                    let trim = [(-x, 4.0), (-0.5, 4.0), (4.0, -0.5), (4.0, -JOIN)];
                    self.bevel(snapshot, &glass, &trim, 2.0);
                }
            });
        }
        snapshot.restore();
    }

    fn band(&self, snapshot: &gtk::Snapshot, w: f32, band: Band, above: Option<f32>, below: Option<f32>) {
        let c = &self.colors;
        let h = band.height;
        let metal = Paint::ramp(
            (0.0, 0.0),
            (0.0, h),
            &[
                (0.0, c.enamel_deep),
                (0.18, c.enamel),
                (0.44, c.enamel_raised),
                (0.78, c.enamel),
                (1.0, c.enamel_deep),
            ],
            false,
        );
        let turn = w - 17.0;
        let first = above.is_none();
        let outline = if first {
            path(&[(0.0, 0.0), (turn, 0.0), (w - 2.0, 15.0), (w - 2.0, h), (0.0, h)], true)
        } else {
            path(&[(0.0, 0.0), (w - 2.0, 0.0), (w - 2.0, h), (0.0, h)], true)
        };
        fill_path(snapshot, &outline, &metal);
        if band.hover {
            fill_path(snapshot, &outline, &faded(c.highlight, 0.12).into());
        }
        if first {
            // One continuous mitre avoids overlapping stroke caps at the corner.
            let light = Paint::ramp(
                (w - 6.0, 0.0),
                (w - 1.5, 0.0),
                &[(0.0, c.enamel_light), (1.0, c.enamel_edge)],
                false,
            );
            self.bevel(snapshot, &light, &[(0.0, 1.5), (turn, 1.5), (w - 1.5, 17.0), (w - 1.5, h)], 1.0);
            snapshot.push_clip(&rect(0.0, 0.0, w - 2.0, h));
            self.bevel(snapshot, &c.glass_light.into(), &[(0.0, 4.0), (turn - 1.0, 4.0), (w, 22.0)], 2.0);
            snapshot.pop();
        } else {
            self.join(snapshot, w - RIM, 0.0, above, true);
        }
        self.join(snapshot, w - RIM, h, below, false);
        // The upper trim takes 6px and the lower trim 3px. Centre the count between them.
        let (y1, y2) = (9.5, h - 6.5);
        self.plate(
            snapshot,
            &c.canvas_inset.into(),
            &c.enamel_edge.into(),
            &[
                (w - 49.0, y1),
                (w - 20.0, y1),
                (w - 16.5, y1 + 3.5),
                (w - 16.5, y2 - 3.5),
                (w - 20.0, y2),
                (w - 49.0, y2),
                (w - 52.5, y2 - 3.5),
                (w - 52.5, y1 + 3.5),
            ],
            true,
        );
    }

    /// Share vertices between the lit face, the lower bevel and the right facet.
    fn wedge(&self, snapshot: &gtk::Snapshot, hover: bool) {
        let c = &self.colors;
        let (tip, top, bottom) = ((-4.0, 0.0), (3.0, -6.5), (3.0, 6.5));
        let (left, upper, lower) = ((-2.0, 0.0), (1.8, -4.0), (1.8, 4.0));
        self.plate(snapshot, &c.glass_deep.into(), &c.shadow.into(), &[tip, top, bottom], false);
        let face = if hover { c.reflection } else { c.accent_highlight };
        for (color, points) in [
            (c.reflection, vec![tip, top, upper, left]),
            (c.glass_edge, vec![top, bottom, lower, upper]),
            (c.accent_muted, vec![tip, left, lower, bottom]),
            (face, vec![left, upper, lower]),
        ] {
            fill_path(snapshot, &path(&points, true), &color.into());
        }
    }
}

impl Painter for Enamel {
    fn bar(&self, snapshot: &gtk::Snapshot, width: f32, height: f32) {
        let c = &self.colors;
        let [light, steel, shade, deep, edge] = c.steel;
        let metal = Paint::ramp(
            (0.0, 0.0),
            (0.0, height),
            &[(0.0, light), (0.43, steel), (0.57, shade), (1.0, deep)],
            false,
        );
        fill(snapshot, &metal, 0.0, 0.0, width, height);
        fill(snapshot, &edge.into(), 0.0, height - 2.0, width, 1.0);
        fill(snapshot, &c.shadow.into(), 0.0, height - 1.0, width, 1.0);
    }

    fn sidebar(&self, snapshot: &gtk::Snapshot, w: f32, h: f32, bands: &[Band]) {
        let c = &self.colors;
        // Continue the top bar behind the first header's cut corner.
        self.bar(snapshot, w, LIP);
        fill(snapshot, &self.brush, 0.0, LIP, w - RIM, h - LIP);
        snapshot.save();
        snapshot.translate(&graphene::Point::new(w - RIM, 0.0));
        fill(snapshot, &c.shadow.into(), 0.0, LIP, RIM, h - LIP);
        fill(snapshot, &self.rim, 1.0, LIP, RIM - 2.0, h - LIP);
        snapshot.restore();
        fill(snapshot, &c.enamel_edge.into(), w - 2.0, LIP, 1.0, h - LIP);
        for (index, band) in bands.iter().enumerate() {
            let above = index.checked_sub(1).map(|i| band.y - bands[i].y - bands[i].height);
            let below = bands.get(index + 1).map(|next| next.y - band.y - band.height);
            snapshot.save();
            snapshot.translate(&graphene::Point::new(0.0, band.y));
            self.band(snapshot, w, *band, above, below);
            snapshot.restore();
        }
    }

    fn legend(&self, snapshot: &gtk::Snapshot, w: f32, h: f32, notched: bool) {
        let c = &self.colors;
        let edge = Paint::ramp(
            (0.0, 0.0),
            (0.0, h),
            &[(0.0, c.accent_bright), (0.18, c.glass_edge), (0.85, c.glass_edge), (1.0, c.accent)],
            false,
        );
        let (right, corner) = if notched { (w - 2.5, 6.0) } else { (w - 1.5, 7.0) };
        let mut points = vec![(1.5, 7.0), (7.0, 1.5), (w - 7.0, 1.5), (right, corner)];
        if notched {
            // Keep the notch parallel to the grip, even if font metrics change.
            let inset = (h - GRIP_HEIGHT) / 2.0 + GRIP_SHOULDER - 1.0;
            let x = w - 16.5 + GRIP_INSET;
            points.extend([(x, inset), (x, h - inset)]);
        }
        points.extend([(right, h - corner), (w - 7.0, h - 1.5), (7.0, h - 1.5), (1.5, h - 7.0)]);
        self.plate(snapshot, &c.glass.into(), &edge, &points, true);
        let shine = path(&points[..4], false);
        stroke(snapshot, &shine, &c.glass_light.into(), 1.0);
    }

    fn grip(&self, snapshot: &gtk::Snapshot, w: f32, h: f32, hover: bool, collapsed: bool) {
        let c = &self.colors;
        snapshot.save();
        if collapsed {
            snapshot.translate(&graphene::Point::new(w, 0.0));
            snapshot.scale(-1.0, 1.0);
        }
        snapshot.translate(&graphene::Point::new(GRIP_INSET, 0.0));
        let w = w - GRIP_INSET;
        let shoulder = GRIP_SHOULDER + 1.5;
        let edge = if hover { c.highlight } else { c.enamel_light };
        self.plate(
            snapshot,
            &c.enamel_raised.into(),
            &edge.into(),
            &[
                (w, 1.5),
                (w - 5.0, 1.5),
                (1.5, shoulder),
                (1.5, h - shoulder),
                (w - 5.0, h - 1.5),
                (w, h - 1.5),
            ],
            true,
        );
        let inner = shoulder + 1.0;
        let face = path(
            &[(w, 5.0), (w - 4.0, 5.0), (4.0, inner), (4.0, h - inner), (w - 4.0, h - 5.0), (w, h - 5.0)],
            true,
        );
        stroke(snapshot, &face, &c.shadow.into(), 3.0);
        fill_path(snapshot, &face, &self.ribs);
        snapshot.translate(&graphene::Point::new((w + 4.0) / 2.0, h / 2.0));
        self.wedge(snapshot, hover);
        snapshot.restore();
    }
}
