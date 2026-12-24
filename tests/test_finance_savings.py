"""The bank's SVGS account is the Pocket, not the deposit: mapping, one-shot repair, dashboard.

The database below has the shape found on the box, with invented rows and amounts.
"""

import hashlib
import json
import re

import test_finance_ledger as base

FEED = [("p1", "2030-01-03", 10.0), ("p2", "2030-01-08", -15.0), ("p3", "2030-01-12", 20.0),
        ("p4", "2030-01-15", -5.0), ("p5", "2030-01-20", -40.0), ("p6", "2030-01-25", 10.0),
        ("p7", "2030-02-04", -12.0), ("p8", "2030-02-11", -18.0)]
IN_STATEMENT = FEED[:6]
DERIVED = "derivato: chiusura 2030-01-31 + movimenti successivi"
TABLES = ("fact_stmt", "fact_feed", "account", "merchant", "statement", "product_cover", "period",
          "txn_v1")


class SavingsCase(base.BankCase):
    accounts = [("u-conto", "CACC"), ("u-risparmio", "SVGS")]

    def setUp(self):
        super().setUp()
        self.bank.balances = {"u-conto": 80.0, "u-risparmio": 0.0}
        self.statement("2030-01-01", "2030-01-31", {
            "conto": (100, 20, 0, 80), "pocket": (50, 60, 40, 30), "deposito": (500, 0, 2, 502)})
        self.stmt_row("c1", "conto", "2030-01-10", -20.0)
        self.stmt_row("d1", "deposito", "2030-01-31", 2.0, "Interessi", bucket="internal")
        for ref, day, amount in IN_STATEMENT:
            self.stmt_row(ref, "pocket", day, amount, "Pocket", category="Trasferimenti",
                          bucket="duplicate" if ref == "p6" else "internal",
                          note="duplicato di p6:deposito" if ref == "p6" else None)
        for ref, day, amount in FEED:
            self.feed_row(ref, "deposito", day, amount, "To EUR", category="Trasferimenti",
                          bucket="duplicate" if ref == "p6" else "internal")
        self.bank_account("u-conto", "CACC", 80.0, "api", None)
        self.bank_account("u-risparmio", "SVGS", 502.0, DERIVED, "Conto potenziato")

    def bank_account(self, uid, kind, balance, source, label):
        self.sql("INSERT INTO account (uid, name, kind, balance, balance_source, label, currency,"
                 " updated_at) VALUES (?,'Persona Inventata',?,?,?,?,'EUR',"
                 " '2030-03-16T08:30:00+01:00')", (uid, kind, balance, source, label))

    def everything(self):
        return self.dump(*TABLES)

    def counts(self, out):
        """The number on each line of the command, by the first word of the line."""
        return {line.split()[0].strip(","): int(re.search(r": (\d+)", line).group(1))
                for line in out.splitlines() if re.search(r": \d+( \(|$)", line)}

    def feed(self):
        return {i: (product, bucket, category) for i, product, bucket, category in
                self.sql("SELECT id, product, bucket, category FROM fact_feed")}

    def accounts_shown(self):
        """The "Conti" table as (name, balance, source)."""
        self.ok("report")
        table = (self.dir / "dashboard.html").read_text(encoding="utf-8")
        table = table.split("<h2>Conti</h2>")[1].split("</table>")[0]
        rows = [re.findall(r"<td[^>]*>(.*?)</td>", r) for r in table.split("<tr>")[2:]]
        return [tuple(r[:3]) for r in rows]


