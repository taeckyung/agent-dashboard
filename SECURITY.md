# Security

> TL;DR: Anyone who can use the dashboard can run commands on your server as the account it runs under. Install it with `install.sh` so that account is a separate one without admin rights, and keep it on `127.0.0.1` or set a password and put it behind Tailscale or Cloudflare Access before you open it wider.

## What you are installing

The dashboard starts Claude Code processes on the server. An agent whose role allows `Bash`, `Edit` or `Write` (the default developer and designer roles do) can run any shell command and change any file that the operating system user can. The work folder of a topic is where the agent starts, and nothing confines the agent to it.

Treat access to the dashboard as shell access to that user account, and give each role only the tools it needs (`/roles`).

## Run it as a dedicated account

`sudo sh install.sh` (Linux and macOS) sets this up, so a bad command reaches as little as possible:

| What the installer does | Effect |
|---|---|
| Creates the account `agent-dashboard` with no password | Nobody can log in as it with a password |
| Refuses an existing account that can become root: one in the `sudo`, `wheel`, `admin`, `root`, `docker`, `lxd`, `libvirt` or `disk` group, one with its own sudoers entry, or one with uid 0 | The agents cannot use `sudo` or another route to root that the installer knows of |
| Installs the program in `/opt/agent-dashboard`, owned by root | The agents can run the dashboard but cannot change its code. The installer refuses to go on if `/opt/agent-dashboard`, or any folder above it, is owned or writable by another account |
| Runs the service and every `claude` process as that account | The agents cannot read or change your own home folder, unless its permissions let other accounts in |
| Sets `NoNewPrivileges=yes`, `PrivateTmp=yes` and `ProtectSystem=full` in the systemd unit (Linux) | A process the agents start cannot gain privileges through setuid programs, and `/usr`, `/boot` and `/etc` are read-only to it |
| Creates the data folder with mode 0700 | Other accounts cannot read the logs and keys |

`agent-dashboard serve` refuses to start as root, because the agents would then run every command as root.

The installer copies the source to `/opt/agent-dashboard/src`, owned by root, and installs from that copy. `sudo agent-dashboard update` and `uninstall` use only that copy and the program built from it, so root never runs dashboard code from a folder another account can write. `update` also refuses a source folder that contains symbolic links.

Python itself is the one already on the system. On Linux that is root's. On macOS with Homebrew it belongs to the admin account that installed Homebrew, which can already use `sudo`.

Right after the installation no dashboard password exists yet, and every account on the machine can open the dashboard. The installer asks for a password as its last step. Set it then.

The account still has network access and can read whatever the system leaves world-readable. This is account separation, not a sandbox. For stronger isolation, run the whole thing in a container or virtual machine.

If you install under your own account instead (`sh install.sh --user-install`, or `install.ps1` on Windows), the agents have every right you have, including your SSH keys and cloud credentials.

## The command filter is not a sandbox

Two checks limit what an agent does without asking you:

- Each role has a list of tools that run without asking. A tool outside the list is put to you as a permission request (allow, allow for this task, deny), unless Claude Code's own settings for the account already allow it: allow rules in `~/.claude/settings.json`, for example, apply before the dashboard is asked, and the dashboard cannot override them. Under your own account those are your settings; the dedicated account of a system install starts with none.
- After you approve a plan, the agent may also edit files and run shell commands inside the work folder. This check reads the command text. It refuses paths outside the folder, `..`, `~`, variables, command substitution, and words such as `push`, `commit`, `sudo` and `ssh`.

The second check works on text, so a command that hides its intent (a script the agent wrote a moment earlier, for example) passes it. It keeps a cooperative agent inside the scope you approved. It does not stop a hostile one, and it does not apply at all to a role that already has `Bash` in its tool list.

The dedicated account described above limits what such a command can reach.

## Login

| State | Behaviour |
|---|---|
| No password | The server listens on `127.0.0.1` only and asks for no login. Every user and every program on the same computer can use it |
| Password set | Every page needs a session cookie. The server may listen on other addresses |

On a shared computer, set a password even if you never open the dashboard to the network.

The password is stored as a scrypt hash in `auth.json` (owner-only permissions on Linux and macOS). The session cookie is HMAC-signed, `HttpOnly`, `SameSite=Lax`, and lasts 30 days. Five wrong passwords from one address block that address for five minutes; behind Cloudflare Tunnel the address is the visitor's own, as Cloudflare reports it. Changing the password ends every existing session.

If `auth.json` is damaged or unreadable, the server stays locked: every page asks for a login and no password is accepted until you set a new one with `agent-dashboard password`.

The built-in listeners speak plain HTTP. If you open the dashboard to a LAN with `--host`, the password and the session cookie cross that network unencrypted. Tailscale encrypts the traffic between devices, and Cloudflare Tunnel serves HTTPS. On any other path, put a TLS reverse proxy in front.

## Known limits in v0.1

- Logging out removes the cookie from that browser only. The server keeps no list of sessions, so a copied cookie stays valid until it expires. To end every session at once, change the password.
- A password set on the setup page protects the pages immediately, but the server starts listening on addresses beyond `127.0.0.1` only after a restart.
- On Windows the plan check treats any `/option` as an absolute path and refuses it (`dir /b`, for example). This errs on the strict side.
- The server sets no time limit on a connection, so a client that sends its request very slowly holds one thread for as long as it likes. Cloudflare Tunnel shields the server from this. A server opened directly with `--host` is exposed to it.
- The dedicated-account install does not cover Windows.
- CI installs the dashboard for real on Ubuntu, macOS and Windows runners (as root on the first two), but without Claude Code: it skips the step that installs Claude Code and the login. Agent turns are covered only by unit tests that use a fake `claude`. A full run with a real Claude Code has been done on Linux only. Report what you find on the other two.
- The `cloudflared` steps in `docs/remote-access.md` have not been run against this version. Check them against Cloudflare's own documentation.

## What is stored on disk

`~/.agent-dashboard` (in the home folder of the account the dashboard runs as) holds the password hash and signing key (`auth.json`), the push notification keys (`env`), the short-lived approval tokens of running agents (`run/`), every session log, and the files agents produced. Session logs contain whatever you and the agents wrote, including any secret pasted into a message. The folder is created with owner-only permissions (0700 on Linux and macOS), so other accounts on the server cannot read it. Keep it that way when you move or back it up.

The dashboard refuses to use its own data folder, your home folder as a whole, or a hidden folder as a work folder, and it serves files to the browser only from work folders and the `upload_dirs` you list. This keeps keys and tokens off the pages. It does not keep an agent with `Bash` from reading them.

## Reporting a vulnerability

Please report security problems privately through the repository's "Report a vulnerability" page (GitHub Security Advisories) and not in a public issue. Include the version, the operating system, and the steps to reproduce.
