"""YouTube Data API v3 client: OAuth 2.0 (installed app) + resumable uploads.

Secrets policy
--------------
* The OAuth client (``client_secret.json``) and the token file live under ``secrets/``
  (gitignored) by default; paths can be overridden with ``YOUTUBE_CLIENT_SECRET_FILE`` /
  ``YOUTUBE_TOKEN_FILE`` or ``youtube_upload.auth`` in ``config/pipeline.yaml``.
* Nothing from those files is ever printed, logged or written to the ledger. Every error message
  that leaves this module passes through :func:`redact`.

The Google client libraries are imported lazily so the rest of the pipeline (and the unit tests,
which use a fake client) work without them.
"""

from __future__ import annotations

import os
import random
import re
import time
from pathlib import Path
from typing import Any, Protocol

DEFAULT_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    # videos.list / videos.update (re-linking Shorts descriptions after the main upload)
    "https://www.googleapis.com/auth/youtube",
]
RETRIABLE_STATUS = {500, 502, 503, 504}
WATCH_URL = "https://www.youtube.com/watch?v={video_id}"
SHORTS_URL = "https://www.youtube.com/shorts/{video_id}"

_REDACT_PATTERNS = [
    re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"),  # access tokens
    re.compile(r"1//[0-9A-Za-z_\-]{20,}"),  # refresh tokens
    re.compile(r"GOCSPX-[0-9A-Za-z_\-]+"),  # client secrets
    re.compile(r"(?i)(\"?(?:access_token|refresh_token|client_secret|id_token)\"?\s*[:=]\s*\"?)[^\s\"&,}]+"),
    re.compile(r"([?&]code=)[^\s&]+"),  # OAuth authorization codes in redirect URLs
    re.compile(r"(?i)(Bearer\s+)[0-9A-Za-z_\-\.]+"),
]


def redact(text: Any) -> str:
    """Strip anything that looks like an OAuth token / client secret from a message."""
    out = str(text)
    for pattern in _REDACT_PATTERNS:
        if pattern.groups:
            out = pattern.sub(lambda m: m.group(1) + "[REDACTED]", out)
        else:
            out = pattern.sub("[REDACTED]", out)
    return out


class YouTubeUploadError(RuntimeError):
    """Upload/API failure with a secret-free message."""

    def __init__(self, message: str, *, status: int | None = None, reason: str = "") -> None:
        super().__init__(redact(message))
        self.status = status
        self.reason = reason


class YouTubeClient(Protocol):
    def insert_video(self, video_path: Path, body: dict[str, Any], *, notify_subscribers: bool) -> dict[str, Any]: ...

    def set_thumbnail(self, video_id: str, image_path: Path) -> dict[str, Any]: ...

    def get_video(self, video_id: str, parts: str = "snippet,status") -> dict[str, Any] | None: ...

    def update_video(self, body: dict[str, Any], parts: str) -> dict[str, Any]: ...

    def related_video_field(self, candidates: list[str]) -> tuple[str, str] | None: ...

    def list_playlists(self, *, max_results: int = 50) -> list[dict[str, Any]]: ...

    def list_playlist_items(self, playlist_id: str, *, max_results: int = 50) -> list[dict[str, Any]]: ...

    def add_video_to_playlist(
        self,
        playlist_id: str,
        video_id: str,
        *,
        position: int | None = None,
    ) -> dict[str, Any]: ...


# ---------------------------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------------------------


def auth_paths(repo_root: Path, upload_cfg: dict[str, Any]) -> tuple[Path, Path]:
    auth = upload_cfg.get("auth") or {}
    secret = os.environ.get("YOUTUBE_CLIENT_SECRET_FILE") or auth.get("client_secret_file") or "secrets/youtube_client_secret.json"
    token = os.environ.get("YOUTUBE_TOKEN_FILE") or auth.get("token_file") or "secrets/youtube_token.json"
    resolve = lambda p: Path(p) if Path(p).is_absolute() else (repo_root / p)  # noqa: E731
    return resolve(secret), resolve(token)


def _import_google():
    try:
        from google.auth.transport.requests import Request  # type: ignore
        from google.oauth2.credentials import Credentials  # type: ignore
        from google_auth_oauthlib.flow import InstalledAppFlow  # type: ignore
        from googleapiclient.discovery import build  # type: ignore
        from googleapiclient.errors import HttpError  # type: ignore
        from googleapiclient.http import MediaFileUpload  # type: ignore
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise YouTubeUploadError(
            "Google API client libraries are missing. Install them with: "
            ".venv\\Scripts\\python.exe -m pip install -r requirements.txt"
        ) from exc
    return Request, Credentials, InstalledAppFlow, build, HttpError, MediaFileUpload


