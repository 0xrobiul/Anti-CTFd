from __future__ import division

import os
import time
import json
import datetime
import functools
import math

from flask import Blueprint, request, Flask, make_response, render_template, url_for, redirect, flash

from CTFd.models import db, Challenges, Flags, Solves
from CTFd.plugins import register_plugin_assets_directory
from CTFd.plugins.challenges import CHALLENGE_CLASSES, BaseChallenge, ChallengeResponse
from CTFd.plugins.flags import get_flag_class
from CTFd.utils.decorators import authed_only, admins_only, during_ctf_time_only, ratelimit, require_verified_emails
from CTFd.utils.config.visibility import challenges_visible
from CTFd.utils.modules import can_access_challenge
from CTFd.utils.user import get_current_user, is_admin
from CTFd.utils.modes import get_model
from CTFd.utils import get_config

from .models import (
    ContainerAuditModel, ContainerChallengeModel, ContainerCheatModel, ContainerFlagModel, ContainerInfoModel, ContainerSettingsModel)
from .container_manager import ContainerManager, ContainerException
from .audit import audit
from .flags import FlagError, generate_flag, get_or_create_flag, import_old_flags, is_accepted, retire_flag, valid_token
from .lock import file_lock
from .sharing import ban_cases, bans_are_manual, check_sharing, dismiss_cases, run_check_soon

def get_settings_path():
    import os
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")

settings = json.load(open(get_settings_path()))

USERS_MODE = settings["modes"]["USERS_MODE"]
TEAMS_MODE = settings["modes"]["TEAMS_MODE"]


class ContainerChallenge(BaseChallenge):
    id = settings["plugin-info"]["id"]  # Unique identifier used to register challenges
    name = settings["plugin-info"]["name"]  # Name of a challenge type
    templates =  settings["plugin-info"]["templates"] # Handlebars templates used for each aspect of challenge editing & viewing
    scripts = settings["plugin-info"]["scripts"] # Scripts that are loaded when a template is loaded
    # Route at which files are accessible. This must be registered using register_plugin_assets_directory()
    route = "/plugins/containers/assets/"

    challenge_model = ContainerChallengeModel
    
    @classmethod
    def read(cls, challenge):
        """
        This method is in used to access the data of a challenge in a format processable by the front end.

        :param challenge:
        :return: Challenge object, data dictionary to be returned to the user
        """
        data = {
            "id": challenge.id,
            "name": challenge.name,
            "value": challenge.value,
            "image": challenge.image,
            "port": challenge.port,
            "command": challenge.command,
            "ctype": challenge.ctype,
            "initial": challenge.initial,
            "decay": challenge.decay,
            "minimum": challenge.minimum,
            "description": challenge.description,
            "connection_info": challenge.connection_info,
            "category": challenge.category,
            "state": challenge.state,
            "max_attempts": challenge.max_attempts,
            "type": challenge.type,
            "type_data": {
                "id": cls.id,
                "name": cls.name,
                "templates": cls.templates,
                "scripts": cls.scripts,
            },
        }
        return data

    @classmethod
    def calculate_value(cls, challenge):
        Model = get_model()

        solve_count = (
            Solves.query.join(Model, Solves.account_id == Model.id)
            .filter(
                Solves.challenge_id == challenge.id,
                Model.hidden == False,
                Model.banned == False,
            )
            .count()
        )

        # If the solve count is 0 we shouldn't manipulate the solve count to
        # let the math update back to normal
        if solve_count != 0:
            # We subtract -1 to allow the first solver to get max point value
            solve_count -= 1

        # It is important that this calculation takes into account floats.
        # Hence this file uses from __future__ import division
        value = (
            ((challenge.minimum - challenge.initial) / (challenge.decay ** 2))
            * (solve_count ** 2)
        ) + challenge.initial

        value = math.ceil(value)

        if value < challenge.minimum:
            value = challenge.minimum

        challenge.value = value
        db.session.commit()
        return challenge

    @classmethod
    def update(cls, challenge, request):
        """
        This method is used to update the information associated with a challenge. This should be kept strictly to the
        Challenges table and any child tables.
        :param challenge:
        :param request:
        :return:
        """
        data = request.form or request.get_json()

        for attr, value in data.items():
            # We need to set these to floats so that the next operations don't operate on strings
            if attr in ("initial", "minimum", "decay"):
                value = float(value)
            setattr(challenge, attr, value)

        return ContainerChallenge.calculate_value(challenge)

    @classmethod
    def attempt(cls, challenge, request):
        submission = (request.form or request.get_json())["submission"].strip()
        user = get_current_user()
        accepted = is_accepted(challenge.id, submission, user.account_id if user else None)
        # An issued flag stays valid when an admin edits the regex later
        if challenge.logic not in ("all", "team") and accepted:
            return ChallengeResponse(status="correct", message="Correct")

        response = super().attempt(challenge, request)
        if response.status != "correct":
            return response

        # A regex flag also matches flags that were never issued, such as one with a typo
        flags = Flags.query.filter_by(challenge_id=challenge.id).all()
        if any(f.type != "regex" and get_flag_class(f.type).compare(f, submission) for f in flags):
            return response
        if not accepted:
            return ChallengeResponse(status="incorrect", message="Incorrect")
        return response

    @classmethod
    def solve(cls, user, team, challenge, request):
        super().solve(user, team, challenge, request)

        ContainerChallenge.calculate_value(challenge)
        run_check_soon(challenge.id)


