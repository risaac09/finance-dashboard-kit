(() => {
  "use strict";

  const state = { view: null, packet: null, activeScenario: "monthly-savings", sort: { key: "date", dir: -1 }, filteredTransactions: [] };
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];

  const scenarios = {
    "monthly-savings": {
      title: "Monthly savings",
      short: "Budget adjustment",
      description: "See how a monthly spending increase or decrease changes planned cash savings.",
      fields: [{ name: "monthlyBudgetChange", label: "Monthly budget change", hint: "Positive means more spending", value: 100 }],
    },
    "recurring-expense-reduction": {
      title: "Recurring expense reduction",
      short: "Cut a recurring cost",
      description: "Turn a monthly recurring reduction into monthly and annual savings impact.",
      fields: [{ name: "monthlyReduction", label: "Monthly reduction", hint: "Enter a positive amount", value: 50, min: 0 }],
    },
    "emergency-fund-runway": {
      title: "Emergency-fund runway",
      short: "Change cash or burn",
      description: "Test a cash-buffer change and a monthly expense change against governed runway facts.",
      fields: [
        { name: "emergencyFundChange", label: "Emergency-fund change", hint: "Positive adds cash", value: 1000 },
        { name: "monthlyExpenseChange", label: "Monthly expense change", hint: "Negative reduces burn", value: -100 },
      ],
    },
    "debt-payment-change": {
      title: "Debt-payment change",
      short: "Change monthly payment",
      description: "See the cash-flow effect of increasing or decreasing a monthly debt payment.",
      fields: [{ name: "monthlyPaymentChange", label: "Monthly payment change", hint: "Positive increases the payment", value: 100 }],
    },
    "savings-rate-change": {
      title: "Savings-rate change",
      short: "Set a target rate",
      description: "Translate a target percentage of stated income into a governed monthly savings target.",
      fields: [{ name: "targetRatePercent", label: "Target savings rate (%)", hint: "Between 0 and 100", value: 20, min: 0, max: 100 }],
    },
    "investment-contribution-change": {
      title: "Investment contribution",
      short: "Reallocate savings",
      description: "Move part of the current savings target between cash and investments without changing the total target.",
      fields: [{ name: "monthlyContributionChange", label: "Monthly contribution change", hint: "Positive redirects cash to investments", value: 150 }],
    },
  };

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function clear(element) {
    element.replaceChildren();
    return element;
  }

  function money(value, currency = state.view?.currency || "USD") {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "Not available";
    return new Intl.NumberFormat("en-US", {
      style: "currency",
      currency,
      minimumFractionDigits: 0,
      maximumFractionDigits: 2,
    }).format(Number(value));
  }

  function percent(value) {
    return value === null || value === undefined ? "No ceiling" : `${Number(value).toFixed(1).replace(".0", "")}%`;
  }

  function readable(value) {
    return String(value)
      .replace(/([a-z])([A-Z])/g, "$1 $2")
      .replace(/-/g, " ")
      .replace(/^./, (letter) => letter.toUpperCase());
  }

  function formatMonth(value) {
    if (!value || !/^\d{4}-\d{2}$/.test(value)) return "Unknown period";
    const [year, month] = value.split("-").map(Number);
    return new Intl.DateTimeFormat("en-US", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(Date.UTC(year, month - 1, 1)));
  }

  function formatDate(value) {
    if (!value) return "Missing";
    const parsed = new Date(`${value}T12:00:00Z`);
    if (Number.isNaN(parsed.getTime())) return "Invalid date";
    return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }).format(parsed);
  }

  function formatDateTime(value) {
    if (!value) return "Missing";
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return "Invalid date";
    return new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }).format(parsed);
  }

  function metric(label, value, note = "", danger = false) {
    const item = node("div", `metric${danger ? " metric-danger" : ""}`);
    item.append(node("span", "metric-label", label), node("strong", "metric-value", value));
    if (note) item.append(node("span", "metric-note", note));
    return item;
  }

  function validateView(view) {
    const sections = ["freshness", "accounts", "monthlyPlan", "pacing", "netWorth", "categories", "transactions", "alerts"];
    if (!view || view.schemaVersion !== "finance-view-v1" || sections.some((key) => !(key in view))) {
      throw new Error("The local server returned a malformed finance-view-v1 contract.");
    }
    return view;
  }

  function statusClass(status) {
    // "scheduled" is deliberately not good: the money is still owed. It reads
    // neutral so an unpaid upcoming statement never wears the same green chip
    // as one already settled.
    if (["current", "on-track", "within", "comfortable", "cleared", "paid"].includes(status)) return "status-good";
    if (["stale", "missing", "invalid", "over-budget", "over-ceiling", "observed-deficit", "over", "outstanding", "unpaid"].includes(status)) return "status-warn";
    return "status-neutral";
  }

  function renderStatus() {
    const view = state.view;
    $("#reporting-label").textContent = formatMonth(view.reportingMonth);
    $("#accounts-as-of").textContent = `${formatDate(view.freshness.accounts.newestAsOf)} · ${readable(view.freshness.accounts.status)}`;
    $("#transactions-as-of").textContent = `${formatDate(view.freshness.transactions.latestDate)} · ${readable(view.freshness.transactions.status)}`;
    $("#generated-at").textContent = formatDateTime(view.generatedAt);
    $("#reporting-month").value = view.reportingMonth;

    const stale = view.freshness.accounts.status !== "current" || view.freshness.transactions.status !== "current";
    const banner = $("#freshness-banner");
    banner.hidden = !stale;
    if (stale) {
      clear(banner).append(
        node("strong", "", "Some finance facts are stale or missing."),
        node("span", "", " Read the alerts before treating balances or spending as current."),
        // Session-only close: staleness is a warning worth re-seeing on the
        // next load, so unlike alert dismissals this never persists.
        dismissButton("Hide the stale-data banner until the next load", () => { banner.hidden = true; })
      );
    }
  }

  function dismissButton(label, onClick) {
    const button = node("button", "dismiss-button", "×");
    button.type = "button";
    button.setAttribute("aria-label", label);
    button.title = label;
    button.addEventListener("click", onClick);
    return button;
  }

  // Dismissals are scoped to the reporting period: a dismissed alert stays
  // gone for that month across reloads, and a new period starts clean. The
  // message text is the key, so a changed alert (new number, new wording)
  // resurfaces on its own.
  const DISMISS_KEY = "ledger-dismissed-alerts-v1";

  function readDismissed() {
    try {
      const raw = JSON.parse(window.localStorage.getItem(DISMISS_KEY)) || {};
      const list = raw[state.view.reportingMonth];
      return Array.isArray(list) ? list : [];
    } catch {
      return [];
    }
  }

  function writeDismissed(messages) {
    try {
      // Keep only the current period so old months never accumulate.
      window.localStorage.setItem(DISMISS_KEY, JSON.stringify({ [state.view.reportingMonth]: messages }));
    } catch {
      // Storage can be unavailable (private mode); dismissal still works for
      // the current render, it just will not survive a reload.
    }
  }

  function renderAlerts() {
    const alertList = clear($("#alerts-list"));
    const notices = [
      ...state.view.alerts,
      ...state.view.coverageGaps.map((gap) => ({ severity: "warning", message: gap.message })),
    ];
    const dismissed = readDismissed().filter((message) => notices.some((notice) => notice.message === message));
    const visible = notices.filter((notice) => !dismissed.includes(notice.message));

    const chip = $("#alerts-chip");
    if (!notices.length) {
      chip.className = "status-chip status-good";
      chip.textContent = "All clear";
    } else if (!visible.length) {
      chip.className = "status-chip status-neutral";
      chip.textContent = `${notices.length} dismissed`;
    } else {
      chip.className = "status-chip status-warn";
      const count = visible.length === notices.length ? `${notices.length}` : `${visible.length} of ${notices.length}`;
      chip.textContent = `${count} ${notices.length === 1 ? "alert" : "alerts"}`;
    }

    if (!notices.length) {
      alertList.append(node("p", "empty-copy", "Nothing needs attention in this reporting period."));
    } else if (!visible.length) {
      alertList.append(node("p", "empty-copy", "Every alert is dismissed for this reporting period."));
    } else {
      visible.forEach((alert) => {
        const item = node("div", `alert-item ${alert.severity || "warning"}`);
        item.append(node("p", "", alert.message));
        item.append(dismissButton("Dismiss this alert for the reporting period", () => {
          writeDismissed([...dismissed, alert.message]);
          renderAlerts();
        }));
        alertList.append(item);
      });
    }

    if (dismissed.length) {
      const restore = node("button", "alert-restore", `Restore ${dismissed.length} dismissed ${dismissed.length === 1 ? "alert" : "alerts"}`);
      restore.type = "button";
      restore.addEventListener("click", () => {
        writeDismissed([]);
        renderAlerts();
      });
      alertList.append(restore);
    }
  }

  function renderOverview() {
    const { netWorth: worth, monthlyPlan: plan } = state.view;
    const metrics = clear($("#headline-metrics"));
    metrics.append(
      metric("Cash", money(worth.liquidPersonalCash), "Liquid personal cash"),
      metric("Credit", money(worth.creditLiabilities), "Signed card liabilities", worth.creditLiabilities < 0),
      metric("Investments", money(worth.investmentAssets), "Personal net-worth holdings"),
      metric("Net worth", money(worth.personalNetWorth), "Personal assets less liabilities"),
      metric("Data freshness", readable(state.view.freshness.transactions.status), "Transaction feed", state.view.freshness.transactions.status !== "current")
    );

    const chip = $("#plan-status");
    chip.className = `status-chip ${statusClass(plan.status)}`;
    chip.textContent = readable(plan.status);

    const rows = [
      ["Monthly budget", money(plan.spendingCeiling)],
      ["Actual spending", money(plan.personalSpend)],
      ["Remaining", money(plan.safeToSpend)],
      ["Savings target", money(plan.savingsTarget)],
      ["Observed money in", money(plan.observedIncome)],
      ["Observed net", money(plan.observedNet)],
    ];
    const planList = clear($("#monthly-plan"));
    rows.forEach(([label, value]) => {
      const row = node("div", "plan-row");
      row.append(node("span", "", label), node("strong", "", value));
      planList.append(row);
    });

    renderAlerts();
    renderPacing();
    renderCashPosition();
    renderGoals();
    renderAccounts();
  }

  function monthDays(value) {
    if (!/^\d{4}-\d{2}$/.test(value || "")) return null;
    const [year, month] = value.split("-").map(Number);
    return new Date(Date.UTC(year, month, 0)).getUTCDate();
  }

  // "Saved" is presentation arithmetic on numbers the contract already
  // carries: a budget for the window minus the spend in it. Today uses the
  // live daily budget; the week and month compare against the flat even
  // pace, because the daily budget rises as you underspend and would flatter
  // the longer windows. A negative window flips red and stops calling
  // itself savings.
  function savedMetric(period, saved, note) {
    if (!Number.isFinite(saved)) return null;
    const negative = saved < 0;
    return metric(
      negative ? "Net negative spend" : `Saved ${period}`,
      money(saved),
      negative ? `${readable(period)} is past its budget` : note,
      negative
    );
  }

  function appendSavedMetrics(metrics, pace, plan) {
    const days = monthDays(state.view.reportingMonth);
    const effectiveDaily = pace.status === "over" ? 0 : pace.dailyBudget;
    const tiles = [savedMetric("today", effectiveDaily - pace.spentToday, "Today's budget minus spend")];
    if (pace.weekStart) {
      const weekBudget = pace.flatDailyPace * (pace.weekDaysInMonth || 7);
      tiles.push(savedMetric("this week", weekBudget - pace.spentThisWeek, "Even-pace week minus spend"));
    }
    if (days) {
      const daysElapsed = days - pace.daysLeftIncludingToday + 1;
      tiles.push(savedMetric("this month", pace.flatDailyPace * daysElapsed - plan.personalSpend, "Even pace through today, minus spend"));
    }
    metrics.append(...tiles.filter(Boolean));
  }

  // Every number here is read straight off the contract's pacing block.
  // stack-finance spreads the ceiling across the days; this only presents it.
  function renderPacing() {
    const pace = state.view.pacing;
    const plan = state.view.monthlyPlan;
    const metrics = clear($("#pacing-metrics"));
    const note = $("#pacing-note");
    const chip = $("#pacing-chip");

    chip.className = `status-chip ${statusClass(pace.status)}`;
    chip.textContent = readable(pace.status);

    if (pace.status === "no-income") {
      note.textContent =
        "No income is on file for this period, so there is no ceiling to spread across the days. Runway is the number that matters here.";
      return;
    }
    if (pace.status === "closed") {
      note.textContent =
        "This period is closed. A daily budget only means something in a month still being spent.";
      return;
    }

    const days = pace.daysLeftIncludingToday;
    const dayWord = days === 1 ? "day" : "days";

    if (pace.status === "over") {
      metrics.append(
        metric("Today", money(0), `${money(Math.abs(plan.safeToSpend))} past the ceiling`, true),
        metric("Days left", `${days} ${dayWord}`, "Including today"),
        metric("Spent today", money(pace.spentToday)),
        metric("Spent this week", money(pace.spentThisWeek))
      );
      appendSavedMetrics(metrics, pace, plan);
      note.textContent = `The monthly ceiling is already spent. Anything from here comes out of the ${money(plan.savingsTarget)} you meant to keep.`;
      return;
    }

    const weekNote = !pace.weekStart
      ? "No week of this month has started"
      : pace.weekDaysInMonth < 7
        ? `${pace.daysLeftInWeek} of this week's ${pace.weekDaysInMonth} in-month ${pace.weekDaysInMonth === 1 ? "day" : "days"} left`
        : `${pace.daysLeftInWeek} ${pace.daysLeftInWeek === 1 ? "day" : "days"} left, through ${formatDate(pace.weekEnd)}`;
    // No danger treatment here. "Tight" means running ahead of an even pace,
    // which is information, not an error. The chip carries that read, and the
    // red stays reserved for a ceiling that is actually spent.
    const tight = pace.status === "tight";

    metrics.append(
      metric("Today", money(pace.dailyBudget), `${money(plan.safeToSpend)} across ${days} ${dayWord}`),
      metric("This week", money(pace.weeklyBudgetRemaining), weekNote),
      metric("Spent today", money(pace.spentToday)),
      metric("Spent this week", money(pace.spentThisWeek))
    );
    appendSavedMetrics(metrics, pace, plan);
    note.textContent = tight
      ? `An even pace would be ${money(pace.flatDailyPace)} a day. You are ahead of it, so the rest of the month is squeezed.`
      : `An even pace would be ${money(pace.flatDailyPace)} a day. You are under it, so the rest of the month has room.`;
  }

  // The Cash tile above reports a raw account balance, which is the honest
  // answer to "what does the bank say" and the wrong answer to "what can I
  // spend". This section carries the difference: money already promised to a
  // rent check or a card statement that has not left the account yet.
  function renderCashPosition() {
    const section = $("#cash-position-section");
    const cash = state.view.cashPosition;
    // An older contract has no cashPosition at all. Degrade to a hidden
    // section rather than throwing, the way runway and goals already do.
    if (!cash) {
      section.hidden = true;
      return;
    }
    section.hidden = false;

    const metrics = clear($("#cash-position-metrics"));
    const payday = cash.nextPayday ? formatDate(cash.nextPayday) : "Not set";
    const days = cash.daysToNextPayday;
    const dayWord = days === 1 ? "day" : "days";
    metrics.append(
      metric("Liquid cash", money(cash.liquidCash), "Personal checking and savings"),
      metric("Committed", money(cash.committedInHorizon), `Due within ${cash.horizonDays} days`, cash.committedInHorizon > 0)
    );
    // Without a projected payday there is no window to measure against, so
    // the contract sends null rather than the untouched balance. Say that
    // plainly instead of printing a number the calculation did not make.
    metrics.append(
      cash.freeBeforeNextPayday === null
        ? metric("Free until payday", "No payday on file", "Set payCadence and nextPayday in budget.json")
        : metric(
            "Free until payday",
            money(cash.freeBeforeNextPayday),
            `Through ${payday}${days === null ? "" : `, ${days} ${dayWord}`}`,
            cash.freeBeforeNextPayday < 0
          ),
      // The number that answers "what is left once everything I already know
      // about has gone", so it earns the danger treatment when it goes red.
      metric("Free after upcoming", money(cash.freeAfterUpcoming), "Every known obligation settled", cash.freeAfterUpcoming < 0)
    );

    const note = $("#cash-position-note");
    if (cash.unknownObligationCount) {
      const count = cash.unknownObligationCount;
      note.textContent = `${count} ${count === 1 ? "obligation has" : "obligations have"} no confirmed status, so ${count === 1 ? "it is" : "they are"} left out of these totals. Free cash may be lower than shown.`;
    } else {
      note.textContent = "Obligations are counted once their due date is known. Cleared rows are shown for context and cost nothing.";
    }

    const list = clear($("#obligation-list"));
    if (!cash.obligations.length) {
      list.append(node("p", "empty-copy", "Nothing is due in this window."));
      return;
    }
    cash.obligations.forEach((obligation) => {
      const row = node("article", `obligation-row ${obligation.status}`);
      const identity = node("div", "obligation-name");
      identity.append(node("span", "", obligation.name));
      const when =
        obligation.status === "cleared" && obligation.clearedOn
          ? `Cleared ${formatDate(obligation.clearedOn)}`
          : obligation.dueDate
            ? `Due ${formatDate(obligation.dueDate)}`
            : "No due date on file";
      identity.append(node("span", "obligation-meta", when));
      const right = node("div", "obligation-values");
      right.append(node("strong", "", obligation.amount === null ? "Unknown" : money(obligation.amount)));
      right.append(node("span", `status-chip ${statusClass(obligation.status)}`, readable(obligation.status)));
      row.append(identity, right);
      list.append(row);
    });
  }

  function renderGoals() {
    const runway = state.view.runway || null;
    const goals = state.view.goals || [];

    // The contract always carries a runway object, even with no cliff on
    // file (incomeCliffDate null) — that's a placeholder shape for callers,
    // not a signal to show the tile. Only render it when there's an actual
    // income cliff to warn about; steady income means nothing here at all,
    // not a permanent "no cliff on file" fixture.
    const metrics = clear($("#runway-metrics"));
    if (runway && runway.incomeCliffDate) {
      // Under three months there is no room to find successor income calmly,
      // so the runway tile earns the danger treatment before it is a crisis.
      const months = Number(runway.months);
      const short = Number.isFinite(months) && months < 3;
      metrics.append(
        metric("Runway", Number.isFinite(months) ? `${months.toFixed(1)} mo` : "Not set", "Liquid cash over post-cliff burn", short),
        metric("Liquid cash", money(runway.liquidCash), "Personal checking and savings"),
        metric("Post-cliff burn", money(runway.postCliffMonthlyBurn), "Rent plus trailing typical spend"),
        metric("Income ends", formatDate(runway.incomeCliffDate), "From the income schedule", true)
      );
    }

    const list = clear($("#goal-list"));
    if (!goals.length) {
      list.append(node("p", "empty-copy", "No goals are on file in budget.json."));
      return;
    }

    goals.forEach((goal) => {
      const row = node("article", "goal-row");

      const head = node("div", "goal-head");
      head.append(node("span", "goal-name", goal.name));
      const chip = node("span", `status-chip ${statusClass(goal.status)}`, readable(goal.status));
      head.append(chip);
      row.append(head);

      const facts = node("div", "goal-facts");
      const pair = (label, value) => {
        const cell = node("div", "goal-value");
        cell.append(node("span", "", label), node("strong", "", value));
        return cell;
      };
      // The same three contract fields mean different things per goal type: a
      // guardrail counts spend up to a ceiling, a savings goal counts money up
      // to a target, and pay-in-full carries a negative balance owed whose
      // "remaining" is the cash left standing after every card is paid.
      const labels = {
        "cashflow-guardrail": { current: "Spent", target: "Ceiling", remaining: "Left to spend" },
        "pay-in-full": { current: "Statement due", target: null, remaining: "Cash after payoff" },
        // currentAmount here is a number typed in by hand, not an account
        // balance, so it earns its own words rather than reusing "Saved" --
        // which would misread as money sitting somewhere on the ledger.
        "contribution-limit": { current: "Contributed this year", target: "Annual limit", remaining: "Room left" },
      }[goal.type] || { current: "Saved", target: "Target", remaining: "Still needed" };

      const guardrail = goal.type === "cashflow-guardrail";
      const contribution = goal.type === "contribution-limit";
      facts.append(pair(labels.current, money(goal.currentAmount)));
      // currentAmount on a pay-in-full goal is the statement still owed, not
      // the balance on the cards. Labelling it "Card balance" read as though
      // the cards were empty while thousands sat on them, so the real total
      // gets its own tile from the field the contract already carries.
      if (goal.type === "pay-in-full" && goal.currentBalanceAmount !== null && goal.currentBalanceAmount !== undefined) {
        facts.append(pair("Card balance", money(goal.currentBalanceAmount)));
      }
      if (labels.target && goal.targetAmount !== null && goal.targetAmount !== undefined) {
        facts.append(pair(labels.target, money(goal.targetAmount)));
      }
      if (goal.remainingAmount !== null && goal.remainingAmount !== undefined) {
        // A savings goal past its target reports a negative remainder. "Still
        // needed -$1,200" is nonsense; the honest reading is the overage.
        const over = labels.remaining === "Still needed" && Number(goal.remainingAmount) < 0;
        facts.append(pair(over ? "Over target" : labels.remaining, money(over ? Math.abs(goal.remainingAmount) : goal.remainingAmount)));
      }
      if (goal.monthlyTarget !== null && goal.monthlyTarget !== undefined) {
        facts.append(pair("Per month", money(goal.monthlyTarget)));
      }
      if (goal.projectedAmount !== null && goal.projectedAmount !== undefined) {
        facts.append(pair("Projected", money(goal.projectedAmount)));
      }
      row.append(facts);

      // Only a goal with both numbers can show a bar. A house cushion with no
      // target has nothing to fill toward, and a fake denominator would read
      // as progress the ledger never claimed.
      const target = Number(goal.targetAmount);
      const current = Number(goal.currentAmount);
      if (Number.isFinite(target) && target > 0 && Number.isFinite(current)) {
        const ratio = (current / target) * 100;
        const progress = node("div", "goal-progress");
        const label = node("div", "goal-value");
        const progressLabel = guardrail ? "Ceiling used" : contribution ? "Contributed" : "Funded";
        label.append(node("span", "", progressLabel), node("strong", "", percent(ratio)));
        const track = node("div", "progress-track");
        const fill = node("div", "progress-fill");
        fill.style.width = `${Math.max(0, Math.min(ratio, 100))}%`;
        track.append(fill);
        progress.append(label, track);
        row.append(progress);
      }

      if (Array.isArray(goal.note) && goal.note.length) {
        const notes = node("ul", "goal-note-list");
        goal.note.forEach((item) => notes.append(node("li", "", item)));
        row.append(notes);
      }
      list.append(row);
    });
  }

  function renderAccounts() {
    const labels = {
      spending: ["Spending accounts", "Included in the spending ledger. Transfers and household weighting still follow Tier 1 rules."],
      "net-worth-only": ["Net-worth only", "Included in personal net worth, excluded from spending calculations."],
      excluded: ["Outside personal totals", "Shown for clarity, excluded from personal net worth and spending."],
    };
    const container = clear($("#account-groups"));
    Object.entries(labels).forEach(([classification, [title, description]]) => {
      const group = node("section", "account-group");
      group.append(node("h3", "", title), node("p", "account-group-copy", description));
      const accounts = state.view.accounts.filter((account) => account.classification === classification);
      if (!accounts.length) {
        group.append(node("p", "empty-copy", "No accounts in this group."));
      }
      accounts.forEach((account) => {
        const card = node("article", "account-card");
        const top = node("div", "account-topline");
        top.append(node("span", "account-name", account.name), node("strong", "account-balance", money(account.balance)));
        const meta = node("div", "account-meta");
        meta.append(
          node("span", "", `${readable(account.type)} · ${readable(account.role)}`),
          node("span", `freshness-${account.freshnessStatus}`, `${readable(account.freshnessStatus)} as of ${formatDate(account.asOf)}`)
        );
        card.append(top, meta);
        // A null statementPaymentStatus means the card carries no
        // statement-cycle data at all, so there is nothing to report and the
        // legacy balance line above stands alone. "unknown" is different: the
        // cycle is tracked but the reading went stale, which is worth showing.
        if (account.type === "credit-card" && account.statementPaymentStatus) {
          const statement = node("div", "account-meta");
          statement.append(
            node("span", statusClass(account.statementPaymentStatus), `Statement ${readable(account.statementPaymentStatus)}`),
            node("span", "", `Due now ${money(account.statementAmountDue)}`)
          );
          if (account.statementDueDate) {
            statement.append(node("span", "", `Cycle due ${formatDate(account.statementDueDate)}`));
          }
          if (account.lastPaymentDate) {
            statement.append(node("span", "", `Last payment ${formatDate(account.lastPaymentDate)}`));
          }
          card.append(statement);
        }
        group.append(card);
      });
      container.append(group);
    });
  }

  function renderBudget() {
    const plan = state.view.monthlyPlan;
    clear($("#budget-summary")).append(
      metric("Budget", money(plan.spendingCeiling)),
      metric("Actual", money(plan.personalSpend)),
      metric("Remaining", money(plan.safeToSpend), "Negative means overspent", plan.safeToSpend < 0),
      metric("Savings target", money(plan.savingsTarget))
    );
    const list = clear($("#category-list"));
    if (!state.view.categories.length) {
      list.append(node("div", "state-panel compact", "No budget categories are available for this period."));
      return;
    }
    state.view.categories.forEach((category) => {
      const row = node("article", `category-row ${category.status}`);
      const identity = node("div", "category-name");
      identity.append(node("span", `category-status ${category.status}`), node("span", "", readable(category.category)));
      const values = node("div", "category-values");
      [
        ["Budget", money(category.ceiling)],
        ["Actual", money(category.personalSpend)],
        ["Remaining", money(category.remaining)],
      ].forEach(([label, value]) => {
        const block = node("div", "category-value");
        block.append(node("span", "", label), node("strong", "", value));
        values.append(block);
      });
      const progress = node("div", "category-value");
      progress.append(node("span", "", "Used"), node("strong", "", percent(category.percentUsed)));
      const track = node("div", "progress-track");
      const fill = node("div", "progress-fill");
      fill.style.width = `${Math.max(0, Math.min(Number(category.percentUsed) || 0, 100))}%`;
      track.append(fill);
      progress.append(track);
      values.append(progress);
      row.append(identity, values);
      list.append(row);
    });
  }

  function populateFilters() {
    const category = $("#category-filter");
    const account = $("#account-filter");
    clear(category).append(new Option("All categories", ""));
    clear(account).append(new Option("All accounts", ""));
    [...new Set(state.view.transactions.map((item) => item.category))].sort().forEach((value) => category.append(new Option(readable(value), value)));
    [...new Set(state.view.transactions.map((item) => item.accountName))].sort().forEach((value) => account.append(new Option(value, value)));
  }

  // Sort accessors per column. Dates sort as their ISO strings; amounts as
  // numbers; everything else case-insensitively as text.
  const sortAccessors = {
    date: (transaction) => transaction.date || "",
    merchant: (transaction) => (transaction.merchant || "").toLowerCase(),
    category: (transaction) => (transaction.category || "").toLowerCase(),
    account: (transaction) => (transaction.accountName || "").toLowerCase(),
    kind: (transaction) => (transaction.kind || "").toLowerCase(),
    amount: (transaction) => Number(transaction.personalAmount) || 0,
  };

  function setSort(key) {
    const sort = state.sort;
    // First click on a column reads most-useful-first: newest dates, biggest
    // spends (most negative), A-to-z text. A second click flips it.
    const firstDir = key === "date" ? -1 : 1;
    state.sort = key === sort.key ? { key, dir: -sort.dir } : { key, dir: firstDir };
    renderTransactions();
  }

  function markSortHeaders() {
    $$("#transaction-headers th").forEach((header) => {
      const button = header.querySelector("[data-sort]");
      if (!button) return;
      const active = button.dataset.sort === state.sort.key;
      header.setAttribute("aria-sort", active ? (state.sort.dir === 1 ? "ascending" : "descending") : "none");
    });
  }

  // Which transactions are flagged for the partner settlement workbook. This
  // is a dashboard-only bucket, separate from stack-finance's own `shared`
  // household-split flag (which weights the personal spending guardrail at
  // 50% and is owned by sd-fin-shared): that flag decides what counts
  // against your budget, this one decides what goes in the export. A
  // transaction can be one, both, or neither. Scoped to the reporting month
  // like the alert dismissals, since the workbook itself is one tab a month.
  const SHARED_COST_KEY = "ledger-shared-cost-flags-v1";

  // The served contract strips internal transaction ids by design (see
  // apps/finance's own privacy charter), so flags are keyed on a composite
  // of fields stable across reloads. Two genuinely identical purchases
  // (same day, account, merchant, amount) share a key and so share a flag,
  // which is the acceptable edge case for a correctable UI toggle.
  function sharedCostKey(transaction) {
    return [transaction.date, transaction.accountName, transaction.merchant || transaction.description, transaction.amount].join("|");
  }

  // Only spend and refund rows are costs a partner could owe half of.
  // Transfers move money between your own accounts and income is not a cost,
  // so neither gets a flag control.
  function canFlagShared(transaction) {
    return transaction.kind === "spend" || transaction.kind === "refund";
  }

  function readSharedCostIds() {
    try {
      const raw = JSON.parse(window.localStorage.getItem(SHARED_COST_KEY)) || {};
      const list = raw[state.view.reportingMonth];
      return new Set(Array.isArray(list) ? list : []);
    } catch {
      return new Set();
    }
  }

  function writeSharedCostIds(idSet) {
    try {
      window.localStorage.setItem(SHARED_COST_KEY, JSON.stringify({ [state.view.reportingMonth]: [...idSet] }));
    } catch {
      // Private-mode storage can reject writes; the flag still holds for
      // this render, it just will not survive a reload.
    }
  }

  function toggleSharedCost(transactionId) {
    const ids = readSharedCostIds();
    if (ids.has(transactionId)) ids.delete(transactionId);
    else ids.add(transactionId);
    writeSharedCostIds(ids);
    renderSharedSummary();
  }

  // Best-effort map from stack-finance's own category vocabulary to category
  // names actually seen in the partner workbook (read from its Summary tab).
  // Only the confident, unambiguous matches are filled in; everything else
  // exports with an empty Category cell for you to set by hand, rather than
  // guess wrong in a document your partner also reads.
  const SHARED_EXPORT_CATEGORY_MAP = {
    groceries: "Groceries",
    pet: "Pets",
    utilities: "Utilities",
    travel: "Travel",
    subscriptions: "Subscriptions",
  };

  // Excel and Numbers treat a cell opening with = + - @ or a control character
  // as a formula, so a merchant name Plaid hands us like "=HYPERLINK(...)"
  // executes on open. Prefixing an apostrophe forces it back to text. Signed
  // numbers are left alone: the amount column is genuinely numeric and must
  // still sort and sum.
  const CSV_FORMULA_LEAD = /^[=+\-@\t\r]/;

  function csvField(value) {
    let text = String(value ?? "");
    if (CSV_FORMULA_LEAD.test(text) && !Number.isFinite(Number(text))) {
      text = `'${text}`;
    }
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  }

  function exportSharedCosts() {
    const ids = readSharedCostIds();
    const flagged = state.view.transactions
      .filter((transaction) => ids.has(sharedCostKey(transaction)))
      .sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
    if (!flagged.length) return;

    const rows = [["Date", "Amount", "Description", "Category"]];
    flagged.forEach((transaction) => {
      const [year, month, day] = (transaction.date || "").split("-");
      const usDate = year && month && day ? `${month}/${day}/${year}` : transaction.date;
      rows.push([
        usDate,
        Math.abs(Number(transaction.personalAmount) || 0).toFixed(2),
        transaction.merchant || transaction.description || "Unknown",
        SHARED_EXPORT_CATEGORY_MAP[transaction.category] || "",
      ]);
    });

    const csv = rows.map((row) => row.map(csvField).join(",")).join("\n");
    const blob = new Blob([csv], { type: "text/csv" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `shared-costs-${state.view.reportingMonth}.csv`;
    link.click();
    URL.revokeObjectURL(link.href);
  }

  // Exports whatever the ledger is currently showing (search, category, kind,
  // account, and shared filters all apply), not the shared-cost subset — this
  // is the general "take your own data with you" export, ISO dates and a
  // signed amount so it round-trips into a spreadsheet or another tool.
  function exportAllTransactions() {
    if (!state.filteredTransactions.length) return;
    const rows = [["Date", "Merchant", "Category", "Account", "Kind", "Amount"]];
    state.filteredTransactions.forEach((transaction) => {
      rows.push([
        transaction.date || "",
        transaction.merchant || transaction.description || "Unknown",
        readable(transaction.category),
        transaction.accountName,
        readable(transaction.kind),
        (Number(transaction.personalAmount) || 0).toFixed(2),
      ]);
    });
    const csv = rows.map((row) => row.map(csvField).join(",")).join("\n");
    const blob = new Blob([csv], { type: "text/csv" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `transactions-${state.view.reportingMonth}.csv`;
    link.click();
    URL.revokeObjectURL(link.href);
  }

  function renderSharedSummary() {
    const ids = readSharedCostIds();
    const flagged = state.view.transactions.filter((transaction) => ids.has(sharedCostKey(transaction)));
    const total = flagged.reduce((sum, transaction) => sum + Math.abs(Number(transaction.personalAmount) || 0), 0);
    $("#shared-summary").textContent = flagged.length
      ? `${flagged.length} ${flagged.length === 1 ? "transaction" : "transactions"} flagged · ${money(total)} total for this period`
      : "Nothing flagged yet. Check a row in the ledger below to add it to the export.";
    $("#export-shared").disabled = flagged.length === 0;
    $$("#transaction-rows .shared-toggle").forEach((checkbox) => {
      checkbox.checked = ids.has(checkbox.dataset.sharedKey);
    });
  }

  function renderTransactions() {
    const query = $("#transaction-search").value.trim().toLowerCase();
    const category = $("#category-filter").value;
    const kind = $("#kind-filter").value;
    const account = $("#account-filter").value;
    const sharedOnly = $("#shared-filter").value;
    const sharedIds = readSharedCostIds();
    const filtered = state.view.transactions.filter((transaction) => {
      const searchable = [transaction.merchant, transaction.description, transaction.category, transaction.accountName].join(" ").toLowerCase();
      const sharedMatch = !sharedOnly || (sharedOnly === "shared" ? sharedIds.has(sharedCostKey(transaction)) : !sharedIds.has(sharedCostKey(transaction)));
      return (!query || searchable.includes(query)) && (!category || transaction.category === category) && (!kind || transaction.kind === kind) && (!account || transaction.accountName === account) && sharedMatch;
    });
    const accessor = sortAccessors[state.sort.key] || sortAccessors.date;
    filtered.sort((a, b) => {
      const left = accessor(a);
      const right = accessor(b);
      return left < right ? -state.sort.dir : left > right ? state.sort.dir : 0;
    });
    markSortHeaders();
    state.filteredTransactions = filtered;
    $("#transaction-count").textContent = `${filtered.length} of ${state.view.transactions.length} transactions`;
    $("#export-transactions").disabled = filtered.length === 0;
    $("#transactions-empty").hidden = filtered.length !== 0;
    const body = clear($("#transaction-rows"));
    filtered.forEach((transaction) => {
      const row = document.createElement("tr");
      const sharedCell = node("td", "shared-cell");
      if (canFlagShared(transaction)) {
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.className = "shared-toggle";
        checkbox.dataset.sharedKey = sharedCostKey(transaction);
        checkbox.checked = sharedIds.has(sharedCostKey(transaction));
        checkbox.setAttribute("aria-label", `Flag ${transaction.merchant || "this transaction"} as a shared cost`);
        checkbox.addEventListener("change", () => toggleSharedCost(sharedCostKey(transaction)));
        sharedCell.append(checkbox);
      }
      const date = node("td", "", formatDate(transaction.date));
      const merchant = node("td");
      merchant.append(node("span", "transaction-merchant", transaction.merchant || "Unknown merchant"));
      if (transaction.description && transaction.description !== transaction.merchant) merchant.append(node("span", "transaction-description", transaction.description));
      const categoryCell = node("td", "", readable(transaction.category));
      const accountCell = node("td", "", transaction.accountName);
      const kindCell = node("td");
      kindCell.append(node("span", "kind-tag", readable(transaction.kind)));
      const amount = node("td", "amount-cell", money(transaction.personalAmount));
      row.append(sharedCell, date, merchant, categoryCell, accountCell, kindCell, amount);
      body.append(row);
    });
    renderSharedSummary();
  }

  function renderScenarioPicker() {
    const picker = clear($("#scenario-picker"));
    Object.entries(scenarios).forEach(([key, definition]) => {
      const button = node("button", `scenario-choice${key === state.activeScenario ? " is-active" : ""}`);
      button.type = "button";
      button.dataset.scenario = key;
      button.append(node("strong", "", definition.title), node("span", "", definition.short));
      picker.append(button);
    });
    renderScenarioForm();
  }

  function renderScenarioForm() {
    const definition = scenarios[state.activeScenario];
    $("#scenario-title").textContent = definition.title;
    $("#scenario-description").textContent = definition.description;
    $("#scenario-error").hidden = true;
    $("#scenario-result").hidden = true;
    const form = clear($("#scenario-form"));
    definition.fields.forEach((field) => {
      const label = node("label", "scenario-input");
      label.append(node("span", "", `${field.label} · ${field.hint}`));
      const input = document.createElement("input");
      input.type = "number";
      input.name = field.name;
      input.value = field.value;
      input.step = "0.01";
      if (field.min !== undefined) input.min = field.min;
      if (field.max !== undefined) input.max = field.max;
      label.append(input);
      form.append(label);
    });
    const submit = node("button", "button", "Run hypothetical");
    submit.type = "submit";
    form.append(submit);
  }

  function renderScenarioResponse(response) {
    const container = clear($("#scenario-result"));
    [
      ["Current ledger facts", response.ledgerFacts],
      ["Your assumptions", response.scenarioAssumptions],
      ["Hypothetical results", response.results],
    ].forEach(([heading, values]) => {
      container.append(node("p", "eyebrow", heading));
      const grid = node("div", "result-grid");
      Object.entries(values).forEach(([key, value]) => {
        const item = node("div", "result-item");
        const formatted = typeof value === "number" && !key.toLowerCase().includes("percent") && !key.toLowerCase().includes("months") ? money(value) : readable(value);
        item.append(node("span", "", readable(key)), node("strong", "", formatted));
        grid.append(item);
      });
      container.append(grid);
    });
    const source = node("p", "muted", `Period ${response.reportingMonth} · sources ${response.source.sourceSections.join(", ")} · transactions ${response.freshness.transactions} · accounts ${response.freshness.accounts}`);
    container.append(source);
    container.hidden = false;
  }

  async function postJson(path, payload) {
    const month = state.view?.reportingMonth;
    const url = month ? `${path}?month=${encodeURIComponent(month)}` : path;
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await response.json().catch(() => ({ error: "The local server returned unreadable JSON." }));
    if (!response.ok) throw new Error(data.error || "The local request failed.");
    return data;
  }

  async function runScenario(event) {
    event.preventDefault();
    const inputs = {};
    new FormData(event.currentTarget).forEach((value, key) => { inputs[key] = Number(value); });
    const error = $("#scenario-error");
    error.hidden = true;
    try {
      const response = await postJson("/api/scenario", { type: state.activeScenario, inputs });
      renderScenarioResponse(response);
    } catch (problem) {
      error.textContent = problem.message;
      error.hidden = false;
    }
  }

  async function buildQueryPreview() {
    const error = $("#query-error");
    error.hidden = true;
    let assumptions = {};
    const rawAssumptions = $("#scenario-assumptions").value.trim();
    try {
      if (rawAssumptions) assumptions = JSON.parse(rawAssumptions);
      const packet = await postJson("/api/query/preview", {
        question: $("#finance-question").value,
        scenarioAssumptions: assumptions,
        includeRecentTransactions: $("#include-transactions").checked,
      });
      state.packet = packet;
      $("#context-packet").textContent = JSON.stringify(packet, null, 2);
      $("#context-packet").hidden = false;
      $("#packet-placeholder").hidden = true;
      $("#copy-packet").disabled = false;
      $("#download-packet").disabled = false;
    } catch (problem) {
      error.textContent = problem instanceof SyntaxError ? "Scenario assumptions must be valid JSON." : problem.message;
      error.hidden = false;
    }
  }

  async function copyPacket() {
    if (!state.packet) return;
    await navigator.clipboard.writeText(JSON.stringify(state.packet, null, 2));
    const button = $("#copy-packet");
    const original = button.textContent;
    button.textContent = "Copied";
    window.setTimeout(() => { button.textContent = original; }, 1200);
  }

  function rememberAskSettings() {
    try {
      window.localStorage.setItem("financeAskEndpoint", $("#llm-endpoint").value.trim());
      window.localStorage.setItem("financeAskModel", $("#llm-model").value.trim());
    } catch (problem) { /* private-mode storage failures are fine */ }
  }

  function restoreAskSettings() {
    try {
      $("#llm-endpoint").value = window.localStorage.getItem("financeAskEndpoint") || "";
      $("#llm-model").value = window.localStorage.getItem("financeAskModel") || "";
    } catch (problem) { /* private-mode storage failures are fine */ }
  }

  async function askLocal() {
    const error = $("#ask-error");
    const status = $("#ask-status");
    const answer = $("#ask-answer");
    const button = $("#ask-local");
    error.hidden = true;
    answer.hidden = true;
    let assumptions = {};
    const rawAssumptions = $("#scenario-assumptions").value.trim();
    const started = Date.now();
    try {
      if (rawAssumptions) assumptions = JSON.parse(rawAssumptions);
      button.disabled = true;
      status.textContent = "Asking the local model… the packet shown is what was sent.";
      status.hidden = false;
      rememberAskSettings();
      const response = await postJson("/api/ask", {
        question: $("#finance-question").value,
        scenarioAssumptions: assumptions,
        includeRecentTransactions: $("#include-transactions").checked,
        llm: {
          baseUrl: $("#llm-endpoint").value.trim(),
          model: $("#llm-model").value.trim(),
        },
      });
      state.packet = response.packet;
      $("#context-packet").textContent = JSON.stringify(response.packet, null, 2);
      $("#context-packet").hidden = false;
      $("#packet-placeholder").hidden = true;
      $("#copy-packet").disabled = false;
      $("#download-packet").disabled = false;
      answer.textContent = response.answer;
      answer.hidden = false;
      const seconds = Math.round((Date.now() - started) / 1000);
      status.textContent = `Answered by ${response.model} in ${seconds}s · ${response.packet.transmissionStatus}`;
    } catch (problem) {
      status.hidden = true;
      error.textContent = problem instanceof SyntaxError ? "Scenario assumptions must be valid JSON." : problem.message;
      error.hidden = false;
    } finally {
      button.disabled = false;
    }
  }

  function downloadPacket() {
    if (!state.packet) return;
    const blob = new Blob([JSON.stringify(state.packet, null, 2)], { type: "application/json" });
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = `finance-query-context-${state.view.reportingMonth}.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  }

  function showPanel(name) {
    $$("[data-panel]").forEach((panel) => { panel.hidden = panel.dataset.panel !== name; });
    $$("[data-view]").forEach((tab) => {
      const active = tab.dataset.view === name;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", String(active));
    });
  }

  function renderAll() {
    renderStatus();
    renderOverview();
    renderBudget();
    populateFilters();
    renderTransactions();
    renderScenarioPicker();
  }

  async function loadFinance(month = "") {
    $("#loading-state").hidden = false;
    $("#error-state").hidden = true;
    $("#dashboard").hidden = true;
    try {
      const suffix = month ? `?month=${encodeURIComponent(month)}` : "";
      const response = await fetch(`/api/finance${suffix}`, { headers: { Accept: "application/json" } });
      const view = await response.json().catch(() => ({ error: "The local server returned unreadable JSON." }));
      if (!response.ok) throw new Error(view.error || "The governed finance view failed to load.");
      state.view = validateView(view);
      renderAll();
      $("#loading-state").hidden = true;
      $("#dashboard").hidden = false;
    } catch (problem) {
      $("#loading-state").hidden = true;
      $("#error-message").textContent = problem.message;
      $("#error-state").hidden = false;
    }
  }

  function bindEvents() {
    $$("[data-view]").forEach((tab) => tab.addEventListener("click", () => showPanel(tab.dataset.view)));
    $("#load-month").addEventListener("click", () => loadFinance($("#reporting-month").value));
    $("#retry-load").addEventListener("click", () => loadFinance($("#reporting-month").value));
    ["#transaction-search", "#category-filter", "#kind-filter", "#account-filter", "#shared-filter"].forEach((selector) => {
      $(selector).addEventListener(selector === "#transaction-search" ? "input" : "change", renderTransactions);
    });
    $("#transaction-headers").addEventListener("click", (event) => {
      const button = event.target.closest("[data-sort]");
      if (button) setSort(button.dataset.sort);
    });
    $("#export-shared").addEventListener("click", exportSharedCosts);
    $("#export-transactions").addEventListener("click", exportAllTransactions);
    $("#scenario-picker").addEventListener("click", (event) => {
      const choice = event.target.closest("[data-scenario]");
      if (!choice) return;
      state.activeScenario = choice.dataset.scenario;
      renderScenarioPicker();
    });
    $("#scenario-form").addEventListener("submit", runScenario);
    $("#build-preview").addEventListener("click", buildQueryPreview);
    $("#ask-local").addEventListener("click", askLocal);
    $("#copy-packet").addEventListener("click", () => copyPacket().catch(() => {}));
    $("#download-packet").addEventListener("click", downloadPacket);
  }

  bindEvents();
  restoreAskSettings();
  loadFinance();

  window.FinanceDashboard = { money, readable, validateView, scenarios };
})();
