//! Following a service for as long as the shell runs.

use super::{Dict, Error, Interface, Method, Result, Service, ask, within};
use crate::Reading;
use futures_util::Stream;
use std::{
    cell::{Cell, RefCell},
    collections::{BTreeMap, HashMap},
    fmt::Display,
    future::poll_fn,
    pin::{Pin, pin},
    task::{Context, Poll},
    time::Duration,
};
use zbus::{
    Connection, DynamicType, MatchRule, Message, MessageStream, OwnedObjectPath, message, proxy::MethodFlags,
    wire::DynamicDeserialize,
};

const PROPERTIES: &str = "org.freedesktop.DBus.Properties";
const OBJECTS: &str = "org.freedesktop.DBus.ObjectManager";
/// The wait after a failure. It doubles each time, up to the longest.
const RETRY: Duration = Duration::from_millis(if cfg!(test) { 100 } else { 5000 });
const LONGEST: Duration = Duration::from_secs(300);
/// An object can go away between a change and the read. The next change then follows at once.
const SETTLE: Duration = Duration::from_millis(300);

/// Interfaces with their properties, for each object path.
type Objects = BTreeMap<String, BTreeMap<String, Dict>>;

#[derive(Clone, Copy, PartialEq, Eq)]
enum Scope {
    /// One interface of one object.
    Object(&'static str),
    /// Every object at a path and below it.
    Tree,
}

/// What was read once, kept up to date by its signals.
struct Watched {
    path: String,
    scope: Scope,
    changes: Vec<MessageStream>,
    /// Nothing until the first answer, and after a change that did not say its value.
    objects: Option<Objects>,
    /// What arrived in the meantime.
    waiting: Vec<Message>,
    /// Whether the latest reading needed it.
    used: bool,
}

/// Reads a running service. Whatever it reads is followed until a later reading does without it.
pub struct Reader {
    service: Service,
    connection: Connection,
    watched: RefCell<Vec<Watched>>,
    first: Cell<bool>,
}

impl Reader {
    /// The properties of one object.
    pub async fn get<I: Interface>(&self, path: &str) -> Result<I> {
        let scope = Scope::Object(I::NAME);
        self.watch(path, scope).await?;
        self.with(path, scope, |objects| {
            let values = objects.get(path).and_then(|object| object.get(I::NAME));
            I::read(values.ok_or_else(|| Error::failed(format!("{path} has no {}", I::NAME)))?)
        })
    }

    /// The objects at a path and below it that have an interface, in the order of their paths.
    pub async fn all<I: Interface>(&self, root: &str) -> Result<BTreeMap<String, I>> {
        self.watch(root, Scope::Tree).await?;
        self.with(root, Scope::Tree, |objects| {
            let found = objects.iter().filter_map(|(path, object)| Some((path, object.get(I::NAME)?)));
            found.map(|(path, values)| Ok((path.clone(), I::read(values)?))).collect()
        })
    }

    pub async fn call<A, R>(&self, path: &str, method: Method<A, R>, arguments: &A) -> Result<R>
    where
        A: serde::Serialize + DynamicType,
        R: for<'d> DynamicDeserialize<'d>,
    {
        let answer = ask(&self.connection, self.service.name, path, method, arguments, MethodFlags::empty());
        match glib::future_with_timeout(super::PATIENCE, answer).await {
            Ok(answer) => answer,
            Err(_) => Err(Error::failed(format!("{} did not answer in time", self.service.name))),
        }
    }

    /// Whether the service has started, or the connection to it, since the last reading.
    pub fn is_first(&self) -> bool {
        self.first.get()
    }

    fn with<T>(&self, path: &str, scope: Scope, read: impl FnOnce(&Objects) -> Result<T>) -> Result<T> {
        let watched = self.watched.borrow();
        let entry = watched.iter().find(|entry| entry.scope == scope && entry.path == path);
        read(entry.and_then(|entry| entry.objects.as_ref()).ok_or(Error::Absent)?)
    }

    /// Make sure that the values are here. Following them first means that no change is missed.
    async fn watch(&self, path: &str, scope: Scope) -> Result<()> {
        let known = |entry: &&mut Watched| entry.scope == scope && entry.path == path;
        let have = self.watched.borrow_mut().iter_mut().find(known).map(|entry| {
            entry.used = true;
            entry.objects.is_some()
        });
        if have == Some(true) {
            return Ok(());
        }
        if have.is_none() {
            let changes = self.subscribe(path, scope).await?;
            let entry =
                Watched { path: path.into(), scope, changes, objects: None, waiting: Vec::new(), used: true };
            self.watched.borrow_mut().push(entry);
        }
        // A change without its value can arrive in the middle, and needs another round.
        while !self.fetch(path, scope).await? {}
        Ok(())
    }

