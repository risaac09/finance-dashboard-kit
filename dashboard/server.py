#!/usr/bin/env python3
"""Loopback-only server for the private finance dashboard.

The server invokes stack-finance's governed reporter and scenario adapter with
fixed executable paths and argv lists. It never reads Plaid state, account
registries, or canonical finance JSON directly.
"""

from __future__ import annotations

import argparse
import copy
import ipaddress
import json
import mimetypes
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


APP_ROOT = Path(__file__).resolve().parent
# The finance system lives in the sibling stack-finance clone. STACK_FINANCE_ROOT
# points the server (and its tests) elsewhere, e.g. from a worktree, whose
# siblings are not the home directory's.
STACK_ROOT_ENV = "STACK_FINANCE_ROOT"
DEFAULT_STACK_ROOT = Path(__file__).resolve().parents[1]  # starter layout: dashboard/server.py -> up 1 -> repo root
LOOPBACK_HOST = "127.0.0.1"
DEFAULT_PORT = 8771
MAX_REQUEST_BYTES = 64 * 1024
MONTH_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
# Cloud metadata endpoints. They are link-local and would otherwise be allowed
# through with the rest of link-local; they are the standard SSRF target and
# have no legitimate use as a local model endpoint.
BLOCKED_ADDRESSES = {
    ipaddress.ip_address("169.254.169.254"),
    ipaddress.ip_address("fd00:ec2::254"),
}
STATIC_FILES = {
    "/": "index.html",
    "/index.html": "index.html",
    "/styles.css": "styles.css",
    "/app.js": "app.js",
}
REQUIRED_VIEW_SECTIONS = {
    "schemaVersion",
    "generatedAt",
    "reportingMonth",
    "currency",
    "source",
    "freshness",
    "coverageGaps",
    "accounts",
    "monthlyPlan",
    "cashPosition",
    "pacing",
    "netWorth",
    "runway",
    "categories",
    "goals",
    "alerts",
    "accountActions",
    "staleFacts",
    "transactions",
}
FORBIDDEN_PUBLIC_KEYS = {
    "accountid",
    "access_token",
    "accesstoken",
    "client_id",
    "clientid",
    "plaidaccountid",
    "plaiditemid",
    "secret",
    "token",
    "cursor",
}


LLM_TIMEOUT_SECONDS = 120
LLM_MAX_ANSWER_TOKENS = 700
LLM_SYSTEM_PROMPT = (
    "You are a careful personal-finance assistant. Answer only from the JSON "
    "context packet provided. The packet is governed ledger data: never "
    "recalculate its totals and never invent numbers. If the packet lacks the "
    "answer, say so plainly. Amounts are in the packet's currency (USD unless "
    "stated). Structure the answer as: current ledger facts, then scenario "
    "assumptions (if any), then strategic suggestions. Cite the reporting "
    "period and data freshness. Never suggest payments, transfers, trades, "
    "cancellations, or changes to the canonical data. Be concise."
)


class DashboardError(RuntimeError):
    """Safe error for the local UI."""


class ContractError(DashboardError):
    """The Tier 1 contract is missing or malformed."""