def settings_to_dict(rows):
    # Defaults come from settings.json, then CHALLENGE_HOST; non-blank values saved in the admin panel win
    host = os.getenv("CHALLENGE_HOST", "").strip()
    return {
        **settings.get("defaults", {}),
        **({"docker_hostname": host} if host else {}),
        **{row.key: row.value for row in rows if row.value and row.value.strip()},
    }

def is_team_mode():
    mode = get_config("user_mode")
    if mode == TEAMS_MODE:
        return True
    elif mode == USERS_MODE:
        return False
    else:
        return None

def access_error(chal_id):
    """Why the current player can't use a challenge, by the same rules as CTFd's own pages. None if they can"""
    if is_admin():
        return None
    user = get_current_user()
    challenge = ContainerChallengeModel.query.filter_by(id=chal_id).first()
    if challenge is None or not challenges_visible() or challenge.state == "hidden" \
            or not can_access_challenge(challenge, user):
        return {"error": "Challenge not found"}, 404
    if challenge.state == "locked":
        return {"error": "This challenge is locked"}, 403
    required = set((challenge.requirements or {}).get("prerequisites", []))
    if required:
        solved = {i for i, in db.session.query(Solves.challenge_id).filter_by(account_id=user.account_id)}
        existing = {i for i, in db.session.query(Challenges.id)}
        if not solved >= required & existing:
            return {"error": "Solve the required challenges first"}, 403
    return None


def challenge_access_required(f):
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        chal_id = kwargs.get("challenge_id") or (request.get_json(silent=True) or {}).get("chal_id")
        return (access_error(chal_id) if chal_id is not None else None) or f(*args, **kwargs)
    return wrapper


