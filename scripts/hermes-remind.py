#!/usr/bin/env python3
"""hermes-remind — reminders that actually fire, and that you can see in Google.

One writer for three stores, so they cannot drift apart:

  ~/.hermes/reminders.db    the truth: text, instant, mirrors, state
  Google Calendar / Tasks   your mirror (best effort, never blocks the reminder)
  hermes cron one-shot      the clock: --no-agent, so firing needs no model, no quota

The cron job runs a tiny per-reminder wrapper that calls `fire`, which reads the
database and prints the message. No LLM is involved at fire time, so a reminder
still arrives when the provider, the quota or the main bot is broken.

Run this under the interpreter that has the Google libs (the installed
`hermes-remind` wrapper handles that). `fire` deliberately imports no Google code.

Commands
  new --text T --at ISO [--voice] [--mirror calendar|task|none] [--deliver DEST]
  list [--all]
  done REF
  snooze REF DURATION
  rm REF
  reconcile
  fire ID            (internal: called by the cron job)
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path

HERMES_HOME = Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes")).expanduser()
DB_PATH = HERMES_HOME / "reminders.db"
SCRIPTS_DIR = HERMES_HOME / "scripts"
WRAPPER_DIR = SCRIPTS_DIR / "reminders"
JOBS_FILE = HERMES_HOME / "cron" / "jobs.json"
GOOGLE_API = HERMES_HOME / "skills" / "productivity" / "google-workspace" / "scripts" / "google_api.py"

DEFAULT_VOICE = "it-IT-ElsaNeural"
# The reminder leaves only when the voice is done: one that hangs must not hold it.
PROBE_SECONDS = 20
VOICE_SECONDS = 60
DEFAULT_DELIVER = os.environ.get("HERMES_REMIND_DELIVER", "telegram")
EVENT_MINUTES = 15
LATE_MINUTES = 15
STALE_HOURS = 24
RECENT_HOURS = 24  # how long after ringing a word still means that reminder
DATE_ONLY_HOUR = 9  # a Task with no hour rings in the morning, not at midnight

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id          TEXT PRIMARY KEY,
    text        TEXT NOT NULL,
    at          TEXT NOT NULL,
    mirror      TEXT NOT NULL DEFAULT 'calendar',
    voice       INTEGER NOT NULL DEFAULT 0,
    event_id    TEXT,
    task_id     TEXT,
    job_id      TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  TEXT NOT NULL,
    fired_at    TEXT,
    note        TEXT
);
"""


# --------------------------------------------------------------------------- time


def now() -> datetime:
    return datetime.now().astimezone()


_WEEKDAYS_IT = ("Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom")


def human_when(at: datetime) -> str:
    """A time the user can read at a glance: Oggi/Domani, else 'Mer 28/10 09:00'."""
    at = at.astimezone()  # print in the machine zone even if --at carried another offset
    today = now().date()
    if at.date() == today:
        return f"Oggi {at:%H:%M}"
    if at.date() == today + timedelta(days=1):
        return f"Domani {at:%H:%M}"
    day = _WEEKDAYS_IT[at.weekday()]
    year = "" if at.year == today.year else f"/{at:%Y}"
    return f"{day} {at:%d/%m}{year} {at:%H:%M}"


_MIRROR_IT = {"calendar": "Google Calendar", "task": "Google Tasks"}


def human_warning(warning: str, verb: str = "creata", rings: bool = True) -> str:
    """One clean line for a refused mirror. The raw exception stays in --json."""
    kind, _, detail = warning.partition(": ")
    mirror = _MIRROR_IT.get(kind.strip(), kind.strip() or "copia")
    low = detail.lower()
    why = " (login Google scaduto)" if any(
        s in low for s in ("invalid_grant", "expired", "401", "token", "credential", "unauthorized")
    ) else ""
    line = f"Attenzione: copia {mirror} non {verb}{why}."
    return f"{line} Il promemoria suona comunque su Telegram." if rings else line


