"""finance-ledger, driven through its command line on synthetic databases.

Every name, amount and date here is invented. The network is never reached: the bank is
replaced at `_eb_get`, the PDF reader by a fake `pdftotext` that prints a text file.
"""

import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
import os
import random
import re
import shutil
import sqlite3
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "finance-ledger.py"
TODAY = datetime.date(2030, 3, 20)


class Today(datetime.date):
    @classmethod
    def today(cls):
        return cls(TODAY.year, TODAY.month, TODAY.day)


class LedgerCase(unittest.TestCase):
    """A throwaway home, a fresh copy of the module, a fixed today."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="finance-test-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home),
                                           "HERMES_HOME": str(self.home / ".hermes")})
        env.start()
        self.addCleanup(env.stop)
        self.dir = self.home / ".hermes" / "finance"
        self.db = self.dir / "finance.db"
        # main() leaves its connection to the end of the process, which here never comes
        warnings.simplefilter("ignore", ResourceWarning)
        no_cache = mock.patch.object(sys, "dont_write_bytecode", True)
        no_cache.start()
        self.addCleanup(no_cache.stop)
        spec = importlib.util.spec_from_file_location("finance_ledger", SCRIPT)
        self.ledger = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"finance_ledger": self.ledger}):
            spec.loader.exec_module(self.ledger)
        self.ledger.date = Today

    def cli(self, *argv):
        """Run one command; returns (exit code, stdout, stderr)."""
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with mock.patch.object(sys, "argv", ["finance-ledger", *map(str, argv)]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                self.ledger.main()
            except SystemExit as exc:
                if isinstance(exc.code, str):       # what the interpreter would do
                    print(exc.code, file=sys.stderr)
                    code = 1
                else:
                    code = exc.code or 0
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv):
        code, out, err = self.cli(*argv)
        self.assertEqual(code, 0, err)
        if argv != ("remap-savings",):      # a dry run touches nothing, not even old pairs
            with contextlib.closing(sqlite3.connect(self.db)) as conn:
                conn.row_factory = sqlite3.Row
                self.assertTrue(self.ledger.matches_current(conn), f"{argv[0]} left old pairs behind")
        return out

    # -- arranging a database

    def sql(self, statement, args=()):
        self.dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db)
        try:
            rows = conn.execute(statement, args).fetchall()
            conn.commit()
            return rows
        finally:
            conn.close()

    def new_db(self):
        self.ledger.connect(self.db).close()

    def statement(self, start, end, summary, sid="s1", reconciled=1, partial=0):
        """summary: {product: (opening, out, into, closing)}, as the PDF prints it, or None."""
        text = None
        if summary is not None:
            text = json.dumps({p: dict(zip(("opening", "out", "into", "closing"), v))
                               for p, v in summary.items()})
            for product in summary:
                self.sql("INSERT INTO product_cover VALUES (?,?) ON CONFLICT(product) DO UPDATE"
                         " SET covered_until=MAX(covered_until, excluded.covered_until)",
                         (product, end))
        self.sql("INSERT INTO statement (id, filename, imported_at, period_start, period_end,"
                 " partial, reconciled, rows, seen, problems, summary)"
                 " VALUES (?,?,?,?,?,?,?,0,0,'',?)",
                 (sid, f"{sid}.pdf", end, start, end, partial, reconciled, text))

    def row(self, table, uuid, product, day, amount, name="Emporio Prova", bucket="purchase",
            category="Da classificare", sid="s1", merchant=None, note=None):
        """One ledger row. merchant: category to store for the merchant, if any."""
        key = self.ledger.merchant_key(name)
        self.sql(f"INSERT INTO {table} (id, statement_id, product, date, amount, merchant_raw,"
                 " merchant_key, category, bucket, note) VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (f"{uuid}:{product}", sid if table == "fact_stmt" else "bank", product, day,
                  amount, name, key, category, bucket, note))
        self.sql("INSERT OR IGNORE INTO merchant (key, name) VALUES (?,?)", (key, name))
        if merchant:
            self.sql("UPDATE merchant SET category=?, confidence=1 WHERE key=?", (merchant, key))

    def stmt_row(self, *args, **kw):
        self.row("fact_stmt", *args, **kw)

    def feed_row(self, *args, **kw):
        self.row("fact_feed", *args, **kw)

    def account(self, kind, balance, source="api", updated="2030-03-20T08:30:00+01:00"):
        self.sql("INSERT INTO account (uid, name, kind, iban_last4, balance, balance_source,"
                 " currency, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                 (f"uid-{kind}", "Persona Inventata", kind, "0000", balance, source, "EUR", updated))

    def dump(self, *tables):
        return {t: self.sql(f"SELECT * FROM {t} ORDER BY 1") for t in tables}


# The view exactly as the version before this change stored it on the box.
OLD_VIEW = """
CREATE VIEW IF NOT EXISTS txn AS
  SELECT f.id, f.statement_id, f.product, f.date, f.amount, f.balance_after,
         f.amount_printed, f.check_ok, f.merchant_raw, f.merchant_key,
         COALESCE((SELECT category FROM merchant m WHERE m.key = f.merchant_key), f.category)
           AS category,
         f.bucket, f.note, f.bank_status
  FROM fact_stmt f
  WHERE f.bucket <> 'duplicate'
  UNION ALL
  SELECT f.id, 'bank', f.product, f.date, f.amount, NULL, NULL, 1,
         f.merchant_raw, f.merchant_key,
         COALESCE((SELECT category FROM merchant m WHERE m.key = f.merchant_key), f.category),
         f.bucket, f.note, f.bank_status
  FROM fact_feed f
  WHERE f.bucket <> 'duplicate'
