"""Shared helpers for the personal finance tracker (stdlib only).

Sign convention everywhere: amount is signed. Negative is money out (spend),
positive is money in (income, refund, card payment received). Account balances
follow the same rule: assets positive, liabilities negative.
"""

import functools
import hashlib
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
REGISTRY = os.path.join(ROOT, "registry")


def load(name):
    with open(os.path.join(DATA, name), encoding="utf-8") as f:
        return json.load(f)


def save(name, obj):
    path = os.path.join(DATA, name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def rules():
    with open(os.path.join(REGISTRY, "finance-rules.json"), encoding="utf-8") as f:
        return json.load(f)


def norm(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s or "x"


def txn_hash(account_id, date, amount, description):
    key = f"{account_id}|{date}|{amount:.2f}|{norm(description)}"
    return hashlib.sha1(key.encode("utf-8")).hexdigest()


def nth_hash(base, occurrence):
    """The identity the Nth arrival of one content fingerprint owns.

    Occurrence 1 keeps the base hash, so nothing already on file moves. Later
    occurrences derive from it, salted by their number. Derived rather than
    suffixed so every stored hash stays one sha1-shaped value and `id` keeps its
    "t-" + hash[:12] form.

    The sequence is fixed and shared, which is what lets the Plaid lane and the
    CSV lane mint the same identity for the same repeat charge.
    """
    if occurrence <= 1:
        return base
    return hashlib.sha1(f"{base}#{occurrence}".encode("utf-8")).hexdigest()


ID_PREFIX_LEN = 12


def id_prefix_taken(candidate, taken):
    """True when another stored hash already owns candidate's id prefix.

    `id` is "t-" + hash[:12], a truncation, so two hashes that differ can still
    produce one id. validate.sh asserts ids are unique, and an invariant a
    minter does not establish is one nothing can repair: a collision would fail
    the pre-push gate on every push with no code path to resolve it. So the
    minters skip such a candidate rather than leaving the guard to discover it.

    Compares against the candidate's own entry as a non-match, so a hash that is
    simply already stored is the caller's duplicate question, not a collision.
    """
    prefix = candidate[:ID_PREFIX_LEN]
    return any(h != candidate and h[:ID_PREFIX_LEN] == prefix for h in taken)


def free_occurrence_hash(base, start, taken):
    """The identity the next arrival of `base` claims, with its occurrence.

    Walks upward from `start`, skipping any occurrence whose id prefix another
    charge already owns. Returning the occurrence lets the CSV lane record how
    many it consumed, so a re-import walks the same path: the rows it skips past
    are persistent, so the walk is stable across runs.
    """
    occurrence = max(1, start)
    while True:
        candidate = nth_hash(base, occurrence)
        if not id_prefix_taken(candidate, taken):
            return candidate, occurrence
        occurrence += 1


def disambiguated_hash(base, taken):
    """A distinct hash for a genuine repeat of an identical charge.

    txn_hash is a content fingerprint, not an identity. Two $4.50 coffees at
    the same shop on the same day hash the same, and the importer used to read
    the second one as a duplicate of the first and drop it, silently
    under-reporting spend against a hard ceiling. Plaid says otherwise: each
    carries its own transaction_id, so the feed already knows they are two
    charges.

    Only the caller can tell a repeat charge from a re-import, so this never
    decides that question. It is called once the caller has established the row
    is new, and it hands back a free hash: the base when nothing owns it, and
    otherwise a stable derivation salted by occurrence number. Derived rather
    than suffixed so every stored hash stays one sha1-shaped value and `id`
    keeps its "t-" + hash[:12] form.

    Free means free on both keys. A candidate whose id prefix another charge
    owns is skipped too, so the ledger's unique-id invariant holds by
    construction rather than by luck.
    """
    occurrence = 1
    while True:
        candidate = nth_hash(base, occurrence)
        if candidate not in taken and not id_prefix_taken(candidate, taken):
            return candidate
        occurrence += 1


def charge_index(existing):
    """(accountId, date, amount) -> {source: count} over rows already on file."""
    idx = {}
    for t in existing:
        key = (t["accountId"], t["date"], round(t["amount"], 2))
        idx.setdefault(key, {})
        src = t.get("source") or ""
        idx[key][src] = idx[key].get(src, 0) + 1
    return idx


def covered_by_other_feed(idx, claimed, account_id, date, amount, source):
    """True when another feed already carries this exact charge.

    txn_hash includes the description, and two feeds describe one charge
    differently: Plaid says "Amazon" where the CSV says "AMAZON MARKEPLACE NA
    PA", so the hash cannot see the collision and the same charge lands twice.
    This compares only what both feeds agree on, and only against rows from a
    *different* source, because two genuine same-day same-amount purchases show
    up in both feeds; the other feed's count is how many this import may match,
    once each. Mutates `claimed` when it matches, so the caller must pass the
    same dict across one import run.
    """
    key = (account_id, date, round(amount, 2))
    others = sum(n for s, n in idx.get(key, {}).items() if s != source)
    if claimed.get(key, 0) < others:
        claimed[key] = claimed.get(key, 0) + 1
        return True
    return False


_WORDLIKE = re.compile(r"^[a-z0-9]+(?: [a-z0-9]+)*$")


def matches(token, text):
    """True when a rule token matches a normalized description.

    A plain substring test is what made the rules misfire. Two-letter and
    common-word tokens matched inside longer words: "bp" hit COX*WEBPAY and
    Amazon order ids like AMAZON MKTPL*BP3OA2NR1, "gas " hit LAS VEGAS, "hair"
    hit CHAIRWORKS, "cafe" hit CAFEPRESS, "on inc" hit VERIZON INC, and "shell"
    hit SEASHELL. On the sharedRules side that was money, not just labelling: a
    false household flag halves the charge against the spending ceiling.

    Narrowing the literals alone could not fix it, because Plaid sends bare
    merchant names, so the descriptor for a real BP fill is exactly "BP" and
    any literal narrow enough to exclude WEBPAY also excludes it. The boundary
    belongs here instead. An alphanumeric token has to sit on word boundaries;
    a token carrying punctuation ("pp*", "tst*", "apple.com", "sq *pickerel")
    keeps the substring behavior it was written for, since those are already
    self-anchoring and a boundary would break them.

    Deliberately not used by detect_account: its keywords include bare digits
    like "0301" matched inside filenames such as capitalone_0301.csv, where the
    underscore is a word character and a boundary test would never fire.
    """
    token = norm(token)
    if not token:
        return False
    if _WORDLIKE.match(token):
        return _bounded(token).search(text) is not None
    return token in text


@functools.lru_cache(maxsize=None)
def _bounded(token):
    """Compiled word-boundary pattern for one rule token.

    Cached explicitly rather than leaning on re's internal cache, which holds
    512 patterns and drops all of them once full. finance-rules.json already
    carries 523 match tokens, so every pass over the rules crossed that line and
    cleared the cache, recompiling most of the set for each of the 2200-plus
    ledger rows a --all re-categorize walks.
    """
    return re.compile(rf"\b{re.escape(token)}\b")


def categorize(description, amount, r=None):
    """Return (category, is_transfer). First matching rule wins."""
    r = r or rules()
    d = norm(description)
    for rule in r.get("transferRules", []):
        if any(matches(m, d) for m in rule["match"]):
            return ("transfer", True)
    if amount > 0:
        for rule in r.get("incomeRules", []):
            if any(matches(m, d) for m in rule["match"]):
                return (rule.get("category", "income"), False)
    for rule in r.get("categoryRules", []):
        if any(matches(m, d) for m in rule["match"]):
            return (rule["category"], False)
    return ("miscellaneous", False)


def shared_flag(description, default_shared=False, r=None):
    """Household-spend flag. A sharedSpend account is definitionally joint, so
    everything on it is shared and the account wins outright. Otherwise the first
    matching sharedRule decides (rules carry their own true/false); if none match,
    it is personal. Shared spending is split with a partner, so the report counts
    it at 50 percent against the personal guardrail."""
    if default_shared:
        return True
    r = r or rules()
    d = norm(description)
    for rule in r.get("sharedRules", []):
        if any(matches(m, d) for m in rule["match"]):
            return bool(rule["shared"])
    return False


def plaid_check_transfer(description, r=None, transaction_code=None, category_primary=None):
    """True if Plaid's own metadata says a row is a check, per plaidCheckRule in
    registry/finance-rules.json. Shared by sd-fin-plaid-pull, which calls this
    live off the raw Plaid transaction, and sd-fin-categorize, which replays it
    off the stored ledger row (description, transactionCode, and subcategory
    standing in for personal_finance_category.primary).

    That stand-in works because every detailed value in Plaid's taxonomy is
    prefixed by its primary: TRANSFER_OUT_WITHDRAWAL implies TRANSFER_OUT, for
    instance. Matching is a prefix check for exactly that reason, so it accepts
    either the bare primary or the stored detailed value without needing a
    second stored field to hold the primary separately.

    Two independent paths. transaction_code "cheque" is Plaid's own enum value
    and needs no corroboration. Otherwise the whole normalized description must
    equal one of the listed descriptors, and category_primary must fall in the
    transfer family. The description path never matches a substring, which is
    what keeps "PAYCHECK" out even though "check" sits inside it; transferRules
    run ahead of incomeRules, so a bare "check" substring rule there would have
    reclassified payroll as a transfer.
    """
    r = r or rules()
    rule = r.get("plaidCheckRule") or {}
    code = norm(transaction_code)
    if code and code in {norm(c) for c in rule.get("transactionCodes", [])}:
        return True
    desc = norm(description)
    if not desc or desc not in {norm(d) for d in rule.get("descriptions", [])}:
        return False
    primary = norm(category_primary)
    if not primary:
        return False
    return any(
        primary == w or primary.startswith(w)
        for w in (norm(p) for p in rule.get("categoryPrimaries", []))
    )


def detect_account(text, r=None):
    """Best-effort account id from a filename or header text."""
    r = r or rules()
    t = norm(text)
    for acct_id, keywords in r.get("accountKeywords", {}).items():
        if any(norm(k) in t for k in keywords):
            return acct_id
    return None