def parse_instant(value: str) -> datetime:
    """ISO timestamp (naive = local) or a relative 'in 20m'."""
    value = value.strip()
    m = re.fullmatch(r"in\s+(\d+)\s*([mhd])", value, re.I)
    if m:
        n = int(m.group(1))
        unit = {"m": "minutes", "h": "hours", "d": "days"}[m.group(2).lower()]
        return now() + timedelta(**{unit: n})
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.astimezone()  # attach the machine zone, which is the user's zone
    return dt


def parse_new_at(value: str, mirror: str) -> datetime:
    """`--at` as typed: a bare date must not silently ring at midnight."""
    try:
        day = date.fromisoformat(value.strip())
    except ValueError:
        try:
            return parse_instant(value)
        except ValueError:
            raise SystemExit(f"orario non valido: {value!r} (usa 2027-01-10T09:00 o 'in 20m')") from None
    if mirror != "task":
        raise SystemExit(f"manca l'ora: a che ora, il {day:%d/%m/%Y}?")
    return datetime.combine(day, time(DATE_ONLY_HOUR)).astimezone()


def parse_duration(value: str) -> timedelta:
    m = re.fullmatch(r"\s*(\d+)\s*([mhd])\s*", value, re.I)
    if not m:
        raise SystemExit(f"durata non valida: {value!r} (usa 10m, 2h, 1d)")
    n = int(m.group(1))
    return timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[m.group(2).lower()]: n})


# --------------------------------------------------------------------------- store


def db() -> sqlite3.Connection:
    HERMES_HOME.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)  # a reminder that is firing must wait, not fail
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def new_id() -> str:
    return "r-" + secrets.token_hex(2)


def resolve(conn: sqlite3.Connection, ref: str, *, recent: bool = False):
    """The row a reference means. Open reminders come first: a word shared with an old one
    must reach the one that still has to ring. `recent` also accepts what just rang."""
    ref = ref.strip()
    if not ref:
        raise SystemExit("quale promemoria? serve una parola del testo")
    rows = [dict(r) for r in conn.execute("SELECT * FROM reminders").fetchall()]
    for r in rows:
        if r["id"] == ref:
            return r
    by_id = ref.startswith("r-") and len(ref) > 2
    hits = [r for r in rows if ref.lower() in r["text"].lower() or (by_id and r["id"].startswith(ref))]
    since = now() - timedelta(hours=RECENT_HOURS)
    found = [r for r in hits if r["status"] == "pending"]
    if not found:  # a failed snooze is still open: retrying it by word must work
        found = [r for r in hits if r["status"] == "unscheduled" and parse_instant(r["at"]) > since]
    if not found and recent:
        rang = [r for r in hits if r["status"] in ("fired", "missed")
                and r["fired_at"] and parse_instant(r["fired_at"]) > since]
        found = sorted(rang, key=lambda r: parse_instant(r["fired_at"]), reverse=True)[:1]
    if not found:
        raise SystemExit(f"nessun promemoria che corrisponde a {ref!r}")
    if len(found) > 1:  # this line can reach the chat: time and text, never ids
        names = "; ".join(f"{human_when(parse_instant(r['at']))} — {r['text'][:40]}" for r in found[:6])
        raise SystemExit(f"più promemoria corrispondono: {names}")
    return found[0]


# --------------------------------------------------------------------------- google


def google():
    """Import the Google skill's module lazily — `fire` must never need it."""
    if not GOOGLE_API.exists():
        raise RuntimeError(f"google_api.py non trovato in {GOOGLE_API}")
    spec = importlib.util.spec_from_file_location("hermes_google_api", GOOGLE_API)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def google_call(fn, *args):
    """Best effort for real: google_api.py may print and sys.exit() on a dead login."""
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            return fn(*args)
    except SystemExit as exc:
        raise RuntimeError(said.getvalue().strip()[:300] or f"google_api.py: exit {exc.code}") from None


