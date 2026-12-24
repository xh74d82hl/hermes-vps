#!/usr/bin/env python3
"""Google Workspace API CLI for Hermes Agent.

Uses the Google Workspace CLI (`gws`) when available, but preserves the
existing Hermes-facing JSON contract and falls back to the Python client
libraries if `gws` is not installed.

Usage:
  python google_api.py gmail search "is:unread" [--max 10]
  python google_api.py gmail get MESSAGE_ID
  python google_api.py gmail send --to user@example.com --subject "Hi" --body "Hello"
  python google_api.py gmail reply MESSAGE_ID --body "Thanks"
  python google_api.py calendar list [--start TIME] [--end TIME] [--calendar all]
  python google_api.py calendar create --summary "Meeting" --start DATETIME --end DATETIME
  python google_api.py drive search "budget report" [--max 10]
  python google_api.py contacts list [--max 20]
  python google_api.py sheets get SHEET_ID RANGE
  python google_api.py sheets update SHEET_ID RANGE --values '[[...]]'
  python google_api.py sheets append SHEET_ID RANGE --values '[[...]]'
  python google_api.py docs get DOC_ID
  python google_api.py tasks list [--all]
  python google_api.py tasks create --title "Call Anna" --due 2026-10-30
  python google_api.py tasks complete TASK_ID
"""

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone, UTC
from email.mime.text import MIMEText
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

# Ensure sibling modules (_hermes_home) are importable when run standalone.
_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _hermes_home import get_hermes_home
from _secure_storage import write_private_json

HERMES_HOME = get_hermes_home()
TOKEN_PATH = HERMES_HOME / "google_token.json"
CLIENT_SECRET_PATH = HERMES_HOME / "google_client_secret.json"

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/tasks",
    "https://www.googleapis.com/auth/documents",
    "https://www.googleapis.com/auth/drive.file",
]


def _normalize_authorized_user_payload(payload: dict) -> dict:
    normalized = dict(payload)
    if not normalized.get("type"):
        normalized["type"] = "authorized_user"
    return normalized


def _ensure_authenticated():
    if not TOKEN_PATH.exists():
        print("Not authenticated. Run the setup script first:", file=sys.stderr)
        print(f"  python {Path(__file__).parent / 'setup.py'}", file=sys.stderr)
        sys.exit(1)


def _stored_token_scopes() -> list[str]:
    try:
        data = json.loads(TOKEN_PATH.read_text(encoding="utf-8"))
    except Exception:
        return list(SCOPES)
    scopes = data.get("scopes")
    if isinstance(scopes, list) and scopes:
        return scopes
    return list(SCOPES)


def _gws_binary() -> str | None:
    override = os.getenv("HERMES_GWS_BIN")
    if override:
        return override
    return shutil.which("gws")


def _gws_env() -> dict[str, str]:
    env = os.environ.copy()
    env["GOOGLE_WORKSPACE_CLI_CREDENTIALS_FILE"] = str(TOKEN_PATH)
    return env


def _run_gws(parts: list[str], *, params: dict | None = None, body: dict | None = None):
    binary = _gws_binary()
    if not binary:
        raise RuntimeError("gws not installed")

    _ensure_authenticated()

    cmd = [binary, *parts]
    if params is not None:
        cmd.extend(["--params", json.dumps(params)])
    if body is not None:
        cmd.extend(["--json", json.dumps(body)])

    result = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True, encoding='utf-8', errors='replace',
        env=_gws_env(),
        check=False,
    )
    if result.returncode != 0:
        err = result.stderr.strip() or result.stdout.strip() or "Unknown gws error"
        print(err, file=sys.stderr)
        sys.exit(result.returncode or 1)

    stdout = result.stdout.strip()
    if not stdout:
        return {}

    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        print("ERROR: Unexpected non-JSON output from gws:", file=sys.stderr)
        print(stdout, file=sys.stderr)
        sys.exit(1)


def _headers_dict(msg: dict) -> dict[str, str]:
    return {
        h["name"].lower(): h["value"]
        for h in msg.get("payload", {}).get("headers", [])
        if h.get("name")
    }


class _HTMLText(HTMLParser):
    """Collects the readable text of an HTML mail."""

    HIDDEN = {"script", "style", "title"}
    LINES = {"address", "article", "div", "dd", "dt", "footer", "form", "header", "li", "main", "section", "tr"}
    PARAGRAPHS = {"blockquote", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "ol", "p", "pre", "table", "ul"}

    def __init__(self):
        super().__init__()
        self.out, self.hidden = [], ""
        self.href, self.anchor, self.links = "", 0, set()

    def _break(self, tag):
        if tag in self.LINES or tag in self.PARAGRAPHS:
            if self.out and not self.out[-1].endswith("\n"):
                self.out.append("\n")
            if tag in self.PARAGRAPHS:
                self.out.append("\n")

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.hidden = tag
        self._break(tag)
        if tag == "br":
            self.out.append("\n")
        elif tag == "li":
            self.out.append("- ")
        elif tag in ("td", "th"):
            self.out.append(" ")
        elif tag == "a":
            self.href, self.anchor = dict(attrs).get("href") or "", len(self.out)

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = ""
        if tag == "a":
            text = "".join(self.out[self.anchor:]).strip()
            # Once per address: a newsletter links picture, title and button to the same page.
            if text and self.href.startswith("http") and self.href != text and self.href not in self.links:
                self.out.append(f" ({self.href})")
                self.links.add(self.href)
            self.href = ""
        self._break(tag)

    def handle_data(self, data):
        # Line breaks of the source mean nothing. The invisible characters pad the preview text.
        text = re.sub(r"\s+", " ", re.sub("[\u00ad\u034f\u200b-\u200f\u2060\ufeff]", "", data))
        if self.hidden or not text or (text == " " and (not self.out or self.out[-1].endswith("\n"))):
            return
        self.out.append(text)


