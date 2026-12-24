# Remote workspaces

The other computer only needs SSH. It can run any operating system. The
local app launcher and workspace shortcuts work without installing atowm
there. The optional Linux package adds remote app discovery and VNC windows.

Press **Super+N**, type `ssh://dev/home/sam/project` and press **Enter**. This
works for any host that SSH can reach. To have your hosts offered instead,
list them in the NixOS configuration of the desktop, then rebuild and log in
again:

```nix
programs.atowm.sshHosts = [ "dev" "sam@build.example:2222" ];
```

Write each host as `[user@]host[:port]`. Names can be aliases, so users, ports,
jump hosts and identity files can stay in your SSH configuration. **New
Workspace**, **Take Action** and **Recover** offer these hosts in this order.
In **New Workspace**, a host opens its login folder. `dev` and `sam@dev` count
as different hosts. The [nested package](../nested/README.md) takes the same list
as `.override { sshHosts = [ … ]; }`.

The workspace starts empty unless you set a [remote layout](controllers.md#workspace-presets).
Press **Super+D** for the app launcher or **Super+Return** for an SSH terminal.
The tab and split shortcuts use SSH too. You can create the workspace and
launch a local frontend even while offline.

Install the normal atowm desktop on your computer. Connect once with
`ssh dev` to check the host key. Background checks use noninteractive SSH,
so set up a key or an unlocked agent. Interactive terminals can still prompt
for credentials.

Use `ssh://[user@]host[:port][/absolute/path]`. Omit the path to use your
remote home. Spaces are fine. Encode a literal `#`, `?` or `%` as `%23`,
`%3F` or `%25`. Use a bracketed IPv6 address. Keep passwords out of the
address. The address is saved with the workspace. Recent projects only keep it
if its host is in `programs.atowm.sshHosts`.

The sidebar shows the directory above the workspace title. A server icon and
`ssh sam@atlas` sit below it, where a local worktree shows its branch. An
explicit port appears as `ssh -p 2222 sam@atlas`. New workspaces start with
the folder name as their title, or **Home** when the directory is omitted.
Use **Super+Space** to search by title, path or SSH login.

## Take Action over SSH

Enable [Take Action](desktop.md#take-action) on your desktop. On the remote
Linux host, run `nix profile add .#action-host` from the same revision of
this repository. On NixOS you can instead add
`atowm.packages.${pkgs.stdenv.hostPlatform.system}.action-host` to
`environment.systemPackages`. A desktop with Take Action enabled already
includes these commands. No remote display service is required.

Sign in on the host with `atowm-action-codex login`. Check that
`ssh -T -o BatchMode=yes dev 'command -v atowm-action-host'` prints a path.
Allow SSH Unix socket forwarding for workspace activity and notifications.

Press **Super+Shift+A** and choose the host under **Target**. It starts in the
current workspace’s folder if that is on the host, or else in the last project
you opened there. Without either, it starts in the remote home directory. For
any other host or folder, choose **Other Host…**, enter an address such as
`ssh://dev/home/sam/project` and press **Enter**.

Your local autocomplete model receives the draft and the selected path.
Before **Start**, the host checks the inferred location, Git refs and skills.
Project lookup uses saved folders for the same SSH login and port. If
several folders match, the form asks for the full path.

Press **Start** to send the task to the host. It uses its own Codex
configuration and sign-in for the chat and terminal. A new worktree keeps
the source repository in **Target**. History resumes the chat in the
worktree. Your desktop stays on the current workspace. Open the new one
from the sidebar or a notification if Codex needs input.

If a target check fails, fix the connection, folder or sign-in and select
the target again. Each press of **Start** sends one request. If SSH drops
during submission, a notification appears and the form unlocks. Press
**Start** again with the unchanged draft to reuse the same request ID.
The host can return the saved chat without creating another checkout.

An edited draft is a new request, but it goes to
[the same chat](desktop.md#take-action). The host remembers which chat
belongs to the form, even if its first reply got lost, and takes back an
unanswered request before it adds the next one. While a failed form is
open, the host also reports if another Codex client starts using the chat.
Closing the form deletes a chat that never started. A disconnected host may
keep an unstarted chat or worktree. Only the workspace terminal starts a
model turn.

## If a project won't open

For both local and SSH folders, **Cannot open project** tells you whether
the directory is missing, the path points to a file, or access was denied.
The picker keeps your address editable. Correct it and press **Enter**.
The failed attempt doesn't add a workspace or a recent project.

With an explicit SSH path, atowm gives the host's `sh` two seconds to try
entering the directory. This needs no remote package and never prompts for
a password. If SSH can't connect, the host lacks `sh`, or the check times out,
the path is unverified. The workspace still opens so you can use local apps.
Omitting the path skips the check.

You can browse the host’s apps even if the project folder has disappeared.
When you launch a remote app, the helper checks the folder before starting it.
If that fails, the viewer closes and a notification names the app, host
and folder error. Recovery still finds running windows for the original path.

## Open a terminal over SSH

**Super+Return**, **Super+T** and both split shortcuts start Kitty on your
computer. Kitty immediately runs SSH for this workspace. It uses your SSH
configuration and can prompt for a password. A plain login honors a configured
`RemoteCommand`. When atowm supplies its own command, such as opening a project
directory or attaching zmx, it overrides that setting for this connection.
Terminal shortcuts work independently of the remote app list and VNC.

Logging out or typing `exit` ends the shell and closes Kitty. Closing the
window ends the SSH connection. Kitty may ask for confirmation. If the
connection fails or drops, Kitty shows the error and waits for your choice.
The retry menu counts as an idle prompt and never opens a local shell.

| Key | What happens |
| --- | --- |
| **Enter** | **Retry now** makes one attempt. During automatic retries, it skips the wait and keeps retries on. |
| **A** | **Keep retrying** tries immediately, then counts down 2, 4, 8 and finally 15 seconds between attempts. |
| **P** | **Pause retries** stops the countdown. The terminal waits for you. Press **Enter** to try once or **A** to resume automatic retries. |
| **Q**, **Ctrl+D** or **Ctrl+C** | Close the terminal at either retry prompt. |

Each terminal owns its connection. SSH checks a quiet connection every
five seconds and allows two missed replies. On the first login, atowm
checks whether the host’s `sh` can find [zmx](https://zmx.sh/) on its
PATH. The remote package includes zmx. On an SSH-only host, you can install
zmx separately. The check and the shell share one SSH login.

- **With zmx**, each Kitty window gets a unique session name. Reconnecting
  in that window attaches to the same shell, including its working
  directory, variables and running jobs. If the host ended the session,
  `zmx attach` starts a new one. Leave Kitty open at the retry prompt
  to keep that shell.
- **Without zmx**, reconnecting opens a new session in the project folder.
  You won’t see the programs you had open in the old session. If the first
  connection fails before Kitty can check for zmx, it shows **Couldn’t connect**
  and waits until it reaches the server to explain what can be restored.

**Closing Kitty also asks zmx to end that terminal and its jobs.** Kitty
sends a hangup when the window closes. The local SSH wrapper uses the
window’s authenticated connection to run `zmx kill NAME` for its unique
session. A terminal crash can send the same hangup. A network failure
alone leaves the session running.

If delivery fails, or you close the disconnected terminal with **Q**,
**Ctrl+D**, **Ctrl+C** or the window close shortcut, Kitty can disappear immediately.
The request stays in your local runtime directory. The desktop checks for
pending closes once a second while connected. It sends up to 32 session
names per SSH command when the connection returns. A failed delivery
pauses retries on that connection for 15 seconds. A new connection or
Kitty login with zmx checks immediately, so password-only hosts work.
The SSH destination and port must match. The project directory can differ.
An SSH failure keeps the request pending. A remote reply ends the attempt,
including when the session is already gone. Logging out of the local
desktop can clear pending requests before they reach the host.

If you omit the path and zmx is unavailable, the terminal requests a
normal SSH login with the host’s default shell. With a path, the local
`atowm-ssh` command asks the host’s `sh` to enter that directory before
starting zmx or the login shell. If the folder is unavailable, press **R**
to **Try folder again** after you fix it or **Enter** to **Log in without the
project**. This opens a plain SSH login, also available if the host lacks
`sh`. Later reconnects in that window keep using the plain login.
Local wrappers always get the original destination and decoded
project path, regardless of shell support.

## Read the connection indicator

The bar on each screen shows the visible workspace’s SSH login next to the
network name. If you leave out the username, atowm asks OpenSSH which user
it would use for the alias. Hover for the status in words and any explicit port.

The server icon has three states. Retries continue in the last one.

| State | Default theme | `prophecy` |
| --- | --- | --- |
| Connecting, or just after a drop | Dimmed | Orange |
| SSH authenticated | Plain | Green |
| No connection for 15 seconds | Red | Red |

Visible workspaces for the same destination and port share one SSH connection.
Checking reachability runs no remote command. OpenSSH sends keepalives after
three seconds of inactivity and allows two missed replies. The connection
stays open for 30 seconds after switching away. Remote app discovery and
pending zmx closes can reuse it.

An SSH-only host can show as connected while the launcher offers just your
local SSH-capable apps.

## Optional Linux support for remote apps

- On the remote Linux machine, install the [remote package](../remote) from
  the same revision. From the repository root, run `nix profile add .#remote`.
  On NixOS you can instead add `atowm.packages.${pkgs.stdenv.hostPlatform.system}.remote`
  to `environment.systemPackages`. The account needs SSH access and a working
  systemd user manager. It can run without a monitor or a desktop login.
- Connect with `ssh dev` first to verify the host key. Check that
  `ssh -T -o BatchMode=yes dev atowm-remote --help` succeeds without a password
  prompt. Use a key or an unlocked agent. Background discovery never asks
  for credentials.
- If the host stops your user services after the last logout, ask its
  administrator about [user lingering](https://man7.org/linux/man-pages/man1/loginctl.1.html).
  The remote user manager must stay alive to keep apps running across a long
  disconnect. atowm leaves that policy alone.

## Choose where the app runs

| Launcher row | What happens |
| --- | --- |
| Local · SSH backend | A local wrapper opens the UI on your computer and gets the SSH destination in its environment. These entries remain available offline. |
| Remote · VNC | The remote computer starts a new copy of an app from its own desktop menu. A local window shows the app and its dialogs. |

**Super+D** starts a new app. Use the pane and tab guides (**Super+P** and
**Super+Backtick**) to switch to an open window. Local workspaces still show
all visible local desktop entries.

### How the menu stays up to date

When a remote workspace is visible and SSH connects, atowm asks the host for
its menu. You can open the launcher at any time. Local wrappers are ready
immediately, and you can search and launch remote entries as soon as the list
arrives. A monitor symbol fills the icon slot while the artwork loads. Your
search and selection stay in place.

The host looks up icons in its own GTK theme, including full-color icons and
files named by desktop entries. GTK tints symbolic icons for the dark
background. The launcher and guide share up to 512 distinct icons per SSH
connection. Each cached icon keeps one launcher thumbnail and the
losslessly compressed original. Larger guide icons use the original so
they stay sharp. All other entries stay searchable with a monitor symbol.

**After installing an app**, run `atowmctl refresh-apps` in the controlling
SSH terminal, or `atowm refresh-apps` from the local controller of that
workspace. Both schedule the same background check. Success is silent and
means the check was queued. A local workspace, a missing controller lock
or a disconnected SSH master returns a JSON error on stderr. If the
subsequent menu lookup fails, the desktop shows a notification.

The menu loads on the first connection and checks for changes on reconnect.
There is no periodic polling. The desktop sends its last menu checksum
with the request. The host checks the desktop entries and icon file
metadata without decoding the images. If the checksum matches, the host
sends just the status and checksum. Otherwise it returns the updated list
in that same reply. Only missing or changed icons need downloading, in
batches of up to 24. A failed batch leaves later batches free to load.
The next reconnect or manual check retries missing artwork.

Folders on the same SSH connection share one menu. Switching between them
doesn’t trigger another lookup. If SSH drops while you’re searching, the
launcher keeps your results and selection in place. Trying to open a remote
app shows a notification and leaves your search open so you can retry.
Opening a new launcher while offline shows only local SSH-capable apps
until discovery succeeds again.

The menu and icons live in memory on your computer. When you switch away
from the last visible workspace on a host, atowm keeps the connection and
cache for 30 seconds. Returning within that time reuses both. Closing
the launcher leaves background work alone. Expiring the connection
stops any unfinished menu and icon requests.

## Work in the app

The guest fills the window. Its title follows the focused remote window,
including document changes and dialogs. Hold the workspace shortcut to see
the remote address and the app’s icon in the guide.

## Report progress from the other computer

There are two titles. To change the **window title** in a terminal, use the
usual terminal escape sequence. For example, run `printf '\033]2;Weather tests\007'`
in the remote shell. The prompt may change it back. A graphical app can set
its own window title as usual. Neither operation needs a controller lock.

To rename the **workspace** or report a job’s progress, use the same
[controller commands](controllers.md) as a local app. The optional remote
package includes `atowmctl`. For a terminal alone, the smaller `.#tools`
package is enough.

```sh
atowmctl lock && (
    atowmctl title -- "Weather tests"
    atowmctl working
    if make test; then
        atowmctl complete
    else
        atowmctl failed
        atowmctl attention -- "Check the forecast tests"
    fi
)
```

Repeating `lock` as the owner is safe. To hand control to a remote app, run `atowmctl unlock` in
the current controller and `atowmctl lock` in the app. A second app cannot
take the lock away. The lock follows the local terminal or viewer process,
so a temporary VNC outage preserves ownership. A new viewer after a crash
needs to claim the lock again. Reports sent offline can fail and are never
replayed automatically.

**Where it works.** A terminal with a project path uses the host’s POSIX
shell. A pathless address leaves reporting off by default.
To opt into reporting from the home directory, specify its
absolute path or run `atowm-ssh --reports ssh://sam@atlas` from a local
atowm terminal. VNC apps get the connection automatically. SSH must allow
remote Unix socket forwarding for reports to work. If it refuses, the
terminal and picture still work.

**No atowm install is required for a shell hook.** With an `nc` that supports
Unix sockets, a hook can send one line of JSON per connection. Check the
reply for `result` or `error`. Use a JSON encoder for variable text.

```sh
printf '%s\n' '{"op":"lock"}' | nc -U "$ATOWM_SOCKET"
printf '%s\n' '{"op":"title","value":"Weather tests"}' | nc -U "$ATOWM_SOCKET"
```

SSH carries these requests back over the existing connection. Each terminal
gets a fresh socket. With zmx, a stable link in the remote user's runtime
directory (or home directory if unset) points the running shell at the new
socket after each reconnect. A VNC app keeps one address in its private
runtime directory and each new attachment reconnects it. The most recent attachment
receives reports. Processes with access to that remote account can send
them, so use a trusted account. The local relay accepts lock, unlock,
title, run state, attention, acknowledgement, app refresh and a saved SSH launch.
The real controller token stays local. The remote end cannot inspect windows,
inject input, close the workspace or run a command on your computer.

## Resume from History

Run this in the remote terminal that controls the workspace, in the folder
where you want the editor to start.

```sh
atowmctl remember --title "Review forecast" -- vim forecast.py
```

Press **Super+R** to review the saved command and **Enter** to run it in a
new Kitty window over SSH. Omit the command to save a login. History stores
arguments in plain text, so keep secrets out of them.

Desktop commands run locally with the [workspace’s SSH variables](#add-a-local-wrapper).
Use `on-remote` to run a command on the host.

```sh
on-remote -- htop
atowm split horizontal -- on-remote -- vim forecast.py
atowm remember -- on-remote --cwd /srv/weather -- vim forecast.py
```

`remember --cwd` sets the local directory and `on-remote --cwd` the remote
one. Only the workspace supplies the SSH host, user and port.

A hook on the host can use the forwarded socket without installing the tools.

```sh
printf '%s\n' '{"op":"remember","cwd":"/srv/weather","command":["vim","forecast.py"]}' | nc -U "$ATOWM_SOCKET"
```

Saving uses the same connection and failure rules as setting the title.
If the reply was lost, check **Super+R** before trying again.

Host requests are saved as `on-remote` commands. History checks the local
directory and executable. If a remote command fails, Kitty shows the error
until you press **Enter**. The host needs a POSIX shell.

Once SSH may have started the command, reconnecting never submits it again.
With zmx, Kitty can reattach to the running program. Without a surviving
session, reconnecting opens a shell. Choose Resume again only if you want
another run.

## Close and recover

- **Super+Q** or closing a local tab sends one normal close request to the
  focused window in the remote display. The viewer stays available for a
  save prompt, a veto or another window. For apps with several windows,
  use the app’s own Quit command to close all of them. Each window fills
  the view, and **Alt+Tab** goes to the next one.
- Closing the workspace requests close on its remote windows too. If any
  windows remain open, atowm keeps the workspace.
- If the picture is frozen or reconnecting, closing the window shows
  **Waiting to close**. The first live frame triggers one close request,
  even if you tried closing several times.
- If SSH drops after the viewer sends a close, it checks the original
  request when it reconnects. If the host accepted it, any save prompt
  stays available. The viewer never repeats the close on its own. Doing
  so could close the save prompt or another window that now has focus.
- **Close unconfirmed** appears only when the display is live and the host
  can’t confirm the outcome. An explicit refusal shows **Could not close
  window** with the reason. **Back** or **Escape** returns input to the app.
  Neither cancels nor retries the original request.
- A requested close is silent. If the host accepts a close on the last
  window, the viewer remembers it through save prompts, delays and reconnects.
  It also stays quiet if the app is already gone when a queued close can
  be delivered. Closing one of several windows leaves notifications enabled
  for the remaining windows.
- Once the host confirms the display is gone, the viewer disappears.
  A recovered acknowledgement counts just like a direct one. If the exit
  was unexpected or still unexplained, a notification names the app and
  host. Losing the connection alone never triggers it.
  The viewer can’t tell **File → Quit** inside the app from a crash, or
  detect a cancelled save prompt after the host accepted a close.
  Launch failures still report the error, even before the first frame.

### Recover a running app

If the viewer crashes or the desktop restarts, an app can still be running
on the host. Press **Super+Shift+R** to find displays without a viewer on
this desktop. A viewer that’s already open reconnects on its own.

- **From a remote workspace**, you see its project folder first. Hold
  **Alt** to reveal the shortcut for expanding or collapsing the list. **Alt+2**
  shows windows from other folders on the same SSH account and port.
  **Alt+1** hides them. The workspace’s **⋯ → Recover remote windows…**
  menu opens the same picker.
- **From Home or a local project**, you get one list grouped by device.
  Each row shows its folder, with windows from the same folder together.
  atowm checks each host in `programs.atowm.sshHosts` once, up to four at
  a time. You can recover a window while other hosts are still replying.
  Closing the picker stops its lookups. For another host, open the picker
  from a workspace on it.

If two SSH aliases report the same display ID, the first reply supplies
the route. You see one entry, and the desktop opens at most one viewer
for that display.

Search by app, workspace title, device, path or display ID. **↑ ↓** skip
headings. If the only matches are in other folders, **Enter** reveals
them first. Search and expansion use the results already fetched.

Check the destination under the list, then press **Enter**. atowm prefers
the current workspace, then the most recently visited one for that login
and folder. **Create & recover** opens a new workspace if needed. Recovery
attaches by display ID, so it works even if the original folder is gone.
It never reruns a saved command or launches a replacement app. The host
needs the updated `atowm-remote` helper.

### How the viewer checks a lost reply

Each new launch uses its random display ID as the request key. Each
deliberate close gets a fresh key. The host reserves the key before asking
systemd to launch or the app to close. A second copy of the same request gets
the saved answer or a “pending” response while the first is running. Reusing
the key with different arguments fails. The host releases the database lock
before talking to systemd or the display so a slow app can't block other
requests.

This gives **at most one attempt per retained key**. A request can still
get lost before it arrives. A successful close receipt means the display passed
on the request. The app can still ask you to save or decline to quit. The
viewer checks separately whether the display ended.

Ordinary launches and closes need no extra round trip. If a reply is lost,
the next attachment asks for the receipt alongside the display status.
If the picture stays live, the viewer waits two seconds, then checks the
close separately, reusing the viewer’s SSH connection where possible.
Pending results and transport failures back off to one check every 15
seconds. A disconnected viewer uses its normal reconnect attempts instead.
If the display is gone, the window disappears immediately. The viewer can
spend up to 45 more seconds in the background checking an outstanding
close before reporting an unexplained exit.

The remote helper keeps a private SQLite file at
`$XDG_STATE_HOME/atowm-remote/receipts.sqlite` (normally under
`~/.local/state`). This survives removal of the display directory. New
requests prune entries older than seven days and keep the newest 4,096,
protecting recent requests for 30 seconds. If the helper can't reserve a
key, it refuses the request before doing anything. If it can't save the
result, it still sends the answer over SSH when possible. A crash between
reserving the key and saving the answer can leave an unfinished entry.
After 30 seconds the helper reports that outcome as unknown. Older helpers
and expired receipts can also leave the outcome unknown.

Take Action also uses these receipts for its requests and chats. Ending the same
uniquely named zmx session twice is safe. A resize sends the latest size
and a menu refresh reads current state. A controller report could overwrite
newer progress and a saved command could run a job twice, so the desktop
never replays either after an uncertain delivery.

## Picture quality and interruptions

The viewer requests full color and lossless compression to keep text sharp.
This can use more bandwidth for fast-moving images. When you finish resizing
the window, the guest gets the full content area of the local window in logical
pixels. This keeps text readable on HiDPI screens, though it can look softer
than native text. The viewer sends that size again after reconnecting, so
changes made offline count too.
While waiting, or if the guest declines, it scales the picture to fit without
stretching it.

A still picture can be normal. After two quiet seconds the viewer asks for
one pixel over the same connection. If five seconds pass without any picture
update, a **Connection lost** message appears over the dimmed display. Input
pauses while the message is visible. Input sent before the pause may still
reach the app. A fresh frame restores control.

After twelve seconds of silence the viewer reconnects automatically.
A broken connection goes straight to **Reconnecting**. The viewer retries
in the background until the picture returns or the host confirms the app ended.

## What runs on the server

SSH starts `atowm-remote` on demand. For a new app it asks systemd to start
a private headless display with a separate session bus. [labwc](https://labwc.github.io)
runs it, needs no GPU and reads none of your own labwc settings. The helper
records the launch result, then hands the same SSH connection to VNC.
If the display takes more than ten seconds to appear, or an older helper
only acknowledges the launch, the viewer attaches separately. Only the
first connection can start the app.

labwc runs `atowm-remote-host` from the same package.
This helper watches the app’s windows even while the viewer is disconnected.
If WayVNC exits, the helper restarts it and restores the current window title.
The app keeps running. After the last window closes, the helper exits and
systemd cleans up the display.
There is no permanent atowm service to enable.

VNC runs through SSH over a user-private Unix socket. No VNC network port is
needed.

Apps run with your remote account’s permissions. A separate display provides
no additional security boundary. Apps that reuse a process on a different
display, require a GPU or depend on desktop portals may fail to show up.
A reboot or a stopped user manager ends running displays. Reconnecting never
restarts a program.

VNC can send physical key positions. Use matching keyboard layouts on both
ends. Tools such as `wtype` that assign temporary keycodes to characters can
produce different text in the remote app.

## Add a local wrapper

Unmarked entries are local-only on the computer where they are installed.
Mark an entry with `X-Atowm-RemoteBackend=true` and provide an `Exec` line
to offer it as a local frontend in remote workspaces. The launcher uses the
local home directory unless the entry sets `Path`. Remote apps use the
remote project directory, also respecting their own `Path`.

| Environment variable | Value in a remote workspace |
| --- | --- |
| `ATOWM_SSH_DESTINATION` | One OpenSSH destination, such as `dev` or `sam@dev` |
| `ATOWM_SSH_PORT` | Explicit decimal port, or empty to use SSH configuration |
| `ATOWM_REMOTE_PATH` | Decoded absolute directory, or empty for the login directory |

For example, install a file named `atowm-code.desktop` under
`~/.local/share/applications/` and put the executable script `atowm-code` on
your local PATH. This example uses the
[VS Code Remote - SSH command line](https://code.visualstudio.com/docs/remote/troubleshooting#_connect-to-a-remote-host-from-the-terminal).
Configure any custom port in the SSH alias for this wrapper.

```ini
[Desktop Entry]
Type=Application
Name=Code with SSH support
Exec=atowm-code
Icon=code
X-Atowm-RemoteBackend=true
```

```sh
#!/bin/sh
if [ -z "$ATOWM_SSH_DESTINATION" ]; then
    exec code --new-window .
fi
if [ -n "$ATOWM_SSH_PORT" ]; then
    echo "Use an SSH alias with Port configured for this wrapper" >&2
    exit 1
fi
set -- code --new-window --remote "ssh-remote+$ATOWM_SSH_DESTINATION"
if [ -n "$ATOWM_REMOTE_PATH" ]; then
    set -- "$@" "$ATOWM_REMOTE_PATH"
fi
exec "$@"
```
