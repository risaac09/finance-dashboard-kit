# Walkthrough

Nine steps, CSV first and Plaid second. Each step has a prompt in a quote block that you can paste into your AI assistant. The assistant already knows the house rules from `AGENTS.md`, so you don't need to repeat them.

Expect about an hour for steps 1 to 5. Plaid adds another half hour, plus however long their signup takes.

## 1. Make it your own private repo

If you used `gh repo create ... --template` from the README, you already have one. Check:

```bash
gh repo view --json visibility,nameWithOwner
```

It must say `PRIVATE`. Every sync commits your transactions into this repo.

> Confirm this repo is private and that `origin` points at my own GitHub account, then show me what is in `data/`.

## 2. Add your accounts and import one CSV

Download a CSV of the last month or two from your bank's website. Put it somewhere outside the repo, such as `~/Downloads`.

Add the account to `data/accounts.json`. A checking account looks like this:

```json
[
  {
    "id": "acct-mybank-checking",
    "name": "Checking",
    "institution": "My Bank",
    "kind": "asset",
    "type": "checking",
    "role": "personal",
    "balance": 0,
    "asOf": "2026-01-01",
    "includeInNetWorth": true,
    "includeInSpending": true
  }
]
```

Then run a dry run, and import once it looks right:

```bash
scripts/sd-fin-import ~/Downloads/checking.csv --account acct-mybank-checking --dry-run
scripts/sd-fin-import ~/Downloads/checking.csv --account acct-mybank-checking
scripts/sd-balance acct-mybank-checking 2450.18
```

If purchases come in as positive numbers, add `--flip`. If the importer can't find the date, amount or description columns, your bank uses headers it doesn't know yet.

> Help me add my checking account to `data/accounts.json`, then dry-run `sd-fin-import` on `~/Downloads/<file>.csv`. If the columns don't match, show me the CSV header (not the rows) and tell me what to change.

Repeat for each card and account. Credit cards are `"kind": "liability"`, `"type": "credit-card"`, with a negative balance.

## 3. Tell it about your budget

Open `data/budget.json` and replace the `null`s: take-home pay, how often it lands, the next payday, and fixed costs like rent and subscriptions. Leave category ceilings empty until you've watched a month or two of real spending. `schemas/budget.schema.json` lists everything else it understands (goals, a known future change in income).

> Walk me through `data/budget.json` one field at a time. Ask me for each number, and don't guess any of them.

## 4. Categorize and report

```bash
scripts/sd-fin-categorize --all
scripts/sd-fin-report
```

The first command applies `registry/finance-rules.json`. The second writes `reports/finance-latest.md` and the dashboard's data. Read the Markdown report. Anything filed under `other` is a rule you haven't written yet.

> Read `reports/finance-latest.md` and list the merchants that landed in `other`. Propose rules for `registry/finance-rules.json` that would catch them, show me the diff, and wait for my yes.

## 5. Open the dashboard

```bash
scripts/finance-dashboard-open.sh
```

It starts a server bound to `127.0.0.1:8765` and opens your browser. Running it again reuses the server. On Linux, run `python3 dashboard/server.py --stack-finance .` and open `http://127.0.0.1:8765` yourself.

Commit what you have:

```bash
git add data registry && git commit -m "First import" && git push
```

## 6. Plaid, in sandbox

Sign up at [dashboard.plaid.com](https://dashboard.plaid.com/signup) and copy your `client_id` and sandbox `secret`. Put them in a file outside the repo:

```bash
mkdir -p ~/.secrets && chmod 700 ~/.secrets
```

Then create `~/.secrets/plaid.env` in your editor (not through your AI assistant) with:

```
PLAID_CLIENT_ID=your_client_id
PLAID_SECRET=your_sandbox_secret
PLAID_ENV=sandbox
```

Link a sandbox bank. This opens Plaid's own page in your browser, and no token ever shows up in your terminal:

```bash
scripts/sd-fin-plaid-pull --add-link --item-name sandbox
```

In sandbox, pick any institution and sign in with Plaid's test credentials (`user_good` / `pass_good`). Then sync:

```bash
scripts/sd-fin-plaid-pull
```

The first sync lists the Plaid accounts it found and asks you to map each one to an `acct-` id. That's step 8. For sandbox, add throwaway accounts and delete them afterwards.

> Read the docstring at the top of `scripts/sd-fin-plaid-pull` and explain the sync to me in plain words: what it saves, where, and when it refuses to run. Don't open `registry/plaid-tokens.json`.

## 7. Plaid, for real

Plaid has to approve your account for production. What it costs and how many banks you can link depends on their current terms, so read them on their site. Once you're approved, change `PLAID_SECRET` and `PLAID_ENV=production` in `~/.secrets/plaid.env`, then link each bank:

```bash
scripts/sd-fin-plaid-pull --add-link --item-name mybank
```

The `--item-name` is your own label for that bank login. One login can cover several accounts.

If Hosted Link doesn't cover your bank, the docstring describes a fallback through Plaid's Quickstart. It ends with `--add-access-token`, which reads the token from your terminal with echo off. Never type a token as an argument.

## 8. Map Plaid accounts to yours

The sync prints each unmapped account as an item name in brackets and a long Plaid account id. Map each one:

```bash
scripts/sd-fin-plaid-map mybank PLAID_ACCOUNT_ID acct-mybank-checking
scripts/sd-fin-plaid-map mybank PLAID_ACCOUNT_ID acct-mybank-checking --apply
```

The first line is a dry run. Leaving an account unmapped on purpose is fine, for example a joint account you don't track.

> The last sync printed unmapped accounts. Match each one to an account in `data/accounts.json` by its name and type, show me the `sd-fin-plaid-map` commands as a dry run, and wait for my yes before `--apply`.

## 9. The everyday loop

```bash
git switch main && git pull
scripts/sd-fin-plaid-pull
scripts/sd-fin-report
git add data && git commit -m "Sync" && git push
scripts/finance-dashboard-open.sh
```

The sync only saves from a clean `main` that matches `origin/main`, which is why the loop starts with a pull and ends with a push.

Some other things you can do:

- Flag spending you split with someone: `scripts/sd-fin-shared --search "grocer"`, or tick the box on the dashboard's Transactions tab.
- Fix a balance by hand: `scripts/sd-balance acct-id 1234.56`.
- Try a what-if: `scripts/sd-fin-scenario --help`.
- Export your data: the dashboard's Transactions tab has CSV export buttons.

## When something breaks

Every script stops with a message that says what went wrong. Paste that message into your assistant, not your data.

> `<script>` printed this error: `<paste>`. Read that script's docstring and tell me what it means and the smallest fix.
