import os
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit

from ronovo_portfolio_auth import portfolio_sso

from casino.config import TABLES_DIR
from casino.games import load_games
from casino.web.server import CasinoApp, create_app
from Tests.helpers import PASSWORD, SECURITY_BODY, Browser, DatabaseTestCase, serve_in_background

KEY, PUBLIC_KEY = portfolio_sso.new_key_pair()
PORTFOLIO_ENV = {"PORTFOLIO_SSO_URL": "http://portfolio.test", "PORTFOLIO_SSO_PUBLIC_KEY": PUBLIC_KEY}
EXPIRED = "Your portfolio login expired. Try again."
REJECTED = "That portfolio login didn't check out. Try again."


def issue(sub, state, aud="casino", seconds=portfolio_sso.TOKEN_SECONDS):
    return portfolio_sso.issue(KEY, aud, sub, f"player{sub}", state, seconds)


class PortfolioBrowser(Browser):
    def start_portfolio_login(self):
        status, headers, _ = self.request("/sso/login")
        assert status == 302, status
        location = urlsplit(headers["Location"])
        query = parse_qs(location.query)
        assert f"{location.scheme}://{location.netloc}{location.path}" == "http://portfolio.test/sso/authorize"
        assert query["app"] == ["casino"] and query["return"] == [self.base + "/sso/callback"]
        return query["state"][0]

    def callback(self, state, token):
        return self.request("/sso/callback", "POST", form={"state": state, "token": token})

    def portfolio_login(self, sub, **flaw):
        state = self.start_portfolio_login()
        return self.callback(state, issue(sub, state, **flaw))


class PortfolioLoginTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, PORTFOLIO_ENV)
        env.start()
        self.addCleanup(env.stop)
        self.base = serve_in_background(self, CasinoApp(self.db, load_games(TABLES_DIR)))

    def session(self, browser):
        return browser.request("/api/session")[2]

    def test_the_callback_keeps_the_scheme_of_the_app_address(self):
        client = create_app(CasinoApp(self.db, [])).test_client()
        location = client.get("/sso/login", base_url="https://casino.ronovo.io").location
        self.assertEqual(parse_qs(urlsplit(location).query)["return"], ["https://casino.ronovo.io/sso/callback"])

    def test_first_login_asks_before_making_an_account(self):
        phone = PortfolioBrowser(self.base)
        session = self.session(phone)
        self.assertTrue(session["portfolio"])
        self.assertEqual(session["portfolio_url"], "http://portfolio.test")
        self.assertEqual(phone.portfolio_login("1")[1]["Location"], "/")
        session = self.session(phone)
        self.assertIsNone(session["user"])
        self.assertEqual(session["portfolio_pending"], "player1")

    def test_a_new_account_is_shared_by_every_device(self):
        phone = PortfolioBrowser(self.base)
        phone.portfolio_login("1")
        status, _, body = phone.request("/api/portfolio/new", "POST", {})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["user"], "player1")
        status, _, body = phone.request("/api/characters", "POST", {"name": "Lucky", "difficulty": "Medium"})
        self.assertEqual(status, 200, body)

        laptop = PortfolioBrowser(self.base)
        laptop.portfolio_login("1")
        session = self.session(laptop)
        self.assertEqual(session["user"], "player1")
        self.assertIsNone(session["portfolio_pending"])
        self.assertEqual([c["name"] for c in session["characters"]], ["Lucky"])

    def test_an_existing_account_can_be_linked_once(self):
        laptop = PortfolioBrowser(self.base)
        laptop.request("/api/register", "POST", {"username": "Gambler", "password": PASSWORD, **SECURITY_BODY})
        laptop.request("/api/characters", "POST", {"name": "Lucky", "difficulty": "Medium"})

        phone = PortfolioBrowser(self.base)
        phone.portfolio_login("3")
        status, _, body = phone.request("/api/portfolio/link", "POST", {"username": "Gambler", "password": "wrong!"})
        self.assertEqual(status, 400)
        status, _, body = phone.request("/api/portfolio/link", "POST", {"username": "Gambler", "password": PASSWORD})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["user"], "Gambler")

        tablet = PortfolioBrowser(self.base)
        tablet.portfolio_login("3")
        self.assertEqual([c["name"] for c in self.session(tablet)["characters"]], ["Lucky"])

        other = PortfolioBrowser(self.base)
        other.portfolio_login("4")
        status, _, body = other.request("/api/portfolio/link", "POST", {"username": "Gambler", "password": PASSWORD})
        self.assertEqual((status, body["error"]), (400, "That account is already linked to another portfolio account."))

    def test_a_taken_name_gets_a_number(self):
        PortfolioBrowser(self.base).request("/api/register", "POST", {"username": "player2", "password": PASSWORD, **SECURITY_BODY})
        browser = PortfolioBrowser(self.base)
        browser.portfolio_login("2")
        self.assertEqual(browser.request("/api/portfolio/new", "POST", {})[2]["user"], "player22")

    def test_cancel_and_unknown_choices(self):
        browser = PortfolioBrowser(self.base)
        self.assertEqual(browser.request("/api/portfolio/new", "POST", {})[0], 400)
        browser.portfolio_login("5")
        browser.request("/api/logout", "POST", {})
        self.assertIsNone(self.session(browser)["portfolio_pending"])
        self.assertEqual(browser.request("/api/portfolio/new", "POST", {})[0], 400)

    def test_portfolio_accounts_have_no_usable_password(self):
        browser = PortfolioBrowser(self.base)
        browser.portfolio_login("6")
        browser.request("/api/portfolio/new", "POST", {})
        browser.request("/api/logout", "POST", {})
        self.assertEqual(browser.request("/api/login", "POST", {"username": "player6", "password": ""})[0], 400)

    def test_the_page_may_ask_the_portfolio_who_is_logged_in(self):
        _, headers, _ = PortfolioBrowser(self.base).request("/")
        self.assertIn("connect-src 'self' http://portfolio.test;", headers["Content-Security-Policy"])

    def assert_refused(self, response, message):
        status, headers, _ = response
        self.assertEqual(status, 302)
        self.assertEqual(headers["Location"], "/?" + urlencode({"sso_error": message}))
        self.assertIn("casino_sso_state=; Expires=", "".join(headers.get_all("Set-Cookie")))

    def test_a_callback_with_the_wrong_state_is_refused(self):
        browser = PortfolioBrowser(self.base)
        browser.start_portfolio_login()
        self.assert_refused(browser.callback("wrong", issue("1", "wrong")), EXPIRED)
        session = self.session(browser)
        self.assertIsNone(session["user"])
        self.assertIsNone(session["portfolio_pending"])

    def test_a_callback_without_the_state_cookie_is_refused(self):
        self.assert_refused(PortfolioBrowser(self.base).callback("anything", issue("1", "anything")), EXPIRED)

    def test_a_callback_with_a_bad_token_is_refused(self):
        browser = PortfolioBrowser(self.base)
        self.assert_refused(browser.portfolio_login("1", aud="space-online"), REJECTED)
        self.assert_refused(browser.portfolio_login("1", seconds=-10), REJECTED)
        self.assertIsNone(self.session(browser)["portfolio_pending"])

    def test_a_refused_callback_forgets_the_state(self):
        browser = PortfolioBrowser(self.base)
        state = browser.start_portfolio_login()
        self.assert_refused(browser.callback(state, "not-a-token"), REJECTED)
        self.assert_refused(browser.callback(state, issue("1", state)), EXPIRED)

    def test_a_token_only_works_in_the_browser_that_asked_for_it(self):
        attacker, victim = PortfolioBrowser(self.base), PortfolioBrowser(self.base)
        token = issue("1", attacker.start_portfolio_login())
        self.assert_refused(victim.callback(victim.start_portfolio_login(), token), REJECTED)
        self.assertIsNone(self.session(victim)["portfolio_pending"])


class PortfolioOffTests(DatabaseTestCase):
    def test_portfolio_login_is_off_without_config(self):
        with mock.patch.dict(os.environ, {"PORTFOLIO_SSO_URL": "", "PORTFOLIO_SSO_PUBLIC_KEY": ""}):
            app = CasinoApp(self.db, load_games(TABLES_DIR))
            browser = Browser(serve_in_background(self, app))
            self.assertFalse(browser.request("/api/session")[2]["portfolio"])
            self.assertEqual(browser.request("/sso/login")[0], 404)


if __name__ == "__main__":
    unittest.main()
