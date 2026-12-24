"""The Google skill without Google: the scripts are loaded as they are, only the service is fake."""

import base64
import contextlib
import importlib.util
import io
import json
import re
import shlex
import subprocess
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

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


def once(page, served):
    """Refuse a page already served: a lost page token would ask for the first one for ever."""
    if page in served:
        raise AssertionError(f"page asked twice: {page}")
    served.append(page)


class FakeTasks:
    """tasks.list as the server answers it, with the client library's reading of a boolean."""

    def __init__(self, items):
        self.items, self.requests = items, []

    def tasks(self):
        return self

    def list(self, tasklist, maxResults, showCompleted, showHidden, pageToken=None):
        once(pageToken, self.requests)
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


class Fakes(unittest.TestCase):
    """The two loops over pages end only if the token goes on, so no fake may answer for ever."""

    def test_a_page_is_served_once(self):
        tasks = FakeTasks([{"id": f"o{i}", "status": "needsAction"} for i in range(3)])
        calendar = FakeCalendar({"id": "me", "events": [all_day(f"e{i}", "2026-12-24", "2026-12-25") for i in range(3)]})
        window = {"timeMin": "2026-12-24T00:00:00+01:00", "timeMax": "2026-12-25T00:00:00+01:00"}
        for name, ask in {
                "tasks": lambda **page: tasks.list("@default", 2, False, False, **page),
                "events": lambda **page: calendar.events().list(calendarId="me", **window, **page),
                "calendars": lambda **page: calendar.calendarList().list(**page)}.items():
            for page in ({}, {"pageToken": "2"}):
                with self.subTest(name, **page):
                    ask(**page).execute()
                    self.assertRaises(AssertionError, ask, **page)


def timed(uid, start, end, **more):
    return {"id": uid, "iCalUID": f"{uid}@google.com", "summary": uid, "start": {"dateTime": start}, "end": {"dateTime": end}, **more}


def all_day(uid, first, after, **more):
    return {"id": uid, "iCalUID": f"{uid}@google.com", "summary": uid, "start": {"date": first}, "end": {"date": after}, **more}


class FakeCalendar:
    """calendarList, events and settings as the API describes them, two results per page. For one command."""

    def __init__(self, *calendars, zone="Europe/Rome", broken=()):
        self.calendars, self.zone, self.broken, self.requests, self.served = calendars, zone, broken, [], []

    def page(self, kind, items, params):
        once((kind, params.get("pageToken")), self.served)
        self.requests.append((kind, params))
        start = int(params.get("pageToken") or 0)
        more = {"nextPageToken": str(start + 2)} if start + 2 < len(items) else {}
        return mock.Mock(execute=lambda: {"items": items[start:start + 2], **more})

    def calendarList(self):
        entries = [{k: v for k, v in c.items() if k != "events"} for c in self.calendars]
        return mock.Mock(list=lambda **params: self.page("calendars", entries, params))

    def settings(self):
        def get(setting):
            self.requests.append(("setting", setting))
            return mock.Mock(execute=lambda: {"value": self.zone})
        return mock.Mock(get=get)

    def events(self):
        return mock.Mock(list=self.list)

    def list(self, **params):
        if params["calendarId"] in self.broken:
            raise OSError("no answer")
        calendar = next(c for c in self.calendars if params["calendarId"] in (c["id"], "primary"))
        since, until = (datetime.fromisoformat(params[k]) for k in ("timeMin", "timeMax"))

        def moment(when):  # an all-day event is a day of its own calendar, not of the user
            if "date" in when:
                return datetime.fromisoformat(when["date"]).replace(tzinfo=ZoneInfo(calendar.get("timeZone", "UTC")))
            return datetime.fromisoformat(when["dateTime"])

        found = []
        for event in calendar.get("events", []):
            found += event["instances"] if "instances" in event and params.get("singleEvents") else [event]
        return self.page(calendar["id"], [e for e in found if moment(e["end"]) > since and moment(e["start"]) < until], params)

    def asked(self, kind):
        return [params for k, params in self.requests if k == kind]


def gws(service):
    """subprocess.run for the gws program: gws calendar <resource> <method> --params <json>."""
    def run(command, **_):
        _, _, resource, method, _, params = command
        try:
            answer = getattr(getattr(service, resource)(), method)(**json.loads(params)).execute()
        except OSError as failure:
            return subprocess.CompletedProcess(command, 1, "", f"{failure}\n")
        return subprocess.CompletedProcess(command, 0, json.dumps(answer), "")
    return run