def _html_to_text(markup: str) -> str:
    parser = _HTMLText()
    # Outlook's "<![if ...]>" makes older Pythons raise; as "<!if ...]>" it is only a comment.
    parser.feed(markup.replace("<![", "<!"))
    parser.close()
    lines = [" ".join(line.split()) for line in "".join(parser.out).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _part_text(part: dict) -> str:
    """Readable text of one MIME part and everything inside it, attachments left out."""
    if part.get("filename"):
        return ""
    kind = part.get("mimeType") or "text/plain"
    if part.get("parts"):
        found = [(p.get("mimeType"), text) for p in part["parts"] if (text := _part_text(p)).strip()]
        if kind == "multipart/alternative":  # the same message in several forms, the richest last
            plain = [text for k, text in found if k == "text/plain"]
            return (plain or [text for _, text in found[-1:]] or [""])[0]
        return "\n\n".join(text for _, text in found)
    if kind not in ("text/plain", "text/html"):
        return ""
    data = (part.get("body") or {}).get("data") or ""
    text = base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
    return _html_to_text(text) if kind == "text/html" else text


def _extract_message_body(msg: dict) -> str:
    return _part_text(msg.get("payload", {}))


def _extract_body_text(body: dict) -> str:
    text_parts = []
    for element in body.get("content", []):
        paragraph = element.get("paragraph", {})
        for pe in paragraph.get("elements", []):
            text_run = pe.get("textRun", {})
            if text_run.get("content"):
                text_parts.append(text_run["content"])
    return "".join(text_parts)


def _extract_doc_text(doc: dict) -> str:
    return _extract_body_text(doc.get("body", {}))


def _flatten_doc_tabs(doc: dict) -> list[dict]:
    """Flatten Google's recursive ``tabs``/``childTabs`` tree (preorder).

    A tabbed Doc keeps each tab's content in its own body with an independent
    index space; the legacy top-level ``body`` only carries the first tab, so
    reads and writes that ignore ``tabs`` silently drop or mistarget content.
    Returns [] for the legacy single-body response shape (no ``tabs`` field).
    """
    flat: list[dict] = []

    def visit(tabs, level):
        for tab in tabs or []:
            props = tab.get("tabProperties") or {}
            doc_tab = tab.get("documentTab") or {}
            flat.append({
                "tabId": props.get("tabId", ""),
                "title": props.get("title", ""),
                "level": level,
                "body": doc_tab.get("body") or {},
            })
            visit(tab.get("childTabs"), level + 1)

    visit(doc.get("tabs"), 0)
    return flat


def _resolve_write_tab(doc: dict, tab_arg: str | None) -> tuple[str | None, dict]:
    """Pick exactly one tab body for a write; never merge index spaces.

    Legacy docs (no ``tabs``) return (None, body) — the write carries no tabId.
    A multi-tab doc requires an explicit --tab; an unknown ID errors instead of
    quietly falling back to the first tab.
    """
    tabs = _flatten_doc_tabs(doc)
    if not tabs:
        return None, doc.get("body", {})
    if tab_arg:
        for tab in tabs:
            if tab["tabId"] == tab_arg:
                return tab["tabId"], tab["body"]
        print(
            json.dumps({
                "error": f"unknown tab ID {tab_arg!r}",
                "tabs": [{"tabId": t["tabId"], "title": t["title"]} for t in tabs],
            }, indent=2, ensure_ascii=False),
            file=sys.stderr,
        )
        sys.exit(1)
    if len(tabs) == 1:
        return tabs[0]["tabId"], tabs[0]["body"]
    print(
        json.dumps({
            "error": f"document has {len(tabs)} tabs; pass --tab <tabId> to pick one",
            "tabs": [{"tabId": t["tabId"], "title": t["title"]} for t in tabs],
        }, indent=2, ensure_ascii=False),
        file=sys.stderr,
    )
    sys.exit(1)


def get_credentials():
    """Load and refresh credentials from token file."""
    _ensure_authenticated()

    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request

    creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), _stored_token_scopes())
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        write_private_json(
            TOKEN_PATH,
            _normalize_authorized_user_payload(json.loads(creds.to_json())),
        )
    if not creds.valid:
        print("Token is invalid. Re-run setup.", file=sys.stderr)
        sys.exit(1)
    return creds


def build_service(api, version):
    from googleapiclient.discovery import build

    return build(api, version, credentials=get_credentials())


# =========================================================================
# Gmail
# =========================================================================


def gmail_search(args: argparse.Namespace) -> None:
    if _gws_binary():
        results = _run_gws(
            ["gmail", "users", "messages", "list"],
            params={"userId": "me", "q": args.query, "maxResults": args.max},
        )
        messages = results.get("messages", [])
        output = []
        for msg_meta in messages:
            msg = _run_gws(
                ["gmail", "users", "messages", "get"],
                params={
                    "userId": "me",
                    "id": msg_meta["id"],
                    "format": "metadata",
                    "metadataHeaders": ["From", "To", "Subject", "Date"],
                },
            )
            headers = _headers_dict(msg)
            output.append(
                {
                    "id": msg["id"],
                    "threadId": msg["threadId"],
                    "from": headers.get("from", ""),
                    "to": headers.get("to", ""),
                    "subject": headers.get("subject", ""),
                    "date": headers.get("date", ""),
                    "snippet": msg.get("snippet", ""),
                    "labels": msg.get("labelIds", []),
                }
            )
        print(json.dumps(output, indent=2, ensure_ascii=False))
        return

    service = build_service("gmail", "v1")
    results = service.users().messages().list(
        userId="me", q=args.query, maxResults=args.max
    ).execute()
    messages = results.get("messages", [])

    output = []
    for msg_meta in messages:
        msg = service.users().messages().get(
            userId="me", id=msg_meta["id"], format="metadata",
            metadataHeaders=["From", "To", "Subject", "Date"],
        ).execute()
        headers = _headers_dict(msg)
        output.append({
            "id": msg["id"],
            "threadId": msg["threadId"],
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "subject": headers.get("subject", ""),
            "date": headers.get("date", ""),
            "snippet": msg.get("snippet", ""),
            "labels": msg.get("labelIds", []),
        })
    print(json.dumps(output, indent=2, ensure_ascii=False))



def gmail_get(args):
    if _gws_binary():
        msg = _run_gws(
            ["gmail", "users", "messages", "get"],
            params={"userId": "me", "id": args.message_id, "format": "full"},
        )
        headers = _headers_dict(msg)
        result = {
            "id": msg["id"],
            "threadId": msg["threadId"],
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "subject": headers.get("subject", ""),
            "date": headers.get("date", ""),
            "labels": msg.get("labelIds", []),
            "body": _extract_message_body(msg),
        }
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    service = build_service("gmail", "v1")
    msg = service.users().messages().get(
        userId="me", id=args.message_id, format="full"
    ).execute()

    headers = _headers_dict(msg)
    result = {
        "id": msg["id"],
        "threadId": msg["threadId"],
        "from": headers.get("from", ""),
        "to": headers.get("to", ""),
        "subject": headers.get("subject", ""),
        "date": headers.get("date", ""),
        "labels": msg.get("labelIds", []),
        "body": _extract_message_body(msg),
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))



