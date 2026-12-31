import datetime
import logging
import math
import numpy as np
import pandas as pd

from src.financial_analysis import _normalize_rate, calculate_base_currency_history


def _add_calendar_months(start_date, months):
    month_index = (start_date.year * 12 + (start_date.month - 1)) + int(months)
    year, month_0 = divmod(month_index, 12)
    return datetime.date(year, month_0 + 1, 1)


def calculate_loan_payoff_date(principal, annual_rate, monthly_payment, start_date=None):
    if principal <= 0:
        return 0, "Paid off"
    if monthly_payment <= 0:
        return math.inf, "Payment required"

    if start_date is None:
        start_date = datetime.date.today().replace(day=1)

    monthly_rate = annual_rate / 12.0
    if monthly_rate == 0:
        months = math.ceil(principal / monthly_payment)
    else:
        monthly_interest = principal * monthly_rate
        if monthly_payment <= monthly_interest:
            return math.inf, "Interest not covered"
        months = math.ceil(
            math.log(monthly_payment / (monthly_payment - monthly_interest))
            / math.log(1.0 + monthly_rate)
        )

    payoff_date = _add_calendar_months(start_date, months)
    return int(months), payoff_date.strftime("%Y-%m")


def get_rolling_average_inputs(account_data, lookback_months=3, annual_rate_cap=None):
    acct_type = account_data.get("type")
    processed = calculate_base_currency_history(account_data.get("monthlyHistory", []))
    if not processed:
        return {"avg_rate": 0.0, "avg_contribution": 0.0, "window_label": "none"}

    df = pd.DataFrame(processed)
    df["month_dt"] = pd.to_datetime(df["monthKey"], format="%Y-%m", errors="coerce")
    df = df.dropna(subset=["month_dt"]).sort_values("month_dt")

    if lookback_months is None or lookback_months <= 0:
        window = df
        window_label = f"all ({len(window)}m)"
    else:
        window = df.tail(lookback_months)
        window_label = f"{len(window)}m"

    avg_contribution = float(window["contribution"].iloc[-1])

    if acct_type == "SAVING":
        opening = window["openingBalance"].to_numpy(dtype=float)
        pnl = window["monthly_pnl_bc"].to_numpy(dtype=float)
        valid = opening > 0
        if np.any(valid):
            monthly_rates = pnl[valid] / opening[valid]
            valid_rates = monthly_rates[monthly_rates > -0.99]
            if valid_rates.size > 0:
                monthly_geom = float(np.exp(np.mean(np.log1p(valid_rates))) - 1.0)
                annual_rate = (1.0 + monthly_geom) ** 12.0 - 1.0
        else:
            annual_rate = 0.0

        if annual_rate_cap is not None:
            annual_rate = float(np.clip(annual_rate, -annual_rate_cap, annual_rate_cap))
    elif acct_type == "LOAN":
        latest_rate = window["interestRate"].iloc[-1] if "interestRate" in window.columns else 0.0
        annual_rate = _normalize_rate(latest_rate)
    else:
        annual_rate = 0.0

    return {
        "avg_rate": annual_rate,
        "avg_contribution": avg_contribution,
        "window_label": window_label,
    }


def calculate_simple_projection(current_balance, annual_rate, monthly_payment, months_to_project):
    if months_to_project <= 0:
        return float(current_balance)

    r = annual_rate / 12.0
    fv_pv = current_balance * ((1.0 + r) ** months_to_project)
    if abs(r) < 1e-12:
        fv_pmt = monthly_payment * months_to_project
    else:
        fv_pmt = monthly_payment * (((1.0 + r) ** months_to_project - 1.0) / r)
    return float(fv_pv + fv_pmt)


def run_net_worth_forecast(
    accounts_data,
    forecast_years=10,
    lookback_months=3,
    annual_rate_cap=0.25,
    tfsa_annual_cap=None,
):
    months_to_project = forecast_years * 12
    projected_net_worth = 0.0
    details = []

    latest_keys = [
        h.get("monthKey")
        for acc in (accounts_data or [])
        for h in acc.get("monthlyHistory", [])
        if h.get("monthKey")
    ]
    if latest_keys:
        latest_dt = datetime.datetime.strptime(max(latest_keys), "%Y-%m").date().replace(day=1)
        start_date = _add_calendar_months(latest_dt, 1)
    else:
        start_date = datetime.date.today().replace(day=1)

    for account in accounts_data or []:
        acct_type = account.get("type")
        name = account.get("name", "Unknown")
        if acct_type not in {"SAVING", "LOAN"}:
            continue

        processed = calculate_base_currency_history(account.get("monthlyHistory", []))
        if not processed:
            continue

        current_balance = processed[-1]["closingBalance"]
        if current_balance <= 0:
            continue

        inputs = get_rolling_average_inputs(
            account,
            lookback_months=lookback_months,
            annual_rate_cap=annual_rate_cap if acct_type == "SAVING" else None,
        )
        rate = inputs["avg_rate"]
        raw_contrib = inputs["avg_contribution"]

        if acct_type == "SAVING":
            if "TFSA" in name.upper():
                monthly_pmt = (tfsa_annual_cap / 12.0) if tfsa_annual_cap else 0.0
            else:
                monthly_pmt = raw_contrib

            proj_bal = calculate_simple_projection(current_balance, rate, monthly_pmt, months_to_project)
            projected_net_worth += proj_bal
            months_to_payoff = 0
            payoff_str = "N/A"
        else:
            payment = abs(raw_contrib)
            months_to_payoff, payoff_str = calculate_loan_payoff_date(
                principal=current_balance,
                annual_rate=rate,
                monthly_payment=payment,
                start_date=start_date,
            )
            if months_to_payoff <= months_to_project:
                proj_bal = 0.0
            else:
                proj_bal = max(
                    0.0,
                    calculate_simple_projection(current_balance, rate, -payment, months_to_project),
                )
            projected_net_worth -= proj_bal

        details.append({
            "Account": name,
            "Type": acct_type,
            "Current Balance": current_balance,
            f"{forecast_years} Year Projection": proj_bal,
            "Annual Rate Used": rate,
            "Window": inputs["window_label"],
            "Months to Payoff": months_to_payoff,
            "Payoff Date": payoff_str,
        })

    return {
        "forecast_years": forecast_years,
        "lookback_months": lookback_months,
        "projected_net_worth": projected_net_worth,
        "projection_details": details,
    }


