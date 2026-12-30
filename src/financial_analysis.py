import logging
import numpy as np
import pandas as pd


def _normalize_rate(rate):
    """Convert percentage rates like 9.9 to 0.099 while leaving decimals intact."""
    if rate is None or pd.isna(rate):
        return 0.0
    rate = float(rate)
    return rate / 100.0 if abs(rate) > 1.0 else rate


def calculate_base_currency_history(account_history, gap_tolerance=0.01):
    """
    Convert monthly history to base currency (BC), preserving prior-period FX
    for opening revaluation and flagging opening/closing discontinuities.
    """
    if not account_history:
        return []

    sorted_history = sorted(account_history, key=lambda x: x.get("monthKey", ""))
    processed = []
    prev_closing_native = None
    prev_rate = None

    for h in sorted_history:
        month_key = h.get("monthKey", "N/A")
        opening = float(h.get("openingBalance", 0.0) or 0.0)
        contribution = float(h.get("contribution", 0.0) or 0.0)
        closing = float(h.get("closingBalance", 0.0) or 0.0)
        rate = float(h.get("exchangeRate", 1.0) or 1.0)

        prior_rate = prev_rate if prev_rate is not None else rate
        gap_native = 0.0 if prev_closing_native is None else (opening - prev_closing_native)
        has_gap = abs(gap_native) > gap_tolerance

        opening_bc = opening * prior_rate
        closing_bc = closing * rate
        contribution_bc = contribution * rate

        total_pnl_bc = closing_bc - opening_bc - contribution_bc
        fx_reval_bc = opening * (rate - prior_rate)
        local_pnl_bc = (closing - opening - contribution) * rate

        record = dict(h)
        record.update({
            "monthKey": month_key,
            "openingBalance_native": opening,
            "contribution_native": contribution,
            "closingBalance_native": closing,
            "exchangeRate_used": rate,
            "priorExchangeRate_used": prior_rate,
            "openingBalance": opening_bc,
            "contribution": contribution_bc,
            "closingBalance": closing_bc,
            "monthly_pnl_bc": total_pnl_bc,
            "local_pnl_bc": local_pnl_bc,
            "fx_reval_bc": fx_reval_bc,
            "continuity_gap_native": gap_native,
            "has_continuity_gap": has_gap,
        })
        processed.append(record)

        prev_closing_native = closing
        prev_rate = rate

    return processed


def calculate_growth_surpass_contribution_point(accounts_data, lookback_months=3):
    """Return the latest YYYY-MM where rolling cumulative saving P&L > contributions."""
    rows = []
    for account in accounts_data or []:
        if account.get("type") != "SAVING":
            continue
        for h in calculate_base_currency_history(account.get("monthlyHistory", [])):
            rows.append({
                "monthKey": h["monthKey"],
                "contribution": h["contribution"],
                "monthly_pnl": h["monthly_pnl_bc"],
            })

    if not rows:
        return None

    df = pd.DataFrame(rows)
    df["monthKey"] = pd.to_datetime(df["monthKey"], format="%Y-%m", errors="coerce")
    df = df.dropna(subset=["monthKey"]).sort_values("monthKey")

    monthly = (
        df.groupby("monthKey", as_index=False)
        .agg(total_pnl=("monthly_pnl", "sum"), total_contribution=("contribution", "sum"))
    )
    monthly["cum_pnl"] = monthly["total_pnl"].rolling(lookback_months, min_periods=1).mean().cumsum()
    monthly["cum_contrib"] = monthly["total_contribution"].rolling(lookback_months, min_periods=1).mean().cumsum()

    crossovers = monthly[monthly["cum_pnl"] > monthly["cum_contrib"]]
    if crossovers.empty:
        return None
    return crossovers.iloc[-1]["monthKey"].strftime("%Y-%m")