"""

READ_COMMANDS = [("check",), ("periods",), ("pending",), ("review",), ("audit",), ("list",),
                 ("query", "SELECT COUNT(*) n FROM txn"), ("insights",), ("subscriptions",),
                 ("anomalies",)]


class SchemaTest(LedgerCase):
    def test_a_fresh_database_opens(self):
        self.assertEqual(json.loads(self.ok("list")), [])
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)

    def test_read_commands_leave_the_database_alone(self):
        self.new_db()
        self.stmt_row("a1", "conto", "2030-01-10", -12.0)
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        # a directory without write permission also refuses a journal file
        self.dir.chmod(0o500)
        self.addCleanup(self.dir.chmod, 0o700)
        for command in READ_COMMANDS:
            with self.subTest(command=command[0]):
                self.ok(*command)
                self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)

    def test_write_commands_do_not_rebuild_a_current_schema(self):
        self.new_db()
        before = self.sql("PRAGMA schema_version")
        self.ok("mark-asked", "nessuno")
        self.assertEqual(self.sql("PRAGMA schema_version"), before)

    def test_first_run_after_an_upgrade_replaces_the_view_and_no_row(self):
        self.new_db()
        self.stmt_row("a1", "conto", "2030-01-10", -12.0)
        self.feed_row("b1", "conto", "2030-02-10", -7.0)
        self.sql("DROP VIEW txn")
        self.sql(OLD_VIEW)
        rows = self.dump("fact_stmt", "fact_feed", "merchant", "product_cover")
        self.ok("check")
        stored = self.sql("SELECT sql FROM sqlite_master WHERE name='txn'")[0][0]
        self.assertIn("feed_match", stored)
        self.assertEqual(self.dump("fact_stmt", "fact_feed", "merchant", "product_cover"), rows)
        # and only once
        version = self.sql("PRAGMA schema_version")
        self.ok("check")
        self.assertEqual(self.sql("PRAGMA schema_version"), version)


class QueryTest(LedgerCase):
    def setUp(self):
        super().setUp()
        self.new_db()
        self.stmt_row("a1", "conto", "2030-01-10", -12.0)

    def test_reads(self):
        self.assertEqual(json.loads(self.ok(
            "query", "WITH t AS (SELECT amount FROM txn) SELECT SUM(amount) v FROM t")),
            [{"v": -12.0}])
        columns = json.loads(self.ok("query", "PRAGMA table_info(fact_stmt)"))
        self.assertIn("merchant_raw", [c["name"] for c in columns])
        self.assertEqual(json.loads(self.ok("query", "pragma user_version;")),
                         [{"user_version": 0}])

    def test_two_locks_and_each_holds_alone(self):
        conn = self.ledger.connect_ro(self.db)
        self.addCleanup(conn.close)
        # a temporary table does not touch the file: only query_only refuses it
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("CREATE TEMP TABLE scratch (a)")
        # and with that one off, the file is still open read-only
        conn.execute("PRAGMA query_only=OFF")
        with self.assertRaises(sqlite3.OperationalError):
            conn.execute("DELETE FROM fact_stmt")

    def test_refuses_every_write(self):
        before = self.dump("fact_stmt", "merchant")
        for text in ("WITH t AS (SELECT 'a1:conto' id) DELETE FROM fact_stmt"
                     " WHERE id IN (SELECT id FROM t)",
                     "WITH t AS (SELECT 1) UPDATE merchant SET category='Spesa'",
                     "PRAGMA user_version = 5", "PRAGMA query_only=OFF",
                     "PRAGMA journal_mode(wal)", "PRAGMA main.user_version(7)",
                     "DELETE FROM fact_stmt"):
            with self.subTest(sql=text):
                code, out, err = self.cli("query", text)
                self.assertEqual((code, out), (1, ""))
                self.assertTrue(err.strip())
        self.assertEqual(self.dump("fact_stmt", "merchant"), before)


class HealthyMonth(LedgerCase):
    """January: conto 100 -> 270, deposito 500 -> 520, and a bank that agrees.

    conto   +250 salary, -50 groceries, -30 shoes                 = closing 270
            -5 on the last day after the close, -20 in February   = balance 245
    """

    def setUp(self):
        super().setUp()
        self.new_db()
        self.statement("2030-01-01", "2030-01-31",
                       {"conto": (100, 80, 250, 270), "deposito": (500, 0, 20, 520)})
        self.stmt_row("s1", "conto", "2030-01-05", 250.0, "Ditta Prova", bucket="income")
        self.stmt_row("s2", "conto", "2030-01-12", -50.0)
        self.stmt_row("s3", "conto", "2030-01-20", -30.0, "Calzature Prova")
        self.stmt_row("s4", "deposito", "2030-01-31", 20.0, "Interessi", bucket="internal")
        self.feed_row("f2", "conto", "2030-01-12", -50.0)          # twin of s2
        self.feed_row("f5", "conto", "2030-01-31", -5.0, "Bar Prova")
        self.feed_row("f6", "conto", "2030-02-10", -20.0, "Libri Prova")
        self.account("CACC", 245.0)
        self.account("SVGS", 520.0, "derivato: chiusura 2030-01-31 + movimenti successivi")

    def assertDiffers(self, *expected):
        out = self.ok("check")
        self.assertIn("archivio: differenza", out)
        self.assertNotIn("archivio: quadra", out)
        for text in expected:
            self.assertIn(text, out)


class CheckTest(HealthyMonth):
    def test_a_healthy_month_still_says_quadra(self):
        out = self.ok("check")
        self.assertIn("estratto: quadra", out)
        self.assertIn("archivio: quadra", out)
        self.assertIn("conto: saldo verificato dalla catena (245.00)", out)
        self.assertNotIn("differenza", out)

    def test_a_row_lost_inside_the_period_shows_with_its_exact_amount(self):
        self.sql("DELETE FROM fact_stmt WHERE id='s3:conto'")
        self.assertDiffers("conto", "differenza +30.00")

    def test_a_bogus_feed_row_inside_the_period_shows(self):
        self.feed_row("f9", "conto", "2030-01-15", -7.25, "Riga Inesistente")
        self.assertDiffers("conto", "differenza -7.25")

    def test_a_product_the_bank_does_not_report_is_checked_too(self):
        self.sql("DELETE FROM fact_stmt WHERE id='s4:deposito'")
        self.assertDiffers("deposito", "differenza -20.00")

    def test_a_wrong_balance_still_shows(self):
        self.sql("UPDATE account SET balance=200 WHERE kind='CACC'")
        self.assertDiffers("conto: catena 245.00 contro saldo 200.00")

    def test_the_balance_is_compared_even_when_every_feed_row_has_its_twin(self):
        self.sql("DELETE FROM fact_feed WHERE id='f5:conto'")
        self.assertDiffers("conto: catena 250.00 contro saldo 245.00")
        self.sql("UPDATE account SET balance=250 WHERE kind='CACC'")
        self.assertIn("conto: saldo verificato dalla catena (250.00)", self.ok("check"))

    def test_statements_without_a_bank_say_nothing_about_balances(self):
        self.sql("DELETE FROM fact_feed")
        self.sql("DELETE FROM account")
        out = self.ok("check")
        self.assertIn("archivio: quadra", out)
        self.assertNotIn("nota:", out)

    def test_a_derived_balance_never_verifies_itself(self):
        # older versions left on SVGS a figure of ours: here it equals the Pocket's chain
        self.statement("2030-02-01", "2030-02-28", {"pocket": (520, 0, 0, 520)}, sid="s2")
        out = self.ok("check")
        self.assertIn("pocket: non verificabile, saldo derivato", out)
        self.assertNotIn("pocket: saldo verificato", out)
        self.ok("reconcile")
        february = [l for l in self.ok("periods").splitlines() if l.startswith("2030-02")]
        self.assertIn("NON riconciliato", february[0])
        self.assertIn("non verificabile", february[0])

    def test_a_missing_balance_is_not_verifiable(self):
        self.sql("UPDATE account SET balance=NULL WHERE kind='CACC'")
        out = self.ok("check")
        self.assertIn("conto: non verificabile", out)
        self.assertNotIn("saldo verificato", out)

    def test_a_product_missing_from_the_summary_is_named(self):
        self.feed_row("f8", "pocket", "2030-01-18", 3.0, "Pocket", bucket="internal")
        self.assertIn("pocket: non verificabile, assente dal riepilogo", self.ok("check"))

    def test_a_balance_older_than_the_movements_is_not_verifiable(self):
        # what a failed balance call leaves behind: yesterday's balance, today's rows
        self.sql("UPDATE account SET updated_at='2030-02-03T08:30:00+01:00' WHERE kind='CACC'")
        out = self.ok("check")
        self.assertIn("conto: non verificabile, saldo del 2030-02-03", out)
        self.assertIn("archivio: quadra", out)


class ReconcileTest(HealthyMonth):
    def flag(self, month="2030-01"):
        """Run reconcile, then read the month the way the user does."""
        self.evidence = json.loads(self.ok("reconcile"))
        lines = [l for l in self.ok("periods").splitlines() if l.startswith(month)]
        self.assertEqual(len(lines), 1, lines)
        return lines[0]

    def test_a_healthy_month_is_reconciled(self):
        line = self.flag()
        self.assertIn(" riconciliato", line)
        self.assertNotIn("NON", line)

    def test_a_row_lost_later_takes_the_flag_back(self):
        self.flag()
        self.sql("DELETE FROM fact_stmt WHERE id='s3:conto'")
        line = self.flag()
        self.assertIn("NON riconciliato", line)
        self.assertIn("differenza +30.00", line)

    def test_a_wrong_balance_takes_the_flag_back(self):
        self.flag()
        self.sql("UPDATE account SET balance=200 WHERE kind='CACC'")
        line = self.flag()
        self.assertIn("NON riconciliato", line)
        self.assertIn("catena 245.00 contro saldo 200.00", line)

    def test_no_real_balance_means_not_verifiable(self):
        for change in ("UPDATE account SET balance=NULL WHERE kind='CACC'",
                       "DELETE FROM account WHERE kind='CACC'",
                       "DELETE FROM account"):
            with self.subTest(change):
                self.sql(change)
                line = self.flag()
                self.assertIn("NON riconciliato", line)
                self.assertIn("non verificabile", line)

    def test_a_statement_without_summary_is_not_verifiable(self):
        self.statement("2029-12-01", "2029-12-31", None, sid="s0")
        self.assertIn("non verificabile", self.flag("2029-12"))

    def test_a_file_that_does_not_add_up_cannot_give_a_reconciled_month(self):
        self.sql("UPDATE statement SET reconciled=0")
        self.assertIn("NON riconciliato", self.flag())

    def test_every_statement_of_the_month_must_hold(self):
        # two halves: the second one is fine, the first one printed 10 less going out
        self.sql("DELETE FROM statement")
        self.statement("2030-01-01", "2030-01-15", {"conto": (100, 40, 250, 310)}, sid="h1")
        self.statement("2030-01-16", "2030-01-31", {"conto": (300, 30, 0, 270)}, sid="h2")
        line = self.flag()
        self.assertIn("NON riconciliato", line)
        self.assertIn("in archivio 50.00/250.00, l'estratto dice 40.00/250.00", line)

    def test_a_partial_statement_replaced_by_the_whole_month_does_not_count(self):
        # taken on the 12th before a later purchase of the same day
        self.statement("2030-01-01", "2030-01-12", {"conto": (100, 40, 250, 310)}, sid="p1",
                       partial=1)
        self.assertNotIn("NON", self.flag())

    def test_the_two_balance_figures_use_the_same_rows(self):
        self.flag()
        self.assertEqual(self.evidence[0]["balance_if_chain_holds"],
                         {"conto": 245.0, "deposito": 520.0})


class MatchTest(LedgerCase):
    """Which bank rows are copies of a statement row: one to one, and decided in one place."""

    def setUp(self):
        super().setUp()
        self.new_db()
        self.statement("2030-01-01", "2030-01-31", {"conto": (100, 0, 0, 100)})

    def put(self, stmt="", feed="", product="conto", amount=-3.0):
        """Rows as "name:day name:day", all with the same amount."""
        for add, rows in ((self.stmt_row, stmt), (self.feed_row, feed)):
            for name, day in (r.split(":") for r in rows.split()):
                add(name, product, f"2030-01-{int(day):02d}", amount)

    def shown(self):
        """The bank rows that count as movements of their own."""
        return [r["id"].split(":")[0] for r in json.loads(self.ok(
            "query", "SELECT id FROM txn WHERE statement_id='bank' ORDER BY id"))]

    def test_one_statement_row_hides_one_bank_row(self):
        # both are two days away from it: a real purchase used to vanish
        self.put(stmt="s:12", feed="a:10 b:14")
        self.assertEqual(len(self.shown()), 1)

    def test_a_copy_does_not_stay_because_of_its_neighbours(self):
        self.put(stmt="s:8 t:12", feed="a:10 b:12")
        self.assertEqual(self.shown(), [])

    def test_the_nearest_dates_win(self):
        self.put(stmt="s:10 t:14", feed="a:10 b:12 c:14")
        self.assertEqual(self.shown(), ["b"])

    def test_the_same_name_decides_between_equal_dates(self):
        self.stmt_row("s", "conto", "2030-01-10", -3.0, "Caffe Prova")
        self.feed_row("a", "conto", "2030-01-10", -3.0, "Libri Prova")
        self.feed_row("b", "conto", "2030-01-10", -3.0, "Caffe Prova")
        self.assertEqual(self.shown(), ["a"])

    def test_other_products_amounts_and_dates_are_not_copies(self):
        self.put(stmt="s:10")
        self.put(feed="far:13 near:12")
        self.put(feed="pocket:10", product="pocket")
        self.put(feed="cent:10", amount=-3.01)
        self.put(feed="refund:10", amount=3.0)
        self.assertEqual(self.shown(), ["cent", "far", "pocket", "refund"])

    def test_the_same_id_comes_first(self):
        # "x" is on both sides, and "a" is nearer to it
        self.put(stmt="x:10", feed="a:10 x:12")
        self.assertEqual(self.shown(), ["a"])

    def test_after_the_close_only_the_same_id_is_a_copy(self):
        self.put(stmt="s:31 x:30", amount=-3.0)
        self.feed_row("x", "conto", "2030-02-04", -3.0)
        self.feed_row("new", "conto", "2030-02-01", -3.0)
        self.assertEqual(self.shown(), ["new"])

    def test_a_row_marked_duplicate_takes_only_the_row_it_names(self):
        for note, left in (("duplicato di s:conto", ["b"]), (None, []), ("duplicato di altro:conto", [])):
            with self.subTest(note):
                self.sql("DELETE FROM fact_feed")
                self.sql("DELETE FROM fact_stmt")
                self.put(stmt="s:10", feed="b:10")
                self.feed_row("a", "conto", "2030-01-10", -3.0, bucket="duplicate", note=note)
                self.assertEqual(self.shown(), left)

    def test_a_statement_row_marked_duplicate_hides_nothing(self):
        self.stmt_row("s", "conto", "2030-01-10", -3.0, bucket="duplicate")
        self.put(feed="a:10")
        self.assertEqual(self.shown(), ["a"])

    def test_pairs_are_the_most_and_then_the_nearest(self):
        def best(stmt, feed):
            """Every one-to-one choice, tried one by one."""
            if not stmt:
                return 0, 0
            found = [best(stmt[1:], feed)]
            for i, day in enumerate(feed):
                if abs(day - stmt[0]) <= 2:
                    n, near = best(stmt[1:], feed[:i] + feed[i + 1:])
                    found.append((n + 1, near - abs(day - stmt[0])))
            return max(found)

        rng = random.Random(20301)
        for _ in range(300):
            stmt, feed = (sorted(rng.randrange(9) for _ in range(rng.randrange(5))) for _ in "sf")
            rows = [[{"id": f"{side}{i}", "day": day, "merchant_key": rng.choice("xy")}
                     for i, day in enumerate(days)] for side, days in (("s", stmt), ("f", feed))]
            day = {r["id"]: r["day"] for side in rows for r in side}
            pairs = self.ledger.pair_up(*rows)
            with self.subTest(stmt=stmt, feed=feed):
                self.assertEqual(len(set(pairs.values())), len(pairs))
                apart = [abs(day[f] - day[s]) for f, s in pairs.items()]
                self.assertLessEqual(max(apart, default=0), 2)
                self.assertEqual((len(pairs), -sum(apart)), best(stmt, feed))

    def test_reconcile_lists_what_has_no_copy_and_guesses_nothing(self):
        self.put(stmt="s:10", feed="a:10 b:10")
        evidence, = json.loads(self.ok("reconcile"))
        self.assertEqual([r["id"] for r in evidence["unmatched"]], ["b:conto"])
        self.assertEqual(evidence["extra_from_bank"], 1)
        self.assertEqual(evidence["likely_duplicates"], [])

    def test_link_refuses_what_would_lose_a_movement(self):
        self.put(stmt="s:10 free:20", feed="a:10 b:10")
        self.stmt_row("dead", "conto", "2030-01-10", -3.0, bucket="duplicate")
        before = self.dump("fact_feed")
        for api, statement, why in (("b:conto", "nessuna:conto", "non trovata"), ("b:conto", "dead:conto", "non trovata"),
                                    ("b:conto", "s:conto", "a:conto"), ("a:conto", "free:conto", "a:conto"),
                                    ("s:conto", "free:conto", "s:conto")):
            with self.subTest(api=api, statement=statement):
                code, _, err = self.cli("reconcile-link", api, statement)
                self.assertEqual(code, 1)
                self.assertIn(why, err)
                self.assertEqual(self.dump("fact_feed"), before)
        self.ok("reconcile-link", "b:conto", "free:conto")
        self.assertEqual(self.shown(), [])
        # that row is taken now, by a decision instead of a date
        self.put(feed="c:20")
        self.assertEqual(self.shown(), ["c"])
        self.assertEqual(self.cli("reconcile-link", "c:conto", "free:conto")[0], 1)

    def test_an_older_database_is_paired_at_the_first_command(self):
        self.put(stmt="s:12", feed="a:10 b:14")
        self.sql("DROP TABLE feed_match")
        self.sql("DROP VIEW txn")
        self.sql(OLD_VIEW)
        self.assertEqual(self.shown(), ["b"])

    def test_new_keys_can_change_which_row_is_the_copy(self):
        self.stmt_row("s", "conto", "2030-01-10", -3.0, "Caffe Prova")
        self.feed_row("a", "conto", "2030-01-10", -3.0, "Libri Prova")
        self.feed_row("b", "conto", "2030-01-10", -3.0, "Caffe Prova")
        self.sql("UPDATE fact_stmt SET merchant_key='libri prova'")
        self.assertEqual(self.shown(), ["b"])
        self.ok("rekey")
        self.assertEqual(self.shown(), ["a"])

    def test_a_change_made_by_hand_is_seen_at_the_next_command(self):
        self.put(stmt="s:10", feed="a:10")
        self.assertEqual(self.shown(), [])
        before = self.db.read_bytes()
        self.assertEqual(self.shown(), [])
        self.assertEqual(self.db.read_bytes(), before)  # nothing to update, nothing written
        self.sql("DELETE FROM fact_stmt")
        self.assertEqual(self.shown(), ["a"])


class Bank:
    """Stands in for the bank's API: balances and pages of transactions, per account."""

    def __init__(self):
        self.balances = {"u-conto": 100.0, "u-risparmio": 0.0}
        self.pages = {}

    def get(self, path):
        uid, what = re.match(r"/accounts/([^/]+)/(\w+)", path).groups()
        if what == "balances":
            value = self.balances[uid]
            if isinstance(value, Exception):
                raise value
            if value is None:
                return {"balances": [{"balance_type": "XPCD", "balance_amount": {"amount": "1.00"}}]}
            return {"balances": [{"balance_type": "ITAV", "balance_amount": {
                "amount": f"{value:.2f}", "currency": "EUR"}}]}
        pages = self.pages.get(uid, [[]])
        at = int((re.search(r"continuation_key=(\d+)", path) or [0, 0])[1])
        answer = {"transactions": pages[at]}
        if at + 1 < len(pages):
            answer["continuation_key"] = str(at + 1)
        return answer


