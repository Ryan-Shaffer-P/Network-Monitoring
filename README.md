# Network Monitor

Pings devices and checks HTTP endpoints, posts to a Discord webhook when
something goes down (and again when it comes back up). Won't spam you —
it only alerts on a status *change*, not every failed check.

## Setup

1. Install dependencies:
   ```
   pip install requests pyyaml --break-system-packages
   ```

2. Create a Discord webhook: in your server, go to **Server Settings →
   Integrations → Webhooks → New Webhook**, copy the URL.

3. Edit `config.yaml`:
   - Paste your webhook URL into `discord_webhook_url`
   - Replace the example `targets` with your actual devices/URLs
   - `type: ping` for local devices (IP or hostname)
   - `type: http` for websites/services (full URL)

4. Test it once:
   ```
   python3 monitor.py --once
   ```

5. Run it continuously:
   ```
   python3 monitor.py
   ```

## Keep it running in the background

**Option A — systemd (Linux, recommended):**
Create `/etc/systemd/system/net-monitor.service`:
```ini
[Unit]
Description=Network Monitor
After=network.target

[Service]
ExecStart=/usr/bin/python3 /path/to/net-monitor/monitor.py
WorkingDirectory=/path/to/net-monitor
Restart=always
User=youruser

[Install]
WantedBy=multi-user.target
```
Then:
```
sudo systemctl enable --now net-monitor
```

**Option B — cron + `--once`:**
Add a crontab entry to run every minute instead of looping:
```
* * * * * cd /path/to/net-monitor && /usr/bin/python3 monitor.py --once
```

**Option C — just leave a terminal/tmux/screen session running.**

## Notes
- State (up/down per target) is saved to `state.json` so restarts don't
  re-trigger alerts unnecessarily.
- Ping requires the `ping` binary on the system (present by default on
  Linux/macOS; on some minimal containers you may need to install
  `iputils-ping`).
- Add more targets any time by editing `config.yaml` — no code changes
  needed.