def gmail_send(args):
    if _gws_binary():
        message = MIMEText(args.body, "html" if args.html else "plain")
        message["To"] = args.to
        message["Subject"] = args.subject
        if args.cc:
            message["Cc"] = args.cc
        if args.from_header:
            message["From"] = args.from_header

        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        body = {"raw": raw}
        if args.thread_id:
            body["threadId"] = args.thread_id

        result = _run_gws(
            ["gmail", "users", "messages", "send"],
            params={"userId": "me"},
            body=body,
        )
        print(json.dumps({"status": "sent", "id": result["id"], "threadId": result.get("threadId", "")}, indent=2))
        return

    service = build_service("gmail", "v1")
    message = MIMEText(args.body, "html" if args.html else "plain")
    message["To"] = args.to
    message["Subject"] = args.subject
    if args.cc:
        message["Cc"] = args.cc
    if args.from_header:
        message["From"] = args.from_header

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    body = {"raw": raw}

    if args.thread_id:
        body["threadId"] = args.thread_id

    result = service.users().messages().send(userId="me", body=body).execute()
    print(json.dumps({"status": "sent", "id": result["id"], "threadId": result.get("threadId", "")}, indent=2))



def gmail_reply(args):
    if _gws_binary():
        original = _run_gws(
            ["gmail", "users", "messages", "get"],
            params={
                "userId": "me",
                "id": args.message_id,
                "format": "metadata",
                "metadataHeaders": ["From", "Subject", "Message-ID"],
            },
        )
        headers = _headers_dict(original)

        subject = headers.get("subject", "")
        if not subject.startswith("Re:"):
            subject = f"Re: {subject}"

        message = MIMEText(args.body)
        message["To"] = headers.get("from", "")
        message["Subject"] = subject
        if args.from_header:
            message["From"] = args.from_header
        if headers.get("message-id"):
            message["In-Reply-To"] = headers["message-id"]
            message["References"] = headers["message-id"]

        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        result = _run_gws(
            ["gmail", "users", "messages", "send"],
            params={"userId": "me"},
            body={"raw": raw, "threadId": original["threadId"]},
        )
        print(json.dumps({"status": "sent", "id": result["id"], "threadId": result.get("threadId", "")}, indent=2))
        return

    service = build_service("gmail", "v1")
    original = service.users().messages().get(
        userId="me", id=args.message_id, format="metadata",
        metadataHeaders=["From", "Subject", "Message-ID"],
    ).execute()
    headers = _headers_dict(original)

    subject = headers.get("subject", "")
    if not subject.startswith("Re:"):
        subject = f"Re: {subject}"

    message = MIMEText(args.body)
    message["To"] = headers.get("from", "")
    message["Subject"] = subject
    if args.from_header:
        message["From"] = args.from_header
    if headers.get("message-id"):
        message["In-Reply-To"] = headers["message-id"]
        message["References"] = headers["message-id"]

    raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
    body = {"raw": raw, "threadId": original["threadId"]}

    result = service.users().messages().send(userId="me", body=body).execute()
    print(json.dumps({"status": "sent", "id": result["id"], "threadId": result.get("threadId", "")}, indent=2))



def gmail_labels(args):
    if _gws_binary():
        results = _run_gws(["gmail", "users", "labels", "list"], params={"userId": "me"})
        labels = [{"id": l["id"], "name": l["name"], "type": l.get("type", "")} for l in results.get("labels", [])]
        print(json.dumps(labels, indent=2))
        return

    service = build_service("gmail", "v1")
    results = service.users().labels().list(userId="me").execute()
    labels = [{"id": l["id"], "name": l["name"], "type": l.get("type", "")} for l in results.get("labels", [])]
    print(json.dumps(labels, indent=2))



def gmail_modify(args):
    body = {}
    if args.add_labels:
        body["addLabelIds"] = args.add_labels.split(",")
    if args.remove_labels:
        body["removeLabelIds"] = args.remove_labels.split(",")

    if _gws_binary():
        result = _run_gws(
            ["gmail", "users", "messages", "modify"],
            params={"userId": "me", "id": args.message_id},
            body=body,
        )
        print(json.dumps({"id": result["id"], "labels": result.get("labelIds", [])}, indent=2))
        return

    service = build_service("gmail", "v1")
    result = service.users().messages().modify(userId="me", id=args.message_id, body=body).execute()
    print(json.dumps({"id": result["id"], "labels": result.get("labelIds", [])}, indent=2))


# =========================================================================
# Calendar
# =========================================================================


def _calendar_client():
    """call(resource, method, **params) on the Calendar API, through gws when it is installed."""
    if _gws_binary():
        return lambda resource, method, **params: _run_gws(["calendar", resource, method], params=params)
    service = build_service("calendar", "v3")
    return lambda resource, method, **params: getattr(getattr(service, resource)(), method)(**params).execute()


def _calendar_pages(call, resource: str, **params) -> list[dict]:
    items = []
    while True:
        page = call(resource, "list", **params)
        items += page.get("items", [])
        if not page.get("nextPageToken"):
            return items
        params["pageToken"] = page["nextPageToken"]


