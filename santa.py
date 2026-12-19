"""Draw Secret Santa names and email each person who they are buying for.

    python santa.py people.csv --dry-run             show who would be emailed, names hidden
    python santa.py people.csv --dry-run --reveal    show the actual pairs (spoils it for you)
    python santa.py people.csv --send --seed 2026    draw and send

people.csv has a header row and three columns: name, email, cannot_draw.
The last one is optional and lists people this person must not be given,
separated by semicolons (partners, or last year's match).

SMTP settings come from the environment, never from this file:
    SMTP_HOST  SMTP_PORT (default 587)  SMTP_USER  SMTP_PASSWORD
"""

from __future__ import annotations

import argparse
import csv
import os
import random
import smtplib
import ssl
import sys
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path


@dataclass(frozen=True)
class Person:
    name: str
    email: str
    cannot_draw: frozenset[str] = field(default_factory=frozenset)


def load_people(path: Path) -> list[Person]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    people = []
    for line, row in enumerate(rows, start=2):
        name = (row.get("name") or "").strip()
        email = (row.get("email") or "").strip()
        if not name or "@" not in email:
            raise ValueError(f"line {line}: every row needs a name and an email address")
        blocked = frozenset(n.strip() for n in (row.get("cannot_draw") or "").split(";") if n.strip())
        people.append(Person(name, email, blocked))
    validate(people)
    return people


def validate(people: list[Person]) -> None:
    names = [p.name for p in people]
    if len(people) < 2:
        raise ValueError("need at least two people")
    if len(set(names)) != len(names):
        raise ValueError("two people share a name, so the draw would be ambiguous")
    known = set(names)
    for person in people:
        unknown = person.cannot_draw - known
        if unknown:
            # Almost always a typo. Failing here beats silently ignoring the rule.
            raise ValueError(f"{person.name} cannot draw {', '.join(sorted(unknown))}, who is not on the list")


def draw(people: list[Person], rng: random.Random) -> dict[str, str]:
    """Return {giver: receiver} with nobody drawing themselves or anyone they must not.

    Shuffling the list and retrying until it works is the usual approach, but
    with exclusions it can loop for a long time, and forever if no valid draw
    exists. This is a depth-first search instead: give the next person a
    random allowed receiver, move on, and back up when someone is left with
    no options. It either finds a draw or proves there is none.
    """
    names = [p.name for p in people]
    allowed = {p.name: [n for n in names if n != p.name and n not in p.cannot_draw] for p in people}

    # Handle the most constrained people first. Someone with one possible
    # receiver should claim them before anyone else can, which avoids most backtracking.
    order = sorted(names, key=lambda n: (len(allowed[n]), rng.random()))
    result: dict[str, str] = {}
    taken: set[str] = set()

    def assign(i: int) -> bool:
        if i == len(order):
            return True
        giver = order[i]
        options = [n for n in allowed[giver] if n not in taken]
        rng.shuffle(options)
        for receiver in options:
            result[giver] = receiver
            taken.add(receiver)
            if assign(i + 1):
                return True
            taken.discard(receiver)
            del result[giver]
        return False

    if not assign(0):
        raise ValueError("no valid draw exists with these exclusions")
    return result


def build_messages(people: list[Person], pairs: dict[str, str], sender: str, budget: str | None = None) -> list[EmailMessage]:
    messages = []
    for person in people:
        receiver = pairs[person.name]
        body = [f"Hi {person.name},", "", f"You are buying a gift for {receiver}."]
        if budget:
            body += ["", f"The budget is {budget}."]
        body += ["", "Keep it secret."]
        message = EmailMessage()
        message["Subject"] = "Your Secret Santa match"
        message["From"] = sender
        message["To"] = person.email
        message.set_content("\n".join(body))
        messages.append(message)
    return messages


def send_all(messages: list[EmailMessage], host: str, port: int, user: str, password: str, smtp_factory=smtplib.SMTP):
    """Send every message over one connection. Returns (sent, failed) lists of addresses.

    One failure does not stop the rest. The caller is told exactly who did
    not get an email, and running again with the same --seed reproduces the
    same draw, so those people can be retried without changing anyone's match.
    """
    sent, failed = [], []
    with smtp_factory(host, port, timeout=30) as server:
        # STARTTLS upgrades the connection to encrypted before the password is sent.
        server.starttls(context=ssl.create_default_context())
        server.login(user, password)
        for message in messages:
            try:
                server.send_message(message)
                sent.append(message["To"])
            except smtplib.SMTPException as error:
                failed.append((message["To"], str(error)))
    return sent, failed


def main(argv: list[str] | None = None, env: dict | None = None, smtp_factory=smtplib.SMTP) -> int:
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(description="Draw Secret Santa names and email them.")
    parser.add_argument("people", type=Path, help="CSV with name, email and optional cannot_draw columns")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="draw but send nothing")
    mode.add_argument("--send", action="store_true", help="draw and send the emails")
    parser.add_argument("--reveal", action="store_true", help="with --dry-run, print the real pairs")
    parser.add_argument("--seed", type=int, help="repeat the same draw later, for example to resend")
    parser.add_argument("--only", action="append", default=[], metavar="NAME", help="send only to this person (repeatable)")
    parser.add_argument("--budget", help='mentioned in the email, for example "$25"')
    args = parser.parse_args(argv)

    try:
        people = load_people(args.people)
        pairs = draw(people, random.Random(args.seed))
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    recipients = [p for p in people if not args.only or p.name in args.only]
    missing = set(args.only) - {p.name for p in people}
    if missing:
        print(f"error: --only names not on the list: {', '.join(sorted(missing))}", file=sys.stderr)
        return 1

    if args.dry_run:
        for person in recipients:
            # Hidden by default so the organiser can check the list without learning the draw.
            shown = pairs[person.name] if args.reveal else "(hidden)"
            print(f"{person.name} <{person.email}> buys for {shown}")
        print(f"\n{len(recipients)} emails would be sent. Nothing was sent.")
        return 0

    settings = {key: env.get(key, "") for key in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD")}
    absent = [key for key, value in settings.items() if not value]
    if absent:
        print(f"error: set {', '.join(absent)} in the environment before sending", file=sys.stderr)
        return 1
    if args.seed is None:
        print("note: no --seed given, so this exact draw cannot be repeated if a resend is needed", file=sys.stderr)

    messages = build_messages(recipients, pairs, sender=settings["SMTP_USER"], budget=args.budget)
    try:
        sent, failed = send_all(messages, settings["SMTP_HOST"], int(env.get("SMTP_PORT", "587")),
                                settings["SMTP_USER"], settings["SMTP_PASSWORD"], smtp_factory)
    except (smtplib.SMTPException, OSError) as error:
        print(f"error: could not connect or log in, nothing was sent: {error}", file=sys.stderr)
        return 1

    print(f"sent {len(sent)} of {len(messages)}")
    for address, reason in failed:
        print(f"  not sent to {address}: {reason}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
