//! What this program expects of an interface.

use super::{Error, Result};
use std::{collections::HashMap, marker::PhantomData};
use zbus::{OwnedVariant, Type};

/// The properties of one interface of an object.
pub(super) type Dict = HashMap<String, OwnedVariant>;

/// Properties that are read together. Every one of them has to be there, with its type.
pub trait Interface: Sized {
    const NAME: &'static str;
    #[cfg(test)]
    const USES: &'static [Use];

    fn read(values: &Dict) -> Result<Self>;
}

/// Declare the properties to read: `interface! { Device: "org.example.Device" { on: bool = "On" } }`
macro_rules! interface {
    ($(#[$meta:meta])* $type:ident: $name:literal { $($field:ident: $value:ty = $property:literal),* $(,)? }) => {
        $(#[$meta])*
        struct $type {
            $($field: $value,)*
        }

        impl $crate::bus::Interface for $type {
            const NAME: &'static str = $name;
            #[cfg(test)]
            const USES: &'static [$crate::bus::Use] =
                &[$($crate::bus::Use::Property($name, $property, <$value as ::zbus::Type>::SIGNATURE)),*];

            fn read(values: &::std::collections::HashMap<String, ::zbus::OwnedVariant>) -> $crate::bus::Result<Self> {
                Ok(Self { $($field: $crate::bus::property(values, $name, $property)?,)* })
            }
        }
    };
}
pub(crate) use interface;

pub fn property<T>(values: &Dict, interface: &str, name: &str) -> Result<T>
where
    T: Type + TryFrom<OwnedVariant, Error = zbus::Error>,
{
    let Some(value) = values.get(name) else {
        return Err(Error::failed(format!("{interface} has no {name}")));
    };
    let (found, expected) = (value.value_signature(), T::SIGNATURE);
    if found != expected {
        return Err(Error::failed(format!("{interface}.{name} has the type {found}, not {expected}")));
    }
    Ok(value.try_clone().and_then(T::try_from)?)
}

/// A method with its arguments and its answer.
pub struct Method<A, R = ()> {
    pub interface: &'static str,
    pub name: &'static str,
    types: PhantomData<fn() -> (A, R)>,
}

impl<A, R> Clone for Method<A, R> {
    fn clone(&self) -> Self {
        *self
    }
}

impl<A, R> Copy for Method<A, R> {}

impl<A, R> Method<A, R> {
    pub const fn new(interface: &'static str, name: &'static str) -> Self {
        Self { interface, name, types: PhantomData }
    }
}

/// A property that the user can change.
pub struct Setting<T> {
    pub interface: &'static str,
    pub name: &'static str,
    types: PhantomData<fn() -> T>,
}

impl<T> Setting<T> {
    pub const fn new(interface: &'static str, name: &'static str) -> Self {
        Self { interface, name, types: PhantomData }
    }
}

/// One declaration, to compare with what the service publishes.
#[cfg(test)]
#[derive(Clone, Copy, Debug)]
pub enum Use {
    Property(&'static str, &'static str, &'static zbus::Signature),
    Setting(&'static str, &'static str, &'static zbus::Signature),
    /// The arguments, then the answer.
    Method(&'static str, &'static str, &'static zbus::Signature, &'static zbus::Signature),
}

#[cfg(test)]
impl<A: Type, R: Type> Method<A, R> {
    pub const fn uses(&self) -> Use {
        Use::Method(self.interface, self.name, A::SIGNATURE, R::SIGNATURE)
    }
}

#[cfg(test)]
impl<T: Type> Setting<T> {
    pub const fn uses(&self) -> Use {
        Use::Setting(self.interface, self.name, T::SIGNATURE)
    }
}
