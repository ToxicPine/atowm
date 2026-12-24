//! An SSH project is stored as `ssh://[user@]host[:port][/directory]`.

use anyhow::{Result, bail, ensure};
use std::net::Ipv6Addr;

const USAGE: &str = "Use ssh://[user@]host[:port][/directory]";

#[derive(Clone, Debug, PartialEq, Eq, Hash)]
pub struct Target {
    pub destination: String,
    pub port: Option<u16>,
    pub path: String,
}

fn valid_name(name: &str) -> bool {
    // A leading dash would reach ssh as an option.
    !name.is_empty()
        && !name.starts_with('-')
        && name.bytes().all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

fn unquote(path: &str) -> Result<String> {
    let mut out = Vec::with_capacity(path.len());
    let mut bytes = path.bytes();
    while let Some(byte) = bytes.next() {
        let high = (byte == b'%').then(|| bytes.clone().take(2).collect::<Vec<_>>());
        match high.as_deref() {
            Some([a, b]) if a.is_ascii_hexdigit() && b.is_ascii_hexdigit() => {
                out.push(u8::from_str_radix(std::str::from_utf8(&[*a, *b])?, 16)?);
                bytes.nth(1);
            }
            _ => out.push(byte),
        }
    }
    Ok(String::from_utf8(out)?)
}

impl Target {
    pub fn parse(uri: &str) -> Result<Self> {
        ensure!(!uri.chars().any(char::is_control), USAGE);
        let Some(rest) = uri.strip_prefix("ssh://") else { bail!(USAGE) };
        ensure!(!rest.contains(['?', '#']), USAGE);
        let (authority, path) = rest.split_at(rest.find('/').unwrap_or(rest.len()));
        let (user, address) = match authority.split_once('@') {
            Some((user, address)) => (Some(user), address),
            None => (None, authority),
        };
        ensure!(user.is_none_or(valid_name), USAGE);
        let (host, port) = if let Some(v6) = address.strip_prefix('[') {
            let Some((host, tail)) = v6.split_once(']') else { bail!(USAGE) };
            ensure!(host.parse::<Ipv6Addr>().is_ok(), USAGE);
            ensure!(tail.is_empty() || tail.starts_with(':'), USAGE);
            (host, tail.strip_prefix(':'))
        } else {
            let (host, port) = match address.split_once(':') {
                Some((host, port)) => (host, Some(port)),
                None => (address, None),
            };
            ensure!(valid_name(host), USAGE);
            (host, port)
        };
        let port = match port.map(str::parse::<u16>) {
            None => None,
            Some(Ok(port)) if port != 0 => Some(port),
            Some(_) => bail!(USAGE),
        };
        let path = unquote(path)?;
        ensure!(!path.chars().any(char::is_control), "Invalid remote directory");
        Ok(Self {
            destination: user.map_or_else(|| host.into(), |user| format!("{user}@{host}")),
            port,
            path,
        })
    }

    /// Read what a user typed: an address, or the same without `ssh://`.
    pub fn typed(text: &str) -> Result<Self> {
        let text = text.trim();
        if text.contains("://") { Self::parse(text) } else { Self::parse(&format!("ssh://{text}")) }
    }

    /// Read a server as `ssh` takes it: `[user@]host[:port]`.
    pub fn host_only(text: &str) -> Result<Self> {
        ensure!(!text.contains('/'), "Use [user@]host[:port]");
        Self::parse(&format!("ssh://{text}"))
    }

    /// The same server, without the folder. Workspaces on it share one connection.
    pub fn endpoint(&self) -> Self {
        Self { path: String::new(), ..self.clone() }
    }

    /// The server as the user wrote it: `[user@]host[:port]`.
    pub fn name(&self) -> String {
        self.endpoint().uri().trim_start_matches("ssh://").into()
    }

    pub fn host(&self) -> &str {
        self.destination.rsplit('@').next().unwrap_or_default()
    }

    pub fn uri(&self) -> String {
        let (user, host) = match self.destination.rsplit_once('@') {
            Some((user, host)) => (format!("{user}@"), host),
            None => (String::new(), self.destination.as_str()),
        };
        let host = if host.contains(':') { format!("[{host}]") } else { host.into() };
        let port = self.port.map(|port| format!(":{port}")).unwrap_or_default();
        let path: String = self
            .path
            .bytes()
            .map(|byte| match byte {
                b'/' | b'.' | b'_' | b'-' | b'~' => char::from(byte).to_string(),
                _ if byte.is_ascii_alphanumeric() => char::from(byte).to_string(),
                _ => format!("%{byte:02X}"),
            })
            .collect();
        format!("ssh://{user}{host}{port}{path}")
    }

    /// Arguments for a background connection. It never asks for anything and never forwards
    /// anything that the user's configuration would. `control` is the socket of a shared one.
    pub fn ssh(&self, options: &[&str], control: Option<&str>, command: Option<&str>) -> Vec<String> {
        let mut arguments: Vec<String> = vec!["ssh".into()];
        arguments.extend(options.iter().map(ToString::to_string));
        if let Some(port) = self.port {
            arguments.extend(["-p".into(), port.to_string()]);
        }
        arguments.extend(
            [
                "-T",
                // A configured command conflicts with an explicit one.
                "-oRemoteCommand=none",
                "-a",
                "-x",
                "-oBatchMode=yes",
                "-oClearAllForwardings=yes",
                "-oConnectTimeout=6",
                "-oServerAliveInterval=3",
                "-oServerAliveCountMax=2",
            ]
            .map(String::from),
        );
        arguments.push(format!("-oControlPath={}", control.unwrap_or("none")));
        arguments.extend(["--".into(), self.destination.clone()]);
        arguments.extend(command.map(String::from));
        arguments
    }

    /// The last folder name, or None for the login directory.
    pub fn folder(&self) -> Option<&str> {
        (!self.path.is_empty()).then(|| self.path.trim_end_matches('/').rsplit('/').next().unwrap_or("/"))
    }

    /// Fields that `atowm-ssh` and `on-remote` read. Empty means use the OpenSSH default.
    pub fn environment(&self) -> [(&'static str, String); 3] {
        [
            ("ATOWM_SSH_DESTINATION", self.destination.clone()),
            ("ATOWM_SSH_PORT", self.port.map(|port| port.to_string()).unwrap_or_default()),
            ("ATOWM_REMOTE_PATH", self.path.clone()),
        ]
    }
}

/// A window of an application that runs on a server.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct RemoteSession {
    /// The desktop entry on the server.
    pub desktop: String,
    pub name: String,
    /// 32 hexadecimal digits that name the application's display there.
    pub session: String,
    pub target: Target,
}

impl RemoteSession {
    /// The viewer that starts the application, or only looks for a surviving one.
    pub fn viewer(&self, project: &str, start: bool) -> Vec<String> {
        let mut command =
            ["atowm-viewer", "--", project, &self.session, &self.name].map(String::from).to_vec();
        command.extend(start.then(|| self.desktop.clone()));
        command
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_what_ssh_accepts_and_rejects_option_injection() {
        let target = Target::parse("ssh://me@build.example:2222/srv/my%20app").unwrap();
        assert_eq!(target.destination, "me@build.example");
        assert_eq!(target.port, Some(2222));
        assert_eq!(target.path, "/srv/my app");
        assert_eq!(target.folder(), Some("my app"));
        assert_eq!(target.uri(), "ssh://me@build.example:2222/srv/my%20app");
        assert_eq!(Target::parse(&Target::parse("ssh://[::1]:22").unwrap().uri()).unwrap().port, Some(22));
        assert_eq!(Target::parse("ssh://[::1]:22").unwrap().destination, "::1");
        assert_eq!(Target::host_only("me@build.example:2222").unwrap(), target.endpoint());
        assert_eq!(target.name(), "me@build.example:2222");
        assert!(Target::host_only("dev/srv").is_err());
        assert_eq!(Target::typed(" dev/srv ").unwrap(), Target::parse("ssh://dev/srv").unwrap());
        assert!(Target::typed("").is_err() && Target::typed("http://dev").is_err());
        for bad in [
            "ssh://-oProxyCommand=x",
            "ssh://host:0",
            "ssh://host:x",
            "ssh://a b",
            "ssh://host?x",
            "https://host",
            "ssh://[nope]",
            "ssh://",
        ] {
            assert!(Target::parse(bad).is_err(), "{bad}");
        }
    }
}