def _write_token(token_file: Path, creds: Any) -> None:
    token_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = token_file.with_suffix(token_file.suffix + ".tmp")
    tmp.write_text(creds.to_json(), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, token_file)


def load_credentials(
    repo_root: Path,
    upload_cfg: dict[str, Any],
    *,
    interactive: bool = False,
    headless: bool = False,
    port: int = 0,
):
    """Return valid OAuth credentials, refreshing or (when ``interactive``) running the consent flow."""
    Request, Credentials, InstalledAppFlow, _build, _HttpError, _Media = _import_google()
    secret_file, token_file = auth_paths(repo_root, upload_cfg)
    scopes = list((upload_cfg.get("auth") or {}).get("scopes") or DEFAULT_SCOPES)
    creds = None
    if token_file.is_file():
        try:
            creds = Credentials.from_authorized_user_file(str(token_file), scopes)
        except Exception as exc:  # noqa: BLE001
            print(f"[youtube-auth] token file unreadable ({type(exc).__name__}); re-authorization needed", flush=True)
            creds = None
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _write_token(token_file, creds)
            return creds
        except Exception as exc:  # noqa: BLE001
            print(f"[youtube-auth] token refresh failed: {redact(exc)}", flush=True)
            creds = None
    if not interactive:
        raise YouTubeUploadError(
            f"No valid YouTube OAuth token at {token_file}. Run once: "
            ".venv\\Scripts\\python.exe pipeline.py youtube-auth  (add --headless on a machine without a browser)"
        )
    if not secret_file.is_file():
        raise YouTubeUploadError(
            f"OAuth client file not found: {secret_file}. Download the 'Desktop app' OAuth client JSON from "
            "Google Cloud Console and save it there (see README: YouTube 自動アップロード)."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(secret_file), scopes)
    if headless:
        # Manual copy/paste flow for machines without a local browser: open the URL elsewhere,
        # approve, then paste the full (failing) http://localhost/... redirect URL back here.
        flow.redirect_uri = "http://localhost:1"
        auth_url, _state = flow.authorization_url(access_type="offline", prompt="consent")
        print("[youtube-auth] Open this URL in any browser, approve, then paste the final http://localhost URL:")
        print(auth_url, flush=True)
        response = input("Redirect URL> ").strip()
        os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")  # loopback redirect is plain http
        flow.fetch_token(authorization_response=response)
        creds = flow.credentials
    else:
        creds = flow.run_local_server(port=port, access_type="offline", prompt="consent", open_browser=True)
    _write_token(token_file, creds)
    print(f"[youtube-auth] token saved to {token_file} (gitignored)", flush=True)
    return creds


# ---------------------------------------------------------------------------------------------
# Real client
# ---------------------------------------------------------------------------------------------