def event_times(at: datetime) -> dict:
    return {
        "start": {"dateTime": at.isoformat()},
        "end": {"dateTime": (at + timedelta(minutes=EVENT_MINUTES)).isoformat()},
    }


def task_due(ga, at: datetime) -> str:
    return ga._rfc3339_due(at.astimezone().strftime("%Y-%m-%d"))


def mirror_calendar(rid: str, text: str, at: datetime) -> str:
    ga = google()
    svc = ga.build_service("calendar", "v3")
    body = {
        "summary": text,
        "description": f"Promemoria Hermes · {rid}\nCreato da hermes-remind; riceverai anche il messaggio su Telegram.",
        **event_times(at),
        "transparency": "transparent",  # does not block the slot, only rings
        "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 0}]},
    }
    created = svc.events().insert(calendarId="primary", body=body).execute()
    return created.get("id", "")


def mirror_task(rid: str, text: str, at: datetime) -> str:
    ga = google()
    svc = ga._tasks_service()
    body = {
        "title": text,
        "notes": f"Promemoria {at.astimezone():%H:%M} · Hermes {rid} (l'orario vive su Telegram: l'API Tasks salva solo la data)",
        "due": task_due(ga, at),
    }
    created = svc.tasks().insert(tasklist="@default", body=body).execute()
    return created.get("id", "")


def complete_task(task_id: str) -> None:
    ga = google()
    ga._tasks_service().tasks().patch(
        tasklist="@default", task=task_id, body={"status": "completed"}
    ).execute()


def move_event(event_id: str, at: datetime) -> None:
    ga = google()
    ga.build_service("calendar", "v3").events().patch(
        calendarId="primary", eventId=event_id, body=event_times(at)
    ).execute()


def move_task(task_id: str, at: datetime) -> None:
    ga = google()
    ga._tasks_service().tasks().patch(
        tasklist="@default", task=task_id, body={"due": task_due(ga, at)}
    ).execute()


def delete_event(event_id: str) -> None:
    ga = google()
    ga.build_service("calendar", "v3").events().delete(
        calendarId="primary", eventId=event_id
    ).execute()


def delete_task(task_id: str) -> None:
    ga = google()
    ga._tasks_service().tasks().delete(tasklist="@default", task=task_id).execute()


def drop_copy(conn: sqlite3.Connection, row: dict, column: str) -> bool:
    """Delete the event or the task of a row and forget its id. True when it is gone."""
    try:
        google_call(delete_event if column == "event_id" else delete_task, row[column])
    except Exception as exc:
        # 404/410: the user already deleted it by hand, which is what we wanted
        if getattr(getattr(exc, "resp", None), "status", None) not in (404, 410):
            return False
    conn.execute(f"UPDATE reminders SET {column}=NULL WHERE id=?", (row["id"],))
    conn.commit()
    return True


def not_updated(copies: list) -> str:
    return f" ({' e '.join(copies)} non aggiornato)" if copies else ""


# --------------------------------------------------------------------------- cron


def hermes_bin() -> str:
    found = shutil.which("hermes")
    if found:
        return found
    guess = Path.home() / ".local" / "bin" / "hermes"
    if guess.exists():
        return str(guess)
    raise RuntimeError("comando `hermes` non trovato nel PATH")


def cron_env() -> dict:
    env = dict(os.environ)
    env.setdefault("HOME", str(Path.home()))
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    return env


def write_wrapper(rid: str) -> str:
    WRAPPER_DIR.mkdir(parents=True, exist_ok=True)
    path = WRAPPER_DIR / f"fire-{rid}.py"
    path.write_text(
        "#!/usr/bin/env python3\n"
        "# generated by hermes-remind; one per reminder so the cron job needs no arguments\n"
        "import runpy, sys\n"
        "from pathlib import Path\n"
        'main = Path(__file__).resolve().parents[1] / "hermes-remind.py"\n'
        f'sys.argv = ["hermes-remind", "fire", {rid!r}]\n'
        'runpy.run_path(str(main), run_name="__main__")\n',
        encoding="utf-8",
    )
    path.chmod(0o700)
    return f"reminders/{path.name}"


