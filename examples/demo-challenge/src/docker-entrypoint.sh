#!/bin/bash
# Fetches the unique flag of this team or player from CTFd, then starts the challenge.
# CHALLENGE_ID, ACCOUNT_ID and FLAG_TOKEN are set by the containers plugin.

FLAG_PREFIX="CTF"
FLAG_SERVER="${FLAG_SERVER:-http://172.17.0.1:9512}"
FLAG_FILE="/challenge/flag.txt"

get_flag() {
    # CTFd reports problems as plain text, so only accept a real flag
    wget -T 5 -qO- "$FLAG_SERVER/flag?chal_id=$CHALLENGE_ID&account_id=$ACCOUNT_ID&token=$FLAG_TOKEN" | grep -oE "^$FLAG_PREFIX\{.*\}$"
}

for _ in 1 2 3 4 5; do
    flag=$(get_flag) && break
    sleep 1
done

echo "${flag:-Could not get your flag. Please contact an admin.}" > "$FLAG_FILE"
chmod 444 "$FLAG_FILE"
unset flag

# Every connection gets its own shell, running as the unprivileged "ctf" user
exec socat -T 600 TCP-LISTEN:1337,reuseaddr,fork EXEC:/challenge/shell.sh,stderr,su=ctf
