"""HTTP front door: JSON API under /api, test coverage reports under /coverage, the single-page client under /."""
from __future__ import annotations

import json
import logging
import socket
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit

from flask import Flask, Response, redirect, request, send_from_directory, session
from ronovo_portfolio_auth import portfolio_sso, web_session
from ronovo_portfolio_auth.accounts import PASSWORD_RULE, USERNAME_RULE, AccountError
from ronovo_portfolio_auth.security_questions import QUESTIONS
from werkzeug.serving import BaseWSGIServer, WSGIRequestHandler
from werkzeug.serving import make_server as make_wsgi_server

from casino import APP_NAME, APP_VERSION
from casino.accounts import Accounts
from casino.config import ACHIEVEMENTS_PATH, COVERAGE_DIR, DB_PATH, DIFFICULTIES, TABLES_DIR, load_starting_chips
from casino.engine.chips import CHIP_VALUES
from casino.engine.db import Character, Database
from casino.engine.game import Game
from casino.games import load_games
from casino.web.floor import ApiError, Floor, Seat

STATIC_DIR = Path(__file__).resolve().parent / "static"
MIME_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
              ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
SSO_ERROR_PARAM = "sso_error"
MAX_BODY_BYTES = 64 * 1024
MAX_DRAIN_BYTES = 1024 * 1024
JSON_TYPE = "application/json; charset=utf-8"
COMMON_HEADERS = {"X-Content-Type-Options": "nosniff"}
JSON_HEADERS = {"Cache-Control": "no-store"}
STATIC_HEADERS = {"Cache-Control": "no-cache"}


@dataclass
class Reply:
    body: dict[str, Any]
    status: int = 200


class CasinoApp:
    """Routes API requests to accounts and the floor. The login and the chosen character are in Flask's session."""

    def __init__(self, db: Database, games: list[Game], floor: Floor | None = None):
        self.db = db
        self.accounts = Accounts(db)
        self.login = web_session.LoginSession(self.accounts)
        self.floor = floor or Floor(db, games)
        self._difficulties = [{"key": key, "label": f"{key} - {load_starting_chips(key).total:,} credits"}
                              for key in DIFFICULTIES]
        self._seated: dict[tuple[str, str], Callable[[Seat, Any], dict[str, Any]]] = {
            ("GET", "lobby"): lambda seat, data: self.floor.lobby(seat),
            ("GET", "profile"): lambda seat, data: self.floor.profile(seat),
            ("GET", "cashier"): lambda seat, data: self.floor.snapshot(seat),
            ("POST", "start-over"): lambda seat, data: self.floor.start_over(seat),
            ("POST", "cashier"): self.floor.exchange,
        }

    def dispatch(self, method: str, path: str, data: Any) -> Reply:
        try:
            return self._route(method, [part for part in path.split("/") if part], data)
        except ApiError as error:
            return Reply({"error": error.message}, error.status)
        except AccountError as error:
            return Reply({"error": str(error)}, 400)

    def _route(self, method: str, parts: list[str], data: Any) -> Reply:
        if not isinstance(data, dict):
            raise ApiError(400, "Requests must be JSON objects.")
        route = (method, "/".join(parts))

        if route == ("GET", "session"):
            return self._session_reply()
        if route == ("POST", "register"):
            self.login.log_in(self.accounts.register(data.get("username"), data.get("password"),
                                                     data.get("question"), data.get("answer")))
            return self._session_reply()
        if route == ("POST", "login"):
            self.login.log_in(self.accounts.check_login(data.get("username"), data.get("password")))
            return self._session_reply()
        if route == ("POST", "portfolio/link"):
            self.login.link_waiting(data.get("username"), data.get("password"))
            return self._session_reply()
        if route == ("POST", "portfolio/new"):
            self.login.create_waiting()
            return self._session_reply()
        if route == ("POST", "reset-question"):
            return Reply({"question": self.accounts.security_question(data.get("username"))})
        if route == ("POST", "reset-password"):
            self.accounts.reset_password(data.get("username"), data.get("answer"), data.get("password"))
            return Reply({"reset": True})
        if route == ("POST", "logout"):
            self.login.log_out()
            return self._session_reply()

        account = self.login.account()
        if account is None:
            raise ApiError(401, "Log in to play.")
        if route == ("POST", "characters"):
            session["character_id"] = self.accounts.create_character(account, data.get("name"),
                                                                     data.get("difficulty")).id
            return self._session_reply()
        if route == ("POST", "characters/select"):
            # With id null the player stands up, to choose again.
            if data.get("id") is not None and self.accounts.character(account, data["id"]) is None:
                raise AccountError("That character isn't on your account.")
            session["character_id"] = data.get("id")
            return self._session_reply()

        character = self.character()
        if character is None:
            raise ApiError(409, "Choose a character first.")
        seat = self.floor.seat(character)
        with seat.lock:
            if route in self._seated:
                return Reply(self._seated[route](seat, data))
            if parts[:1] == ["tables"] and len(parts) in (2, 3):
                key, verb = parts[1], parts[2] if len(parts) == 3 else None
                if method == "GET" and verb is None:
                    return Reply(self.floor.table(seat, key))
                if method == "POST" and verb == "start":
                    return Reply(self.floor.start(seat, key, data.get("bets")))
                if method == "POST" and verb == "act":
                    return Reply(self.floor.act(seat, key, data.get("action")))
                if method == "POST" and verb == "leave":
                    return Reply(self.floor.leave(seat, key))
        raise ApiError(404, "Not found.")

    def answer(self, method: str, path: str, data: Any) -> Reply:
        """`dispatch`, with any unexpected error logged and turned into a 500 reply."""
        try:
            return self.dispatch(method, path, data)
        except Exception:
            traceback.print_exc()
            return Reply({"error": "Something went wrong at the table."}, 500)

    def character(self) -> Character | None:
        """The character the logged-in player has sat down as."""
        account = self.login.account()
        return account and self.accounts.character(account, session.get("character_id"))

    def _session_reply(self) -> Reply:
        account, character = self.login.account(), self.character()
        view: dict[str, Any] = {"app": APP_NAME, "user": None, "characters": [],
                                "portfolio": portfolio_sso.enabled(),
                                "portfolio_url": portfolio_sso.portfolio_url(),
                                "portfolio_pending": self.login.waiting_name(),
                                "questions": QUESTIONS, "username_rule": USERNAME_RULE,
                                "password_rule": PASSWORD_RULE,
                                "character": None, "chip_values": CHIP_VALUES, "difficulties": self._difficulties}
        if account:
            view["user"] = account.username
            credits = self.db.character_credits(account.id)
            view["characters"] = [{"id": c.id, "name": c.name, "difficulty": c.difficulty, "credits": credits[c.id]}
                                  for c in self.db.list_characters(account.id)]
            view["character"] = character.id if character else None
        return Reply(view)