def job_id_by_name(name: str, *, live: bool = False) -> str:
    try:
        data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    jobs = data.get("jobs", []) if isinstance(data, dict) else data
    for job in jobs:
        if isinstance(job, dict) and job.get("name") == name and (job.get("next_run_at") or not live):
            return str(job.get("id") or "")
    return ""


def create_job(rid: str, text: str, at: datetime, deliver: str) -> str:
    name = f"remind:{rid}"
    script = write_wrapper(rid)
    cmd = [
        hermes_bin(), "cron", "create", at.isoformat(), text,
        "--name", name,
        "--deliver", deliver,
        "--no-agent",
        "--script", script,
        "--repeat", "1",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, env=cron_env())
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "cron create failed").strip()[:400])
    return job_id_by_name(name)


def remove_job(rid: str) -> None:
    try:
        subprocess.run(
            [hermes_bin(), "cron", "remove", f"remind:{rid}"],
            capture_output=True, text=True, env=cron_env(),
        )
    except (RuntimeError, OSError):
        pass  # `fire` stays silent for a closed row, so a leftover job is only clutter


def mark_scheduled(conn: sqlite3.Connection, rid: str, job: str) -> None:
    # The status check keeps a 'fired' or 'done' that arrived while cron was busy.
    conn.execute("UPDATE reminders SET job_id=?, status='pending' WHERE id=? AND status='unscheduled'",
                 (job, rid))
    conn.commit()


def schedule(conn: sqlite3.Connection, row, at: datetime, deliver: str) -> bool:
    """Give an existing row a fresh cron job. True when it is really scheduled.

    The row says 'unscheduled' until the new job exists: a failure, or a kill halfway, is then
    something doctor shows and `reconcile` repairs, never a pending row that will not ring.
    """
    rid = row["id"]
    conn.execute("UPDATE reminders SET at=?, status='unscheduled', job_id=NULL, fired_at=NULL, note=NULL"
                 " WHERE id=?", (at.isoformat(), rid))
    conn.commit()  # cron takes seconds: never hold the write lock across it
    try:
        # Old job out first: both would have the same name, and the old one would ring first.
        remove_job(rid)
        if job_id_by_name(f"remind:{rid}", live=True):
            raise RuntimeError("cron remove: il vecchio job è ancora attivo")
        job = create_job(rid, row["text"], at, deliver)
    except Exception as exc:
        conn.execute("UPDATE reminders SET note=? WHERE id=?", (str(exc)[:300], rid))
        conn.commit()
        return False
    mark_scheduled(conn, rid, job)
    return True


def prune(conn: sqlite3.Connection) -> int:
    """Drop exhausted reminder jobs (repeat done, no next run) so `hermes cron list` stays readable."""
    try:
        data = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    jobs = data.get("jobs", []) if isinstance(data, dict) else data
    terminal = {"fired", "done", "cancelled", "missed", "snoozed"}
    removed = 0
    for job in jobs:
        if not isinstance(job, dict):
            continue
        name = str(job.get("name") or "")
        if not name.startswith("remind:") or job.get("next_run_at"):
            continue
        rid = name.split(":", 1)[1]
        row = conn.execute("SELECT status FROM reminders WHERE id=?", (rid,)).fetchone()
        exhausted = row is None or row["status"] in terminal
        if exhausted:
            remove_job(rid)
            drop_wrapper(rid)
            removed += 1
    known = {r[0] for r in conn.execute("SELECT id FROM reminders")}
    for wrapper in WRAPPER_DIR.glob("fire-*.py"):
        if wrapper.name[len("fire-"):-len(".py")] not in known:
            wrapper.unlink(missing_ok=True)
    return removed


