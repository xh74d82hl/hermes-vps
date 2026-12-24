"""The Google skill without Google: the scripts are loaded as they are, only the service is fake."""

import base64
import contextlib
import importlib.util
import io
import json
import re
import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1] / "skills/google-workspace"


def load(name):
    """A fresh copy of one script. Google's libraries are imported only when a service is built."""
    spec = importlib.util.spec_from_file_location(f"google_skill_{name}", SKILL / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", list(sys.path)), mock.patch.object(sys, "dont_write_bytecode", True):
        spec.loader.exec_module(module)
    return module


def run(module, *args):
    """Standard output of the script's own command line."""
    out = io.StringIO()
    with mock.patch.object(sys, "argv", [module.__file__, *args]), contextlib.redirect_stdout(out):
        module.main()
    return out.getvalue()


class FakeTasks:
    """tasks.list as the server answers it, with the client library's reading of a boolean."""

    def __init__(self, items):
        self.items, self.requests = items, []

    def tasks(self):
        return self

    def list(self, tasklist, maxResults, showCompleted, showHidden, pageToken=None):
        self.requests.append(pageToken)
        # googleapiclient sends str(bool(value)): any text that is not empty means true.
        shown = [t for t in self.items if (bool(showCompleted) and bool(showHidden)) or t["status"] != "completed"]
        start = int(pageToken or 0)
        page = {"items": shown[start:start + maxResults]}
        if start + maxResults < len(shown):
            page["nextPageToken"] = str(start + maxResults)
        return mock.Mock(execute=lambda: page)


class Tasks(unittest.TestCase):
    def list(self, items, *args):
        api, service = load("google_api"), FakeTasks(items)
        api.build_service = lambda *a: service
        return [t["id"] for t in json.loads(run(api, "tasks", "list", *args))], service

    def setUp(self):
        self.done = [{"id": f"d{i}", "status": "completed"} for i in range(150)]
        self.open = [{"id": f"o{i}", "status": "needsAction"} for i in range(230)]

    def test_completed_tasks_do_not_take_the_place_of_open_ones(self):
        found, service = self.list(self.done + self.open[:3])
        self.assertEqual(found, ["o0", "o1", "o2"])
        self.assertEqual(len(service.requests), 1)  # the server left the completed ones out

    def test_every_page_is_read(self):
        found, service = self.list(self.open)
        self.assertEqual(found, [t["id"] for t in self.open])
        self.assertEqual(service.requests, [None, "100", "200"])

    def test_all_includes_the_completed_ones(self):
        found, _ = self.list(self.done + self.open, "--all")
        self.assertEqual(len(found), 380)

    def test_max_limits_the_answer_and_the_requests(self):
        found, service = self.list(self.open, "--max", "5")
        self.assertEqual(found, ["o0", "o1", "o2", "o3", "o4"])
        self.assertEqual(len(service.requests), 1)

    def test_an_empty_list(self):
        self.assertEqual(self.list([])[0], [])


def part(kind, content, **more):
    """One part of a message as the Gmail API returns it."""
    if isinstance(content, list):
        return {"mimeType": kind, "filename": "", "body": {"size": 0}, "parts": content, **more}
    data = base64.urlsafe_b64encode(content.encode()).decode()
    return {"mimeType": kind, "filename": "", "body": {"data": data}, **more}


class Mail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api = load("google_api")

    def body(self, payload):
        return self.api._extract_message_body({"payload": payload})

    def html(self, markup):
        return self.body(part("text/html", markup))

    def test_the_text_is_found_at_any_depth(self):
        text = part("text/plain", "Ciao, perché no?\r\n")
        both = part("multipart/alternative", [text, part("text/html", "<p>Ciao</p>")])
        related = part("multipart/related", [both, part("image/png", "x", filename="logo.png")])
        pdf = part("application/pdf", "%PDF", filename="fattura.pdf")
        for name, payload in {"top": text, "alternative": both, "related": related,
                              "with attachment": part("multipart/mixed", [both, pdf]),
                              "deep": part("multipart/signed", [part("multipart/mixed", [related, pdf])])}.items():
            with self.subTest(name):
                self.assertEqual(self.body(payload), "Ciao, perché no?\r\n")

    def test_html_when_the_plain_text_is_missing_or_blank(self):
        page = part("multipart/related", [part("text/html", "<b>Ciao</b>"), part("image/png", "x", filename="a.png")])
        for name, parts in {"missing": [page], "blank": [part("text/plain", " \r\n"), page],
                            "other forms": [part("text/x-amp-html", "<html amp>no</html>"), page]}.items():
            with self.subTest(name):
                self.assertEqual(self.body(part("multipart/alternative", parts)), "Ciao")

    def test_text_around_an_attachment_is_kept_and_the_attachment_is_not(self):
        note = part("text/plain", "secret notes", filename="notes.txt")
        payload = part("multipart/mixed", [part("text/plain", "before"), note, part("text/html", "<p>after</p>")])
        self.assertEqual(self.body(payload), "before\n\nafter")

    def test_a_message_without_text(self):
        for payload in ({}, part("application/pdf", "x"), part("multipart/mixed", []),
                        {"mimeType": "text/plain", "body": {"size": 0}}):
            with self.subTest(payload):
                self.assertEqual(self.body(payload), "")

    def test_html_becomes_readable_text(self):
        self.assertEqual(self.html("""<!DOCTYPE html><html><head><title>Offer</title>
            <style>p { color: red }</style></head><body>
            <h1>La tua
               bolletta</h1><p>Importo:&nbsp;<b>42,10&nbsp;&euro;</b> &amp; spese</p>
            <div>Prima riga</div><div>Seconda<br>Terza</div>
            <table><tr><td>Scadenza</td><td>10/01</td></tr><tr><td>Codice</td><td>7</td></tr></table>
            <ul><li>uno</li><li>due</li></ul><script>track()</script></body></html>"""),
            "La tua bolletta\n\nImporto: 42,10 € & spese\n\nPrima riga\nSeconda\nTerza\n\n"
            "Scadenza 10/01\nCodice 7\n\n- uno\n- due")

    def test_links_keep_their_address_once(self):
        url = "https://example.com/a?b=1"
        self.assertEqual(self.html(f'<a href="{url}"><img src="x"></a><a href="{url}&amp;c">Conferma</a> '
                                   f'<a href="{url}&amp;c">qui</a> <a href="{url}">{url}</a> <a href="mailto:x">scrivi</a>'),
                         f"Conferma ({url}&c) qui {url} scrivi")

    def test_what_nobody_sees_is_left_out(self):
        self.assertEqual(self.html("<div>Anteprima&zwnj;&#847;&shy; &#8203; &nbsp;</div><!-- nota --><p>Testo</p>"),
                         "Anteprima\n\nTesto")

    def test_outlook_and_broken_markup(self):
        for markup in ("<!--[if mso]><p>no</p><![endif]--><p>Ciao</p>", "<![if !mso]><p>Ciao</p><![endif]>",
                       "<![strano]><p>Ciao</p>", "<p>Ciao</p></div></a></table>",
                       "<p>Ciao<", "Ciao"):
            with self.subTest(markup):
                self.assertTrue(self.html(markup).startswith("Ciao"), self.html(markup))
                self.assertNotIn("no", self.html(markup))

    def test_gmail_get_prints_it(self):
        api = load("google_api")
        message = {"id": "m", "threadId": "t", "payload": part("multipart/mixed", [part("text/html", "<p>Ciao</p>")])}
        api._gws_binary = lambda: None
        api.build_service = lambda *a: mock.MagicMock(**{
            "users.return_value.messages.return_value.get.return_value.execute.return_value": message})
        self.assertEqual(json.loads(run(api, "gmail", "get", "m"))["body"], "Ciao")


def documented():
    """Every command line the skill's texts show, as (script, arguments)."""
    for path in sorted(SKILL.rglob("*.md")):
        text = path.read_text()
        for name, line in re.findall(r"\$(GSETUP|GAPI) ([^\n`]+)", text):
            script = {"GSETUP": "setup", "GAPI": "google_api"}[name]
            yield script, tuple(shlex.split(line, comments=True))


class Documentation(unittest.TestCase):
    def test_every_command_shown_is_accepted(self):
        modules = {name: load(name) for name in ("setup", "google_api")}
        for module in modules.values():  # parse for real, run nothing
            for name, value in list(vars(module).items()):
                if getattr(value, "__module__", "") == module.__name__ and name != "main" and callable(value):
                    setattr(module, name, mock.Mock(return_value=True))
        shown = set(documented())
        self.assertGreater(len(shown), 30)
        for script, args in sorted(shown):
            with self.subTest(f"{script} {shlex.join(args)}"), contextlib.redirect_stderr(io.StringIO()) as said:
                try:
                    run(modules[script], *args)
                except SystemExit as stop:
                    self.assertEqual(stop.code, 0, said.getvalue())

    def test_no_file_or_field_that_the_scripts_do_not_know(self):
        code = "".join(p.read_text() for p in (SKILL / "scripts").glob("*.py"))
        for path in SKILL.rglob("*.md"):
            for name in re.findall(r"google_oauth_\w+\.\w+|\bfresh_auth_url\b|\bauth_url\b", path.read_text()):
                self.assertIn(name, code, path.name)


class Scopes(unittest.TestCase):
    AUTH = "https://www.googleapis.com/auth/"
    OURS = ["gmail.readonly", "calendar.readonly", "calendar.events", "tasks", "documents", "drive.file"]

    def test_both_scripts_ask_for_the_narrow_ones(self):
        for name in ("setup", "google_api"):
            self.assertEqual(load(name).SCOPES, [self.AUTH + s for s in self.OURS], name)

    def test_commands_that_google_would_refuse_are_not_offered(self):
        # None of these methods accepts a scope of ours, says Google's own API description.
        refused = {("gmail", "send"), ("gmail", "reply"), ("gmail", "modify"), ("contacts", "list")}
        self.assertEqual({args[:2] for script, args in documented() if script == "google_api"} & refused, set())
        text = (SKILL / "SKILL.md").read_text()
        for group, action in refused:
            self.assertIn(f"`{group} {action}`", text)  # named as refused, not left to be guessed

    def test_setup_names_every_api_the_scopes_need(self):
        step = (SKILL / "SKILL.md").read_text().split("### Step 2")[1].split("### Step 3")[0]
        for api in ("Gmail", "Google Calendar", "Google Tasks", "Google Docs", "Google Drive"):
            self.assertIn(f"{api} API", step)


class Reminders(unittest.TestCase):
    def test_a_request_with_an_hour_goes_to_the_reminders_skill(self):
        text = (SKILL / "SKILL.md").read_text()
        rule = re.search(r"^9\. .*(?:\n   .*)*", text, re.M)[0]
        tasks = text.split("### Tasks")[1].split("### ")[0]
        for name, part_of_it in {"rule 9": rule, "tasks": tasks}.items():
            with self.subTest(name):
                self.assertIn("`reminders` skill", part_of_it)
                self.assertNotRegex(part_of_it, r"(?i)calendar\s+event with a reminder")


if __name__ == "__main__":
    unittest.main()
