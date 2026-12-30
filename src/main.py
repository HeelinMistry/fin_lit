import json

from src.api_client import APIClient
from src.financial_analysis import (
    calculate_financial_metrics,
    format_and_print_account_summary,
    format_and_print_metrics,
    summarize_all_accounts,
)
from src.financial_forecast import (
    format_and_print_forecast,
    run_net_worth_forecast,
    summarize_latest_month_from_data,
)
from src.financial_logger import setup_user_output

setup_user_output()

api_client = APIClient()
TEST_USERNAME = "Heelin"

login_response = api_client.login(TEST_USERNAME)
if not login_response or not api_client.auth_token:
    print("Client terminated due to failed login or missing auth token.")
    raise SystemExit(1)

profile_response = api_client.get_user_accounts()
if not (profile_response and profile_response.get("success")):
    print("Skipping Aggregation: Failed to retrieve profile data.")
    raise SystemExit(1)

accounts_data = profile_response.get("data", [])
metrics = calculate_financial_metrics(accounts_data)
format_and_print_metrics(metrics)

account_summary_df = summarize_all_accounts(accounts_data)
format_and_print_account_summary(account_summary_df)

summarize_latest_month_from_data(accounts_data)

scenarios = [
    {"forecast_years": 1, "lookback_months": 12, "annual_rate_cap": None},
    {"forecast_years": 5, "lookback_months": 12, "annual_rate_cap": None},
    {"forecast_years": 1, "lookback_months": 0, "annual_rate_cap": None},
    {"forecast_years": 5, "lookback_months": 0, "annual_rate_cap": None},
]
forecasts = []
for cfg in scenarios:
    res = run_net_worth_forecast(accounts_data, **cfg)
    forecasts.append(res)
    format_and_print_forecast(res)