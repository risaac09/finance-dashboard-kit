#!/usr/bin/env python3
"""Contract and financial-invariant tests for finance-view-v1.

Every data value comes from tests/fixtures/finance-view-v1.json. The fixture
institutions, merchants, dates, account ids, and amounts are invented.
"""

from __future__ import annotations

import csv
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = json.loads(
    (ROOT / "tests" / "fixtures" / "finance-view-v1.json").read_text(
        encoding="utf-8"
    )
)


def parse_money(value: str) -> float:
    cleaned = value.replace("**", "").replace("$", "").replace(",", "").strip()
    return round(float(cleaned), 2)


def markdown_table_amount(markdown: str, label: str) -> float:
    match = re.search(rf"^\| (?:\*\*)?{re.escape(label)}(?:\*\*)? \| (.*?) \|$", markdown, re.MULTILINE)
    if not match:
        raise AssertionError(f"Markdown row not found: {label}")
    return parse_money(match.group(1))


class FinanceViewContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="finance-view-v1.")
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        (self.root / "data").mkdir()
        (self.root / "registry").mkdir()
        for name in ("sd-fin-report", "sd-fin-import", "sd-fin-categorize", "finlib.py"):
            shutil.copy(ROOT / "scripts" / name, self.root / "scripts" / name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def materialize(self, name: str) -> dict:
        fixture = json.loads(json.dumps(FIXTURES[name]))
        self.write_fixture(fixture)
        return fixture

    def write_fixture(self, fixture: dict) -> None:
        for key in ("accounts", "transactions", "budget"):
            (self.root / "data" / f"{key}.json").write_text(
                json.dumps(fixture[key], indent=2) + "\n", encoding="utf-8"
            )
        (self.root / "data" / "net-worth.json").write_text("[]\n", encoding="utf-8")

    def run_command(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        result = subprocess.run(
            ["python3", str(self.root / "scripts" / args[0]), *args[1:]],
            cwd=self.root,
            capture_output=True,
            text=True,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def run_report(
        self, fixture: dict, *extra: str, check: bool = True
    ) -> subprocess.CompletedProcess:
        return self.run_command(
            "sd-fin-report",
            "--month",
            fixture["reportingMonth"],
            "--as-of",
            fixture["asOf"],
            *extra,
            check=check,
        )

    def json_view(self, fixture: dict, month: str | None = None) -> dict:
        args = [
            "sd-fin-report",
            "--month",
            month or fixture["reportingMonth"],
            "--as-of",
            fixture["asOf"],
            "--json",
        ]
        return json.loads(self.run_command(*args).stdout)

    def test_markdown_and_json_headlines_agree_to_cent(self) -> None:
        fixture = self.materialize("current-complete")
        markdown = self.run_report(fixture, "--no-write").stdout
        view = self.json_view(fixture)

        self.assertEqual(
            markdown_table_amount(markdown, "Personal assets"),
            view["netWorth"]["personalAssets"],
        )
        self.assertEqual(
            markdown_table_amount(markdown, "Personal liabilities"),
            view["netWorth"]["personalLiabilities"],
        )
        self.assertEqual(
            markdown_table_amount(markdown, "Personal net worth"),
            view["netWorth"]["personalNetWorth"],
        )

        spendable = re.search(
            r"Spendable after rent.*?: (\$[0-9,]+\.\d{2})/month", markdown
        )
        cash_flow = re.search(
            r"Money in: (\$[0-9,]+\.\d{2})\. Total spend: "
            r"(-\$[0-9,]+\.\d{2})\. Your share.*?\*\*(\$[0-9,]+\.\d{2})\*\*",
            markdown,
        )
        safe = re.search(r"spending leaves \*\*(.*?)\*\* \(", markdown)
        self.assertIsNotNone(spendable)
        self.assertIsNotNone(cash_flow)
        self.assertIsNotNone(safe)
        self.assertEqual(parse_money(spendable.group(1)), view["monthlyPlan"]["spendingCeiling"])
        self.assertEqual(parse_money(cash_flow.group(1)), view["monthlyPlan"]["observedIncome"])
        self.assertEqual(parse_money(cash_flow.group(2)), -view["monthlyPlan"]["grossSpend"])
        self.assertEqual(parse_money(cash_flow.group(3)), view["monthlyPlan"]["personalSpend"])
        self.assertEqual(parse_money(safe.group(1)), view["monthlyPlan"]["safeToSpend"])

    def test_assets_positive_and_liabilities_negative(self) -> None:
        fixture = self.materialize("current-complete")
        worth = self.json_view(fixture)["netWorth"]
        self.assertGreater(worth["personalAssets"], 0)
        self.assertLess(worth["personalLiabilities"], 0)
        self.assertEqual(
            round(worth["personalAssets"] + worth["personalLiabilities"], 2),
            worth["personalNetWorth"],
        )

    def test_card_purchases_are_not_income_and_transfers_are_not_spending(self) -> None:
        fixture = self.materialize("current-complete")
        view = self.json_view(fixture)
        plan = view["monthlyPlan"]
        self.assertEqual(plan["observedIncome"], 5500.0)
        self.assertEqual(plan["grossSpend"], 200.0)
        self.assertEqual(plan["rawSpend"], 180.0)
        payment = next(
            transaction
            for transaction in view["transactions"]
            if transaction["id"] == "t-current-card-payment"
        )
        self.assertEqual(payment["kind"], "transfer")
        self.assertEqual(payment["spendingImpact"], 0.0)

    def test_savings_deposits_count_as_income_while_investments_stay_out(self) -> None:
        fixture = self.materialize("current-complete")
        view = self.json_view(fixture)
        ids = {transaction["id"] for transaction in view["transactions"]}
        investment = next(
            account
            for account in view["accounts"]
            if account["accountId"] == "acct-pine-investment"
        )

        self.assertNotIn("t-current-investment-buy", ids)
        self.assertNotIn("t-current-investment-dividend", ids)
        self.assertNotIn("t-current-savings-transfer", ids)
        self.assertNotIn("t-current-savings-withdrawal", ids)
        self.assertIn("t-current-savings-deposit", ids)
        self.assertEqual(view["monthlyPlan"]["grossSpend"], 200.0)
        self.assertEqual(view["monthlyPlan"]["observedIncome"], 5500.0)
        self.assertEqual(view["netWorth"]["investmentAssets"], 2500.0)
        self.assertEqual(view["netWorth"]["creditLiabilities"], -480.0)
        self.assertEqual(investment["classification"], "net-worth-only")
        self.assertFalse(investment["includeInSpending"])
        savings_deposit = next(
            transaction
            for transaction in view["transactions"]
            if transaction["id"] == "t-current-savings-deposit"
        )
        self.assertEqual(savings_deposit["kind"], "income")
        self.assertEqual(savings_deposit["spendingImpact"], 0.0)

    def test_budgeted_categories_with_zero_spend_remain_visible(self) -> None:
        fixture = self.materialize("current-complete")
        view = self.json_view(fixture)
        shopping = next(
            item for item in view["categories"] if item["category"] == "shopping"
        )

        self.assertEqual(shopping["personalSpend"], 0.0)
        self.assertEqual(shopping["ceiling"], 200.0)
        self.assertEqual(shopping["remaining"], 200.0)
        self.assertEqual(shopping["percentUsed"], 0.0)
        self.assertEqual(shopping["status"], "within")

    def test_shared_spend_and_refunds_use_the_recorded_share(self) -> None:
        fixture = self.materialize("shared-spending-and-refunds")
        view = self.json_view(fixture)
        self.assertEqual(view["monthlyPlan"]["grossSpend"], 130.0)
        self.assertEqual(view["monthlyPlan"]["rawSpend"], 90.0)
        self.assertEqual(view["monthlyPlan"]["personalSpend"], 60.0)
        groceries = next(
            item for item in view["categories"] if item["category"] == "groceries"
        )
        self.assertEqual(groceries["rawSpend"], 60.0)
        self.assertEqual(groceries["personalSpend"], 30.0)
        purchase = next(
            item for item in view["transactions"] if item["id"] == "t-shared-market"
        )
        refund = next(
            item for item in view["transactions"] if item["id"] == "t-shared-refund"
        )
        self.assertEqual(purchase["personalShare"], 0.5)
        self.assertEqual(purchase["spendingImpact"], 50.0)
        self.assertEqual(refund["kind"], "refund")
        self.assertEqual(refund["personalShare"], 0.5)
        self.assertEqual(refund["spendingImpact"], -20.0)
        self.assertEqual(view["monthlyPlan"]["observedIncome"], 0.0)

    def test_income_schedule_changes_the_correct_reporting_month(self) -> None:
        fixture = self.materialize("scheduled-income-cliff")
        april = self.json_view(fixture, "2035-04")
        may = self.json_view(fixture, "2035-05")
        self.assertTrue(april["monthlyPlan"]["incomeKnown"])
        self.assertEqual(april["monthlyPlan"]["statedIncome"], 5200.0)
        self.assertFalse(may["monthlyPlan"]["incomeKnown"])
        self.assertIsNone(may["monthlyPlan"]["statedIncome"])
        self.assertEqual(may["runway"]["incomeCliffDate"], "2035-05-01")
        self.assertGreater(may["runway"]["months"], 0)

    def test_stale_and_missing_coverage_are_explicit(self) -> None:
        stale_fixture = self.materialize("stale-accounts-or-feed")
        stale = self.json_view(stale_fixture)
        stale_codes = {gap["code"] for gap in stale["coverageGaps"]}
        self.assertEqual(stale["freshness"]["transactions"]["status"], "stale")
        self.assertEqual(stale["freshness"]["accounts"]["status"], "stale")
        self.assertIn("transactions.feed-stale", stale_codes)
        self.assertIn("accounts.balance-stale", stale_codes)
        self.assertIn("accounts.statement-details-missing", stale_codes)
        self.assertTrue(stale["staleFacts"])
        self.assertTrue(
            any(action["action"] == "refresh-balance" for action in stale["accountActions"])
        )

        empty_fixture = self.materialize("empty-reporting-month")
        empty = self.json_view(empty_fixture)
        empty_codes = {gap["code"] for gap in empty["coverageGaps"]}
        self.assertEqual(empty["freshness"]["transactions"]["reportingMonthCount"], 0)
        self.assertIn("transactions.reporting-month-empty", empty_codes)
        self.assertEqual(empty["transactions"], [])

    def test_paid_statement_is_distinct_from_current_card_balance(self) -> None:
        fixture = self.materialize("current-complete")
        card = next(
            account
            for account in fixture["accounts"]
            if account["id"] == "acct-juniper-card"
        )
        card.update(
            {
                "balance": -480.0,
                "statementBalance": -950.0,
                "statementClosingDate": "2035-03-31",
                "statementDueDate": "2035-04-25",
                "statementPaymentStatus": "paid",
                "statementStatusAsOf": "2035-04-15",
            }
        )
        self.write_fixture(fixture)
        view = self.json_view(fixture)
        summary = next(
            account for account in view["accounts"] if account["name"] == "Juniper Card"
        )
        self.assertEqual(summary["balance"], -480.0)
        self.assertEqual(summary["statementBalance"], -950.0)
        self.assertEqual(summary["statementAmountDue"], 0.0)
        self.assertEqual(summary["statementPaymentStatus"], "paid")
        self.assertFalse(
            any(alert.get("accountId") == "acct-juniper-card" for alert in view["alerts"])
        )

    def rent_fixture(self, *, due_day=-1, cadence="biweekly", next_payday="2035-04-16"):
        """current-complete with a due date on rent and a fixed pay cadence.

        The stock fixture pays semimonthly, which has no fixed day count and
        so yields no projected payday. These tests are about the window
        between paydays, so they need a cadence that produces one.
        """
        fixture = self.materialize("current-complete")
        rent = fixture["budget"]["fixedCosts"][0]
        rent.update({"dueDayOfMonth": due_day, "clearingDays": 4, "accountId": "acct-hearth-checking"})
        fixture["budget"]["payCadence"] = cadence
        fixture["budget"]["nextPayday"] = next_payday
        return fixture

    def test_rent_due_after_payday_splits_the_two_free_figures(self) -> None:
        # The case the calendar-month view cannot show: on 2035-04-15, rent
        # due 04-30 falls past the 04-16 payday, so it is invisible to a
        # "before next paycheck" reading while still being money owed.
        fixture = self.rent_fixture()
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        self.assertEqual(cash["nextPayday"], "2035-04-16")
        self.assertEqual(cash["daysToNextPayday"], 1)
        upcoming = next(o for o in cash["obligations"] if o["dueDate"] == "2035-04-30")
        self.assertEqual(upcoming["status"], "scheduled")
        self.assertFalse(upcoming["beforeNextPayday"])
        self.assertEqual(cash["committedBeforeNextPayday"], 0.0)
        self.assertEqual(cash["committedInHorizon"], 1500.0)
        self.assertEqual(
            cash["freeBeforeNextPayday"] - cash["freeAfterUpcoming"], 1500.0
        )

    def test_a_matched_payment_clears_the_obligation(self) -> None:
        # Rent that already settled is not a claim on cash. It stays listed
        # for context, carrying the date it cleared, but costs nothing.
        fixture = self.rent_fixture(due_day=10)
        fixture["transactions"].append(
            {
                "id": "t-rent-april",
                "date": "2035-04-12",
                "accountId": "acct-hearth-checking",
                "description": "CHECK",
                "amount": -1500.0,
                "category": "transfer",
                "transfer": True,
            }
        )
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        settled = next(o for o in cash["obligations"] if o["dueDate"] == "2035-04-10")
        self.assertEqual(settled["status"], "cleared")
        self.assertEqual(settled["clearedOn"], "2035-04-12")
        # Only the still-scheduled 05-10 rent is counted.
        self.assertEqual(cash["committedInHorizon"], 1500.0)

    def test_an_unpaid_past_due_cost_reads_outstanding(self) -> None:
        # A due date that passed with nothing matching it is the state that
        # deserves attention, and it still counts against free cash while the
        # payment could plausibly still be in flight.
        fixture = self.rent_fixture(due_day=12)
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        overdue = next(o for o in cash["obligations"] if o["dueDate"] == "2035-04-12")
        self.assertEqual(overdue["status"], "outstanding")
        self.assertTrue(overdue["beforeNextPayday"])
        self.assertEqual(cash["committedBeforeNextPayday"], 1500.0)

    def test_an_incoming_transfer_does_not_settle_a_cost(self) -> None:
        # A shared account gets funded by moving roughly a rent's worth in
        # days before the check clears. Matching on absolute value would read
        # that deposit as the rent being paid and hand back free cash still
        # owed, so only money leaving the account can settle anything.
        fixture = self.rent_fixture(due_day=10)
        fixture["transactions"].append(
            {
                "id": "t-funding-deposit",
                "date": "2035-04-11",
                "accountId": "acct-hearth-checking",
                "description": "Deposit Internet Transfer",
                "amount": 1500.0,
                "category": "transfer",
                "transfer": True,
            }
        )
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        still_owed = next(o for o in cash["obligations"] if o["dueDate"] == "2035-04-10")
        self.assertEqual(still_owed["status"], "outstanding")
        self.assertIsNone(still_owed["clearedOn"])

    def test_an_untracked_card_is_reported_unknown_not_skipped(self) -> None:
        # A card carrying a balance that nobody has ever tracked through a
        # statement cycle is still money owed. Dropping it would let it read
        # as owing nothing, the exact failure this block exists to prevent.
        fixture = self.rent_fixture()
        card = next(a for a in fixture["accounts"] if a["id"] == "acct-juniper-card")
        card["balance"] = -2000.0
        for key in ("statementBalance", "statementPaymentStatus", "statementStatusAsOf", "statementDueDate"):
            card.pop(key, None)
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        untracked = next(o for o in cash["obligations"] if o["kind"] == "card-statement")
        self.assertEqual(untracked["status"], "unknown")
        self.assertIsNone(untracked["amount"])
        self.assertEqual(cash["unknownObligationCount"], 1)

    def test_no_projectable_payday_reports_null_not_raw_cash(self) -> None:
        # A stale payday plus a semimonthly cadence, which has no fixed day
        # count to roll forward by, means no payday can be projected at all.
        # Reporting untouched liquid cash there would say "all of this is
        # free" at the moment the calculation knows least. (A stored payday
        # still in the future is honored whatever the cadence, so this needs
        # a past one to reach the null path.)
        fixture = self.rent_fixture(cadence="semimonthly", next_payday="2035-03-15")
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        self.assertIsNone(cash["nextPayday"])
        self.assertIsNone(cash["freeBeforeNextPayday"])
        self.assertIsNone(cash["committedBeforeNextPayday"])
        # The horizon side still works and still subtracts the rent.
        self.assertEqual(cash["committedInHorizon"], 1500.0)

    def test_a_scheduled_amount_change_prices_the_right_obligation(self) -> None:
        # Rent ending inside the horizon must zero the obligation it applies
        # to, not be priced at whatever today happens to cost.
        fixture = self.rent_fixture(due_day=10)
        fixture["asOf"] = "2035-04-15"
        rent = fixture["budget"]["fixedCosts"][0]
        rent["schedule"] = [{"effective": "2035-05-01", "amount": 0}]
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        due_dates = [o["dueDate"] for o in cash["obligations"] if o["kind"] == "fixed-cost"]
        self.assertIn("2035-04-10", due_dates)
        # The May rent is priced from the schedule at 0 and drops out.
        self.assertNotIn("2035-05-10", due_dates)

    def test_a_long_past_due_date_stops_being_counted(self) -> None:
        # Past the clearing window the reporter cannot tell a genuinely
        # unpaid cost from one whose payment the matcher missed. It stops
        # counting rather than subtracting a phantom obligation every month.
        fixture = self.rent_fixture(due_day=1)
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        due_dates = [o["dueDate"] for o in cash["obligations"] if o["kind"] == "fixed-cost"]
        self.assertNotIn("2035-04-01", due_dates)
        self.assertIn("2035-05-01", due_dates)

    def test_an_unknown_statement_is_not_counted_as_zero(self) -> None:
        # The failure this guards: a card nobody has confirmed must never be
        # silently treated as $0 owed, which would overstate free cash.
        fixture = self.rent_fixture()
        card = next(a for a in fixture["accounts"] if a["id"] == "acct-juniper-card")
        card.update(
            {
                "statementBalance": -600.0,
                "statementDueDate": "2035-04-25",
                "statementPaymentStatus": "unknown",
                "statementStatusAsOf": "2035-04-15",
            }
        )
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        unknown = next(o for o in cash["obligations"] if o["kind"] == "card-statement")
        self.assertEqual(unknown["status"], "unknown")
        self.assertIsNone(unknown["amount"])
        self.assertEqual(cash["unknownObligationCount"], 1)
        # Excluded from the totals rather than counted as nothing.
        self.assertEqual(cash["committedInHorizon"], 1500.0)

    def test_a_dateless_statement_counts_against_the_payday_window(self) -> None:
        # The failure this guards: a statement with no due date on file was
        # counted in committedInHorizon but excluded from
        # committedBeforeNextPayday, so freeBeforeNextPayday overstated
        # available cash by a full statement. Overstating is the direction
        # cash_position's docstring rules out.
        fixture = self.rent_fixture()
        card = next(a for a in fixture["accounts"] if a["id"] == "acct-juniper-card")
        card.update(
            {
                "statementBalance": -600.0,
                "statementPaymentStatus": "unpaid",
                "statementStatusAsOf": "2035-04-15",
            }
        )
        # Both, since the report falls back to dueDate when the statement
        # field is absent.
        card.pop("statementDueDate", None)
        card.pop("dueDate", None)
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        dateless = next(o for o in cash["obligations"] if o["kind"] == "card-statement")
        self.assertIsNone(dateless["dueDate"])
        # The row still does not claim a placement it does not have.
        self.assertFalse(dateless["beforeNextPayday"])
        # But the money is claimed against both windows, not just the horizon.
        self.assertEqual(cash["committedInHorizon"], 2100.0)
        self.assertEqual(cash["committedBeforeNextPayday"], 600.0)

    def test_a_stale_payday_rolls_forward_instead_of_reporting_the_past(self) -> None:
        # nextPayday is hand-maintained and goes stale the moment one passes.
        # Rolling it by the cadence keeps the window honest without an edit.
        fixture = self.rent_fixture(next_payday="2035-03-07")
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        self.assertEqual(cash["nextPayday"], "2035-04-18")
        self.assertGreaterEqual(cash["daysToNextPayday"], 0)

    def test_an_untracked_cost_is_left_out_rather_than_guessed(self) -> None:
        # No dueDayOfMonth means nobody has said when it lands. Inventing a
        # date would put a wrong number in a place read for decisions.
        fixture = self.materialize("current-complete")
        fixture["budget"]["payCadence"] = "biweekly"
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        self.assertEqual([o for o in cash["obligations"] if o["kind"] == "fixed-cost"], [])
        self.assertEqual(cash["committedInHorizon"], 0.0)
        self.assertEqual(cash["freeAfterUpcoming"], cash["liquidCash"])

    def test_last_day_rule_resolves_in_both_long_and_short_months(self) -> None:
        # -1 has to mean the real last day, not the 30th or the 31st, or a
        # February due date lands in March.
        fixture = self.rent_fixture()
        fixture["asOf"] = "2035-02-05"
        fixture["reportingMonth"] = "2035-02"
        self.write_fixture(fixture)
        cash = self.json_view(fixture)["cashPosition"]

        due_dates = [o["dueDate"] for o in cash["obligations"] if o["kind"] == "fixed-cost"]
        self.assertIn("2035-01-31", due_dates)
        self.assertIn("2035-02-28", due_dates)

    def test_old_paid_status_degrades_to_unknown(self) -> None:
        fixture = self.materialize("current-complete")
        card = next(
            account
            for account in fixture["accounts"]
            if account["id"] == "acct-juniper-card"
        )
        card.update(
            {
                "statementBalance": -950.0,
                "statementDueDate": "2035-04-25",
                "statementPaymentStatus": "paid",
                "statementStatusAsOf": "2035-03-01",
            }
        )
        self.write_fixture(fixture)
        view = self.json_view(fixture)
        summary = next(
            account for account in view["accounts"] if account["name"] == "Juniper Card"
        )
        self.assertEqual(summary["statementPaymentStatus"], "unknown")
        self.assertIsNone(summary["statementAmountDue"])
        self.assertTrue(
            any(
                gap["code"] == "accounts.statement-status-stale"
                for gap in view["coverageGaps"]
            )
        )
    def test_unpaid_card_status_survives_a_cash_shortfall(self) -> None:
        """Regression guard: an unpaid statement ('attention') must not be
        silently overwritten by a separate cash-shortfall check ('short') in
        the single goal.status field the real consumer app renders alone."""
        fixture = self.materialize("current-complete")
        card = next(
            account
            for account in fixture["accounts"]
            if account["id"] == "acct-juniper-card"
        )
        card.update(
            {
                "balance": -480.0,
                "statementBalance": -480.0,
                "statementDueDate": "2035-04-25",
                "statementPaymentStatus": "unpaid",
                "statementStatusAsOf": "2035-04-15",
            }
        )
        for account in fixture["accounts"]:
            if account["id"] == "acct-northstar-checking":
                account["balance"] = 50.0
            elif account["id"] == "acct-northstar-savings":
                account["balance"] = 0.0
        self.write_fixture(fixture)
        view = self.json_view(fixture)
        goal = next(g for g in view["goals"] if g["id"] == "goal-card-cover")
        self.assertEqual(goal["status"], "attention")
        markdown = self.run_report(fixture).stdout
        self.assertIn("short", markdown.lower())

    def test_retired_accounts_leave_current_view_but_stable_balances_do_not_nag(self) -> None:
        fixture = self.materialize("current-complete")
        fixture["accounts"].extend(
            [
                {
                    "id": "acct-retired-loan",
                    "name": "Retired Synthetic Loan",
                    "kind": "liability",
                    "type": "loan",
                    "role": "personal",
                    "balance": -9000.0,
                    "asOf": "2030-01-01",
                    "includeInNetWorth": True,
                    "includeInSpending": False,
                    "status": "retired",
                },
                {
                    "id": "acct-stable-gift",
                    "name": "Stable Synthetic Gift",
                    "kind": "asset",
                    "type": "external",
                    "role": "sidelined",
                    "balance": 100000.0,
                    "asOf": "2030-01-01",
                    "includeInNetWorth": False,
                    "includeInSpending": False,
                    "balanceFreshness": "stable-until-changed",
                },
            ]
        )
        self.write_fixture(fixture)
        view = self.json_view(fixture)

        names = {account["name"] for account in view["accounts"]}
        self.assertNotIn("Retired Synthetic Loan", names)
        stable = next(
            account
            for account in view["accounts"]
            if account["name"] == "Stable Synthetic Gift"
        )
        self.assertEqual(stable["freshnessStatus"], "stable")
        self.assertFalse(
            any(
                item.get("accountName") == "Stable Synthetic Gift"
                for item in view["accountActions"]
            )
        )
        self.assertFalse(
            any(
                "Stable Synthetic Gift" in gap["message"]
                for gap in view["coverageGaps"]
            )
        )

    def test_redirect_directive_flags_only_new_nontransfer_spending(self) -> None:
        fixture = self.materialize("current-complete")
        card = next(
            account
            for account in fixture["accounts"]
            if account["id"] == "acct-juniper-card"
        )
        card["spendingDirective"] = "redirect"
        card["spendingDirectiveSince"] = "2035-04-10"
        fixture["transactions"].extend(
            [
                {
                    "id": "t-redirected-purchase",
                    "accountId": "acct-juniper-card",
                    "date": "2035-04-11",
                    "amount": -12.0,
                    "description": "SYNTHETIC REDIRECT PURCHASE",
                    "merchant": "Synthetic Redirect Merchant",
                    "category": "shopping",
                    "transfer": False,
                    "source": "fixture-current.csv",
                    "hash": "hash-redirected-purchase",
                },
                {
                    "id": "t-redirected-transfer",
                    "accountId": "acct-juniper-card",
                    "date": "2035-04-12",
                    "amount": -50.0,
                    "description": "SYNTHETIC REDIRECT TRANSFER",
                    "merchant": None,
                    "category": "transfer",
                    "transfer": True,
                    "source": "fixture-current.csv",
                    "hash": "hash-redirected-transfer",
                },
            ]
        )
        self.write_fixture(fixture)
        view = self.json_view(fixture)

        redirect_alerts = [
            alert
            for alert in view["alerts"]
            if alert["code"] == "account.spending-redirect"
        ]
        self.assertEqual(len(redirect_alerts), 1)
        self.assertIn("1 purchase(s)", redirect_alerts[0]["message"])
        self.assertTrue(
            any(
                action["action"] == "redirect-spending"
                for action in view["accountActions"]
            )
        )

    def test_import_is_idempotent_and_card_payment_stays_transfer(self) -> None:
        fixture = self.materialize("transfers-and-duplicate-imports")
        (self.root / "registry" / "finance-rules.json").write_text(
            json.dumps(fixture["financeRules"], indent=2) + "\n", encoding="utf-8"
        )
        source = self.root / "synthetic-ledger.csv"
        with source.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(fixture["importRows"][0]))
            writer.writeheader()
            writer.writerows(fixture["importRows"])

        first = self.run_command(
            "sd-fin-import",
            str(source),
            "--account",
            "acct-linden-checking",
        )
        first_rows = json.loads(
            (self.root / "data" / "transactions.json").read_text(encoding="utf-8")
        )
        second = self.run_command(
            "sd-fin-import",
            str(source),
            "--account",
            "acct-linden-checking",
        )
        second_rows = json.loads(
            (self.root / "data" / "transactions.json").read_text(encoding="utf-8")
        )

        # The fixture carries the same MOONRISE BOOKS charge twice, which is
        # two $27.35 books bought together, not a re-import. Both land. This
        # asserted one row and $27.35 of spend until the importer learned to
        # disambiguate a repeat charge; that expectation was the
        # under-reporting bug, written down.
        self.assertIn("3 new, 0 duplicates skipped", first.stdout)
        # Idempotency is the second run, and it is unchanged: the same file
        # imported again writes nothing.
        self.assertIn("0 new, 3 duplicates skipped", second.stdout)
        self.assertEqual(first_rows, second_rows)
        self.assertEqual(len(second_rows), 3)
        self.assertEqual(len({row["hash"] for row in second_rows}), 3)
        self.assertEqual(sum(bool(row["transfer"]) for row in second_rows), 1)
        self.assertEqual(
            next(row for row in second_rows if row["transfer"])["category"],
            "transfer",
        )

        view = self.json_view(fixture)
        self.assertEqual(view["monthlyPlan"]["rawSpend"], 54.70)
        transfer = next(row for row in view["transactions"] if row["transfer"])
        self.assertEqual(transfer["spendingImpact"], 0.0)

    def test_default_categorize_labels_transfers_and_preserves_manual_categories(self) -> None:
        fixture = self.materialize("current-complete")
        rules = {
            "sharedRules": [],
            "categoryRules": [],
            "transferRules": [{"match": ["synthetic card payment"]}],
            "incomeRules": [],
        }
        (self.root / "registry" / "finance-rules.json").write_text(
            json.dumps(rules, indent=2) + "\n", encoding="utf-8"
        )
        fixture["transactions"] = [
            {
                "id": "t-existing-payment",
                "accountId": "acct-northstar-checking",
                "date": "2035-04-01",
                "amount": -100.0,
                "description": "SYNTHETIC CARD PAYMENT",
                "category": "subscriptions",
                "transfer": False,
                "hash": "hash-existing-payment",
            },
            {
                "id": "t-opaque-purchase",
                "accountId": "acct-northstar-checking",
                "date": "2035-04-02",
                "amount": -20.0,
                "description": "OPAQUE SYNTHETIC ROW",
                "category": "other",
                "transfer": False,
                "hash": "hash-opaque-purchase",
            },
            {
                "id": "t-manual-purchase",
                "accountId": "acct-northstar-checking",
                "date": "2035-04-03",
                "amount": -30.0,
                "description": "MANUALLY CLASSIFIED ROW",
                "category": "shopping",
                "transfer": False,
                "hash": "hash-manual-purchase",
            },
        ]
        self.write_fixture(fixture)

        self.run_command("sd-fin-categorize")
        categorized = json.loads(
            (self.root / "data" / "transactions.json").read_text(encoding="utf-8")
        )
        by_id = {row["id"]: row for row in categorized}
        self.assertTrue(by_id["t-existing-payment"]["transfer"])
        self.assertEqual(by_id["t-existing-payment"]["category"], "transfer")
        self.assertEqual(by_id["t-opaque-purchase"]["category"], "miscellaneous")
        self.assertEqual(by_id["t-manual-purchase"]["category"], "shopping")

    def test_apple_card_amount_header_flip_and_duplicate_suppression(self) -> None:
        fixture = self.materialize("transfers-and-duplicate-imports")
        fixture["financeRules"]["transferRules"] = [
            {"match": ["payment received"]}
        ]
        (self.root / "registry" / "finance-rules.json").write_text(
            json.dumps(fixture["financeRules"], indent=2) + "\n", encoding="utf-8"
        )
        source = self.root / "synthetic-apple-card.csv"
        fields = [
            "Transaction Date",
            "Clearing Date",
            "Description",
            "Merchant",
            "Category",
            "Type",
            "Amount (USD)",
            "Purchased By",
        ]
        purchase = {
            "Transaction Date": "04/02/2035",
            "Clearing Date": "04/03/2035",
            "Description": "SYNTHETIC MARKET",
            "Merchant": "SYNTHETIC MARKET",
            "Category": "Shopping",
            "Type": "Purchase",
            "Amount (USD)": "42.50",
            "Purchased By": "Test User",
        }
        payment = {
            "Transaction Date": "04/05/2035",
            "Clearing Date": "04/06/2035",
            "Description": "PAYMENT RECEIVED",
            "Merchant": "",
            "Category": "Payment",
            "Type": "Payment",
            "Amount (USD)": "-42.50",
            "Purchased By": "Test User",
        }
        with source.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows([purchase, purchase, payment])

        result = self.run_command(
            "sd-fin-import",
            str(source),
            "--account",
            "acct-linden-checking",
            "--flip",
        )
        rows = json.loads(
            (self.root / "data" / "transactions.json").read_text(encoding="utf-8")
        )
        imported = [row for row in rows if row["source"] == source.name]

        # Two identical SYNTHETIC MARKET purchases and one payment. Both
        # purchases are real charges and both land; the header flip still
        # applies to each.
        self.assertIn("Parsed 3 rows, 3 new, 0 duplicates skipped", result.stdout)
        self.assertEqual(len(imported), 3)
        purchase_rows = [row for row in imported if not row["transfer"]]
        payment_row = next(row for row in imported if row["transfer"])
        self.assertEqual(len(purchase_rows), 2)
        self.assertEqual(len({row["hash"] for row in purchase_rows}), 2)
        self.assertEqual([row["amount"] for row in purchase_rows], [-42.50, -42.50])
        self.assertEqual(payment_row["amount"], 42.50)

    def test_json_modes_do_not_mutate_canonical_finance_data(self) -> None:
        fixture = self.materialize("current-complete")
        before = (self.root / "data" / "net-worth.json").read_text(encoding="utf-8")
        stdout_view = self.run_report(fixture, "--json")
        self.assertEqual(json.loads(stdout_view.stdout)["schemaVersion"], "finance-view-v1")
        self.assertFalse((self.root / "reports").exists())
        self.assertEqual(
            (self.root / "data" / "net-worth.json").read_text(encoding="utf-8"), before
        )

        (self.root / "reports").mkdir()
        selected = self.root / "reports" / "finance-latest.json"
        self.run_report(fixture, "--json-output", str(selected))
        self.assertEqual(json.loads(selected.read_text(encoding="utf-8"))["schemaVersion"], "finance-view-v1")
        self.assertFalse((self.root / "reports" / "finance-latest.md").exists())
        self.assertFalse((self.root / "reports" / "2035-04-15-finance.md").exists())
        self.assertEqual(
            (self.root / "data" / "net-worth.json").read_text(encoding="utf-8"), before
        )

    def test_json_output_rejects_paths_into_canonical_data(self) -> None:
        fixture = self.materialize("current-complete")
        accounts = self.root / "data" / "accounts.json"
        before = accounts.read_text(encoding="utf-8")
        result = self.run_report(
            fixture,
            "--json-output",
            str(self.root / "reports" / ".." / "data" / "accounts.json"),
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("allowed only at reports/finance-latest.json", result.stderr)
        self.assertEqual(accounts.read_text(encoding="utf-8"), before)

    def test_default_cli_keeps_markdown_write_behavior(self) -> None:
        fixture = self.materialize("current-complete")
        result = self.run_report(fixture)
        self.assertTrue(result.stdout.startswith("# Finance — 2035-04-15\n"))
        self.assertTrue((self.root / "reports" / "2035-04-15-finance.md").exists())
        self.assertTrue((self.root / "reports" / "finance-latest.md").exists())
        self.assertFalse((self.root / "reports" / "finance-latest.json").exists())
        snapshots = json.loads(
            (self.root / "data" / "net-worth.json").read_text(encoding="utf-8")
        )
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]["source"], "sd-fin-report")

    def test_no_write_keeps_existing_markdown_read_path_non_mutating(self) -> None:
        fixture = self.materialize("current-complete")
        before = (self.root / "data" / "net-worth.json").read_text(encoding="utf-8")
        result = self.run_report(fixture, "--no-write")
        self.assertIn("## Net worth", result.stdout)
        self.assertFalse((self.root / "reports").exists())
        self.assertEqual(
            (self.root / "data" / "net-worth.json").read_text(encoding="utf-8"), before
        )

    def test_normalized_transactions_support_search_and_filters(self) -> None:
        fixture = self.materialize("current-complete")
        view = self.json_view(fixture)
        grocery = next(
            row for row in view["transactions"] if row["id"] == "t-current-grocery"
        )
        self.assertIn("blue finch market", grocery["searchText"])
        self.assertIn("groceries", grocery["searchText"])
        self.assertIn("juniper card", grocery["searchText"])
        self.assertEqual(grocery["category"], "groceries")
        self.assertTrue(grocery["shared"])
        self.assertFalse(grocery["transfer"])

    def test_daily_budget_is_the_ceiling_spread_over_the_days_left(self) -> None:
        fixture = self.materialize("current-complete")
        view = self.json_view(fixture)
        plan, pace = view["monthlyPlan"], view["pacing"]

        # $5,000 income less $1,500 rent less the $800 savings target, and
        # $150 of it already spent by 2035-04-15.
        self.assertEqual(plan["spendingCeiling"], 2700.00)
        self.assertEqual(plan["safeToSpend"], 2550.00)

        # Today is a day still to cover: what was spent earlier today is
        # already inside personalSpend, so what is left has to carry the
        # rest of today too.
        self.assertEqual(pace["daysLeftIncludingToday"], plan["daysRemaining"] + 1)
        self.assertEqual(pace["daysLeftIncludingToday"], 16)
        self.assertEqual(pace["dailyBudget"], 159.38)
        self.assertEqual(pace["flatDailyPace"], 90.00)
        self.assertEqual(pace["status"], "comfortable")

    def test_daily_budget_multiplies_back_to_the_monthly_guardrail(self) -> None:
        # The invariant that makes the daily number trustworthy: it is a
        # projection of safeToSpend, never a second opinion about it. The
        # tolerance is the half cent per day that publishing a rounded rate
        # costs, and nothing more.
        for name in ("current-complete", "shared-spending-and-refunds"):
            with self.subTest(fixture=name):
                fixture = self.materialize(name)
                view = self.json_view(fixture)
                plan, pace = view["monthlyPlan"], view["pacing"]
                if pace["dailyBudget"] is None:
                    continue
                days = pace["daysLeftIncludingToday"]
                self.assertAlmostEqual(
                    pace["dailyBudget"] * days,
                    plan["safeToSpend"],
                    delta=0.005 * days,
                )

    def test_spending_today_shrinks_the_daily_budget(self) -> None:
        fixture = self.materialize("current-complete")
        before = self.json_view(fixture)["pacing"]

        fixture["transactions"].append(
            {
                "id": "t-current-pacing-charge",
                "accountId": "acct-juniper-card",
                "date": fixture["asOf"],
                "amount": -400.0,
                "description": "CEDAR HOUSE SUPPLY",
                "merchant": "Cedar House Supply",
                "category": "shopping",
                "transfer": False,
                "source": "fixture-current.csv",
                "hash": "hash-current-pacing-charge",
            }
        )
        self.write_fixture(fixture)
        after = self.json_view(fixture)["pacing"]

        self.assertLess(after["dailyBudget"], before["dailyBudget"])
        self.assertEqual(after["spentToday"], 400.00)
        # $400 off a $2,550 remainder over the same 16 days.
        self.assertEqual(after["daysLeftIncludingToday"], 16)
        self.assertEqual(after["dailyBudget"], 134.38)

    def test_breaking_the_ceiling_reports_over_rather_than_a_negative_allowance(
        self,
    ) -> None:
        fixture = self.materialize("current-complete")
        fixture["transactions"].append(
            {
                "id": "t-current-pacing-blowout",
                "accountId": "acct-juniper-card",
                "date": fixture["asOf"],
                "amount": -3000.0,
                "description": "ALDER RIDGE OUTFITTERS",
                "merchant": "Alder Ridge Outfitters",
                "category": "shopping",
                "transfer": False,
                "source": "fixture-current.csv",
                "hash": "hash-current-pacing-blowout",
            }
        )
        self.write_fixture(fixture)
        view = self.json_view(fixture)
        plan, pace = view["monthlyPlan"], view["pacing"]

        self.assertEqual(plan["safeToSpend"], -450.00)
        self.assertEqual(pace["status"], "over")
        # The overage stays signed rather than clamped, so a consumer can show
        # the size of the hole instead of a bare zero.
        self.assertLess(pace["dailyBudget"], 0)

        markdown = self.run_report(fixture, "--no-write").stdout
        self.assertIn("The monthly ceiling is already spent", markdown)
        self.assertIn("$450.00", markdown)

    def test_last_day_of_the_month_budgets_everything_that_is_left(self) -> None:
        # daysRemaining is 0 on the last day, so the denominator has to be the
        # day itself. Anything else divides by zero.
        fixture = self.materialize("current-complete")
        fixture["asOf"] = "2035-04-30"
        view = self.json_view(fixture)
        plan, pace = view["monthlyPlan"], view["pacing"]

        self.assertEqual(plan["daysRemaining"], 0)
        self.assertEqual(pace["daysLeftIncludingToday"], 1)
        self.assertEqual(pace["dailyBudget"], plan["safeToSpend"])

    def test_weeks_run_monday_to_sunday_and_clamp_to_the_month(self) -> None:
        fixture = self.materialize("current-complete")

        # 2035-04-15 is a Sunday: the week started Monday the 9th and today
        # is the last day of it.
        sunday = self.json_view(fixture)["pacing"]
        self.assertEqual(sunday["weekStart"], "2035-04-09")
        self.assertEqual(sunday["weekEnd"], "2035-04-15")
        self.assertEqual(sunday["weekDaysInMonth"], 7)
        self.assertEqual(sunday["daysLeftInWeek"], 1)

        # 2035-04-30 is a Monday, so April's last week is a single in-month
        # day. The ceiling is monthly, so the week only spends what falls
        # inside the month.
        fixture["asOf"] = "2035-04-30"
        monday = self.json_view(fixture)["pacing"]
        self.assertEqual(monday["weekStart"], "2035-04-30")
        self.assertEqual(monday["weekEnd"], "2035-04-30")
        self.assertEqual(monday["weekDaysInMonth"], 1)
        self.assertEqual(monday["daysLeftInWeek"], 1)
        self.assertEqual(monday["weeklyBudgetRemaining"], monday["dailyBudget"])

        # The first of the month clamps the other end: 2035-04-01 is a Sunday,
        # so its Monday sits in March and the in-month week is one day.
        fixture["asOf"] = "2035-04-01"
        first = self.json_view(fixture)["pacing"]
        self.assertEqual(first["weekStart"], "2035-04-01")
        self.assertEqual(first["weekDaysInMonth"], 1)

    def test_closed_and_future_months_carry_no_daily_budget(self) -> None:
        fixture = self.materialize("current-complete")

        fixture["asOf"] = "2035-05-20"
        closed = self.json_view(fixture)["pacing"]
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["daysLeftIncludingToday"], 0)
        self.assertIsNone(closed["dailyBudget"])
        self.assertIsNone(closed["weekStart"])
        self.assertIsNone(closed["weeklyBudgetRemaining"])

        # A month that has not started yet has every day ahead of it and no
        # week inside it, so the week figures stay empty rather than zero.
        fixture["asOf"] = "2035-03-20"
        future = self.json_view(fixture)["pacing"]
        self.assertEqual(future["daysLeftIncludingToday"], 30)
        self.assertIsNone(future["weekStart"])
        self.assertIsNone(future["weeklyBudgetRemaining"])
        # $85.00, not the $90.00 flat pace, because --as-of moves the day math
        # without moving the spend: this fixture's April charges are counted
        # whatever date you view them from. Backdating is for inspection, not
        # for replaying a day. The projection holds either way.
        self.assertEqual(future["dailyBudget"], 85.00)
        self.assertEqual(future["flatDailyPace"], 90.00)

    def test_no_income_leaves_the_daily_budget_null(self) -> None:
        # The income cliff is the tripwire, so a month with no successor
        # income must not invent a daily number out of a missing ceiling.
        fixture = self.materialize("scheduled-income-cliff")
        fixture["asOf"] = "2035-05-10"
        view = self.json_view(fixture)
        pace = view["pacing"]

        self.assertIsNone(view["monthlyPlan"]["spendingCeiling"])
        self.assertEqual(pace["status"], "no-income")
        self.assertIsNone(pace["dailyBudget"])
        self.assertIsNone(pace["flatDailyPace"])
        self.assertIsNone(pace["weeklyBudgetRemaining"])
        # The calendar still holds, and so does what was actually spent.
        self.assertEqual(pace["weekStart"], "2035-05-07")
        self.assertIsInstance(pace["spentThisWeek"], float)

    def test_markdown_pacing_agrees_with_the_contract(self) -> None:
        fixture = self.materialize("current-complete")
        markdown = self.run_report(fixture, "--no-write").stdout
        pace = self.json_view(fixture)["pacing"]

        today = re.search(r"\*\*Today: (\$[0-9,]+\.\d{2})\.\*\*", markdown)
        week = re.search(
            r"Week of (\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2}): "
            r"\*\*(\$[0-9,]+\.\d{2})\*\*",
            markdown,
        )
        self.assertIsNotNone(today)
        self.assertIsNotNone(week)
        self.assertEqual(parse_money(today.group(1)), pace["dailyBudget"])
        self.assertEqual(week.group(1), pace["weekStart"])
        self.assertEqual(week.group(2), pace["weekEnd"])
        self.assertEqual(parse_money(week.group(3)), pace["weeklyBudgetRemaining"])

    def test_contract_schema_is_parseable_and_versioned(self) -> None:
        schema = json.loads(
            (ROOT / "schemas" / "finance-view-v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(schema["$id"], "finance-view-v1.schema.json")
        self.assertEqual(
            schema["properties"]["schemaVersion"]["const"], "finance-view-v1"
        )

    def test_every_fixture_output_matches_the_versioned_schema(self) -> None:
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema is unavailable")
        schema = json.loads(
            (ROOT / "schemas" / "finance-view-v1.schema.json").read_text(
                encoding="utf-8"
            )
        )
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(
            schema, format_checker=jsonschema.FormatChecker()
        )
        for name in FIXTURES:
            with self.subTest(fixture=name):
                fixture = self.materialize(name)
                view = self.json_view(fixture)
                errors = sorted(validator.iter_errors(view), key=lambda error: list(error.path))
                self.assertEqual(errors, [], "\n".join(error.message for error in errors))


if __name__ == "__main__":
    unittest.main()
