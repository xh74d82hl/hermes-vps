"""The Google skill with fake Google libraries: every credential is written private (0600).

Nothing here has Hermes on its path, so it also shows that the scripts do not need a given version.
"""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/google-workspace/scripts"
AUTH = "https://www.googleapis.com/auth/"
SCOPES = [AUTH + s for s in ("gmail.readonly", "calendar.readonly", "calendar.events",
                             "tasks", "documents", "drive.file")]
TOKEN = {"token": "old", "refresh_token": "r", "client_id": "i", "client_secret": "s",
         "token_uri": "https://oauth2.invalid/token", "scopes": SCOPES, "expiry": "2020-01-01T00:00:00+00:00"}
FAKES = {
    "pm.py": "def ensure_import(name): pass\n",
    "google/oauth2/credentials.py": """import json
class Credentials:
    granted_scopes = None
    def __init__(self, info): self.info, self.valid, self.expired, self.refresh_token = info, False, True, "r"
    @classmethod
    def from_authorized_user_file(cls, path, scopes=None): return cls(json.load(open(path)))
    def refresh(self, request): self.info["token"], self.valid, self.expired = "new", True, False
    def to_json(self): return json.dumps(self.info)
""",
    "google/auth/transport/requests.py": "class Request: pass\n",
    "google_auth_oauthlib/flow.py": """from google.oauth2.credentials import Credentials
class Flow:
    code_verifier = "v"
    def __init__(self, scopes): self.scopes = scopes
    @classmethod
    def from_client_secrets_file(cls, path, scopes, **kw): return cls(scopes)
    def authorization_url(self, **kw): return "https://consent.invalid/?scope=" + "+".join(self.scopes), "state"
    def fetch_token(self, code): self.credentials = Credentials({"token": code, "scopes": self.scopes})
""",
    "googleapiclient/discovery.py": """class Service:
    def __getattr__(self, name): return lambda *a, **k: self
    def execute(self): return {}
def build(*a, **k): return Service()
""",
}


class Credentials(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="hermes-google-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.home, self.bin = self.dir / "home", self.dir / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for name, body in FAKES.items():
            path = self.dir / "fakes" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)

    def run_script(self, name, *args):
        # umask 0: only a mode given at creation can keep the file private.
        return subprocess.run(
            [sys.executable, str(SCRIPTS / name), *args], capture_output=True, text=True, timeout=60,
            stdin=subprocess.DEVNULL, umask=0,
            env={"PATH": str(self.bin), "HOME": str(self.dir), "HERMES_HOME": str(self.home),
                 "PYTHONPATH": str(self.dir / "fakes"), "PYTHONDONTWRITEBYTECODE": "1"})

    def ok(self, name, *args):
        done = self.run_script(name, *args)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def put_token(self, **changes):
        path = self.home / "google_token.json"
        path.write_text(json.dumps({**TOKEN, **changes}))
        path.chmod(0o644)  # what the older version left behind

    def assert_private(self, *names):
        self.assertEqual({p.name: oct(p.stat().st_mode & 0o7777) for p in self.home.iterdir()},
                         {name: "0o600" for name in names})

    def token(self):
        return json.loads((self.home / "google_token.json").read_text())

    def test_the_whole_login_leaves_only_private_files(self):
        secret = self.dir / "client.json"
        secret.write_text('{"installed": {}}')
        self.ok("setup.py", "--client-secret", str(secret))
        self.assert_private("google_client_secret.json")
        self.ok("setup.py", "--auth-url")
        self.assert_private("google_client_secret.json", "google_oauth_pending.json")
        self.ok("setup.py", "--auth-code", "the-code")
        self.assert_private("google_client_secret.json", "google_token.json")
        self.assertEqual(self.token()["token"], "the-code")

    def test_a_refresh_makes_an_open_token_private(self):
        for name, args in (("setup.py", ["--check"]), ("google_api.py", ["tasks", "list"])):
            with self.subTest(name):
                self.put_token()
                self.ok(name, *args)
                self.assertEqual(self.token()["token"], "new")
                self.assert_private("google_token.json")

    def test_a_refresh_by_the_gws_bridge_too(self):
        class Google(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"access_token": "new", "expires_in": 3600}')

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Google)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.handle_request, daemon=True).start()
        gws = self.bin / "gws"
        gws.write_text('#!/bin/sh\necho "$GOOGLE_WORKSPACE_CLI_TOKEN"\n')
        gws.chmod(0o755)
        self.put_token(token_uri=f"http://127.0.0.1:{server.server_port}/token")
        self.assertEqual(self.ok("gws_bridge.py", "drive"), "new\n")
        self.assert_private("google_token.json")

    def test_the_consent_page_asks_for_our_scopes(self):
        (self.home / "google_client_secret.json").write_text("{}")
        url = self.ok("setup.py", "--auth-url").strip()
        self.assertEqual(url.split("scope=")[1].split("+"), SCOPES)


if __name__ == "__main__":
    unittest.main()