def movement(ref, amount, name="Emporio Prova", status="BOOK", **dates):
    return {"entry_reference": ref, "status": status, **dates,
            "transaction_amount": {"amount": f"{abs(amount):.2f}", "currency": "EUR"},
            "credit_debit_indicator": "DBIT" if amount < 0 else "CRDT",
            "creditor": {"name": name}}


class BankCase(LedgerCase):
    accounts = [("u-conto", "CACC")]
    days_left = 90

    def setUp(self):
        super().setUp()
        self.new_db()
        self.bank = Bank()
        self.ledger._eb_get = self.bank.get
        home = self.home / ".hermes" / "enablebanking"
        home.mkdir()
        until = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
            days=self.days_left, hours=1)
        (home / "session.json").write_text(json.dumps({
            "access": {"valid_until": until.isoformat()},
            "accounts": [{"uid": uid, "cash_account_type": kind, "name": "Persona Inventata",
                          "currency": "EUR", "account_id": {"iban": "XX00INVENTATO0000"}}
                         for uid, kind in self.accounts]}))


class BankSyncTest(BankCase):
    def test_a_good_sync_stores_rows_and_balance(self):
        self.bank.pages["u-conto"] = [[movement("m1", -9.5, booking_date="2030-03-18")]]
        self.ok("bank-sync")
        self.assertEqual(self.sql("SELECT id, date, amount, note FROM fact_feed"),
                         [("m1:conto", "2030-03-18", -9.5, None)])
        self.assertEqual(self.sql("SELECT balance, balance_source FROM account"), [(100.0, "api")])

    def test_a_copy_of_a_statement_row_is_not_a_second_movement(self):
        self.statement("2030-03-01", "2030-03-18", {"conto": (100, 9.5, 0, 90.5)})
        self.stmt_row("s", "conto", "2030-03-17", -9.5)
        self.bank.pages["u-conto"] = [[movement(ref, -9.5, booking_date="2030-03-18") for ref in ("m1", "m2")]]
        self.ok("bank-sync")
        self.assertEqual(self.sql("SELECT id FROM txn ORDER BY id"), [("m2:conto",), ("s:conto",)])

    def test_a_failed_balance_keeps_the_old_one_and_still_saves_the_rows(self):
        self.ok("bank-sync")
        self.sql("UPDATE account SET updated_at='2030-03-13T08:30:00+01:00'")
        before = self.dump("account")
        for failure in (OSError("HTTP Error 503"), None):      # no answer, no usable answer
            with self.subTest(failure=failure):
                self.bank.balances["u-conto"] = failure
                ref = f"m-{failure}"
                self.bank.pages["u-conto"] = [[movement(ref, -9.5, booking_date="2030-03-18")]]
                code, out, err = self.cli("bank-sync")
                self.assertEqual(code, 1)
                self.assertIn("saldo CACC", err)
                self.assertIn('"balance": 100.0', out)
                self.assertEqual(self.dump("account"), before)
                self.assertEqual(self.sql("SELECT COUNT(*) FROM fact_feed WHERE id=?",
                                          (f"{ref}:conto",)), [(1,)])

    def test_a_balance_never_received_is_not_shown_as_zero(self):
        self.bank.balances["u-conto"] = OSError("HTTP Error 503")
        self.bank.pages["u-conto"] = [[movement("m1", -9.5, booking_date="2030-03-18")]]
        self.assertEqual(self.cli("bank-sync")[0], 1)
        self.ok("report")
        accounts = (self.dir / "dashboard.html").read_text().split("<h2>Conti</h2>")[1]
        self.assertIn("non disponibile", accounts.split("</table>")[0])
        self.assertNotIn("€ 0,00", accounts.split("</table>")[0])

    def test_pages_left_behind_are_reported(self):
        pages = [[movement(f"p{i}", -1.0 - i, booking_date="2030-03-18")] for i in range(11)]
        self.bank.pages["u-conto"] = pages
        code, _, err = self.cli("bank-sync")
        self.assertEqual(code, 1)
        self.assertIn("movimenti CACC", err)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM fact_feed"), [(10,)])
        self.bank.pages["u-conto"] = pages[:10]
        self.ok("bank-sync")

    def test_a_row_without_booking_date_gets_the_best_date_known(self):
        self.bank.pages["u-conto"] = [[
            movement("v", -1.0, status="PDNG", value_date="2030-03-17",
                     transaction_date="2030-03-16"),
            movement("t", -2.0, status="PDNG", transaction_date="2030-03-15"),
            movement("n", -3.0, status="PDNG")]]
        self.assertEqual(json.loads(self.ok("bank-sync"))["provisional_dates"], 3)
        rows = {i: (day, note) for i, day, note in
                self.sql("SELECT id, date, note FROM fact_feed")}
        self.assertEqual({i: day for i, (day, _) in rows.items()},
                         {"v:conto": "2030-03-17", "t:conto": "2030-03-15",
                          "n:conto": "2030-03-20"})
        self.assertTrue(all("provvisoria" in note for _, note in rows.values()), rows)
        # once booked, the real date replaces the provisional one, and only that one
        self.sql("UPDATE fact_feed SET note='duplicato di x' WHERE id='t:conto'")
        self.bank.pages["u-conto"] = [[movement(i, -1.0, booking_date="2030-03-19")
                                       for i in "vt"]]
        self.ok("bank-sync")
        self.assertEqual(self.sql("SELECT id, date, note FROM fact_feed WHERE id<>'n:conto'"
                                  " ORDER BY id"),
                         [("t:conto", "2030-03-15", "duplicato di x"),
                          ("v:conto", "2030-03-19", None)])


