"""The cashier, accounts, requests from a seated player and the HTTP server, including a real socket round trip."""
import http.client
import io
import logging
import random
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from ronovo_portfolio_auth.accounts import PASSWORD_RULE, USERNAME_RULE, AccountError

import main
from casino.accounts import MAX_CHARACTER_NAME, MAX_CHARACTERS, Accounts
from casino.cashier import break_chips, color_up, exchange, options
from casino.config import TABLES_DIR
from casino.engine.bets import BetError
from casino.engine.chips import Chips
from casino.engine.wallet import Wallet
from casino.games import load_games
from casino.web.server import (MAX_BODY_BYTES, ApiError, CasinoApp, create_app, lan_address, make_server,
                               open_casino, parse_json_body, serve, static_file)
from Tests.helpers import (BLACKJACK_16, COOKIE, PASSWORD, SECURITY_BODY, AppTestCase, Browser, DatabaseTestCase,
                           serve_in_background)

BLACKJACK_EIGHTS = ["8S", "9C", "8H", "7D", "3C", "10D"]


class CashierTests(unittest.TestCase):
    def test_break_chips_keeps_total(self):
        self.assertEqual(break_chips(Chips(Black=2), "Black", 1, "Green"), Chips(Black=1, Green=4))

    def test_break_with_remainder(self):
        self.assertEqual(break_chips(Chips(Green=1), "Green", 1, "Red"), Chips(Red=5))
        self.assertEqual(break_chips(Chips(Purple=1), "Purple", 1, "Black").total, 500)

    def test_color_up_keeps_total_and_larger_chips(self):
        rack = Chips(White=30, Red=10, Orange=1)
        result = color_up(rack, "Green", 3)
        self.assertEqual(result.total, rack.total)
        self.assertEqual(result["Green"], 3)
        self.assertEqual(result["Orange"], 1)


class ExchangeTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.wallet = self.make_session(credits=None).wallet

    def test_options_list_every_exchange_the_rack_allows(self):
        offered = options(self.wallet.chips)
        self.assertEqual([(o["color"], o["count"], o["into"]) for o in offered["break"]],
                         [("Red", 10, ["White"]), ("Green", 5, ["White", "Red"]),
                          ("Black", 3, ["White", "Red", "Green"]), ("Purple", 1, ["White", "Red", "Green", "Black"])])
        self.assertEqual([(o["into"], o["count"]) for o in offered["color_up"]],
                         [("Red", 5), ("Green", 3), ("Black", 2), ("Purple", 1), ("Orange", 1)])
        self.assertEqual(options(Chips(White=4)), {"break": [], "color_up": []})

    def test_an_exchange_that_is_not_an_option_is_refused(self):
        refused = (({"action": "sell", "into": "Red", "count": 1}, "isn't possible"),
                   ({"action": "break", "color": "Black", "into": "Red", "count": 0}, "isn't possible"),
                   ({"action": "color_up", "into": "Red", "count": "2"}, "isn't possible"),
                   ({"action": "color_up", "into": "Red", "count": True}, "isn't possible"),
                   ({"action": "break", "color": "Red", "into": "Green", "count": 1}, "smaller color"),
                   ({"action": "break", "color": ["Black"], "into": "Red", "count": 1}, "smaller color"),
                   ({"action": "break", "color": "Black", "into": "Red", "count": 4}, "smaller color"),
                   ({"action": "break", "color": "Orange", "into": "Red", "count": 1}, "smaller color"),
                   ({"action": "color_up", "into": "Orange", "count": 2}, "enough smaller chips"),
                   ({"action": "color_up", "into": "Gold", "count": 1}, "enough smaller chips"))
        for data, message in refused:
            with self.subTest(data=data), self.assertRaisesRegex(BetError, message):
                exchange(self.wallet, data)
        self.assertEqual(self.wallet.chips, self.make_session(credits=None, name="Untouched").wallet.chips)

    def test_an_exchange_keeps_the_total(self):
        exchange(self.wallet, {"action": "break", "color": "Purple", "into": "Black", "count": 1})
        self.assertEqual((self.wallet.chips["Purple"], self.wallet.chips["Black"]), (0, 8))
        exchange(self.wallet, {"action": "color_up", "into": "Orange", "count": 1})
        self.assertEqual((self.wallet.chips["Orange"], self.wallet.total), (1, 1000))


class AccountTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self.accounts = Accounts(self.db)

    def test_characters_belong_to_their_account(self):
        character = self.accounts.create_character(self.owner, "  High   Roller ", "Hard")
        self.assertEqual(character.name, "High Roller")
        self.assertEqual(self.db.load_chips(character.id).total, 100)
        self.assertEqual(self.accounts.character(self.owner, character.id), character)
        other = self.accounts.create_linked("7", "Rival")
        with self.assertRaisesRegex(AccountError, "already taken"):
            self.accounts.create_character(other, "High Roller", "Easy")
        self.assertIsNone(self.accounts.character(other, character.id))
        self.assertEqual(self.db.list_characters(other.id), [])

    def test_character_creation_rules(self):
        for name, difficulty in (("", "Easy"), ("   ", "Easy"), ("x" * 31, "Easy"), ("Fine", "Impossible"),
                                 (None, "Easy"), ("Fine", None), (5, ["Easy"])):
            with self.subTest(name=name, difficulty=difficulty), self.assertRaises(AccountError):
                self.accounts.create_character(self.owner, name, difficulty)

    def test_an_account_holds_a_limited_number_of_characters(self):
        for n in range(MAX_CHARACTERS):
            self.accounts.create_character(self.owner, f"Character {n}", "Easy")
        with self.assertRaisesRegex(AccountError, f"can hold {MAX_CHARACTERS}"):
            self.accounts.create_character(self.owner, "One Too Many", "Easy")


