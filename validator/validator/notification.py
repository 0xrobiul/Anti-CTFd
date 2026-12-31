import re
from html import escape

# Shared by the CTFd popup and the Discord message
TITLE = "🚨 Flag Sharing Detected!"
FOOTER = "Every team has its own unique flag. Play fair!"

DISCORD_LIMIT = 2000


def _flat(value) -> str:
    return " ".join(str(value or "Unknown").split())


def _html(value) -> str:
    # Team and challenge names are user input and CTFd renders this as HTML
    return escape(_flat(value))


def _discord(value) -> str:
    # Escape markdown, and break up @ so a team name can't ping @everyone
    return re.sub(r"([\\*_~`|<>\[\]()#])", r"\\\1", _flat(value)).replace("@", "@\u200b")


def build_ban_notification(bans) -> str:
    ''' bans: list of (team, challenge, reason). Returns HTML for a CTFd notification '''
    items = "".join(
        f"<li><strong>{_html(team)}</strong> has been <strong>BANNED</strong> "
        f"for {_html(reason)} in <strong><em>{_html(chal)}</em></strong>.</li>"
        for team, chal, reason in dict.fromkeys(bans)
    )
    return f"<ul>{items}</ul><p><em>{FOOTER}</em></p>"


def build_discord_messages(bans) -> list:
    ''' Same text for Discord, split so that no message exceeds its length limit '''
    lines = [
        f"- **{_discord(team)}** has been **BANNED** "
        f"for {_discord(reason)} in ***{_discord(chal)}***."
        for team, chal, reason in dict.fromkeys(bans)
    ]
    messages, current = [], f"### {TITLE}"
    for line in lines + [f"\n*{FOOTER}*"]:
        if len(current) + 1 + len(line) > DISCORD_LIMIT:
            messages.append(current)
            current = line[:DISCORD_LIMIT]
        else:
            current += "\n" + line
    return messages + [current]