class Calendar(unittest.TestCase):
    DAY = ("--start", "2026-12-24", "--end", "2026-12-25")

    def list(self, service, *args, through_gws=False):
        """(events, standard error, exit code) of `calendar list`."""
        api = load("google_api")
        api._gws_binary = lambda: "gws" if through_gws else None
        api._ensure_authenticated = lambda: None
        api.subprocess = mock.Mock(run=gws(service))
        api.build_service = lambda *a: service
        out, err, code = io.StringIO(), io.StringIO(), 0
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), \
                mock.patch.object(sys, "argv", ["google_api.py", "calendar", "list", *args]):
            try:
                api.main()
            except SystemExit as stop:
                code = stop.code
        return json.loads(out.getvalue() or "null"), err.getvalue(), code

    def names(self, service, *args):
        events, err, code = self.list(service, "--calendar", "all", *(args or self.DAY))
        self.assertEqual((err, code), ("", 0))
        return [e["summary"] for e in events]

    def test_the_default_is_still_the_primary_calendar(self):
        service = FakeCalendar({"id": "me", "primary": True, "events": [
            timed("a", "2026-12-24T09:00:00+01:00", "2026-12-24T10:00:00+01:00", location="Roma")]})
        args = ("--start", "2026-12-24T00:00:00+01:00", "--end", "2026-12-24T23:00:00Z")
        events, _, _ = self.list(service, *args)
        self.assertEqual(events, [{"id": "a", "summary": "a", "start": "2026-12-24T09:00:00+01:00",
                                   "end": "2026-12-24T10:00:00+01:00", "location": "Roma", "description": "",
                                   "status": "", "htmlLink": ""}])
        (_, asked), = service.requests  # one request, and not one for the timezone
        for name, wanted in (("timeMin", args[1]), ("timeMax", args[3])):
            self.assertEqual(datetime.fromisoformat(asked.pop(name)), datetime.fromisoformat(wanted))
        self.assertEqual(asked, {"calendarId": "primary", "maxResults": 25, "singleEvents": True, "orderBy": "startTime"})

    def window(self, *args):
        service = FakeCalendar({"id": "me", "primary": True})
        self.list(service, *args)
        asked, = service.asked("me")
        return asked["timeMin"], asked["timeMax"]

    def test_the_window_without_start_or_end(self):
        now, week = datetime.now(timezone.utc), timedelta(days=7)
        for name, args, since, until in (
                ("neither", (), now, now + week),
                ("only start", ("--start", "2020-01-01T00:00:00Z"), datetime(2020, 1, 1, tzinfo=timezone.utc), now + week),
                ("only end", ("--end", "2090-01-01T00:00:00Z"), now, datetime(2090, 1, 1, tzinfo=timezone.utc))):
            with self.subTest(name):
                for found, wanted in zip(self.window(*args), (since, until)):
                    self.assertLess(abs(datetime.fromisoformat(found) - wanted), timedelta(minutes=1))

    def test_a_time_without_offset_is_in_the_users_timezone(self):
        for name, day, after, wanted, hours in (
                ("winter", "2026-12-24", "2026-12-25", ("2026-12-24T00:00:00+01:00", "2026-12-25T00:00:00+01:00"), 24),
                ("summer", "2026-07-01", "2026-07-02", ("2026-07-01T00:00:00+02:00", "2026-07-02T00:00:00+02:00"), 24),
                ("clocks forward", "2026-03-29", "2026-03-30", ("2026-03-29T00:00:00+01:00", "2026-03-30T00:00:00+02:00"), 23),
                ("clocks back", "2026-10-25", "2026-10-26", ("2026-10-25T00:00:00+02:00", "2026-10-26T00:00:00+01:00"), 25)):
            for midnight in ("", "T00:00", "T00:00:00"):  # a bare date is its first instant
                with self.subTest(f"{name} {midnight}"):
                    found = self.window("--start", day + midnight, "--end", after + midnight)
                    self.assertEqual(found, wanted)
                    since, until = map(datetime.fromisoformat, found)
                    self.assertEqual(until - since, timedelta(hours=hours))

    def test_a_time_that_cannot_be_read(self):
        service = FakeCalendar({"id": "me", "primary": True})
        _, err, code = self.list(service, "--start", "tomorrow")
        self.assertIn("'tomorrow'", f"{err}{code}")
        self.assertNotEqual(code, 0)
        self.assertEqual(service.requests, [])

    def test_all_merges_the_calendars_the_user_sees(self):
        service = FakeCalendar(
            {"id": "family", "summary": "fam", "summaryOverride": "Famiglia", "selected": True, "events": [
                timed("cena", "2026-12-24T19:00:00+00:00", "2026-12-24T21:00:00+00:00")]},
            {"id": "holidays", "summary": "Festivi", "selected": True, "timeZone": "Europe/Rome", "events": [
                all_day("vigilia", "2026-12-24", "2026-12-25")]},
            {"id": "off", "summary": "Off", "events": [all_day("unticked", "2026-12-24", "2026-12-25")]},
            {"id": "gone", "summary": "Gone", "selected": True, "hidden": True, "events": [
                all_day("hidden", "2026-12-24", "2026-12-25")]},
            {"id": "me", "summary": "me", "primary": True, "selected": True, "events": [
                timed("notte", "2026-12-23T23:30:00+01:00", "2026-12-24T00:30:00+01:00"),
                timed("dentista", "2026-12-24T15:00:00+01:00", "2026-12-24T16:00:00+01:00"),
                timed("domani", "2026-12-25T00:00:00+01:00", "2026-12-25T01:00:00+01:00")]})
        events, err, code = self.list(service, "--calendar", "all", *self.DAY)
        self.assertEqual([(e["summary"], e["calendar"]) for e in events],
                         [("notte", "me"), ("vigilia", "Festivi"), ("dentista", "me"), ("cena", "Famiglia")])
        self.assertEqual((err, code), ("", 0))
        for asked in service.asked("me") + service.asked("family"):
            self.assertEqual(asked["timeZone"], "Europe/Rome")  # one clock for every answer

    def test_all_reads_every_page(self):
        events = [timed(f"e{i}", f"2026-12-24T{i:02}:00:00+01:00", f"2026-12-24T{i:02}:30:00+01:00") for i in range(24)]
        others = [{"id": f"c{i}", "summary": f"c{i}", "selected": True} for i in range(4)]
        calendars = (*others, {"id": "me", "summary": "me", "selected": True, "events": events})
        self.assertEqual(self.names(FakeCalendar(*calendars)), [f"e{i}" for i in range(24)])
        self.assertEqual(self.names(FakeCalendar(*calendars), *self.DAY, "--max", "3"), ["e0", "e1", "e2"])

    def test_all_puts_a_whole_day_before_what_starts_at_midnight(self):
        late = timed("mezzanotte", "2026-12-24T00:00:00+01:00", "2026-12-24T01:00:00+01:00")
        whole = all_day("vigilia", "2026-12-24", "2026-12-25")
        for first, second in ((late, whole), (whole, late)):  # whichever calendar is read first
            with self.subTest(first["id"]):
                self.assertEqual(self.names(FakeCalendar(
                    {"id": "me", "summary": "me", "primary": True, "selected": True, "events": [first]},
                    {"id": "family", "summary": "Famiglia", "selected": True, "timeZone": "Europe/Rome",
                     "events": [second]})), ["vigilia", "mezzanotte"])

    def test_all_expands_recurring_events(self):
        day = timed("corso", "2026-12-24T18:00:00+01:00", "2026-12-24T19:00:00+01:00")
        master = {**timed("corso", "2026-01-01T18:00:00+01:00", "2026-01-01T19:00:00+01:00"), "instances": [day]}
        self.assertEqual(self.names(FakeCalendar({"id": "me", "summary": "me", "selected": True, "events": [master]})),
                         ["corso"])

    def test_all_lists_a_shared_event_once(self):
        first = timed("pranzo", "2026-12-24T12:00:00+01:00", "2026-12-24T13:00:00+01:00")
        same = timed("pranzo", "2026-12-24T11:00:00+00:00", "2026-12-24T12:00:00+00:00")  # the same instant
        again = timed("pranzo", "2026-12-24T20:00:00+01:00", "2026-12-24T21:00:00+01:00")  # another time of a series
        service = FakeCalendar({"id": "family", "summary": "Famiglia", "selected": True, "events": [same, again]},
                               {"id": "me", "summary": "me", "primary": True, "selected": True, "events": [first]})
        events, _, _ = self.list(service, "--calendar", "all", *self.DAY)
        self.assertEqual([(e["start"][11:16], e["calendar"]) for e in events], [("12:00", "me"), ("20:00", "Famiglia")])

    def test_all_day_events_of_a_calendar_with_another_timezone(self):
        # For Google that calendar's 23 December still runs when the user's 24 begins.
        for zone in ("UTC", "America/Los_Angeles", "Asia/Tokyo"):
            with self.subTest(zone):
                service = FakeCalendar({"id": "x", "summary": "x", "selected": True, "timeZone": zone, "events": [
                    all_day("ieri", "2026-12-23", "2026-12-24"), all_day("oggi", "2026-12-24", "2026-12-25"),
                    all_day("ponte", "2026-12-22", "2026-12-27"), all_day("domani", "2026-12-25", "2026-12-26")]})
                self.assertEqual(self.names(service), ["ponte", "oggi"])

    def test_all_names_the_calendar_it_could_not_read(self):
        event = timed("a", "2026-12-24T09:00:00+01:00", "2026-12-24T10:00:00+01:00")
        # gws says why by itself, and what _run_gws raises then is an exit, not an exception.
        for through_gws, said in ((False, 'Could not read the calendar "Palestra": no answer\n'),
                                  (True, 'no answer\nCould not read the calendar "Palestra": 1\n')):
            with self.subTest(through_gws=through_gws):
                service = FakeCalendar({"id": "me", "summary": "me", "primary": True, "selected": True},
                                       {"id": "bad", "summary": "Palestra", "selected": True},
                                       {"id": "family", "summary": "Famiglia", "selected": True, "events": [event]},
                                       broken=("bad",))
                events, err, code = self.list(service, "--calendar", "all", *self.DAY, through_gws=through_gws)
                self.assertEqual((err, code), (said, 1))
                self.assertEqual([e["summary"] for e in events], ["a"])

    def test_all_with_nothing_in_it(self):
        self.assertEqual(self.names(FakeCalendar({"id": "me", "summary": "me", "selected": True})), [])

    def test_all_through_gws_gives_the_same(self):
        calendar = {"id": "me", "summary": "me", "selected": True, "events": [
            all_day(f"e{i}", "2026-12-24", "2026-12-25") for i in range(5)]}
        direct, by_gws = (self.list(FakeCalendar(calendar), "--calendar", "all", *self.DAY, through_gws=through_gws)
                          for through_gws in (False, True))
        self.assertEqual(by_gws, direct)
        self.assertEqual((len(direct[0]), *direct[1:]), (5, "", 0))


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