class TableRequestTests(AppTestCase):
    def crash(self, path, data=None, method="POST", browser=None):
        """A request the server fails on part way, which the player sees as a plain 500."""
        with mock.patch("casino.web.server.traceback.print_exc") as printed:
            self.call(method, path, data, browser, status=500)
        printed.assert_called_once()

    def test_session_lists_the_account_and_its_characters(self):
        body = self.call("GET", "session")
        self.assertEqual(body["user"], "Ronovo")
        self.assertEqual([(c["name"], c["credits"]) for c in body["characters"]], [("Ronovo Ronove", 1000)])
        self.assertEqual(body["character"], body["characters"][0]["id"])
        visitor = self.call("GET", "session", browser=self.visitor())
        self.assertIsNone(visitor["user"])
        self.assertEqual((visitor["username_rule"], visitor["password_rule"]), (USERNAME_RULE, PASSWORD_RULE))
        self.assertEqual(visitor["max_character_name"], MAX_CHARACTER_NAME)

    def test_everything_but_login_needs_an_account_and_a_character(self):
        self.call("GET", "lobby", browser=self.visitor(), status=401)
        forger = self.visitor()
        forger.set_cookie(COOKIE, "forged")
        self.start("blackjack", {"bet": 10}, browser=forger, status=401)
        self.call("POST", "characters/select", {"id": None})
        self.call("GET", "lobby", status=409)

    def test_lobby_lists_every_table(self):
        body = self.call("GET", "lobby")
        self.assertEqual(len(body["tables"]), len(self.games))
        self.assertEqual(body["player"]["credits"], 1000)
        self.assertFalse(body["player"]["broke"])

    def test_a_refund_that_fails_is_tried_again_and_paid_once(self):
        self.stack(BLACKJACK_EIGHTS)
        self.start("blackjack", {"bet": 10})
        self.act("blackjack", "split")

        deposit = Wallet.deposit

        def deposit_then_fail(wallet, amount):
            deposit(wallet, amount)
            raise RuntimeError("disk full")

        restarted = self.restarted()
        with mock.patch.object(Wallet, "deposit", deposit_then_fail):
            self.crash("lobby", method="GET", browser=restarted)
        body = self.call("GET", "lobby", browser=restarted)
        self.assertEqual(body["player"]["credits"], 1000)
        self.assertIn("20 cr", body["notices"][0])
        again = self.call("GET", "lobby", browser=self.restarted())
        self.assertEqual((again["player"]["credits"], again["notices"]), (1000, []))

    def test_blackjack_round_over_the_api(self):
        self.stack(BLACKJACK_16)
        body = self.start("blackjack", {"bet": 10})
        self.assertFalse(body["round"]["finished"])
        self.assertEqual(body["player"]["credits"], 990)
        self.assertTrue(self.call("GET", "lobby")["tables"][0]["in_progress"])
        self.assertIsNotNone(self.sit("blackjack")["round"])

        self.start("blackjack", {"bet": 10}, status=409)
        self.act("blackjack", "fly", status=400)
        body = self.act("blackjack", "stand")
        self.assertTrue(body["round"]["finished"])
        self.assertEqual(body["round"]["result"]["net"], 10)
        self.assertEqual(body["player"]["credits"], 1010)
        self.assertIn("Baby's First Win", [a["display_name"] for a in body["achievements"]])
        self.assertIsNone(self.sit("blackjack")["round"])
        self.act("blackjack", "stand", status=409)

    def test_bad_requests_are_refused_without_touching_the_wallet(self):
        for path, data in (("tables/nowhere/start", {"bets": {"bet": 10}}),
                           ("tables/blackjack/start", {"bets": {"bet": 5000}}),
                           ("tables/blackjack/start", {"bets": {"bet": -10}}),
                           ("tables/blackjack/start", {"bets": {"bet": "10"}}),
                           ("tables/blackjack/start", {"bets": [10]}),
                           ("tables/blackjack/start", {}),
                           ("tables/blackjack/start", {"bets": {"bet": 10, "side": 5}}),
                           ("tables/roulette/start", {"bets": {"red": [5]}}),
                           ("tables/roulette/start", {"bets": {"dozen4": 5}}),
                           ("tables/roulette/start", {"bets": {"bets": [{"kind": "straight", "selection": "17",
                                                                                    "amount": 5}]}}),
                           ("tables/guess_the_number/start", {"bets": {"difficulty": "Easy", "bets": {
                               "pick": {"selection": 11, "amount": 5}}}}),
                           ("tables/guess_the_number/start", {"bets": {"difficulty": "Easy", "bets": {
                               "lucky": {"selection": [3, 3], "amount": 5}}}}),
                           ("cashier", {"action": "break", "color": ["Black"], "into": "Red", "count": 1}),
                           ("cashier", {"action": "break", "color": "Black", "into": "Red", "count": 99}),
                           ("cashier", {"action": "color_up", "into": "Orange", "count": 5})):
            with self.subTest(path=path, data=data):
                reply = self.player.post(f"/api/{path}", json=data)
                self.assertIn(reply.status_code, (400, 404), reply.get_json())
        self.assertEqual(self.credits(), 1000)
        self.assertEqual(self.db.load_chips(self.character_id).total, 1000)

    def test_cashier_exchanges_keep_the_total(self):
        body = self.call("POST", "cashier", {"action": "break", "color": "Purple", "count": 1, "into": "Black"})
        self.assertEqual((body["player"]["chips"]["Purple"], body["player"]["chips"]["Black"]), (0, 8))
        body = self.call("POST", "cashier", {"action": "color_up", "into": "Orange", "count": 1})
        self.assertEqual(body["player"]["chips"]["Orange"], 1)
        self.assertEqual(body["player"]["credits"], 1000)
        self.assertEqual(body["options"], self.call("GET", "cashier")["options"])
        self.assertEqual(body["options"]["break"], [{"color": "Orange", "count": 1,
                                                     "into": ["White", "Red", "Green", "Black", "Purple"]}])

    def test_profile_hides_locked_achievements(self):
        self.stack(BLACKJACK_16)
        self.start("blackjack", {"bet": 10})
        self.act("blackjack", "stand")
        body = self.call("GET", "profile")
        self.assertEqual(body["stats"][0]["game"], "Blackjack")
        self.assertEqual(body["stats"][0]["wins"], 1)
        blackjack = next(c for c in body["categories"] if c["category"] == "Blackjack")
        self.assertEqual(sum(item["unlocked"] for item in blackjack["items"]), 1)
        self.assertTrue(all("description" not in item for item in blackjack["items"] if not item["unlocked"]))

    def test_start_over_only_when_broke_with_nothing_in_play(self):
        self.db.save_chips(self.character_id, Chips(White=10))
        self.stack(BLACKJACK_16)
        body = self.start("blackjack", {"bet": 10})
        self.assertFalse(body["player"]["broke"])
        self.call("POST", "start-over", status=400)
        self.assertTrue(self.act("blackjack", "hit")["player"]["broke"])
        body = self.call("POST", "start-over")
        self.assertEqual(body["player"]["credits"], 1000)
        self.call("POST", "start-over", status=400)

    def test_the_cashier_only_breaks_chips_into_a_smaller_color(self):
        self.call("POST", "cashier", {"action": "break", "color": "Red", "into": "Green", "count": 1}, status=400)

    def test_the_cashier_page_shows_the_rack_and_what_it_can_be_exchanged_for(self):
        body = self.call("GET", "cashier")
        self.assertEqual(body["player"]["chips"]["Purple"], 1)
        self.assertEqual([option["color"] for option in body["options"]["break"]], ["Red", "Green", "Black", "Purple"])
        self.assertEqual(body["options"]["color_up"][0], {"into": "Red", "count": 5})

    def test_unknown_table_moves_are_not_found(self):
        self.call("POST", "tables/blackjack/fly", status=404)

    def test_an_unknown_path_is_not_found_whoever_asks(self):
        self.call("POST", "characters/select", {"id": None})
        for browser in (self.visitor(), self.player):
            for method, path in (("GET", "nowhere"), ("POST", "nowhere"), ("GET", ""), ("GET", "login"),
                                 ("POST", "lobby"), ("GET", "tables/blackjack/start"), ("POST", "tables/a/b/c")):
                with self.subTest(method=method, path=path):
                    self.assertEqual(self.call(method, path, browser=browser, status=404), {"error": "Not found."})

    def test_players_cannot_reach_each_others_seats(self):
        rival = self.signup("Rival", "Rival Player", "Easy")
        self.stack(BLACKJACK_16)
        self.start("blackjack", {"bet": 10})
        self.act("blackjack", "stand", browser=rival, status=409)
        refused = self.call("POST", "characters/select", {"id": self.character_id}, browser=rival, status=400)
        self.assertEqual(refused["error"], "That character isn't on your account.")
        self.assertEqual(self.call("GET", "lobby", browser=rival)["player"]["credits"], 10_000)

    def test_stake_is_refunded_when_the_server_restarts_mid_round(self):
        self.stack(BLACKJACK_EIGHTS)
        self.start("blackjack", {"bet": 10})
        self.assertEqual(self.act("blackjack", "split")["player"]["credits"], 980)

        body = self.call("GET", "lobby", browser=self.restarted())
        self.assertEqual(body["player"]["credits"], 1000)
        self.assertIn("20 cr", body["notices"][0])
        self.assertEqual(self.call("GET", "lobby", browser=self.restarted())["notices"], [])

    def test_walking_away_counts_only_before_betting(self):
        walked = "Best Bet Is To Not Play"
        self.sit("ultimate_holdem")
        self.start("ultimate_holdem", {"ante": 10})
        for action in ("check", "check", "fold"):
            body = self.act("ultimate_holdem", action)
        self.assertTrue(body["round"]["finished"])
        self.assertNotIn(walked, [a["display_name"] for a in self.call("POST", "tables/ultimate_holdem/leave")["achievements"]])

        self.sit("ultimate_holdem")
        self.assertIn(walked, [a["display_name"] for a in self.call("POST", "tables/ultimate_holdem/leave")["achievements"]])

    def test_registering_a_name_someone_failed_to_log_in_as_still_logs_in(self):
        browser = self.visitor()
        for _ in range(6):
            self.call("POST", "login", {"username": "Newcomer", "password": "guess"}, browser, status=400)
        self.call("POST", "register", {"username": "Newcomer", "password": PASSWORD, **SECURITY_BODY}, browser)
        self.assertEqual(self.call("GET", "session", browser=browser)["user"], "Newcomer")

    def test_sign_ups_are_held_to_the_shared_rules(self):
        for username, password, error in (("ab", PASSWORD, USERNAME_RULE), ("Rival", "hunter22", PASSWORD_RULE)):
            with self.subTest(username=username, password=password):
                sign_up = {"username": username, "password": password, **SECURITY_BODY}
                self.assertEqual(self.call("POST", "register", sign_up, self.visitor(), status=400)["error"], error)

    def test_logging_in_again_starts_without_a_character(self):
        session = self.call("POST", "login", {"username": "Ronovo", "password": PASSWORD})
        self.assertEqual((session["user"], session["character"]), ("Ronovo", None))
        self.call("GET", "lobby", status=409)