class ConsentTest(BankCase):
    days_left = 5

    def test_a_consent_near_its_end_does_not_call_the_root_only_notifier(self):
        refused = PermissionError(13, "Permission denied: /usr/local/sbin/hermes-notify")
        with mock.patch("subprocess.run", side_effect=refused):
            self.assertEqual(json.loads(self.ok("bank-sync"))["days_left"], 5)


class ReportTest(LedgerCase):
    def setUp(self):
        super().setUp()
        self.new_db()

    def page(self, name="dashboard.html"):
        return (self.dir / name).read_text(encoding="utf-8")

    def average(self, name="dashboard.html"):
        """(amount, days) as printed in the "Media al giorno" box."""
        box = self.page(name).split("Media al giorno")[1]
        amount = re.search(r"€ ([\d.,]+)", box).group(1)
        return amount, int(re.search(r"su (\d+) giorni", box).group(1))

    def test_average_counts_the_days_only_the_feed_covers(self):
        # a 3-day statement, then the feed up to the 20th: 200 over 20 days, not over 3
        self.statement("2030-03-01", "2030-03-03", {"conto": (300, 20, 0, 280)}, partial=1)
        self.stmt_row("a", "conto", "2030-03-02", -20.0)
        self.feed_row("b", "conto", "2030-03-10", -180.0, "Libri Prova")
        self.account("CACC", 100.0, updated="2030-03-20T08:30:00+01:00")
        self.ok("report")
        self.assertEqual(self.average(), ("10,00", 20))
        self.assertEqual(self.average("dashboard-2030-03.html"), ("10,00", 20))

    def test_average_per_month_uses_that_month_only(self):
        self.statement("2030-01-31", "2030-02-02", {"conto": (300, 28, 0, 272)}, partial=1)
        self.stmt_row("a", "conto", "2030-02-01", -28.0)
        self.feed_row("b", "conto", "2030-03-05", -50.0, "Libri Prova")
        self.account("CACC", 100.0, updated="2030-03-10T08:30:00+01:00")
        self.ok("report")
        self.assertEqual(self.average("dashboard-2030-02.html"), ("1,00", 28))
        self.assertEqual(self.average("dashboard-2030-03.html"), ("5,00", 10))
        self.assertEqual(self.average(), ("2,00", 39))      # 31/1 to 10/3

    def test_average_never_counts_days_to_come(self):
        self.statement("2030-03-01", "2030-03-31", {"conto": (300, 20, 0, 280)})
        self.stmt_row("a", "conto", "2030-03-02", -20.0)
        self.feed_row("b", "conto", "2030-04-02", -180.0, "Libri Prova")      # value date ahead
        self.ok("report")
        self.assertEqual(self.average("dashboard-2030-03.html"), ("1,00", 20))

    def test_average_with_statements_only(self):
        self.statement("2030-01-01", "2030-01-10", {"conto": (300, 20, 0, 280)}, partial=1)
        self.stmt_row("a", "conto", "2030-01-02", -20.0)
        self.ok("report")
        self.assertEqual(self.average(), ("2,00", 10))

    def test_a_month_goes_to_its_own_file(self):
        self.stmt_row("a", "conto", "2030-01-02", -20.0)
        self.stmt_row("b", "conto", "2030-02-02", -20.0)
        self.ok("report")
        whole = self.page()
        out = json.loads(self.ok("report", "--month", "2030-01"))
        self.assertEqual(out["dashboard"], str(self.dir / "dashboard-2030-01.html"))
        self.assertEqual(self.page(), whole)
        self.assertIn("gennaio 2030", self.page("dashboard-2030-01.html"))

    def test_out_still_decides_the_file(self):
        self.stmt_row("a", "conto", "2030-01-02", -20.0)
        target = self.home / "altrove.html"
        self.ok("report", "--month", "2030-01", "--out", target)
        self.assertIn("gennaio 2030", target.read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "dashboard-2030-01.html").exists())

    def test_a_month_that_is_not_a_month_is_refused(self):
        for month in ("gennaio", "2030-13", "../2030-01"):
            with self.subTest(month):
                self.assertEqual(self.cli("report", "--month", month)[0], 1)