def drop_wrapper(rid: str) -> None:
    (WRAPPER_DIR / f"fire-{rid}.py").unlink(missing_ok=True)


# --------------------------------------------------------------------------- voice


def tts_python() -> str:
    """Newest first, and only one that has the package: an update can leave it behind."""
    candidates = sorted((HERMES_HOME / "tools").glob("python-*/bin/python3"), reverse=True,
                        key=lambda p: [int(n) for n in re.findall(r"\d+", p.parents[1].name)])
    for cand in candidates:
        try:
            probe = subprocess.run(
                [str(cand), "-c", "import edge_tts"], capture_output=True, timeout=PROBE_SECONDS
            )
        except (OSError, subprocess.TimeoutExpired):
            continue  # half an update: there, but it does not start
        if probe.returncode == 0:
            return str(cand)
    raise RuntimeError("edge-tts non trovato (esegui scripts/install-voice.sh)")


def synth_voice(rid: str, text: str) -> str:
    py = tts_python()
    ogg = Path("/tmp") / f"hermes-remind-{rid}.ogg"  # Hermes reads it from here
    os.umask(0o077)  # text and audio are personal: nobody else on the box may read them
    ogg.unlink(missing_ok=True)  # a snoozed reminder rings again, and ffmpeg keeps an old mode
    with tempfile.TemporaryDirectory(prefix="hermes-remind-") as work:
        said, mp3 = Path(work) / "text.txt", Path(work) / "voice.mp3"
        said.write_text(text, encoding="utf-8")
        # --file, not --text: a process argument is visible to every user on the box.
        subprocess.run(
            [py, "-m", "edge_tts", "--voice", DEFAULT_VOICE, "--file", str(said),
             "--write-media", str(mp3)],
            check=True, capture_output=True, timeout=VOICE_SECONDS,
        )
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3),
             "-c:a", "libopus", "-b:a", "48k", str(ogg)],
            check=True, capture_output=True, timeout=VOICE_SECONDS,
        )
    return str(ogg)


# --------------------------------------------------------------------------- commands


def cmd_new(args) -> None:
    at = parse_new_at(args.at, args.mirror)
    if at <= now():
        raise SystemExit(f"l'istante è già passato: {at.isoformat()}")
    rid = args.id or new_id()
    conn = db()
    conn.execute(
        "INSERT INTO reminders (id, text, at, mirror, voice, status, created_at)"
        " VALUES (?,?,?,?,?,'unscheduled',?)",  # pending only once the job exists, as in schedule()
        (rid, args.text, at.isoformat(), args.mirror, 1 if args.voice else 0, now().isoformat()),
    )
    conn.commit()

    out = {"id": rid, "at": at.isoformat(), "text": args.text, "mirror": args.mirror, "warnings": []}

    # The alarm before the Google copy: a call that hangs or is killed costs the copy, not the ring.
    try:
        job = create_job(rid, args.text, at, args.deliver)
        mark_scheduled(conn, rid, job)
        out["job"] = job or "(non trovato in jobs.json)"
    except Exception as exc:
        conn.execute("UPDATE reminders SET note=? WHERE id=?", (str(exc)[:300], rid))
        conn.commit()
        out["error"] = f"cron: {exc}"

    if args.mirror == "calendar":
        try:
            event_id = google_call(mirror_calendar, rid, args.text, at)
            conn.execute("UPDATE reminders SET event_id=? WHERE id=?", (event_id, rid))
            out["calendar_event"] = event_id
        except Exception as exc:  # the reminder still fires; the mirror is a bonus
            out["warnings"].append(f"calendar: {exc}")
    elif args.mirror == "task":
        try:
            task_id = google_call(mirror_task, rid, args.text, at)
            conn.execute("UPDATE reminders SET task_id=? WHERE id=?", (task_id, rid))
            out["task"] = task_id
        except Exception as exc:
            out["warnings"].append(f"task: {exc}")
    conn.commit()  # prune calls cron, which takes seconds: other reminders must be able to fire
    prune(conn)
    if args.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"{human_when(at)} — {args.text}")
        for warning in out["warnings"]:
            print(human_warning(warning, rings="error" not in out))
        if "error" in out:
            print("Errore: il promemoria non è programmato (rilancia con --json per il dettaglio)")
    if "error" in out:
        sys.exit(1)


