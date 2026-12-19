# finance-dashboard-kit

A personal finance dashboard that runs on your own laptop. It reads your bank through your own Plaid developer account, or through CSV exports, and keeps every number in plain JSON files inside a private git repo that you own. Nothing in it calls home, and no company sits between you and your bank.

I built this for myself because I wanted to see where my money went without handing my bank logins to an app whose business model is my data. I've run my own money through it since the summer of 2026. This is the same code with my data, my rules and my accounts taken out, plus a walkthrough so you can set it up with an AI coding assistant beside you.

It asks some work of you. You make a Plaid account, you read a docstring or two, and you commit your own ledger. That work keeps your data on your machine, and I left it in on purpose.

## What you get

- **Importers** for CSV, OFX and QFX exports, plus a Plaid sync that pulls balances and transactions on demand.
- **Rules** you own (`registry/finance-rules.json`) that categorize transactions, spot transfers and card payments, and flag spending you split with someone.
- **A report** (`scripts/sd-fin-report`) that turns the ledger into a monthly plan, a runway, goals and alerts, written as Markdown and as JSON for the dashboard.
- **A local dashboard** at `http://127.0.0.1:8765`, which only your own machine can reach.
- **Scenarios** (`scripts/sd-fin-scenario`) for what-ifs, like a smaller recurring bill or a different savings rate, that never touch your real files.

Every script uses only the Python standard library. Nothing to install from pip or npm.

## Where your data lives, and who can see it

| Thing | Where | Leaves your machine? |
|---|---|---|
| Transactions, accounts, budget | `data/*.json` | Only to the private git remote you choose |
| Plaid access tokens | `registry/plaid-tokens.json` (gitignored, mode 0600) | Never |
| Plaid client id and secret | `~/.secrets/plaid.env`, outside the repo | Never |
| Bank data in transit | Plaid's API, over HTTPS | Between Plaid and you only |

Keep your copy **private**. The `.gitignore` keeps tokens out of git, but your transactions are meant to be committed, so the repo they go into has to be private.

## Start here

1. Make your own private copy:
   ```bash
   gh repo create my-finances --private --template risaac09/finance-dashboard-kit --clone
   ```
   (Or use the **Use this template** button on GitHub, choose **Private**, and clone it.)
2. Open the folder in your AI coding assistant (Claude Code, Codex, Cursor, whatever you use) and say: *"Read AGENTS.md and WALKTHROUGH.md, then walk me through setup one step at a time."*
3. Follow [WALKTHROUGH.md](WALKTHROUGH.md). Start with one CSV export and add Plaid once the first report looks right.

`AGENTS.md` tells your assistant the house rules: never open the token file, never paste a token into a command, start Plaid in sandbox, and keep your real data out of anything public.

## Requirements

- macOS. The launcher uses `open` and `~/Library/Logs`. Linux works if you start the server by hand (see the walkthrough).
- `python3` 3.9 or later, `git`, and `jq` (only `sd-balance` uses it).
- The [GitHub CLI](https://cli.github.com) if you want the one-line repo setup.
- A free [Plaid developer account](https://dashboard.plaid.com/signup) if you want automatic syncing. CSV import needs nothing extra.

## Updates

This repo is generated from my private copy of the tracker, so fixes land here whenever I re-export. To pull them into your copy, add this repo as a second remote and merge what you want. Your `data/` and `registry/finance-rules.json` stay yours.

## License

MIT. See [LICENSE](LICENSE).
