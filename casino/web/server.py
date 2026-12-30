"""HTTP front door: JSON API under /api, test coverage reports under /coverage, the single-page client under /."""
from __future__ import annotations

import functools
import json
import logging
import socket
import traceback
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode, urlsplit

from flask import Blueprint, Flask, Response, g, redirect, request, send_from_directory, session
from ronovo_portfolio_auth import portfolio_sso, web_session
from ronovo_portfolio_auth.accounts import PASSWORD_RULE, USERNAME_RULE, Account, AccountError
from ronovo_portfolio_auth.security_questions import QUESTIONS
from werkzeug.serving import BaseWSGIServer, WSGIRequestHandler
from werkzeug.serving import make_server as make_wsgi_server

from casino import APP_NAME, APP_VERSION
from casino.accounts import MAX_CHARACTER_NAME, Accounts
from casino.config import ACHIEVEMENTS_PATH, COVERAGE_DIR, DB_PATH, DIFFICULTIES, TABLES_DIR, load_starting_chips
from casino.engine.bets import BetError
from casino.engine.chips import CHIP_VALUES
from casino.engine.db import Character, Database
from casino.engine.game import Game
from casino.games import load_games
from casino.web.floor import Floor
from casino.web.seat import NoSuchTable, NotNow, Seat

STATIC_DIR = Path(__file__).resolve().parent / "static"
# Set here because Flask's own file serving asks the operating system, and Windows can answer text/plain for .js,
# which stops the browser loading the client's modules.
MIME_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
              ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
SSO_ERROR_PARAM = "sso_error"
MAX_BODY_BYTES = 64 * 1024
MAX_DRAIN_BYTES = 1024 * 1024
JSON_TYPE = "application/json; charset=utf-8"
COMMON_HEADERS = {"X-Content-Type-Options": "nosniff"}
JSON_HEADERS = {"Cache-Control": "no-store"}
STATIC_HEADERS = {"Cache-Control": "no-cache"}
REFUSALS: dict[type[Exception], int] = {AccountError: 400, BetError: 400, NoSuchTable: 404, NotNow: 409}


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class CasinoApp:
    """The casino behind the web app: its accounts, the login and the floor. The login and the chosen character are
    in Flask's session."""

    def __init__(self, db: Database, games: list[Game], floor: Floor | None = None):
        self.db = db
        self.accounts = Accounts(db)
        self.login = web_session.LoginSession(self.accounts)
        self.floor = floor or Floor(db, games)
        self._difficulties = [{"key": key, "label": f"{key} - {load_starting_chips(key).total:,} credits"}
                              for key in DIFFICULTIES]

    def character(self, account: Account) -> Character | None:
        """The character the logged-in player has sat down as."""
        return self.accounts.character(account, session.get("character_id"))

    def session_view(self, account: Account | None) -> dict[str, Any]:
        view: dict[str, Any] = {"app": APP_NAME, "user": None, "characters": [],
                                "portfolio": portfolio_sso.enabled(),
                                "portfolio_url": portfolio_sso.portfolio_url(),
                                "portfolio_pending": self.login.waiting_name(),
                                "questions": QUESTIONS, "username_rule": USERNAME_RULE,
                                "password_rule": PASSWORD_RULE,
                                "character": None, "chip_values": CHIP_VALUES, "difficulties": self._difficulties,
                                "max_character_name": MAX_CHARACTER_NAME}
        if account:
            characters = self.db.list_characters(account.id)
            credits = self.db.character_credits(account.id)
            seated = session.get("character_id")
            view["user"] = account.username
            view["characters"] = [{"id": c.id, "name": c.name, "difficulty": c.difficulty, "credits": credits[c.id]}
                                  for c in characters]
            view["character"] = seated if any(c.id == seated for c in characters) else None
        return view


