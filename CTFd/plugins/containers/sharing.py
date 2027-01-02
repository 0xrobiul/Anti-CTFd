"""Finds teams that submitted another team's flag, and bans them automatically or after an admin's review"""
import os
import time
from datetime import timezone
from threading import Thread

import requests
from flask import current_app

from CTFd.cache import clear_challenges, clear_standings, clear_team_session, clear_user_session
from CTFd.models import Notifications, Solves, Submissions, Teams, Users, db
from CTFd.schemas.notifications import NotificationSchema

from .audit import SYSTEM, audit, current_admin
from .flags import FlagError, find_issued, owner_column
from .lock import file_lock
from .models import ContainerCheatModel, ContainerFlagModel, ContainerOldFlagModel, ContainerSettingsModel
from .notification import TEAM_FOOTER, TITLE, USER_FOOTER, build_ban_notification, build_discord_messages


def bans_are_manual() -> bool:
    row = ContainerSettingsModel.query.filter_by(key="ban_mode").first()
    return row is None or row.value != "auto"


def check_lock():
    return file_lock("check", FlagError("Another flag check is still running. Please try again"))


def find_new_cases(chal_id=None) -> list:
    """Solves with another team's flag that aren't waiting for review or dismissed already"""
    matches = []
    for Model in (ContainerFlagModel, ContainerOldFlagModel):
        query = db.session.query(Solves, Model).join(Model, db.and_(
            Model.challenge_id == Solves.challenge_id,
            Model.flag == Submissions.provided))
        if chal_id is not None:
            query = query.filter(Model.challenge_id == chal_id)
        matches += query.order_by(Solves.id).all()
    known = {(case.submission_id, case.flag) for case in ContainerCheatModel.query.filter(
        ContainerCheatModel.status.in_(("pending", "dismissed")))}
    cases = []
    for solve, issued in matches:
        owner, submitter = issued.owner, solve.account
        # Compare in Python too: MariaDB ignores case
        if solve.provided != issued.flag or owner is None or submitter is None or submitter.id == owner.id:
            continue
        if (solve.id, issued.flag) in known:
            continue
        cases.append(ContainerCheatModel(
            status="pending",
            detected_at=int(time.time()),
            challenge_id=issued.challenge_id,
            challenge_name=issued.challenge.name,
            flag=issued.flag,
            owner_id=owner.id,
            owner_name=owner.name,
            submitter_id=submitter.id,
            submitter_name=submitter.name,
            user_id=solve.user_id,
            user_name=solve.user.name if solve.user else None,
            submission_id=solve.id,
            submitted_at=int(solve.date.replace(tzinfo=timezone.utc).timestamp()),
            ip=solve.ip,
        ))
    return cases


def check_sharing(chal_id=None):
    """Record every new case of flag sharing, in one challenge or all. If bans are automatic, ban the teams too"""
    with check_lock():
        db.session.rollback()  # Start from fresh data, not from before the lock
        cases = find_new_cases(chal_id)
        if not cases:
            return
        for case in cases:
            db.session.add(case)
            is_old = isinstance(find_issued(case.challenge_id, case.flag), ContainerOldFlagModel)
            audit("Sharing detected", f"{case.submitter_name} submitted {case.owner_name}'s {'old ' if is_old else ''}flag in "
                  f"{case.challenge_name}: {case.flag}", by_admin=False)
        if bans_are_manual():
            db.session.commit()
            return
        bans = _ban(cases, by_admin=False)
    announce(bans)


def ban_cases(case_ids) -> int:
    """An admin's decision to ban both teams of each case"""
    with check_lock():
        db.session.rollback()
        cases = ContainerCheatModel.query.filter(
            ContainerCheatModel.id.in_(case_ids), ContainerCheatModel.status != "banned").all()
        if not cases:
            return 0
        count, bans = len(cases), _ban(cases, by_admin=True)
    announce(bans)
    return count


def dismiss_cases(case_ids) -> int:
    with check_lock():
        db.session.rollback()
        cases = ContainerCheatModel.query.filter(
            ContainerCheatModel.id.in_(case_ids), ContainerCheatModel.status == "pending").all()
        for case in cases:
            case.status, case.resolved_at, case.resolved_by = "dismissed", int(time.time()), current_admin()
            audit("Case dismissed", f"{case.submitter_name} submitted {case.owner_name}'s flag in {case.challenge_name}")
        count = len(cases)
        db.session.commit()
    return count


def _ban(cases, by_admin: bool) -> list:
    """Ban both teams of each case and delete the submitter's solve. The owner keeps its own. Needs check_lock"""
    is_team = owner_column() == "team_id"
    Model, clear_session = (Teams, clear_team_session) if is_team else (Users, clear_user_session)
    bans = []
    for case in cases:
        bans.append((case.owner_name, case.challenge_name, "sharing its flag"))
        bans.append((case.submitter_name, case.challenge_name, f"submitting {case.owner_name}'s flag"))
        for solve in Solves.query.filter_by(challenge_id=case.challenge_id).all():
            if solve.provided == case.flag and solve.account_id == case.submitter_id:
                db.session.delete(solve)
        db.session.flush()
        case.status, case.resolved_at = "banned", int(time.time())
        case.resolved_by = current_admin() if by_admin else SYSTEM
    bans = list(dict.fromkeys(bans))

    account_ids = {i for case in cases for i in (case.owner_id, case.submitter_id)}
    for account in Model.query.filter(Model.id.in_(account_ids)).all():
        account.banned = True
    for name, challenge, reason in bans:
        audit("Banned", f"{name}, for {reason} in {challenge}", by_admin)
    db.session.commit()

    for account_id in account_ids:
        clear_session(account_id)
    clear_standings()
    clear_challenges()
    return bans


def announce(bans):
    footer = TEAM_FOOTER if owner_column() == "team_id" else USER_FOOTER
    notification = Notifications(title=TITLE, content=build_ban_notification(bans, footer))
    db.session.add(notification)
    db.session.commit()
    data = NotificationSchema().dump(notification).data
    current_app.events_manager.publish(data={**data, "type": "alert", "sound": True}, type="notification")
    Thread(target=post_to_discord, args=(build_discord_messages(bans, footer),), daemon=True).start()


def post_to_discord(messages):
    url = os.getenv("DISCORD_WEBHOOK_URL", "")
    if not url.startswith("http"):
        print("[Flag check] DISCORD_WEBHOOK_URL is not set, so the ban wasn't posted to Discord")
        return
    for message in messages:
        try:
            requests.post(url, json={"content": message}, timeout=10).raise_for_status()
        except requests.exceptions.RequestException as e:
            # The error text contains the webhook URL, which is a secret
            print(f"[Flag check] Could not post to Discord: {type(e).__name__}")


def run_check_soon(chal_id=None):
    """Check one challenge or all of them in the background, so the player doesn't wait for it"""
    app = current_app._get_current_object()
    Thread(target=run_check, args=(app, chal_id), daemon=True).start()


def run_check(app, chal_id=None):
    for attempt in range(5):
        with app.app_context():
            try:
                return check_sharing(chal_id)
            except Exception as e:
                db.session.rollback()
                print(f"[Flag check] Attempt {attempt + 1} failed: {e!r}")
        time.sleep(attempt + 1)
