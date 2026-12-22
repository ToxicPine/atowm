use super::*;
#[test]
fn ppm_capture_resizes_and_only_encodes_for_jpeg_consumers() -> Result<()> {
    let dims = Arc::new(RwLock::new((0, 0)));
    let screen = Screen {
        width: 54,
        height: 120,
        ink: false,
    };
    let mut ppm = b"P6\n108 240\n255\n".to_vec();
    ppm.extend([255, 120, 20].repeat(108 * 240));
    let jpeg = prepare_frame_from_ppm(ppm.clone(), screen, Some(dims.clone()))?.jpeg()?;
    assert_eq!(*dims.read().unwrap(), (108, 240));
    assert_eq!(
        image::load_from_memory(&jpeg)?.to_rgb8().dimensions(),
        (54, 120)
    );
    let raw = prepare_frame_from_ppm(ppm.clone(), screen, None)?;
    assert!(matches!(raw, VideoFrame{width:54,height:120, data,..} if data[..3] == [255,120,20]));
    assert!(prepare_frame_from_ppm(vec![], screen, Some(dims)).is_err());
    Ok(())
}

#[test]
fn native_raw_avoids_jpeg_roundtrip_and_stills_use_jpeg() -> Result<()> {
    use crate::frame::RawPixelFormat;

    let dims = Arc::new(RwLock::new((0, 0)));
    let screen = Screen {
        width: 64,
        height: 32,
        ink: true,
    };
    let rgba = RgbaImage::from_pixel(64, 32, image::Rgba([12, 134, 245, 255]));
    let raw = prepare_frame_from_rgba(&rgba, screen, Some(dims.clone()))?;
    assert_eq!(*dims.read().unwrap(), (64, 32));
    assert_eq!(raw.format, RawPixelFormat::Rgb24);
    assert_eq!((raw.width, raw.height), (64, 32));
    assert_eq!(raw.data.as_ref(), [12, 134, 245].repeat(64 * 32));

    let jpeg = raw.jpeg()?;
    assert_eq!(image::guess_format(&jpeg)?, image::ImageFormat::Jpeg);
    let decoded = image::load_from_memory(&jpeg)?.to_rgb8();
    assert_eq!(decoded.dimensions(), (64, 32));
    for (actual, expected) in decoded.get_pixel(0, 0).0.into_iter().zip([12, 134, 245]) {
        assert!(actual.abs_diff(expected) <= 3);
    }
    Ok(())
}