    /// Returns whether the values are complete.
    async fn fetch(&self, path: &str, scope: Scope) -> Result<bool> {
        let objects = match scope {
            Scope::Object(interface) => {
                const GET: Method<(&str,), Dict> = Method::new(PROPERTIES, "GetAll");
                let values = self.call(path, GET, &(interface,)).await?;
                Objects::from([(path.into(), BTreeMap::from([(interface.into(), values)]))])
            }
            Scope::Tree => {
                const GET: Method<(), HashMap<OwnedObjectPath, BTreeMap<String, Dict>>> =
                    Method::new(OBJECTS, "GetManagedObjects");
                let objects = self.call(path, GET, &()).await?;
                objects.into_iter().map(|(path, object)| (path.to_string(), object)).collect()
            }
        };
        let mut watched = self.watched.borrow_mut();
        let known = watched.iter_mut().find(|entry| entry.scope == scope && entry.path == path);
        let entry = known.ok_or_else(|| Error::failed("Nothing follows this object"))?;
        entry.objects = Some(objects);
        for change in std::mem::take(&mut entry.waiting) {
            entry.apply(change)?;
        }
        Ok(entry.objects.is_some())
    }

    async fn subscribe(&self, path: &str, scope: Scope) -> Result<Vec<MessageStream>> {
        let signal = |interface: &'static str| {
            MatchRule::builder()
                .msg_type(message::Type::Signal)
                .sender(self.service.name)
                .interface(interface)
        };
        let changed = signal(PROPERTIES).member("PropertiesChanged");
        let rules = match scope {
            Scope::Object(interface) => vec![changed.path(path).arg(0, interface)],
            // Every path is below the root, and the bus has no pattern for that.
            Scope::Tree if path == "/" => vec![changed, signal(OBJECTS)],
            Scope::Tree => vec![changed.path_namespace(path), signal(OBJECTS).path(path)],
        };
        let mut streams = Vec::new();
        for rule in rules {
            streams.push(within(MessageStream::for_match_rule(rule.build()?, &self.connection, None)).await?);
        }
        Ok(streams)
    }

    /// Take in everything that has arrived. Ready once something has.
    fn poll_changes(&self, context: &mut Context<'_>) -> Poll<Result<()>> {
        let mut changed = false;
        for entry in self.watched.borrow_mut().iter_mut() {
            for index in 0..entry.changes.len() {
                while let Poll::Ready(message) = Pin::new(&mut entry.changes[index]).poll_next(context) {
                    entry.apply(message.ok_or_else(lost)??)?;
                    changed = true;
                }
            }
        }
        if changed { Poll::Ready(Ok(())) } else { Poll::Pending }
    }

    async fn read<T>(&self, read: &impl AsyncFn(&Self) -> Result<T>) -> Result<T> {
        for entry in self.watched.borrow_mut().iter_mut() {
            entry.used = false;
        }
        let mut reading = pin!(read(self));
        let value = poll_fn(|context| {
            // A full queue would hold back the answer that this waits for.
            if let Poll::Ready(Err(error)) = self.poll_changes(context) {
                return Poll::Ready(Err(error));
            }
            reading.as_mut().poll(context)
        })
        .await?;
        self.watched.borrow_mut().retain(|entry| entry.used);
        self.first.set(false);
        Ok(value)
    }
}

impl Watched {
    fn apply(&mut self, change: Message) -> Result<()> {
        let Some(objects) = &mut self.objects else {
            self.waiting.push(change);
            return Ok(());
        };
        let (header, body) = (change.header(), change.body());
        let path = header.path().map(ToString::to_string).unwrap_or_default();
        match header.member().map(|name| name.as_str()) {
            Some("PropertiesChanged") => {
                let (interface, values, unsaid): (String, Dict, Vec<String>) = body.deserialize()?;
                if !unsaid.is_empty() {
                    self.objects = None;
                } else if let Some(known) = objects.get_mut(&path).and_then(|all| all.get_mut(&interface)) {
                    known.extend(values);
                }
            }
            Some("InterfacesAdded") => {
                let (path, added): (OwnedObjectPath, BTreeMap<String, Dict>) = body.deserialize()?;
                objects.entry(path.to_string()).or_default().extend(added);
            }
            Some("InterfacesRemoved") => {
                let (path, removed): (OwnedObjectPath, Vec<String>) = body.deserialize()?;
                if let Some(object) = objects.get_mut(path.as_str()) {
                    object.retain(|name, _| !removed.contains(name));
                }
            }
            _ => {}
        }
        Ok(())
    }
}