def _iso_time(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        sys.exit(f"Cannot read the time {value!r}: use 2026-03-01, 2026-03-01T10:00 or 2026-03-01T10:00:00+01:00")


def _event_row(e: dict, **more) -> dict:
    start, end = e.get("start", {}), e.get("end", {})
    return {
        "id": e["id"],
        "summary": e.get("summary", "(no title)"),
        "start": start.get("dateTime", start.get("date", "")),
        "end": end.get("dateTime", end.get("date", "")),
        "location": e.get("location", ""),
        "description": e.get("description", ""),
        "status": e.get("status", ""),
        "htmlLink": e.get("htmlLink", ""),
        **more,
    }


def _every_calendar(call, zone: ZoneInfo, since: datetime, until: datetime) -> tuple[list[dict], bool]:
    """Events of all the calendars the user sees, by start and each once; False if one was not readable."""
    found, complete = {}, True
    shown = [c for c in _calendar_pages(call, "calendarList") if c.get("selected") and not c.get("hidden")]
    # The primary first: of an event that is in two calendars, its copy is the one that stays.
    for cal in sorted(shown, key=lambda c: not c.get("primary")):
        name = cal.get("summaryOverride") or cal.get("summary") or cal["id"]
        try:
            events = _calendar_pages(
                call, "events", calendarId=cal["id"], timeMin=since.isoformat(), timeMax=until.isoformat(),
                singleEvents=True, orderBy="startTime", timeZone=zone.key,
            )
        except (Exception, SystemExit) as exc:  # _run_gws exits
            print(f'Could not read the calendar "{name}": {getattr(exc, "reason", "") or exc}', file=sys.stderr)
            complete = False
            continue
        for e in events:
            row = _event_row(e, calendar=name)
            all_day = "date" in e.get("start", {})
            start, end = (datetime.fromisoformat(row[k]) for k in ("start", "end"))
            if all_day:
                # Google counts these days in the calendar's timezone, so yesterday's can slip in.
                start, end = start.replace(tzinfo=zone), end.replace(tzinfo=zone)
                if end <= since or start >= until:
                    continue
            found.setdefault((e.get("iCalUID") or e["id"], start.timestamp(), all_day), row)
    return [found[key] for key in sorted(found, key=lambda k: (k[1], not k[2]))], complete


def calendar_list(args):
    now = datetime.now(UTC)
    since = _iso_time(args.start) if args.start else now
    until = _iso_time(args.end) if args.end else now + timedelta(days=7)
    call = _calendar_client()
    every = args.calendar == "all"
    if every or not (since.tzinfo and until.tzinfo):
        zone = ZoneInfo(call("settings", "get", setting="timezone")["value"])
        # Each end gets its own offset, so a day is right when the clocks change too.
        since, until = (t if t.tzinfo else t.replace(tzinfo=zone) for t in (since, until))
    if every:
        events, complete = _every_calendar(call, zone, since, until)
        print(json.dumps(events[:args.max], indent=2, ensure_ascii=False))
        if not complete:
            sys.exit(1)
        return

    results = call(
        "events", "list", calendarId=args.calendar, timeMin=since.isoformat(), timeMax=until.isoformat(),
        maxResults=args.max or 25, singleEvents=True, orderBy="startTime",
    )
    print(json.dumps([_event_row(e) for e in results.get("items", [])], indent=2, ensure_ascii=False))


def calendar_create(args):
    event = {
        "summary": args.summary,
        "start": {"dateTime": args.start},
        "end": {"dateTime": args.end},
    }
    if args.location:
        event["location"] = args.location
    if args.description:
        event["description"] = args.description
    if args.attendees:
        event["attendees"] = [{"email": e.strip()} for e in args.attendees.split(",") if e.strip()]

    if _gws_binary():
        result = _run_gws(
            ["calendar", "events", "insert"],
            params={"calendarId": args.calendar},
            body=event,
        )
        print(json.dumps({
            "status": "created",
            "id": result["id"],
            "summary": result.get("summary", ""),
            "htmlLink": result.get("htmlLink", ""),
        }, indent=2))
        return

    service = build_service("calendar", "v3")
    result = service.events().insert(calendarId=args.calendar, body=event).execute()
    print(json.dumps({
        "status": "created",
        "id": result["id"],
        "summary": result.get("summary", ""),
        "htmlLink": result.get("htmlLink", ""),
    }, indent=2))



def calendar_delete(args):
    if _gws_binary():
        _run_gws(["calendar", "events", "delete"], params={"calendarId": args.calendar, "eventId": args.event_id})
        print(json.dumps({"status": "deleted", "eventId": args.event_id}))
        return

    service = build_service("calendar", "v3")
    service.events().delete(calendarId=args.calendar, eventId=args.event_id).execute()
    print(json.dumps({"status": "deleted", "eventId": args.event_id}))


# =========================================================================
# Drive
# =========================================================================


def drive_search(args):
    query = args.query if args.raw_query else f"fullText contains '{args.query}'"
    if _gws_binary():
        results = _run_gws(
            ["drive", "files", "list"],
            params={
                "q": query,
                "pageSize": args.max,
                "fields": "files(id, name, mimeType, modifiedTime, webViewLink)",
            },
        )
        print(json.dumps(results.get("files", []), indent=2, ensure_ascii=False))
        return

    service = build_service("drive", "v3")
    results = service.files().list(
        q=query, pageSize=args.max, fields="files(id, name, mimeType, modifiedTime, webViewLink)",
    ).execute()
    files = results.get("files", [])
    print(json.dumps(files, indent=2, ensure_ascii=False))


def drive_get(args):
    """Get metadata for a single Drive file by ID."""
    fields = "id, name, mimeType, modifiedTime, size, webViewLink, parents, owners(emailAddress)"
    if _gws_binary():
        result = _run_gws(
            ["drive", "files", "get"],
            params={"fileId": args.file_id, "fields": fields},
        )
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    service = build_service("drive", "v3")
    result = service.files().get(fileId=args.file_id, fields=fields).execute()
    print(json.dumps(result, indent=2, ensure_ascii=False))


def drive_upload(args):
    """Upload a local file to Drive. Falls through to Python client even when gws
    is installed, because gws doesn't do multipart uploads."""
    import mimetypes
    from googleapiclient.http import MediaFileUpload

    local_path = Path(args.path).expanduser()
    if not local_path.exists():
        print(f"ERROR: file not found: {local_path}", file=sys.stderr)
        sys.exit(1)

    mime = args.mime_type or mimetypes.guess_type(str(local_path))[0] or "application/octet-stream"
    metadata = {"name": args.name or local_path.name}
    if args.parent:
        metadata["parents"] = [args.parent]

    service = build_service("drive", "v3")
    media = MediaFileUpload(str(local_path), mimetype=mime, resumable=True)
    result = service.files().create(
        body=metadata,
        media_body=media,
        fields="id, name, mimeType, webViewLink",
    ).execute()
    print(json.dumps({
        "status": "uploaded",
        "id": result["id"],
        "name": result.get("name", ""),
        "mimeType": result.get("mimeType", ""),
        "webViewLink": result.get("webViewLink", ""),
    }, indent=2, ensure_ascii=False))


def drive_download(args):
    """Download a Drive file to a local path. Google-native files (Docs/Sheets/Slides)
    must be exported; binary files are downloaded as-is."""
    import io
    from googleapiclient.http import MediaIoBaseDownload

    service = build_service("drive", "v3")

    # Look up the file to decide download vs export.
    meta = service.files().get(fileId=args.file_id, fields="id, name, mimeType").execute()
    mime = meta.get("mimeType", "")
    name = meta.get("name", args.file_id)

    # Map Google-native MIME types to a sensible export default.
    native_export_map = {
        "application/vnd.google-apps.document": ("application/pdf", ".pdf"),
        "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
        "application/vnd.google-apps.presentation": ("application/pdf", ".pdf"),
        "application/vnd.google-apps.drawing": ("image/png", ".png"),
    }

    out_path = Path(args.output).expanduser() if args.output else Path.cwd() / name

    if mime in native_export_map:
        export_mime = args.export_mime or native_export_map[mime][0]
        default_ext = native_export_map[mime][1]
        if not args.output and not out_path.suffix:
            out_path = out_path.with_suffix(default_ext)
        request = service.files().export_media(fileId=args.file_id, mimeType=export_mime)
    else:
        request = service.files().get_media(fileId=args.file_id)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fh = io.FileIO(str(out_path), "wb")
    downloader = MediaIoBaseDownload(fh, request)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    fh.close()

    print(json.dumps({
        "status": "downloaded",
        "id": args.file_id,
        "name": name,
        "path": str(out_path),
        "mimeType": mime,
    }, indent=2, ensure_ascii=False))


def drive_create_folder(args):
    body = {
        "name": args.name,
        "mimeType": "application/vnd.google-apps.folder",
    }
    if args.parent:
        body["parents"] = [args.parent]

    if _gws_binary():
        result = _run_gws(
            ["drive", "files", "create"],
            params={"fields": "id, name, webViewLink"},
            body=body,
        )
        print(json.dumps({
            "status": "created",
            "id": result["id"],
            "name": result.get("name", ""),
            "webViewLink": result.get("webViewLink", ""),
        }, indent=2, ensure_ascii=False))
        return

    service = build_service("drive", "v3")
    result = service.files().create(body=body, fields="id, name, webViewLink").execute()
    print(json.dumps({
        "status": "created",
        "id": result["id"],
        "name": result.get("name", ""),
        "webViewLink": result.get("webViewLink", ""),
    }, indent=2, ensure_ascii=False))


def drive_share(args):
    permission = {
        "type": args.type,
        "role": args.role,
    }
    if args.type in {"user", "group"}:
        if not args.email:
            print("ERROR: --email is required for type=user or type=group", file=sys.stderr)
            sys.exit(1)
        permission["emailAddress"] = args.email
    elif args.type == "domain":
        if not args.domain:
            print("ERROR: --domain is required for type=domain", file=sys.stderr)
            sys.exit(1)
        permission["domain"] = args.domain

    if _gws_binary():
        result = _run_gws(
            ["drive", "permissions", "create"],
            params={
                "fileId": args.file_id,
                "sendNotificationEmail": args.notify,
            },
            body=permission,
        )
        print(json.dumps({
            "status": "shared",
            "permissionId": result.get("id", ""),
            "fileId": args.file_id,
            "role": permission["role"],
            "type": permission["type"],
        }, indent=2, ensure_ascii=False))
        return

    service = build_service("drive", "v3")
    result = service.permissions().create(
        fileId=args.file_id,
        body=permission,
        sendNotificationEmail=args.notify,
        fields="id",
    ).execute()
    print(json.dumps({
        "status": "shared",
        "permissionId": result.get("id", ""),
        "fileId": args.file_id,
        "role": permission["role"],
        "type": permission["type"],
    }, indent=2, ensure_ascii=False))


def drive_delete(args):
    """Trash or permanently delete a Drive file. Defaults to trash (reversible)."""
    if args.permanent:
        if _gws_binary():
            _run_gws(["drive", "files", "delete"], params={"fileId": args.file_id})
            print(json.dumps({"status": "deleted", "fileId": args.file_id, "permanent": True}))
            return
        service = build_service("drive", "v3")
        service.files().delete(fileId=args.file_id).execute()
        print(json.dumps({"status": "deleted", "fileId": args.file_id, "permanent": True}))
        return

    # Trash (reversible). Use files.update with trashed=True.
    body = {"trashed": True}
    if _gws_binary():
        _run_gws(
            ["drive", "files", "update"],
            params={"fileId": args.file_id},
            body=body,
        )
        print(json.dumps({"status": "trashed", "fileId": args.file_id, "permanent": False}))
        return

    service = build_service("drive", "v3")
    service.files().update(fileId=args.file_id, body=body).execute()
    print(json.dumps({"status": "trashed", "fileId": args.file_id, "permanent": False}))


# =========================================================================
# Contacts
# =========================================================================


def contacts_list(args):
    if _gws_binary():
        results = _run_gws(
            ["people", "people", "connections", "list"],
            params={
                "resourceName": "people/me",
                "pageSize": args.max,
                "personFields": "names,emailAddresses,phoneNumbers",
            },
        )
        contacts = []
        for person in results.get("connections", []):
            names = person.get("names", [{}])
            emails = person.get("emailAddresses", [])
            phones = person.get("phoneNumbers", [])
            contacts.append({
                "name": names[0].get("displayName", "") if names else "",
                "emails": [e.get("value", "") for e in emails],
                "phones": [p.get("value", "") for p in phones],
            })
        print(json.dumps(contacts, indent=2, ensure_ascii=False))
        return

    service = build_service("people", "v1")
    results = service.people().connections().list(
        resourceName="people/me",
        pageSize=args.max,
        personFields="names,emailAddresses,phoneNumbers",
    ).execute()
    contacts = []
    for person in results.get("connections", []):
        names = person.get("names", [{}])
        emails = person.get("emailAddresses", [])
        phones = person.get("phoneNumbers", [])
        contacts.append({
            "name": names[0].get("displayName", "") if names else "",
            "emails": [e.get("value", "") for e in emails],
            "phones": [p.get("value", "") for p in phones],
        })
    print(json.dumps(contacts, indent=2, ensure_ascii=False))


# =========================================================================
# Sheets
# =========================================================================


def sheets_get(args):
    if _gws_binary():
        result = _run_gws(
            ["sheets", "spreadsheets", "values", "get"],
            params={"spreadsheetId": args.sheet_id, "range": args.range},
        )
        print(json.dumps(result.get("values", []), indent=2, ensure_ascii=False))
        return

    service = build_service("sheets", "v4")
    result = service.spreadsheets().values().get(
        spreadsheetId=args.sheet_id, range=args.range,
    ).execute()
    print(json.dumps(result.get("values", []), indent=2, ensure_ascii=False))



def sheets_update(args):
    values = json.loads(args.values)
    body = {"values": values}

    if _gws_binary():
        result = _run_gws(
            ["sheets", "spreadsheets", "values", "update"],
            params={
                "spreadsheetId": args.sheet_id,
                "range": args.range,
                "valueInputOption": "USER_ENTERED",
            },
            body=body,
        )
        print(json.dumps({"updatedCells": result.get("updatedCells", 0), "updatedRange": result.get("updatedRange", "")}, indent=2))
        return

    service = build_service("sheets", "v4")
    result = service.spreadsheets().values().update(
        spreadsheetId=args.sheet_id, range=args.range,
        valueInputOption="USER_ENTERED", body=body,
    ).execute()
    print(json.dumps({"updatedCells": result.get("updatedCells", 0), "updatedRange": result.get("updatedRange", "")}, indent=2))



def sheets_append(args):
    values = json.loads(args.values)
    body = {"values": values}

    if _gws_binary():
        result = _run_gws(
            ["sheets", "spreadsheets", "values", "append"],
            params={
                "spreadsheetId": args.sheet_id,
                "range": args.range,
                "valueInputOption": "USER_ENTERED",
                "insertDataOption": "INSERT_ROWS",
            },
            body=body,
        )
        print(json.dumps({"updatedCells": result.get("updates", {}).get("updatedCells", 0)}, indent=2))
        return

    service = build_service("sheets", "v4")
    result = service.spreadsheets().values().append(
        spreadsheetId=args.sheet_id, range=args.range,
        valueInputOption="USER_ENTERED", insertDataOption="INSERT_ROWS", body=body,
    ).execute()
    print(json.dumps({"updatedCells": result.get("updates", {}).get("updatedCells", 0)}, indent=2))


def sheets_create(args):
    """Create a new spreadsheet. Returns the new spreadsheet ID and URL."""
    body = {"properties": {"title": args.title}}
    if args.sheet_name:
        body["sheets"] = [{"properties": {"title": args.sheet_name}}]

    if _gws_binary():
        result = _run_gws(["sheets", "spreadsheets", "create"], body=body)
        print(json.dumps({
            "status": "created",
            "spreadsheetId": result.get("spreadsheetId", ""),
            "title": result.get("properties", {}).get("title", ""),
            "spreadsheetUrl": result.get("spreadsheetUrl", ""),
        }, indent=2, ensure_ascii=False))
        return

    service = build_service("sheets", "v4")
    result = service.spreadsheets().create(
        body=body, fields="spreadsheetId,properties,spreadsheetUrl",
    ).execute()
    print(json.dumps({
        "status": "created",
        "spreadsheetId": result.get("spreadsheetId", ""),
        "title": result.get("properties", {}).get("title", ""),
        "spreadsheetUrl": result.get("spreadsheetUrl", ""),
    }, indent=2, ensure_ascii=False))


# =========================================================================
# Docs
# =========================================================================


def docs_get(args):
    tab_arg = getattr(args, "tab", None)
    params = {"documentId": args.doc_id, "includeTabsContent": True}
    if _gws_binary():
        doc = _run_gws(["docs", "documents", "get"], params=params)
    else:
        service = build_service("docs", "v1")
        doc = service.documents().get(
            documentId=args.doc_id, includeTabsContent=True,
        ).execute()

    result = {
        "title": doc.get("title", ""),
        "documentId": doc.get("documentId", ""),
    }
    tabs = _flatten_doc_tabs(doc)
    if not tabs:
        # Legacy single-body response shape.
        result["body"] = _extract_doc_text(doc)
    elif tab_arg:
        _, body = _resolve_write_tab(doc, tab_arg)
        result["tab"] = tab_arg
        result["body"] = _extract_body_text(body)
    else:
        result["tabs"] = [
            {
                "tabId": t["tabId"],
                "title": t["title"],
                "level": t["level"],
                "body": _extract_body_text(t["body"]),
            }
            for t in tabs
        ]
        # Keep "body" populated for single-tab docs so existing callers work.
        if len(tabs) == 1:
            result["body"] = result["tabs"][0]["body"]
    print(json.dumps(result, indent=2, ensure_ascii=False))


def docs_create(args):
    """Create a new Doc. Optionally seed it with initial body text."""
    body = {"title": args.title}

    if _gws_binary():
        doc = _run_gws(["docs", "documents", "create"], body=body)
    else:
        service = build_service("docs", "v1")
        doc = service.documents().create(body=body).execute()

    doc_id = doc.get("documentId", "")

    if args.body and doc_id:
        _docs_insert_text(doc_id, args.body, index=1)

    print(json.dumps({
        "status": "created",
        "documentId": doc_id,
        "title": doc.get("title", ""),
        "url": f"https://docs.google.com/document/d/{doc_id}/edit" if doc_id else "",
    }, indent=2, ensure_ascii=False))


def docs_append(args):
    """Append text to the end of an existing Doc (one tab of it, if tabbed)."""
    if _gws_binary():
        doc = _run_gws(
            ["docs", "documents", "get"],
            params={"documentId": args.doc_id, "includeTabsContent": True},
        )
    else:
        service = build_service("docs", "v1")
        doc = service.documents().get(
            documentId=args.doc_id, includeTabsContent=True,
        ).execute()

    tab_id, body = _resolve_write_tab(doc, getattr(args, "tab", None))

    # The end-of-body index is one less than the segment endIndex of the body
    # (trailing newline is always at length-1). Docs indexes are 1-based; use
    # endIndex - 1 to insert before the final newline. Each tab has its own
    # index space, so the write location must carry the tab ID.
    content = body.get("content", [])
    end_index = 1
    for element in content:
        ei = element.get("endIndex")
        if isinstance(ei, int) and ei > end_index:
            end_index = ei
    insert_index = max(end_index - 1, 1)

    text = args.text if args.text.endswith("\n") else args.text + "\n"
    _docs_insert_text(args.doc_id, text, index=insert_index, tab_id=tab_id)

    result = {
        "status": "appended",
        "documentId": args.doc_id,
        "inserted_at": insert_index,
        "characters": len(text),
    }
    if tab_id:
        result["tab"] = tab_id
    print(json.dumps(result, indent=2, ensure_ascii=False))


def _docs_insert_text(doc_id: str, text: str, index: int, tab_id: str | None = None) -> None:
    """Send a batchUpdate with a single insertText request."""
    location: dict = {"index": index}
    if tab_id:
        location["tabId"] = tab_id
    requests = [{
        "insertText": {
            "location": location,
            "text": text,
        }
    }]
    if _gws_binary():
        _run_gws(
            ["docs", "documents", "batchUpdate"],
            params={"documentId": doc_id},
            body={"requests": requests},
        )
        return

    service = build_service("docs", "v1")
    service.documents().batchUpdate(documentId=doc_id, body={"requests": requests}).execute()


# =========================================================================
# CLI parser
# =========================================================================


# =========================================================================
# Tasks (Google Tasks = the reminders that show up in the Calendar side panel)
# =========================================================================


def _tasks_service():
    return build_service("tasks", "v1")


def _rfc3339_due(value: str) -> str:
    """Tasks wants RFC3339 UTC; accept a plain YYYY-MM-DD and normalise to midnight."""
    d = (value or "").strip()
    if not d:
        return ""
    if len(d) == 10 and d[4] == "-" and d[7] == "-":
        return d + "T00:00:00Z"
    return d


def tasks_lists(args):
    service = _tasks_service()
    res = service.tasklists().list(maxResults=100).execute()
    print(json.dumps(
        [{"id": t.get("id", ""), "title": t.get("title", "")} for t in res.get("items", [])],
        indent=2, ensure_ascii=False,
    ))


def tasks_list(args):
    service = _tasks_service()
    out, token = [], None
    while True:
        res = service.tasks().list(
            tasklist=args.list_id, maxResults=100, pageToken=token,
            # Real booleans: the client library turns the text "false" into true.
            showCompleted=args.all, showHidden=args.all,
        ).execute()
        for t in res.get("items", []):
            if not args.all and t.get("status") == "completed":
                continue
            out.append({
                "id": t.get("id", ""),
                "title": t.get("title", ""),
                "notes": t.get("notes", ""),
                "due": (t.get("due") or "")[:10],
                "status": t.get("status", ""),
            })
        token = res.get("nextPageToken")
        if not token or (args.max and len(out) >= args.max):
            break
    print(json.dumps(out[:args.max or None], indent=2, ensure_ascii=False))


def tasks_create(args):
    body = {"title": args.title}
    if args.notes:
        body["notes"] = args.notes
    due = _rfc3339_due(args.due)
    if due:
        body["due"] = due
    service = _tasks_service()
    r = service.tasks().insert(tasklist=args.list_id, body=body).execute()
    print(json.dumps({
        "status": "created", "id": r.get("id", ""), "title": r.get("title", ""),
        "due": (r.get("due") or "")[:10], "list": args.list_id,
    }, indent=2, ensure_ascii=False))


def tasks_update(args):
    body = {}
    if args.title:
        body["title"] = args.title
    if args.notes is not None:
        body["notes"] = args.notes
    if args.due:
        body["due"] = _rfc3339_due(args.due)
    if args.status:
        body["status"] = args.status
    if not body:
        print(json.dumps({"status": "no-change"}))
        return
    service = _tasks_service()
    r = service.tasks().patch(tasklist=args.list_id, task=args.task_id, body=body).execute()
    print(json.dumps({
        "status": r.get("status", ""), "id": r.get("id", ""), "title": r.get("title", ""),
        "notes": r.get("notes", ""), "due": (r.get("due") or "")[:10],
    }, indent=2, ensure_ascii=False))


def tasks_complete(args):
    service = _tasks_service()
    r = service.tasks().patch(
        tasklist=args.list_id, task=args.task_id, body={"status": "completed"},
    ).execute()
    print(json.dumps({
        "status": r.get("status", ""), "id": r.get("id", ""), "title": r.get("title", ""),
    }, indent=2, ensure_ascii=False))


def tasks_delete(args):
    service = _tasks_service()
    service.tasks().delete(tasklist=args.list_id, task=args.task_id).execute()
    print(json.dumps({"status": "deleted", "id": args.task_id}))


def main():
    parser = argparse.ArgumentParser(description="Google Workspace API for Hermes Agent")
    sub = parser.add_subparsers(dest="service", required=True)

    # --- Gmail ---
    gmail = sub.add_parser("gmail")
    gmail_sub = gmail.add_subparsers(dest="action", required=True)

    p = gmail_sub.add_parser("search")
    p.add_argument("query", help="Gmail search query (e.g. 'is:unread')")
    p.add_argument("--max", type=int, default=10)
    p.set_defaults(func=gmail_search)

    p = gmail_sub.add_parser("get")
    p.add_argument("message_id")
    p.set_defaults(func=gmail_get)

    p = gmail_sub.add_parser("send")
    p.add_argument("--to", required=True)
    p.add_argument("--subject", required=True)
    p.add_argument("--body", required=True)
    p.add_argument("--cc", default="")
    p.add_argument("--from", dest="from_header", default="", help="Custom From header (e.g. '\"Agent Name\" <user@example.com>')")
    p.add_argument("--html", action="store_true", help="Send body as HTML")
    p.add_argument("--thread-id", default="", help="Thread ID for threading")
    p.set_defaults(func=gmail_send)

    p = gmail_sub.add_parser("reply")
    p.add_argument("message_id", help="Message ID to reply to")
    p.add_argument("--body", required=True)
    p.add_argument("--from", dest="from_header", default="", help="Custom From header (e.g. '\"Agent Name\" <user@example.com>')")
    p.set_defaults(func=gmail_reply)

    p = gmail_sub.add_parser("labels")
    p.set_defaults(func=gmail_labels)

    p = gmail_sub.add_parser("modify")
    p.add_argument("message_id")
    p.add_argument("--add-labels", default="", help="Comma-separated label IDs to add")
    p.add_argument("--remove-labels", default="", help="Comma-separated label IDs to remove")
    p.set_defaults(func=gmail_modify)

    # --- Calendar ---
    cal = sub.add_parser("calendar")
    cal_sub = cal.add_subparsers(dest="action", required=True)

    p = cal_sub.add_parser("list")
    p.add_argument("--start", default="", help="ISO 8601, default now. Without an offset it is in the timezone "
                   "of the user's Google account; a bare date is 00:00 of that day")
    p.add_argument("--end", default="", help="Same format, not included. Default 7 days from now, even when "
                   "--start is another day")
    p.add_argument("--max", type=int, help="At most this many (default 25; with --calendar all, every event)")
    p.add_argument("--calendar", default="primary", help="Calendar ID (default primary), or 'all': every calendar "
                   "shown in the user's list, merged by start")
    p.set_defaults(func=calendar_list)

    p = cal_sub.add_parser("create")
    p.add_argument("--summary", required=True)
    p.add_argument("--start", required=True, help="Start (ISO 8601 with timezone)")
    p.add_argument("--end", required=True, help="End (ISO 8601 with timezone)")
    p.add_argument("--location", default="")
    p.add_argument("--description", default="")
    p.add_argument("--attendees", default="", help="Comma-separated email addresses")
    p.add_argument("--calendar", default="primary")
    p.set_defaults(func=calendar_create)

    p = cal_sub.add_parser("delete")
    p.add_argument("event_id")
    p.add_argument("--calendar", default="primary")
    p.set_defaults(func=calendar_delete)

    # --- Drive ---
    drv = sub.add_parser("drive")
    drv_sub = drv.add_subparsers(dest="action", required=True)

    p = drv_sub.add_parser("search")
    p.add_argument("query")
    p.add_argument("--max", type=int, default=10)
    p.add_argument("--raw-query", action="store_true", help="Use query as raw Drive API query")
    p.set_defaults(func=drive_search)

    p = drv_sub.add_parser("get")
    p.add_argument("file_id")
    p.set_defaults(func=drive_get)

    p = drv_sub.add_parser("upload")
    p.add_argument("path", help="Local file path to upload")
    p.add_argument("--name", default="", help="Override file name in Drive (defaults to local filename)")
    p.add_argument("--parent", default="", help="Parent folder ID")
    p.add_argument("--mime-type", default="", help="Override MIME type (auto-detected if omitted)")
    p.set_defaults(func=drive_upload)

    p = drv_sub.add_parser("download")
    p.add_argument("file_id")
    p.add_argument("--output", default="", help="Local output path (defaults to ./<name> in cwd)")
    p.add_argument("--export-mime", default="", help="Export MIME for Google-native files (overrides defaults: pdf for Docs/Slides, csv for Sheets, png for Drawings)")
    p.set_defaults(func=drive_download)

    p = drv_sub.add_parser("create-folder")
    p.add_argument("name")
    p.add_argument("--parent", default="", help="Parent folder ID (defaults to root)")
    p.set_defaults(func=drive_create_folder)

    p = drv_sub.add_parser("share")
    p.add_argument("file_id")
    p.add_argument("--role", default="reader", choices=["reader", "commenter", "writer", "fileOrganizer", "organizer", "owner"])
    p.add_argument("--type", default="user", choices=["user", "group", "domain", "anyone"])
    p.add_argument("--email", default="", help="Email address (required for type=user or type=group)")
    p.add_argument("--domain", default="", help="Domain (required for type=domain)")
    p.add_argument("--notify", action="store_true", help="Send notification email")
    p.set_defaults(func=drive_share)

    p = drv_sub.add_parser("delete")
    p.add_argument("file_id")
    p.add_argument("--permanent", action="store_true", help="Permanently delete (default is trash, which is reversible)")
    p.set_defaults(func=drive_delete)

    # --- Contacts ---
    con = sub.add_parser("contacts")
    con_sub = con.add_subparsers(dest="action", required=True)

    p = con_sub.add_parser("list")
    p.add_argument("--max", type=int, default=50)
    p.set_defaults(func=contacts_list)

    # --- Sheets ---
    sh = sub.add_parser("sheets")
    sh_sub = sh.add_subparsers(dest="action", required=True)

    p = sh_sub.add_parser("get")
    p.add_argument("sheet_id")
    p.add_argument("range")
    p.set_defaults(func=sheets_get)

    p = sh_sub.add_parser("update")
    p.add_argument("sheet_id")
    p.add_argument("range")
    p.add_argument("--values", required=True, help="JSON array of arrays")
    p.set_defaults(func=sheets_update)

    p = sh_sub.add_parser("append")
    p.add_argument("sheet_id")
    p.add_argument("range")
    p.add_argument("--values", required=True, help="JSON array of arrays")
    p.set_defaults(func=sheets_append)

    p = sh_sub.add_parser("create")
    p.add_argument("--title", required=True, help="Spreadsheet title")
    p.add_argument("--sheet-name", default="", help="Name of the first tab (defaults to 'Sheet1')")
    p.set_defaults(func=sheets_create)

    # --- Docs ---
    docs = sub.add_parser("docs")
    docs_sub = docs.add_subparsers(dest="action", required=True)

    p = docs_sub.add_parser("get")
    p.add_argument("doc_id")
    p.add_argument("--tab", default=None, help="Tab ID to read (tabbed Docs)")
    p.set_defaults(func=docs_get)

    p = docs_sub.add_parser("create")
    p.add_argument("--title", required=True, help="Document title")
    p.add_argument("--body", default="", help="Initial body text (optional)")
    p.set_defaults(func=docs_create)

    p = docs_sub.add_parser("append")
    p.add_argument("doc_id")
    p.add_argument("--text", required=True, help="Text to append to the end of the document")
    p.add_argument("--tab", default=None, help="Tab ID to append to (required for multi-tab Docs)")
    p.set_defaults(func=docs_append)

    # --- Tasks (reminders) ---
    tk = sub.add_parser("tasks")
    tk_sub = tk.add_subparsers(dest="action", required=True)

    p = tk_sub.add_parser("lists", help="Show task lists")
    p.set_defaults(func=tasks_lists)

    p = tk_sub.add_parser("list", help="Open tasks")
    p.add_argument("--list-id", default="@default")
    p.add_argument("--max", type=int, default=0, help="Stop after this many (default: all)")
    p.add_argument("--all", action="store_true", help="Include completed tasks")
    p.set_defaults(func=tasks_list)

    p = tk_sub.add_parser("create", help="Add a task (reminder)")
    p.add_argument("--title", required=True)
    p.add_argument("--notes", default="")
    p.add_argument("--due", default="", help="YYYY-MM-DD (or full RFC3339)")
    p.add_argument("--list-id", default="@default")
    p.set_defaults(func=tasks_create)

    p = tk_sub.add_parser("update", help="Change title/notes/due/status")
    p.add_argument("task_id")
    p.add_argument("--title", default="")
    p.add_argument("--notes", default=None)
    p.add_argument("--due", default="")
    p.add_argument("--status", default="", choices=["", "needsAction", "completed"])
    p.add_argument("--list-id", default="@default")
    p.set_defaults(func=tasks_update)

    p = tk_sub.add_parser("complete", help="Mark a task done")
    p.add_argument("task_id")
    p.add_argument("--list-id", default="@default")
    p.set_defaults(func=tasks_complete)

    p = tk_sub.add_parser("delete", help="Delete a task")
    p.add_argument("task_id")
    p.add_argument("--list-id", default="@default")
    p.set_defaults(func=tasks_delete)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
