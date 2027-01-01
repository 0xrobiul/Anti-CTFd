# ![Anti-CTFd](docs/banner.svg)

[![CTFd 3.8.9](https://img.shields.io/badge/CTFd-3.8.9-blue)](https://github.com/CTFd/CTFd/releases/tag/3.8.9)

A modified version of [CTFd](https://github.com/CTFd/CTFd) with custom options: unique flags per team, automatic flag sharing detection, Discord verification and per-team challenge containers.

Modified by [0xRobiul](https://0xrobiul.me). Based on CTFd 3.8.9. Anti-CTFd is not affiliated with or endorsed by CTFd.

## What's added

| Component | Location | What it does |
|---|---|---|
| **Flag validator** | `validator/` | Generates a unique flag for each team, and bans teams that share flags |
| **Discord verify** | `discordverify/` | Discord bot that verifies players with their CTFd access token |
| **Containers plugin** | `CTFd/plugins/containers/` | Starts a separate Docker container for each team's challenge |

Tokens go in `.env`, and all other settings are in `docker-compose.yml`.

### Flag validator

- Generates each team's flag from the challenge's **regex** flag.
- Only gives a container its own team's flag, using a signed token.
- Checks correct submissions every `VERIFICATION_DELAY` minutes.
- Bans both teams when one submits the other's flag.
- Counts a flag that was never generated, such as one with a typo, as incorrect instead of banning the team.
- Deletes the offending submissions, then announces the ban in CTFd and on Discord:

> **🚨 Flag Sharing Detected!**
> - **team2** has been **BANNED** for sharing its flag in ***TESTCHALL***.
> - **team1** has been **BANNED** for submitting team2's flag in ***TESTCHALL***.
>
> *Every team has its own unique flag. Play fair!*

### Discord verify

Players run `/verify` with their CTFd access token. The bot changes their nickname to their CTFd username and gives them the `Verified` role.

### Containers plugin

- Adds a `container` challenge type with dynamic scoring.
- Players can start, extend and terminate their own instance.
- Containers expire automatically and have memory and CPU limits.
- Admins can manage running containers at `/containers/dashboard`.

Changes made for Anti-CTFd:

- **Signed flag requests:** each container gets a token that only works for its own team and challenge.
- **Works out of the box:** connects to the local Docker socket by default, with default expiry, memory and CPU limits.
- **Hostname from `.env`:** set once with `CHALLENGE_HOST`.
- **Live countdown:** players see the time left in minutes and seconds.
- **Clearer buttons and messages** for starting, extending and terminating an instance.

## Setup

You need Docker with Docker Compose, and a CTF running in **Team Mode** (the flag validator doesn't support User Mode).

### 1. Get the code

```bash
git clone https://github.com/0xRobiul/Anti-CTFd.git
cd Anti-CTFd
```

### 2. Set the Docker group

The containers plugin needs access to the Docker socket. Find your Docker group ID:

```bash
getent group docker | cut -d: -f3
```

Set it under `ctfd` → `group_add` in `docker-compose.yml`.

### 3. Create the Discord bot and webhook

1. Create a bot in the [Discord Developer Portal](https://discord.com/developers/applications) and turn on **Server Members Intent**.
2. Invite it with the `bot` and `applications.commands` scopes, and the **Manage Nicknames** and **Manage Roles** permissions.
3. Create a role named exactly `Verified`, and move the bot's role above it and above your members' roles.
4. Create a webhook in the channel where bans should be announced.

### 4. Add your tokens

```bash
cp .env.example .env
```

Fill in `.env`:

| Variable | Value |
|---|---|
| `CTFD_ADMIN_TOKEN` | CTFd admin access token (added in step 6) |
| `DISCORD_WEBHOOK_URL` | Webhook for ban announcements |
| `DISCORD_BOT_TOKEN` | Discord bot token |
| `FLAG_SECRET` | Long random value, for example from `openssl rand -hex 32` |
| `CHALLENGE_HOST` | Public IP or domain players use to reach challenge containers |

To change how often flags are checked, set `VERIFICATION_DELAY` (in minutes) in `docker-compose.yml`.

> **Warning:** never commit `.env`. It's already in `.gitignore`.

### 5. Start it

```bash
docker compose up -d --build
```

Open `http://localhost` and finish the CTFd setup, choosing **Team Mode**.

### 6. Add the admin token

Create an access token in your admin account's settings, set it as `CTFD_ADMIN_TOKEN` in `.env`, then apply it:

```bash
docker compose up -d
```

Until this is done, `flagvalidator` logs errors that you can ignore.

### 7. Check the container settings

The plugin connects to the local Docker socket by default. You can change these at `/containers/settings`:

| Setting | Default |
|---|---|
| Base URL | `unix://var/run/docker.sock` |
| Hostname | `CHALLENGE_HOST` from `.env` |
| Expiration | 30 minutes |
| Memory / CPU per container | 512 MB / 0.5 CPU |

For a public event, set `CHALLENGE_HOST` to your public IP or domain without `http://`, and allow Docker's published ports (usually 32768 and up) through your firewall. A Hostname saved in the admin panel overrides it. The other defaults are in `CTFd/plugins/containers/settings.json`.

## Creating a challenge with unique flags

See the full guide in [docs/CHALLENGES.md](docs/CHALLENGES.md), and the working example in [examples/demo-challenge](examples/demo-challenge). In short:

1. Have the image fetch its flag when it starts. The plugin passes `CHALLENGE_ID`, `TEAM_ID`, `USER_ID` and `FLAG_TOKEN` to each container:

   ```bash
   curl -s "http://172.17.0.1:9512/flag?chal_id=$CHALLENGE_ID&team_id=$TEAM_ID&token=$FLAG_TOKEN" > /flag.txt
   ```

2. Build the image on the Docker host.
3. In the admin panel, create a challenge of type `container` and select the image. **Decay Limit** can't be `0`.
4. Add a flag of type **regex**, for example `CTF\{example_[0-9a-zA-Z]{12}\}`. The random part must be long enough to be unique for each team.

Test it with two teams before the event. Submitting the same flag from both should ban both.

> **Warning:** every challenge with a regex flag is checked. If its flag doesn't come from the validator, **every solve is marked as incorrect**. Use static flags for all other challenges.

> **Warning:** don't delete `validator/flags.db` during an event. Solves with flags it no longer knows would be marked as incorrect.

## Security notes

- **Keep `FLAG_SECRET` private.** Anyone who has it can request any team's flag. Never pass it to a challenge container.
- **Docker socket access is effectively root access to the host.** For public events, run challenge containers on a separate machine by setting the plugin's Base URL to `ssh://user@host`.
- **Change the default database passwords** in `docker-compose.yml` before the first start.

## Troubleshooting

View a service's logs:

```bash
docker compose logs -f flagvalidator   # or discordverify, ctfd, nginx
```

| Problem | Fix |
|---|---|
| Changed values aren't applied | Run `docker compose up -d`; `docker compose restart` doesn't reload `.env` or `docker-compose.yml` |
| The plugin can't connect to Docker | Check that `group_add` matches your Docker group ID |
| `/verify` reports a permission error | Move the bot's role higher. Bots can't rename the server owner |
| `flagvalidator` can't bind to `172.17.0.1` | Your Docker bridge uses another IP. Check it with `ip addr show docker0` |

## CTFd features and documentation

All standard CTFd features are still available, including dynamic scoring, hints, team management, scoreboards, themes and plugins. See the [CTFd documentation](https://docs.ctfd.io/).

## Credits

Modified and maintained by **0xRobiul**: [0xrobiul.me](https://0xrobiul.me) · [GitHub](https://github.com/0xRobiul/Anti-CTFd)

Anti-CTFd is built on [CTFd](https://github.com/CTFd/CTFd), which is licensed under the [Apache License 2.0](LICENSE).

It also includes modified versions of these projects:

| Component | Based on | License |
|---|---|---|
| Containers plugin | [phannhat17/CTFd-Docker-Plugin](https://github.com/phannhat17/CTFd-Docker-Plugin), a fork of [andyjsmith/CTFd-Docker-Plugin](https://github.com/andyjsmith/CTFd-Docker-Plugin), through [TheFlash2k/containers](https://github.com/TheFlash2k/containers), with modifications by 0xRobiul: signed flag requests, default settings, `.env` hostname and a live countdown | [MIT](CTFd/plugins/containers/LICENSE) |
| Flag validator | [TheFlash2k/CTFd-Flag-Validator](https://github.com/TheFlash2k/CTFd-Flag-Validator), with modifications by 0xRobiul: signed flag requests, new ban messages and fixes | No license published by the original author |

CTFd credits:

- Logo by [Laura Barbera](http://www.laurabb.com/)
- Theme by [Christopher Thompson](https://github.com/breadchris)
- Notification Sound by [Terrence Martin](https://soundcloud.com/tj-martin-composer)
