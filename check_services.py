#!/usr/bin/env python3
"""Check that services are online and send a mail for each one that is down.

Meant to be run every hour by cron. See README.md.
"""
import argparse
import http.client
import json
import os
import socket
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

import mailer

HERE = Path(__file__).resolve().parent
USER_AGENT = "check-update-services"
TIMEOUT = 20  # seconds, for each request
ATTEMPTS = 3  # a service is reported down only if every attempt fails
PAUSE = 10  # seconds between two attempts
MAX_BYTES = 2000000  # how much of a page is read

# While a service has been down for less than MAIL_EVERY_RUN_FOR, every run
# sends a mail. After that, a mail is sent every THEN_MAIL_EVERY.
MAIL_EVERY_RUN_FOR = 6 * 3600
THEN_MAIL_EVERY = 12 * 3600
SLACK = 600  # cron does not start a run at the exact same second every time


def load_env(path):
    """Read KEY=VALUE lines into os.environ. Variables that are already set win."""
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return response.read(MAX_BYTES).decode("utf-8", errors="replace")


def check_contains(endpoint):
    """Up if the page loads and contains endpoint["text"]."""
    if endpoint["text"] in fetch(endpoint["url"]):
        return None
    return "the page does not contain %r" % endpoint["text"]


# Validation type -> (function, fields it needs besides name, url and type).
# A function returns None when the service is up, else the reason it is down.
# It may raise on a network or HTTP error: check() reports that as down.
CHECKS = {"contains": (check_contains, ["text"])}


def load_config(path):
    """Return the list of endpoints, or raise ValueError if it is not valid."""
    endpoints = json.loads(Path(path).read_text())
    if not isinstance(endpoints, list):
        raise ValueError("%s must contain a list of endpoints" % path)
    names = set()
    for endpoint in endpoints:
        if not isinstance(endpoint, dict):
            raise ValueError("%s: every endpoint must be an object" % path)
        check_type = endpoint.get("type")
        if check_type not in CHECKS:
            raise ValueError(
                "%s: unknown type %r (available: %s)" % (path, check_type, ", ".join(sorted(CHECKS)))
            )
        for field in ["name", "url"] + CHECKS[check_type][1]:
            if not isinstance(endpoint.get(field), str) or not endpoint[field]:
                raise ValueError("%s: an endpoint has no %r" % (path, field))
        if not endpoint["url"].startswith(("http://", "https://")):
            raise ValueError("%s: %r is not an http(s) url" % (path, endpoint["url"]))
        if endpoint["name"] in names:
            raise ValueError("%s: the name %r is used twice" % (path, endpoint["name"]))
        names.add(endpoint["name"])
    return endpoints


def check(endpoint, attempts=ATTEMPTS, pause=PAUSE):
    """Return None if the endpoint is up, else the reason it is down."""
    run_check = CHECKS[endpoint["type"]][0]
    problem = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(pause)
        try:
            problem = run_check(endpoint)
        except (OSError, http.client.HTTPException, ValueError) as error:
            problem = str(error) or type(error).__name__
        if problem is None:
            return None
    return problem


def mail_is_due(entry, now):
    """Every run mails during the first hours of an outage, then only now and then."""
    if entry["last_mail"] is None:
        return True
    if now - entry["down_since"] <= MAIL_EVERY_RUN_FOR + SLACK:
        return True
    return now - entry["last_mail"] >= THEN_MAIL_EVERY - SLACK


def stamp(seconds):
    return datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M:%S")


def compose(endpoint, problem, down_since, now):
    """Return the subject and the text of the mail about one service that is down."""
    text = "\n".join(
        [
            "%s is down." % endpoint["name"],
            "",
            "URL:        %s" % endpoint["url"],
            "Problem:    %s" % problem,
            "Down since: %s" % stamp(down_since),
            "",
            "Checked from %s at %s." % (socket.gethostname(), stamp(now)),
            "",
        ]
    )
    return "[services] DOWN: %s" % endpoint["name"], text


def run(endpoints, state_path, send, attempts=ATTEMPTS, pause=PAUSE, now=None):
    """Check every endpoint and send one mail per service that is down.

    Return True if every service is up. The state file remembers, for each
    service that is down, since when and when the last mail was sent; this is
    what spaces out the mails of a long outage. With send=None (dry run)
    nothing is mailed and the state file is left alone.
    """
    state_path = Path(state_path)
    previous = json.loads(state_path.read_text()) if state_path.exists() else {}
    now = int(time.time()) if now is None else now
    state = {}
    for endpoint in endpoints:
        name = endpoint["name"]
        problem = check(endpoint, attempts, pause)
        if problem is None:
            print("%s UP   %s" % (stamp(now), name))
            continue
        print("%s DOWN %s - %s" % (stamp(now), name, problem))
        entry = previous.get(name) or {"down_since": now, "last_mail": None}
        state[name] = entry
        if send is None or not mail_is_due(entry, now):
            continue
        try:
            send(*compose(endpoint, problem, entry["down_since"], now))
            entry["last_mail"] = now
            print("%s mail sent for %s" % (stamp(now), name))
        except mailer.MailError as error:
            # last_mail is not updated, so the next run tries again.
            print("%s mail NOT sent for %s: %s" % (stamp(now), name, error), file=sys.stderr)
    if send is not None:
        temporary = state_path.with_name(state_path.name + ".tmp")
        temporary.write_text(json.dumps(state, indent=2) + "\n")
        os.replace(temporary, state_path)
    return not state


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=HERE / "services.json", help="list of endpoints")
    parser.add_argument("--env", default=HERE / ".env", help="mail settings")
    parser.add_argument("--state", default=HERE / "state.json", help="services that are down")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run", action="store_true", help="check and print, send no mail, keep the state"
    )
    mode.add_argument("--test-mail", action="store_true", help="send a test mail and exit")
    args = parser.parse_args()

    if Path(args.env).exists():
        load_env(args.env)
    try:
        send = None if args.dry_run else mailer.get_sender()
        if args.test_mail:
            send("[services] test mail", "The mail settings of check-update-services work.\n")
            print("Test mail sent.")
            return 0
        endpoints = load_config(args.config)
    except (mailer.MailError, OSError, ValueError) as error:
        print("error: %s" % error, file=sys.stderr)
        return 2
    return 0 if run(endpoints, args.state, send) else 1


if __name__ == "__main__":
    sys.exit(main())
