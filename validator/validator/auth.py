import hashlib
import hmac
import os


def _valid(message: str, token: str) -> bool:
    secret = os.getenv("FLAG_SECRET", "")
    if not secret:
        return False
    expected = hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), token.encode())


def valid_token(chal_id: str, team_id: str, token: str) -> bool:
    ''' Tokens are made by the containers plugin (sign_flag_request in container_manager.py) '''
    return _valid(f"{chal_id}:{team_id}", token)


def valid_issued_token(chal_id: str, flag: str, token: str) -> bool:
    ''' Made by flag_was_issued in container_manager.py '''
    return _valid(f"issued:{chal_id}:{flag}", token)
