# agent-dashboard

> TL;DR: A web page where you give work to a team of Claude Code agents running on your own server. Install it with one command, finish the setup in the browser, and reach it from your phone or laptop.

[한국어](README.ko.md)

You write a message. The lead agent (the planner, by default) reads it first, proposes how to proceed, and hands parts of the work to the other agents: researcher, developer, designer, writer, reviewer. Each agent is a Claude Code session on the server with its own role text and its own set of allowed tools. You watch the work in the browser, answer the agents' questions with buttons, and approve or reject their plans.

```
 phone / laptop browser (PWA)
            |
            |  HTTP: 127.0.0.1, a Tailscale address, or a Cloudflare Tunnel
            v
 +-----------------------------+
 |  agent-dashboard serve      |      one server (Linux, macOS, Windows)
 |  topics > sessions > talk   |
 +-----------------------------+
            |  starts one process per agent turn
            v
   claude -p  (planner)  --handoff-->  claude -p  (developer)  --> ...
            |
            v
   ~/.agent-dashboard/   roles, settings, logs, work folders
```

## Requirements

| Item | Detail |
|---|---|
| Python | 3.12 or newer |
| Claude Code CLI | `claude` on `PATH`, already logged in |
| OS | Linux, macOS, Windows. CI runs the tests and a real installation on all three (Ubuntu, macOS and Windows runners). Daily use so far has been on Linux only |
| Windows | Use the `claude.exe` from the official installer. npm's `claude.cmd` breaks multi-line arguments; if you must use npm, set `claude_bin` to a command list in `config.yaml` (example in `config.example.yaml`) |
| Optional | MuPDF (`mutool`) to show PDF pages as images. Without it PDFs get a download link |

## Install

```bash
git clone https://github.com/taeckyung/agent-dashboard.git
sudo sh agent-dashboard/install.sh
```

The installer needs Python 3.12 or newer and sets up everything else. Pick the variant for your machine:

| Where | Command | Runs as |
|---|---|---|
| Linux, macOS (recommended) | `sudo sh install.sh` | A new account without admin rights, as a system service |
| Linux, macOS, your own account | `sh install.sh --user-install` | You, as a service of your own |
| Windows | `powershell -ExecutionPolicy Bypass -File install.ps1` | You, started at logon by Task Scheduler |

After any of them the `agent-dashboard` command is on your `PATH` and the dashboard is running.

### What `sudo sh install.sh` does

1. creates an account named `agent-dashboard` that has no password and no admin rights
2. installs the program in `/opt/agent-dashboard`, owned by root, so the agents can run it but cannot change it
3. installs Claude Code and Antigravity CLI (`agy`) for the account if it has none (it asks first, one at a time)
4. registers a system service that runs as that account and starts it
5. runs `claude auth login` so you can sign Claude Code in
6. marks the account's home as trusted in `agy`'s settings, then opens `agy` so you can sign in; it is closed by itself once the sign-in is saved (or after 10 minutes)
7. asks you to set the dashboard password. Until one is set, every account on the machine can open the dashboard

| Option | Meaning |
|---|---|
| `--user NAME` | Use another account name. An existing account that can become root (admin groups, sudoers entries, uid 0) is refused |
| `--port N` | Port to listen on (default 8787) |
| `--host ADDR` | Address to listen on, repeatable. Needs a dashboard password |
| `--yes` | Install Claude Code and Antigravity CLI (`agy`) without asking |
| `--no-login` | Skip the Claude Code and `agy` logins and the password prompt at the end |

The installer stops before changing anything if `/opt` or a folder above it is writable by other accounts, because they could then replace the program.

The agents then work as that account, inside its home folder. They cannot change your own files, and can read them only if your home folder is open to other accounts. Put the projects they should work on where that account can reach them. Why this is the recommended way is explained in [SECURITY.md](SECURITY.md).

### Your own account

`sh install.sh --user-install` (without sudo) and `install.ps1` put the program under your home folder and start it as you. The agents then work directly in your files and have every right your account has. `--port N` and `--host ADDR` work here too (`-Port N` on Windows).

### Update and remove

| Command | What it does |
|---|---|
| `agent-dashboard update` | Your own account: installs again from the checkout you installed from and restarts the service |
| `git pull`, then `sudo sh install.sh` | Dedicated account: installs the new code. The installer copies the checkout to `/opt/agent-dashboard/src`, owned by root, and root never installs from anywhere else |
| `agent-dashboard uninstall` | Removes the service, the command and the program. The data folder stays, and so does the dedicated account |

For the dedicated-account install, uninstall with `sudo agent-dashboard uninstall`. `sh install.sh --uninstall` (with the same `sudo` or `--user-install` as the installation) removes it too.

## First run

Open `http://127.0.0.1:8787`. The first visit goes to `/setup`, which:

1. shows the `claude` it found, its version, and whether it is logged in
2. asks for the default work folder
3. asks for a password (optional on a machine only you use, required for remote access)
4. asks for the language (English or Korean)
5. installs a role set in that language

You do not edit any file by hand. Push notification keys are made on the first start. Everything on the setup page can be changed later under `/settings`, and agents are added, edited and removed under `/roles`.

## Commands

| Command | What it does |
|---|---|
| `agent-dashboard serve [--port 8787] [--host ADDR]` | Start the web server. `--host` can be repeated |
| `agent-dashboard password` | Set or change the login password |
| `agent-dashboard update` | Install again from the same source and restart (see Update and remove) |
| `agent-dashboard uninstall` | Remove the service and the program, keep the data |
| `agent-dashboard slack` | Start the optional Slack front (see below) |

