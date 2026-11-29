# Remote access

> TL;DR: Set a password, restart, and use Tailscale if you can. Use Cloudflare Tunnel with Cloudflare Access when you need a public address or HTTPS for the installed app and push notifications.

Read [SECURITY.md](../SECURITY.md) first. Access to the dashboard is shell access to the server.

## Which way to choose

| | Tailscale | `--host` on a LAN | Cloudflare Tunnel + Access |
|---|---|---|---|
| Who can reach it | Devices in your tailnet | Anyone on that network | Anyone on the internet who passes Access |
| Setup in the dashboard | None | One flag | `public` block in `config.yaml` |
| HTTPS | No (plain HTTP inside the tailnet) | No | Yes |
| Install as an app, push notifications | No: browsers require HTTPS for both | No | Yes |
| Open port on the server | Tailscale address only | The address you give | None (the tunnel connects outward) |

## Step 0: set a password

Without a password the server listens on `127.0.0.1` only and refuses to start with any other `--host`.

```bash
agent-dashboard password
```

You can also set it on `/setup` or `/settings`. Either way, restart the server afterwards: it picks the addresses to listen on when it starts.

```bash
sudo systemctl restart agent-dashboard       # Linux, dedicated account
systemctl --user restart agent-dashboard     # Linux, your own account
```

With the dedicated account, run the password command as that account: `sudo -u agent-dashboard -H agent-dashboard password`.

## Tailscale

Install Tailscale on the server and on the device you browse from, and sign both in to the same tailnet. Start the dashboard with no `--host`:

```bash
agent-dashboard serve
# web on http://127.0.0.1:8787 and http://100.101.102.103:8787
```

Open the Tailscale address or the machine's tailnet name, for example `http://homeserver:8787` or `http://homeserver.tail1234.ts.net:8787`. The server answers only to those names, its own hostname and `localhost`.

If `tailscale` is not installed, the server stays on `127.0.0.1` and says so in its start line.

## A specific address

Give the addresses to the installer. Running it again restarts the service on the new addresses:

```bash
sudo sh install.sh --host 127.0.0.1 --host 192.168.0.20            # dedicated account
sh install.sh --user-install --host 127.0.0.1 --host 192.168.0.20  # your own account
```

To try it once without a service: `agent-dashboard serve --host 127.0.0.1 --host 192.168.0.20`.

When you pass `--host`, the server listens on exactly the addresses you list, so include `127.0.0.1` if you still want it. `--host 0.0.0.0` listens on every address and accepts any host name; the login is then the only check.

The connection is plain HTTP. Use this on a network you trust, or put a TLS reverse proxy in front.

## Cloudflare Tunnel with Cloudflare Access

Cloudflare Access shows its own login before a request reaches your server, and the dashboard verifies the signed token Access attaches to each request. Requests without a valid token for an allowed e-mail address get a 403.

```
 browser --> Cloudflare Access login --> Cloudflare Tunnel --> cloudflared on the server --> 127.0.0.1:8788
```

You need a domain on Cloudflare. The example uses `agents.example.com`.

### 1. Create the tunnel

On the server:

```bash
cloudflared tunnel login
cloudflared tunnel create agents
cloudflared tunnel route dns agents agents.example.com
```

`~/.cloudflared/config.yml`:

```yaml
tunnel: agents
credentials-file: /home/alice/.cloudflared/<tunnel-id>.json
ingress:
  - hostname: agents.example.com
    service: http://127.0.0.1:8788
  - service: http_status:404
```

The tunnel must point to port 8788, the public listener. Port 8787 is the private listener and does not check Access tokens.

### 2. Create the Access application

In the Cloudflare Zero Trust dashboard, add a self-hosted application for `agents.example.com` with a policy that allows only your e-mail addresses. Note two values:

- the team name, the first part of `<team>.cloudflareaccess.com`
- the Application Audience (AUD) Tag of the application

### 3. Tell the dashboard

`config.yaml` in the data folder (`~/.agent-dashboard/` of the account the dashboard runs as):

```yaml
public:
  host: agents.example.com
  team: myteam
  aud: 0123abcd...            # the AUD tag
  emails:
    - alice@example.com
```

All four keys are required. If one is missing, the public listener is not opened.

### 4. Restart and check

```bash
sudo systemctl restart agent-dashboard   # or: systemctl --user restart agent-dashboard
cloudflared tunnel run agents
```

The start line should read `public door for agents.example.com on 127.0.0.1:8788, login required`. Open `https://agents.example.com`: Cloudflare asks you to log in, then the dashboard asks for its own password if one is set.

<details>
<summary>Troubleshooting</summary>

| Symptom | Cause |
|---|---|
| Start line says `public door closed (config.yaml: public)` | One of `host`, `team`, `aud`, `emails` is missing |
| 403 after the Cloudflare login | The server log has a line starting `public door refused` with the reason: wrong AUD, an e-mail not in `emails`, or a host name other than `public.host` |
| 403 on every request | The tunnel points to 8787 instead of 8788, or no Access application covers the hostname, so requests arrive without a token |
| Refuses to start with `--host` | No password is set. Run `agent-dashboard password` |

</details>

<details>
<summary>Other public keys</summary>

| Key | Default | Use |
|---|---|---|
| `public.port` | `8788` | Port of the public listener on `127.0.0.1` |
| `public.issuers` | none | Extra token issuers to accept, for example the team's address before a rename |

</details>