class HostileInputTests(AppTestCase):
    def test_garbage_never_crashes_the_server_or_moves_credits(self):
        rng = random.Random(99)
        atoms = [None, True, False, 0, 1, -1, 5, 10**30, 2.5, float("nan"), float("inf"), "", "Red", "17", "00",
                 "player", "bet", "Easy", "Impossible", "hit", "<script>", "x" * 500, [], {}, [1, 2], ["a"],
                 {"amount": 5}, {"selection": 3, "amount": 5}, {"kind": "straight", "selection": "17", "amount": 5}]
        keys = ["bet", "bets", "ante", "trips", "pairs", "player", "banker", "tie", "dragon7", "panda8", "kind",
                "selection", "amount", "difficulty", "pick", "lucky", "range", "high_low", "even_odd", "action",
                "color", "into", "count", "id", "name", "horse", "17", "00", "red", "dozen2", "midnight_ledger:win"]

        def junk(depth=0):
            roll = rng.random()
            if depth < 3 and roll < 0.3:
                return {rng.choice(keys): junk(depth + 1) for _ in range(rng.randint(0, 4))}
            if depth < 3 and roll < 0.45:
                return [junk(depth + 1) for _ in range(rng.randint(0, 3))]
            return rng.choice(atoms)

        paths = [f"tables/{key}/{verb}" for key in [*(g.table.key for g in self.games), "nowhere"]
                 for verb in ("start", "act", "leave")] + ["cashier", "start-over", "characters/select", "nowhere"]
        statuses = set()
        for _ in range(4000):
            path = rng.choice(paths)
            body = {rng.choice(keys): junk() for _ in range(rng.randint(0, 4))}
            status = self.player.post(f"/api/{path}", json=body).status_code
            statuses.add(status)
            if status == 200 and path == "characters/select":
                self.call("POST", "characters/select", {"id": self.character_id})
        self.assertLessEqual(statuses, {200, 400, 404, 409})
        stats = self.db.get_stats(self.character_id)
        self.assertEqual(self.credits() + self.open_stakes(self.character_id),
                         1000 + sum(row["net_credits"] for row in stats.values()))

    def test_simultaneous_all_in_bets_cannot_overdraw(self):
        bets = {"bets": {"red": 1000}}
        replies = []
        barrier = threading.Barrier(12)

        def punt(browser):
            barrier.wait()
            replies.append(browser.post("/api/tables/roulette/start", json=bets))

        threads = [threading.Thread(target=punt, args=(self.same_browser(self.flask),)) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        accepted = [reply for reply in replies if reply.status_code == 200]
        net = sum(reply.get_json()["round"]["result"]["net"] for reply in accepted)
        self.assertEqual(self.credits(), 1000 + net)
        self.assertGreaterEqual(self.credits(), 0)
        self.assertEqual({reply.status_code for reply in replies} - {200, 400}, set())
        self.assertEqual(len(replies), 12)


class StaticFileTests(unittest.TestCase):
    def test_files_outside_the_static_folder_are_never_served(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "static" / "js").mkdir(parents=True)
            (root / "outside_static_test.js").write_text("secret", encoding="utf-8")
            for path in ("/../outside_static_test.js", "/js/../../outside_static_test.js"):
                with self.subTest(path=path):
                    self.assertIsNone(static_file(root / "static", path))


class ServerTests(DatabaseTestCase):
    def test_the_casino_opens_in_the_configured_database(self):
        casino = open_casino(self.db_path.parent / "live.db")
        self.assertEqual(len(casino.floor.games), len(load_games(TABLES_DIR)))
        with mock.patch("casino.web.server.open_casino", return_value=casino) as opened:
            create_app()
        opened.assert_called_once()

    def test_unexpected_errors_become_a_500(self):
        app = CasinoApp(self.db, [])
        client = create_app(app).test_client()
        with (mock.patch.object(app, "session_view", side_effect=RuntimeError("boom")),
              mock.patch("casino.web.server.traceback.print_exc") as printed):
            reply = client.get("/api/session")
        self.assertEqual((reply.status_code, reply.get_json()), (500, {"error": "Something went wrong at the table."}))
        printed.assert_called_once()

    def test_an_oversized_body_that_ends_early_is_still_refused(self):
        client = create_app(CasinoApp(self.db, [])).test_client()
        reply = client.post("/api/login", data=b"x" * 10, content_type="application/json",
                            environ_overrides={"CONTENT_LENGTH": str(MAX_BODY_BYTES + 1), "wsgi.input_terminated": True})
        self.assertEqual(reply.status_code, 413)

    def test_deeply_nested_json_is_refused(self):
        with self.assertRaisesRegex(ApiError, "Malformed"):
            parse_json_body("application/json", b"[" * 30_000 + b"]" * 30_000)

    def test_the_login_key_is_kept_beside_the_database(self):
        key = create_app(CasinoApp(self.db, [])).secret_key
        self.assertEqual((self.db_path.parent / "secret_key").read_text(), key)

    def test_the_lan_address(self):
        probe = mock.MagicMock()
        probe.__enter__.return_value.getsockname.return_value = ("192.168.1.5", 50000)
        with mock.patch("casino.web.server.socket.socket", return_value=probe):
            self.assertEqual(lan_address(), "192.168.1.5")
        with mock.patch("casino.web.server.socket.socket", side_effect=OSError):
            self.assertIsNone(lan_address())

    def test_serve_says_where_to_connect_and_closes_on_ctrl_c(self):
        server = mock.Mock()
        server.serve_forever.side_effect = KeyboardInterrupt
        app = CasinoApp(self.db, [])
        for host, address, shared in (("0.0.0.0", "192.168.1.5", True), ("::", None, False),
                                      ("127.0.0.1", "192.168.1.5", False)):
            with (self.subTest(host=host), mock.patch("casino.web.server.make_server", return_value=server),
                  mock.patch("casino.web.server.lan_address", return_value=address),
                  mock.patch("sys.stdout", new_callable=io.StringIO) as out):
                serve(app, host, 8000)
                self.assertIn("http://localhost:8000", out.getvalue())
                self.assertEqual("For other players" in out.getvalue(), shared)
        self.assertEqual(server.server_close.call_count, 3)

    def test_verbose_servers_keep_their_request_log(self):
        log = logging.getLogger("werkzeug")
        self.addCleanup(log.setLevel, log.level)
        log.setLevel(logging.NOTSET)
        with mock.patch("casino.web.server.make_wsgi_server") as made:
            make_server(CasinoApp(self.db, []), "127.0.0.1", 0, verbose=True)
        made.assert_called_once()
        self.assertEqual(log.level, logging.NOTSET)

    def test_main_serves_with_the_command_line_options(self):
        with (mock.patch("sys.argv", ["main.py", "--host", "127.0.0.1", "--port", "8080", "--verbose"]),
              mock.patch("main.open_casino", return_value="casino"), mock.patch("main.serve") as served):
            main.main()
        served.assert_called_once_with("casino", "127.0.0.1", 8080, True)

    def test_the_coverage_reports_are_served_from_their_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            reports = Path(tmp) / "coverage"
            (reports / "python").mkdir(parents=True)
            (reports / "index.html").write_text("landing page", encoding="utf-8")
            (reports / "reports.json").write_text("{}", encoding="utf-8")
            (reports / "python" / "index.html").write_text("python report", encoding="utf-8")
            (Path(tmp) / "secret.db").write_text("secret", encoding="utf-8")
            client = create_app(CasinoApp(self.db, []), coverage_dir=reports).test_client()
            self.assertEqual(client.get("/coverage", buffered=True).status_code, 308)
            index = client.get("/coverage/", buffered=True)
            self.assertEqual(index.get_data(as_text=True), "landing page")
            self.assertNotIn("Content-Security-Policy", index.headers)
            self.assertEqual(client.get("/coverage/python/", buffered=True).get_data(as_text=True), "python report")
            self.assertEqual(client.get("/coverage/reports.json", buffered=True).mimetype, "application/json")
            for path in ("/coverage/js/", "/coverage/../secret.db", "/coverage/%2e%2e/secret.db"):
                with self.subTest(path=path):
                    self.assertEqual(client.get(path, buffered=True).status_code, 404)


class HttpTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.base = serve_in_background(self, self.app)
        self.browser = Browser(self.base)

    def api(self, path, data=None):
        status, _, body = self.browser.request("/api/" + path, json_body=data)
        return status, body

    def test_login_cookie_and_a_full_round(self):
        self.assertEqual(self.api("lobby")[0], 401)
        status, body = self.api("login", {"username": "Ronovo", "password": PASSWORD})
        self.assertEqual((status, body["user"]), (200, "Ronovo"))
        self.api("characters/select", {"id": body["characters"][0]["id"]})

        self.stack(["AS", "9H", "KH", "7D"])
        status, body = self.api("tables/blackjack/start", {"bets": {"bet": 10}})
        self.assertEqual((status, body["round"]["result"]["net"]), (200, 15))
        self.assertEqual(self.api("logout", {})[0], 200)
        self.assertEqual(self.api("lobby")[0], 401)

    def test_login_cookie_is_http_only_and_same_site(self):
        _, headers, _ = self.browser.request("/api/login", json_body={"username": "Ronovo", "password": PASSWORD})
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Lax", cookie)

    def test_wrong_password_is_rejected(self):
        status, body = self.api("login", {"username": "Ronovo", "password": "wrong"})
        self.assertEqual(status, 400)
        self.assertNotIn("user", body)

    def test_static_files(self):
        status, headers, body = self.browser.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"<!DOCTYPE html>", body)
        self.assertIn("Content-Security-Policy", headers)
        self.assertEqual(self.browser.request("/js/app.js")[0], 200)
        for path in ("/nothing.js", "/js"):
            with self.subTest(path=path):
                self.assertEqual(self.browser.request(path)[0], 404)

    def test_a_malformed_cookie_reads_as_no_cookie(self):
        status, _, body = self.browser.request("/api/session", headers={"Cookie": f'{COOKIE}="unterminated; x'})
        self.assertEqual(status, 200)
        self.assertIsNone(body["user"])

    def test_a_post_without_a_length_is_refused(self):
        connection = http.client.HTTPConnection("127.0.0.1", urlsplit(self.base).port, timeout=10)
        self.addCleanup(connection.close)
        connection.putrequest("POST", "/api/login")
        connection.endheaders()
        self.assertEqual(connection.getresponse().status, 411)

    def test_malformed_requests(self):
        self.assertEqual(self.browser.request("/api/login", raw=b"{not json")[0], 400)
        self.assertEqual(self.browser.request("/api/login", raw=b"[1, 2]")[0], 400)
        self.assertEqual(self.browser.request("/api/login", raw=b"a=1", headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.browser.request("/api/login", raw=b"x" * 70_000)[0], 413)
        self.assertEqual(self.browser.request("/api/nowhere", json_body={})[0], 404)
        self.assertEqual(self.browser.request("/login", json_body={})[0], 404)
