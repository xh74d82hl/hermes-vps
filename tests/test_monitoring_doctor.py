"""doctor.sh: it must see what is really in force, and count without reading out content."""

import datetime
import gzip
import json
import os
import re
import shutil
import sqlite3
import time
import unittest

from monitoring.sandbox import REPO, Sandbox, snapshot_aged

SSHD = """permitrootlogin {root}
passwordauthentication {password}
kbdinteractiveauthentication {kbd}
"""
F2B_ERROR = "fail2ban.actions        [7]: ERROR   Failed to execute ban jail 'sshd' action 'nftables'"
F2B_START = "fail2ban.server         [7]: INFO    Starting Fail2ban v1.1.0"
SECRET_TEXT = "chiamare il dentista"


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        box = self.box
        box.host()
        box.write("opt/hermes-vps/vars.env", "AGENT_USER=hermes\n")
        box.write("etc/os-release", "PRETTY_NAME=Test\n")
        box.write("etc/hermes-backup.env", "HEARTBEAT_URL=x\n")
        box.write("home/hermes/.hermes/.env", "GROQ_API_KEY=x\n")
        box.stub("id", '#!/bin/bash\ncase "$1" in -nG) echo hermes ;; *) echo 1001 ;; esac\n')
        box.stub("swapon", "#!/bin/bash\necho /swapfile\n")
        box.stub("ufw", "#!/bin/bash\necho 'Status: active'\n")
        box.stub("loginctl", "#!/bin/bash\necho yes\n")
        box.stub("ffmpeg", "#!/bin/bash\necho 'ffmpeg version 7'\n")
        box.stub("hermes", "#!/bin/bash\necho '[active]'\n", "home/hermes/.local/bin")
        box.stub("fail2ban-client", "#!/bin/bash\n")
        self.started = int(time.time()) - 3600
        systemctl = f"""#!/bin/bash
case "$*" in
  *is-failed*) case " ${{FAILED:-}} " in *" ${{@: -1}} "*) exit 0 ;; *) exit 1 ;; esac ;;
  *is-enabled*) case " ${{DISABLED:-}} " in *" $2 "*) exit 1 ;; *) exit 0 ;; esac ;;
  *fail2ban*is-active*|*is-active*fail2ban*) exit "${{F2B_RC:-0}}" ;;
  *is-active*) echo active ;;
  *fail2ban*) echo "${{F2B_TS-@{self.started}}}" ;;
  *list-timers*) echo "${{TIMERS-hermes-backup.timer}}" ;;
  *list-units*hermes-alert@*) printf '%s' "${{ALERTS:-}}" ;;
esac
"""
        box.stub("systemctl", systemctl)
        box.stub("systemctl", systemctl, "home/hermes/.local/bin")  # as_agent sets its own PATH
        self.sshd()
        self.f2b_log((0, F2B_START))
        self.reminders()
        self.verified(days=1)
        self.script = box.script("doctor.sh")

    # --- fixtures

    def sshd(self, root="no", password="no", kbd="no") -> None:
        out = SSHD.format(root=root, password=password, kbd=kbd)
        self.box.stub("sshd", f'#!/bin/bash\n[ "$1" = -T ] && printf "%s" "{out}"\n')

    def verified(self, days: float) -> None:
        self.box.write("var/lib/hermes-backup-check/last-good", f"{int(time.time() - days * 86400)}\n")

    def f2b_log(self, *lines: tuple[int, str], name: str = "fail2ban.log") -> None:
        """lines: seconds from the service start, text. A .gz name is written compressed."""
        def stamp(offset: int) -> str:
            return time.strftime("%Y-%m-%d %H:%M:%S,171", time.localtime(self.started + offset))
        path = self.box.write(f"var/log/{name}", "".join(f"{stamp(o)} {text}\n" for o, text in lines))
        if name.endswith(".gz"):
            path.write_bytes(gzip.compress(path.read_bytes()))

    def reminders(self, *rows: tuple[str, float, str], jobs: tuple[str, ...] = ()) -> None:
        """rows: id, minutes from now, status. Uses the real CLI, whose output doctor parses."""
        path = self.box.hermes / "reminders.db"
        path.unlink(missing_ok=True)
        now = datetime.datetime.now().astimezone()
        source = (REPO / "scripts/hermes-remind.py").read_text(encoding="utf-8")
        schema = re.search(r'SCHEMA = """(.*?)"""', source, re.S).group(1)
        with sqlite3.connect(path) as con:
            con.executescript(schema)
            for rid, minutes, status in rows:
                at = (now + datetime.timedelta(minutes=minutes)).isoformat()
                con.execute("INSERT INTO reminders (id, text, at, status, created_at)"
                            " VALUES (?,?,?,?,?)", (rid, SECRET_TEXT, at, status, now.isoformat()))
        con.close()
        self.box.write("home/hermes/.hermes/cron/jobs.json",
                       json.dumps({"jobs": [{"id": "x", "name": name} for name in jobs]}))
        self.box.stub("hermes-remind", "#!/bin/bash\n"
                      f'exec python3 "{REPO}/scripts/hermes-remind.py" "$@"\n', "home/hermes/.local/bin")
        self.box.stub("hermes-remind", "#!/bin/bash\n", "usr/local/bin")

    # --- assertions

    def doctor(self, **env) -> str:
        run = self.box.run(self.script, **env)
        fails = len(re.findall(r"^  FAIL  ", run.stdout, re.M))
        verdict = f"{fails} check(s) FAILED." if fails else "All clear (0 failures)."
        self.assertEqual(run.stdout.splitlines()[-1], verdict)
        self.assertEqual(run.returncode, 1 if fails else 0)
        self.assertNotIn(SECRET_TEXT, run.stdout + run.stderr)
        return run.stdout

    def fails(self, **env) -> list[str]:
        return re.findall(r"^  FAIL  (.*)$", self.doctor(**env), re.M)

    def assertOneFail(self, text, **env):
        fails = self.fails(**env)
        self.assertEqual(len(fails), 1, fails)
        self.assertIn(text, fails[0])

    # --- tests

    def test_healthy_box(self):
        out = self.doctor()
        for line in ("password auth disabled", "root login disabled", "no reboot pending",
                     "fail2ban active", "0 pending reminder(s)", "no unscheduled reminders"):
            self.assertIn(f"  OK    {line}", out)

    def test_ssh_reads_the_effective_config(self):
        # The drop-in says no, but an earlier file won: only sshd -T shows it.
        self.box.write("etc/ssh/sshd_config.d/00-hardening.conf",
                       "PasswordAuthentication no\nPermitRootLogin no\n")
        self.sshd(password="yes")
        self.assertOneFail("password auth")
        self.sshd(root="without-password")
        self.assertOneFail("root login")
        self.sshd(kbd="yes")
        self.assertOneFail("keyboard-interactive")

    def test_ssh_config_unreadable(self):
        self.box.stub("sshd", "#!/bin/bash\nexit 1\n")
        self.assertEqual(len(self.fails()), 3)

    def test_secret_files_with_open_modes(self):
        for rel in ("home/hermes/.hermes/auth.json", "etc/hermes-alert.env",
                    "home/hermes/.hermes/enablebanking/private.key",
                    "home/hermes/.hermes/enablebanking/.hidden",
                    "home/hermes/.hermes/finance/finance.db"):
            with self.subTest(rel=rel):
                path = self.box.write(rel, "x", 0o644)
                self.assertOneFail(f"{path.name} is 644")
                path.chmod(0o600)
                self.assertIn(f"  OK    {path.name} 600", self.doctor())

    def test_pending_reboot(self):
        # A new kernel package rewrites the flag: born 68 days ago, modified 7 days ago.
        flag = self.box.write("run/reboot-required", "")
        now = int(time.time()) - 60
        os.utime(flag, (now - 7 * 86400,) * 2)
        self.box.stub("stat", '#!/bin/bash\n[ "$2" = %W ] && { echo "$BIRTH"; exit; }\n'
                              f'exec {shutil.which("stat")} "$@"\n')
        # 0 or "-" is how stat says the filesystem does not record a birth time.
        for birth, days in ((now - 68 * 86400, 68), (0, 7), ("-", 7), ("", 7)):
            with self.subTest(birth=birth):
                self.assertRegex(self.doctor(BIRTH=str(birth)),
                                 rf"  WARN  reboot required for {days} day.*{re.escape(os.uname().release)}")

    def test_fail2ban_inactive(self):
        self.assertOneFail("fail2ban", F2B_RC="3")

    def test_fail2ban_failing_bans(self):
        self.f2b_log((-60, F2B_ERROR), (0, F2B_ERROR), (60, F2B_ERROR), (61, "NOTICE [sshd] Ban x"))
        self.assertOneFail("2 ban(s)")

    def test_fail2ban_failures_before_the_restart_do_not_count(self):
        self.f2b_log((-60, F2B_ERROR), (60, "NOTICE [sshd] Ban x"))
        self.assertEqual(self.fails(), [])

    def test_fail2ban_unknown_start_counts_everything(self):
        self.f2b_log((-60, F2B_ERROR))
        self.assertOneFail("1 ban(s)", F2B_TS="")

    def test_fail2ban_failures_in_the_rotated_log(self):
        # logrotate runs on Sunday shortly before the digest: this run's lines have moved.
        for name in ("fail2ban.log.1", "fail2ban.log.2.gz"):
            with self.subTest(name=name):
                self.f2b_log((-60, F2B_ERROR), (0, F2B_START), (60, F2B_ERROR), name=name)
                self.f2b_log()
                self.assertOneFail("1 ban(s)")
                self.f2b_log((90, F2B_ERROR))
                self.assertOneFail("2 ban(s)")
                (self.box.root / "var/log" / name).unlink()

    def test_fail2ban_rotated_log_without_failures(self):
        self.f2b_log((-60, F2B_ERROR), name="fail2ban.log.2.gz")
        self.f2b_log((0, F2B_START), (60, "NOTICE [sshd] Ban x"), name="fail2ban.log.1")
        self.f2b_log()
        self.assertIn("  OK    no failed bans since fail2ban started", self.doctor())

    def assertBansNotVerified(self):
        out = self.doctor()
        self.assertRegex(out, r"  WARN  .*fail2ban")
        self.assertNotIn("no failed bans", out)

    def test_fail2ban_log_missing_is_not_ok(self):
        (self.box.root / "var/log/fail2ban.log").unlink()
        self.assertBansNotVerified()

    def test_fail2ban_log_without_a_line_from_this_run_is_not_ok(self):
        self.f2b_log()
        self.assertBansNotVerified()
        self.f2b_log((-60, "NOTICE [sshd] Ban x"))
        self.assertBansNotVerified()

    def test_fail2ban_rotated_log_that_cannot_be_read(self):
        self.box.write("var/log/fail2ban.log.2.gz", "not gzip at all").write_bytes(b"\x1f\x8b\x08broken")
        self.assertBansNotVerified()
        self.f2b_log((0, F2B_START), (60, F2B_ERROR))
        self.assertOneFail("1 ban(s)")

    def test_reminders_scheduled(self):
        self.reminders(("r-1", 60, "pending"), ("r-2", -600, "fired"), jobs=("remind:r-1",))
        out = self.doctor()
        self.assertIn("  OK    1 pending reminder(s)", out)
        self.assertNotIn("  FAIL", out)

    def test_reminder_overdue_threshold(self):
        # 15 minutes, the same limit hermes-remind uses to call a reminder late.
        self.reminders(("r-1", -14.5, "pending"), jobs=("remind:r-1",))
        self.assertEqual(self.fails(), [])
        self.reminders(("r-1", -15.1, "pending"), ("r-2", -5, "pending"),
                       jobs=("remind:r-1", "remind:r-2"))
        self.assertOneFail("1 pending reminder(s) overdue")

    def test_snapshot_age_threshold(self):
        self.assertEqual(self.fails(**snapshot_aged(36)), [])
        self.assertOneFail("latest snapshot 37h old", **snapshot_aged(37))

    def test_gateway_watch(self):
        self.assertIn("  OK    hermes-gateway-watch.timer enabled", self.doctor())
        out = self.doctor(DISABLED="hermes-gateway-watch.timer")
        self.assertIn("  WARN  hermes-gateway-watch.timer not enabled (run scripts/install-ops.sh)", out)
        self.assertOneFail("last hermes-gateway-watch run failed", FAILED="hermes-gateway-watch.service")

    def test_alerts_that_did_not_leave(self):
        def unit(name, state):
            return f"hermes-alert@{name}.service loaded {state} Telegram alert for failed unit {name}\n"

        delivered = unit("hermes-guard.service", "inactive dead")
        self.assertIn("  OK    no alert waiting to leave", self.doctor(ALERTS=delivered))
        out = self.doctor(ALERTS=delivered + unit("hermes-backup.service", "activating auto-restart")
                          + unit("hermes-drill.service", "failed failed"))
        self.assertIn("  WARN  alert about hermes-backup.service not delivered yet, systemd keeps trying", out)
        self.assertIn("  WARN  alert about hermes-drill.service never delivered "
                      "(see: journalctl -u hermes-alert@hermes-drill.service.service)", out)
        self.assertNotIn("hermes-guard.service", out)
        self.assertNotIn("no alert waiting", out)

    def test_outage_or_blindness_that_lasts(self):
        def ago(days):
            return int(time.time() - days * 86400)

        for name, line, warning in (
            ("outage", "300 {} 1 0 0\n", "gateway stopped or cut off from Telegram for {} day(s)"),
            ("unreadable", "{}\n", "gateway_state.json unreadable for {} day(s): the gateway watch cannot see Telegram"),
        ):
            with self.subTest(name):
                path = f"var/lib/hermes-gateway-watch/{name}"
                self.box.write(path, line.format(ago(0.9)))
                self.assertNotIn(warning.split("{}")[0], self.doctor())
                for days in (1, 12):
                    self.box.write(path, line.format(ago(days + 0.1)))
                    self.assertIn(f"  WARN  {warning.format(days)}", self.doctor())
                (self.box.root / path).unlink()

    def test_a_dead_lock_does_not_hide_the_snapshots(self):
        (self.box.root / "dead-lock").touch()
        self.assertIn("  OK    latest snapshot 0h old", self.doctor())

    # --- systemd forgets a failure at every reboot: the units write it down themselves

    def job_ends(self, job, result):
        """Run the ExecStopPost of a unit the way systemd does."""
        unit = (REPO / f"systemd/{job}.service").read_text(encoding="utf-8")
        shell = re.search(r"(?m)^ExecStopPost=\+/bin/sh -c '(.*)'$", unit).group(1)
        shell = shell.replace("$$", "$").replace("%N", job).replace("%%", "%")
        done = self.box.run("-c", self.box.rewrite(shell), SERVICE_RESULT=result)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return self.box.root / "var/lib/hermes-last-run" / job

    def test_a_failure_before_the_reboot(self):
        for job in ("hermes-backup", "hermes-backup-check", "hermes-guard", "hermes-health", "hermes-drill",
                    "hermes-bank-sync"):
            with self.subTest(job):
                for result in ("exit-code", "timeout", "signal", "oom-kill"):
                    record = self.job_ends(job, result)
                    self.assertOneFail(f"last {job} run failed ({result}, 0 day(s) ago)")
                self.assertOneFail(f"last {job} run failed", FAILED=f"{job}.service")  # said once
                self.job_ends(job, "success")
                self.assertEqual(self.fails(), [])
                # the disk was full, so the failure could not be written: systemd still knows
                self.assertOneFail(f"last {job} run failed", FAILED=f"{job}.service")
                record.unlink()
        self.assertEqual(record.parent.stat().st_mode & 0o777, 0o700)

    def test_no_result_yet_is_neither_a_failure_nor_a_warning(self):
        self.job_ends("hermes-guard", "success")
        with_one = self.doctor()
        shutil.rmtree(self.box.root / "var/lib/hermes-last-run")
        self.assertEqual(self.doctor(), with_one)

    def test_only_the_words_of_systemd_are_believed(self):
        record = self.job_ends("hermes-bank-sync", "success")
        for text in ("", "\n", "all good 1\n", "success\n", f"$(id) {int(time.time())}\n", "exit-code soon\n"):
            with self.subTest(text):
                record.write_text(text)
                out = self.doctor()
                self.assertIn("  WARN  cannot tell how the last hermes-bank-sync run ended", out)
                self.assertNotIn("$(id)", out)

    def test_every_job_has_its_timer_checked(self):
        for job in ("hermes-guard", "hermes-health", "hermes-drill"):
            with self.subTest(job):
                self.assertIn(f"  OK    {job}.timer enabled", self.doctor())
                self.assertIn(f"  WARN  {job}.timer not enabled (run scripts/install-ops.sh)",
                              self.doctor(DISABLED=f"{job}.timer"))
        # The bank is optional, and so are backups: nothing to run is nothing to say.
        self.assertNotIn("bank-sync", self.doctor(DISABLED="hermes-bank-sync.timer"))
        self.job_ends("hermes-drill", "exit-code")
        self.assertNotIn("hermes-drill", self.doctor(TIMERS=""))

    def test_backup_check(self):
        self.assertIn("  OK    hermes-backup-check.timer enabled", self.doctor())
        out = self.doctor(DISABLED="hermes-backup-check.timer")
        self.assertIn("  WARN  hermes-backup-check.timer not enabled (run scripts/install-ops.sh)", out)
        self.assertOneFail("last hermes-backup-check run failed", FAILED="hermes-backup-check.service")

    def test_age_of_the_last_full_check(self):
        for days, line in ((0.5, "  OK    whole repository verified 0 day(s) ago"),
                           (34.9, "  OK    whole repository verified 34 day(s) ago"),
                           (35.1, "  WARN  whole repository last verified 35 day(s) ago")):
            with self.subTest(days=days):
                self.verified(days)
                self.assertIn(line, self.doctor())

    def test_no_full_check_yet(self):
        last_good = self.box.root / "var/lib/hermes-backup-check/last-good"
        for name, text in {"cut short": "", "not a time": "soon\n", "in the future": f"{int(time.time()) + 9999}\n",
                           "missing": None}.items():
            with self.subTest(name):
                last_good.unlink() if text is None else last_good.write_text(text)
                self.assertIn("  WARN  whole repository never verified "
                              "(run: systemctl start hermes-backup-check.service)", self.doctor())
        self.assertNotIn("whole repository", self.doctor(TIMERS=""))  # no backups here, nothing to verify

    def test_the_check_timer_is_not_mistaken_for_the_backup(self):
        out = self.doctor(TIMERS="hermes-backup-check.timer")
        self.assertIn("  WARN  no backup timer", out)
        self.assertNotIn("hermes-backup.timer installed", out)

    def test_reminder_without_a_job(self):
        self.reminders(("r-1", 60, "pending"), ("r-2", 60, "pending"), jobs=("remind:r-2", "brief"))
        self.assertOneFail("1 pending reminder(s) without a cron job")
        self.assertIn("hermes-remind reconcile", self.fails()[0])

    def test_reminder_unscheduled_still_reported(self):
        self.reminders(("r-1", 60, "unscheduled"))
        self.assertOneFail("hermes-remind reconcile")

    def test_reminder_database_unreadable(self):
        (self.box.hermes / "reminders.db").write_text("not a database, " * 100)
        self.assertOneFail("reminders")

    def test_newest_interpreter_wins(self):
        for version, rc in (("3.14.9", 1), ("3.14.10", 0)):
            self.box.stub("python3", f"#!/bin/bash\nexit {rc}\n",
                          f"home/hermes/.hermes/tools/python-{version}/bin")
        self.assertIn("  OK    edge-tts importable", self.doctor())

    @unittest.skipIf(shutil.which("fail2ban-client"), "the real fail2ban is on the PATH")
    def test_fail2ban_not_installed(self):
        (self.box.root / "bin/fail2ban-client").unlink()
        self.assertIn("  WARN  fail2ban not installed", self.doctor())


if __name__ == "__main__":
    unittest.main()