def static_file(url_path: str) -> tuple[str, bytes] | None:
    """Content type and bytes of a client file, or None if the path is outside the static folder or not served."""
    path = (STATIC_DIR / (url_path.lstrip("/") or "index.html")).resolve()
    if STATIC_DIR not in path.parents or not path.is_file() or path.suffix not in MIME_TYPES:
        return None
    return MIME_TYPES[path.suffix], path.read_bytes()


def parse_json_body(content_type: str, body: bytes) -> Any:
    # Browsers can't send JSON cross-site without a preflight, so this also blocks forged form posts.
    if content_type.split(";")[0].strip().lower() != "application/json":
        raise ApiError(415, "Send JSON.")
    try:
        return json.loads(body or b"{}")
    except (ValueError, RecursionError):
        raise ApiError(400, "Malformed JSON.") from None


def content_security_policy() -> str:
    """The page loads its fonts from Google Fonts, and may ask the portfolio which account the browser is logged
    in to."""
    connect = "'self'"
    if portfolio_sso.enabled():
        portfolio = urlsplit(portfolio_sso.portfolio_url())
        connect += f" {portfolio.scheme}://{portfolio.netloc}"
    return (f"default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
            f"font-src 'self' https://fonts.gstatic.com; connect-src {connect}; frame-ancestors 'none'")


def json_response(body: dict[str, Any], status: int = 200, close: bool = False) -> Response:
    headers = dict(JSON_HEADERS)
    if close:
        headers["Connection"] = "close"
    return Response(json.dumps(body), status, headers, content_type=JSON_TYPE)