def cmd_fire(args) -> None:
    conn = db()
    row = conn.execute("SELECT * FROM reminders WHERE id=?", (args.id,)).fetchone()
    if row is None or row["status"] not in ("pending", "unscheduled"):
        return  # silent: nothing to deliver
    at = parse_instant(row["at"]).astimezone()  # the stored offset is wrong after a DST change
    delta = now() - at
    # Too early means the old job of a failed snooze. A minute of slack, because a new job can
    # ring before its row turns pending, and a one-shot job that finds silence never comes back.
    if row["status"] == "unscheduled" and delta < -timedelta(minutes=1):
        return
    label = at.strftime("%H:%M")
    if delta > timedelta(hours=STALE_HOURS):
        conn.execute("UPDATE reminders SET status='missed', fired_at=? WHERE id=?",
                     (now().isoformat(), row["id"]))
        conn.commit()
        print(f"Promemoria perso ({at.strftime('%d/%m %H:%M')}): {row['text']}")
        return
    prefix = ("Promemoria (in ritardo) " + label if delta > timedelta(minutes=LATE_MINUTES)
              else "Promemoria " + label)
    conn.execute("UPDATE reminders SET status='fired', fired_at=? WHERE id=?",
                 (now().isoformat(), row["id"]))
    conn.commit()
    drop_wrapper(row["id"])
    print(f"{prefix} — {row['text']}")
    if row["voice"]:
        try:
            print(f"MEDIA:{synth_voice(row['id'], row['text'])}")
        except Exception as exc:  # keep the text; a missing voice must not eat the reminder
            print("(audio non disponibile)")
            print(f"voice: {exc}", file=sys.stderr)  # stdout is the chat


def cmd_list(args) -> None:
    conn = db()
    where = "" if args.all else "WHERE status IN ('pending','fired','unscheduled')"
    rows = conn.execute(f"SELECT * FROM reminders {where} ORDER BY at").fetchall()
    if not rows:
        print("nessun promemoria")
        return
    for r in rows:
        mark = {"pending": "·", "fired": "✓", "done": "✓✓", "missed": "!", "snoozed": "»",
                "cancelled": "x", "unscheduled": "?"}.get(r["status"], "?")
        at = parse_instant(r["at"]).astimezone().isoformat()[:16]
        silent = "  NON SUONA: hermes-remind reconcile" if r["status"] == "unscheduled" else ""
        print(f"{mark} {r['id']}  {at}  {r['text'][:60]}  [{r['status']}, {r['mirror']}]{silent}")


def close(conn: sqlite3.Connection, row: dict, status: str) -> None:
    """Status first: from here on a job we fail to remove rings for nobody."""
    conn.execute("UPDATE reminders SET status=? WHERE id=?", (status, row["id"]))
    conn.commit()
    if row["status"] in ("pending", "unscheduled"):
        remove_job(row["id"])
    drop_wrapper(row["id"])


def cmd_done(args) -> None:
    conn = db()
    row = resolve(conn, args.ref, recent=True)
    close(conn, row, "done")
    missed = []
    if row["task_id"]:
        try:
            google_call(complete_task, row["task_id"])
        except Exception:
            missed.append("Google Tasks")
    # A past event is history, a future one would still ring the phone.
    if row["event_id"] and parse_instant(row["at"]) > now() and not drop_copy(conn, row, "event_id"):
        missed.append("Google Calendar")
    print(f"fatto: {row['text']}{not_updated(missed)}")


