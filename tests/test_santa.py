import contextlib
import io
import random
import smtplib
import tempfile
import unittest
from pathlib import Path

import santa
from santa import Person


def group(*names, rules=None):
    rules = rules or {}
    return [Person(n, f"{n.lower()}@example.com", frozenset(rules.get(n, ()))) for n in names]


class Draw(unittest.TestCase):
    def check(self, people, pairs):
        names = {p.name for p in people}
        self.assertEqual(set(pairs), names, "everyone gives")
        self.assertEqual(set(pairs.values()), names, "everyone receives exactly once")
        for person in people:
            self.assertNotEqual(pairs[person.name], person.name)
            self.assertNotIn(pairs[person.name], person.cannot_draw)

    def test_rules_hold_for_many_seeds(self):
        people = group("A", "B", "C", "D", "E", "F", rules={"A": ["B"], "B": ["A"], "C": ["D", "E"]})
        for seed in range(300):
            self.check(people, santa.draw(people, random.Random(seed)))

    def test_same_seed_same_draw(self):
        people = group("A", "B", "C", "D", "E")
        self.assertEqual(santa.draw(people, random.Random(7)), santa.draw(people, random.Random(7)))

    def test_different_seeds_give_different_draws(self):
        people = group("A", "B", "C", "D", "E", "F")
        draws = {tuple(sorted(santa.draw(people, random.Random(s)).items())) for s in range(50)}
        self.assertGreater(len(draws), 20)

    def test_two_people_swap(self):
        self.assertEqual(santa.draw(group("A", "B"), random.Random(0)), {"A": "B", "B": "A"})

    def test_tight_constraints_are_solved_not_given_up_on(self):
        # Only one valid draw exists: a single ring A>B>C>D>A.
        people = group("A", "B", "C", "D", rules={"A": ["C", "D"], "B": ["A", "D"], "C": ["A", "B"], "D": ["B", "C"]})
        for seed in range(20):
            self.assertEqual(santa.draw(people, random.Random(seed)), {"A": "B", "B": "C", "C": "D", "D": "A"})

    def test_impossible_rules_are_reported(self):
        cases = [
            group("A", "B", rules={"A": ["B"]}),                                  # A has nobody left
            group("A", "B", "C", rules={"A": ["C"], "B": ["C"]}),                 # nobody may give to C
        ]
        for people in cases:
            with self.assertRaisesRegex(ValueError, "no valid draw"):
                santa.draw(people, random.Random(1))


class Loading(unittest.TestCase):
    def write(self, text):
        handle = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8")
        handle.write(text)
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return Path(handle.name)

    def test_reads_names_emails_and_exclusions(self):
        people = santa.load_people(self.write("name,email,cannot_draw\nAsha,a@x.com,Ben; Chidi\nBen,b@x.com,\nChidi,c@x.com\n"))
        self.assertEqual(people[0], Person("Asha", "a@x.com", frozenset({"Ben", "Chidi"})))
        self.assertEqual(people[2].cannot_draw, frozenset())

    def test_bad_files_are_rejected_with_a_reason(self):
        cases = {
            "name,email\nAsha,a@x.com\n": "at least two",
            "name,email\nAsha,a@x.com\nAsha,b@x.com\n": "share a name",
            "name,email\nAsha,a@x.com\nBen,not-an-email\n": "line 3",
            "name,email,cannot_draw\nAsha,a@x.com,Bne\nBen,b@x.com,\n": "Bne",
        }
        for text, expected in cases.items():
            with self.assertRaisesRegex(ValueError, expected):
                santa.load_people(self.write(text))


class FakeSMTP:
    """Stands in for smtplib.SMTP and records what the script does with it."""
    log: list = []
    reject: set = set()

    def __init__(self, host, port, timeout=None):
        FakeSMTP.log.append(("connect", host, port))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        FakeSMTP.log.append(("starttls",))

    def login(self, user, password):
        FakeSMTP.log.append(("login", user))

    def send_message(self, message):
        if message["To"] in FakeSMTP.reject:
            raise smtplib.SMTPRecipientsRefused({message["To"]: (550, b"no such user")})
        FakeSMTP.log.append(("send", message["To"], message.get_content()))


class Sending(unittest.TestCase):
    ENV = {"SMTP_HOST": "smtp.example.com", "SMTP_USER": "santa@example.com", "SMTP_PASSWORD": "pw"}

    def setUp(self):
        FakeSMTP.log, FakeSMTP.reject = [], set()
        self.csv = Path(__file__).parent.parent / "people.example.csv"

    def run_cli(self, *args, env=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = santa.main([str(self.csv), *args], env=self.ENV if env is None else env, smtp_factory=FakeSMTP)
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_hides_pairs_and_sends_nothing(self):
        code, out, _ = self.run_cli("--dry-run", "--seed", "1")
        self.assertEqual(code, 0)
        self.assertEqual(out.count("(hidden)"), 5)
        self.assertEqual(FakeSMTP.log, [])

    def test_reveal_shows_a_valid_draw(self):
        _, out, _ = self.run_cli("--dry-run", "--reveal", "--seed", "1")
        self.assertNotIn("(hidden)", out)
        self.assertNotIn("Asha <asha@example.com> buys for Ben", out)   # excluded in the example file

    def test_send_encrypts_before_login_and_mails_everyone_their_match(self):
        code, out, _ = self.run_cli("--send", "--seed", "1", "--budget", "$25")
        self.assertEqual(code, 0)
        kinds = [entry[0] for entry in FakeSMTP.log]
        self.assertEqual(kinds[:3], ["connect", "starttls", "login"])
        sends = [entry for entry in FakeSMTP.log if entry[0] == "send"]
        self.assertEqual(len(sends), 5)
        people = santa.load_people(self.csv)
        pairs = santa.draw(people, random.Random(1))
        for _, address, body in sends:
            person = next(p for p in people if p.email == address)
            self.assertIn(f"buying a gift for {pairs[person.name]}.", body)
            self.assertIn("$25", body)
            # Nobody's email mentions anyone else's match.
            others = {pairs[p.name] for p in people} - {pairs[person.name], person.name}
            self.assertFalse(any(f"gift for {name}" in body for name in others))

    def test_one_bad_address_does_not_stop_the_rest(self):
        FakeSMTP.reject = {"chidi@example.com"}
        code, out, err = self.run_cli("--send", "--seed", "1")
        self.assertEqual(code, 1)
        self.assertIn("sent 4 of 5", out)
        self.assertIn("chidi@example.com", err)

    def test_resend_to_one_person_keeps_the_same_match(self):
        self.run_cli("--send", "--seed", "9")
        first = {e[1]: e[2] for e in FakeSMTP.log if e[0] == "send"}
        FakeSMTP.log = []
        self.run_cli("--send", "--seed", "9", "--only", "Chidi")
        again = [e for e in FakeSMTP.log if e[0] == "send"]
        self.assertEqual(len(again), 1)
        self.assertEqual(again[0][2], first["chidi@example.com"])

    def test_missing_credentials_stop_before_connecting(self):
        code, _, err = self.run_cli("--send", env={"SMTP_HOST": "smtp.example.com"})
        self.assertEqual(code, 1)
        self.assertIn("SMTP_USER", err)
        self.assertEqual(FakeSMTP.log, [])

    def test_unknown_only_name(self):
        code, _, err = self.run_cli("--dry-run", "--only", "Zed")
        self.assertEqual(code, 1)
        self.assertIn("Zed", err)


if __name__ == "__main__":
    unittest.main()
