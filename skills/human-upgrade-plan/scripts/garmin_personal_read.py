"""Read recent Garmin China activity, sleep, and heart-rate zones.

The one-year Personal API key in GARMIN_PERSONAL_API_KEY or
%USERPROFILE%\\.config\\garmin\\connect-personal-api-key is the login.
A bearer token lasts at most 24 hours and is cached, then replaced from
that key with no new sign-in. Nothing secret is printed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

HOST = "https://personal.connectapi.garmin.cn"
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
READS = (
    ("activities", "/activitylist-service/activities/search/activities?start=0&limit=3"),
    ("sleep", "/sleep-service/sleep/dailySleepSummariesByDate?startDate={start}&endDate={end}"),
    ("heart_rate_zones", "/biometric-service/heartRateZones/v2"),
)
RENEW_BEFORE_SECONDS = 3600


def config_dir() -> Path:
    root = os.environ.get("USERPROFILE") or str(Path.home())
    return Path(root) / ".config" / "garmin"


def key_path() -> Path:
    return config_dir() / "connect-personal-api-key"


def cache_path() -> Path:
    return config_dir() / "connect-personal-api-bearer-token.json"


def load_key() -> str:
    env = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    if env:
        return env
    path = key_path()
    if not path.is_file():
        raise SystemExit(f"no key file: {path}")
    return path.read_text(encoding="utf-8").strip()


def key_mark(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def request(url: str, headers: dict[str, str], method: str = "GET") -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body


def token_from(body: str) -> tuple[str, int]:
    data = json.loads(body)
    token = ""
    for name in ("access_token", "accessToken", "token"):
        value = data.get(name)
        if isinstance(value, str) and value:
            token = value
            break
    if not token:
        raise SystemExit("token response had no access token field")
    expires_at = jwt_expiry(token)
    if expires_at is None:
        expires_at = int(time.time()) + 23 * 3600
    return token, expires_at


def jwt_expiry(token: str) -> int | None:
    parts = token.split(".")
    if len(parts) != 3:
        return None
    payload = parts[1]
    padding = "=" * (-len(payload) % 4)
    try:
        raw = base64.urlsafe_b64decode(payload + padding)
        data = json.loads(raw)
    except (ValueError, json.JSONDecodeError):
        return None
    exp = data.get("exp")
    if isinstance(exp, (int, float)):
        return int(exp)
    return None


def read_cache(mark: str) -> str | None:
    path = cache_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    token = data.get("access_token")
    expires_at = data.get("expires_at")
    if data.get("key_mark") != mark or not isinstance(token, str) or not token:
        return None
    if not isinstance(expires_at, (int, float)):
        return None
    if expires_at - time.time() <= RENEW_BEFORE_SECONDS:
        return None
    return token


def write_cache(mark: str, token: str, expires_at: int) -> None:
    path = cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"key_mark": mark, "access_token": token, "expires_at": expires_at},
            ensure_ascii=True,
        ),
        encoding="utf-8",
    )


def exchange(key: str) -> str:
    status, body = request(
        HOST + TOKEN_PATH,
        {"Authorization": f"ApiKey {key}", "Accept": "application/json"},
        method="POST",
    )
    if status != 200:
        raise SystemExit(f"token: http {status}")
    token, expires_at = token_from(body)
    write_cache(key_mark(key), token, expires_at)
    return token


def bearer(key: str, force: bool = False) -> str:
    if not force:
        cached = read_cache(key_mark(key))
        if cached:
            return cached
    return exchange(key)


def summarize(name: str, status: int, body: str) -> str:
    if status != 200:
        return f"{name}: http {status}"
    if not body.strip():
        return f"{name}: empty"
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return f"{name}: http 200, not json"
    if isinstance(data, list):
        return f"{name}: {len(data)} rows"
    if isinstance(data, dict):
        for field in ("activities", "sleeps", "items", "data"):
            rows = data.get(field)
            if isinstance(rows, list):
                return f"{name}: {len(rows)} rows"
        return f"{name}: object keys {', '.join(list(data)[:8])}"
    return f"{name}: http 200"


def main() -> None:
    key = load_key()
    token = bearer(key)
    print("login: key on file, token ready")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    end = date.today()
    start = end - timedelta(days=7)
    refreshed = False
    for name, path in READS:
        path = path.format(start=start.isoformat(), end=end.isoformat())
        read_status, read_body = request(HOST + path, headers)
        if read_status == 401 and not refreshed:
            token = bearer(key, force=True)
            headers["Authorization"] = f"Bearer {token}"
            refreshed = True
            read_status, read_body = request(HOST + path, headers)
        print(summarize(name, read_status, read_body))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001
        print(f"failed: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from exc