def log_initial_accounts_data(accounts_data, level=logging.DEBUG):
    """Log raw account history at the requested level (defaults to DEBUG)."""
    records = []
    for account in accounts_data or []:
        name = account.get("name", "Unknown")
        acct_type = account.get("type", "UNKNOWN")
        for h in account.get("monthlyHistory", []):
            records.append({
                "Account": name,
                "Type": acct_type,
                "Month": h.get("monthKey", "N/A"),
                "Opening": f"{float(h.get('openingBalance', 0.0) or 0.0):,.2f}",
                "Contribution": f"{float(h.get('contribution', 0.0) or 0.0):,.2f}",
                "Closing": f"{float(h.get('closingBalance', 0.0) or 0.0):,.2f}",
                "ExchangeRate": h.get("exchangeRate", 0.0),
                "InterestRate": h.get("interestRate", 0.0),
                "TermsLeft": h.get("termsLeft", 0.0),
            })

    if not records:
        logging.log(level, "No raw account history data received.")
        return

    df_log = pd.DataFrame(records)
    logging.log(level, "\n--- Initial Raw Accounts Data Received ---")
    logging.log(level, df_log.to_markdown(index=False, numalign="right"))
    logging.log(level, "------------------------------------------")


def calculate_financial_metrics(accounts_data):
    """
    Compute portfolio metrics while keeping saving contributions, debt payments,
    and loan interest costs distinct.
    """
    log_initial_accounts_data(accounts_data, level=logging.DEBUG)
    records = []
    gaps = []

    for account in accounts_data or []:
        name = account.get("name", "Unknown")
        acct_type = account.get("type")
        if acct_type not in {"SAVING", "LOAN"}:
            continue

        processed = calculate_base_currency_history(account.get("monthlyHistory", []))
        for h in processed:
            if h["has_continuity_gap"]:
                gaps.append((name, h["monthKey"], h["continuity_gap_native"]))

            if acct_type == "SAVING":
                pnl = h["monthly_pnl_bc"]
                weighted_pnl = pnl
                weight = 1.0
                saving_contrib = h["contribution"]
                debt_payment = 0.0
                interest_cost = 0.0
            else:
                principal_paid = h["openingBalance"] - h["closingBalance"]
                interest_cost = h["contribution"] - principal_paid
                pnl = interest_cost
                weighted_pnl = -interest_cost
                weight = -1.0
                saving_contrib = 0.0
                debt_payment = h["contribution"]

            records.append({
                "name": name,
                "type": acct_type,
                "monthKey": h["monthKey"],
                "closingBalance": h["closingBalance"],
                "weight": weight,
                "weighted_balance": h["closingBalance"] * weight,
                "saving_contribution": saving_contrib,
                "debt_payment": debt_payment,
                "net_cash_flow": saving_contrib - debt_payment,
                "interest_cost": interest_cost,
                "monthly_pnl": pnl,
                "weighted_pnl": weighted_pnl,
            })

    if not records:
        logging.info("Analysis complete: No relevant account history (SAVING or LOAN) found.")
        return None

    df = pd.DataFrame(records)
    df["month_dt"] = pd.to_datetime(df["monthKey"], format="%Y-%m", errors="coerce")
    df = df.dropna(subset=["month_dt"])

    latest_month = df["month_dt"].max()
    latest_net_worth = df[df["month_dt"] == latest_month]["weighted_balance"].sum()

    recent_months = sorted(df["month_dt"].unique(), reverse=True)[:3]
    df_last_3 = df[df["month_dt"].isin(recent_months)].copy()
    df_last_3["Month"] = df_last_3["month_dt"].dt.strftime("%Y-%m")

    monthly_summary = (
        df_last_3.groupby("Month", as_index=False)
        .agg(
            saving_contributions=("saving_contribution", "sum"),
            debt_payments=("debt_payment", "sum"),
            net_cash_flow=("net_cash_flow", "sum"),
            total_net_pnl=("weighted_pnl", "sum"),
            total_net_balance=("weighted_balance", "sum"),
        )
        .sort_values("Month")
    )

    return {
        "total_saving_contributions": float(df["saving_contribution"].sum()),
        "total_debt_payments": float(df["debt_payment"].sum()),
        "total_net_cash_flow": float(df["net_cash_flow"].sum()),
        "total_interest_paid": float(df["interest_cost"].sum()),
        "overall_net_pnl": float(df["weighted_pnl"].sum()),
        "latest_net_balance": float(latest_net_worth),
        "monthly_summary": monthly_summary,
        "crossover_point": calculate_growth_surpass_contribution_point(accounts_data),
        "continuity_gaps": gaps,
    }


