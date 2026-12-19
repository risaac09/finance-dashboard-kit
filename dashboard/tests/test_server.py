#!/usr/bin/env python3
"""Local finance dashboard adapter and privacy tests."""

from __future__ import annotations

import copy
import http.client
import importlib.util
import json
import os
import sys
import threading
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock


APP_ROOT = Path(__file__).resolve().parents[1]
FIXTURE = APP_ROOT / "tests" / "fixtures" / "finance-view.json"
SPEC = importlib.util.spec_from_file_location("finance_server", APP_ROOT / "server.py")
SERVER = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(SERVER)
# The sibling clone, or STACK_FINANCE_ROOT when the suite runs from a worktree
# (whose siblings are not the home directory's).
STACK_ROOT = SERVER.default_stack_root()


class StackRootTests(unittest.TestCase):
    """Where the governed commands live: the sibling stack-finance clone."""

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if k != "STACK_FINANCE_ROOT"}
        env.update(extra)
        return mock.patch.dict(os.environ, env, clear=True)

    def args(self, *argv):
        with mock.patch.object(sys, "argv", ["server.py", *argv]):
            return SERVER.parse_args()

    # sd-fin-package-starter copies this suite into a flatter package and
    # patches DEFAULT_STACK_ROOT to that layout; the committed default only
    # means anything in this repo's own apps/finance/ layout.
    @unittest.skipUnless(APP_ROOT.parent.name == "apps", "committed default applies in the source repo only")
    def test_committed_default_is_the_sibling_stack_finance_clone(self) -> None:
        self.assertEqual(SERVER.DEFAULT_STACK_ROOT.name, "stack-finance")
        self.assertEqual(
            SERVER.DEFAULT_STACK_ROOT, Path(SERVER.__file__).resolve().parents[3] / "stack-finance"
        )
        with self.env():
            self.assertEqual(SERVER.default_stack_root(), SERVER.DEFAULT_STACK_ROOT)

    def test_env_override_replaces_the_default(self) -> None:
        with self.env(STACK_FINANCE_ROOT="/somewhere/else"):
            self.assertEqual(SERVER.default_stack_root(), Path("/somewhere/else"))
            self.assertEqual(self.args().stack_root, Path("/somewhere/else"))

    def test_blank_env_override_is_ignored(self) -> None:
        with self.env(STACK_FINANCE_ROOT=""):
            self.assertEqual(SERVER.default_stack_root(), SERVER.DEFAULT_STACK_ROOT)

    def test_flag_beats_env_and_the_old_flag_is_an_alias(self) -> None:
        with self.env(STACK_FINANCE_ROOT="/from/env"):
            self.assertEqual(self.args("--stack-finance", "/from/flag").stack_root, Path("/from/flag"))
            self.assertEqual(self.args("--stack-data", "/from/old-flag").stack_root, Path("/from/old-flag"))