## Using it

A topic groups sessions that share agents and a work folder. A session is one conversation. Type in the box at the bottom of a session:

| You type | What happens |
|---|---|
| a plain message | The lead agent answers first and hands work to others |
| `@developer fix the failing test` | Goes to that agent directly |
| `@all ...` or several `@name`s | Those agents work at the same time |
| `@researcher#1 ... @researcher#2 ...` | Two copies of one agent, each working separately |
| `/plan message` | The agent writes a plan and waits for your approve or reject |
| `/btw question` | A side question, answered in a pane on the right while the work goes on. The answer can read files but cannot change anything, and the agents never see it |
| `/stop` | Stops the running work |
| `/skill-name args` | Runs a Claude Code skill or slash command |
| `/help` | Lists every command, including `/model`, `/effort`, `/cwd`, `/compact`, `/clear`, `/usage` |

The box completes commands after `/` and agent names after `@`.

## Remote access

Without a password the server listens on `127.0.0.1` only and refuses any other `--host`. Set one on the setup page or with `agent-dashboard password` (for the dedicated account: `sudo -u agent-dashboard -H agent-dashboard password`), then restart the service:

| Way in | How |
|---|---|
| Tailscale | Nothing to configure. If `tailscale` is installed, the server also listens on the machine's Tailscale address |
| A specific address | `agent-dashboard serve --host 192.168.0.20` (or `0.0.0.0`) |
| Public internet | Cloudflare Tunnel with Cloudflare Access, set in the `public` block of `config.yaml` |

Steps for each are in [docs/remote-access.md](docs/remote-access.md). Read [SECURITY.md](SECURITY.md) before you open the dashboard to anything beyond your own machine.

## Where things are kept

Everything lives in `~/.agent-dashboard`. With the dedicated account that is `/home/agent-dashboard/.agent-dashboard` on Linux and `/Users/agent-dashboard/.agent-dashboard` on macOS. Set `AGENT_DASHBOARD_HOME` to use another folder.

| Path | Content |
|---|---|
| `settings.json` | What `/setup` and `/settings` saved |
| `auth.json` | Password hash and session signing key |
| `agents.json`, `agents/*.md` | The agents: tools, model, role text |
| `logs/` | One Markdown file per session |
| `work/` | Default work folders and uploaded files |
| `config.yaml` | Optional. See below |

<details>
<summary>config.yaml (optional)</summary>

The setup page covers what most installs need. `config.yaml` holds the rest: handoff limits, the router and summary models, spending caps per agent turn, extra folders the agents may show files from, and the `public` block for Cloudflare Access. Copy [config.example.yaml](config.example.yaml) to `~/.agent-dashboard/config.yaml` and edit it. Every key has a default.

Values saved from the web pages win over the same keys in `config.yaml`. A field left empty on `/settings` falls back to the `config.yaml` value.

</details>

<details>
<summary>Slack front (optional)</summary>

The same agents can also answer in Slack channels. This part is Korean only in v0.1.

```bash
export SLACK_BOT_TOKEN=xoxb-...
export SLACK_APP_TOKEN=xapp-...
agent-dashboard slack
```

The Slack front needs two more packages (`slack-bolt`, `aiohttp`). When they are missing, `agent-dashboard slack` prints the command that adds them to the program's venv.

Create the Slack app from `deploy/slack-manifest.yaml`, and list the member IDs allowed to give orders under `allowed_users` in `config.yaml`. The command exits with a message if either is missing.

</details>

<details>
<summary>Running the tests</summary>

```bash
python -m pip install -e .
for t in install auth setup service i18n bot web; do python tests/test_$t.py; done
```

`tests/test_app_browser.py` drives a real browser and needs `playwright` with Chromium. The tests use a fake `claude`, so they make no model calls.

`sh tests/vm_system_install.sh` runs the system install of this checkout over SSH in a throwaway VM. Run it without `sudo`, from an account that can use `sudo`. It needs `multipass`, and you answer the install's questions and log in.
If your account cannot read the checkout (it is in another account's home), copy it first and run the script in the copy:

```bash
mkdir -p ~/agent-dashboard-vmtest && sudo tar -C /home/alice/agent-dashboard --exclude=.venv --exclude=.claude --exclude=./tests/run -cf - . | tar -C ~/agent-dashboard-vmtest -xf -
```

</details>

## Why it is built this way

| Decision | Reason |
|---|---|
| Runs the `claude` CLI instead of calling an API | The agents get everything your Claude Code already has (login, skills, plugins, MCP servers), and the dashboard stores no API key |
| Standard library HTTP server, server-rendered pages, one plain `app.js` | There is no build step and only three Python dependencies, so the installer needs nothing but Python |
| State in files under one folder | You can read, back up and move it with ordinary tools. Session logs are Markdown |
| Installed by a script, not from PyPI | One command also creates the account and the service, which a package manager cannot do |
| `install.sh` creates a separate account | An agent with `Bash` can do whatever its account can. An account with no admin rights and none of your files limits the damage of a bad command |
| No password means `127.0.0.1` only | An agent can run shell commands, so an open port without a login would give that power to the whole network |
| One server in v0.1 | Connecting agents on several servers is planned next. Process start, stream reading and stop already sit in one module (`runner.py`) for that |

## License

MIT. See [LICENSE](LICENSE).