fn lost() -> Error {
    Error::failed("The connection to the bus was lost")
}

/// Publish what `read` makes of a service, now and after every change to what it read.
///
/// A service that stops is unavailable until something else starts it again.
pub fn follow<T: 'static>(
    service: Service,
    read: impl AsyncFn(&Reader) -> Result<T> + 'static,
    publish: impl Fn(Reading<T>) + 'static,
) {
    glib::spawn_future_local(async move {
        let mut pause = RETRY;
        loop {
            // This only ends with the connection.
            let error = attend(service, &read, &publish, &mut pause).await;
            publish(failed(service, &error));
            glib::timeout_future(pause).await;
            pause = LONGEST.min(pause * 2);
        }
    });
}

fn failed<T>(service: Service, error: &impl Display) -> Reading<T> {
    tracing::warn!(service = service.name, %error, "cannot read a service");
    Reading::Failed(error.to_string())
}

async fn attend<T>(
    service: Service,
    read: &impl AsyncFn(&Reader) -> Result<T>,
    publish: &impl Fn(Reading<T>),
    pause: &mut Duration,
) -> Error {
    let start = async {
        let connection = service.bus.connect().await?;
        let bus = within(zbus::fdo::DBusProxy::new(&connection)).await?;
        let owners = within(bus.receive_name_owner_changed_with_args(&[(0, service.name)])).await?;
        let name = zbus::names::BusName::try_from(service.name)?;
        let running = service.start || within(async { Ok(bus.name_has_owner(name).await?) }).await?;
        Ok((connection, owners, running))
    };
    let (connection, mut owners, mut running) = match start.await {
        Ok(ready) => ready,
        Err(error) => return error,
    };
    let reader = || Reader {
        service,
        connection: connection.clone(),
        watched: RefCell::default(),
        first: Cell::new(true),
    };
    let mut current = reader();
    loop {
        let result = if running { current.read(read).await } else { Err(Error::Absent) };
        if connection.is_closed() {
            return lost();
        }
        let mut trouble = None;
        match result {
            Ok(value) => {
                *pause = RETRY;
                publish(Reading::Ready(value));
            }
            Err(Error::Absent) => publish(Reading::Unavailable),
            Err(error) => trouble = Some(error),
        }
        // A failure waits a moment for a change that explains it, then for the next try.
        let mut wait = trouble.is_some().then_some(SETTLE);
        loop {
            let event = poll_fn(|context| {
                if let Poll::Ready(change) = Pin::new(&mut owners).poll_next(context) {
                    let Some(change) = change else { return Poll::Ready(Event::Lost) };
                    let owned = change.args().is_ok_and(|change| change.new_owner().is_some());
                    return Poll::Ready(Event::Owner(owned));
                }
                current.poll_changes(context).map(Event::Changed)
            });
            let event = match wait {
                Some(time) => glib::future_with_timeout(time, event).await.unwrap_or(Event::Waited),
                None => event.await,
            };
            match (event, trouble.take()) {
                (Event::Lost, _) => return lost(),
                (Event::Owner(owned), _) => {
                    running = owned;
                    current = reader();
                    break;
                }
                (Event::Changed(Ok(())), _) => break,
                // A signal without the right contents. Ask again instead.
                (Event::Changed(Err(error)), _) => {
                    current = reader();
                    trouble = Some(error);
                    wait = Some(SETTLE);
                }
                (Event::Waited, Some(error)) => {
                    publish(failed(service, &error));
                    wait = Some(*pause);
                    *pause = LONGEST.min(*pause * 2);
                }
                // What is known did not work, so ask for everything again.
                (Event::Waited, None) => {
                    current = reader();
                    break;
                }
            }
        }
    }
}

enum Event {
    /// What the last reading used has changed.
    Changed(Result<()>),
    /// The service started or stopped.
    Owner(bool),
    /// The connection to the bus has ended.
    Lost,
    Waited,
}
