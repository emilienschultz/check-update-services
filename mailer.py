"""Send a plain-text mail with the provider named by MAIL_PROVIDER.

Settings are read from the environment (loaded from .env by check_services.py).
To add a provider, write a function that reads its own settings and returns
send(recipients, subject, text), then register it in PROVIDERS.
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "check-update-services"


class MailError(Exception):
    """The mail settings are wrong or the mail could not be sent."""


def _setting(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise MailError("%s is not set (see .env.example)" % name)
    return value


def _agentmail():
    # https://docs.agentmail.to/api-reference/inboxes/messages/send
    api_key = _setting("AGENTMAIL_API_KEY")
    inbox_id = _setting("AGENTMAIL_INBOX_ID")
    base_url = os.environ.get("AGENTMAIL_API_URL", "").strip() or "https://api.agentmail.to"
    url = "%s/v0/inboxes/%s/messages/send" % (
        base_url.rstrip("/"),
        urllib.parse.quote(inbox_id, safe="@"),
    )

    def send(recipients, subject, text):
        request = urllib.request.Request(
            url,
            data=json.dumps({"to": recipients, "subject": subject, "text": text}).encode(),
            headers={
                "Authorization": "Bearer " + api_key,
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                response.read()
        except urllib.error.HTTPError as error:
            detail = error.read(500).decode("utf-8", errors="replace")
            raise MailError("AgentMail answered HTTP %s: %s" % (error.code, detail))
        except OSError as error:
            raise MailError("could not reach AgentMail: %s" % error)

    return send


PROVIDERS = {"agentmail": _agentmail}


def get_sender():
    """Check the mail settings and return send(subject, text)."""
    name = _setting("MAIL_PROVIDER")
    if name not in PROVIDERS:
        raise MailError(
            "unknown MAIL_PROVIDER %r (available: %s)" % (name, ", ".join(sorted(PROVIDERS)))
        )
    recipients = [address.strip() for address in _setting("MAIL_TO").split(",") if address.strip()]
    send = PROVIDERS[name]()
    return lambda subject, text: send(recipients, subject, text)