class CategoryTest(LedgerCase):
    def setUp(self):
        super().setUp()
        self.new_db()

    def categories(self):
        return {r["id"].split(":")[0]: r["category"] for r in
                json.loads(self.ok("query", "SELECT id, category FROM txn"))}

    def test_other_flows_show_their_own_category(self):
        for table in ("fact_stmt", "fact_feed"):
            for bucket, category in (("income", "Entrate"), ("transfer", "Trasferimenti"),
                                     ("internal", "Trasferimenti"), ("refund", "Rimborsi")):
                # the first row of a merchant was stored with its category, the later ones
                # with the merchant's default
                for n, stored in enumerate((category, "Da classificare")):
                    with self.subTest(table=table, bucket=bucket, stored=stored):
                        ref = f"{table}-{bucket}-{n}"
                        self.row(table, ref, "conto", "2030-01-05", 10.0 + n, f"Nome {bucket}",
                                 bucket=bucket, category=stored)
                        self.assertEqual(self.categories()[ref], category)

    def test_a_merchant_category_someone_chose_still_wins(self):
        self.stmt_row("g", "conto", "2030-01-05", -10.0, "Persona Prova", bucket="transfer",
                      category="Trasferimenti", merchant="Regali")
        self.assertEqual(self.categories(), {"g": "Regali"})

    def test_purchases_do_not_change(self):
        # a label removed from the merchant must not come back from the row
        self.stmt_row("a", "conto", "2030-01-05", -10.0, "Uno Prova", category="Spesa")
        self.stmt_row("b", "conto", "2030-01-05", -11.0, "Due Prova", merchant="Salute")
        self.feed_row("c", "conto", "2030-02-05", -12.0, "Uno Prova", category="Spesa")
        self.assertEqual(self.categories(),
                         {"a": "Da classificare", "b": "Salute", "c": "Da classificare"})


