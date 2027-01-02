"""Audit log for the containers plugin"""
import time

from flask import has_request_context
from sqlalchemy import event, inspect

from CTFd.models import Teams, Users, db
from CTFd.utils import get_config
from CTFd.utils.user import get_current_user, get_ip

from .models import ContainerAuditModel

SYSTEM = "System"


def current_admin() -> str:
    return get_current_user().name


def audit(action: str, details: str, by_admin: bool = True):
    """Add an entry to the current transaction, so it's only saved together with the change itself"""
    db.session.add(ContainerAuditModel(
        created_at=int(time.time()),
        action=action,
        actor=current_admin() if by_admin else SYSTEM,
        ip=get_ip() if by_admin else None,
        details=details,
    ))


def log_unbans(session, *_):
    """Record every unban. Admins do that on CTFd's own pages, so the plugin has to watch for it"""
    for account in list(session.dirty):
        if not isinstance(account, (Teams, Users)):
            continue
        change = inspect(account).attrs.banned.history
        if change.deleted and change.deleted[0] and not account.banned:
            is_player = isinstance(account, Users) and get_config("user_mode") == "teams"
            audit("Unbanned", f"player {account.name}" if is_player else account.name, has_request_context())


event.listen(db.session, "before_flush", log_unbans)