def format_and_print_forecast(forecast_results):
    details = forecast_results.get("projection_details", [])
    years = forecast_results.get("forecast_years", 0)
    lookback = forecast_results.get("lookback_months", 3)
    if not details:
        logging.info("\n--- 🔮 Financial Forecast ---")
        logging.info("No account data available for projection.")
        return

    logging.info(f"\n--- 🔮 {years} Year Financial Forecast Summary (lookback={lookback}) ---")
    logging.info(f"Projected Net Worth in {years} Years: {forecast_results['projected_net_worth']:,.2f}")
    logging.info("-----------------------------------------------------")

    df = pd.DataFrame(details)
    df["Annual Rate Used"] = df["Annual Rate Used"].map(lambda x: f"{x:,.2%}")
    df["Current Balance"] = df["Current Balance"].map(lambda x: f"{x:,.2f}")
    df[f"{years} Year Projection"] = df[f"{years} Year Projection"].map(lambda x: f"{x:,.2f}")
    logging.info(df.to_markdown(index=False))


def summarize_latest_month_from_data(accounts_data):
    """FX-aware latest-month summary with loan interest cost separated from principal."""
    if not accounts_data:
        logging.info("Error: The account data list is empty.")
        return

    latest_keys = [
        h.get("monthKey")
        for acc in accounts_data
        for h in acc.get("monthlyHistory", [])
        if h.get("monthKey")
    ]
    if not latest_keys:
        logging.info("No historical data found in any account to summarize.")
        return

    latest_month_key = max(latest_keys)
    try:
        month_str = datetime.datetime.strptime(latest_month_key, "%Y-%m").strftime("%B %Y")
    except ValueError:
        month_str = latest_month_key

    saving_contrib_bc = 0.0
    debt_payment_bc = 0.0
    saving_pnl_bc = 0.0
    loan_interest_bc = 0.0
    prev_nw_bc = 0.0
    curr_nw_bc = 0.0

    for account in accounts_data:
        acct_type = account.get("type")
        if acct_type not in {"SAVING", "LOAN"}:
            continue

        processed = calculate_base_currency_history(account.get("monthlyHistory", []))
        rec = next((h for h in processed if h["monthKey"] == latest_month_key), None)
        if not rec:
            continue

        if acct_type == "SAVING":
            saving_contrib_bc += rec["contribution"]
            saving_pnl_bc += rec["monthly_pnl_bc"]
            prev_nw_bc += rec["openingBalance"]
            curr_nw_bc += rec["closingBalance"]
        else:
            principal_paid = rec["openingBalance"] - rec["closingBalance"]
            interest = rec["contribution"] - principal_paid
            debt_payment_bc += rec["contribution"]
            loan_interest_bc += interest
            prev_nw_bc -= rec["openingBalance"]
            curr_nw_bc -= rec["closingBalance"]

    net_cash_flow = saving_contrib_bc - debt_payment_bc
    net_pnl = saving_pnl_bc - loan_interest_bc
    actual_nw_change = curr_nw_bc - prev_nw_bc

    logging.info(f"\n--- 💰 Financial Summary for the Latest Month: {month_str} ---")
    logging.info(f"| Saving Contributions (BC):         {saving_contrib_bc:14,.2f}")
    logging.info(f"| Debt Payments (BC):                {debt_payment_bc:14,.2f}")
    logging.info(f"| Net Cash Flow (Savings - Debt):    {net_cash_flow:14,.2f}")
    logging.info(f"| Saving P&L (incl. FX reval):       {saving_pnl_bc:14,.2f}")
    logging.info(f"| Loan Interest Cost:                {loan_interest_bc:14,.2f}")
    logging.info(f"| Net P&L (Savings - Interest):      {net_pnl:14,.2f}")
    logging.info(f"| Actual Net Worth Change (BC):      {actual_nw_change:14,.2f}")