def format_and_print_metrics(results):
    if not results:
        logging.info("\n--- 💰 Financial Analysis Result ---")
        logging.info("No account data (SAVING or LOAN) available for analysis.")
        return

    logging.info("\n--- 💰 Overall Financial Summary ---")
    logging.info(f"Total Saving Contributions:         {results['total_saving_contributions']:14,.2f}")
    logging.info(f"Total Debt Payments:                {results['total_debt_payments']:14,.2f}")
    logging.info(f"Net Cash Flow (Savings - Debt):     {results['total_net_cash_flow']:14,.2f}")
    logging.info(f"Total Loan Interest Paid:           {results['total_interest_paid']:14,.2f}")
    logging.info(f"Overall Net Profit/Loss (P&L):      {results['overall_net_pnl']:14,.2f}")
    logging.info(f"Current Net Worth (A - L):          {results['latest_net_balance']:14,.2f}")

    if results["continuity_gaps"]:
        logging.warning("Continuity gaps detected (Opening != prior Closing):")
        for acct, month, gap in results["continuity_gaps"]:
            logging.warning(f"  - {acct} ({month}): {gap:+,.2f} native")
    logging.info("-----------------------------------")

    logging.info("\n--- 📅 Last 3 Months Breakdown (Net Aggregation) ---")
    summary = results["monthly_summary"]
    if summary.empty:
        logging.info("No monthly history data available for the last three months.")
        return

    display_df = summary.rename(columns={
        "saving_contributions": "Saving Inflows",
        "debt_payments": "Debt Payments",
        "net_cash_flow": "Net Cash Flow",
        "total_net_pnl": "Net P&L",
        "total_net_balance": "Net Worth (A - L)",
    })
    for col in ["Saving Inflows", "Debt Payments", "Net Cash Flow", "Net P&L", "Net Worth (A - L)"]:
        display_df[col] = display_df[col].map(lambda x: f"{x:,.2f}")

    logging.info(display_df.to_markdown(index=False))
    crossover = results["crossover_point"]
    if crossover:
        logging.info(f"Growth > Contribution Crossover:  **{crossover}**")
    else:
        logging.info("Growth > Contribution Crossover:  **Not Yet Reached**")
    logging.info("-----------------------------------")


def summarize_all_accounts(accounts_data):
    rows = []
    for account in accounts_data or []:
        name = account.get("name", "Unknown")
        acct_type = account.get("type")
        if acct_type not in {"SAVING", "LOAN"}:
            continue

        processed = calculate_base_currency_history(account.get("monthlyHistory", []))
        if not processed:
            continue

        latest = processed[-1]
        earliest = processed[0]
        total_contrib = sum(h["contribution"] for h in processed)

        if acct_type == "SAVING":
            latest_pnl = latest["monthly_pnl_bc"]
            hist_pnl = latest["closingBalance"] - earliest["openingBalance"] - total_contrib
            rows.append({
                "Account": name,
                "Type": acct_type,
                "Latest Month": latest["monthKey"],
                "Current Value": latest["closingBalance"],
                "Latest Market Gain/Loss": latest_pnl,
                "Historical Market Gain/Loss": hist_pnl,
                "Debt Balance": np.nan,
                "Latest Interest Paid (Cost)": np.nan,
                "Historical Interest Paid (Cost)": np.nan,
            })
        else:
            latest_principal_paid = latest["openingBalance"] - latest["closingBalance"]
            latest_interest = latest["contribution"] - latest_principal_paid
            hist_principal_paid = earliest["openingBalance"] - latest["closingBalance"]
            hist_interest = total_contrib - hist_principal_paid
            rows.append({
                "Account": name,
                "Type": acct_type,
                "Latest Month": latest["monthKey"],
                "Current Value": np.nan,
                "Latest Market Gain/Loss": np.nan,
                "Historical Market Gain/Loss": np.nan,
                "Debt Balance": latest["closingBalance"],
                "Latest Interest Paid (Cost)": latest_interest,
                "Historical Interest Paid (Cost)": hist_interest,
            })

    return pd.DataFrame(rows)


def format_and_print_account_summary(summary_df):
    logging.info("\n--- 🧾 Detailed Account Summary ---")
    if summary_df is None or summary_df.empty:
        logging.info("No account data found.")
        return

    formatted = summary_df.copy()
    num_cols = [
        c for c in formatted.columns
        if any(k in c for k in ("Value", "Balance", "Gain", "Loss", "Cost", "Paid"))
    ]
    for col in num_cols:
        formatted[col] = formatted[col].map(lambda x: "" if pd.isna(x) else f"{x:,.2f}")

    logging.info(formatted.to_markdown(index=False))