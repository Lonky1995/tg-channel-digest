#!/bin/bash
#
# tg-channel-digest.sh
# Fetches recent messages from the listener API, sends them to an AI API
# for summarization, and posts the digest to Discord via webhook.
#
# Usage: Run via cron every 8 hours (or your preferred interval)
#   0 */8 * * * /path/to/tg-channel-digest.sh >> /var/log/tg-digest.log 2>&1

set -euo pipefail

# ==================== Configuration ====================
# Listener API (local Flask endpoint)
LISTENER_API="http://127.0.0.1:5001"
HOURS=8
MSG_LIMIT=500

# AI API (any OpenAI-compatible endpoint: Claude, GPT, DeepSeek, etc.)
AI_API_URL="https://api.example.com/v1/chat/completions"
AI_API_KEY="YOUR_AI_API_KEY"
AI_MODEL="claude-sonnet-4-20250514"

# Discord webhook
DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/YOUR_WEBHOOK_ID/YOUR_WEBHOOK_TOKEN"
DISCORD_BOT_TOKEN="YOUR_DISCORD_BOT_TOKEN"
DISCORD_CHANNEL_ID="YOUR_CHANNEL_ID"

# ==================== Functions ====================

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*"
}

fetch_messages() {
    log "Fetching messages from last ${HOURS}h..."
    local response
    response=$(curl -s "${LISTENER_API}/api/messages/recent?hours=${HOURS}&limit=${MSG_LIMIT}")

    local count
    count=$(echo "$response" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('count',0))" 2>/dev/null || echo "0")

    if [ "$count" -eq 0 ]; then
        log "No messages found in the last ${HOURS}h. Skipping."
        exit 0
    fi

    log "Fetched ${count} messages"
    echo "$response"
}

format_for_ai() {
    local raw_json="$1"
    python3 -c "
import sys, json

data = json.loads('''$raw_json''')
messages = data.get('data', [])

# Group by channel
channels = {}
for msg in messages:
    ch = msg.get('channel', 'Unknown')
    channels.setdefault(ch, []).append(msg)

output = []
for ch, msgs in sorted(channels.items()):
    output.append(f'=== {ch} ({len(msgs)} messages) ===')
    for m in msgs:
        t = m.get('publishedAt', '')[:16]
        text = m.get('text', '')[:500]
        output.append(f'[{t}] {text}')
    output.append('')

print('\n'.join(output))
"
}

call_ai_api() {
    local content="$1"
    local system_prompt
    system_prompt=$(python3 -c "
import json
with open('$(dirname $0)/../config/prompts.json') as f:
    p = json.load(f)
print(p['channel_summary']['system'])
" 2>/dev/null || echo "You are a crypto market analyst. Summarize the trading signals and sentiment.")

    local user_prompt
    user_prompt=$(python3 -c "
import json
with open('$(dirname $0)/../config/prompts.json') as f:
    p = json.load(f)
tpl = p['channel_summary']['user_template']
print(tpl.replace('{hours}', '${HOURS}').replace('{content}', '''$(echo "$content" | head -c 30000)'''))
" 2>/dev/null || echo "Summarize: $content")

    log "Calling AI API (${AI_MODEL})..."

    local payload
    payload=$(python3 -c "
import json
print(json.dumps({
    'model': '${AI_MODEL}',
    'messages': [
        {'role': 'system', 'content': $(python3 -c "import json; print(json.dumps('$system_prompt'))")},
        {'role': 'user', 'content': $(python3 -c "import json,sys; print(json.dumps(sys.stdin.read()))" <<< "$user_prompt")}
    ],
    'max_tokens': 4000,
    'temperature': 0.3
}))
")

    local response
    response=$(curl -s -X POST "${AI_API_URL}" \
        -H "Content-Type: application/json" \
        -H "Authorization: Bearer ${AI_API_KEY}" \
        -d "$payload")

    echo "$response" | python3 -c "
import sys, json
r = json.load(sys.stdin)
content = r.get('choices', [{}])[0].get('message', {}).get('content', '')
print(content)
"
}

send_to_discord() {
    local summary="$1"
    local max_len=1900

    # Discord has a 2000 char limit per message; split if needed
    local total=${#summary}
    local offset=0
    local part=1

    while [ $offset -lt $total ]; do
        local chunk="${summary:$offset:$max_len}"
        local prefix=""
        if [ $total -gt $max_len ]; then
            prefix="**[Part ${part}]** "
        fi

        local payload
        payload=$(python3 -c "
import json, sys
print(json.dumps({'content': sys.stdin.read()}))
" <<< "${prefix}${chunk}")

        curl -s -X POST "${DISCORD_WEBHOOK_URL}" \
            -H "Content-Type: application/json" \
            -d "$payload" > /dev/null

        offset=$((offset + max_len))
        part=$((part + 1))

        # Rate limit: wait between messages
        [ $offset -lt $total ] && sleep 1
    done

    log "Sent to Discord (${part} parts)"
}

# ==================== Main ====================

log "===== TG Channel Digest Start ====="

raw=$(fetch_messages)
formatted=$(format_for_ai "$raw")
summary=$(call_ai_api "$formatted")

if [ -n "$summary" ] && [ "$summary" != "null" ]; then
    send_to_discord "$summary"
    log "===== Digest Complete ====="
else
    log "AI returned empty summary. Skipping Discord post."
fi
