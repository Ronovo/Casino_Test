import unittest

from ronovo_portfolio_auth.accounts import PASSWORD_RULE

from Tests.helpers import PASSWORD, SECURITY_BODY, AppTestCase


class PasswordResetTests(AppTestCase):
    def reset(self, answer, password="new-pass1", status=200):
        return self.call("POST", "reset-password", {"username": "Ronovo", "answer": answer, "password": password},
                         self.visitor(), status)

    def test_the_right_answer_sets_a_new_password_and_logs_out_everywhere(self):
        self.assertEqual(self.call("POST", "reset-question", {"username": "ronovo"}, self.visitor()),
                         {"question": SECURITY_BODY["question"]})
        self.assertEqual(self.reset("REX"), {"reset": True})
        self.assertIsNone(self.call("GET", "session")["user"])
        self.call("GET", "lobby", status=401)
        self.call("POST", "login", {"username": "Ronovo", "password": PASSWORD}, status=400)
        self.assertEqual(self.call("POST", "login", {"username": "Ronovo", "password": "new-pass1"})["user"], "Ronovo")

    def test_a_refused_reset_leaves_the_player_logged_in(self):
        self.assertEqual(self.reset("cat", status=400)["error"], "That answer is wrong.")
        self.assertEqual(self.reset("rex", "newpass1", status=400)["error"], PASSWORD_RULE)
        self.assertEqual(self.call("GET", "session")["user"], "Ronovo")


if __name__ == "__main__":
    unittest.main()