def api_routes(casino: CasinoApp) -> Blueprint:
    """The JSON API. Each view returns the body of its reply, and anything it refuses is raised and answered by the
    error handlers at the end."""
    api = Blueprint("api", __name__)

    def logged_in(view: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        """Refuses visitors, and hands the view the account."""

        @functools.wraps(view)
        def gated(**path: str) -> dict[str, Any]:
            account = casino.login.account()
            if account is None:
                raise ApiError(401, "Log in to play.")
            return view(account, **path)

        return gated

    def seated(view: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        """Refuses players who haven't chosen a character, and hands the view that character's seat."""

        @logged_in
        @functools.wraps(view)
        def gated(account: Account, **path: str) -> dict[str, Any]:
            character = casino.character(account)
            if character is None:
                raise ApiError(409, "Choose a character first.")
            return view(casino.floor.seat(character), **path)

        return gated

    def route(method: str, rule: str, gate: Callable = lambda view: view) -> Callable:
        def register(view: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
            gated = gate(view)
            api.add_url_rule(rule, view.__name__, lambda **path: json_response(gated(**path)), methods=[method])
            return view

        return register

    @api.before_request
    def read_json() -> None:
        g.sent = {}
        if request.method == "POST":
            g.sent = parse_json_body(request.headers.get("Content-Type", ""), request.get_data())
            if not isinstance(g.sent, dict):
                raise ApiError(400, "Requests must be JSON objects.")

    def sent(name: str) -> Any:
        return g.sent.get(name)

    # ------------------------------------------------------------------ anyone
    @route("GET", "/session")
    def whoami() -> dict[str, Any]:
        return casino.session_view(casino.login.account())

    @route("POST", "/register")
    def register_account() -> dict[str, Any]:
        casino.login.log_in(casino.accounts.register(sent("username"), sent("password"), sent("question"),
                                                     sent("answer")))
        return whoami()

    @route("POST", "/login")
    def log_in() -> dict[str, Any]:
        casino.login.log_in(casino.accounts.check_login(sent("username"), sent("password")))
        return whoami()

    @route("POST", "/portfolio/link")
    def link_portfolio() -> dict[str, Any]:
        casino.login.link_waiting(sent("username"), sent("password"))
        return whoami()

    @route("POST", "/portfolio/new")
    def new_from_portfolio() -> dict[str, Any]:
        casino.login.create_waiting()
        return whoami()

    @route("POST", "/reset-question")
    def reset_question() -> dict[str, Any]:
        return {"question": casino.accounts.security_question(sent("username"))}

    @route("POST", "/reset-password")
    def reset_password() -> dict[str, Any]:
        casino.accounts.reset_password(sent("username"), sent("answer"), sent("password"))
        return {"reset": True}

    @route("POST", "/logout")
    def log_out() -> dict[str, Any]:
        casino.login.log_out()
        return whoami()

    # ------------------------------------------------------------------ logged in
    @route("POST", "/characters", logged_in)
    def create_character(account: Account) -> dict[str, Any]:
        session["character_id"] = casino.accounts.create_character(account, sent("name"), sent("difficulty")).id
        return casino.session_view(account)

    @route("POST", "/characters/select", logged_in)
    def select_character(account: Account) -> dict[str, Any]:
        # With id null the player stands up, to choose again.
        if sent("id") is not None and casino.accounts.character(account, sent("id")) is None:
            raise AccountError("That character isn't on your account.")
        session["character_id"] = sent("id")
        return casino.session_view(account)

    # ------------------------------------------------------------------ seated
    @route("GET", "/lobby", seated)
    def lobby(seat: Seat) -> dict[str, Any]:
        return seat.lobby()

    @route("GET", "/profile", seated)
    def profile(seat: Seat) -> dict[str, Any]:
        return seat.profile()

    @route("GET", "/cashier", seated)
    def cashier(seat: Seat) -> dict[str, Any]:
        return seat.cashier()

    @route("POST", "/cashier", seated)
    def exchange(seat: Seat) -> dict[str, Any]:
        return seat.exchange(g.sent)

    @route("POST", "/start-over", seated)
    def start_over(seat: Seat) -> dict[str, Any]:
        return seat.start_over()

    @route("GET", "/tables/<key>", seated)
    def table(seat: Seat, key: str) -> dict[str, Any]:
        return seat.table(key)

    @route("POST", "/tables/<key>/start", seated)
    def start(seat: Seat, key: str) -> dict[str, Any]:
        return seat.start(key, sent("bets"))

    @route("POST", "/tables/<key>/act", seated)
    def act(seat: Seat, key: str) -> dict[str, Any]:
        return seat.act(key, sent("action"))

    @route("POST", "/tables/<key>/leave", seated)
    def leave(seat: Seat, key: str) -> dict[str, Any]:
        return seat.leave(key)

    # ------------------------------------------------------------------ refusals
    @api.route("/", defaults={"path": ""}, methods=["GET", "POST"])
    @api.route("/<path:path>", methods=["GET", "POST"])
    def nowhere(path: str) -> Response:
        raise ApiError(404, "Not found.")

    @api.errorhandler(ApiError)
    def refused_request(error: ApiError) -> Response:
        return json_response({"error": str(error)}, error.status)

    for refusal, status in REFUSALS.items():
        api.register_error_handler(refusal, lambda error, status=status: json_response({"error": str(error)}, status))

    @api.errorhandler(Exception)
    def failed(error: Exception) -> Response:
        traceback.print_exc()
        return json_response({"error": "Something went wrong at the table."}, 500)

    return api


def static_file(static_dir: Path, url_path: str) -> tuple[str, bytes] | None:
    """Content type and bytes of a client file, or None if the path is outside the static folder or not served."""
    path = (static_dir / (url_path.lstrip("/") or "index.html")).resolve()
    if static_dir not in path.parents or not path.is_file() or path.suffix not in MIME_TYPES:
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


def open_casino(db_path: Path = DB_PATH) -> CasinoApp:
    """The casino in a database, the configured one unless another is given, with every table loaded."""
    db = Database(db_path)
    db.initialize(ACHIEVEMENTS_PATH)
    return CasinoApp(db, load_games(TABLES_DIR))


def create_app(casino: CasinoApp | None = None, coverage_dir: Path = COVERAGE_DIR) -> Flask:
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

    app.register_blueprint(api_routes(casino), url_prefix="/api")

    @app.get("/coverage/", defaults={"path": ""})
    @app.get("/coverage/<path:path>")
    def coverage(path: str) -> Response:
        """The test coverage reports. Their pages run inline scripts, so they are served without the client's CSP."""
        if not path or path.endswith("/"):
            path += "index.html"
        return send_from_directory(coverage_dir, path)

    @app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
    @app.route("/<path:path>", methods=["GET", "POST"])
    def client(path: str) -> Response:
        if request.method == "POST":
            return json_response({"error": "Not found."}, 404)
        found = static_file(STATIC_DIR, path)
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
