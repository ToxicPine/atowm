use super::*;

#[test]
fn editing_a_profile_preserves_explicit_overrides_and_omissions() -> Result<()> {
    let dir = tempfile::tempdir()?;
    let file = dir.path().join("settings.toml");
    let source = r#"
        command_corner = "top-left"
        command_shortcut = "ctrl-alt-k"
        bar_theme = "dark"
        mic = false
        mic_device = "alsa_input.usb-Blue_Yeti-00.mono-fallback"
        system_audio = true
        overlay = false
        ink_text_scale = 125
        typewriter = false
        portal_input = "dbus"
        monitors = "all"
        auto_connect = true
        play_audio = true
        speaker_device = "alsa_output.pci-0000_00_1f.3.analog-stereo"
        model = ""
        reasoning_effort = "medium"
        context = "Be brief."
        [wake_word]
        enabled = true
        start_phrases = ["hey waterfall", "ok waterfall"]
        stop_phrases = ["stop waterfall"]
        threshold = 0.35
        chimes = false
    "#;
    std::fs::write(&file, source)?;
    let mut profile = ConfigFile::load_from_path(&file)?;
    profile.fps = Some(15.0);
    profile.save_to_path(&file)?;
    let mut expected: toml::Table = toml::from_str(source)?;
    expected.insert("fps".into(), toml::Value::Float(15.0));
    let saved = std::fs::read_to_string(&file)?;
    assert_eq!(toml::from_str::<toml::Table>(&saved)?, expected);
    profile.fps = Some(0.0);
    assert!(profile.save_to_path(&file).is_err());
    assert_eq!(std::fs::read_to_string(file)?, saved);
    Ok(())
}

#[test]
fn malformed_tables_report_the_offending_field_and_source_location() {
    for (text, key) in [
        ("[wake_word]\nchime = true", "chime"),
        ("[wake_word]\nthreshold = 'quiet'", "threshold"),
    ] {
        let err = ConfigFile::parse_str(text, Path::new("config.toml")).unwrap_err();
        let parse = err.downcast_ref::<toml::de::Error>().unwrap();
        assert!(parse.span().is_some(), "{parse}");
        assert!(parse.to_string().contains(key), "{parse}");
    }
}

#[test]
fn semantic_errors_identify_a_static_key_without_including_profile_text() {
    for (source, key) in [
        ("fps = nan", "fps"),
        ("timeout = inf", "timeout"),
        ("timeout = -5", "timeout"),
        (r#"mic_device = "bad\nname""#, "mic_device"),
        ("ink_text_scale = 49", "ink_text_scale"),
        ("ink_text_scale = 201", "ink_text_scale"),
        ("wake_word.threshold = 0.95000000001", "wake_word.threshold"),
        (r#"speaker_device = "bad\nname""#, "speaker_device"),
    ] {
        let source = format!("context = 'private instructions'\n{source}");
        let error = ConfigFile::parse_str(&source, Path::new("config.toml")).unwrap_err();
        assert_eq!(
            error.downcast_ref::<InvalidField>().map(|f| f.0),
            Some(key),
            "{error:#}"
        );
        assert!(!format!("{error:#}").contains("private instructions"));
    }
}

#[test]
fn model_accepts_only_bounded_ids_or_an_empty_override() {
    for (id, valid) in [
        ("", true),
        ("a.b_c-d:1", true),
        ("-bad", false),
        ("a b", false),
        ("a/b", false),
        (&"a".repeat(256), true),
        (&"a".repeat(257), false),
    ] {
        let cfg = ConfigFile {
            model: Some(id.into()),
            ..Default::default()
        };
        assert_eq!(cfg.validate().is_ok(), valid);
    }
}
