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
        self.assertIn("covered_until", stored)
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

    def test_a_derived_balance_never_verifies_itself(self):
        lines = [l for l in self.ok("check").splitlines() if "deposito" in l]
        self.assertTrue(any("non verificabile" in l for l in lines), lines)
        self.assertFalse(any("verificato" in l for l in lines), lines)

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


if __name__ == "__main__":
    unittest.main()
