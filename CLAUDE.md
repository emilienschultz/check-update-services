# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Scripts run hourly by cron on a server. They check that web services are online and send one mail per service that is down. `README.md` is the user-facing setup guide and documents the mail schedule; keep it in step with the code.

## Commands

```bash
python3 -m unittest -b                                   # all tests
python3 -m unittest -b test_check_services.RunTest       # one class
python3 -m unittest -b test_check_services.RunTest.test_mail_content   # one test
python3 check_services.py --dry-run                      # check services.json, no mail, state untouched
python3 check_services.py --test-mail                    # needs a filled-in .env
```

There is no build step, linter or package manager.

## Constraints

- Standard library only, and the code must run on Python 3.9 (the server's Python may be old). No `match`, no `X | None` annotations, no `tomllib`. Adding a dependency would mean adding a virtualenv step to the README and the cron line.
- Cron runs the script from the home directory, so default paths are resolved from the script's folder (`HERE`), never from the current directory.
- `.env`, `services.json`, `state.json` and `*.log` are per-server files and are git-ignored. The committed templates are `.env.example` and `services.example.json`; update them when a setting or a field is added.

## Architecture

`check_services.py` is the entry point; `mailer.py` only knows how to send a mail.

- **Validation types** live in the `CHECKS` dict in `check_services.py`: type name -> (function, extra required fields). A check function returns `None` when the service is up, or the reason it is down, and may raise on network errors. `check()` turns those exceptions into a reason and retries `ATTEMPTS` times. `load_config()` validates `services.json` against `CHECKS`, so a new type only needs a function and an entry in that dict.
- **Mail providers** live in the `PROVIDERS` dict in `mailer.py`: provider name -> function that reads its own environment settings and returns `send(recipients, subject, text)`. `get_sender()` validates the settings before any check runs, so a broken `.env` fails at once with exit code 2 instead of at the first outage. Providers raise `MailError`.
- **Mail schedule** is `mail_is_due()` plus the state file. `state.json` holds an entry only for services that are down: `{"down_since": epoch, "last_mail": epoch or null}`. An entry disappears when the service is back (no recovery mail). `last_mail` is updated only after a successful send, which is what makes a failed mail retry at the next run. `SLACK` absorbs the few seconds of jitter between cron runs; without it the 12-hour mail would slip to the following hour.
- `run()` takes `send` and `now` as parameters. Tests pass a fake `send` and a fake clock; `send=None` is the dry run.

## Tests

`test_check_services.py` starts one local HTTP server that plays both a monitored service (GET) and the AgentMail API (POST, through `AGENTMAIL_API_URL`). The AgentMail request format is therefore tested, but no test talks to the real API.