class NameRulesTest(LedgerCase):
    def test_internal_words_do_not_match_inside_other_words(self):
        for name in ("Supermercato Eurospin", "Prosciutto Contorno Prova", "Laptop Upgrade"):
            with self.subTest(name):
                self.assertEqual(self.ledger.bucket_for(-10.0, name), "purchase")
        for name in ("To EUR", "Bonifico to EUR", "Scambio from EUR", "From Conto potenziato",
                     "Giro to conto 12", "Top up", "Conto deposito"):
            with self.subTest(name):
                self.assertEqual(self.ledger.bucket_for(-10.0, name), "internal")

    def test_a_chain_is_not_found_inside_another_word(self):
        for name, expected in {
                "Caffe Espresso": "Bar e ristoranti", "Accessori Prova": "", "Insieme Prova": "",
                "Vipera Giochi": "", "Garibaldi 12": "", "Autodisciplina Prova": "",
                "Assisana Tessuti": "", "Cecchini Studio": "", "Scoop Prova": "",
                "Asigmatica Prova": "", "Sereni Prova": "", "Okapi Giochi": "",
                "Vitalogia Prova": "", "Catacomba Prova": "", "Esuberanza Danza": "",
                "Zanzara Prova": "", "Rimango Qui": "", "Antemurale Prova": "",
                "Nairobi Prova": "", "Fabbrico Centro": "", "Casa del Surgelato": ""}.items():
            with self.subTest(name):
                self.assertEqual(self.ledger.literal_category(name), expected)

    def test_the_chains_themselves_are_still_found(self):
        for category, names in {
                "Spesa": ["Conad City", "Coop", "Unicoop Prova", "Ipercoop", "Iper", "In's Mercato",
                          "INS 0123", "Aldi", "ALDI1234", "Sigma", "Todis", "Sisa", "Cecchi",
                          "Penny Market", "Pam Local", "Pim", "Bennet", "Famila", "Tigros"],
                "Trasporti": ["Eni Station", "ENI4567", "Esso", "ESSO 1234", "Q8 Easy", "Q8easy",
                              "IP", "Api", "Tamoil", "Italo", "Uber *Trip", "Atac", "Radiotaxi"],
                "Abbigliamento": ["Zara", "H&M", "HM", "Mango", "Temu.com", "Shein"],
                "Casa e arredamento": ["Ikea", "Bricocenter", "Obi", "Leroy Merlin"],
                "Elettronica": ["Unieuro", "Comet"], "Bar e ristoranti": ["Gelato Prova"]}.items():
            for name in names:
                with self.subTest(name):
                    self.assertEqual(self.ledger.literal_category(name), category)


