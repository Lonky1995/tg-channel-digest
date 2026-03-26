"""
SQLite persistent storage module.
All Telegram channel messages are stored permanently.
Supports querying by time range, group, and keyword.
"""

import sqlite3
import os
import threading
from datetime import datetime, timedelta


class SQLiteStorage:
    """SQLite message storage with thread-safe connections"""

    def __init__(self, db_path: str = None):
        if db_path is None:
            db_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'messages.db')
        self.db_path = os.path.abspath(db_path)
        self._local = threading.local()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """Each thread gets its own connection"""
        if not hasattr(self._local, 'conn') or self._local.conn is None:
            self._local.conn = sqlite3.connect(self.db_path, check_same_thread=False)
            self._local.conn.row_factory = sqlite3.Row
            self._local.conn.execute("PRAGMA journal_mode=WAL")
            self._local.conn.execute("PRAGMA synchronous=NORMAL")
        return self._local.conn

    def _init_db(self):
        conn = self._get_conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_key TEXT NOT NULL,
                group_title TEXT,
                group_id TEXT,
                sender_id TEXT,
                text TEXT,
                date TEXT,
                timestamp REAL,
                has_photo INTEGER DEFAULT 0,
                has_video INTEGER DEFAULT 0,
                created_at TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE INDEX IF NOT EXISTS idx_messages_group_key ON messages(group_key);
            CREATE INDEX IF NOT EXISTS idx_messages_date ON messages(date);
            CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(timestamp);
            CREATE INDEX IF NOT EXISTS idx_messages_group_date ON messages(group_key, date);
        """)
        conn.commit()

    def insert_message(self, msg: dict):
        """Insert a single message"""
        conn = self._get_conn()
        conn.execute(
            """INSERT INTO messages (group_key, group_title, group_id, sender_id, text, date, timestamp, has_photo, has_video)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                msg.get('group', ''),
                msg.get('group_title', ''),
                msg.get('group_id', ''),
                str(msg.get('sender_id', '')),
                msg.get('text', ''),
                msg.get('date', ''),
                msg.get('timestamp', 0),
                int(bool(msg.get('has_photo', False))),
                int(bool(msg.get('has_video', False))),
            )
        )
        conn.commit()

    def bulk_insert(self, messages: list):
        """Batch insert (for data migration)"""
        if not messages:
            return
        conn = self._get_conn()
        conn.executemany(
            """INSERT OR IGNORE INTO messages (group_key, group_title, group_id, sender_id, text, date, timestamp, has_photo, has_video)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (
                    m.get('group', ''),
                    m.get('group_title', ''),
                    m.get('group_id', ''),
                    str(m.get('sender_id', '')),
                    m.get('text', ''),
                    m.get('date', ''),
                    m.get('timestamp', 0),
                    int(bool(m.get('has_photo', False))),
                    int(bool(m.get('has_video', False))),
                )
                for m in messages
            ]
        )
        conn.commit()

    def query_recent(self, hours: int = 24, limit: int = 100,
                     group: str = None, keyword: str = None) -> list:
        """Query recent messages (used by /api/messages/recent)"""
        conn = self._get_conn()
        cutoff = datetime.now() - timedelta(hours=hours)
        cutoff_str = cutoff.strftime('%Y-%m-%d %H:%M:%S')

        conditions = ["date >= ? AND text != '' AND text != '[non-text message]'"]
        params: list = [cutoff_str]

        if group:
            conditions.append("group_key = ?")
            params.append(group)

        if keyword:
            conditions.append("text LIKE ?")
            params.append(f"%{keyword}%")

        sql = f"""
            SELECT group_key, group_title, sender_id, text, date, has_photo, has_video
            FROM messages
            WHERE {' AND '.join(conditions)}
            ORDER BY date DESC
            LIMIT ?
        """
        params.append(limit)

        rows = conn.execute(sql, params).fetchall()
        return [
            {
                'channel': r['group_key'],
                'author': r['sender_id'] or '',
                'text': r['text'],
                'publishedAt': r['date'],
                'views': 0,
            }
            for r in rows
        ]

    def query_group_messages(self, group_key: str, limit: int = 50) -> list:
        """Query recent messages for a specific group"""
        conn = self._get_conn()
        rows = conn.execute(
            """SELECT group_key as 'group', group_title, group_id, sender_id,
                      text, date, timestamp, has_photo, has_video
               FROM messages
               WHERE group_key = ?
               ORDER BY timestamp DESC
               LIMIT ?""",
            (group_key, limit)
        ).fetchall()
        result = [dict(r) for r in rows]
        result.reverse()
        return result

    def get_stats(self) -> dict:
        """Get storage statistics"""
        conn = self._get_conn()
        total = conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        groups_rows = conn.execute(
            "SELECT group_key, COUNT(*) as cnt FROM messages GROUP BY group_key ORDER BY cnt DESC"
        ).fetchall()
        return {
            'total_messages': total,
            'groups': {r['group_key']: r['cnt'] for r in groups_rows},
        }

    def count_by_group(self, group_key: str) -> int:
        conn = self._get_conn()
        return conn.execute(
            "SELECT COUNT(*) FROM messages WHERE group_key = ?", (group_key,)
        ).fetchone()[0]

    def migrate_from_json(self, message_history: dict):
        """Migrate data from JSON message_history dict to SQLite"""
        total = 0
        for group_key, msgs in message_history.items():
            if msgs:
                self.bulk_insert(msgs)
                total += len(msgs)
        return total