def documented(*paths):
    """Every command line the skill's texts show, as (script, arguments)."""
    for path in paths or sorted(SKILL.rglob("*.md")):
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


class Brief(unittest.TestCase):
    """The cron prompt goes to the model as it is, so its commands must work when copied."""

    PROMPT = (SKILL.parents[1] / "examples/morning-brief.md").read_text()

    def commands(self):
        """The arguments of each command in the prompt, as a real shell passes them on."""
        lines = [line for line in self.PROMPT.splitlines() if line.startswith("hermes-python ")]
        show = "hermes-python() { printf '%s\\0' \"$@\"; printf '\\n'; }\n"
        done = subprocess.run(["bash", "-c", show + "\n".join(lines)], env={"PATH": "/usr/bin:/bin", "HOME": "/h"},
                              capture_output=True, text=True, check=True)
        return [line.split("\0")[:-1] for line in done.stdout.splitlines()]

    def test_the_commands_reach_the_real_parser(self):
        api = load("google_api")
        called = []
        for name in ("calendar_list", "gmail_search", "gmail_get"):
            setattr(api, name, called.append)
        for script, *args in self.commands():
            self.assertEqual(script, "/h/.hermes/skills/productivity/google-workspace/scripts/google_api.py")
            run(api, *args)
        day, search, message = called
        self.assertEqual(day.calendar, "all")
        self.assertEqual(date.fromisoformat(day.end) - date.fromisoformat(day.start), timedelta(days=1))
        self.assertEqual((search.query, search.max), ("is:unread newer_than:3d -category:promotions", 100))
        self.assertEqual(message.message_id, "MESSAGE_ID")

    def test_the_skill_describes_the_same_reading(self):
        shown = [shlex.join(args) for script, args in documented(SKILL / "references/daily-brief.md")]
        asked = [shlex.join(shlex.split(line)[2:]) for line in self.PROMPT.splitlines() if line.startswith("hermes-python ")]
        self.assertEqual(shown, asked[:2])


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
