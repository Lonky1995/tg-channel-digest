# tg-channel-digest

Monitor Telegram channels in real-time, store messages to SQLite, and generate AI-powered digests on a schedule — delivered straight to Discord.

I built this to keep up with 50+ crypto Telegram channels without doomscrolling. Every 8 hours, a cron job pulls recent messages, feeds them to Claude/GPT/DeepSeek, and posts a structured trading digest to my Discord.

## Features

- **Real-time monitoring** — Telethon userbot listens to public (`@username`) and private (entity ID) channels/groups
- **SQLite persistence** — messages indexed by channel, time, and keyword; WAL mode for concurrent reads
- **REST API** — Flask endpoints for querying messages, managing monitored groups, and checking status
- **Scheduled AI digests** — cron + any OpenAI-compatible API (Claude, GPT, DeepSeek, Qwen, etc.)
- **Discord delivery** — webhook posting with automatic message splitting for long digests
- **PM2 process management** — daemon mode with auto-restart

## Architecture

```mermaid
graph LR
    TG[Telegram Channels] -->|Telethon| LISTENER[web_listener.py]
    LISTENER -->|insert| DB[(SQLite)]
    LISTENER -->|Flask API| API[REST Endpoints]

    CRON[cron every 8h] -->|trigger| SCRIPT[tg-channel-digest.sh]
    SCRIPT -->|GET /api/messages/recent| API
    SCRIPT -->|format + prompt| AI[AI API]
    AI -->|structured summary| SCRIPT
    SCRIPT -->|webhook POST| DISCORD[Discord Channel]
```

## Quick Start

### 1. Get Telegram API Credentials

