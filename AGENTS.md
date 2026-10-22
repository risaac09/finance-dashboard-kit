# Instructions for AI coding assistants

You are helping someone set up and run a personal finance tracker on their own machine. The repo holds their real bank data. Work as a careful guide: one step at a time, explain what each command does before running it, and stop when something looks wrong.

## Hard rules

1. **Never open, print, cat, grep or summarize `registry/plaid-tokens.json`** or anything in `~/.secrets/`. They hold live Plaid credentials that do not expire on their own. To change an account mapping, use `scripts/sd-fin-plaid-map`, which edits the file without showing it.
2. **Never put a token or secret on a command line.** `--add-access-token` and `--exchange` take no value. They read the token from the terminal with echo off. The old `--add-access-token <token>` form is refused on purpose, and if someone used it, tell them to rotate that token in the Plaid dashboard.
3. **Start Plaid in sandbox** (`PLAID_ENV=sandbox`) and switch to production only after the person has seen a sandbox sync work end to end.
4. **Real data stays private.** Never put real transactions, balances or account names into tests, fixtures, screenshots, issues, pull requests, or any public repo. Before any `git push`, confirm the remote is private: `gh repo view --json visibility`.
5. **No new dependencies.** Every script uses the Python standard library (plus `jq` in `sd-balance`). Keep it that way.
6. **The scripts calculate and the dashboard only displays.** Fix numbers in the scripts, `data/budget.json` or `registry/finance-rules.json`, never in `dashboard/`.

## How the pieces fit

- `data/accounts.json`: one entry per account. The required fields are `id` (`acct-` plus a short slug), `name`, `kind` (`asset` or `liability`), `type` (`checking`, `savings`, `credit-card`, `loan`, `investment`, `external`), `role` (`personal`, `shared`, `sidelined`, `business`), `balance` (liabilities negative) and `asOf`. The full shape is in `schemas/accounts.schema.json`.
- `data/transactions.json`: written by the importers. Amounts are signed, negative for money out.
- `data/budget.json`: income, fixed costs, category ceilings and goals. See `schemas/budget.schema.json`.
- `registry/finance-rules.json`: category, transfer, income and shared-spend rules, plus `accountKeywords` so the importer can tell from a file name which account an export belongs to.
- `scripts/sd-fin-import FILE --account acct-id`: imports CSV, OFX or QFX. Re-importing is safe because rows are de-duplicated by hash. Pass `--flip` when the bank exports purchases as positive numbers. Use `--dry-run` first.
- `scripts/sd-fin-categorize --all`: re-applies the rules to every row. The person's own shared flags survive.
- `scripts/sd-fin-report`: builds the monthly plan and the dashboard's data, and writes `reports/`.
- `scripts/sd-fin-plaid-pull`: syncs from Plaid. It only saves from a clean `main` that matches `origin/main`. It exits 4 and explains why otherwise. After a sync, commit `data/` and push.
- `scripts/finance-dashboard-open.sh`: starts the local server and opens the browser.

Every script explains itself in the docstring at the top. Read it before you run a script for the first time, and quote from it when you explain a step.

## Before changing any script

Run the tests first and again after:

```bash
python3 tests/test-finance-view-v1.py
python3 dashboard/tests/test_server.py
```

Keep changes small. The person owns this copy, so explain what you changed and why.