def drain(length: int) -> None:
    """Read and throw away an oversized body, up to a limit, so the refusal can be delivered."""
    remaining = min(length, MAX_DRAIN_BYTES)
    while remaining > 0:
        chunk = request.stream.read(min(remaining, 64 * 1024))
        if not chunk:
            break
        remaining -= len(chunk)


def open_casino() -> CasinoApp:
    """The casino in the configured database, with every table loaded."""
    db = Database(DB_PATH)
    db.initialize(ACHIEVEMENTS_PATH)
    return CasinoApp(db, load_games(TABLES_DIR))


def create_app(casino: CasinoApp | None = None) -> Flask:
    """The web app around a casino. With no casino it opens the one in the configured database."""
    if casino is None:
        casino = open_casino()
    app = Flask(__name__, static_folder=None)
    web_session.configure(app, "casino", Path(casino.db.path).parent)

    def portfolio_login(portfolio_account: dict[str, str]) -> Response:
        casino.login.portfolio_login(portfolio_account)
        return redirect("/")

    def portfolio_error(reason: str) -> Response:
        return redirect("/?" + urlencode({SSO_ERROR_PARAM: portfolio_sso.LOGIN_MESSAGES[reason]}))

    portfolio_sso.add_flask_routes(app, "casino", portfolio_login, portfolio_error)

    @app.before_request
    def read_body() -> Response | None:
        if request.method != "POST":
            return None
        length = request.content_length
        if length is None:
            return json_response({"error": "Content-Length required."}, 411, close=True)
        if length > MAX_BODY_BYTES:
            drain(length)
            return json_response({"error": "Request too large."}, 413, close=True)
        # The body is read even for requests about to be refused: closing a socket with unread data resets
        # the connection, and the client would see that instead of the error message.
        request.get_data()
        return None

    @app.after_request
    def common_headers(response: Response) -> Response:
        response.headers.update(COMMON_HEADERS)
        return response

    @app.route("/api/", defaults={"path": ""}, methods=["GET", "POST"])
    @app.route("/api/<path:path>", methods=["GET", "POST"])
    def api(path: str) -> Response:
        data: Any = {}
        if request.method == "POST":
            try:
                data = parse_json_body(request.headers.get("Content-Type", ""), request.get_data())
            except ApiError as error:
                return json_response({"error": error.message}, error.status)
        reply = casino.answer(request.method, path, data)
        return json_response(reply.body, reply.status)

    @app.get("/coverage/", defaults={"path": ""})
    @app.get("/coverage/<path:path>")
    def coverage(path: str) -> Response:
        """The test coverage reports. Their pages run inline scripts, so they are served without the client's CSP."""
        if not path or path.endswith("/"):
            path += "index.html"
        return send_from_directory(COVERAGE_DIR, path)

    @app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
    @app.route("/<path:path>", methods=["GET", "POST"])
    def client(path: str) -> Response:
        if request.method == "POST":
            return json_response({"error": "Not found."}, 404)
        found = static_file(path)
        if found is None:
            return Response(b"Not found", 404, content_type="text/plain; charset=utf-8")
        content_type, payload = found
        return Response(payload, headers={**STATIC_HEADERS, "Content-Security-Policy": content_security_policy()},
                        content_type=content_type)

    return app


class RequestHandler(WSGIRequestHandler):
    # A client that stops sending mid-request frees its thread after this many seconds.
    timeout = 30


def make_server(casino: CasinoApp, host: str, port: int, verbose: bool = False) -> BaseWSGIServer:
    if not verbose:
        logging.getLogger("werkzeug").setLevel(logging.WARNING)
    return make_wsgi_server(host, port, create_app(casino), threaded=True, request_handler=RequestHandler)


def lan_address() -> str | None:
    """This machine's address on the local network, for telling other players where to connect."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # Connecting a UDP socket sends nothing; it only makes the OS pick the outgoing interface.
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
    except OSError:
        return None


def serve(app: CasinoApp, host: str, port: int, verbose: bool = False) -> None:
    server = make_server(app, host, port, verbose)
    print(f"{APP_NAME} v{APP_VERSION} is open.")
    print(f"  On this computer:    http://localhost:{port}")
    if host in ("0.0.0.0", "::"):
        address = lan_address()
        if address:
            print(f"  For other players:   http://{address}:{port}")
    print("Press Ctrl+C to close the casino.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        print("\nThanks for playing!")
