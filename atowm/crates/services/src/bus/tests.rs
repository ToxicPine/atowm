use super::*;
use crate::{Reading, battery, camera, logind, network, power};
use futures_util::StreamExt;
use std::{
    collections::HashSet,
    fs,
    io::{BufRead, BufReader},
    process::{Child, Command, Stdio},
};
use zbus::{MessageStream, OwnedVariant, message};

const LAMP: &str = "org.example.Lamp";

interface! {
    Lamp: "org.example.Lamp" { on: bool = "On" }
}

/// Anyone can do anything, as on the bus of a session.
const CONFIG: &str = r#"<busconfig>
  <type>session</type>
  <listen>unix:tmpdir=/tmp</listen>
  <policy context="default">
    <allow send_destination="*"/>
    <allow receive_sender="*"/>
    <allow own="*"/>
  </policy>
</busconfig>"#;

/// A bus of its own, which ends with the test.
struct Daemon(Child, &'static str);

impl Daemon {
    fn start() -> Self {
        let config = std::env::temp_dir().join(format!("atowm-bus-{}.conf", std::process::id()));
        fs::write(&config, CONFIG).expect("the folder for temporary files can be written");
        let mut child = Command::new("dbus-daemon")
            .args(["--nofork", "--print-address"])
            .arg(format!("--config-file={}", config.display()))
            .stdout(Stdio::piped())
            .spawn()
            .expect("dbus-daemon starts");
        let mut address = String::new();
        let output = child.stdout.take().expect("it is a pipe");
        BufReader::new(output).read_line(&mut address).expect("it prints its address");
        let _ = fs::remove_file(config);
        Self(child, address.trim().to_owned().leak())
    }
}

impl Drop for Daemon {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

/// A service that can answer anything, as a real one could after an update.
struct Fake {
    connection: Connection,
    values: Rc<RefCell<Dict>>,
}

fn values<const N: usize>(values: [(&str, Variant<'_>); N]) -> Dict {
    let owned = |(name, value): (&str, Variant<'_>)| {
        (name.to_owned(), OwnedVariant::try_from(value).expect("it holds no file"))
    };
    values.into_iter().map(owned).collect()
}

impl Fake {
    async fn start(bus: &Daemon, first: Dict) -> Self {
        let connection = connection::Builder::address(bus.1).build().await.expect("the bus answers");
        let values = Rc::new(RefCell::new(first));
        let (mut calls, answers) = (MessageStream::from(&connection), Rc::clone(&values));
        let replies = connection.clone();
        glib::spawn_future_local(async move {
            while let Some(Ok(call)) = calls.next().await {
                if call.message_type() == message::Type::MethodCall {
                    let answer = answers
                        .borrow()
                        .iter()
                        .map(|(name, value)| (name.clone(), value.try_clone().expect("it holds no file")))
                        .collect::<Dict>();
                    replies.reply(&call.header(), &answer).await.expect("the bus takes the answer");
                }
            }
        });
        connection.request_name(LAMP).await.expect("the name is free");
        Self { connection, values }
    }

    /// Tell that some values changed, and leave out the new value of others.
    async fn change(&self, changed: Dict, unsaid: &[&str]) {
        let body = (LAMP, changed, unsaid);
        let (path, interface) = ("/lamp", "org.freedesktop.DBus.Properties");
        let sent = self.connection.emit_signal(None::<&str>, path, interface, "PropertiesChanged", &body);
        sent.await.expect("the bus takes the signal");
    }
}

#[test]
fn a_reading_follows_the_service_and_never_guesses() {
    let context = glib::MainContext::new();
    let test = async {
        let bus = Daemon::start();
        let service = Service { bus: Bus::At(bus.1), name: LAMP, start: false };
        let (sender, mut readings) = futures_channel::mpsc::unbounded();
        let read = async |lamp: &Reader| Ok(lamp.get::<Lamp>("/lamp").await?.on);
        follow(service, read, move |reading: Reading<bool>| {
            let _ = sender.unbounded_send(reading);
        });
        let mut next = async || {
            let reading = glib::future_with_timeout(PATIENCE, readings.next()).await;
            reading.expect("a reading arrives").expect("following never ends")
        };
        assert_eq!(next().await, Reading::Unavailable);

        let lamp = Fake::start(&bus, values([("On", true.into())])).await;
        assert_eq!(next().await, Reading::Ready(true));
        lamp.change(values([("On", false.into())]), &[]).await;
        assert_eq!(next().await, Reading::Ready(false));
        // The new value is not in the signal, so it has to be asked for.
        lamp.change(Dict::new(), &["On"]).await;
        assert_eq!(next().await, Reading::Ready(true));

        // Neither another type nor a missing property reads as off.
        lamp.change(values([("On", "yes".into())]), &[]).await;
        let Reading::Failed(reason) = next().await else { panic!("it has the wrong type") };
        assert_eq!(reason, "org.example.Lamp.On has the type s, not b");
        lamp.values.borrow_mut().clear();
        lamp.change(Dict::new(), &["On"]).await;
        let Reading::Failed(reason) = next().await else { panic!("it is missing") };
        assert_eq!(reason, "org.example.Lamp has no On");
        // A service can have its name before its values, and then says nothing once it is ready.
        lamp.values.borrow_mut().extend(values([("On", true.into())]));
        let ready = loop {
            let reading = next().await;
            if !matches!(reading, Reading::Failed(_)) {
                break reading;
            }
        };
        assert_eq!(ready, Reading::Ready(true));

        lamp.connection.release_name(LAMP).await.expect("the bus answers");
        assert_eq!(next().await, Reading::Unavailable);
        drop(bus);
        assert!(matches!(next().await, Reading::Failed(_)));
    };
    context.with_thread_default(|| context.block_on(test)).expect("the context is free");
}

/// Compare every declaration with the interface files in `ATOWM_DBUS_INTERFACES`.
#[test]
#[ignore = "needs the interface files of the services"]
fn declarations_match_what_the_services_publish() {
    #[expect(clippy::disallowed_methods, reason = "the check sets it")]
    let folder = std::env::var("ATOWM_DBUS_INTERFACES").expect("ATOWM_DBUS_INTERFACES names a folder");
    let mut interfaces = HashMap::new();
    for file in fs::read_dir(folder).expect("the folder is there") {
        let path = file.expect("the folder can be read").path();
        let node = zbus_xml::Node::from_reader(fs::File::open(&path).expect("the file can be read"));
        let node = node.unwrap_or_else(|error| panic!("{}: {error}", path.display()));
        // Some files put their interfaces in a node of their own.
        for interface in node.nodes().iter().chain([&node]).flat_map(zbus_xml::Node::interfaces) {
            interfaces.insert(interface.name().to_string(), interface.to_owned());
        }
    }
    // BlueZ has no such files.
    let services = [battery::USES, camera::USES, logind::USES, power::USES];
    let mut wrong = HashSet::new();
    for one in services.into_iter().chain(network::USES).flatten().copied().flatten() {
        let name = match one {
            Use::Property(name, ..) | Use::Setting(name, ..) | Use::Method(name, ..) => *name,
        };
        match interfaces.get(name) {
            Some(interface) if matches(interface, one) => {}
            Some(_) => drop(wrong.insert(format!("{one:?}"))),
            None => drop(wrong.insert(format!("no file describes {name}"))),
        }
    }
    assert!(wrong.is_empty(), "{wrong:#?}");
}

fn matches(interface: &zbus_xml::Interface<'_>, one: &Use) -> bool {
    use zbus_xml::ArgDirection::Out;
    match one {
        Use::Property(_, name, kind) => interface.properties().any(|property| {
            let silent = property.annotations().iter().any(|note| {
                note.name() == "org.freedesktop.DBus.Property.EmitsChangedSignal" && note.value() == "false"
            });
            property.name() == *name && property.ty() == *kind && property.access().read() && !silent
        }),
        Use::Setting(_, name, kind) => interface
            .properties()
            .any(|property| property.name() == *name && property.ty() == *kind && property.access().write()),
        Use::Method(_, name, takes, gives) => interface.methods().any(|method| {
            let types = |out: bool| {
                let some = method.args().iter().filter(|arg| (arg.direction() == Some(Out)) == out);
                some.map(|arg| arg.ty().to_string()).collect::<String>()
            };
            let plain = |kind: &zbus::Signature| kind.to_string_no_parens();
            method.name() == *name && types(false) == plain(takes) && types(true) == plain(gives)
        }),
    }
}
