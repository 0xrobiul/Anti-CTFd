"""Generates a unique flag for each team"""
import hashlib
import hmac
import os
import sqlite3
import time

import rstr
from sqlalchemy.exc import IntegrityError

from CTFd.models import Flags, Teams, Users, db
from CTFd.plugins.flags import get_flag_class
from CTFd.utils import get_config, set_config

from .audit import audit
from .lock import file_lock
from .models import ContainerChallengeModel, ContainerFlagModel, ContainerOldFlagModel


class FlagError(Exception):
    pass


def sign_flag_request(chal_id, owner_id) -> str:
    """Token that lets a container request its own team's or player's flag"""
    secret = os.getenv("FLAG_SECRET", "")
    if not secret:
        print("FLAG_SECRET is not set, so containers can't request flags")
        return ""
    return hmac.new(secret.encode(), f"{chal_id}:{owner_id}".encode(), hashlib.sha256).hexdigest()


def valid_token(chal_id, owner_id, token: str) -> bool:
    expected = sign_flag_request(chal_id, owner_id)
    return bool(expected) and hmac.compare_digest(expected.encode(), token.encode())


def owner_column() -> str:
    return "team_id" if get_config("user_mode") == "teams" else "user_id"


def find_issued(chal_id, flag: str):
    """The current or old flag that matches, or None"""
    for Model in (ContainerFlagModel, ContainerOldFlagModel):
        for row in Model.query.filter_by(challenge_id=chal_id, flag=flag):
            # Compare in Python too: MariaDB ignores case
            if row.flag == flag:
                return row
    return None


def is_accepted(chal_id, flag: str, account_id) -> bool:
    """Whether a submission counts as correct for now. Another team's flag does, and check_sharing handles it"""
    issued = find_issued(chal_id, flag)
    if isinstance(issued, ContainerOldFlagModel):
        # A team can't use its own old flag, but sharing it must still be caught
        return account_id is not None and account_id != (issued.team_id or issued.user_id)
    return issued is not None


def retire_flag(issued: ContainerFlagModel):
    """Remember a flag that's about to be replaced or deleted"""
    db.session.add(ContainerOldFlagModel(
        challenge_id=issued.challenge_id, team_id=issued.team_id, user_id=issued.user_id,
        flag=issued.flag, created_at=issued.created_at, retired_at=int(time.time())))


def generate_flag(chal_id) -> str:
    """Make a new flag from the challenge's regex flag"""
    regex = Flags.query.filter_by(challenge_id=chal_id, type="regex").order_by(Flags.id).first()
    if regex is None:
        raise FlagError("Challenge does not have a regex flag")
    for _ in range(100):
        flag = rstr.xeger(regex.content)
        # Players' submissions are stripped, so a flag with outer spaces could never be submitted
        if flag == flag.strip() and get_flag_class("regex").compare(regex, flag) and find_issued(chal_id, flag) is None:
            return flag
    raise FlagError("Could not generate a unique flag. The regex needs a longer random part")


def get_or_create_flag(chal_id: int, owner_id: int) -> str:
    # One at a time per challenge, so two teams can't be given the same flag
    with file_lock(f"flag-{chal_id}", FlagError("Too many requests. Please try again")):
        db.session.rollback()  # See what the previous request saved
        return _get_or_create_flag(chal_id, owner_id)


def _get_or_create_flag(chal_id, owner_id):
    column = owner_column()
    query = ContainerFlagModel.query.filter_by(challenge_id=chal_id, **{column: owner_id})
    existing = query.first()
    if existing:
        return existing.flag

    challenge = ContainerChallengeModel.query.filter_by(id=chal_id).first()
    if challenge is None:
        raise FlagError("Challenge does not exist")
    owner = (Teams if column == "team_id" else Users).query.filter_by(id=owner_id).first()
    if owner is None:
        raise FlagError("Team does not exist")

    flag = generate_flag(chal_id)
    db.session.add(ContainerFlagModel(
        challenge_id=chal_id, flag=flag, created_at=int(time.time()), **{column: owner_id}))
    audit("Flag issued", f"{owner.name}, {challenge.name}: {flag}", by_admin=False)
    try:
        db.session.commit()
    except IntegrityError:
        # Another request made this team's flag at the same moment
        db.session.rollback()
        existing = query.first()
        if existing is None:
            raise FlagError("Could not save the flag")
        return existing.flag
    return flag


def import_old_flags(app):
    """Import the flags of the separate validator that Anti-CTFd used before v1.1.0, once"""
    path = os.path.join(os.path.dirname(app.root_path), "validator", "flags.db")
    if not os.path.isfile(path) or get_config("container_flags_imported"):
        return
    try:
        old = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
        columns = [column[1] for column in old.execute("PRAGMA table_info(flags)")]
        created = "created_at" if "created_at" in columns else "NULL"
        rows = old.execute(f"SELECT flag, team_id, chal_id, {created} FROM flags ORDER BY id").fetchall()
        old.close()

        challenges = {str(i) for i, in db.session.query(ContainerChallengeModel.id)}
        teams = {str(i) for i, in db.session.query(Teams.id)}
        seen = {(str(f.challenge_id), str(f.team_id)) for f in ContainerFlagModel.query}
        imported = 0
        for flag, team_id, chal_id, created_at in rows:
            if chal_id in challenges and team_id in teams and (chal_id, team_id) not in seen:
                seen.add((chal_id, team_id))
                db.session.add(ContainerFlagModel(
                    challenge_id=int(chal_id), team_id=int(team_id), flag=flag, created_at=created_at))
                imported += 1
        db.session.commit()
        set_config("container_flags_imported", True)
        print(f"Imported {imported} of {len(rows)} flags from the old flag validator. "
              "The rest belong to deleted challenges or teams")
    except Exception as e:
        db.session.rollback()
        print(f"Could not import the flags from {path}: {e!r}")
