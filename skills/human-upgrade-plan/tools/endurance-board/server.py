#!/usr/bin/env python3
"""Local-only HTTP server for the Endurance Board.

Runtime requirements: Python 3.10+ and its standard library only.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from endurance import __version__
from endurance.errors import AppError, ValidationError
from endurance.service import EnduranceService

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
APP_ID = "endurance-board"
PORT_RANGE = range(8765, 8786)
MAX_BODY_BYTES = 8 * 1024 * 1024
SESSION_TTL_SECONDS = 12 * 60 * 60
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; font-src 'self'; object-src 'none'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)


def default_data_dir():
    override = os.environ.get("ENDURANCE_DATA_DIR")
    if override:
        return Path(override).expanduser()
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "EnduranceBoard"
    return Path.home() / ".local" / "share" / "EnduranceBoard"


class SessionStore:
    def __init__(self):
        self._sessions = {}
        self._lock = threading.Lock()

    def create(self):
        sid = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            self._sessions[sid] = {"csrf": csrf, "created": now}
        return sid, csrf

    def get(self, sid):
        if not sid:
            return None
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            item = self._sessions.get(sid)
            return dict(item) if item else None

    def _prune_locked(self, now):
        expired = [sid for sid, item in self._sessions.items()
                   if now - item["created"] > SESSION_TTL_SECONDS]
        for sid in expired:
            self._sessions.pop(sid, None)
        if len(self._sessions) > 500:
            for sid, _item in sorted(self._sessions.items(), key=lambda kv: kv[1]["created"])[:100]:
                self._sessions.pop(sid, None)


class EnduranceServer(ThreadingHTTPServer):
    daemon_threads = True
    block_on_close = False
    allow_reuse_address = False

    def __init__(self, address, service, web_dir=WEB_DIR, verbose=False):
        self.service = service
        self.web_dir = Path(web_dir)
        self.verbose = verbose
        self.sessions = SessionStore()
        super().__init__(address, EnduranceHandler)

    def handle_error(self, request, client_address):
        # Browsers routinely close idle keep-alive sockets; those disconnects
        # are not server errors and should not dump a traceback into the
        # double-click console window.
        error = sys.exc_info()[1]
        if isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class EnduranceHandler(BaseHTTPRequestHandler):
    server_version = "EnduranceBoard/" + __version__
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------- primitives
    def log_message(self, fmt, *args):
        if getattr(self.server, "verbose", False):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")

    def _send_bytes(self, status, body, content_type="application/json; charset=utf-8",
                    extra_headers=None):
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if content_type.startswith("text/html") or content_type.startswith("text/javascript"):
            self.send_header("Content-Security-Policy", CSP)
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status, data, extra_headers=None):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8", extra_headers)

    def _send_error(self, error):
        payload = {"error": error.message, "code": error.code}
        if error.details is not None:
            payload["details"] = error.details
        self._send_json(error.status, payload)

    # ----------------------------------------------------------------- guards
    def _host_allowed(self):
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_address[1]
        return host in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _allowed_origins(self):
        port = self.server.server_address[1]
        return {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    def _cookie_sid(self):
        raw = self.headers.get("Cookie") or ""
        if not raw:
            return None
        try:
            cookie = SimpleCookie()
            cookie.load(raw)
        except Exception:
            return None
        morsel = cookie.get("endurance_sid")
        return morsel.value if morsel else None

    def _new_session_cookie(self):
        sid, csrf = self.server.sessions.create()
        cookie = (f"endurance_sid={sid}; Path=/; HttpOnly; SameSite=Strict; "
                  f"Max-Age={SESSION_TTL_SECONDS}")
        return sid, csrf, cookie

    def _require_same_origin_and_token(self):
        origin = (self.headers.get("Origin") or "").strip().lower()
        if origin not in self._allowed_origins():
            raise AppError("写请求来源校验失败。请从本机看板页面操作。", status=403,
                           code="bad_origin")
        fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if fetch_site and fetch_site != "same-origin":
            raise AppError("只接受同源页面发起的写请求。", status=403, code="bad_fetch_site")
        sid = self._cookie_sid()
        session = self.server.sessions.get(sid)
        token = self.headers.get("X-CSRF-Token") or ""
        if not session or not token or not hmac.compare_digest(session["csrf"], token):
            raise AppError("会话已失效或防伪令牌缺失，请刷新页面后重试；本次没有保存更改。",
                           status=403, code="bad_csrf")

    def _read_json_body(self):
        if self.headers.get("Transfer-Encoding"):
            raise AppError("不支持分块传输，请发送带 Content-Length 的 JSON。", status=411,
                           code="length_required")
        content_type = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise AppError("写请求必须使用 application/json。", status=415,
                           code="unsupported_media_type")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise AppError("Content-Length 无效。", status=400) from exc
        if length <= 0:
            raise ValidationError("请求内容不能为空")
        if length > MAX_BODY_BYTES:
            raise AppError("文件或请求过大，最大支持 8 MB。", status=413, code="payload_too_large")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AppError("请求内容不是有效的 UTF-8 JSON。", status=400, code="invalid_json") from exc
        if not isinstance(data, dict):
            raise ValidationError("请求 JSON 顶层必须是对象")
        return data

    # ---------------------------------------------------------------- routing
    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._method_not_allowed()

    def do_PATCH(self):
        self._method_not_allowed()

    def do_DELETE(self):
        self._method_not_allowed()

    def _method_not_allowed(self):
        self._send_json(405, {"error": "不支持的请求方法", "code": "method_not_allowed"})

    def _dispatch(self, method):
        try:
            if not self._host_allowed():
                raise AppError("Host 校验失败。只允许通过 127.0.0.1 或 localhost 访问。",
                               status=400, code="bad_host")
            parsed = urlsplit(self.path)
            path = parsed.path
            if path.startswith("/api/"):
                if method in ("GET", "HEAD"):
                    self._handle_api_get(path, parsed.query)
                elif method == "POST":
                    self._handle_api_post(path)
                else:
                    self._method_not_allowed()
            else:
                if method not in ("GET", "HEAD"):
                    self._method_not_allowed()
                    return
                self._serve_static(path)
        except AppError as error:
            self._send_error(error)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            traceback.print_exc()
            try:
                self._send_json(500, {"error": "本地服务处理失败，本次没有确认任何更改。请查看启动窗口日志。",
                                      "code": "internal_error"})
            except Exception:
                pass

    def _serve_static(self, path):
        entry = STATIC_FILES.get(path)
        if entry is None:
            self._send_bytes(404, "未找到页面资源".encode("utf-8"), "text/plain; charset=utf-8")
            return
        file_name, content_type = entry
        target = self.server.web_dir / file_name
        try:
            body = target.read_bytes()
        except OSError:
            self._send_bytes(404, "未找到页面资源".encode("utf-8"), "text/plain; charset=utf-8")
            return
        self._send_bytes(200, body, content_type)

    def _handle_api_get(self, path, query):
        if path == "/api/health":
            self._send_json(200, {"ok": True, "app": APP_ID, "version": __version__,
                                  "service": "endurance-board"})
            return
        params = parse_qs(query, keep_blank_values=True)
        if path == "/api/session":
            sid = self._cookie_sid()
            session = self.server.sessions.get(sid)
            headers = {}
            if session is None:
                _sid, csrf, cookie = self._new_session_cookie()
                headers["Set-Cookie"] = cookie
            else:
                csrf = session["csrf"]
            self._send_json(200, {"csrf_token": csrf, "timezone": "Asia/Shanghai"},
                            extra_headers=headers)
            return
        if path == "/api/state":
            mode = (params.get("mode") or ["personal"])[0]
            selected = (params.get("date") or [None])[0]
            self._send_json(200, self.server.service.get_state(mode, selected))
            return
        raise AppError("没有找到这个 API。", status=404, code="not_found")

    def _handle_api_post(self, path):
        self._require_same_origin_and_token()
        body = self._read_json_body()
        service = self.server.service
        mode = body.get("mode", "personal")
        if path == "/api/profile":
            payload = {key: value for key, value in body.items() if key != "mode"}
            result = service.save_profile(mode, payload)
            self._send_json(200, {"ok": True, "profile": result})
            return
        if path == "/api/plans/save":
            result = service.save_plan(mode, {key: value for key, value in body.items()
                                              if key != "mode"})
            self._send_json(200, {"ok": True, "plan": result})
            return
        if path == "/api/plans/move":
            result = service.move_plan(mode, {key: value for key, value in body.items()
                                              if key != "mode"})
            self._send_json(200, {"ok": True, "plan": result})
            return
        if path == "/api/activities/save":
            result = service.save_activity(mode, {key: value for key, value in body.items()
                                                 if key != "mode"})
            self._send_json(200, {"ok": True, "activity": result})
            return
        if path == "/api/checkins/save":
            result = service.save_checkin(mode, {key: value for key, value in body.items()
                                                if key != "mode"})
            self._send_json(200, {"ok": True, "checkin": result})
            return
        if path == "/api/import/preview":
            if "payload" not in body:
                raise ValidationError("缺少待导入的文件内容")
            result = service.preview_import(mode, body["payload"], body.get("filename", ""))
            self._send_json(200, result)
            return
        if path == "/api/import/confirm":
            result = service.confirm_import(mode, body.get("preview_id"))
            self._send_json(200, {"ok": True, **result})
            return
        if path == "/api/import/discard":
            self._send_json(200, service.discard_preview(mode, body.get("preview_id")))
            return
        if path == "/api/export/week-summary":
            summary = service.export_week_summary(mode, body)
            content = json.dumps(summary, ensure_ascii=False, indent=2).encode("utf-8")
            filename = f"endurance-week-{mode}-{summary['start']}.json"
            self._send_bytes(200, content, "application/json; charset=utf-8",
                             {"Content-Disposition": f'attachment; filename="{filename}"'})
            return
        if path == "/api/export":
            bundle = service.export_bundle(mode)
            content = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
            filename = f"endurance-{mode}-{service.today(mode)}.json"
            self._send_bytes(200, content, "application/json; charset=utf-8",
                             {"Content-Disposition": f'attachment; filename="{filename}"'})
            return
        if path == "/api/reset":
            result = service.reset_mode(mode, body.get("confirmation"))
            self._send_json(200, {"ok": True, **result})
            return
        raise AppError("没有找到这个 API。", status=404, code="not_found")


def create_server(service, port=0, host="127.0.0.1", web_dir=WEB_DIR, verbose=False):
    if host != "127.0.0.1":
        raise ValueError("The Endurance Board only binds to 127.0.0.1")
    return EnduranceServer((host, port), service, web_dir=web_dir, verbose=verbose)


def _existing_board_url():
    for port in PORT_RANGE:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.25) as response:
                data = json.loads(response.read().decode("utf-8"))
            if data.get("app") == APP_ID and data.get("service") == "endurance-board":
                return f"http://127.0.0.1:{port}"
        except (OSError, ValueError, urllib.error.URLError):
            continue
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="人类耐力变强计划 · 本地训练看板")
    parser.add_argument("--port", type=int, default=None,
                        help="端口（默认从 8765 起重试；仅绑定 127.0.0.1）")
    parser.add_argument("--data-dir", default=None,
                        help="数据根目录（默认 %%LOCALAPPDATA%%\\EnduranceBoard）")
    parser.add_argument("--open", action="store_true", help="启动后打开默认浏览器")
    parser.add_argument("--no-browser", action="store_true", help="不打开浏览器（测试/排障用）")
    parser.add_argument("--verbose", action="store_true", help="在窗口打印访问日志")
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir).expanduser() if args.data_dir else default_data_dir()
    service = EnduranceService(data_dir)

    # A second double-click should reuse the already running local board.
    if args.port is None and args.open and not args.no_browser:
        existing = _existing_board_url()
        if existing:
            print("看板已在运行：" + existing)
            webbrowser.open(existing)
            return 0

    if args.port is not None:
        ports = [args.port]
    else:
        ports = list(PORT_RANGE)
    httpd = None
    for port in ports:
        try:
            httpd = create_server(service, port=port, verbose=args.verbose)
            break
        except OSError:
            continue
    if httpd is None:
        print("[错误] 无法绑定本地端口 8765–8785。请确认没有其他程序占用，或手动指定 --port。",
              file=sys.stderr)
        return 1
    port = httpd.server_address[1]
    url = f"http://127.0.0.1:{port}"
    print("=" * 62)
    print("  人类耐力变强计划 · 本地训练看板")
    print("  页面地址： " + url)
    print("  数据目录： " + str(data_dir))
    print("  仅监听 127.0.0.1，不开放局域网。")
    print("  保持本窗口打开；按 Ctrl+C 或关闭窗口即可停止。")
    print("=" * 62)
    sys.stdout.flush()
    if args.open and not args.no_browser:
        threading.Timer(0.35, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n正在关闭本地看板…")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
