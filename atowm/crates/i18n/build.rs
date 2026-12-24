//! Compile every catalogue in `po` into the binary, so all builds carry the same translations.

use std::{env, fs, io::Write, path::PathBuf, process::Command};

#[expect(clippy::disallowed_methods, reason = "Cargo sets it for the build")]
fn main() -> std::io::Result<()> {
    let po = PathBuf::from("../../po");
    println!("cargo:rerun-if-changed={}", po.display());
    let out = PathBuf::from(env::var_os("OUT_DIR").expect("Cargo sets OUT_DIR"));
    let mut index = fs::File::create(out.join("catalogs.rs"))?;
    writeln!(index, "&[")?;
    let mut paths =
        fs::read_dir(&po)?.map(|entry| entry.map(|entry| entry.path())).collect::<Result<Vec<_>, _>>()?;
    paths.sort();
    for path in paths {
        if path.extension().is_none_or(|kind| kind != "po") {
            continue;
        }
        let locale = path.file_stem().and_then(|name| name.to_str()).expect("a UTF-8 locale");
        let status = Command::new("msgfmt")
            .args(["--check", "-o"])
            .arg(out.join(format!("{locale}.mo")))
            .arg(&path)
            .status()
            .expect("GNU gettext is required to build atowm-shell");
        assert!(status.success(), "invalid translation: {}", path.display());
        writeln!(index, "({locale:?}, include_bytes!(\"{locale}.mo\") as &[u8]),")?;
    }
    writeln!(index, "]")
}