def validate_month(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if not MONTH_RE.fullmatch(value):
        raise DashboardError("Reporting month must use YYYY-MM.")
    return value


def is_private_address(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Whether one resolved address may receive the packet.

    `is_private` alone is not enough. It returns True for 0.0.0.0, and it
    returns True for an IPv4-mapped IPv6 address wrapping a *public* IPv4,
    because ipaddress evaluates ::ffff:8.8.8.8 against the IPv6 tables instead
    of unwrapping it. That made http://[::ffff:8.8.8.8]/v1 pass the "your own
    network" gate and ship the whole packet off-network. Unwrap first, then
    require the address to land in an explicitly allowed range.
    """
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    if addr in BLOCKED_ADDRESSES:
        return False
    # Loopback and link-local are checked before the reject list: ::1 reports
    # is_reserved, and link-local traffic cannot leave the link, so it is not
    # an exfiltration path. mDNS names routinely resolve to fe80::/10.
    if addr.is_loopback or addr.is_link_local:
        return True
    if addr.is_unspecified or addr.is_multicast or addr.is_reserved:
        return False
    return addr.is_private


def is_private_llm_host(host: str) -> bool:
    """Only loopback, .local (mDNS), and RFC1918 hosts may receive the packet.

    A literal IP is judged by is_private_address. A `.local` name is trusted by
    shape rather than by what it resolves to, deliberately: RFC 6762 reserves
    `.local` for mDNS and macOS routes it to Bonjour instead of unicast DNS, so
    a search domain cannot redirect it, and on a dual-stack home network the
    right answer often *is* globally routable. mini.local resolves to a Comcast
    delegated /64 address today; requiring every resolved address to be private
    would reject the one endpoint this feature exists to reach.

    Residual risk, accepted: another device on the same LAN can claim a
    `.local` name. That requires LAN presence and requires you to type that
    name into the endpoint field.
    """
    host = host.strip("[]").lower()
    if not host:
        return False
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        return is_private_address(ipaddress.ip_address(host))
    except ValueError:
        return False


def validate_llm_base_url(raw: object) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise DashboardError("Enter a local model endpoint before asking.")
    parts = urlsplit(raw.strip())
    if parts.scheme != "http" or not parts.hostname:
        raise DashboardError("The model endpoint must be an http:// URL on your own network.")
    if parts.query or parts.fragment or parts.username or parts.password:
        raise DashboardError("The model endpoint must be a plain base URL.")
    if not is_private_llm_host(parts.hostname):
        raise DashboardError(
            "The model endpoint must stay on your own network: localhost, a .local name, or a private IP."
        )
    return raw.strip().rstrip("/")


def validate_view(view: object) -> dict:
    if not isinstance(view, dict):
        raise ContractError("Finance data is not a JSON object.")
    if view.get("schemaVersion") != "finance-view-v1":
        raise ContractError("Unsupported finance contract. Expected finance-view-v1.")
    missing = sorted(REQUIRED_VIEW_SECTIONS - set(view))
    if missing:
        raise ContractError("Finance contract is missing required sections: " + ", ".join(missing))
    source = view.get("source")
    # "stack-data" is the protocol constant the governed view carries; it did not
    # change when the finance system moved to stack-finance.
    if not isinstance(source, dict) or source.get("calculationAuthority") != "stack-data":
        raise ContractError("Finance contract calculation authority is not stack-data.")
    for key in ("accounts", "categories", "transactions", "alerts"):
        if not isinstance(view.get(key), list):
            raise ContractError(f"Finance contract section {key} must be a list.")
    return view


def without_keys(value, forbidden: set[str]):
    if isinstance(value, dict):
        return {
            key: without_keys(item, forbidden)
            for key, item in value.items()
            if key.lower() not in forbidden
        }
    if isinstance(value, list):
        return [without_keys(item, forbidden) for item in value]
    return value


def public_view(raw_view: dict) -> dict:
    """Return the local-browser projection, excluding identifiers and source files."""
    view = copy.deepcopy(validate_view(raw_view))
    view = without_keys(view, FORBIDDEN_PUBLIC_KEYS)
    for account in view["accounts"]:
        account.pop("institution", None)
    for transaction in view["transactions"]:
        transaction.pop("id", None)
        transaction.pop("source", None)
        transaction.pop("searchText", None)
    return view


def assert_public_packet_safe(packet: object) -> None:
    if isinstance(packet, dict):
        for key, value in packet.items():
            if key.lower() in FORBIDDEN_PUBLIC_KEYS:
                raise ContractError("A forbidden identifier reached the browser projection.")
            assert_public_packet_safe(value)
    elif isinstance(packet, list):
        for item in packet:
            assert_public_packet_safe(item)


def default_stack_root() -> Path:
    override = os.environ.get(STACK_ROOT_ENV, "").strip()
    return Path(override).expanduser() if override else DEFAULT_STACK_ROOT


class FinanceService:
    def __init__(self, stack_root: Path, fixture: Path | None = None):
        self.stack_root = stack_root.resolve()
        self.reporter = self.stack_root / "scripts" / "sd-fin-report"
        self.scenario = self.stack_root / "scripts" / "sd-fin-scenario"
        self.fixture = fixture.resolve() if fixture else None

    def _run_json(self, command: list[str], *, stdin: dict | None = None) -> dict:
        try:
            completed = subprocess.run(
                command,
                cwd=self.stack_root,
                input=None if stdin is None else json.dumps(stdin),
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            )
            return json.loads(completed.stdout)
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            raise DashboardError("The governed finance command failed. Check the local terminal.") from exc

    def load_raw_view(self, month: str | None = None) -> dict:
        month = validate_month(month)
        if self.fixture:
            try:
                return validate_view(json.loads(self.fixture.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError) as exc:
                raise ContractError("The test fixture is unreadable or malformed.") from exc
        if not self.reporter.is_file():
            raise DashboardError("The finance reporter was not found at the configured path.")
        command = [str(self.reporter)]
        if month:
            command.extend(["--month", month])
        command.append("--json")
        return validate_view(self._run_json(command))

    def dashboard(self, month: str | None = None) -> dict:
        packet = public_view(self.load_raw_view(month))
        assert_public_packet_safe(packet)
        return packet

    def run_scenario(self, request: dict, month: str | None = None) -> dict:
        month = validate_month(month)
        if not isinstance(request, dict):
            raise DashboardError("Scenario request must be a JSON object.")
        if not self.scenario.is_file():
            raise DashboardError("The finance scenario adapter was not found.")
        command = [str(self.scenario)]
        if self.fixture:
            command.extend(["--view", str(self.fixture)])
        elif month:
            command.extend(["--month", month])
        packet = self._run_json(command, stdin=request)
        assert_public_packet_safe(packet)
        return packet

    def query_preview(self, request: dict, month: str | None = None) -> dict:
        if not isinstance(request, dict):
            raise DashboardError("Query preview request must be a JSON object.")
        question = request.get("question")
        if not isinstance(question, str) or not question.strip():
            raise DashboardError("Enter a question before building a context preview.")
        if len(question) > 2000:
            raise DashboardError("Question is too long.")
        assumptions = request.get("scenarioAssumptions", {})
        if not isinstance(assumptions, dict):
            raise DashboardError("Scenario assumptions must be a JSON object.")
        include_transactions = request.get("includeRecentTransactions", False)
        if not isinstance(include_transactions, bool):
            raise DashboardError("includeRecentTransactions must be true or false.")

        view = self.dashboard(month)
        plan_fields = (
            "status",
            "statedIncome",
            "incomeKnown",
            "fixedCosts",
            "savingsTarget",
            "spendingCeiling",
            "safeToSpend",
            "observedIncome",
            "personalSpend",
            "observedNet",
            "plannedSurplus",
        )
        worth_fields = (
            "personalAssets",
            "personalLiabilities",
            "personalNetWorth",
            "liquidPersonalCash",
            "investmentAssets",
            "creditLiabilities",
        )
        context = {
            "schemaVersion": "finance-query-context-v1",
            "transmissionStatus": "not-sent",
            "question": question.strip(),
            "reportingPeriod": view["reportingMonth"],
            "generatedAt": view["generatedAt"],
            "freshness": {
                "transactions": view["freshness"]["transactions"]["status"],
                "accounts": view["freshness"]["accounts"]["status"],
                "staleFacts": view["staleFacts"],
            },
            "sourceSections": ["monthlyPlan", "netWorth", "categories", "accounts", "alerts"],
            "ledgerFacts": {
                "monthlyPlan": {key: view["monthlyPlan"].get(key) for key in plan_fields},
                "netWorth": {key: view["netWorth"].get(key) for key in worth_fields},
                "categories": view["categories"],
                "accounts": view["accounts"],
                "alerts": view["alerts"],
            },
            "userControlledScenarioAssumptions": assumptions,
            "responseContract": {
                "requiredSections": [
                    "currentLedgerFacts",
                    "scenarioAssumptions",
                    "strategicSuggestions",
                ],
                "mustCite": ["reportingPeriod", "sourceSections", "freshness"],
                "prohibitedActions": [
                    "payments",
                    "transfers",
                    "trades",
                    "cancellations",
                    "canonicalDataChanges",
                ],
            },
        }
        if include_transactions:
            context["sourceSections"].append("transactions")
            context["ledgerFacts"]["recentTransactions"] = [
                {
                    key: transaction.get(key)
                    for key in (
                        "date",
                        "merchant",
                        "amount",
                        "personalAmount",
                        "category",
                        "kind",
                        "accountName",
                    )
                }
                for transaction in view["transactions"][:10]
            ]
        assert_public_packet_safe(context)
        return context

    def _llm_json(self, url: str, payload: dict | None = None) -> dict:
        request = urllib.request.Request(
            url,
            data=None if payload is None else json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="GET" if payload is None else "POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=LLM_TIMEOUT_SECONDS) as response:
                return json.loads(response.read().decode("utf-8"))
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            raise DashboardError(
                "The local model endpoint did not answer. Check that it is running and reachable."
            ) from exc

    def _resolve_model(self, base_url: str, requested: object) -> str:
        if isinstance(requested, str) and requested.strip():
            return requested.strip()
        listing = self._llm_json(f"{base_url}/models")
        models = listing.get("data") or []
        if not models or not isinstance(models[0], dict) or not models[0].get("id"):
            raise DashboardError("The local model endpoint reported no loaded models.")
        return str(models[0]["id"])

    def ask(self, request: dict, month: str | None = None) -> dict:
        if not isinstance(request, dict):
            raise DashboardError("Ask request must be a JSON object.")
        llm = request.get("llm")
        if not isinstance(llm, dict):
            raise DashboardError("Ask request must include local model settings.")
        base_url = validate_llm_base_url(llm.get("baseUrl"))
        packet = self.query_preview(request, month)
        model = self._resolve_model(base_url, llm.get("model"))
        packet["transmissionStatus"] = f"sent-local:{urlsplit(base_url).hostname}"
        completion = self._llm_json(
            f"{base_url}/chat/completions",
            {
                "model": model,
                "temperature": 0.2,
                "max_tokens": LLM_MAX_ANSWER_TOKENS,
                "messages": [
                    {"role": "system", "content": LLM_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": "Context packet:\n"
                        + json.dumps(packet, ensure_ascii=False)
                        + "\n\nQuestion: "
                        + packet["question"],
                    },
                ],
            },
        )
        try:
            answer = completion["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise DashboardError("The local model returned an unexpected response shape.") from exc
        if not isinstance(answer, str) or not answer.strip():
            raise DashboardError("The local model returned an empty answer.")
        return {"answer": answer.strip(), "model": model, "packet": packet}


def make_handler(service: FinanceService):
    class FinanceHandler(BaseHTTPRequestHandler):
        server_version = "FinanceDashboard/1"

        def log_message(self, format, *args):  # noqa: A002
            return

        def _allowed_host(self) -> bool:
            host = self.headers.get("Host", "").split(":", 1)[0].lower()
            return host in {"127.0.0.1", "localhost"}

        def _same_site(self) -> bool:
            """Whether a state-changing request came from this page, not another site.

            _allowed_host is not a CSRF defense. A cross-site request from any
            page you happen to be visiting carries Host: 127.0.0.1:8765 too,
            because the browser sets Host from the URL it was pointed at. That
            mattered once /api/ask existed, since /api/ask makes the server
            send the whole ledger to a caller-supplied base URL.

            Sec-Fetch-Site is sent by every current browser and cannot be set
            by page script, so it is the primary check; Origin is the fallback.
            A request carrying neither is not from a browser (curl, the test
            suite), and is allowed, which is the same trust boundary the
            loopback bind already draws.
            """
            site = self.headers.get("Sec-Fetch-Site")
            if site is not None:
                return site.lower() in {"same-origin", "none"}
            origin = self.headers.get("Origin")
            if origin is None:
                return True
            host = self.headers.get("Host", "")
            return origin.lower() == f"http://{host}".lower()

        def _headers(self, status: int, content_type: str, length: int, *, private=False):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(length))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "img-src 'self' data:; font-src 'none'; connect-src 'self'; "
                "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            )
            self.send_header("Cache-Control", "no-store" if private else "no-cache")
            self.end_headers()

        def _send_bytes(self, status: int, body: bytes, content_type: str, *, private=False):
            self._headers(status, content_type, len(body), private=private)
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict):
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, body, "application/json; charset=utf-8", private=True)

        def _query_month(self) -> str | None:
            query = parse_qs(urlsplit(self.path).query)
            values = query.get("month", [])
            if len(values) > 1:
                raise DashboardError("Only one reporting month may be requested.")
            return validate_month(values[0] if values else None)

        def _read_json(self) -> dict:
            # Requiring application/json is the second half of the CSRF fix and
            # stands on its own: a cross-site fetch that never gets read by the
            # attacker (mode: "no-cors") is restricted to the CORS-simple
            # content types, and application/json is not one of them, so it
            # cannot reach this handler at all.
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                raise DashboardError("Request body must be sent as application/json.")
            raw_length = self.headers.get("Content-Length", "")
            try:
                length = int(raw_length)
            except ValueError as exc:
                raise DashboardError("Invalid request length.") from exc
            if length < 0 or length > MAX_REQUEST_BYTES:
                raise DashboardError("Request body is too large.")
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise DashboardError("Request body must be valid JSON.") from exc

        def do_GET(self):  # noqa: N802
            if not self._allowed_host():
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Loopback host required."})
                return
            path = urlsplit(self.path).path
            try:
                if path == "/api/finance":
                    self._send_json(HTTPStatus.OK, service.dashboard(self._query_month()))
                    return
                filename = STATIC_FILES.get(path)
                if not filename:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
                    return
                body = (APP_ROOT / filename).read_bytes()
                content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
                if content_type.startswith("text/") or content_type == "application/javascript":
                    content_type += "; charset=utf-8"
                self._send_bytes(HTTPStatus.OK, body, content_type)
            except DashboardError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            except OSError:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Static asset unavailable."})

        def do_POST(self):  # noqa: N802
            if not self._allowed_host():
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Loopback host required."})
                return
            if not self._same_site():
                self._send_json(
                    HTTPStatus.FORBIDDEN, {"error": "Cross-site requests are not accepted."}
                )
                return
            path = urlsplit(self.path).path
            try:
                request = self._read_json()
                month = self._query_month()
                if path == "/api/scenario":
                    self._send_json(HTTPStatus.OK, service.run_scenario(request, month))
                elif path == "/api/query/preview":
                    self._send_json(HTTPStatus.OK, service.query_preview(request, month))
                elif path == "/api/ask":
                    self._send_json(HTTPStatus.OK, service.ask(request, month))
                else:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
            except DashboardError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return FinanceHandler


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--stack-finance",
        "--stack-data",  # the old spelling, kept as an alias for one cycle
        dest="stack_root",
        type=Path,
        default=default_stack_root(),
    )
    parser.add_argument("--fixture", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("port must be between 1024 and 65535")
    if args.fixture:
        allowed = (APP_ROOT / "tests" / "fixtures").resolve()
        fixture = args.fixture.resolve()
        try:
            fixture.relative_to(allowed)
        except ValueError:
            parser.error("fixture must be under apps/finance/tests/fixtures")
    return args


def main() -> int:
    args = parse_args()
    service = FinanceService(args.stack_root, args.fixture)
    server = ThreadingHTTPServer((LOOPBACK_HOST, args.port), make_handler(service))
    print(f"Private finance dashboard: http://{LOOPBACK_HOST}:{args.port}")
    print("Press Control-C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
