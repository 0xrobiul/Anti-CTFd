# Creating challenges

How to make a challenge where every team gets its own container and its own flag.

The example used here is [`examples/demo-challenge`](../examples/demo-challenge): the player connects with `nc` and runs `cat flag.txt`. Copy it as a starting point.

## How it works

1. A player clicks **Fetch Instance!** and the containers plugin starts a container for their team.
2. The plugin passes `CHALLENGE_ID`, `ACCOUNT_ID`, `USER_ID` and `FLAG_TOKEN` to the container. `ACCOUNT_ID` is the team's ID, or the player's ID in User Mode, so the same image works in both.
3. The container's entrypoint asks CTFd for that team's flag and saves it. `FLAG_TOKEN` is signed for that team and challenge, so it can't be used to get another team's flag.
4. The player solves the challenge and submits the flag.
5. The plugin checks who the flag was generated for. If it belongs to another team, the case waits for an admin to review it, or both teams are banned right away if bans are set to automatic.

## Folder structure

```
demo-challenge/
├── challenge.yml              # Challenge details to enter in CTFd
├── src/
│   ├── Dockerfile
│   ├── docker-build.sh        # Builds the image
│   ├── docker-entrypoint.sh   # Fetches the flag, then starts the challenge
│   └── shell.sh               # The challenge itself
└── writeup/
    └── WRITEUP.md             # Solution, not for players
```

## Try the demo

### 1. Build the image

Run this on the machine where challenge containers will run:

```bash
./examples/demo-challenge/src/docker-build.sh
```

### 2. Create the challenge

In the admin panel, go to **Challenges**, create a new one, choose the type **container** and enter the values from [`challenge.yml`](../examples/demo-challenge/challenge.yml):

| Field | Value |
|---|---|
| Name / Category | `Cat the Flag` / `Misc` |
| Initial Value | `100` |
| Decay Limit | `10` (can't be `0`) |
| Minimum Value | `50` |
| Image | `demo_challenge:latest` |
| Connect type | `TCP` |
| Port | `1337` |
| Command / Volumes | leave blank |

### 3. Add the flag

Add a flag of type **regex**:

```
CTF\{w3lc0me_t0_ant1_ctfd_[0-9a-zA-Z]{12}\}
```

The plugin turns this into a real flag for each team, such as `CTF{w3lc0me_t0_ant1_ctfd_FAVaXUOPEFsb}`.

### 4. Test it

1. Make the challenge visible, then start an instance from a test team.
2. Connect with the command shown and run `cat flag.txt`.
3. Submit the flag. It should be accepted, and the team should not be banned.
4. Submit the same flag from a second test team. The case should appear at `/containers/cheating`, or both teams should be banned if bans are automatic.

Unban the test teams in the admin panel afterwards.

## Make your own

1. Copy `examples/demo-challenge` and replace `shell.sh` with your challenge.
2. In `docker-entrypoint.sh`:
   - Set `FLAG_PREFIX` to match the start of your flag, for example `AOFCTF`.
   - Set `FLAG_FILE` to where the flag should be saved.
   - Replace the last line with the command that starts your challenge.
3. Update the `Dockerfile` and its port.
4. Change the image name in `docker-build.sh`.
5. Update `challenge.yml`, and create the challenge in CTFd with the same values.

For a website, use the connect type `Web` instead of `TCP`. Players then get an `http://` link.

## Rules to follow

- **Always get the flag from CTFd.** If a container challenge has a regex flag but a hardcoded flag in the image, every submission is incorrect.
- **Escape `{` and `}`** around the flag as `\{` and `\}`.
- **Keep the random part long**, at least 10 characters, so flags are unique and can't be guessed.
- **Changing the regex only affects new flags.** Teams that already started the challenge keep their flag, and it stays valid. To give them a flag in the new format, regenerate it at `/containers/dashboard`.
- **Run the challenge as an unprivileged user** and make the flag file read-only.
- **Use a static flag** for challenges without a container.

Players who can run commands can see their own `FLAG_TOKEN`. That's fine: it only returns the flag their team already has.

## Troubleshooting

| Problem | Fix |
|---|---|
| `flag.txt` says "Could not get your flag" | Check that the entrypoint sends `token=$FLAG_TOKEN`, the challenge has a **regex** flag, and `FLAG_PREFIX` matches it |
| The image isn't in the list | Build it on the Docker host that the plugin is connected to |
| "Could not get port" | The container stopped right after starting. Run the image by hand to see the error |
| Players can't connect | Set `CHALLENGE_HOST` in `.env` to your public IP or domain, and allow Docker's ports through the firewall |