class RemapTest(SavingsCase):
    def test_the_dry_run_counts_and_writes_nothing(self):
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        out = self.ok("remap-savings")
        self.assertEqual(self.counts(out), {"righe": 8, "copie": 0, "estratto": 1, "identificativi": 0,
                                             "etichetta": 1})
        self.assertIn("--apply", out)
        self.assertEqual(hashlib.sha256(self.db.read_bytes()).hexdigest(), before)
        # counts and dates only: no id, no name, no amount
        self.assertIn("2030-02-11", out)
        for private in ("p1", "p6", "EUR", "Pocket", "potenziato", "18.0", "18,0"):
            self.assertNotIn(private, out)

    def test_the_dry_run_leaves_an_old_database_as_it_is(self):
        # the live file had the view of the version before: opening it to count replaced it
        self.sql("DROP VIEW txn")
        self.sql(base.OLD_VIEW)
        self.db.chmod(0o640)
        before = self.db.read_bytes(), self.db.stat(), sorted(self.dir.iterdir())
        trial = self.ok("remap-savings")
        after = self.db.read_bytes(), self.db.stat(), sorted(self.dir.iterdir())
        self.assertEqual(after[0], before[0])
        self.assertEqual((after[1].st_mode, after[1].st_mtime_ns),
                         (before[1].st_mode, before[1].st_mtime_ns))
        self.assertEqual(after[2], before[2])
        # and it still announces what --apply then does
        self.assertEqual(self.counts(self.ok("remap-savings", "--apply")), self.counts(trial))
        self.assertIn("covered_until", self.sql("SELECT sql FROM sqlite_master WHERE name='txn'")[0][0])

    def test_the_dry_run_reads_a_database_without_the_newest_columns(self):
        self.sql("ALTER TABLE account DROP COLUMN label")
        self.assertEqual(self.counts(self.ok("remap-savings"))["righe"], 8)

    def test_without_apply_the_function_rolls_back_on_the_file_too(self):
        # the command works on a copy, which would hide a commit here
        before = self.everything()
        conn = self.ledger.connect(self.db)
        self.addCleanup(conn.close)
        self.assertEqual(self.counts(self.ledger.remap_savings(conn, apply=False))["righe"], 8)
        self.assertEqual(self.everything(), before)

    def test_the_dry_run_creates_no_database(self):
        missing = self.dir / "altrove.db"
        code, _, err = self.cli("remap-savings", "--db", missing)
        self.assertEqual(code, 1)
        self.assertIn("database non leggibile", err)
        self.assertFalse(missing.exists())

    def test_apply_repairs_the_rows_and_nothing_else(self):
        before = self.everything()
        out = self.ok("remap-savings", "--apply")
        self.assertEqual(self.counts(out), {"righe": 8, "copie": 0, "estratto": 1, "identificativi": 0,
                                             "etichetta": 1})
        after = self.everything()
        self.assertEqual(self.feed(), {
            f"{ref}:pocket": ("pocket", "duplicate" if ref == "p6" else "internal",
                              "Trasferimenti") for ref, *_ in FEED})
        self.assertEqual(self.sql("SELECT bucket, note, amount FROM fact_stmt"
                                  " WHERE id='p6:pocket'"), [("internal", None, 10.0)])
        for table in ("merchant", "statement", "product_cover", "period", "txn_v1"):
            self.assertEqual(after[table], before[table], table)
        others = [[r for r in d["fact_stmt"] if r[0] != "p6:pocket"] for d in (before, after)]
        self.assertEqual(*others)

    def test_the_repaired_pocket_reaches_the_balance_of_the_bank(self):
        self.ok("remap-savings", "--apply")
        self.ok("bank-sync")
        self.sql("UPDATE account SET updated_at='2030-03-20T08:30:00+01:00' WHERE uid<>'deposito'")
        out = self.ok("check")
        self.assertIn("pocket: saldo verificato dalla catena (0.00)", out)
        self.assertIn("archivio: quadra", out)

    def test_a_second_run_changes_nothing(self):
        self.ok("remap-savings", "--apply")
        # a name given to the Pocket afterwards is not an old label to move
        self.ok("account-label", "Salvadanaio", "--uid", "u-risparmio")
        after = self.everything()
        out = self.ok("remap-savings", "--apply")
        self.assertIn("niente da fare", out)
        self.assertEqual(self.counts(out), {"righe": 0, "copie": 0, "estratto": 0, "identificativi": 0,
                                             "etichetta": 0})
        self.assertEqual(self.everything(), after)

    def test_the_bucket_follows_the_statement_then_the_name(self):
        self.sql("UPDATE fact_feed SET bucket='income', category='Entrate',"
                 " merchant_raw='Persona Inventata' WHERE id='p1:deposito'")
        self.sql("UPDATE fact_feed SET bucket='purchase', category='Da classificare'"
                 " WHERE id='p7:deposito'")
        self.ok("remap-savings", "--apply")
        self.assertEqual(self.feed()["p1:pocket"], ("pocket", "internal", "Trasferimenti"))
        self.assertEqual(self.feed()["p7:pocket"], ("pocket", "internal", "Trasferimenti"))

    def test_a_collision_keeps_one_copy_and_the_duplicate_mark(self):
        self.feed_row("p7", "pocket", "2030-02-04", -12.0, "To EUR", bucket="internal")
        self.feed_row("p6", "pocket", "2030-01-25", 10.0, "To EUR", bucket="internal")
        out = self.ok("remap-savings", "--apply")
        self.assertEqual(self.counts(out), {"righe": 6, "copie": 2, "estratto": 1, "identificativi": 0,
                                             "etichetta": 1})
        self.assertEqual(sorted(self.feed()), [f"{ref}:pocket" for ref, *_ in FEED])
        self.assertEqual(self.feed()["p7:pocket"][1], "internal")
        self.assertEqual(self.feed()["p6:pocket"][1], "duplicate")

    def test_a_collision_with_another_amount_stops_everything(self):
        self.feed_row("p7", "pocket", "2030-02-04", -99.0, "To EUR", bucket="internal")
        before = self.everything()
        code, _, err = self.cli("remap-savings", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("2030-02-04", err)
        self.assertEqual(self.everything(), before)

    def test_only_a_movement_hidden_on_both_sides_is_restored(self):
        # a duplicate with a visible twin, and one with no twin at all, were real decisions
        self.stmt_row("q1", "pocket", "2030-01-26", 3.0, "Pocket", bucket="duplicate")
        self.feed_row("q1", "pocket", "2030-01-26", 3.0, "Pocket", bucket="internal")
        self.stmt_row("q2", "pocket", "2030-01-27", 4.0, "Pocket", bucket="duplicate")
        self.assertEqual(self.counts(self.ok("remap-savings", "--apply"))["estratto"], 1)
        self.assertEqual(self.sql("SELECT id FROM fact_stmt WHERE bucket='duplicate' ORDER BY id"),
                         [("q1:pocket",), ("q2:pocket",)])

    def test_a_hidden_movement_of_the_main_account_is_restored_too(self):
        for add in (self.stmt_row, self.feed_row):
            add("k1", "conto", "2030-01-14", -6.0, "Persona Prova", bucket="duplicate")
        self.assertEqual(self.counts(self.ok("remap-savings", "--apply"))["estratto"], 2)
        self.assertEqual(json.loads(self.ok("query", "SELECT statement_id, bucket, amount FROM txn"
                                                     " WHERE id='k1:conto'")),
                         [{"statement_id": "s1", "bucket": "purchase", "amount": -6.0}])

    def test_no_label_to_move(self):
        self.sql("UPDATE account SET label=NULL")
        self.assertEqual(self.counts(self.ok("remap-savings", "--apply"))["etichetta"], 0)
        self.assertEqual(self.accounts_shown()[2][0], "Deposito")

    def test_no_other_command_does_it(self):
        before = self.dump("fact_stmt", "fact_feed", "account")
        for command in base.READ_COMMANDS + [("report",), ("reconcile",), ("repair",),
                                             ("literals",)]:
            self.ok(*command)
        self.assertEqual(self.dump("fact_stmt", "fact_feed", "account"), before)


def uuid(n):
    return f"00000000-0000-4000-8000-{n:012d}"


FIRST, LOST, BUYS, DEPOSIT = uuid(1), uuid(2), [uuid(3), uuid(4), uuid(5)], uuid(6)


class GluedIdTest(SavingsCase, base.PdfCase):
    """Two real transfers of 25 one day apart. The second one is in no total: its statement
    row has page text glued to the id, and a person marked both copies duplicate, the bank's
    one as a copy of the FIRST transfer. The deposit side of the statement lists both.
    """

    def setUp(self):
        super().setUp()
        for table in ("fact_stmt", "fact_feed"):           # here the pocket has no lost row
            self.sql(f"UPDATE {table} SET bucket='internal', note=NULL WHERE id LIKE 'p6:%'")
        self.sql("DELETE FROM statement")
        self.statement("2030-01-01", "2030-01-31", {
            "conto": (100, 94, 0, 6), "pocket": (50, 60, 40, 30), "deposito": (500, 0, 52, 552)})
        self.statement("2030-02-01", "2030-02-03", {
            "conto": (6, 0, 0, 6), "pocket": (30, 0, 0, 30), "deposito": (552, 0, 3, 555)},
            sid="s2", partial=1)
        self.sql("UPDATE account SET balance=6 WHERE kind='CACC'")
        self.bank.balances["u-conto"] = 6.0
        name = "Persona Inventata"                         # a name no rule knows as internal
        self.stmt_row(FIRST, "conto", "2030-01-16", -25.0, name, bucket="internal")
        self.stmt_row(LOST + base.GLUED, "conto", "2030-01-17", -25.0, name, bucket="duplicate")
        self.stmt_row(FIRST, "deposito", "2030-01-16", 25.0, name, bucket="internal")
        self.stmt_row(LOST, "deposito", "2030-01-17", 25.0, name, bucket="internal")
        self.feed_row(FIRST, "conto", "2030-01-16", -25.0, name, bucket="internal")
        self.feed_row(LOST, "conto", "2030-01-17", -25.0, name, bucket="duplicate",
                      note=f"duplicato di {FIRST}:conto")
        for n, ref in enumerate(BUYS):                     # these three count once, by the bank
            row = ("conto", f"2030-01-2{n}", -7.0 - n, f"Bottega Prova {'abc'[n]}")
            self.stmt_row(ref + base.GLUED, *row, bucket="duplicate")
            self.feed_row(ref, *row)
        self.stmt_row(DEPOSIT + base.GLUED, "deposito", "2030-02-03", 3.0, "Interessi",
                      bucket="internal", sid="s2")

    def january(self):
        return self.ok("check").split("2030-02-01 ->")[0]

    def purchases(self):
        return [(r["m"], r["v"]) for r in json.loads(self.ok(
            "query", "SELECT substr(date,1,7) m, ROUND(SUM(-amount),2) v FROM txn"
                     " WHERE bucket='purchase' GROUP BY m ORDER BY m"))]

    def test_the_counts_to_expect(self):
        out = self.ok("remap-savings")
        self.assertEqual(self.counts(out), {"righe": 8, "copie": 0, "estratto": 1,
                                            "identificativi": 5, "etichetta": 1})
        self.assertIn("identificativi ripuliti: 5\n", out)
        self.assertNotIn("00000000", out)
        self.assertNotIn("Segnala", out)

    def test_the_gap_closes_and_no_purchase_moves(self):
        self.assertIn("conto: righe del periodo -69.00, l'estratto dice -94.00, "
                      "differenza +25.00", self.january())
        before, untouched = self.purchases(), self.dump("fact_feed")["fact_feed"]
        self.assertEqual(before, [("2030-01", 44.0)])
        self.ok("remap-savings", "--apply")
        self.assertIn("archivio: quadra", self.january())
        self.assertNotIn("differenza", self.january())
        self.assertEqual(self.purchases(), before)
        self.assertEqual(self.sql("SELECT id FROM fact_stmt WHERE bucket='duplicate' ORDER BY id"),
                         [(f"{ref}:conto",) for ref in BUYS])
        self.assertEqual(self.sql("SELECT COUNT(*) FROM fact_stmt WHERE instr(id,'Segnala')"),
                         [(0,)])
        # of the bank's rows on the main account, only the wrong note changes
        after = self.dump("fact_feed")["fact_feed"]
        self.assertEqual([r for r in after if r[2] == "conto" and not r[0].startswith(LOST)],
                         [r for r in untouched if r[2] == "conto" and not r[0].startswith(LOST)])

    def test_the_lost_transfer_is_internal_and_its_bank_copy_points_to_it(self):
        self.assertEqual(self.ledger.bucket_for(-25.0, "Persona Inventata"), "purchase")
        self.ok("remap-savings", "--apply")
        for table, expected in (("fact_stmt", ("internal", None)),
                                ("fact_feed", ("duplicate", f"duplicato di {LOST}:conto"))):
            self.assertEqual(self.sql(f"SELECT bucket, note FROM {table} WHERE id=?",
                                      (f"{LOST}:conto",)), [expected])
        self.assertEqual(json.loads(self.ok("query", "SELECT category, amount FROM txn WHERE"
                                                     f" id='{LOST}:conto'")),
                         [{"category": "Trasferimenti", "amount": -25.0}])

    def test_a_second_run_changes_nothing(self):
        self.ok("remap-savings", "--apply")
        after = self.everything()
        out = self.ok("remap-savings", "--apply")
        self.assertIn("niente da fare", out)
        self.assertEqual(set(self.counts(out).values()), {0})
        self.assertEqual(self.everything(), after)

    def test_the_whole_sequence_ends_with_reconciled_months(self):
        self.ok("reconcile")
        self.assertIn("2030-01  NON riconciliato", self.ok("periods"))
        self.ok("remap-savings", "--apply")
        self.ok("bank-sync")
        # the sync stamps the real clock, while these rows live in 2030
        self.sql("UPDATE account SET updated_at='2030-03-20T08:30:00+01:00' WHERE kind<>'DEPOSITO'")
        self.ok("reconcile")
        for line in self.ok("periods").splitlines():
            self.assertRegex(line, r"^2030-0[12]  riconciliato ")
        self.assertNotIn("differenza", self.ok("check"))

    def test_a_later_statement_does_not_double_the_deposit_row(self):
        page = f"""
Riepilogo del saldo
Deposito                        552,00 €     0,00 €     7,00 €     559,00 €
Il saldo sul tuo estratto

Transazioni deposito dal giorno 1 febbraio 2030 al giorno 28 febbraio 2030
Data            Descrizione          Denaro in uscita    Denaro in entrata    Saldo
3 feb 2030      Interessi                                3,00 €               555,00 €
                ID transazione: {DEPOSIT}
20 feb 2030     Interessi                                4,00 €               559,00 €
                ID transazione: {uuid(7)}
"""
        kept = self.db.read_bytes()
        for steps in (["ingest"], ["remap", "ingest"], ["ingest", "remap"]):
            with self.subTest(steps):
                self.db.write_bytes(kept)
                for step in steps:
                    if step == "remap":
                        self.ok("remap-savings", "--apply")
                    else:
                        result = self.ingest_text(page)
                        self.assertEqual((result["rows"], result["already_present"]), (1, 1))
                self.assertEqual(self.sql("SELECT date, amount FROM txn WHERE product='deposito'"
                                          " AND statement_id<>'bank' AND date>='2030-02-01'"
                                          " ORDER BY date"),
                                 [("2030-02-03", 3.0), ("2030-02-20", 4.0)])

    def test_when_the_clean_id_is_already_there_the_live_row_stays(self):
        for glued, clean in (("internal", "duplicate"), ("duplicate", "internal")):
            ref = uuid(8 if glued == "internal" else 9)
            self.stmt_row(ref + base.GLUED, "deposito", "2030-01-28", 5.0, "Interessi",
                          bucket=glued)
            self.stmt_row(ref, "deposito", "2030-01-28", 5.0, "Interessi", bucket=clean)
        out = self.ok("remap-savings", "--apply")
        self.assertEqual({k: v for k, v in self.counts(out).items() if k in ("copie", "estratto",
                                                                             "identificativi")},
                         {"copie": 2, "estratto": 1, "identificativi": 7})
        self.assertEqual(self.sql("SELECT id, bucket FROM fact_stmt WHERE date='2030-01-28'"
                                  " ORDER BY id"),
                         [(f"{uuid(8)}:deposito", "internal"), (f"{uuid(9)}:deposito", "internal")])

    def test_when_the_clean_id_has_another_amount_nothing_is_written(self):
        self.stmt_row(DEPOSIT, "deposito", "2030-02-03", 3.5, "Interessi", bucket="internal")
        before = self.everything()
        code, out, err = self.cli("remap-savings", "--apply")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("2030-02-03", err)
        self.assertNotIn("00000000", err)
        self.assertEqual(self.everything(), before)

    def test_notes_follow_a_renamed_id(self):
        self.feed_row(uuid(9), "conto", "2030-01-20", -7.0, "Bottega Prova a", bucket="duplicate",
                      note=f"duplicato di {BUYS[0]}{base.GLUED}:conto")
        self.ok("remap-savings", "--apply")
        self.assertEqual(self.sql("SELECT note FROM fact_feed WHERE id=?", (f"{uuid(9)}:conto",)),
                         [(f"duplicato di {BUYS[0]}:conto",)])


class SyncTest(SavingsCase):
    def setUp(self):
        super().setUp()
        self.bank.pages["u-risparmio"] = [[
            base.movement(ref, amount, "To EUR", booking_date=day) for ref, day, amount in FEED]]

    def test_bank_sync_refuses_until_the_repair_is_applied(self):
        before = self.everything()
        self.ledger._eb_get = lambda path: self.fail("the bank was called")
        code, out, err = self.cli("bank-sync")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("remap-savings --apply", err)
        self.assertEqual(self.everything(), before)

    def test_after_the_repair_the_same_rows_are_recognised(self):
        self.ok("remap-savings", "--apply")
        result = json.loads(self.ok("bank-sync"))
        self.assertEqual((result["added"], result["updated"]), (0, 8))
        self.assertEqual(self.sql("SELECT balance, balance_source FROM account"
                                  " WHERE uid='u-risparmio'"), [(0.0, "api")])

    def test_new_rows_of_the_savings_account_are_pocket_rows(self):
        self.ok("remap-savings", "--apply")
        self.bank.pages["u-risparmio"] = [[
            base.movement("p9", 6.0, "To EUR", booking_date="2030-03-18")]]
        self.ok("bank-sync")
        self.assertEqual(self.feed()["p9:pocket"][0], "pocket")


class DepositTest(SavingsCase):
    def test_three_lines_on_the_dashboard(self):
        self.ok("remap-savings", "--apply")
        self.ok("bank-sync")
        self.assertEqual(self.accounts_shown(), [
            ("Operativo", "€ 80,00", "api"), ("Pocket", "€ 0,00", "api"),
            ("Conto potenziato", "€ 502,00", "ultimo estratto, fermo al 2030-01-31")])

    def test_the_old_derived_figure_is_not_shown_as_the_pocket(self):
        # between the repair and the next sync the stored balance is still the deposit's
        self.ok("remap-savings", "--apply")
        name, balance, _ = self.accounts_shown()[1]
        self.assertEqual((name, balance), ("Pocket", "non disponibile"))

    def test_the_deposit_follows_the_last_statement(self):
        self.ok("remap-savings", "--apply")
        self.statement("2030-02-01", "2030-02-28", {"deposito": (502, 0, 3, 505)}, sid="s2")
        self.assertEqual(self.accounts_shown()[2][1:],
                         ("€ 505,00", "ultimo estratto, fermo al 2030-02-28"))

    def test_the_deposit_is_never_a_verified_balance(self):
        self.ok("remap-savings", "--apply")
        # not even if a figure that matches the chain ended up in its row
        for balance in (None, 502.0):
            self.sql("UPDATE account SET balance=?, balance_source='api' WHERE uid='deposito'",
                     (balance,))
            lines = [l for l in self.ok("check").splitlines() if "deposito" in l]
            self.assertTrue(lines and all("non verificabile" in l for l in lines), lines)
            # and it cannot make a month reconciled when the real balances are missing
            self.sql("UPDATE account SET balance=NULL WHERE uid<>'deposito'")
            self.ok("reconcile")
            self.assertIn("non verificabile", self.ok("periods"))

    def test_bank_sync_leaves_the_deposit_row_alone(self):
        self.ok("remap-savings", "--apply")
        before = self.sql("SELECT * FROM account WHERE uid='deposito'")
        self.assertEqual(len(before), 1)
        self.ok("bank-sync")
        self.assertEqual(self.sql("SELECT * FROM account WHERE uid='deposito'"), before)

    def test_the_deposit_row_is_not_a_sync(self):
        # it carries no date, so the daily average cannot count days nobody downloaded
        self.ok("account-label", "Conto potenziato")
        self.assertEqual(self.sql("SELECT balance, updated_at FROM account WHERE uid='deposito'"),
                         [(None, None)])


class LabelTest(SavingsCase):
    def labels(self):
        return dict(self.sql("SELECT uid, label FROM account"))

    def test_without_uid_the_label_goes_to_the_deposit(self):
        self.sql("UPDATE account SET label=NULL")
        self.ok("account-label", "Conto potenziato")
        self.ok("account-label", "Conto potenziato nuovo")
        self.assertEqual(self.labels(), {"u-conto": None, "u-risparmio": None,
                                         "deposito": "Conto potenziato nuovo"})

    def test_uid_names_the_others(self):
        self.ok("account-label", "Salvadanaio", "--uid", "u-risparmio")
        self.assertEqual(self.labels()["u-risparmio"], "Salvadanaio")
        self.assertEqual(self.cli("account-label", "Nessuno", "--uid", "u-ignoto")[0], 1)

    def test_a_label_given_before_the_repair_wins_and_the_old_one_leaves_the_pocket(self):
        self.ok("account-label", "Risparmi")
        self.ok("remap-savings", "--apply")
        self.assertEqual(self.labels(), {"u-conto": None, "u-risparmio": None,
                                         "deposito": "Risparmi"})
