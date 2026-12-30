# check-update-services

Small scripts that check whether web services are online and send a mail for each one that is not. They are run every hour by cron.

- `check_services.py` checks the endpoints and decides which mails to send.
- `mailer.py` sends the mails (only AgentMail for now).
- `services.json` lists the endpoints to check.
- `.env` holds the mail settings.

It needs Python 3.9 or later and nothing else: no package to install.

## When a mail is sent

- No mail while everything is up, and no mail when a service comes back.
- One mail for each service that is down.
- During the first 6 hours of an outage, each hourly run sends a mail.
- After 6 hours, a mail is sent only every 12 hours until the service is back.

A service is considered down only if 3 attempts in a row fail, 10 seconds apart, so a short network glitch sends nothing. If a mail cannot be sent, the next run tries again.

These durations are constants at the top of `check_services.py`.

## Set it up on a server

Use a different machine from the one that hosts the services: if that machine goes down, the checks go down with it.

### 1. Get the scripts

```bash
git clone git@github.com:emilienschultz/check-update-services.git ~/check-update-services
cd ~/check-update-services
python3 --version   # 3.9 or later
```

### 2. List the services

```bash
cp services.example.json services.json
```

Edit `services.json`. It is a list of endpoints:

```json
[
  {
    "name": "ActiveTigger",
    "url": "https://activetigger.example.org/",
    "type": "contains",
    "text": "ActiveTigger"
  }
]
```

| Field | Meaning |
| --- | --- |
| `name` | Name used in the mails and the log. Each name must be unique. |
| `url` | The `http://` or `https://` address to load. |
| `type` | How the service is validated. The only type is `contains`. |
| `text` | For `contains`: text the page must contain. Upper and lower case matter. |

With `contains`, the service is up if the page loads without an HTTP error and its source contains `text`. The script does not run JavaScript, so `text` must be in the HTML the server sends.

Check the list without sending any mail:

```bash
python3 check_services.py --dry-run
```

### 3. Configure the mail

```bash
cp .env.example .env
chmod 600 .env
```

Edit `.env`:

| Variable | Meaning |
| --- | --- |
| `MAIL_PROVIDER` | `agentmail` |
| `MAIL_TO` | Who receives the alerts. Separate several addresses with commas. |
| `AGENTMAIL_API_KEY` | An API key created in the [AgentMail console](https://console.agentmail.to). |
| `AGENTMAIL_INBOX_ID` | The ID of the AgentMail inbox the alerts are sent from. It is the address the inbox was created with, for example `your-inbox@agentmail.to`. |
| `AGENTMAIL_API_URL` | Optional. Set it to `https://api.agentmail.eu` if your account is on the EU server. |

Send a test mail:

```bash
python3 check_services.py --test-mail
```

If it does not arrive, look in the spam folder first.

### 4. Add the cron job

Run `crontab -e` and add this line. It runs the check at the start of every hour and keeps a log:

```cron
0 * * * * /usr/bin/python3 $HOME/check-update-services/check_services.py >> $HOME/check-update-services/check.log 2>&1
```

Replace `/usr/bin/python3` with the result of `which python3` if it is different.

After the next hour, `check.log` has one line per service:

```
2026-12-30 23:00:01 UP   ActiveTigger
```

A mail that could not be sent appears there as `mail NOT sent`, with the reason.

## Files written on the server

- `state.json` remembers which services are down, since when, and when the last mail was sent. Delete it to start from scratch.
- `check.log` is the cron log. It grows by one short line per service per hour.

Both are ignored by git, like `.env` and `services.json`.

## Command line

```
python3 check_services.py              # check, mail if needed (what cron runs)
python3 check_services.py --dry-run    # check and print, no mail, state untouched
python3 check_services.py --test-mail  # send a test mail and exit
```

`--config`, `--env` and `--state` choose other paths for `services.json`, `.env` and `state.json`.

The exit code is 0 if every service is up, 1 if one is down, 2 if the configuration is wrong.

## Tests

```bash
python3 -m unittest -b
```

The tests use a local web server. They never call the real services or AgentMail.
