use super::*;

#[test]
fn hyprland_dispatches_only_on_ok() {
    assert!(dispatched("ok"));
    assert!(dispatched("OK"));
    assert!(dispatched("ok\n"));
    assert!(!dispatched(""));
    assert!(!dispatched("Invalid dispatcher"));
    assert!(!dispatched("warning: Bad special workspace"));
    assert!(!dispatched(
        "current config provider doesn't support dispatch"
    ));
    assert!(!dispatched(
        "eval is only supported with the lua config manager"
    ));
}

#[tokio::test]
async fn wayland_devices_refuse_global_ydotool() -> Result<()> {
    for compositor in [Compositor::Sway, Compositor::Niri, Compositor::Umbriel] {
        let (linux, _) = WaylandInput::new(Monitor::default_for(compositor), None);
        let err = linux.ydotool(&["--help"]).await.unwrap_err();
        assert_eq!(
            err.to_string(),
            format!("Global input is disabled for {compositor:?}")
        );
    }

    let (none, _) = WaylandInput::new(Monitor::default_for(Compositor::None), None);
    let err = none.ydotool(&["click", "0x40"]).await.unwrap_err();
    assert!(
        err.to_string().contains("No display server detected"),
        "{err:#}"
    );

    Ok(())
}
