import logging
import os
from datetime import datetime


def setup_user_output(console_level=logging.INFO, log_directory="logs", append=False):
    """Configure console and monthly file logging with a single 'YYYY-MM' header at the top."""
    current_month_str = datetime.now().strftime("%Y-%m")
    log_file_path = os.path.join(log_directory, f"{current_month_str}.log")
    os.makedirs(log_directory, exist_ok=True)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    root_logger.propagate = False

    if getattr(root_logger, "_fin_lit_configured", False):
        return

    root_logger.handlers.clear()
    formatter = logging.Formatter("%(message)s")

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(console_level)
    root_logger.addHandler(console_handler)

    mode = "a" if append else "w"
    file_handler = logging.FileHandler(log_file_path, mode=mode, encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.setLevel(console_level)
    root_logger.addHandler(file_handler)

    # Write the month header once at the start of this run's file output
    file_handler.stream.write(f"'{current_month_str}'\n")
    file_handler.stream.flush()

    root_logger._fin_lit_configured = True