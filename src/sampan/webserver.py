"""The HTTP side of `sampan web` (0.40, W1): read-only, 127.0.0.1 only, one single-use token.

What it does and does not do (docs/en/web.md):
- Every route is in ROUTES with what it is (read or write), whether it needs the key and whether it checks who owns the
  session. A test fails when a route is missing there. W1 has no write route: every method but GET is answered 405, and
  the one POST (`/api/redeem`) only trades the token for a key.
- The token is printed once, at the start. The first redemption trades it for a key (kept in the browser's
  sessionStorage, sent in a header, never in a cookie). A second redemption, with any token, kills the service: every key
  is dropped, the terminal says so, and the server has to be started again.
- Host must be a loopback name; a request with another Origin is refused; every response carries the CSP and friends.

A guard against accidents, not a security boundary: an agent that starts `sampan web` in a tmux pane of its own can read
the token from there (docs/en/web.md, "What this does not protect").
"""
import hmac
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

STATIC_DIR = Path(__file__).with_name("webstatic")
IDLE_S = 30 * 60
KEY_HEADER = "X-Sampan-Key"
LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "[::1]")
MAX_BODY = 4096
MAX_PARALLEL = 6
MAX_CACHE = 64
MAX_NAME = 100

CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
HEADERS = {
    "Content-Security-Policy": CSP, "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
}

READ, WRITE = "read", "write"


@dataclass(frozen=True)
class Route:
    method: str
    pattern: str  # a regex over the whole path; groups are the arguments
    kind: str  # READ or WRITE
    key: bool  # needs the key header
    owner_check: bool  # the handler refuses a session that is not the viewer's own
    confirm: str  # "" (W1 has no write, so no confirmation level)
    handler: str  # name of a method of Pages


ROUTES = (
    Route("GET", r"/", READ, False, False, "", "static_index"),
    Route("GET", r"/app\.js", READ, False, False, "", "static_js"),
    Route("GET", r"/style\.css", READ, False, False, "", "static_css"),
    Route("GET", r"/api/overview", READ, True, False, "", "overview"),
    Route("GET", r"/api/session/([^/]+)", READ, True, False, "", "session"),
    Route("GET", r"/api/session/([^/]+)/snapshot", READ, True, True, "", "snapshot"),
    Route("GET", r"/api/dispatches", READ, True, False, "", "dispatches"),
    Route("GET", r"/api/dispatch/([^/]+)", READ, True, False, "", "dispatch"),
    Route("GET", r"/api/settings", READ, True, False, "", "settings"),
    Route("GET", r"/api/diagnostics", READ, True, False, "", "diagnostics"),
    Route("POST", r"/api/redeem", READ, False, False, "", "redeem"),  # trades the token for a key; changes no sampan state
)
_COMPILED = [(r, re.compile(r.pattern)) for r in ROUTES]


class Auth:
    """The token and the keys. One redemption; a second one ends the service."""

    def __init__(self, *, clock=time.monotonic, say=print):
        self.token = secrets.token_urlsafe(32)
        self.key = None
        self.dead = False
        self.say = say
        self.clock = clock
        self.last = clock()
        self.lock = threading.Lock()

    def redeem(self, given, source=""):
        """(key or None, status): 200 the key; 403 a wrong token; 410 the service is dead (a second redemption, or already dead)."""
        with self.lock:
            if self.dead:
                return None, 410
            if self.key is not None:  # already redeemed: whatever is sent now, the service ends
                self.dead = True
                self.key = None
                self.say(f"⚠ 權杖已經用過一次，卻又有人來兌換（來源 {source}）：服務已失效、所有密鑰作廢。請重新執行 sampan web。")
                return None, 410
            if not isinstance(given, str) or not hmac.compare_digest(given.encode(), self.token.encode()):
                return None, 403
            self.key = secrets.token_urlsafe(32)
            self.last = self.clock()
            self.say(f"網址已兌換（來源 {source}）。如果不是你，按 Ctrl-C 結束它。")
            return self.key, 200

    def check(self, given):
        """True when given is the live key; an idle service (IDLE_S without a request) drops it."""
        with self.lock:
            if self.dead or self.key is None or not isinstance(given, str):
                return False
            if self.clock() - self.last > IDLE_S:  # the service ends: the token is not usable again either
                self.dead = True
                self.key = None
                self.say("閒置超過 30 分鐘：服務已失效、密鑰作廢。請重新執行 sampan web 取得新網址。")
                return False
            ok = hmac.compare_digest(given.encode(), self.key.encode())
            if ok:
                self.last = self.clock()
            return ok


def host_ok(host):
    """A loopback host name with any port (an SSH tunnel gives another local port)."""
    if not host:
        return False
    name = host.rsplit(":", 1)[0] if not host.endswith("]") and ":" in host else host
    if host.startswith("["):
        name = host.split("]")[0] + "]"
    return name.lower() in LOOPBACK_HOSTS