class EnrichTest(LedgerCase):
    """The weekly job searches a few merchants at a time: every one gets its turn."""

    def setUp(self):
        super().setUp()
        self.new_db()
        for n, name in enumerate(("Alfa", "Beta", "Gamma", "Delta")):
            self.stmt_row(name, "conto", "2030-01-05", -40.0 + n, f"{name} Prova")
        self.broken = set()
        self.ledger.search_web = lambda query, limit=5: (
            [{"error": "tavily: quota"}] if query in self.broken
            else [] if query.startswith("Gamma") else [{"title": f"{query}, un sito", "url": "u", "snippet": "s"}])

    def enrich(self, limit=2):
        return [row["key"].split()[0].title() for row in json.loads(self.ok("enrich", "--limit", limit))]

    def on(self, day):
        self.ledger.date = type("Day", (datetime.date,), {"today": classmethod(lambda cls: day)})

    def test_the_whole_queue_gets_its_turn(self):
        weeks = [datetime.date(2030, 3, 4 + 7 * n) for n in range(3)]
        for day, found in zip(weeks, (["Alfa", "Beta"], ["Gamma", "Delta"], ["Alfa", "Beta"])):
            self.on(day)
            self.assertEqual(self.enrich(), found)
        # a merchant never searched goes first, however small
        self.stmt_row("Epsilon", "conto", "2030-01-06", -1.0, "Epsilon Prova")
        self.assertEqual(self.enrich(), ["Epsilon", "Gamma"])

    def test_a_search_that_failed_does_not_count(self):
        self.broken = {"Alfa Prova", "Beta Prova"}
        self.assertEqual(self.enrich(), ["Alfa", "Beta"])
        self.broken = set()
        self.assertEqual(self.enrich(), ["Alfa", "Beta"])
        self.assertEqual(self.enrich(), ["Gamma", "Delta"])
        # no result is an answer too
        self.assertEqual(self.sql("SELECT COUNT(*) FROM merchant WHERE searched_at='2030-03-20'"), [(4,)])

    def test_searched_is_not_asked(self):
        self.enrich()
        for command in (("pending",), ("pending", "--new")):
            rows = json.loads(self.ok(*command))
            self.assertEqual([(r["name"].split()[0], r["searched_at"]) for r in rows],
                             [("Alfa", "2030-03-20"), ("Beta", "2030-03-20"), ("Gamma", None), ("Delta", None)])
        self.ok("mark-asked", "gamma prova")
        self.assertEqual(self.enrich(), ["Delta", "Alfa"])

    def test_an_undone_classification_is_searched_again_first(self):
        self.enrich(4)
        self.ok("classify", "--key", "delta prova", "--category", "Svago", "--by", "agent")
        self.ok("classify", "--key", "gamma prova", "--category", "Svago")
        self.ok("unclassify", "--by", "agent")
        self.assertEqual(self.enrich(1), ["Delta"])
        self.ok("unclassify", "--key", "gamma prova")
        self.assertEqual(self.enrich(1), ["Gamma"])

    def test_a_new_key_keeps_the_date_of_the_search(self):
        self.enrich(4)
        self.sql("UPDATE fact_stmt SET merchant_key='x ' || merchant_key")
        self.sql("UPDATE merchant SET key='x ' || key")
        self.ok("rekey")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM merchant WHERE searched_at IS NOT NULL"), [(4,)])

    def test_a_database_from_before_gets_the_column(self):
        self.ok("mark-asked", "alfa prova")
        self.sql("ALTER TABLE merchant DROP COLUMN searched_at")
        before = self.dump("fact_stmt")
        self.assertEqual(len(json.loads(self.ok("pending"))), 4)
        self.assertEqual(self.dump("fact_stmt"), before)
        self.assertEqual(self.sql("SELECT key, asked_at, searched_at FROM merchant WHERE asked_at<>''"),
                         [("alfa prova", "2030-03-20", None)])


class PolicyTest(LedgerCase):
    """The classification policy of AGENTS.md, through the commands that apply it."""

    def test_what_the_name_alone_decides(self):
        policy = {
            # tobacco wins over the bar rule, wherever the word sits
            "Smoking": ["Tabaccheria Prova", "Tabacchi Prova", "Bar Tabacchi Prova",
                        "Tabaccheria Bar Prova", "Caffe Tabacchi Prova"],
            # payment methods, not shops
            "Pagamenti a rate": ["PayPal *Paga in 3 rate", "Klarna", "Scalapay"],
            "Contanti": ["Prelievo contanti"],
            "Bar e ristoranti": ["Bar Prova"],
            "Spesa": ["Conad", "Lidl", "Macelleria Prova"], "Trasporti": ["Eni", "Trenitalia"],
            "Salute": ["Farmacia Prova"], "Viaggi": ["Hotel Prova"],
            # the subscription is not the shop
            "Abbonamenti": ["Netflix", "Amazon Prime"],
            "Shopping": ["Amazon", "Ferramenta Prova"], "Abbigliamento": ["Zara"],
            "Casa e arredamento": ["Ikea", "Brico Prova", "Fai da te Prova"],
            "Elettronica": ["Unieuro"],
            # no evidence, no category
            "Da classificare": ["Bottega Prova"]}
        self.new_db()
        for name in sum(policy.values(), []):
            self.stmt_row(name, "conto", "2030-01-05", -1.0, name)
        self.ok("literals")
        found = dict(self.sql("SELECT name, category FROM merchant"))
        self.assertEqual(found, {n: c for c, names in policy.items() for n in names})

    def test_what_the_ateco_code_decides(self):
        self.new_db()
        self.stmt_row("a", "conto", "2030-01-05", -1.0, "Bottega Prova")
        for code, category in {"47.26": "Smoking", "47.26.00": "Smoking", "47.11": "Spesa",
                               "47.21": "Spesa", "47.29": "Spesa", "47.19": "Shopping",
                               # a shop with a category of its own, then the rest of its group
                               "47.30": "Trasporti", "47.41": "Elettronica", "47.43.00": "Elettronica",
                               "47.54": "Elettronica", "47.59.10": "Casa e arredamento",
                               "47.52": "Shopping", "47.5": "Shopping",
                               "47.71.10": "Abbigliamento", "47.72": "Abbigliamento",
                               "47.73": "Salute", "47.78": "Shopping", "47.7": "Shopping",
                               "47.": "Shopping",  # retail, and nothing more is known
                               "56.30": "Bar e ristoranti"}.items():
            with self.subTest(code):
                self.ok("classify", "--key", "bottega prova", "--ateco", code)
                self.assertEqual(self.sql("SELECT category FROM merchant"), [(category,)])
        # a code nobody mapped is not a reason to guess
        self.assertEqual(self.cli("classify", "--key", "bottega prova", "--ateco", "01.11")[0], 1)
        self.assertEqual(self.sql("SELECT category FROM merchant"), [("Bar e ristoranti",)])

    def test_nights_out_are_a_category_of_their_own(self):
        self.new_db()
        self.stmt_row("a", "conto", "2030-01-05", -1.0, "Bottega Prova")
        self.ok("classify", "--key", "bottega prova", "--category", "Aperitivi e serate")
        self.assertEqual(self.sql("SELECT category FROM merchant"), [("Aperitivi e serate",)])