def load(app: Flask):
    app.db.create_all()
    db.session.commit()  # MariaDB can't read new tables in a transaction that started before them
    CHALLENGE_CLASSES["container"] = ContainerChallenge
    register_plugin_assets_directory(
        app, base_path="/plugins/containers/assets/"
    )

    container_settings = settings_to_dict(ContainerSettingsModel.query.all())
    container_manager = ContainerManager(container_settings, app)

    containers_bp = Blueprint(
        'containers', __name__, template_folder='templates', static_folder='assets', url_prefix='/containers')

    @containers_bp.app_template_filter("format_time")
    def format_time_filter(unix_seconds):
        dt = datetime.datetime.fromtimestamp(unix_seconds, tz=datetime.datetime.now(
            datetime.timezone.utc).astimezone().tzinfo)
        return dt.strftime("%H:%M:%S %d/%m/%Y")

    def describe(item):
        """Team and challenge of a container or flag, for the audit log"""
        owner = item.team or item.user
        return f"{owner.name if owner else 'Deleted team'}, {item.challenge.name}"

    def kill_container(container_id):
        container: ContainerInfoModel = ContainerInfoModel.query.filter_by(
            container_id=container_id).first()
        if container is None:
            return {"success": "Container already stopped"}

        try:
            container_manager.kill_container(container_id)
        except ContainerException:
            return {"error": "Docker is not initialized. Please check your settings."}

        db.session.delete(container)

        db.session.commit()
        return {"success": "Container killed"}

    def admin_kill_container(container_id):
        container = ContainerInfoModel.query.filter_by(container_id=container_id).first()
        description = describe(container) if container else None
        result = kill_container(container_id)
        if description and "success" in result:
            audit("Container stopped", description)
            db.session.commit()
        return result

    def renew_container(chal_id, xid, is_team):
        # Get the requested challenge
        challenge = ContainerChallenge.challenge_model.query.filter_by(
            id=chal_id).first()

        # Make sure the challenge exists and is a container challenge
        if challenge is None:
            return {"error": "Challenge not found"}, 400

        if is_team is True:
            running_containers = ContainerInfoModel.query.filter_by(
            challenge_id=challenge.id, team_id=xid)
        else:
            running_containers = ContainerInfoModel.query.filter_by(
            challenge_id=challenge.id, user_id=xid)
        running_container = running_containers.first()

        if running_container is None:
            return {"error": "Container not found, try resetting the container."}

        try:
            running_container.expires = int(
                time.time() + container_manager.expiration_seconds)
            db.session.commit()
        except ContainerException:
            return {"error": "Database error occurred, please try again."}

        return {"success": "Container renewed", "expires": running_container.expires, "hostname": container_manager.settings.get("docker_hostname", ""), "port": running_container.port, "connect": challenge.ctype}

    def over_limit(owned):
        """Error message if a team or player can't start another container, or None"""
        limit = int(container_manager.settings["container_limit"])
        if not limit or owned.count() < limit:
            return None
        # Containers that crashed don't count
        running = []
        for container in owned.all():
            if container_manager.is_container_running(container.container_id):
                running.append(container.challenge.name)
            else:
                db.session.delete(container)
        db.session.commit()
        if len(running) < limit:
            return None
        who = "Your team already has" if is_team_mode() else "You already have"
        return f"{who} {len(running)} running ({', '.join(running)}). The limit is {limit}, so stop one to start another"

    def create_container(chal_id, xid, uid, is_team, by_admin=False):
        # One start at a time per team or player, so simultaneous requests can't exceed the limit
        with file_lock(f"start-{xid}", ContainerException("Another container is still starting. Please try again")):
            db.session.rollback()  # See what the previous request saved
            return start_container(chal_id, xid, uid, is_team, by_admin)

    def start_container(chal_id, xid, uid, is_team, by_admin):
        # Get the requested challenge
        challenge = ContainerChallenge.challenge_model.query.filter_by(
            id=chal_id).first()

        # Make sure the challenge exists and is a container challenge
        if challenge is None:
            return {"error": "Challenge not found"}, 400

        if not is_team: uid = xid

        # Check for any existing containers for the team
        if is_team is True:
            running_containers = ContainerInfoModel.query.filter_by(
                challenge_id=challenge.id, team_id=xid)
        else:
            running_containers = ContainerInfoModel.query.filter_by(
                challenge_id=challenge.id, user_id=xid)           
        running_container = running_containers.first()

        # If a container is already running for the team, return it
        if running_container:
            # Check if Docker says the container is still running before returning it
            try:
                if container_manager.is_container_running(
                        running_container.container_id):
                    return json.dumps({
                        "status": "already_running",
                        "hostname": container_manager.settings.get("docker_hostname", ""),
                        "port": running_container.port,
                        "connect": challenge.ctype,
                        "expires": running_container.expires
                    })
                else:
                    # Container is not running, it must have died or been killed,
                    # remove it from the database and create a new one
                    running_containers.delete()
                    db.session.commit()
            except ContainerException as err:
                return {"error": str(err)}, 500

        # An admin replacing a container isn't limited
        if not by_admin:
            owned = ContainerInfoModel.query.filter_by(**({"team_id": xid} if is_team else {"user_id": xid}))
            try:
                error = over_limit(owned)
            except ContainerException as err:
                return {"error": str(err)}, 500
            if error:
                return {"error": error}, 400

        # Run a new Docker container
        try:
            created_container = container_manager.create_container(
                challenge.id, xid, uid, challenge.image, challenge.port, challenge.command, challenge.volumes)
        except ContainerException as err:
            return {"error": str(err)}

        # Fetch the random port Docker assigned
        port = container_manager.get_container_port(created_container.id)

        # Port may be blank if the container failed to start
        if port is None:
            return json.dumps({
                "status": "error",
                "error": "Could not get port"
            })

        expires = int(time.time() + container_manager.expiration_seconds)

        # Insert the new container into the database
        if is_team is True:
            new_container = ContainerInfoModel(
                container_id=created_container.id,
                challenge_id=challenge.id,
                team_id=xid,
                user_id=uid,
                port=port,
                timestamp=int(time.time()),
                expires=expires
            )
        else: 
            new_container = ContainerInfoModel(
                container_id=created_container.id,
                challenge_id=challenge.id,
                user_id=xid,
                port=port,
                timestamp=int(time.time()),
                expires=expires
            )
        db.session.add(new_container)
        db.session.commit()

        return json.dumps({
            "status": "created",
            "hostname": container_manager.settings.get("docker_hostname", ""),
            "port": port,
            "connect": challenge.ctype,
            "expires": expires
        })

    def view_container_info(chal_id, xid, is_team):
        # Get the requested challenge
        challenge = ContainerChallenge.challenge_model.query.filter_by(
            id=chal_id).first()

        # Make sure the challenge exists and is a container challenge
        if challenge is None:
            return {"error": "Challenge not found"}, 400

        # Check for any existing containers for the team
        if is_team is True:
            running_containers = ContainerInfoModel.query.filter_by(
                challenge_id=challenge.id, team_id=xid)
        else:
            running_containers = ContainerInfoModel.query.filter_by(
                challenge_id=challenge.id, user_id=xid)
        running_container = running_containers.first()

        # If a container is already running for the team, return it
        if running_container:
            # Check if Docker says the container is still running before returning it
            try:
                if container_manager.is_container_running(
                        running_container.container_id):
                    return json.dumps({
                        "status": "already_running",
                        "hostname": container_manager.settings.get("docker_hostname", ""),
                        "port": running_container.port,
                        "connect": challenge.ctype,
                        "expires": running_container.expires
                    })
                else:
                    # Container is not running, it must have died or been killed,
                    # remove it from the database and create a new one
                    running_containers.delete()
                    db.session.commit()
            except ContainerException as err:
                return {"error": str(err)}, 500
        else:
            return {"status": "Challenge Not Started!"}

    def connect_type(chal_id):
        # Get the requested challenge
        challenge = ContainerChallenge.challenge_model.query.filter_by(
            id=chal_id).first()

        # Make sure the challenge exists and is a container challenge
        if challenge is None:
            return {"error": "Challenge not found"}, 400

        return json.dumps({
                        "status": "Ok",
                        "connect": challenge.ctype
                    })

    @containers_bp.route('/api/get_connect_type/<int:challenge_id>', methods=['GET'])
    @authed_only
    @during_ctf_time_only
    @require_verified_emails
    @ratelimit(method="GET", limit=settings["requests"]["limit"], interval=settings["requests"]["limit"])
    @challenge_access_required
    def get_connect_type(challenge_id):
        try:
            return connect_type(challenge_id)
        except ContainerException as err:
            return {"error": str(err)}, 500

    @containers_bp.route('/api/view_info', methods=['POST'])
    @authed_only
    @during_ctf_time_only
    @require_verified_emails
    @ratelimit(method="POST", limit=settings["requests"]["limit"], interval=settings["requests"]["limit"])
    @challenge_access_required
    def route_view_info():
        user = get_current_user()

        # Validate the request
        if request.json is None:
            return {"error": "Invalid request"}, 400

        if request.json.get("chal_id", None) is None:
            return {"error": "No chal_id specified"}, 400

        if user is None:
            return {"error": "User not found"}, 400
        if user.team is None and is_team_mode() is True:
            return {"error": "User not a member of a team"}, 400

        try:
            if is_team_mode() is True:
                return view_container_info(request.json.get("chal_id"), user.team.id, True)
            elif is_team_mode() is False:
                return view_container_info(request.json.get("chal_id"), user.id, False)
        except ContainerException as err:
            return {"error": str(err)}, 500

    @containers_bp.route('/api/request', methods=['POST'])
    @authed_only
    @during_ctf_time_only
    @require_verified_emails
    @ratelimit(method="POST", limit=settings["requests"]["limit"], interval=settings["requests"]["limit"])
    @challenge_access_required
    def route_request_container():
        user = get_current_user()

        # Validate the request
        if request.json is None:
            return {"error": "Invalid request"}, 400

        if request.json.get("chal_id", None) is None:
            return {"error": "No chal_id specified"}, 400

        if user is None:
            return {"error": "User not found"}, 400
        if user.team is None and is_team_mode() is True:
            return {"error": "User not a member of a team"}, 400

        try:
            if is_team_mode() is True:
                return create_container(request.json.get("chal_id"), user.team.id, user.id,True)
            elif is_team_mode() is False:
                return create_container(request.json.get("chal_id"), user.id, user.id, False)   
        except ContainerException as err:
            return {"error": str(err)}, 500

    @containers_bp.route('/api/renew', methods=['POST'])
    @authed_only
    @during_ctf_time_only
    @require_verified_emails
    @ratelimit(method="POST", limit=settings["requests"]["limit"], interval=settings["requests"]["limit"])
    @challenge_access_required
    def route_renew_container():
        user = get_current_user()

        # Validate the request
        if request.json is None:
            return {"error": "Invalid request"}, 400

        if request.json.get("chal_id", None) is None:
            return {"error": "No chal_id specified"}, 400

        if user is None:
            return {"error": "User not found"}, 400
        if user.team is None and is_team_mode() is True:
            return {"error": "User not a member of a team"}, 400

        try:
            if is_team_mode() is True:
                return renew_container(request.json.get("chal_id"), user.team.id, True)
            elif is_team_mode() is False:
                return renew_container(request.json.get("chal_id"), user.id, False)
        except ContainerException as err:
            return {"error": str(err)}, 500

    @containers_bp.route('/api/stop', methods=['POST'])
    @authed_only
    @during_ctf_time_only
    @require_verified_emails
    @ratelimit(method="POST", limit=settings["requests"]["limit"], interval=settings["requests"]["limit"])
    def route_stop_container():
        user = get_current_user()

        # Validate the request
        if request.json is None:
            return {"error": "Invalid request"}, 400

        if request.json.get("chal_id", None) is None:
            return {"error": "No chal_id specified"}, 400

        if user is None:
            return {"error": "User not found"}, 400
        if user.team is None and is_team_mode() is True:
            return {"error": "User not a member of a team"}, 400

        if is_team_mode() is True:
            running_container: ContainerInfoModel = ContainerInfoModel.query.filter_by(
                challenge_id=request.json.get("chal_id"), team_id=user.team.id).first()

            if running_container:
                return kill_container(running_container.container_id)

            return {"error": "No container found"}, 400
        elif is_team_mode() is False:
            running_container: ContainerInfoModel = ContainerInfoModel.query.filter_by(
                challenge_id=request.json.get("chal_id"), user_id=user.id).first()

            if running_container:
                return kill_container(running_container.container_id)

            return {"error": "No container found"}, 400


    @containers_bp.route('/api/kill', methods=['POST'])
    @admins_only
    def route_kill_container():
        if request.json is None:
            return {"error": "Invalid request"}, 400

        if request.json.get("container_id", None) is None:
            return {"error": "No container_id specified"}, 400

        return admin_kill_container(request.json.get("container_id"))

    @containers_bp.route('/api/purge', methods=['POST'])
    @admins_only
    def route_purge_containers():
        containers: "list[ContainerInfoModel]" = ContainerInfoModel.query.all()
        for container in containers:
            try:
                admin_kill_container(container.container_id)
            except ContainerException:
                pass
        return {"success": "Purged all containers"}, 200

    @containers_bp.route('/api/images', methods=['GET'])
    @admins_only
    def route_get_images():
        try:
            images = container_manager.get_images()
        except ContainerException as err:
            return {"error": str(err)}

        return {"images": images}

    @containers_bp.route('/api/settings/update', methods=['POST'])
    @admins_only
    def route_update_settings():
        if request.form.get("docker_base_url") is None:
            return {"error": "Invalid request"}, 400

        if request.form.get("docker_hostname") is None:
            return {"error": "Invalid request"}, 400

        if request.form.get("container_expiration") is None:
            return {"error": "Invalid request"}, 400

        if request.form.get("container_maxmemory") is None:
            return {"error": "Invalid request"}, 400

        if request.form.get("container_maxcpu") is None:
            return {"error": "Invalid request"}, 400

        container_limit = request.form.get("container_limit")
        if container_limit and not container_limit.strip().isdecimal():
            return {"error": "The container limit must be a whole number. Use 0 for no limit"}, 400

        old_settings = settings_to_dict(ContainerSettingsModel.query.all())

        if container_limit is not None:
            db.session.merge(ContainerSettingsModel(key="container_limit", value=container_limit.strip()))

        ban_mode = request.form.get("ban_mode")
        if ban_mode in ("auto", "manual"):
            db.session.merge(ContainerSettingsModel(key="ban_mode", value=ban_mode))

        docker_base_url = ContainerSettingsModel.query.filter_by(
            key="docker_base_url").first()

        docker_hostname = ContainerSettingsModel.query.filter_by(
            key="docker_hostname").first()

        container_expiration = ContainerSettingsModel.query.filter_by(
            key="container_expiration").first()

        container_maxmemory = ContainerSettingsModel.query.filter_by(
            key="container_maxmemory").first()

        container_maxcpu = ContainerSettingsModel.query.filter_by(
            key="container_maxcpu").first()

        # Create or update
        if docker_base_url is None:
            # Create
            docker_base_url = ContainerSettingsModel(
                key="docker_base_url", value=request.form.get("docker_base_url"))
            db.session.add(docker_base_url)
        else:
            # Update
            docker_base_url.value = request.form.get("docker_base_url")

        # Create or update
        if docker_hostname is None:
            # Create
            docker_hostname = ContainerSettingsModel(
                key="docker_hostname", value=request.form.get("docker_hostname"))
            db.session.add(docker_hostname)
        else:
            # Update
            docker_hostname.value = request.form.get("docker_hostname")

        # Create or update
        if container_expiration is None:
            # Create
            container_expiration = ContainerSettingsModel(
                key="container_expiration", value=request.form.get("container_expiration"))
            db.session.add(container_expiration)
        else:
            # Update
            container_expiration.value = request.form.get(
                "container_expiration")

        # Create or update
        if container_maxmemory is None:
            # Create
            container_maxmemory = ContainerSettingsModel(
                key="container_maxmemory", value=request.form.get("container_maxmemory"))
            db.session.add(container_maxmemory)
        else:
            # Update
            container_maxmemory.value = request.form.get("container_maxmemory")

        # Create or update
        if container_maxcpu is None:
            # Create
            container_maxcpu = ContainerSettingsModel(
                key="container_maxcpu", value=request.form.get("container_maxcpu"))
            db.session.add(container_maxcpu)
        else:
            # Update
            container_maxcpu.value = request.form.get("container_maxcpu")

        db.session.commit()

        container_manager.settings = settings_to_dict(
            ContainerSettingsModel.query.all())

        changes = [f"{key}: {old_settings.get(key)} → {value}" for key, value in container_manager.settings.items()
                   if str(old_settings.get(key)) != str(value)]
        if changes:
            audit("Settings changed", ", ".join(changes))
            db.session.commit()

        if container_manager.settings.get("docker_base_url") is not None:
            try:
                container_manager.initialize_connection(
                    container_manager.settings, app)
            except ContainerException as err:
                flash(str(err), "error")
                return redirect(url_for(".route_containers_settings"))

        return redirect(url_for(".route_containers_dashboard"))

    @containers_bp.route('/dashboard', methods=['GET'])
    @admins_only
    def route_containers_dashboard():
        running_containers = ContainerInfoModel.query.order_by(
            ContainerInfoModel.timestamp.desc()).all()

        connected = False
        try:
            connected = container_manager.is_connected()
        except ContainerException:
            pass

        for i, container in enumerate(running_containers):
            try:
                running_containers[i].is_running = container_manager.is_container_running(
                    container.container_id)
            except ContainerException:
                running_containers[i].is_running = False

        # One row per team and challenge, with its running instance, its flag, or both
        team_mode = is_team_mode()
        rows = {}
        for c in running_containers:
            rows[(c.challenge_id, c.team_id if team_mode else c.user_id)] = {
                "challenge": c.challenge, "owner": c.team if team_mode else c.user, "container": c, "flag": None}
        issued = [f for f in ContainerFlagModel.query.all() if f.owner is not None]
        for f in sorted(issued, key=lambda f: (f.challenge.name.lower(), f.owner.name.lower())):
            row = rows.setdefault((f.challenge_id, f.team_id if team_mode else f.user_id), {
                "challenge": f.challenge, "owner": f.owner, "container": None})
            row["flag"] = f

        response = make_response(render_template(
            'container_dashboard.html', rows=list(rows.values()), connected=connected, team_mode=team_mode,
            pending=ContainerCheatModel.query.filter_by(status="pending").count()))
        response.headers["Cache-Control"] = "no-store"  # Don't leave the flags in the browser cache
        return response

    def change_flag(flag_id, regenerate):
        try:
            # Anyone who already shared the current flag must still be caught
            check_sharing()
            issued = ContainerFlagModel.query.filter_by(id=flag_id).first()
            if issued is None:
                return {"error": "This flag no longer exists. Reload the page"}, 404
            new_flag = generate_flag(issued.challenge_id) if regenerate else None
        except FlagError as err:
            return {"error": str(err)}, 400

        description, old_flag = describe(issued), issued.flag

        # A running instance still has the old flag, so it goes too
        chal_id, is_team, xid = issued.challenge_id, issued.team_id is not None, issued.team_id or issued.user_id
        owner = {"team_id": xid} if is_team else {"user_id": xid}
        started_by = None
        for container in ContainerInfoModel.query.filter_by(challenge_id=chal_id, **owner).all():
            started_by = container.user_id
            result = kill_container(container.container_id)
            if "error" in result:
                return {"error": "Could not stop the running container, so the flag wasn't changed"}, 500

        retire_flag(issued)
        if not regenerate:
            db.session.delete(issued)
            audit("Flag deleted", f"{description}: {old_flag}")
            db.session.commit()
            return {"success": "Flag deleted"}

        issued.flag = new_flag
        issued.created_at = int(time.time())
        audit("Flag regenerated", f"{description}: {old_flag} → {new_flag}")
        db.session.commit()

        # Replace the instance with a fresh one, which fetches the new flag when it starts
        if started_by is not None:
            try:
                result = create_container(chal_id, xid, started_by, is_team, by_admin=True)
            except ContainerException as err:
                result = {"error": str(err)}
            if isinstance(result, tuple):
                result = result[0]
            if isinstance(result, str):
                result = json.loads(result)
            if "error" in result:
                return {"error": f"The flag was regenerated, but the new instance didn't start: {result['error']}"}, 500
        return {"success": "Flag regenerated"}

    @containers_bp.route('/api/flags/<int:flag_id>/regenerate', methods=['POST'])
    @admins_only
    def route_regenerate_flag(flag_id):
        return change_flag(flag_id, regenerate=True)

    @containers_bp.route('/api/flags/<int:flag_id>', methods=['DELETE'])
    @admins_only
    def route_delete_flag(flag_id):
        return change_flag(flag_id, regenerate=False)

    def listing(template, query, fields, **kwargs):
        """A page of results, with the same search and paging as CTFd's submissions page"""
        field, q = request.args.get("field"), request.args.get("q", "").strip()
        if q and field in fields:
            column = fields[field][1]
            # "banned" shouldn't find "unbanned"
            match = column.startswith if field == "status" else column.contains
            query = query.filter(match(q, autoescape=True))
        page = query.paginate(page=max(1, request.args.get("page", 1, type=int)), per_page=50, error_out=False)
        args = {key: value for key, value in request.args.items() if key != "page"}
        response = make_response(render_template(
            template, page=page, q=q, field=field, fields={key: label for key, (label, _) in fields.items()},
            prev_page=url_for(request.endpoint, **{**args, "page": page.prev_num}),
            next_page=url_for(request.endpoint, **{**args, "page": page.next_num}), **kwargs))
        response.headers["Cache-Control"] = "no-store"  # Don't leave the flags in the browser cache
        return response

    @containers_bp.route('/cheating', methods=['GET'])
    @admins_only
    def route_cheating():
        Cheat, Account, team_mode = ContainerCheatModel, get_model(), is_team_mode()

        # An admin can unban teams in CTFd later, so look up whether they're banned now
        def has_account(banned):
            return db.session.query(Account.id).filter(
                Account.id.in_((Cheat.owner_id, Cheat.submitter_id)),
                db.func.coalesce(Account.banned, False) == banned).correlate(Cheat).exists()
        was_banned = Cheat.status == "banned"
        status = db.case([
            (db.and_(was_banned, has_account(False), has_account(True)), "partly unbanned"),
            (db.and_(was_banned, has_account(False)), "unbanned"),
        ], else_=Cheat.status)
        fields = {
            "submitter": ("Submitted by", Cheat.submitter_name),
            "owner": ("Flag owner", Cheat.owner_name),
            **({"user": ("User", Cheat.user_name)} if team_mode else {}),
            "challenge": ("Challenge", Cheat.challenge_name),
            "flag": ("Flag", Cheat.flag),
            "ip": ("IP", Cheat.ip),
            "status": ("Status", status),
        }
        query = Cheat.query.order_by((Cheat.status == "pending").desc(), Cheat.id.desc())
        existing = {i for i, in db.session.query(Account.id)}
        return listing('container_cheating.html', query, fields, team_mode=team_mode, existing=existing,
                       statuses=dict(db.session.query(Cheat.id, status).all()),
                       manual=bans_are_manual())

    @containers_bp.route('/api/cheating/<action>', methods=['POST'])
    @admins_only
    def route_resolve_cases(action):
        ids = (request.get_json(silent=True) or {}).get("ids")
        if action not in ("ban", "dismiss") or not isinstance(ids, list) or not all(type(i) is int for i in ids):
            return {"error": "Invalid request"}, 400
        try:
            count = ban_cases(ids) if action == "ban" else dismiss_cases(ids)
        except FlagError as err:
            return {"error": str(err)}, 400
        if not count:
            return {"error": "The selected cases are already resolved. Refresh the page"}, 400
        return {"success": f"{count} resolved"}

    @containers_bp.route('/audit', methods=['GET'])
    @admins_only
    def route_audit():
        Audit = ContainerAuditModel
        return listing('container_audit.html', Audit.query.order_by(Audit.id.desc()), {
            "details": ("Details", Audit.details),
            "action": ("Action", Audit.action),
            "actor": ("By", Audit.actor),
            "ip": ("IP", Audit.ip),
        })

    # Challenge containers request their flag here. The token only works for their own team or player, and challenge
    @app.route('/flag', methods=['GET'])
    def route_get_flag():
        chal_id, account_id = request.args.get("chal_id", ""), request.args.get("account_id", "")
        if not valid_token(chal_id, account_id, request.args.get("token", "")):
            return "Invalid token", 403, {"Content-Type": "text/plain"}
        try:
            return get_or_create_flag(int(chal_id), int(account_id)), 200, {
                "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"}
        except FlagError as err:
            print(f"Could not issue a flag for challenge {chal_id}, account {account_id}: {err}")
            return str(err), 400, {"Content-Type": "text/plain"}

    @containers_bp.route('/api/running_containers', methods=['GET'])
    @admins_only
    def route_get_running_containers():
        running_containers = ContainerInfoModel.query.order_by(
            ContainerInfoModel.timestamp.desc()).all()

        connected = False
        try:
            connected = container_manager.is_connected()
        except ContainerException:
            pass

        # Create lists to store unique teams and challenges
        unique_teams = set()
        unique_challenges = set()

        for i, container in enumerate(running_containers):
            try:
                running_containers[i].is_running = container_manager.is_container_running(
                    container.container_id)
            except ContainerException:
                running_containers[i].is_running = False

            # Add team and challenge to the unique sets
            if is_team_mode() is True:
                unique_teams.add(f"{container.team.name}")
            else:   
                unique_teams.add(f"{container.user.name}")
            unique_challenges.add(f"{container.challenge.name}")

        # Convert unique sets to lists
        unique_teams_list = list(unique_teams)
        unique_challenges_list = list(unique_challenges)

        # Create a list of dictionaries containing running_containers data
        running_containers_data = []
        for container in running_containers:
            if is_team_mode() is True:
                container_data = {
                    "container_id": container.container_id,
                    "image": container.challenge.image,
                    "challenge": f"{container.challenge.name}",
                    "team": f"{container.team.name}",
                    "user": f"{container.user.name}",
                    "port": container.port,
                    "created": container.timestamp,
                    "expires": container.expires,
                    "is_running": container.is_running
                }
            else:
                container_data = {
                    "container_id": container.container_id,
                    "image": container.challenge.image,
                    "challenge": f"{container.challenge.name}",
                    "user": f"{container.user.name}",
                    "port": container.port,
                    "created": container.timestamp,
                    "expires": container.expires,
                    "is_running": container.is_running
                }
            running_containers_data.append(container_data)

        # Create a JSON response containing running_containers_data, unique teams, and unique challenges
        response_data = {
            "containers": running_containers_data,
            "connected": connected,
            "teams": unique_teams_list,
            "challenges": unique_challenges_list
        }

        # Return the JSON response
        return json.dumps(response_data)


    @containers_bp.route('/settings', methods=['GET'])
    @admins_only
    def route_containers_settings():
        running_containers = ContainerInfoModel.query.order_by(
            ContainerInfoModel.timestamp.desc()).all()
        return render_template('container_settings.html', settings=container_manager.settings, team_mode=is_team_mode())

    app.register_blueprint(containers_bp)

    import_old_flags(app)

    # Every solve is checked right away. This catches any that were missed when CTFd stopped
    started = []

    @app.before_request
    def check_once_after_start():
        if not started:
            started.append(True)
            run_check_soon()
