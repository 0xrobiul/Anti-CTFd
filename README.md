# ![Anti-CTFd](docs/banner.svg)

[![CTFd 3.8.9](https://img.shields.io/badge/CTFd-3.8.9-blue)](https://github.com/CTFd/CTFd/releases/tag/3.8.9)

A modified version of [CTFd](https://github.com/CTFd/CTFd) with custom options: unique flags per team, automatic flag sharing detection, Discord verification, per-team challenge containers and the Attack Path theme.

Modified by [0xRobiul](https://0xrobiul.me). Based on CTFd 3.8.9. Anti-CTFd is not affiliated with or endorsed by CTFd.

## What's added

| Component | Location | What it does |
|---|---|---|
| **Discord verify** | `discordverify/` | Discord bot that verifies players with their CTFd access token |
| **Containers plugin** | `CTFd/plugins/containers/` | Starts a separate Docker container for each team's challenge, generates a unique flag for each team, and bans teams that share flags |
| **Attack Path theme** | `CTFd/themes/attackpath/` | Animated theme, used by default on new installs |

Tokens go in `.env`, and all other settings are in `docker-compose.yml`.

### Discord verify

Players run `/verify` with their CTFd access token. The bot changes their nickname to their CTFd username and gives them the `Verified` role.

The token isn't stored, but it gives full access to the player's account. Ask players to create one only for this, with a short expiry, and to delete it after verifying. The bot reminds them.

### Attack Path theme

New installs use [Attack Path](https://github.com/0xrobiul/ctfd-theme-attackpath) by default: an animated theme with a challenge map, a live scoreboard and a countdown page. Change its colors and animations in **Config → Theme → Theme Settings**, or choose `core` there to use CTFd's own theme. Existing installs keep the theme they use now.

The included nginx config compresses CSS, JavaScript, JSON and SVG files, so pages load faster.

### Containers plugin

- Adds a `container` challenge type with dynamic scoring.
- Players can start, extend and terminate their own instance.
- Containers expire automatically and have memory and CPU limits.
- Admins can limit how many containers each team, or each player in User Mode, runs at once. The default is 4. Change it at `/containers/settings`.
- Admins can manage running containers at `/containers/dashboard`.

#### Unique flags and bans

- Generates each team's flag from the challenge's **regex** flag, and stores it in CTFd's database.
- Only gives a container its own team's flag, using a signed token.
- Checks each correct submission right away, in both Team Mode and User Mode.
- Bans both teams when one submits the other's flag, after an admin's review or automatically.
- Counts a flag that was never generated, such as one with a typo, as incorrect instead of banning the team.
- Removes the points from the team that submitted the shared flag, then announces the ban in CTFd and on Discord:

> **🚨 Flag Sharing Detected!**
> - **team2** has been **BANNED** for sharing its flag in ***TESTCHALL***.
> - **team1** has been **BANNED** for submitting team2's flag in ***TESTCHALL***.
>
> *Every team has its own unique flag. Play fair!*

#### Managing flags

The Containers page (`/containers/dashboard`) has one row per team and challenge, with its flag, the time the flag was generated and its instance. You can search, sort, and copy flags. Tick one or more rows, then click an action:

- **Regenerate:** replaces the flag right away. If the team has a running instance, it's replaced with a fresh one that has the new flag. Its port changes.
- **Stop:** stops the instance and keeps the flag.
- **Delete:** removes the flag and the team's running instance. The team gets a new flag the next time it starts the challenge.

After regenerating or deleting, the team's old flag no longer works for that team, and a team that already solved the challenge keeps its solve. Old flags are remembered: if another team submits one, it's handled as flag sharing.

#### Flag sharing and audit log

- **Flag sharing** (`/containers/cheating`) lists every case with its evidence: the flag, its owner, the team and player who submitted it, their IP and the time. Admins can ban or dismiss cases here.
- **Audit log** (`/containers/audit`) records issued, regenerated and deleted flags, stopped containers, detected sharing, bans, unbans, dismissals and changed settings, with who did it and when. Entries can't be edited or deleted in CTFd.

Both keep their records when a team or submission is deleted. Bans made by hand on CTFd's own team pages aren't recorded.

#### Changes made for Anti-CTFd

- **Signed flag requests:** each container gets a token that only works for its own team and challenge.
- **Works out of the box:** connects to the local Docker socket by default, with default expiry, memory and CPU limits.
- **Separated containers:** challenge containers run on their own Docker network and can't reach each other.
- **Same access rules as CTFd:** players can't start hidden or locked challenges, or ones whose prerequisites aren't met.
- **Hostname from `.env`:** set once with `CHALLENGE_HOST`.
- **Live countdown:** players see the time left in minutes and seconds.
- **Clearer buttons and messages** for starting, extending and terminating an instance.

## How flags are validated

Flags are generated, stored and checked on the server. They are never built into a challenge image.

### Issuing a flag

1. A team starts an instance, and the containers plugin passes the container a `FLAG_TOKEN`. This is an HMAC-SHA256 signature of the challenge and team ID, made with `FLAG_SECRET`.
2. When the container starts, it sends the token to CTFd's `/flag` endpoint to request its flag.
3. The plugin checks the signature. A request for another team or challenge is refused.
4. On a team's first request, the plugin generates a random flag from the challenge's regex and stores it with the team and challenge ID. Later requests return the same flag.

`FLAG_SECRET` stays on the server and is never passed to a challenge container.

### Checking a submission

| Submitted flag | Result |
|---|---|
| The team's own flag | Correct |
| Never issued, such as a typo, even if it matches the regex | Incorrect, no ban |
| The team's own old flag, replaced or deleted by an admin | Incorrect, no ban |
| Issued to another team, including old flags | Correct at first, then **both teams are banned** or an admin decides |

Issued flags stay valid if the challenge's regex is edited later. Only `container` challenges are checked. All other challenge types work as in standard CTFd.

### Handling bans

Right after each correct submission, the plugin looks up which team the flag was issued to. There's no timer. All solves are also checked once when CTFd starts, in case it was stopped in the middle of a check. If a flag belongs to another team, the case is recorded as evidence. What happens next depends on the setting at `/containers/settings`:

- **Automatic:** both teams are banned right away.
- **Manual** (default): nobody is banned or notified, and the solve stays. The Containers page shows that a case is waiting, and an admin bans or dismisses it. A dismissed case isn't reported again.

Manual is the safer choice. A shared flag proves whose flag it was, but not how the other team got it. Instances have no login, so someone who finds another team's port can solve the challenge there and take its flag.

When teams are banned:

1. The team that owns the flag and the team that submitted it are both banned, even if the owner never submitted it.
2. The solve of the team that submitted the shared flag is deleted. The owner keeps its own solve, so its points come back if an admin unbans it.
3. The ban is announced in CTFd and on Discord.

A shared flag is accepted at first, and an automatic ban follows within seconds. Only exact flags are compared, so teams with similar or identical solutions aren't affected. Admins can unban a team in the admin panel.

## Setup

You need Docker with Docker Compose. Both **Team Mode** and **User Mode** work; in User Mode, each user gets their own flag.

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
| `DISCORD_WEBHOOK_URL` | Webhook for ban announcements |
| `DISCORD_BOT_TOKEN` | Discord bot token |
| `SECRET_KEY` | Long random value, for example from `openssl rand -hex 32`. Keeps players logged in when CTFd restarts |
| `FLAG_SECRET` | Another long random value |
| `CHALLENGE_HOST` | Public IP or domain players use to reach challenge containers |

> **Warning:** never commit `.env`. It's already in `.gitignore`.

### 5. Start it

```bash
docker compose up -d --build
```

Open `http://localhost` and finish the CTFd setup.

### 6. Check the container settings

The plugin connects to the local Docker socket by default. You can change these at `/containers/settings`:

| Setting | Default |
|---|---|
| Base URL | `unix://var/run/docker.sock` |
| Hostname | `CHALLENGE_HOST` from `.env` |
| Expiration | 30 minutes |
| Memory / CPU per container | 512 MB / 0.5 CPU |
| When a team submits another team's flag | Automatic ban |

For a public event, set `CHALLENGE_HOST` to your public IP or domain without `http://`, and allow Docker's published ports (usually 32768 and up) through your firewall. A Hostname saved in the admin panel overrides it. The other defaults are in `CTFd/plugins/containers/settings.json`.

## Creating a challenge with unique flags

See the full guide in [docs/CHALLENGES.md](docs/CHALLENGES.md), and the working example in [examples/demo-challenge](examples/demo-challenge). In short:

1. Have the image fetch its flag when it starts. The plugin passes `CHALLENGE_ID`, `ACCOUNT_ID`, `USER_ID` and `FLAG_TOKEN` to each container. `ACCOUNT_ID` is the team's ID, or the player's ID in User Mode:

   ```bash
   curl -s "${FLAG_SERVER:-http://172.17.0.1:9512}/flag?chal_id=$CHALLENGE_ID&account_id=$ACCOUNT_ID&token=$FLAG_TOKEN" > /flag.txt
   ```

2. Build the image on the Docker host.
3. In the admin panel, create a challenge of type `container` and select the image. **Decay Limit** can't be `0`.
4. Add a flag of type **regex**, for example `CTF\{example_[0-9a-zA-Z]{12}\}`. The random part must be long enough to be unique for each team.

Test it with two teams before the event. Submitting the same flag from both should ban both.

> **Warning:** a container challenge with a regex flag must get its flag from CTFd. If the flag is hardcoded in the image, **every submission is incorrect**. Use a static flag for those.

## Updating from v1.0.x

The flag validator is now part of the containers plugin. **Update your challenge images too:** `TEAM_ID` is now `ACCOUNT_ID`, because it's the player's ID in User Mode. In each challenge's entrypoint, replace `team_id=$TEAM_ID` with `account_id=$ACCOUNT_ID`, then rebuild the image. Until then, new instances can't get their flag.

```bash
docker compose down
git pull
docker compose up -d --build
```

Flags from `validator/flags.db` are imported into CTFd's database at the first start. You can then remove `CTFD_ADMIN_TOKEN` from `.env` and delete that access token in CTFd.

Also check these:

- **Bans are now manual by default.** To keep banning teams automatically, change it at `/containers/settings`.
- **Add `SECRET_KEY` to `.env`**, so restarts don't log players out. See [Add your tokens](#4-add-your-tokens).

## Using a remote Docker host

Challenge containers can run on a different machine than CTFd. That machine needs Docker, and a user that can run `docker` without `sudo`.

1. Create an SSH key for CTFd in the Anti-CTFd folder, and allow it on the Docker host:

   ```bash
   mkdir -p .data/ssh
   ssh-keygen -t ed25519 -N '' -f .data/ssh/id_ed25519
   ssh-copy-id -i .data/ssh/id_ed25519.pub user@docker-host
   ssh-keyscan docker-host > .data/ssh/known_hosts
   sudo chown -R 1001:1001 .data/ssh
   ```

   Use the same host name or IP everywhere. Anyone with this key controls Docker on that machine, so keep it private.

2. In `docker-compose.yml`, uncomment the `.data/ssh` line under `ctfd` → `volumes`.
3. In `.env`, set `CHALLENGE_HOST` to the Docker host's public IP or domain, and `FLAG_SERVER` to an address where the Docker host can reach CTFd, such as `https://ctf.example.com`. Then run `docker compose up -d`.
4. Build the challenge images on the Docker host. Their entrypoints must use `FLAG_SERVER`, as in the [demo challenge](examples/demo-challenge/src/docker-entrypoint.sh).
5. At `/containers/settings`, set **Base URL** to `ssh://user@docker-host`.

## Security notes

- **Keep `SECRET_KEY` private.** Anyone who has it can forge logins. Changing it logs everyone out.
- **Keep `FLAG_SECRET` private.** Anyone who has it can request any team's flag. Never pass it to a challenge container.
- **Docker socket access is effectively root access to the host.** For public events, run challenge containers on a [separate machine](#using-a-remote-docker-host).
- **Change the default database passwords** in `docker-compose.yml` before the first start.

## Troubleshooting

View a service's logs:

```bash
docker compose logs -f ctfd   # or discordverify, nginx
```

| Problem | Fix |
|---|---|
| Changed values aren't applied | Run `docker compose up -d`; `docker compose restart` doesn't reload `.env` or `docker-compose.yml` |
| The plugin can't connect to Docker | Check that `group_add` matches your Docker group ID |
| `/verify` reports a permission error | Move the bot's role higher. Bots can't rename the server owner |
| `ctfd` can't bind to `172.17.0.1` | Your Docker bridge uses another IP. Check it with `ip addr show docker0` |
| `ctfd` can't bind to port `9512` | The old `flagvalidator` is still running. Run `docker compose up -d --remove-orphans` |

## CTFd features and documentation

All standard CTFd features are still available, including dynamic scoring, hints, team management, scoreboards, themes and plugins. See the [CTFd documentation](https://docs.ctfd.io/).

## Credits

Modified and maintained by **0xRobiul**: [0xrobiul.me](https://0xrobiul.me) · [GitHub](https://github.com/0xRobiul/Anti-CTFd)

Anti-CTFd is built on [CTFd](https://github.com/CTFd/CTFd), which is licensed under the [Apache License 2.0](LICENSE).

### Reference projects

The ideas behind these features come from other projects:

| Concept | Reference | How it's used here |
|---|---|---|
| A separate container for each team | [phannhat17/CTFd-Docker-Plugin](https://github.com/phannhat17/CTFd-Docker-Plugin), a fork of [andyjsmith/CTFd-Docker-Plugin](https://github.com/andyjsmith/CTFd-Docker-Plugin), through [TheFlash2k/containers](https://github.com/TheFlash2k/containers) | Concept and starting point. The containers plugin includes modified code from it, under the [MIT License](CTFd/plugins/containers/LICENSE) |
| Unique flags and bans for flag sharing | [TheFlash2k/CTFd-Flag-Validator](https://github.com/TheFlash2k/CTFd-Flag-Validator) | Concept only. Anti-CTFd has its own implementation inside the containers plugin |

The [Attack Path theme](CTFd/themes/attackpath) is made by 0xRobiul and based on the CTFd core theme, under the [Apache License 2.0](CTFd/themes/attackpath/LICENSE).

CTFd credits:

- Logo by [Laura Barbera](http://www.laurabb.com/)
- Theme by [Christopher Thompson](https://github.com/breadchris)
- Notification Sound by [Terrence Martin](https://soundcloud.com/tj-martin-composer)
