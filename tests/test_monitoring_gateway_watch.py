"""gateway-watch.sh: one message when the gateway goes down, one when it is back, nothing else."""

import datetime
import json
import os
import shutil
import unittest

from monitoring.sandbox import Sandbox

START = datetime.datetime(2030, 3, 5, 14, 5, tzinfo=datetime.timezone.utc)
PID = 42


def state(telegram="connected", age=0, writer=PID, zone=datetime.timezone.utc, **top):
    """gateway_state.json as the running gateway writes it, stamped `age` seconds before the check."""
    return lambda now: {
        "gateway_state": "running", "pid": PID,
        "updated_at": (now - datetime.timedelta(seconds=age)).astimezone(zone).isoformat(),
        "platforms": {"telegram": {"state": telegram, "writer_pid": writer}}, **top}


def without(key, file):
    return lambda now: {k: v for k, v in file(now).items() if k != key}


UP, CUT_OFF, FROZEN = state(), state("retrying"), state(age=601)
STOPPED_SINCE_1405 = ("Gateway fermo dalle 14:05 circa: il servizio non è attivo. "
                      "Ti avviso quando riparte.")
CUT_OFF_SINCE_1405 = ("Gateway scollegato da Telegram dalle 14:05 circa: il servizio è attivo ma non "
                      "riceve messaggi. Ti avviso quando si ricollega.")
FROZEN_SINCE_1405 = ("Gateway bloccato almeno dalle 14:05: il servizio è attivo ma non dà segni di vita. "
                     "Ti avviso quando riparte.")

ALSO_STOPPED = "Gateway ora anche fermo: il servizio non è più attivo. Ti avviso quando riparte."
CANNOT_WRITE, NOT_DELIVERED, ALL_CLEAR_NOT_DELIVERED = 3, 4, 5  # exit statuses
CANNOT_ASK = "cannot run commands as hermes: the gateway was not checked\n"