Go to [https://my.telegram.org](https://my.telegram.org), log in with your phone number, and create an application to get your `api_id` and `api_hash`.

> **Important**: Your Telegram account must already be a member of the channels/groups you want to monitor. The listener uses a **userbot** (your personal account), not a bot account.

### 2. Install

```bash
git clone https://github.com/Lonky1995/tg-channel-digest.git
cd tg-channel-digest
pip install -r requirements.txt
```

### 3. Configure

```bash
cp config/config.example.json config/config.json
```

Edit `config/config.json` and fill in your Telegram credentials:

```json
{
  "telegram": {
    "api_id": "12345678",
    "api_hash": "abcdef1234567890abcdef1234567890",
    "session_name": "my_session"
  }
}
```

### 4. First-Time Authentication

```bash
python3 web_listener.py
```

On first run, Telethon will prompt you for:
1. Your phone number (international format, e.g. `+8613800138000`)
2. The verification code sent to your Telegram app
3. Your 2FA password (if enabled)

After successful authentication, a `.session` file is created. Subsequent runs use this file automatically — no need to re-authenticate.

### 5. Configure Monitored Channels

Edit `listener_config.json`:

```json
{
  "groups": [
    "@CryptoInsightsDaily",
    "@whale_alert_io",
    1281474081
  ]
}
```

- **Public channels**: use `@username` format
- **Private channels/groups**: use the positive entity ID (integer, see [Getting Private Channel IDs](#getting-private-channel-ids))

### 6. Run

```bash
# Foreground (for testing)
python3 web_listener.py

# PM2 daemon (for production)
pm2 start "python3 web_listener.py" --name tg-digest
```

Verify it's working:

```bash
curl http://127.0.0.1:5001/api/status
```

### 7. Set Up Scheduled Digests (Optional)

Edit `scripts/tg-channel-digest.sh` — fill in your AI API key and Discord webhook URL, then register a cron job:

```bash
# Run every 8 hours
crontab -e
0 */8 * * * /path/to/tg-channel-digest/scripts/tg-channel-digest.sh >> /var/log/tg-digest.log 2>&1
```

## Configuration

### config/config.json

| Field | Description |
|-------|-------------|
| `telegram.api_id` | From [my.telegram.org](https://my.telegram.org) |
| `telegram.api_hash` | From [my.telegram.org](https://my.telegram.org) |
| `telegram.session_name` | Name for the `.session` file (default: `my_session`) |
| `telegram.proxy` | Optional SOCKS5 proxy config. **Note**: SOCKS5 proxies may prevent receiving real-time updates — test before relying on it |
| `web.host` | Flask bind address (default: `127.0.0.1`) |
| `web.port` | Flask port (default: `5001`) |

### listener_config.json

JSON object with a `groups` array. Supports mixed formats:

```json
{
  "groups": [
    "@public_channel",
    1281474081
  ]
}
```

### config/prompts.json

Customize the AI summarization prompt. The `{hours}` and `{content}` placeholders are replaced at runtime.

## Getting Private Channel IDs

Private channels don't have a public `@username`. You need the positive entity ID. Run this snippet after authentication:

```python
from telethon.sync import TelegramClient

client = TelegramClient('my_session', API_ID, API_HASH)
client.start()

for dialog in client.iter_dialogs():
    if dialog.is_channel or dialog.is_group:
        print(f"{dialog.name:40s} | entity.id = {dialog.entity.id}")
```

Use the `entity.id` value (always positive) in your `listener_config.json`.

> **Warning**: Do NOT use the negative "supergroup ID" format (e.g. `-1001281474081`). Telethon's `get_entity()` does not accept that format. See [Gotchas](#2-private-channel-resolve-fails) below.

## Deployment

### PM2

```bash
pm2 start "python3 /path/to/web_listener.py" --name tg-digest
pm2 save
pm2 startup  # auto-start on reboot
```

### Cron for Digests

```bash
crontab -e

# Every 8 hours
0 */8 * * * /path/to/scripts/tg-channel-digest.sh >> /var/log/tg-digest.log 2>&1

# Or specific times: 6am, 2pm, 10pm
0 6,14,22 * * * /path/to/scripts/tg-channel-digest.sh >> /var/log/tg-digest.log 2>&1
```

### View Logs

```bash
pm2 logs tg-digest --lines 50
tail -f /var/log/tg-digest.log
```

## Gotchas

Real issues I hit while deploying this. Saving you the debugging time.

### 1. Telethon Session Migration Fails

**Symptom**: Copied `.session` file from Mac to VPS, got:
```
AuthKeyDuplicatedError: The authorization key was used under two different IP addresses simultaneously
```

**Cause**: The session file was still being used on the Mac when I started the VPS instance. Telegram's server detected two concurrent sessions from different IPs and revoked the auth key.

**Fix**: Delete the `.session` file on the VPS and re-authenticate there from scratch. **Always fully stop the old instance before migrating.**

### 2. Private Channel Resolve Fails

**Symptom**:
```
Cannot find any entity corresponding to "-1001281474081"
```

**Cause**: Telethon's `get_entity()` doesn't accept Telegram's negative supergroup ID format (the `-100` prefix). It expects the raw positive entity ID.

**Fix**: Use `entity.id` (positive integer like `1281474081`) instead of the negative ID. Get the correct ID using the `get_dialogs()` snippet above.

### 3. SQLite Database Corruption After Transfer

**Symptom**: After `scp messages.db` to another server:
```
database disk image is malformed
```

**Cause**: SQLite in WAL mode uses three files: `.db`, `.db-wal`, and `.db-shm`. Copying only the `.db` file without the WAL leaves uncommitted data behind, corrupting the database.

**Fix**: Before transferring, flush the WAL into the main database file:

```bash
sqlite3 messages.db "PRAGMA wal_checkpoint(TRUNCATE);"
```

Then copy the single `.db` file. The WAL and SHM files will be recreated on next open.

### 4. PM2 Restart Uses Cached Config

**Symptom**: Changed `listener_config.json`, ran `pm2 restart tg-digest`, but the process still monitors the old channel list.

**Fix**: Use `pm2 delete tg-digest && pm2 start ...` instead of `pm2 restart`. PM2's restart sometimes reuses cached process arguments and doesn't pick up file changes.

## AI Digest Prompt Design

The prompt in `config/prompts.json` is designed to produce trader-useful output, not generic summaries. Key design choices:

- **Analyst persona** — writes from a trading desk perspective, not an academic one
- **Signal extraction** — pulls out specific price levels, entries/exits mentioned by KOLs
- **Sentiment scoring** — classifies overall mood with evidence (not just "bullish")
- **Narrative tracking** — identifies what themes/sectors are gaining attention
- **Risk flagging** — highlights warnings, liquidation risks, macro events

You can swap the prompt for your own use case. Any text summarization prompt will work — this tool isn't crypto-specific at its core.

## API Reference

All endpoints are served on `http://127.0.0.1:5001` by default.

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/status` | Service status, connected groups, message count, DB stats |
| `GET/POST` | `/api/messages/recent` | Query recent messages |
| `GET` | `/api/groups` | List monitored groups |
| `POST` | `/api/groups` | Add a group (`{"group": "@channel"}`) |
| `DELETE` | `/api/groups/:name` | Remove a group |
| `GET` | `/api/debug` | Debug info (resolved IDs, connection state) |

### GET /api/messages/recent

Query parameters:
- `hours` (default: 24) — lookback window
- `limit` (default: 100) — max messages returned
- `group` — filter by group key
- `q` / `keyword` — text search

```bash
# Last 8 hours, max 500 messages
curl "http://127.0.0.1:5001/api/messages/recent?hours=8&limit=500"

# Search for "BTC" in a specific channel
curl "http://127.0.0.1:5001/api/messages/recent?q=BTC&group=@CryptoInsightsDaily"
```

## Tech Stack

- **Python 3.10+**
- **[Telethon](https://github.com/LonamiWebs/Telethon)** — Telegram MTProto client
- **[Flask](https://flask.palletsprojects.com/)** — REST API
- **SQLite** — message storage (WAL mode)
- **PM2** — process management
- **cron** — scheduling

## License

[MIT](LICENSE)
