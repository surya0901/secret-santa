# Secret Santa

**[Live demo](https://surya0901.github.io/secret-santa/)** Runs this repository's own Python in the browser with [Pyodide](https://pyodide.org).

Draws Secret Santa names for a group and emails each person their match, without the organiser having to see the pairs.

```
$ python santa.py people.csv --dry-run --seed 2026
Asha <asha@example.com> buys for (hidden)
Ben <ben@example.com> buys for (hidden)
...
5 emails would be sent. Nothing was sent.

$ python santa.py people.csv --send --seed 2026 --budget '$25'
sent 5 of 5
```

Python 3.10+, standard library only.

## Setup

Copy `people.example.csv` to `people.csv` and fill it in:

```
name,email,cannot_draw
Asha,asha@example.com,Ben
Ben,ben@example.com,Asha
Chidi,chidi@example.com,
```

`cannot_draw` is optional. Use it for couples or to avoid repeating last year, with several names separated by semicolons.

Mail settings are read from the environment so no password ever sits in a file:

```
export SMTP_HOST=smtp.gmail.com
export SMTP_USER=you@gmail.com
export SMTP_PASSWORD=...        # for Gmail, an app password, not your login
```

`people.csv` and `.env` are in `.gitignore`.

Run the tests with `python -m unittest discover -s tests -t .`

## What it does beyond the tutorial

The [Codédex version](https://www.codedex.io/projects/automate-secret-santa-emails-with-smtp) shuffles a list and sends. That leaves a few real problems.

**Exclusions, and a draw that cannot get stuck.** The common approach is to shuffle and retry until nobody has themselves. Add exclusions and that can take a very long time, or loop forever if the rules make a draw impossible. `draw()` is a depth-first search with backtracking: give the next person a random allowed match, continue, and back up if someone ends up with no one left. People with the fewest options go first, which avoids most dead ends. It always terminates, and when no draw exists it says so. A test builds a group where exactly one valid draw exists and checks it is found on every seed.

**The organiser can stay in the game.** `--dry-run` checks the file and shows who would be emailed with the matches hidden. `--reveal` is there if you really want to look.

**A failed send does not wreck the draw.** If one address bounces, the others still go out and the script lists exactly who was missed. Because `--seed` makes the draw repeatable, you can fix the address and run `--send --seed 2026 --only Chidi`, and Chidi gets the same match as before. Without a seed, a retry would redraw and everyone who already got an email would have the wrong person.

**Typos fail loudly.** A name in `cannot_draw` that is not on the list stops the run with a message, since quietly ignoring it would mean a couple could draw each other.

**The password is sent encrypted.** The connection is upgraded with STARTTLS before login. The test suite checks the order: connect, STARTTLS, then login.

## Testing without sending email

`main()` takes the SMTP class as a parameter. Tests pass a fake that records every call, so the whole command line is exercised, including a rejected recipient and missing credentials, with no network. The checks include that each email names only that person's match and nobody else's.

## Limits

- The draw is random but not perfectly uniform over all valid draws, because of the most-constrained-first ordering. For a gift exchange that does not matter.
- Sending is plain text over a single SMTP connection. A large group on a provider with rate limits would need pauses between messages.
- The automated tests use a stand-in for the mail server. Before the real thing, do a `--dry-run`, then a real send to a two person list of your own addresses.