def cmd_snooze(args) -> None:
    conn = db()
    row = resolve(conn, args.ref, recent=True)
    at = now() + parse_duration(args.duration)
    scheduled = schedule(conn, row, at, args.deliver or DEFAULT_DELIVER)
    if scheduled:
        print(f"posticipato a {human_when(at)}: {row['text']}")
    else:
        print("Errore: il promemoria non è programmato (riprova con: hermes-remind reconcile)")
    # Even when cron failed: the row holds the new time, and reconcile does not touch Google.
    for kind, column, move in (("calendar", "event_id", move_event), ("task", "task_id", move_task)):
        if row[column]:
            try:
                google_call(move, row[column], at)
            except Exception as exc:
                print(human_warning(f"{kind}: {exc}", "spostata", rings=scheduled))
    if not scheduled:
        sys.exit(1)


def cmd_rm(args) -> None:
    conn = db()
    row = resolve(conn, args.ref)
    close(conn, row, "cancelled")
    missed = []
    if row["event_id"] and not args.keep_calendar and not drop_copy(conn, row, "event_id"):
        missed.append("Google Calendar")
    if row["task_id"] and not drop_copy(conn, row, "task_id"):
        missed.append("Google Tasks")
    print(f"annullato: {row['text']}{not_updated(missed)}")


def cmd_reconcile(args) -> None:
    conn = db()
    fixed = failed = past = 0
    for row in conn.execute("SELECT * FROM reminders WHERE status IN ('pending','unscheduled')").fetchall():
        # An unscheduled row may still own the job of its old time: that one does not count.
        if row["status"] == "pending" and job_id_by_name(f"remind:{row['id']}"):
            continue
        at = parse_instant(row["at"])
        if at <= now():
            conn.execute("UPDATE reminders SET status='missed', note='job assente, istante passato' WHERE id=?",
                         (row["id"],))
            conn.commit()
            past += 1
        elif schedule(conn, row, at, DEFAULT_DELIVER):
            fixed += 1
        else:
            failed += 1
    pruned = prune(conn)
    print(f"reconcile: {fixed} promemoria sistemati, {failed} non riusciti, {past} già passati, "
          f"{pruned} job esauriti rimossi")
    if failed:
        sys.exit(1)


# --------------------------------------------------------------------------- cli


def main() -> None:
    p = argparse.ArgumentParser(prog="hermes-remind", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    n = sub.add_parser("new", help="create a reminder (db + google mirror + cron job)")
    n.add_argument("--text", required=True)
    n.add_argument("--at", required=True, help="ISO timestamp (naive = local) or 'in 20m'")
    n.add_argument("--mirror", choices=("calendar", "task", "none"), default="calendar")
    n.add_argument("--voice", action="store_true", help="also send a voice note")
    n.add_argument("--deliver", default=DEFAULT_DELIVER, help="cron delivery target")
    n.add_argument("--id", default="", help="force an id (tests)")
    n.add_argument("--json", action="store_true", help="print the machine-readable result")
    n.set_defaults(func=cmd_new)

    ls = sub.add_parser("list", help="list reminders")
    ls.add_argument("--all", action="store_true")
    ls.set_defaults(func=cmd_list)

    d = sub.add_parser("done", help="mark done (and complete the Google Task)")
    d.add_argument("ref")
    d.set_defaults(func=cmd_done)

    s = sub.add_parser("snooze", help="move a reminder forward")
    s.add_argument("ref")
    s.add_argument("duration", help="10m, 2h, 1d")
    s.add_argument("--deliver", default="")
    s.set_defaults(func=cmd_snooze)

    r = sub.add_parser("rm", help="cancel a reminder")
    r.add_argument("ref")
    r.add_argument("--keep-calendar", action="store_true")
    r.set_defaults(func=cmd_rm)

    f = sub.add_parser("fire", help="internal: deliver one reminder")
    f.add_argument("id")
    f.set_defaults(func=cmd_fire)

    rec = sub.add_parser("reconcile", help="recreate missing cron jobs")
    rec.set_defaults(func=cmd_reconcile)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
