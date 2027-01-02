from sqlalchemy.sql import func
from sqlalchemy.orm import relationship

from CTFd.models import db
from CTFd.models import Challenges


class ContainerChallengeModel(Challenges):
    __mapper_args__ = {"polymorphic_identity": "container"}
    id = db.Column(
        db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"), primary_key=True
    )
    image = db.Column(db.Text)
    port = db.Column(db.Integer)
    command = db.Column(db.Text, default="")
    volumes = db.Column(db.Text, default="")
    ctype = db.Column(db.Text)

    # Dynamic challenge properties
    initial = db.Column(db.Integer, default=0)
    minimum = db.Column(db.Integer, default=0)
    decay = db.Column(db.Integer, default=0)

    def __init__(self, *args, **kwargs):
        super(ContainerChallengeModel, self).__init__(**kwargs)
        self.value = kwargs["initial"]


class ContainerInfoModel(db.Model):
    __mapper_args__ = {"polymorphic_identity": "container_info"}
    container_id = db.Column(db.String(512), primary_key=True)
    challenge_id = db.Column(
        db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE")
    )
    team_id = db.Column(
        db.Integer, db.ForeignKey("teams.id", ondelete="CASCADE")
    )
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE")
    )
    port = db.Column(db.Integer)
    timestamp = db.Column(db.Integer)
    expires = db.Column(db.Integer)
    team = relationship("Teams", foreign_keys=[team_id])
    user = relationship("Users", foreign_keys=[user_id])
    challenge = relationship(ContainerChallengeModel,
                             foreign_keys=[challenge_id])

class ContainerFlagModel(db.Model):
    """The flag issued to each team (or user, in User Mode) for each challenge"""
    __table_args__ = (
        db.UniqueConstraint("challenge_id", "team_id"),
        db.UniqueConstraint("challenge_id", "user_id"),
    )
    id = db.Column(db.Integer, primary_key=True)
    challenge_id = db.Column(
        db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"), nullable=False
    )
    team_id = db.Column(
        db.Integer, db.ForeignKey("teams.id", ondelete="CASCADE")
    )
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE")
    )
    flag = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.Integer)  # Empty for flags from before v1.1.0
    team = relationship("Teams", foreign_keys=[team_id])
    user = relationship("Users", foreign_keys=[user_id])
    challenge = relationship(ContainerChallengeModel,
                             foreign_keys=[challenge_id])

    @property
    def owner(self):
        return self.team or self.user


class ContainerOldFlagModel(db.Model):
    """Flags that an admin replaced or deleted. Kept so that sharing them is still caught"""
    id = db.Column(db.Integer, primary_key=True)
    challenge_id = db.Column(
        db.Integer, db.ForeignKey("challenges.id", ondelete="CASCADE"), nullable=False
    )
    team_id = db.Column(
        db.Integer, db.ForeignKey("teams.id", ondelete="CASCADE")
    )
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE")
    )
    flag = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.Integer)
    retired_at = db.Column(db.Integer, nullable=False)
    team = relationship("Teams", foreign_keys=[team_id])
    user = relationship("Users", foreign_keys=[user_id])
    challenge = relationship(ContainerChallengeModel,
                             foreign_keys=[challenge_id])

    @property
    def owner(self):
        return self.team or self.user


class ContainerCheatModel(db.Model):
    """One case of a team submitting another team's flag.

    Names are copied and IDs aren't foreign keys, so the evidence outlives deleted teams and submissions."""
    id = db.Column(db.Integer, primary_key=True)
    status = db.Column(db.String(16), nullable=False, default="pending", index=True)  # pending, banned, dismissed
    detected_at = db.Column(db.Integer, nullable=False)
    challenge_id = db.Column(db.Integer)
    challenge_name = db.Column(db.Text)
    flag = db.Column(db.Text)
    # The team the flag was issued to. In User Mode, the user
    owner_id = db.Column(db.Integer)
    owner_name = db.Column(db.Text)
    # The team that submitted it, and the player who did
    submitter_id = db.Column(db.Integer)
    submitter_name = db.Column(db.Text)
    user_id = db.Column(db.Integer)
    user_name = db.Column(db.Text)
    submission_id = db.Column(db.Integer, index=True)
    submitted_at = db.Column(db.Integer)
    ip = db.Column(db.String(46))
    resolved_at = db.Column(db.Integer)
    resolved_by = db.Column(db.Text)


class ContainerAuditModel(db.Model):
    """Append-only log of everything that affects flags, containers and bans"""
    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.Integer, nullable=False)
    action = db.Column(db.String(64), nullable=False)
    actor = db.Column(db.Text)
    ip = db.Column(db.String(46))
    details = db.Column(db.Text)


class ContainerSettingsModel(db.Model):
    __mapper_args__ = {"polymorphic_identity": "container_settings"}
    key = db.Column(db.String(512), primary_key=True)
    value = db.Column(db.Text)
