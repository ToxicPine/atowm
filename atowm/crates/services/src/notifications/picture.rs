//! The picture of a notification, such as the face of whoever wrote.
//!
//! A sender can delete its file, or send a whole screenshot, so only a small copy stays.

use crate::{State, Work};
use anyhow::{Context, Result, ensure};
use gdk_pixbuf::{Colorspace, InterpType, Pixbuf};
use glib::{Bytes, variant::Variant};
use std::path::PathBuf;

/// The longest side, for a screen with twice the usual scale.
pub const SIZE: i32 = 96;
const LARGEST_FILE: u64 = 32 << 20;

/// Where a picture comes from.
#[derive(Clone, Debug)]
pub enum Source {
    Pixels(Pixels),
    /// The content of a file.
    Encoded(Bytes),
    File(PathBuf),
}

/// Rows of red, green, blue and perhaps alpha, with a byte for each.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Pixels {
    pub width: i32,
    pub height: i32,
    pub stride: i32,
    pub alpha: bool,
    pub data: Bytes,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Thumbnail {
    #[default]
    Loading,
    /// There is nothing that can be shown.
    Failed,
    Ready(Pixels),
}

pub struct Picture {
    pub thumbnail: State<Thumbnail>,
    _work: Work,
}

/// A notification that says the same with another picture is another one.
impl PartialEq for Picture {
    fn eq(&self, other: &Self) -> bool {
        std::ptr::eq(self, other)
    }
}

impl std::fmt::Debug for Picture {
    fn fmt(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        out.write_str("Picture")
    }
}

impl Pixels {
    /// From the hint `image-data`.
    pub(super) fn read(hint: &Variant) -> Option<Self> {
        type Header = (i32, i32, i32, bool, i32, i32);
        if hint.type_().as_str() != "(iiibiiay)" {
            return None;
        }
        let (width, height, stride, alpha, bits, channels): Header = (
            hint.child_get(0),
            hint.child_get(1),
            hint.child_get(2),
            hint.child_get(3),
            hint.child_get(4),
            hint.child_get(5),
        );
        let data = hint.child_value(6).data_as_bytes();
        let pixels = Self { width, height, stride, alpha, data };
        (bits == 8 && channels == 3 + i32::from(alpha) && pixels.is_whole()).then_some(pixels)
    }

    fn is_whole(&self) -> bool {
        let [width, height, stride] = [self.width, self.height, self.stride].map(i64::from);
        let row = width * (3 + i64::from(self.alpha));
        width > 0
            && height > 0
            && stride >= row
            && (height - 1).checked_mul(stride).is_some_and(|rows| rows + row <= self.data.len() as i64)
    }

    fn of(picture: &Pixbuf) -> Self {
        Self {
            width: picture.width(),
            height: picture.height(),
            stride: picture.rowstride(),
            alpha: picture.has_alpha(),
            data: picture.read_pixel_bytes(),
        }
    }
}

impl Picture {
    pub fn load(source: Source) -> Self {
        let thumbnail = State::default();
        let result = thumbnail.clone();
        let work = Work::spawn(async move {
            let small = gio::spawn_blocking(move || shrink(source)).await;
            result.set(match small {
                Ok(Ok(pixels)) => Thumbnail::Ready(pixels),
                Ok(Err(error)) => {
                    tracing::info!(%error, "cannot show a notification's picture");
                    Thumbnail::Failed
                }
                Err(_) => Thumbnail::Failed,
            });
        });
        Self { thumbnail, _work: work }
    }
}

fn shrink(source: Source) -> Result<Pixels> {
    let picture = match source {
        Source::Pixels(Pixels { width, height, stride, alpha, data }) => {
            Pixbuf::from_bytes(&data, Colorspace::Rgb, alpha, 8, width, height, stride)
        }
        Source::Encoded(data) => decode(&data)?,
        Source::File(path) => {
            let about = std::fs::metadata(&path)?;
            ensure!(about.is_file() && about.len() <= LARGEST_FILE, "{} is no picture", path.display());
            decode(&Bytes::from_owned(std::fs::read(&path)?))?
        }
    };
    let (width, height) = (picture.width(), picture.height());
    let longest = width.max(height);
    if longest <= SIZE {
        return Ok(Pixels::of(&picture));
    }
    let side = |length: i32| (i64::from(length) * i64::from(SIZE) / i64::from(longest)).max(1) as i32;
    let small = picture.scale_simple(side(width), side(height), InterpType::Bilinear);
    Ok(Pixels::of(&small.context("not enough memory")?))
}

fn decode(data: &Bytes) -> Result<Pixbuf> {
    Ok(Pixbuf::from_stream(&gio::MemoryInputStream::from_bytes(data), gio::Cancellable::NONE)?)
}

#[cfg(test)]
mod tests {
    use super::*;
    use glib::variant::ToVariant;

    fn hint(width: i32, height: i32, stride: i32, alpha: bool, channels: i32, size: usize) -> Variant {
        (width, height, stride, alpha, 8, channels, vec![200u8; size]).to_variant()
    }

    #[test]
    fn only_whole_pictures_are_read_and_large_ones_shrink() {
        // The last row can end without padding.
        let large = Pixels::read(&hint(200, 100, 604, false, 3, 99 * 604 + 600)).unwrap();
        let small = shrink(Source::Pixels(large)).unwrap();
        assert_eq!((small.width, small.height, small.is_whole()), (96, 48, true));
        for wrong in [
            hint(200, 100, 604, false, 3, 99 * 604 + 599),
            hint(200, 100, 599, false, 3, 60400),
            hint(200, 100, 800, true, 3, 80000),
            hint(i32::MAX, i32::MAX, i32::MAX, false, 3, 9),
            hint(-1, 1, 3, false, 3, 9),
            ("no", "picture").to_variant(),
        ] {
            assert_eq!(Pixels::read(&wrong), None);
        }
    }
}
