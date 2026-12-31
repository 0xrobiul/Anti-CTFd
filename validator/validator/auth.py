import hashlib
import hmac
import os


def valid_token(chal_id: str, team_id: str, token: str) -> bool:
    ''' Tokens are made by the containers plugin (sign_flag_request in container_manager.py) '''
    secret = os.getenv("FLAG_SECRET", "")
    if not secret:
        return False
    expected = hmac.new(secret.encode(), f"{chal_id}:{team_id}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), token.encode())