def contains_forbidden_key(value) -> bool:
    if isinstance(value, dict):
        return any(
            key.lower() in SERVER.FORBIDDEN_PUBLIC_KEYS or contains_forbidden_key(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(contains_forbidden_key(item) for item in value)
    return False


class FinanceServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = SERVER.FinanceService(STACK_ROOT, FIXTURE)
        self.raw = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def fixture_service(self, view: dict):
        temporary = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", dir=FIXTURE.parent, delete=False, encoding="utf-8"
        )
        with temporary:
            json.dump(view, temporary)
        self.addCleanup(Path(temporary.name).unlink, missing_ok=True)
        return SERVER.FinanceService(STACK_ROOT, Path(temporary.name))

    def test_browser_projection_excludes_identifiers_and_source_files(self) -> None:
        view = self.service.dashboard()
        self.assertFalse(contains_forbidden_key(view))
        self.assertNotIn("id", view["transactions"][0])
        self.assertNotIn("source", view["transactions"][0])
        self.assertNotIn("searchText", view["transactions"][0])
        self.assertTrue(all("institution" not in account for account in view["accounts"]))
        self.assertNotIn("invented.csv", json.dumps(view))
        self.assertEqual(view["source"]["calculationAuthority"], "stack-data")

    def test_normal_empty_stale_and_overspent_states_remain_explicit(self) -> None:
        normal = copy.deepcopy(self.raw)
        normal["monthlyPlan"]["status"] = "on-track"
        normal["monthlyPlan"]["safeToSpend"] = 200
        normal["alerts"] = []
        self.assertEqual(self.fixture_service(normal).dashboard()["monthlyPlan"]["status"], "on-track")

        empty = copy.deepcopy(self.raw)
        empty["transactions"] = []
        empty["freshness"]["transactions"]["reportingMonthCount"] = 0
        self.assertEqual(self.fixture_service(empty).dashboard()["transactions"], [])

        stale = copy.deepcopy(self.raw)
        stale["freshness"]["transactions"]["status"] = "stale"
        stale["freshness"]["accounts"]["status"] = "stale"
        self.assertEqual(self.fixture_service(stale).dashboard()["freshness"]["accounts"]["status"], "stale")

        self.assertEqual(self.service.dashboard()["monthlyPlan"]["status"], "over-budget")
        self.assertEqual(self.service.dashboard()["categories"][0]["status"], "over-ceiling")

    def test_pacing_reaches_the_browser_intact(self) -> None:
        pacing = self.service.dashboard()["pacing"]
        self.assertEqual(pacing["status"], "over")
        self.assertEqual(pacing["daysLeftIncludingToday"], 16)
        self.assertEqual(pacing["dailyBudget"], -10.94)
        self.assertEqual(pacing["weekStart"], "2035-04-09")

    def test_credit_card_statement_state_reaches_browser_intact(self) -> None:
        # The statement cycle is what says whether the card is actually
        # settled; the raw balance alone cannot. Pin that every field the
        # account card renders survives the public scrubber.
        card = next(
            account
            for account in self.service.dashboard()["accounts"]
            if account["name"] == "Juniper Card"
        )
        self.assertEqual(card["balance"], -950)
        self.assertEqual(card["statementBalance"], -950)
        self.assertEqual(card["statementAmountDue"], 0)
        self.assertEqual(card["statementPaymentStatus"], "paid")
        self.assertEqual(card["statementDueDate"], "2035-04-25")
        self.assertEqual(card["lastPaymentDate"], "2035-04-10")

    def test_an_untracked_card_carries_no_statement_state(self) -> None:
        # A card Plaid Liabilities never touched has no statement cycle to
        # report. It must arrive without the fields rather than with an
        # invented "unknown", which the browser renders as a real statement row.
        card = next(
            account
            for account in self.service.dashboard()["accounts"]
            if account["name"] == "Cedar Checking"
        )
        self.assertIsNone(card.get("statementPaymentStatus"))

    def test_a_contract_without_pacing_is_rejected(self) -> None:
        # The dashboard must not silently drop back to a month-only view when
        # it is pointed at a stack-data that predates the pacing block.
        stale_contract = copy.deepcopy(self.raw)
        del stale_contract["pacing"]
        with self.assertRaisesRegex(SERVER.ContractError, "pacing"):
            self.fixture_service(stale_contract).dashboard()

    def test_a_contract_without_cash_position_is_rejected(self) -> None:
        # Same reasoning as pacing: a contract with no cashPosition means the
        # committed-vs-free numbers silently vanish, and the raw Cash tile
        # goes back to reading as if nothing were promised elsewhere.
        stale_contract = copy.deepcopy(self.raw)
        del stale_contract["cashPosition"]
        with self.assertRaisesRegex(SERVER.ContractError, "cashPosition"):
            self.fixture_service(stale_contract).dashboard()

    def test_cash_position_survives_the_public_scrubber(self) -> None:
        # The public view strips any key named accountId recursively. An
        # obligation must not carry one, or it would arrive missing rather
        # than absent by design; this pins that the block passes through whole.
        cash = self.service.dashboard()["cashPosition"]
        self.assertEqual(cash["freeAfterUpcoming"], 4700)
        self.assertEqual(cash["committedInHorizon"], 1500)
        scheduled = [o for o in cash["obligations"] if o["status"] == "scheduled"]
        self.assertEqual(len(scheduled), 1)
        self.assertEqual(scheduled[0]["dueDate"], "2035-05-10")
        self.assertFalse(scheduled[0]["beforeNextPayday"])
        for obligation in cash["obligations"]:
            self.assertNotIn("accountId", obligation)

    def test_malformed_payload_and_broken_authority_fail_visibly(self) -> None:
        malformed = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", dir=FIXTURE.parent, delete=False, encoding="utf-8"
        )
        with malformed:
            malformed.write("{not json")
        self.addCleanup(Path(malformed.name).unlink, missing_ok=True)
        with self.assertRaisesRegex(SERVER.ContractError, "unreadable or malformed"):
            SERVER.FinanceService(STACK_ROOT, Path(malformed.name)).dashboard()

        broken = copy.deepcopy(self.raw)
        broken["source"]["calculationAuthority"] = "browser"
        with self.assertRaisesRegex(SERVER.ContractError, "not stack-data"):
            self.fixture_service(broken).dashboard()

    def test_query_preview_is_minimized_and_never_transmitted(self) -> None:
        preview = self.service.query_preview(
            {
                "question": "How does a smaller dining budget affect savings?",
                "scenarioAssumptions": {"monthlyDiningReduction": 75},
                "includeRecentTransactions": False,
            }
        )
        serialized = json.dumps(preview)
        self.assertEqual(preview["transmissionStatus"], "not-sent")
        self.assertNotIn("recentTransactions", preview["ledgerFacts"])
        self.assertNotIn("CEDAR TABLE", serialized)
        self.assertFalse(contains_forbidden_key(preview))
        self.assertEqual(
            preview["responseContract"]["requiredSections"],
            ["currentLedgerFacts", "scenarioAssumptions", "strategicSuggestions"],
        )

        included = self.service.query_preview(
            {
                "question": "Which recent categories need attention?",
                "scenarioAssumptions": {},
                "includeRecentTransactions": True,
            }
        )
        transaction = included["ledgerFacts"]["recentTransactions"][0]
        self.assertIn("merchant", transaction)
        self.assertNotIn("description", transaction)
        self.assertFalse(contains_forbidden_key(included))

    def test_ask_endpoint_must_stay_on_the_private_network(self) -> None:
        for host in ("localhost", "127.0.0.1", "mini.local", "192.168.1.20", "10.0.0.2"):
            with self.subTest(host=host):
                self.assertEqual(
                    SERVER.validate_llm_base_url(f"http://{host}:8080/v1"),
                    f"http://{host}:8080/v1",
                )
        for bad in (
            "http://api.openai.com/v1",
            "http://8.8.8.8/v1",
            "https://127.0.0.1:11434/v1",
            "http://127.0.0.1:11434/v1?key=x",
            "http://user:pass@127.0.0.1/v1",
            "",
            None,
            # An IPv4-mapped IPv6 address wrapping a public IPv4. ipaddress
            # reports ::ffff:8.8.8.8 as private, so this passed the gate and
            # sent the whole packet to a public host while the UI said local.
            "http://[::ffff:8.8.8.8]/v1",
            "http://[::ffff:8.8.8.8]:443/v1",
            "http://[::ffff:104.18.0.1]/v1",
            # is_private is True for the unspecified address too.
            "http://0.0.0.0:8080/v1",
            # Cloud metadata, the standard SSRF target.
            "http://169.254.169.254/v1",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(SERVER.DashboardError):
                    SERVER.validate_llm_base_url(bad)

    def test_private_address_predicate_unwraps_and_rejects(self) -> None:
        import ipaddress

        for good in ("127.0.0.1", "::1", "192.168.1.20", "10.0.0.2", "fd7a:115c::1", "fe80::1"):
            with self.subTest(good=good):
                self.assertTrue(SERVER.is_private_address(ipaddress.ip_address(good)))
        for bad in ("8.8.8.8", "::ffff:8.8.8.8", "0.0.0.0", "169.254.169.254", "224.0.0.1"):
            with self.subTest(bad=bad):
                self.assertFalse(SERVER.is_private_address(ipaddress.ip_address(bad)))

    def test_post_rejects_cross_site_and_non_json_bodies(self) -> None:
        """The loopback bind and the Host header are not a CSRF defense.

        A page on any other origin can POST to 127.0.0.1 with the browser
        setting Host for it, which mattered once /api/ask started sending the
        ledger to a caller-supplied base URL.
        """
        handler_cls = SERVER.make_handler(self.service)
        handler = handler_cls.__new__(handler_cls)

        def with_headers(**headers):
            handler.headers = headers
            return handler

        self.assertTrue(with_headers(**{"Sec-Fetch-Site": "same-origin"})._same_site())
        self.assertTrue(with_headers(**{"Sec-Fetch-Site": "none"})._same_site())
        self.assertFalse(with_headers(**{"Sec-Fetch-Site": "cross-site"})._same_site())
        self.assertFalse(with_headers(**{"Sec-Fetch-Site": "same-site"})._same_site())
        # No fetch metadata: fall back to Origin.
        self.assertFalse(
            with_headers(Origin="http://evil.example", Host="127.0.0.1:8765")._same_site()
        )
        self.assertTrue(
            with_headers(Origin="http://127.0.0.1:8765", Host="127.0.0.1:8765")._same_site()
        )
        # Neither header means a non-browser client, which the loopback bind
        # already governs.
        self.assertTrue(with_headers(Host="127.0.0.1:8765")._same_site())

        # A cross-site fetch the attacker cannot read is limited to the
        # CORS-simple content types, none of which is application/json.
        handler.headers = {"Content-Type": "text/plain;charset=UTF-8", "Content-Length": "2"}
        with self.assertRaisesRegex(SERVER.DashboardError, "application/json"):
            handler._read_json()

    def test_ask_rejects_missing_settings_and_public_hosts_before_any_send(self) -> None:
        base = {"question": "Am I on track?", "scenarioAssumptions": {}, "includeRecentTransactions": False}
        with self.assertRaisesRegex(SERVER.DashboardError, "model settings"):
            self.service.ask(dict(base))
        with self.assertRaisesRegex(SERVER.DashboardError, "own network"):
            self.service.ask({**base, "llm": {"baseUrl": "http://api.example.com/v1"}})

    def test_all_scenario_types_run_through_stack_data(self) -> None:
        requests = {
            "monthly-savings": {"monthlyBudgetChange": 100},
            "recurring-expense-reduction": {"monthlyReduction": 50},
            "emergency-fund-runway": {"emergencyFundChange": 1000, "monthlyExpenseChange": -100},
            "debt-payment-change": {"monthlyPaymentChange": 75},
            "savings-rate-change": {"targetRatePercent": 20},
            "investment-contribution-change": {"monthlyContributionChange": 150},
        }
        for scenario_type, inputs in requests.items():
            with self.subTest(scenario_type=scenario_type):
                response = self.service.run_scenario({"type": scenario_type, "inputs": inputs})
                self.assertEqual(response["scenarioType"], scenario_type)
                self.assertEqual(response["source"]["calculationAuthority"], "stack-data")
                self.assertFalse(contains_forbidden_key(response))


class FinanceHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        service = SERVER.FinanceService(STACK_ROOT, FIXTURE)
        cls.httpd = SERVER.ThreadingHTTPServer((SERVER.LOOPBACK_HOST, 0), SERVER.make_handler(service))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def test_loopback_api_and_security_headers(self) -> None:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/finance") as response:
            payload = json.load(response)
            self.assertEqual(response.status, 200)
            self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            self.assertFalse(contains_forbidden_key(payload))

    def test_non_loopback_host_header_is_rejected(self) -> None:
        connection = http.client.HTTPConnection("127.0.0.1", self.port)
        connection.request("GET", "/api/finance", headers={"Host": "finance.example.com"})
        response = connection.getresponse()
        self.assertEqual(response.status, 403)
        connection.close()

    def test_static_app_has_no_external_runtime_dependencies(self) -> None:
        for filename in ("index.html", "styles.css", "app.js"):
            content = (APP_ROOT / filename).read_text(encoding="utf-8")
            self.assertNotRegex(content, r"https?://(?!127\.0\.0\.1)")
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/") as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"This month, in one place.", response.read())


if __name__ == "__main__":
    unittest.main()
