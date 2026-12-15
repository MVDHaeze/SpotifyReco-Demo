"""Spotify playlist export for the Streamlit app (redirect-based login, works when deployed).

Secrets (.streamlit/secrets.toml or Streamlit Cloud "Secrets"):
    SPOTIFY_CLIENT_ID = "..."
    SPOTIFY_CLIENT_SECRET = "..."
    SPOTIFY_REDIRECT_URI = "https://<your-app>.streamlit.app/"   # must match the Spotify dashboard exactly

Optional "owner mode" (everybody exports to YOUR account, no login screen):
    SPOTIFY_REFRESH_TOKEN = "..."

Flow: authorization-code login (link button) -> Spotify redirects back to the app with
?code=&state= -> handle_callback() exchanges it and restores the user's selection ->
export_playlist() creates a private playlist via POST /me/playlists and
POST /playlists/{id}/items (the endpoints that replaced /users/{id}/playlists and /tracks).
"""

import secrets as pysecrets
import time
from urllib.parse import urlencode

import requests
import streamlit as st

SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_API = "https://api.spotify.com/v1"
SPOTIFY_SCOPES = "playlist-modify-private playlist-modify-public"
SPOTIFY_BATCH = 100  # max items per "add items" request

_PENDING_TTL = 600  # seconds a login attempt stays valid
_PENDING_MAX = 200


def _secret(key: str) -> str | None:
    try:
        return st.secrets.get(key)
    except Exception:  # no secrets file
        return None


@st.cache_resource
def _pending() -> dict:
    """state -> {ts, payload}. Server-side, so it survives the redirect (new session)."""
    return {}


def is_configured() -> bool:
    if not (_secret("SPOTIFY_CLIENT_ID") and _secret("SPOTIFY_CLIENT_SECRET")):
        return False
    return bool(_secret("SPOTIFY_REFRESH_TOKEN") or _secret("SPOTIFY_REDIRECT_URI"))


def is_authorized() -> bool:
    return bool(
        _secret("SPOTIFY_REFRESH_TOKEN") or st.session_state.get("spotify_token")
    )


def _token_request(data: dict) -> dict:
    r = requests.post(
        SPOTIFY_TOKEN_URL,
        data=data,
        auth=(_secret("SPOTIFY_CLIENT_ID"), _secret("SPOTIFY_CLIENT_SECRET")),
        timeout=15,
    )
    if not r.ok:
        raise RuntimeError(f"Spotify auth failed ({r.status_code}): {r.text[:200]}")
    tok = r.json()
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600))
    return tok


def login_url(payload: dict) -> str:
    """URL to send the user to Spotify. `payload` is restored after they come back."""
    pending = _pending()
    now = time.time()
    for s in [s for s, v in pending.items() if now - v["ts"] > _PENDING_TTL]:
        pending.pop(s, None)
    while len(pending) >= _PENDING_MAX:  # drop oldest
        pending.pop(next(iter(pending)), None)

    state = pysecrets.token_urlsafe(16)
    pending[state] = {"ts": now, "payload": payload}
    return (
        SPOTIFY_AUTH_URL
        + "?"
        + urlencode(
            {
                "client_id": _secret("SPOTIFY_CLIENT_ID"),
                "response_type": "code",
                "redirect_uri": _secret("SPOTIFY_REDIRECT_URI"),
                "scope": SPOTIFY_SCOPES,
                "state": state,
            }
        )
    )


def handle_callback() -> None:
    """Call at the very top of app.py. Completes the login when Spotify redirects back."""
    qp = st.query_params
    code, state, error = qp.get("code"), qp.get("state"), qp.get("error")
    if not (code or error):
        return
    pending = _pending().pop(state, None) if state else None
    st.query_params.clear()

    if error:
        st.session_state["spotify_error"] = f"Spotify login cancelled ({error})."
        return
    if pending is None or time.time() - pending["ts"] > _PENDING_TTL:
        st.session_state["spotify_error"] = "Spotify login expired, please try again."
        return
    try:
        st.session_state["spotify_token"] = _token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": _secret("SPOTIFY_REDIRECT_URI"),
            }
        )
    except Exception as e:
        st.session_state["spotify_error"] = str(e)
        return
    # restore what the user had before leaving for Spotify
    for key, value in pending["payload"].items():
        st.session_state[key] = value


def _access_token() -> str:
    owner = _secret("SPOTIFY_REFRESH_TOKEN")
    if owner:
        return _token_request({"grant_type": "refresh_token", "refresh_token": owner})[
            "access_token"
        ]
    tok = st.session_state.get("spotify_token")
    if not tok:
        raise PermissionError("Log in with Spotify first.")
    if time.time() > tok["expires_at"] - 30:
        new = _token_request(
            {"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]}
        )
        tok["access_token"] = new["access_token"]
        tok["expires_at"] = new["expires_at"]
        tok["refresh_token"] = new.get("refresh_token", tok["refresh_token"])
    return tok["access_token"]


def _api(method: str, path: str, token: str, **kw) -> dict:
    for attempt in range(3):
        r = requests.request(
            method,
            SPOTIFY_API + path,
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
            **kw,
        )
        if r.status_code == 429 and attempt < 2:  # rate limited
            time.sleep(min(int(r.headers.get("Retry-After", 1)), 10))
            continue
        if not r.ok:
            try:
                msg = r.json().get("error", {}).get("message", r.text)
            except ValueError:
                msg = r.text
            raise RuntimeError(f"Spotify API {r.status_code}: {msg[:200]}")
        return r.json() if r.content else {}
    raise RuntimeError("Spotify API: too many requests, try again shortly.")


def _as_uri(x: str) -> str:
    return (
        x
        if x.startswith("spotify:")
        else f"spotify:track:{x.rsplit('/', 1)[-1].split('?')[0]}"
    )


def export_playlist(name: str, uris: list[str], public: bool = False) -> str:
    """Create a playlist with `uris` in the user's account; return its URL."""
    uris = [_as_uri(u) for u in dict.fromkeys(uris)]
    if not uris:
        raise ValueError("No tracks to export.")
    token = _access_token()

    playlist = _api(
        "POST",
        "/me/playlists",
        token,
        json={
            "name": (name or "Recommendations").strip()[:100],
            "public": public,
            "description": "Generated by my Streamlit app",
        },
    )
    for i in range(0, len(uris), SPOTIFY_BATCH):
        _api(
            "POST",
            f"/playlists/{playlist['id']}/items",
            token,
            json={"uris": uris[i : i + SPOTIFY_BATCH]},
        )
    return playlist["external_urls"]["spotify"]