STATEMENT = """
Riepilogo del saldo
Conto (conto corrente)          100,00 €     80,00 €     250,00 €     270,00 €
{summary}
Totale                          100,00 €     80,00 €     250,00 €     270,00 €
Il saldo sul tuo estratto

Transazioni del conto dal giorno 1 gennaio 2030 al giorno 31 gennaio 2030
Data            Descrizione          Denaro in uscita    Denaro in entrata    Saldo
5 gen 2030      Ditta Prova                              250,00 €             350,00 €
                ID transazione: 00000000-0000-4000-8000-000000000001
12 gen 2030     Emporio Prova        50,00 €                                  300,00 €
                ID transazione: 00000000-0000-4000-8000-000000000002
20 gen 2030     Calzature Prova      30,00 €                                  270,00 €
                ID transazione: 00000000-0000-4000-8000-000000000003

Transazioni dei Pocket dal giorno 1 gennaio 2030 al giorno 31 gennaio 2030
Data            Descrizione          Denaro in uscita    Denaro in entrata    Saldo
8 gen 2030      Pocket Prova                             40,00 €              40,00 €
                ID transazione: 00000000-0000-4000-8000-000000000004
9 gen 2030      Pocket Prova                             5,00 €               45,00 €
                ID transazione: 00000000-0000-4000-8000-000000000005
"""


class PdfCase(LedgerCase):
    """Real parser, fake `pdftotext`: a "PDF" here is its own text."""

    def setUp(self):
        super().setUp()
        tools = self.home / "bin"
        tools.mkdir()
        (tools / "pdftotext").write_text('#!/bin/sh\ncat "$2"\n')
        (tools / "pdftotext").chmod(0o755)
        path = mock.patch.dict(os.environ, {"PATH": f"{tools}:{os.environ['PATH']}"})
        path.start()
        self.addCleanup(path.stop)
        self.pdf = self.home / "estratto.pdf"

    def ingest_text(self, text):
        self.pdf.write_text(text, encoding="utf-8")
        return json.loads(self.ok("ingest", self.pdf))[0]


# What an older parser left behind the UUID: the page text that followed it, colons included.
GLUED = " Segnala carta: scansiona il codice. Cambio 1,00 € = 1,08 $ Pagina 3 di 9 100% _"


class IngestTest(PdfCase):
    def ingest(self, summary):
        return self.ingest_text(STATEMENT.format(summary=summary))

    def test_a_complete_statement_reconciles(self):
        result = self.ingest("Pocket personali e di gruppo  0,00 €  0,00 €  45,00 €  45,00 €")
        self.assertEqual((result["reconciled"], result["rows"], result["problems"]),
                         (True, 5, []))
        self.assertTrue(result["archive"]["ok"])

    def test_a_row_stored_with_text_glued_to_its_id_is_already_there(self):
        self.new_db()
        self.stmt_row("00000000-0000-4000-8000-000000000004" + GLUED, "pocket", "2030-01-08",
                      40.0, "Pocket Prova", bucket="internal", sid="s0")
        # the other leg of a transfer has the same UUID and is another row
        self.stmt_row("00000000-0000-4000-8000-000000000005" + GLUED, "conto", "2029-12-31",
                      -5.0, "Pocket Prova", bucket="internal", sid="s0")
        result = self.ingest("Pocket personali e di gruppo  0,00 €  0,00 €  45,00 €  45,00 €")
        self.assertEqual((result["reconciled"], result["rows"], result["already_present"]),
                         (True, 4, 1))
        self.assertTrue(result["archive"]["ok"], result["archive"])
        self.assertEqual(self.sql("SELECT amount FROM txn WHERE product='pocket' ORDER BY amount"),
                         [(5.0,), (40.0,)])

    def test_a_product_missing_from_the_summary_is_a_problem(self):
        result = self.ingest("")
        self.assertFalse(result["reconciled"])
        self.assertEqual(len(result["problems"]), 1)
        self.assertIn("pocket: manca dal riepilogo", result["problems"][0])
        self.assertIn("2030-01-08", result["problems"][0])
        self.assertIn("estratto: NON quadra", self.ok("check"))


class IngestAfterTheBankTest(PdfCase):
    def test_the_archive_is_checked_against_the_new_pairs(self):
        # the bank was there first: its rows become copies in the same run that stores the statement
        self.new_db()
        self.feed_row("f1", "conto", "2030-01-12", -50.0, "Emporio Prova")
        self.feed_row("f2", "conto", "2030-01-21", -30.0, "Calzature Prova")
        self.account("CACC", 270.0)
        result = self.ingest_text(STATEMENT.format(
            summary="Pocket personali e di gruppo  0,00 €  0,00 €  45,00 €  45,00 €"))
        self.assertTrue(result["archive"]["ok"], result["archive"])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM txn WHERE statement_id='bank'"), [(0,)])


class RekeyTest(LedgerCase):
    def test_keys_are_recomputed_on_both_sources(self):
        self.new_db()
        self.stmt_row("a", "conto", "2030-01-05", -10.0, "Emporio Prova", merchant="Shopping")
        self.stmt_row("d", "conto", "2030-01-06", -11.0, "Doppio Prova", bucket="duplicate")
        self.feed_row("a", "conto", "2030-01-05", -10.0, "Emporio Prova")     # hidden twin
        self.feed_row("b", "conto", "2030-03-05", -12.0, "Libri Prova")
        rows = self.dump("fact_stmt", "fact_feed")
        # keys as an older normaliser left them, the category attached to the old one
        for table in ("fact_stmt", "fact_feed"):
            self.sql(f"UPDATE {table} SET merchant_key='x ' || merchant_key")
        self.sql("UPDATE merchant SET key='x ' || key")
        self.assertIn("rekey: 4 righe", self.ok("rekey"))
        self.assertEqual(self.dump("fact_stmt", "fact_feed"), rows)
        self.assertEqual(self.sql("SELECT key, category FROM merchant ORDER BY key"),
                         [("doppio prova", "Da classificare"), ("emporio prova", "Shopping"),
                          ("libri prova", "Da classificare")])
        self.assertIn("rekey: 0 righe", self.ok("rekey"))


if __name__ == "__main__":
    unittest.main()
