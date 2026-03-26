"""
Telegram Channel Listener - Web Edition
Architecture: Telethon main thread + Flask daemon thread
Monitors configured Telegram channels/groups and stores messages to SQLite.
"""

import asyncio
import json
import os
import sys
import threading
import time
from datetime import datetime
from flask import Flask, request, jsonify
from telethon import TelegramClient, events
from werkzeug.serving import make_server

# ---- Project paths ----
project_root = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, project_root)

from modules.storage.sqlite_storage import SQLiteStorage

# ==================== Configuration ====================
CONFIG_FILE = os.path.join(project_root, 'config', 'config.json')
GROUPS_FILE = os.path.join(project_root, 'listener_config.json')

def load_app_config():
    """Load Telegram API credentials and web config from config.json"""
    if not os.path.exists(CONFIG_FILE):
        print(f"Error: {CONFIG_FILE} not found. Copy config.example.json and fill in your credentials.", flush=True)
        sys.exit(1)
    with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
        return json.load(f)

app_config = load_app_config()

API_ID = app_config['telegram']['api_id']
API_HASH = app_config['telegram']['api_hash']
SESSION_NAME = app_config['telegram'].get('session_name', 'my_session')
WEB_HOST = app_config.get('web', {}).get('host', '127.0.0.1')
WEB_PORT = app_config.get('web', {}).get('port', 5001)

# ==================== Runtime state ====================
monitored_groups = []   # Configured group list (e.g. ['@cutepandacalls', ...])
resolved_ids = set()    # Resolved positive entity IDs
msg_count = 0           # Received message count
_client_connected = False

# ==================== Load group config ====================
def load_config():
    global monitored_groups
    default = ['@telegram']
    if os.path.exists(GROUPS_FILE):
        try:
            with open(GROUPS_FILE, 'r', encoding='utf-8') as f:
                monitored_groups = json.load(f).get('groups', default)
        except Exception:
            monitored_groups = default[:]
    else:
        monitored_groups = default[:]

def save_config():
    with open(GROUPS_FILE, 'w', encoding='utf-8') as f:
        json.dump({'groups': monitored_groups}, f, ensure_ascii=False, indent=2)

load_config()

# ==================== SQLite ====================
db = SQLiteStorage()

# ==================== Message handler ====================
async def message_handler(event):
    """Process new message -> write to SQLite + print log"""
    global msg_count
    msg_count += 1

    message = event.message
    try:
        chat = await event.get_chat()
        chat_id = chat.id
        chat_title = getattr(chat, 'title', None) or getattr(chat, 'username', None) or f"ID:{chat_id}"
        chat_username = getattr(chat, 'username', None)
    except Exception:
        chat_id = None
        chat_title = "Unknown"
        chat_username = None

    # Match group_key (prefer @username)
    group_key = None
    if chat_username:
        candidate = f"@{chat_username}"
        if candidate in monitored_groups:
            group_key = candidate
    if not group_key:
        group_key = chat_title

    text = message.text or '[non-text message]'

    msg_data = {
        'group': group_key,
        'group_title': chat_title,
        'group_id': str(chat_id) if chat_id else None,
        'text': text,
        'date': message.date.strftime('%Y-%m-%d %H:%M:%S') if message.date else None,
        'sender_id': message.sender_id,
        'has_photo': bool(message.photo),
        'has_video': bool(message.video),
        'timestamp': time.time(),
    }

    try:
        db.insert_message(msg_data)
    except Exception as e:
        print(f"[SQLite] Write failed: {e}", flush=True)

    print(f"[{msg_count}] {chat_title}: {text[:80]}", flush=True)


# ==================== Flask API ====================
app = Flask(__name__)

@app.route('/api/status', methods=['GET'])
def api_status():
    try:
        stats = db.get_stats()
    except Exception:
        stats = {'total_messages': 0, 'groups': {}}
    return jsonify({
        'status': 'running' if _client_connected else 'stopped',
        'is_monitoring': _client_connected,
        'is_connected': _client_connected,
        'groups': monitored_groups,
        'msg_count': msg_count,
        'db_stats': stats,
    })