class WatchTest(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)
        self.now, self.mode = START, 0o600
        self.box.env["TZ"] = "UTC"
        self.box.stub("id", "#!/bin/bash\necho 1001\n")
        date = shutil.which("date")
        self.box.stub("date", f'#!/bin/bash\ncase "$*" in *-d*) exec {date} "$@" ;; esac\n'
                              f'exec {date} -d "@$T_NOW" "$@"\n')
        self.box.stub("hermes-notify", '#!/bin/bash\n[ -z "${NOTIFY_RC:-}" ] || exit "$NOTIFY_RC"\n'
                                       'cat >> "$LOG/notify"\n', "usr/local/sbin")
        self.state = self.box.root / "var/lib/hermes-gateway-watch"
        self.state.mkdir(parents=True)
        self.script = self.box.script("gateway-watch.sh")
        self.gateway()

    # --- fixtures

    def gateway(self, unit="active", file=UP) -> None:
        """file: what gateway_state.json holds at each check, as data or raw text, None for no file."""
        self.file = file
        self.box.stub("systemctl", f'#!/bin/bash\necho "$*" >> "$LOG/systemctl"\n{f"echo {unit}" if unit else ""}\n'
                                   f'[ "{unit}" = active ]\n')

    def check(self, minutes=5, rc=0, **env):
        """One run of the timer, then the clock moves on. Returns (messages of this run, stderr)."""
        (self.box.root / "log/notify").unlink(missing_ok=True)
        path = self.box.hermes / "gateway_state.json"
        path.unlink(missing_ok=True)
        if self.file is not None:
            data = self.file(self.now) if callable(self.file) else self.file
            path.write_text(data if isinstance(data, str) else json.dumps(data))
            path.chmod(self.mode)
        run = self.box.run(self.script, T_NOW=str(int(self.now.timestamp())), **env)
        self.now += datetime.timedelta(minutes=minutes)
        self.assertEqual(run.returncode, rc, run.stderr)
        self.assertEqual(run.stdout, "")
        self.assertNotIn("Traceback", run.stderr)
        return self.box.log("notify").splitlines(), run.stderr

    def assertQuiet(self, **env):
        self.assertEqual(self.check(**env), ([], ""))

    def assertSays(self, message, **env):
        self.assertEqual(self.check(**env), ([message], ""))

    def assertBack(self, message):
        """The first good check says nothing, the second gives the all-clear."""
        self.assertQuiet()
        self.assertSays(message)
        self.assertNoOutageOpen()

    def assertNoOutageOpen(self):
        self.assertEqual(list(self.state.glob("outage*")), [])

    # --- the ordinary story

    def test_healthy_gateway_is_silent(self):
        for _ in range(3):
            self.assertQuiet()
        self.assertNoOutageOpen()

    def test_one_message_down_and_one_back(self):
        for file, down, back in (
            (UP, STOPPED_SINCE_1405, "Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori "
                                     "circa 25 min, dalle 14:05 alle 14:30."),
            (CUT_OFF, CUT_OFF_SINCE_1405, "Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori "
                                          "circa 25 min, dalle 14:05 alle 14:30."),
        ):
            with self.subTest(down):
                self.now = START
                self.gateway("active" if file is CUT_OFF else "inactive", file)
                self.assertQuiet()
                self.assertSays(down)
                for _ in range(3):
                    self.assertQuiet()
                self.gateway()
                self.assertBack(back)
                self.assertQuiet()

    def test_every_state_that_is_not_active_counts(self):
        # An empty answer is a user manager that does not reply: nothing runs under it either.
        for unit in ("inactive", "failed", "activating", "deactivating", "unknown", ""):
            with self.subTest(unit):
                self.now = START
                self.gateway(unit)
                self.assertQuiet()
                self.assertSays(STOPPED_SINCE_1405)
                self.gateway()
                self.check()
                self.check()

    def test_a_restart_or_a_short_reconnect_is_not_news(self):
        for unit, file in (("inactive", UP), ("active", CUT_OFF)):
            with self.subTest(unit):
                for _ in range(2):
                    self.gateway(unit, file)
                    self.assertQuiet()
                    self.gateway()
                    self.assertQuiet()
                self.assertNoOutageOpen()

    def test_another_cause_during_the_same_outage_is_not_news(self):
        self.gateway("active", CUT_OFF)
        self.assertQuiet()
        self.gateway("inactive")
        self.assertSays(STOPPED_SINCE_1405)
        self.gateway("active", CUT_OFF)
        self.assertQuiet()

    def test_a_gateway_that_then_stops_is_news_once(self):
        for file, told in ((CUT_OFF, CUT_OFF_SINCE_1405), (FROZEN, FROZEN_SINCE_1405)):
            with self.subTest(told):
                self.now = START
                self.gateway("active", file)
                self.assertQuiet()
                self.assertSays(told)
                self.gateway("inactive")
                self.assertQuiet()
                self.assertEqual(self.check(rc=NOT_DELIVERED, NOTIFY_RC="22")[0], [])
                self.assertSays(ALSO_STOPPED)
                for unit in ("inactive", "active", "inactive", "inactive", "inactive"):
                    self.gateway(unit, file)
                    self.assertQuiet()
                self.gateway()
                self.assertBack("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 50 min, "
                                "dalle 14:05 alle 14:55.")

    def test_a_restart_while_cut_off_is_not_news(self):
        self.gateway("active", CUT_OFF)
        self.assertQuiet()
        self.assertSays(CUT_OFF_SINCE_1405)
        for unit, file in (("inactive", UP), ("active", CUT_OFF), ("inactive", UP), ("active", UP), ("inactive", UP)):
            self.gateway(unit, file)
            self.assertQuiet()

    def test_an_unstable_link_is_one_outage(self):
        self.gateway("active", CUT_OFF)
        self.assertQuiet()
        self.assertSays(CUT_OFF_SINCE_1405)
        for _ in range(4):
            for file in (UP, CUT_OFF, CUT_OFF):
                self.gateway("active", file)
                self.assertQuiet()
        self.gateway()
        self.assertBack("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 1 h 10 min, "
                        "dalle 14:05 alle 15:15.")

    def test_a_single_bad_check_of_long_ago_is_not_the_first_of_two(self):
        # The box was switched off right after it.
        self.gateway("inactive")
        self.assertQuiet(minutes=600)
        self.assertQuiet()
        self.assertSays("Gateway fermo dalle 00:05 circa: il servizio non è attivo. Ti avviso quando riparte.")

    def test_long_outages_name_the_day(self):
        self.gateway("inactive")
        self.check()
        self.check(minutes=26 * 60)
        self.gateway()
        self.assertBack("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 1 g 2 h, "
                        "dalle 14:05 del 05/03 alle 16:10.")

    # --- "connected" is worth something only when the living gateway wrote it just now

    def test_frozen_gateway(self):
        for telegram in ("connected", "retrying"):  # what it last wrote about Telegram no longer counts
            with self.subTest(telegram):
                self.now = START
                self.gateway("active", state(telegram, age=601))
                self.assertQuiet()
                self.assertSays(FROZEN_SINCE_1405)
                self.assertQuiet()
                self.gateway()
                self.assertBack("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 15 min, "
                                "dalle 14:05 alle 14:20.")

    def test_recent_or_future_stamp_is_alive(self):
        rome = datetime.timezone(datetime.timedelta(hours=1))
        for name, file in {"ten minutes": state(age=600), "ten minutes, another offset": state(age=600, zone=rome),
                           "clock ahead": state(age=-86400)}.items():
            with self.subTest(name):
                self.gateway("active", file)
                for _ in range(3):
                    self.assertQuiet()

    def test_a_stopped_gateway_is_not_a_frozen_one(self):
        self.gateway("inactive", FROZEN)
        self.assertQuiet()
        self.assertSays(STOPPED_SINCE_1405)

    def test_connected_written_by_an_earlier_process(self):
        self.gateway("active", state(writer=41))
        self.assertQuiet()
        self.assertSays(CUT_OFF_SINCE_1405)

    def test_no_pid_to_compare(self):
        for name, file in {"no pid": without("pid", UP), "pid is null": state(pid=None),
                           "no writer": state(platforms={"telegram": {"state": "connected"}}),
                           "writer is null": state(writer=None)}.items():
            with self.subTest(name):
                self.gateway("active", file)
                for _ in range(3):
                    self.assertQuiet()

    # --- a file it cannot read

    def test_unreadable_state_file_is_never_an_alert(self):
        for name, file in {
            "missing": None, "empty": "", "cut short": '{"platforms": {"tele', "not json": "running",
            "a list": [], "a number": "7", "no platforms": without("platforms", UP),
            "platforms is a list": state(platforms=["telegram"]), "platforms is null": state(platforms=None),
            "no telegram": state(platforms={}), "telegram is a word": state(platforms={"telegram": "connected"}),
            "no state": state(platforms={"telegram": {}}), "state is null": state(None), "state is empty": state(""),
            "state is an object": state({"connected": False}), "nested too deeply": "[" * 100000,
            "never stamped": without("updated_at", UP), "never stamped, cut off": without("updated_at", CUT_OFF),
            "stamp is null": state(updated_at=None), "stamp is a number": state(updated_at=1898949900),
            "stamp is a word": state(updated_at="now"), "stamp without offset": state(updated_at="2030-03-05T14:05:00"),
        }.items():
            with self.subTest(name):
                self.gateway("active", file)
                for _ in range(3):
                    messages, err = self.check()
                    self.assertEqual(messages, [])
                    self.assertEqual(len(err.splitlines()), 1, err)
                self.assertNoOutageOpen()

    @unittest.skipIf(os.getuid() == 0, "root reads every file")
    def test_state_file_without_permission(self):
        self.mode = 0
        messages, err = self.check()
        self.assertEqual((messages, len(err.splitlines())), ([], 1))

    def test_unreadable_file_between_two_bad_checks_breaks_the_row(self):
        for unit, file in (("inactive", UP), ("active", None), ("inactive", UP)):
            self.gateway(unit, file)
            self.assertEqual(self.check()[0], [])

    def test_a_stopped_gateway_does_not_need_the_file(self):
        self.gateway("inactive", None)
        self.assertQuiet()
        self.assertSays(STOPPED_SINCE_1405)

    def test_running_again_with_an_unreadable_file(self):
        # Hermes was updated and writes another shape: the outage must still end, or the next one is silent.
        self.gateway("inactive")
        self.check()
        self.check()
        self.gateway("active", {})
        self.assertEqual(self.check()[0], [])
        self.assertEqual(self.check()[0], [
            "Gateway di nuovo attivo, ma non riesco a leggere se è collegato a Telegram: è rimasto fuori "
            "circa 10 min, dalle 14:05 alle 14:15."])
        self.assertNoOutageOpen()

    def test_cut_off_from_telegram_is_not_over_until_the_file_says_so(self):
        self.gateway("active", CUT_OFF)
        self.check()
        self.assertSays(CUT_OFF_SINCE_1405)
        self.gateway("active", None)
        self.assertEqual(self.check()[0], [])
        self.gateway()
        self.assertBack("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 15 min, "
                        "dalle 14:05 alle 14:20.")

    def test_since_when_the_file_has_been_unreadable(self):
        # For doctor.sh: without an alert, nobody would notice that the watch cannot see Telegram.
        unreadable = self.state / "unreadable"
        self.gateway("inactive", None)
        self.check()
        self.assertFalse(unreadable.exists())  # a stopped gateway is another matter
        for _ in range(2):  # the second time it starts from zero
            self.gateway("active", None)
            began = int(self.now.timestamp())
            for _ in range(3):
                self.check()
                self.assertEqual(unreadable.read_text(), f"{began}\n")
            self.gateway("active", CUT_OFF)
            self.assertQuiet()
            self.assertFalse(unreadable.exists())

    # --- when something of its own fails

    def test_failed_alert_is_retried(self):
        self.gateway("inactive")
        self.assertQuiet()
        for _ in range(2):
            messages, err = self.check(rc=NOT_DELIVERED, NOTIFY_RC="22")
            self.assertEqual(messages, [])
            self.assertIn(STOPPED_SINCE_1405, err)  # the failure alert quotes the journal
        self.assertSays(STOPPED_SINCE_1405)
        self.assertQuiet()

    def test_failed_all_clear_is_retried_with_the_same_times(self):
        self.gateway("inactive")
        self.check()
        self.check()
        self.gateway()
        back = ("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 10 min, "
                "dalle 14:05 alle 14:15.")
        self.assertQuiet()
        for _ in range(2):
            self.assertIn(back, self.check(rc=ALL_CLEAR_NOT_DELIVERED, NOTIFY_RC="22")[1])
        self.assertSays(back)
        self.assertQuiet()

    def test_outage_nobody_heard_of_is_told_when_it_is_over(self):
        # No network: neither the gateway nor the message gets through until it is back.
        self.gateway("active", CUT_OFF)
        self.check()
        self.check(rc=NOT_DELIVERED, NOTIFY_RC="6")
        self.gateway()
        self.assertBack("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 10 min, "
                        "dalle 14:05 alle 14:15.")

    def test_down_again_before_the_all_clear_got_through(self):
        self.gateway("inactive")
        self.check()
        self.assertSays(STOPPED_SINCE_1405)
        self.gateway()
        self.assertQuiet()
        self.check(rc=ALL_CLEAR_NOT_DELIVERED, NOTIFY_RC="22")
        self.gateway("inactive")
        self.assertQuiet()  # as far as the owner knows, it never came back
        self.gateway()
        self.assertBack("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 25 min, "
                        "dalle 14:05 alle 14:30.")

    @unittest.skipIf(os.getuid() == 0, "root writes everywhere")
    def test_nothing_is_sent_when_it_cannot_be_recorded(self):
        # Otherwise a full disk would repeat the message every five minutes.
        for unit, good_checks in (("inactive", 0), ("active", 0), ("active", 1)):
            with self.subTest(unit=unit, good_checks=good_checks):
                self.gateway("inactive")
                self.check()
                if unit == "active":
                    self.check()
                self.gateway(unit)
                for _ in range(good_checks):
                    self.check()
                self.state.chmod(0o500)
                messages, err = self.check(rc=CANNOT_WRITE)
                self.assertEqual(messages, [])
                self.assertIn("cannot write", err)
                self.state.chmod(0o700)
                self.gateway()
                self.check()
                self.check()
                self.assertNoOutageOpen()

    def test_a_state_of_another_shape_starts_over_quietly(self):
        long_ago = int(START.timestamp()) - 86400
        for text in ("", "garbage\n", "2 x 1 0 0\n", "2 1 1\n", "2 1 3 0 0\n",
                     f"9 {long_ago} 1 0 cut-off\n", f"9 {long_ago} 1 {long_ago} stopped\n"):  # before five numbers
            with self.subTest(text):
                self.now = START
                (self.state / "outage").write_text(text)
                self.assertQuiet()
                self.assertNoOutageOpen()
                self.now = START
                (self.state / "outage").write_text(text)
                self.gateway("inactive")
                self.assertQuiet()
                self.assertSays(STOPPED_SINCE_1405)
                self.gateway()
                self.check()
                self.check()

    def test_agent_session_that_cannot_be_asked_is_a_failure(self):
        self.box.stub("sudo", "#!/bin/bash\necho 'written by the agent' >&2\nexit 1\n")
        self.assertEqual(self.check(rc=1), ([], CANNOT_ASK))
        self.assertNoOutageOpen()

    # --- the agent's own output: it must not reach root's journal, which the alerts quote

    def with_profile(self, commands: str) -> None:
        """The agent's login profile runs these first."""
        real = (self.box.root / "bin/sudo").read_text().split("\n", 1)[1]
        self.box.stub("sudo", f"#!/bin/bash\n{commands}\n{real}")

    def test_what_the_agent_writes_on_stderr_is_dropped(self):
        self.with_profile("echo '<3>written by the agent' >&2")
        self.assertQuiet()
        self.gateway("inactive")
        self.assertQuiet()
        self.assertSays(STOPPED_SINCE_1405.replace("14:05", "14:10"))

    def test_root_reads_a_few_kilobytes_at_most(self):
        self.with_profile("head -c 100000 /dev/zero | tr '\\0' x; echo")
        self.assertEqual(self.check(rc=1), ([], CANNOT_ASK))

    def test_each_fault_has_its_own_exit_status(self):
        # alert-telegram.sh is silent for six hours after a fault, but not about another one.
        self.gateway("inactive")
        self.check()
        self.check(rc=NOT_DELIVERED, NOTIFY_RC="22")
        self.check()
        self.gateway()
        self.check()
        self.check(rc=ALL_CLEAR_NOT_DELIVERED, NOTIFY_RC="22")
        self.assertEqual(len({1, CANNOT_WRITE, NOT_DELIVERED, ALL_CLEAR_NOT_DELIVERED}), 4)

    def test_a_clock_set_back_never_gives_a_negative_duration(self):
        self.gateway("inactive")
        self.check()
        self.check()
        self.gateway()
        self.now = START - datetime.timedelta(hours=2)
        self.assertBack("Gateway di nuovo attivo e collegato a Telegram: è rimasto fuori circa 0 min, "
                        "dalle 12:05 alle 12:05.")

    # --- what it touches

    def test_only_the_agent_opens_its_file(self):
        python = shutil.which("python3")
        self.box.stub("python3", f'#!/bin/bash\necho "${{AS:-root}}" >> "$LOG/python3"\nexec {python} "$@"\n')
        self.box.stub("sudo", '#!/bin/bash\n[ "$1" = -u ] || exit 9\nexport AS="$2"\nshift 2\n'
                              'args=(); for a in "$@"; do [ "$a" = -lc ] && a=-c; args+=("$a"); done\n'
                              'exec "${args[@]}"\n')
        self.assertQuiet()
        self.assertEqual(self.box.log("python3"), "hermes\n")

    def test_it_only_looks(self):
        self.gateway("inactive")
        self.check()
        self.check()
        self.assertEqual(set(self.box.log("systemctl").splitlines()), {"--user is-active hermes-gateway"})

    def test_a_chatty_login_profile_changes_nothing(self):
        self.with_profile("echo 'unit=inactive, welcome'")
        self.assertQuiet()
        self.assertQuiet()


if __name__ == "__main__":
    unittest.main()