class GoogleYouTubeClient:
    """Thin wrapper around googleapiclient with resumable, retrying uploads."""

    def __init__(self, credentials: Any, *, chunk_mb: int = 16, max_retries: int = 8) -> None:
        _Req, _Cred, _Flow, build, HttpError, MediaFileUpload = _import_google()
        self._HttpError = HttpError
        self._MediaFileUpload = MediaFileUpload
        self._service = build("youtube", "v3", credentials=credentials, cache_discovery=False)
        self.chunk_size = max(1, int(chunk_mb)) * 1024 * 1024
        self.max_retries = max(0, int(max_retries))

    # --- helpers -------------------------------------------------------------------------
    def _error(self, exc: Exception, action: str) -> YouTubeUploadError:
        status = getattr(getattr(exc, "resp", None), "status", None)
        reason = ""
        try:
            reason = exc.error_details[0].get("reason", "")  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            reason = ""
        msg = getattr(exc, "reason", None) or str(exc)
        return YouTubeUploadError(f"{action} failed (HTTP {status} {reason}): {msg}", status=status, reason=reason)

    def _execute(self, request: Any, action: str) -> dict[str, Any]:
        for attempt in range(self.max_retries + 1):
            try:
                return request.execute()
            except self._HttpError as exc:
                status = getattr(getattr(exc, "resp", None), "status", None)
                if status in RETRIABLE_STATUS and attempt < self.max_retries:
                    time.sleep(min(60.0, (2**attempt) + random.random()))
                    continue
                raise self._error(exc, action) from None
        raise YouTubeUploadError(f"{action} failed after retries")

    # --- API -----------------------------------------------------------------------------
    def insert_video(self, video_path: Path, body: dict[str, Any], *, notify_subscribers: bool) -> dict[str, Any]:
        media = self._MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=self.chunk_size, resumable=True)
        request = self._service.videos().insert(
            part=",".join(k for k in body.keys() if k != "id"),
            body=body,
            media_body=media,
            notifySubscribers=bool(notify_subscribers),
        )
        response = None
        attempt = 0
        last_pct = -10
        while response is None:
            try:
                status, response = request.next_chunk()
                if status is not None:
                    pct = int(status.progress() * 100)
                    if pct >= last_pct + 10:
                        print(f"[upload]   {video_path.name}: {pct}%", flush=True)
                        last_pct = pct
                attempt = 0
            except self._HttpError as exc:
                code = getattr(getattr(exc, "resp", None), "status", None)
                if code in RETRIABLE_STATUS and attempt < self.max_retries:
                    attempt += 1
                    time.sleep(min(60.0, (2**attempt) + random.random()))
                    continue
                raise self._error(exc, "videos.insert") from None
            except (ConnectionError, TimeoutError, OSError) as exc:
                if attempt < self.max_retries:
                    attempt += 1
                    time.sleep(min(60.0, (2**attempt) + random.random()))
                    continue
                raise YouTubeUploadError(f"videos.insert network error: {exc}") from None
        if not isinstance(response, dict) or not response.get("id"):
            raise YouTubeUploadError("videos.insert returned no video id")
        return response

    def set_thumbnail(self, video_id: str, image_path: Path) -> dict[str, Any]:
        mime = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"
        media = self._MediaFileUpload(str(image_path), mimetype=mime, resumable=False)
        return self._execute(self._service.thumbnails().set(videoId=video_id, media_body=media), "thumbnails.set")

    def get_video(self, video_id: str, parts: str = "snippet,status") -> dict[str, Any] | None:
        res = self._execute(self._service.videos().list(part=parts, id=video_id), "videos.list")
        items = res.get("items") or []
        return items[0] if items else None

    def update_video(self, body: dict[str, Any], parts: str) -> dict[str, Any]:
        return self._execute(self._service.videos().update(part=parts, body=body), "videos.update")

    def list_playlists(self, *, max_results: int = 50) -> list[dict[str, Any]]:
        """List playlists owned by the authenticated channel (paginated)."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        page_size = min(50, max(1, int(max_results)))
        while True:
            kwargs: dict[str, Any] = {
                "part": "snippet,contentDetails,status",
                "mine": True,
                "maxResults": page_size,
            }
            if page_token:
                kwargs["pageToken"] = page_token
            res = self._execute(self._service.playlists().list(**kwargs), "playlists.list")
            items.extend(res.get("items") or [])
            page_token = res.get("nextPageToken")
            if not page_token:
                break
        return items

    def list_playlist_items(self, playlist_id: str, *, max_results: int = 50) -> list[dict[str, Any]]:
        """List items currently inside a playlist (paginated)."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        page_size = min(50, max(1, int(max_results)))
        while True:
            kwargs: dict[str, Any] = {
                "part": "snippet,contentDetails",
                "playlistId": playlist_id,
                "maxResults": page_size,
            }
            if page_token:
                kwargs["pageToken"] = page_token
            res = self._execute(self._service.playlistItems().list(**kwargs), "playlistItems.list")
            items.extend(res.get("items") or [])
            page_token = res.get("nextPageToken")
            if not page_token:
                break
        return items

    def add_video_to_playlist(
        self,
        playlist_id: str,
        video_id: str,
        *,
        position: int | None = None,
    ) -> dict[str, Any]:
        """Insert a video into a YouTube playlist via ``playlistItems.insert``."""
        snippet: dict[str, Any] = {
            "playlistId": playlist_id,
            "resourceId": {"kind": "youtube#video", "videoId": video_id},
        }
        if position is not None:
            snippet["position"] = int(position)
        return self._execute(
            self._service.playlistItems().insert(part="snippet", body={"snippet": snippet}),
            "playlistItems.insert",
        )

    def related_video_field(self, candidates: list[str]) -> tuple[str, str] | None:
        """Look up a Shorts→long-form "related video" field in the live discovery document.

        YouTube Studio lets creators set a Short's related video, but (as of discovery revision
        20261104) the Data API v3 ``Video`` resource exposes no such property. Rather than
        hard-coding that, inspect the discovery schemas at runtime so the pipeline starts using
        the field automatically if Google adds one under any of the configured names.
        Returns ``(part, field)`` or ``None``.
        """
        schemas = (getattr(self._service, "_rootDesc", None) or {}).get("schemas") or {}
        part_schemas = {"snippet": "VideoSnippet", "status": "VideoStatus", "contentDetails": "VideoContentDetails"}
        for part, schema_name in part_schemas.items():
            props = (schemas.get(schema_name) or {}).get("properties") or {}
            for name in candidates:
                if name in props:
                    return part, name
        return None

    def discovery_revision(self) -> str:
        return str((getattr(self._service, "_rootDesc", None) or {}).get("revision") or "")
