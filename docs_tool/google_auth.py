"""Google OAuth 2.0 (desktop client, PKCE) and token storage."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import httpx

from . import keyrouter, state

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"

SCOPES = [
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/drive.metadata.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
]

CLIENT_ID_CREDENTIAL = "google-client-id"
CLIENT_SECRET_CREDENTIAL = "google-client-secret"

# Tests inject an httpx.MockTransport here.
TRANSPORT: Optional[httpx.BaseTransport] = None

_pending: Dict[str, Dict[str, Any]] = {}


class AuthError(RuntimeError):
    status = 400


class NotConnected(AuthError):
    status = 401


def _client() -> httpx.Client:
    return httpx.Client(timeout=30.0, transport=TRANSPORT)


def _token_path() -> Path:
    return state.state_dir() / "google_token.json"


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".google-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def client_config() -> Dict[str, str]:
    return {
        "client_id": os.environ.get("GOOGLE_CLIENT_ID") or keyrouter.get_credential(CLIENT_ID_CREDENTIAL),
        "client_secret": os.environ.get("GOOGLE_CLIENT_SECRET") or keyrouter.get_credential(CLIENT_SECRET_CREDENTIAL),
    }


def client_configured() -> bool:
    config = client_config()
    return bool(config["client_id"] and config["client_secret"])


def save_client_config(client_id: str, client_secret: str) -> None:
    keyrouter.set_credential(CLIENT_ID_CREDENTIAL, client_id.strip())
    keyrouter.set_credential(CLIENT_SECRET_CREDENTIAL, client_secret.strip())


def clear_client_config() -> None:
    keyrouter.delete_credential(CLIENT_ID_CREDENTIAL)
    keyrouter.delete_credential(CLIENT_SECRET_CREDENTIAL)


def load_token() -> Dict[str, Any]:
    path = _token_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def save_token(payload: Dict[str, Any]) -> None:
    _atomic_write_json(_token_path(), payload)


def clear_token() -> None:
    try:
        _token_path().unlink()
    except OSError:
        pass
    state.update_state(google={"account_email": "", "connected_at": "", "scopes": []})


def connected() -> bool:
    token = load_token()
    return bool(token.get("refresh_token") or token.get("access_token"))


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def start_auth(redirect_uri: str) -> Dict[str, str]:
    config = client_config()
    if not (config["client_id"] and config["client_secret"]):
        raise AuthError("Save a Google OAuth client ID and secret first.")

    now = time.time()
    for key, entry in list(_pending.items()):
        if now - float(entry.get("created_at", 0)) > 900:
            _pending.pop(key, None)

    verifier, challenge = _pkce_pair()
    state_param = secrets.token_urlsafe(24)
    _pending[state_param] = {
        "verifier": verifier,
        "redirect_uri": redirect_uri,
        "created_at": now,
    }

    params = {
        "client_id": config["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "state": state_param,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
    }
    return {"auth_url": f"{AUTH_URL}?{urlencode(params)}", "state": state_param}


def _token_error(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except Exception:
        return f"Google returned {response.status_code}"
    if isinstance(payload, dict):
        detail = payload.get("error_description") or payload.get("error")
        if detail:
            return str(detail)
    return f"Google returned {response.status_code}"


def _store_token(payload: Dict[str, Any], previous: Dict[str, Any]) -> Dict[str, Any]:
    expires_in = payload.get("expires_in")
    try:
        expires_at = time.time() + float(expires_in)
    except (TypeError, ValueError):
        expires_at = time.time() + 3000

    token = {
        "access_token": payload.get("access_token", ""),
        "refresh_token": payload.get("refresh_token") or previous.get("refresh_token", ""),
        "token_type": payload.get("token_type", "Bearer"),
        "scope": payload.get("scope", ""),
        "expires_at": expires_at,
    }
    save_token(token)

    scopes = token["scope"].split() if token["scope"] else []
    current = state.load_state().get("google", {})
    state.update_state(
        google={
            "account_email": current.get("account_email", ""),
            "connected_at": current.get("connected_at", ""),
            "scopes": scopes,
        }
    )
    return token


def finish_auth(code: str, state_param: str) -> Dict[str, Any]:
    entry = _pending.pop(state_param, None)
    if not entry:
        raise AuthError("This sign-in link expired or was already used. Start the connection again.")

    config = client_config()
    data = {
        "code": code,
        "client_id": config["client_id"],
        "client_secret": config["client_secret"],
        "redirect_uri": entry["redirect_uri"],
        "grant_type": "authorization_code",
        "code_verifier": entry["verifier"],
    }
    response = _client().post(TOKEN_URL, data=data)
    if response.status_code >= 400:
        raise AuthError(_token_error(response))

    previous = load_token()
    if previous.get("account_email"):
        previous = {"account_email": previous.get("account_email", ""), "connected_at": previous.get("connected_at", "")}
    token = _store_token(response.json(), previous)

    email = ""
    try:
        email = userinfo(token["access_token"]).get("email", "")
    except Exception:
        pass
    state.update_state(
        google={
            "account_email": email,
            "connected_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "scopes": token["scope"].split() if token["scope"] else [],
        }
    )
    return {"connected": True, "email": email}


def userinfo(access_token: str) -> Dict[str, Any]:
    response = _client().get(USERINFO_URL, headers={"Authorization": f"Bearer {access_token}"})
    if response.status_code >= 400:
        raise AuthError(_token_error(response))
    payload = response.json()
    return payload if isinstance(payload, dict) else {}


def access_token(force_refresh: bool = False) -> str:
    token = load_token()
    access = token.get("access_token", "")
    expires_at = float(token.get("expires_at") or 0)
    if access and not force_refresh and expires_at - 60 > time.time():
        return access

    refresh_token = token.get("refresh_token", "")
    if not refresh_token:
        raise NotConnected("Google is not connected. Open Settings and connect your account.")

    config = client_config()
    data = {
        "client_id": config["client_id"],
        "client_secret": config["client_secret"],
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    response = _client().post(TOKEN_URL, data=data)
    if response.status_code >= 400:
        message = _token_error(response)
        if "invalid_grant" in message.lower() or "expired" in message.lower():
            clear_token()
            raise NotConnected("Google sign-in expired. Connect the account again in Settings.")
        raise AuthError(message)

    previous = {
        "refresh_token": refresh_token,
        "account_email": load_state_email(),
        "connected_at": "",
    }
    token = _store_token(response.json(), previous)
    return token["access_token"]


def load_state_email() -> str:
    return state.load_state().get("google", {}).get("account_email", "")


def revoke() -> None:
    token = load_token()
    value = token.get("refresh_token") or token.get("access_token")
    if value:
        try:
            _client().post(REVOKE_URL, data={"token": value}, headers={"Content-Type": "application/x-www-form-urlencoded"})
        except Exception:
            pass
    clear_token()


def status() -> Dict[str, Any]:
    token = load_token()
    saved = state.load_state().get("google", {})
    return {
        "connected": connected(),
        "email": saved.get("account_email", ""),
        "connected_at": saved.get("connected_at", ""),
        "scopes": saved.get("scopes", []),
        "client_configured": client_configured(),
        "expires_at": token.get("expires_at", 0),
    }
