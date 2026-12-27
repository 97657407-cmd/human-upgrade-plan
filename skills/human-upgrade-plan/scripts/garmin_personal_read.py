"""Exchange a local Garmin China Personal API key for a short-lived token and read recent activity and sleep.

The key is read from GARMIN_PERSONAL_API_KEY or %USERPROFILE%\\.config\\garmin\\connect-personal-api-key.
Nothing secret is printed.
"""

from __future__ import annotations

import json
import os
import sys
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


def key_path() -> Path:
    root = os.environ.get("USERPROFILE") or str(Path.home())
    return Path(root) / ".config" / "garmin" / "connect-personal-api-key"


def load_key() -> str:
    env = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    if env:
        return env
    path = key_path()
    if not path.is_file():
        raise SystemExit(f"no key file: {path}")
    return path.read_text(encoding="utf-8").strip()


def request(url: str, headers: dict[str, str], method: str = "GET") -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return exc.code, body


def token_from(body: str) -> str:
    data = json.loads(body)
    for name in ("access_token", "accessToken", "token"):
        value = data.get(name)
        if isinstance(value, str) and value:
            return value
    raise SystemExit("token response had no access token field")


def summarize(name: str, status: int, body: str) -> str:
    if status != 200:
        return f"{name}: http {status}"
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return f"{name}: http 200, not json"
    if isinstance(data, list):
        return f"{name}: {len(data)} rows"
    if isinstance(data, dict):
        for key in ("activities", "sleeps", "items", "data"):
            rows = data.get(key)
            if isinstance(rows, list):
                return f"{name}: {len(rows)} rows"
        return f"{name}: object keys {', '.join(list(data)[:8])}"
    return f"{name}: http 200"


def main() -> None:
    key = load_key()
    status, body = request(
        HOST + TOKEN_PATH,
        {"Authorization": f"ApiKey {key}", "Accept": "application/json"},
        method="POST",
    )
    if status != 200:
        raise SystemExit(f"token: http {status}")
    token = token_from(body)
    print("token: ok")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    end = date.today()
    start = end - timedelta(days=7)
    for name, path in READS:
        path = path.format(start=start.isoformat(), end=end.isoformat())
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
