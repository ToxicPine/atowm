//! Portal sessions use a permission-scoped PipeWire stream. Compositors with
//! the wlroots screencopy protocol can capture a pinned output through grim.
use super::monitor::Monitor;
use crate::{
    backend::capture::{image_from_ppm, prepare_frame_from_ppm, resized},
    frame::VideoFrame,
    process::{command, media_output},
};
use anyhow::{Result, ensure};
use image::RgbImage;
use std::time::Duration;

const LIMIT: Duration = Duration::from_millis(1500);

/// A picture of one output or window, in this size or within two pixels of it.
pub(super) async fn grim(target: &[&str], scale: f64, size: (u32, u32)) -> Result<RgbImage> {
    let mut cmd = command("grim");
    cmd.args(target)
        .args(["-t", "ppm", "-s", &scale.to_string(), "-"]);
    let bytes = media_output(&mut cmd, LIMIT).await?;
    tokio::task::spawn_blocking(move || {
        let image = image_from_ppm(bytes)?;
        let (width, height) = image.dimensions();
        // grim rounds in its own way. A pixel more or less isn't worth another scaling.
        let close = width.abs_diff(size.0) <= 2 && height.abs_diff(size.1) <= 2;
        Ok(if close { image } else { resized(image, size) })
    })
    .await?
}

/// Copy an image to a place in another one. What falls outside is left out.
pub(super) fn paste(canvas: &mut RgbImage, image: &RgbImage, (x, y): (i64, i64)) {
    // The part of a length that both have: where it starts in each, and how long it is.
    let common = |at: i64, length: u32, room: u32| {
        let start = at.clamp(0, room.into());
        let end = (at + i64::from(length)).clamp(start, room.into());
        (
            start as usize,
            (start - at) as usize,
            (end - start) as usize,
        )
    };
    let (left, from_left, width) = common(x, image.width(), canvas.width());
    let (top, from_top, height) = common(y, image.height(), canvas.height());
    if width == 0 || height == 0 {
        return;
    }
    let (stride, from_stride) = (canvas.width() as usize * 3, image.width() as usize * 3);
    let rows = canvas.chunks_exact_mut(stride).skip(top);
    let from_rows = image.chunks_exact(from_stride).skip(from_top);
    for (row, from) in rows.zip(from_rows).take(height) {
        row[left * 3..][..width * 3].copy_from_slice(&from[from_left * 3..][..width * 3]);
    }
}

impl Monitor {
    pub(in crate::backend) async fn frame(&self) -> Result<VideoFrame> {
        if let Some(portal) = &self.portal {
            return portal.frame(self.screen, self.dimensions.clone()).await;
        }
        if let Some(overview) = &self.overview {
            return overview.frame().await;
        }
        ensure!(
            !self.compositor.uses_portal(),
            "XDG Desktop Portal PipeWire capture session not initialized"
        );
        ensure!(
            self.compositor.is_wayland(),
            "Wayland display required for capture"
        );
        ensure!(
            crate::environment::get().display.wayland.is_some(),
            "Wayland display required for Linux capture"
        );
        let mut cmd = command("grim");
        // JPEG support in grim is optional. PPM also keeps native video lossless
        // until it reaches the H.264 encoder.
        cmd.args(["-c", "-t", "ppm"]);
        let scale = || self.screen.height as f64 / self.dimensions.read().unwrap().1 as f64;
        if let Some(output) = &self.output {
            cmd.arg("-o").arg(output).arg("-s").arg(scale().to_string());
        } else if let Some((x, y, w, h)) = self.logical_rect.filter(|_| !self.outputs.is_empty()) {
            cmd.arg("-g")
                .arg(format!("{x},{y} {w}x{h}"))
                .arg("-s")
                .arg(scale().to_string());
        }
        let bytes = media_output(cmd.arg("-"), LIMIT).await?;
        let screen = self.screen;
        let dimensions =
            (self.output.is_none() && self.outputs.is_empty()).then(|| self.dimensions.clone());
        let frame =
            tokio::task::spawn_blocking(move || prepare_frame_from_ppm(bytes, screen, dimensions))
                .await??;
        Ok(frame)
    }
}
