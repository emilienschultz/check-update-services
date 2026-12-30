import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import check_services
import mailer


class Handler(BaseHTTPRequestHandler):
    """A fake service (GET) and a fake AgentMail API (POST)."""

    posts = []
    post_status = 200

    def do_GET(self):
        self.send_response(500 if self.path == "/error" else 200)
        self.end_headers()
        self.wfile.write(b"Welcome to ActiveTigger" if self.path == "/ok" else b"something else")

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Handler.posts.append((self.path, self.headers["Authorization"], json.loads(body)))
        self.send_response(Handler.post_status)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = "http://127.0.0.1:%d" % cls.server.server_port
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Handler.posts = []
        Handler.post_status = 200
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def endpoint(self, path, name="svc"):
        return {"name": name, "url": self.base + path, "type": "contains", "text": "ActiveTigger"}


class CheckTest(ServerTest):
    def check(self, endpoint):
        return check_services.check(endpoint, attempts=2, pause=0)

    def test_up_when_the_page_contains_the_text(self):
        self.assertIsNone(self.check(self.endpoint("/ok")))

    def test_down_when_the_text_is_missing(self):
        self.assertIn("does not contain", self.check(self.endpoint("/other")))

    def test_down_on_http_error(self):
        self.assertIn("500", self.check(self.endpoint("/error")))

    def test_down_when_nothing_answers(self):
        endpoint = dict(self.endpoint("/ok"), url="http://127.0.0.1:1/")
        self.assertIsNotNone(self.check(endpoint))


HOUR = 3600


class RunTest(ServerTest):
    def setUp(self):
        super().setUp()
        self.state = self.folder / "state.json"
        self.mails = []

    def send(self, subject, text):
        self.mails.append((subject, text))

    def run_at(self, hour, *paths, send="default"):
        endpoints = [self.endpoint(path, name="svc%d" % i) for i, path in enumerate(paths)]
        return check_services.run(
            endpoints,
            self.state,
            self.send if send == "default" else send,
            attempts=1,
            pause=0,
            now=1000000 + hour * HOUR,
        )

    def hours_with_a_mail(self, hours):
        result = []
        for hour in hours:
            before = len(self.mails)
            self.run_at(hour, "/error")
            if len(self.mails) > before:
                result.append(hour)
        return result

    def test_no_mail_when_up(self):
        self.assertTrue(self.run_at(0, "/ok"))
        self.assertEqual(self.mails, [])

    def test_mail_content(self):
        self.assertFalse(self.run_at(0, "/error"))
        subject, text = self.mails[0]
        self.assertEqual(subject, "[services] DOWN: svc0")
        self.assertIn(self.base + "/error", text)
        self.assertIn("500", text)

    def test_one_mail_per_service_that_is_down(self):
        self.run_at(0, "/error", "/ok", "/other")
        self.assertEqual([subject for subject, _ in self.mails], [
            "[services] DOWN: svc0",
            "[services] DOWN: svc2",
        ])

    def test_hourly_mails_for_six_hours_then_every_twelve_hours(self):
        self.assertEqual(
            self.hours_with_a_mail(range(0, 44)),
            [0, 1, 2, 3, 4, 5, 6, 18, 30, 42],
        )

    def test_no_mail_when_back_up_and_a_new_outage_starts_again(self):
        self.assertEqual(self.hours_with_a_mail(range(0, 10)), [0, 1, 2, 3, 4, 5, 6])
        self.assertTrue(self.run_at(10, "/ok"))
        self.assertEqual(len(self.mails), 7)
        self.assertEqual(json.loads(self.state.read_text()), {})
        self.assertEqual(self.hours_with_a_mail(range(11, 14)), [11, 12, 13])

    def test_mail_is_retried_at_the_next_run_if_it_failed(self):
        def failing(subject, text):
            raise mailer.MailError("no network")

        self.assertEqual(self.hours_with_a_mail(range(0, 8)), [0, 1, 2, 3, 4, 5, 6])
        for hour in range(8, 18):
            self.run_at(hour, "/error")
        self.run_at(18, "/error", send=failing)
        self.assertEqual(self.hours_with_a_mail(range(19, 32)), [19, 31])

    def test_dry_run_leaves_the_state_alone(self):
        self.assertFalse(self.run_at(0, "/error", send=None))
        self.assertFalse(self.state.exists())


class MailerTest(ServerTest):
    def env(self, **changes):
        values = {
            "MAIL_PROVIDER": "agentmail",
            "MAIL_TO": "a@example.org, b@example.org",
            "AGENTMAIL_API_KEY": "secret",
            "AGENTMAIL_INBOX_ID": "alerts@agentmail.to",
            "AGENTMAIL_API_URL": self.base,
        }
        values.update(changes)
        return mock.patch.dict(os.environ, values, clear=True)

    def test_agentmail_request(self):
        with self.env():
            mailer.get_sender()("subject", "text")
        self.assertEqual(
            Handler.posts,
            [
                (
                    "/v0/inboxes/alerts@agentmail.to/messages/send",
                    "Bearer secret",
                    {"to": ["a@example.org", "b@example.org"], "subject": "subject", "text": "text"},
                )
            ],
        )

    def test_agentmail_refusal_is_a_mail_error(self):
        Handler.post_status = 403
        with self.env():
            with self.assertRaises(mailer.MailError):
                mailer.get_sender()("subject", "text")

    def test_missing_or_unknown_settings(self):
        for changes in ({"AGENTMAIL_API_KEY": ""}, {"MAIL_TO": ""}, {"MAIL_PROVIDER": "pigeon"}):
            with self.env(**changes):
                with self.assertRaises(mailer.MailError):
                    mailer.get_sender()


class FilesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_load_env(self):
        path = self.folder / ".env"
        path.write_text("# comment\n\nA_PLAIN=one\nexport A_QUOTED=\"two words\"\nA_KEPT=file\n")
        with mock.patch.dict(os.environ, {"A_KEPT": "environment"}, clear=True):
            check_services.load_env(path)
            self.assertEqual(os.environ["A_PLAIN"], "one")
            self.assertEqual(os.environ["A_QUOTED"], "two words")
            self.assertEqual(os.environ["A_KEPT"], "environment")

    def test_example_config_is_valid(self):
        endpoints = check_services.load_config(check_services.HERE / "services.example.json")
        self.assertEqual(endpoints[0]["type"], "contains")

    def test_invalid_configs_are_refused(self):
        good = {"name": "a", "url": "https://example.org/", "type": "contains", "text": "x"}
        bad_configs = [
            {"endpoints": [good]},
            [dict(good, type="ping")],
            [dict(good, text="")],
            [dict(good, url="file:///etc/passwd")],
            [good, good],
        ]
        path = self.folder / "services.json"
        for config in bad_configs:
            path.write_text(json.dumps(config))
            with self.assertRaises(ValueError):
                check_services.load_config(path)


if __name__ == "__main__":
    unittest.main()