@app.route('/api/messages/recent', methods=['GET', 'POST'])
def api_messages_recent():
    """Aggregation endpoint for querying recent messages"""
    if request.method == 'POST':
        data = request.json or {}
        hours = int(data.get('sinceHours', data.get('hours', 24)))
        limit = int(data.get('limit', 100))
        group_filter = data.get('group', None)
        keyword = data.get('keyword', data.get('q', None))
    else:
        hours = int(request.args.get('sinceHours', request.args.get('hours', 24)))
        limit = int(request.args.get('limit', 100))
        group_filter = request.args.get('group', None)
        keyword = request.args.get('q', request.args.get('keyword', None))

    try:
        results = db.query_recent(hours=hours, limit=limit, group=group_filter, keyword=keyword)
        return jsonify({
            'success': True,
            'data': results,
            'count': len(results),
            'channels_scanned': len(monitored_groups),
            'hours': hours,
        })
    except Exception as e:
        return jsonify({'success': False, 'message': str(e), 'data': []})

@app.route('/api/groups', methods=['GET'])
def api_groups():
    return jsonify({'groups': monitored_groups})

@app.route('/api/groups', methods=['POST'])
def api_add_group():
    data = request.json or {}
    group = data.get('group', '').strip()
    if not group:
        return jsonify({'success': False, 'message': 'Group name is required'})
    if group in monitored_groups:
        return jsonify({'success': False, 'message': 'Group already exists'})
    monitored_groups.append(group)
    save_config()
    return jsonify({'success': True, 'message': f'Added {group}. Restart to take effect.'})

@app.route('/api/groups/<path:group_name>', methods=['DELETE'])
def api_remove_group(group_name):
    name = group_name if group_name.startswith('@') else f'@{group_name}'
    if name not in monitored_groups:
        return jsonify({'success': False, 'message': 'Group not found'})
    monitored_groups.remove(name)
    save_config()
    return jsonify({'success': True, 'message': f'Removed {name}. Restart to take effect.'})

@app.route('/api/debug', methods=['GET'])
def api_debug():
    return jsonify({
        'connected': _client_connected,
        'msg_count': msg_count,
        'monitored_groups': monitored_groups,
        'resolved_ids': list(resolved_ids),
    })


# ==================== Main ====================
if __name__ == "__main__":
    print("=" * 60)
    print("Telegram Channel Listener")
    print("=" * 60)
    print(f"\nMonitoring {len(monitored_groups)} channels/groups:")
    for i, g in enumerate(monitored_groups, 1):
        print(f"  {i}. {g}")

    def run_flask():
        print("\n" + "=" * 60)
        print(f"Web server starting on http://{WEB_HOST}:{WEB_PORT}")
        print("=" * 60 + "\n", flush=True)
        srv = make_server(WEB_HOST, WEB_PORT, app, threaded=True)
        srv.serve_forever()

    async def main_async():
        global _client_connected, resolved_ids

        client = TelegramClient(SESSION_NAME, API_ID, API_HASH)
        print("Connecting to Telegram...", flush=True)

        try:
            await asyncio.wait_for(client.start(), timeout=30)
        except asyncio.TimeoutError:
            print("Connection timeout (30s)", flush=True)
            return

        me = await client.get_me()
        _client_connected = True
        print(f"Connected as: {me.first_name or 'User'}", flush=True)

        # Resolve groups
        for g in monitored_groups:
            try:
                entity = await client.get_entity(g)
                resolved_ids.add(entity.id)
                print(f"  + {g} -> ID:{entity.id}")
            except Exception as e:
                print(f"  x {g}: {e}")
        sys.stdout.flush()

        # Register global handler with internal filtering
        @client.on(events.NewMessage())
        async def on_new_message(event):
            raw_id = event.chat_id
            positive_id = -raw_id - 1000000000000 if raw_id < -1000000000000 else abs(raw_id)
            if positive_id in resolved_ids:
                await message_handler(event)

        print(f"Listening on {len(resolved_ids)} channels/groups", flush=True)

        # Start Flask after Telethon is ready
        flask_thread = threading.Thread(target=run_flask, daemon=True)
        flask_thread.start()

        await client.run_until_disconnected()

    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        print("\nStopped")
    except OSError as e:
        if "Address already in use" in str(e):
            print(f"\nError: Port {WEB_PORT} already in use")
        else:
            print(f"\nError: {e}")