class Pages:
    """The handlers: each returns (status, content_type, body bytes)."""

    def __init__(self, reader, auth, *, ttl=3.0, clock=time.monotonic):
        self.reader, self.auth = reader, auth
        self.ttl, self.clock = ttl, clock
        self.cache = {}
        self.locks = {}
        self.lock = threading.Lock()

    def _cached(self, key, fn):
        kind = key[0] if isinstance(key, tuple) else key  # one lock per kind: a slow diagnostics page does not hold up the overview
        with self.lock:
            lock = self.locks.setdefault(kind, threading.Lock())
            if len(self.cache) > MAX_CACHE:  # session names come from the address: the cache must not grow with them
                oldest = sorted(self.cache, key=lambda k: self.cache[k][0])[:MAX_CACHE // 2]
                for k in oldest:
                    del self.cache[k]
        with lock:
            hit = self.cache.get(key)
            if hit and self.clock() - hit[0] < self.ttl:
                return hit[1]
            try:
                value = fn()
            except Exception as e:  # noqa: BLE001  a page that cannot be read says so, and the next poll tries again
                value = {"error": f"{type(e).__name__}: {e}"}
            self.cache[key] = (self.clock(), value)
            return value

    @staticmethod
    def _json(obj, status=200):
        return status, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False).encode()

    @staticmethod
    def _file(name, ctype):
        try:
            return 200, ctype, (STATIC_DIR / name).read_bytes()
        except OSError:
            return 404, "text/plain; charset=utf-8", b"not found"

    def static_index(self, **_):
        return self._file("index.html", "text/html; charset=utf-8")

    def static_js(self, **_):
        return self._file("app.js", "text/javascript; charset=utf-8")

    def static_css(self, **_):
        return self._file("style.css", "text/css; charset=utf-8")

    def overview(self, **_):
        return self._json(self._cached("overview", self.reader.overview))

    def session(self, args, **_):
        if len(args[0]) > MAX_NAME:
            return self._json({"error": "no such session"}, 404)
        got = self._cached(("session", args[0]), lambda: self.reader.session(args[0]))
        return self._json({"error": "no such session"}, 404) if got is None else self._json(got)

    def snapshot(self, args, **_):
        try:
            text, why = self.reader.snapshot(args[0])
        except Exception as e:  # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}"}, 500)
        if why == "no-session":
            return self._json({"error": "no such session"}, 404)
        if why == "not-yours":
            return self._json({"error": "not-yours"}, 403)
        if why:
            return self._json({"error": why}, 409)
        return self._json({"text": text})

    def dispatches(self, **_):
        return self._json(self._cached("dispatches", self.reader.dispatches))

    def dispatch(self, args, **_):
        try:
            got = self.reader.dispatch(args[0])
        except Exception as e:  # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}"}, 500)
        return self._json({"error": "no such dispatch"}, 404) if got is None else self._json(got)

    def settings(self, **_):
        return self._json(self._cached("settings", self.reader.settings))

    def diagnostics(self, **_):
        return self._json(self._cached("diagnostics", self.reader.diagnostics))

    def redeem(self, body=b"", source="", **_):
        try:
            token = json.loads(body.decode() or "{}").get("token")
        except (ValueError, AttributeError):
            token = None
        key, status = self.auth.redeem(token, source)
        if key is None:
            return self._json({"error": "dead" if status == 410 else "bad-token"}, status)
        return self._json({"key": key})


def make_handler(pages, auth, *, parallel=None):
    parallel = parallel or threading.BoundedSemaphore(MAX_PARALLEL)

    class Handler(BaseHTTPRequestHandler):
        server_version = "sampan-web"
        sys_version = ""
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):  # no access log: a path can carry a session name
            pass

        def _send(self, status, ctype, body, extra=()):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (*HEADERS.items(), *extra):
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_error(self, code, message=None, explain=None):  # the library's own answers (a bad request line…) carry the headers too
            self._text(code, message or "error")

        def _text(self, status, text, extra=()):
            self._send(status, "text/plain; charset=utf-8", text.encode(), extra)

        def _origin_ok(self):
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            return origin == f"http://{self.headers.get('Host', '')}"

        def _handle(self):
            if auth.dead:
                return self._text(410, "service ended; start sampan web again")
            if not host_ok(self.headers.get("Host", "")):
                return self._text(403, "bad host")
            if not self._origin_ok():
                return self._text(403, "bad origin")
            path = unquote(urlsplit(self.path).path)
            allowed, match = [], None
            for route, rx in _COMPILED:
                m = rx.fullmatch(path)
                if m:
                    allowed.append(route.method)
                    if route.method == self.command:
                        match = (route, m)
            if match is None:
                if allowed:
                    return self._text(405, "method not allowed", [("Allow", ", ".join(sorted(set(allowed))))])
                if self.command != "GET":
                    return self._text(405, "method not allowed", [("Allow", "GET")])
                return self._text(404, "not found")
            route, m = match
            if route.method == "POST" and self.headers.get("Origin") is None:
                return self._text(403, "origin required")
            if route.key and not auth.check(self.headers.get(KEY_HEADER)):
                return self._text(401, "key required")
            body = b""
            if route.method == "POST":
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if not 0 <= n <= MAX_BODY:
                    return self._text(413, "body too large")
                body = self.rfile.read(n)
            if not parallel.acquire(blocking=False):
                return self._text(503, "busy", [("Retry-After", "2")])
            try:
                source = f"{self.client_address[0]}:{self.client_address[1]}"
                try:
                    status, ctype, data = getattr(pages, route.handler)(args=m.groups(), body=body, source=source)
                except Exception as e:  # noqa: BLE001  never a dropped connection or a traceback on the terminal
                    status, ctype, data = Pages._json({"error": f"{type(e).__name__}"}, 500)
            finally:
                parallel.release()
            self._send(status, ctype, data)
            if auth.dead:  # the second redemption: stop at once
                threading.Thread(target=self.server.shutdown, daemon=True).start()

        do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _handle

    return Handler


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def create(reader, *, port=0, say=print, clock=time.monotonic):
    """(server, auth): bound to 127.0.0.1 only. The address is never configurable."""
    auth = Auth(say=say, clock=clock)
    pages = Pages(reader, auth, clock=clock)
    server = WebServer(("127.0.0.1", port), make_handler(pages, auth))
    server.pages = pages
    return server, auth
