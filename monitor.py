#!/usr/bin/env python3
"""
Network / service uptime monitor.

Checks a list of targets (ping hosts and/or HTTP URLs) on an interval,
and posts a Discord webhook message whenever a target's status changes
(up -> down or down -> up). State is persisted to disk so it survives
restarts and won't spam you with repeat "still down" messages.

Usage:
    python3 monitor.py                 # run continuously
    python3 monitor.py --once          # run a single check pass and exit

Requires: requests   (pip install requests --break-system-packages)
Config:   config.yaml (see config.yaml in this folder)
"""

import argparse
import json
import logging
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import requests
except ImportError:
    sys.exit("Missing dependency 'requests'. Install with:\n"
              "  pip install requests --break-system-packages")

try:
    import yaml
except ImportError:
    sys.exit("Missing dependency 'pyyaml'. Install with:\n"
              "  pip install pyyaml --break-system-packages")

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"
STATE_PATH = BASE_DIR / "state.json"
LOG_PATH = BASE_DIR / "monitor.log"

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(LOG_PATH),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("monitor")


def load_config():
    if not CONFIG_PATH.exists():
        sys.exit(f"Config file not found: {CONFIG_PATH}")
    with open(CONFIG_PATH, "r") as f:
        cfg = yaml.safe_load(f)
    if not cfg or "targets" not in cfg:
        sys.exit("config.yaml must define a top-level 'targets' list.")
    return cfg


def load_state():
    if STATE_PATH.exists():
        try:
            return json.loads(STATE_PATH.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def save_state(state):
    STATE_PATH.write_text(json.dumps(state, indent=2))


def check_ping(host, timeout=3):
    """Returns (is_up, reason). reason explains failures for logging."""
    try:
        result = subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout), host],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if result.returncode == 0:
            return True, "ping ok"
        return False, f"ping failed (exit {result.returncode}): {result.stdout.strip() or result.stderr.strip()}"
    except Exception as e:
        return False, f"ping error: {e}"


def check_http(url, timeout=5, expected_status=None, username=None, password=None,
                verify_ssl=True, ca_cert=None):
    """Returns (is_up, reason). reason explains failures for logging.

    By default, any response below 500 counts as "up" — a 401/403
    auth prompt still means the service is alive, it's just gated.
    Pass expected_status to require an exact status code instead, or
    username/password to authenticate with HTTP Basic Auth.

    verify_ssl=False disables TLS certificate validation (useful for
    self-signed certs on internal services). ca_cert points requests
    at a specific CA bundle/file instead of disabling validation.
    """
    auth = (username, password) if username else None
    verify = ca_cert if ca_cert else verify_ssl
    try:
        if verify_ssl is False:
            requests.packages.urllib3.disable_warnings(
                requests.packages.urllib3.exceptions.InsecureRequestWarning
            )
        resp = requests.get(url, timeout=timeout, auth=auth, verify=verify)
        if expected_status:
            if resp.status_code == expected_status:
                return True, f"status {resp.status_code} (matched expected)"
            return False, f"status {resp.status_code} (expected {expected_status})"
        if resp.status_code < 500:
            return True, f"status {resp.status_code}"
        return False, f"status {resp.status_code} (server error)"
    except requests.exceptions.SSLError as e:
        return False, f"SSL certificate error: {e}"
    except requests.exceptions.Timeout:
        return False, f"timed out after {timeout}s"
    except requests.exceptions.ConnectionError as e:
        return False, f"connection error: {e}"
    except requests.RequestException as e:
        return False, f"request error: {e}"


def run_check(target):
    ttype = target.get("type", "ping")
    if ttype == "ping":
        return check_ping(target["target"], timeout=target.get("timeout", 3))
    elif ttype == "http":
        return check_http(
            target["target"],
            timeout=target.get("timeout", 5),
            expected_status=target.get("expected_status"),
            username=target.get("username"),
            password=target.get("password"),
            verify_ssl=target.get("verify_ssl", True),
            ca_cert=target.get("ca_cert"),
        )
    else:
        log.warning(f"Unknown target type '{ttype}' for {target.get('name')}, skipping.")
        return None, "unknown target type"


def send_discord_alert(webhook_url, name, is_up, target_str, retries=3):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    if is_up:
        title = f"✅ **{name}** is back UP"
        color = 3066993  # green
    else:
        title = f"🔴 **{name}** is DOWN"
        color = 15158332  # red

    payload = {
        "embeds": [
            {
                "title": title,
                "description": f"Target: `{target_str}`\nTime: {now}",
                "color": color,
            }
        ]
    }

    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(webhook_url, json=payload, timeout=10)
            if resp.status_code in (200, 204):
                return
            log.error(f"Discord webhook returned {resp.status_code}: {resp.text}")
        except requests.RequestException as e:
            log.error(f"Discord webhook attempt {attempt} failed: {e}")
        time.sleep(2 * attempt)
    log.error(f"Failed to send Discord alert for {name} after {retries} attempts.")


def run_pass(cfg, state):
    webhook_url = cfg["discord_webhook_url"]
    changed = False

    for target in cfg["targets"]:
        name = target["name"]
        target_str = target["target"]
        result, reason = run_check(target)
        if result is None:
            continue

        prev = state.get(name, {}).get("up")
        state.setdefault(name, {})
        state[name]["up"] = result
        state[name]["last_checked"] = datetime.now(timezone.utc).isoformat()
        state[name]["last_reason"] = reason

        status_word = "UP" if result else "DOWN"
        log_fn = log.info if result else log.warning
        log_fn(f"{name}: {status_word} — {reason}")

        # Only alert on a genuine state change (or first-ever check that's down)
        if prev is None:
            if not result:
                send_discord_alert(webhook_url, name, result, target_str)
                changed = True
        elif prev != result:
            send_discord_alert(webhook_url, name, result, target_str)
            changed = True

    save_state(state)


def main():
    parser = argparse.ArgumentParser(description="Network/service uptime monitor")
    parser.add_argument("--once", action="store_true", help="Run a single check pass and exit")
    args = parser.parse_args()

    cfg = load_config()
    state = load_state()
    interval = cfg.get("check_interval_seconds", 60)

    if args.once:
        run_pass(cfg, state)
        return

    print(f"Starting monitor. Checking {len(cfg['targets'])} targets every {interval}s. Ctrl+C to stop.")
    log.info(f"Logging to {LOG_PATH}")
    try:
        while True:
            run_pass(cfg, state)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()