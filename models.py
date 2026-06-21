import sqlite3
import os
import threading
from datetime import datetime, date
from werkzeug.security import generate_password_hash

from config import DATABASE_PATH, ADMIN_USERNAME, ADMIN_PASSWORD, TIME_CHECK_INTERVAL

_lock = threading.Lock()
_account_timer_thread = None
_stop_account_timer = threading.Event()


def _today_str() -> str:
    return date.today().isoformat()


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_db():
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _column_exists(conn, table, column):
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


def _migrate_users_table():
    """把旧版按日重置的时长模型迁移为累计总时长模型。

    新模型：
      - allowed_days: 可用天数
      - allowed_hours_per_day: 每天可用小时数
      - used_minutes_total: 从创建角色开始累计已用分钟数
      - created_at: 角色创建时间
    """
    with _lock, get_db() as conn:
        has_old_allowed = _column_exists(conn, "users", "allowed_minutes")
        has_old_used = _column_exists(conn, "users", "used_minutes_today")
        has_old_reset = _column_exists(conn, "users", "last_reset_date")

        has_days = _column_exists(conn, "users", "allowed_days")
        has_hours = _column_exists(conn, "users", "allowed_hours_per_day")
        has_total = _column_exists(conn, "users", "used_minutes_total")
        has_created = _column_exists(conn, "users", "created_at")

        # 1. 添加新字段
        if not has_days:
            conn.execute("ALTER TABLE users ADD COLUMN allowed_days INTEGER NOT NULL DEFAULT 0")
        if not has_hours:
            conn.execute("ALTER TABLE users ADD COLUMN allowed_hours_per_day INTEGER NOT NULL DEFAULT 24")
        if not has_total:
            conn.execute("ALTER TABLE users ADD COLUMN used_minutes_total INTEGER NOT NULL DEFAULT 0")
        if not has_created:
            conn.execute("ALTER TABLE users ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")

        # 2. 如果有旧数据，简单迁移：已用时长继承，新配额交给管理员重新设置
        if has_old_used and has_total:
            conn.execute("UPDATE users SET used_minutes_total = used_minutes_today WHERE used_minutes_total = 0")
        if has_old_allowed and has_days and has_hours:
            # 把旧的每日分钟数尽量转为“每天可用小时数”，默认给 7 天，让管理员后续再调整
            conn.execute(
                """
                UPDATE users
                SET allowed_hours_per_day = CASE
                    WHEN allowed_minutes > 0 THEN MAX(1, (allowed_minutes + 59) / 60)
                    ELSE 0
                END,
                    allowed_days = CASE
                    WHEN allowed_minutes > 0 THEN 7
                    ELSE 0
                END
                WHERE allowed_days = 0 AND allowed_hours_per_day = 0
                """
            )
        if has_old_reset and has_created:
            conn.execute(
                "UPDATE users SET created_at = ? WHERE created_at = ''",
                (_now_str(),)
            )

        # 3. 清理旧字段：SQLite 不支持直接 DROP COLUMN，需要重建表
        if has_old_allowed or has_old_used or has_old_reset:
            conn.executescript(
                """
                CREATE TABLE users_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    allowed_days INTEGER NOT NULL DEFAULT 0,
                    allowed_hours_per_day INTEGER NOT NULL DEFAULT 24,
                    used_minutes_total INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT ''
                );
                INSERT INTO users_new
                    (id, username, password_hash, role,
                     allowed_days, allowed_hours_per_day, used_minutes_total, created_at)
                SELECT id, username, password_hash, role,
                       allowed_days, allowed_hours_per_day, used_minutes_total, created_at
                FROM users;
                DROP TABLE users;
                ALTER TABLE users_new RENAME TO users;
                """
            )


def init_db():
    os.makedirs(os.path.dirname(DATABASE_PATH), exist_ok=True)
    with _lock, get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                allowed_days INTEGER NOT NULL DEFAULT 0,
                allowed_hours_per_day INTEGER NOT NULL DEFAULT 24,
                used_minutes_total INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                details TEXT
            );

            CREATE TABLE IF NOT EXISTS mod_uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT UNIQUE NOT NULL,
                mod_name TEXT NOT NULL,
                uploaded_by TEXT NOT NULL,
                uploaded_at TEXT NOT NULL
            );
            """
        )
    _migrate_users_table()
    ensure_admin_user()


def ensure_admin_user():
    with _lock, get_db() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE username = ?", (ADMIN_USERNAME,)
        ).fetchone()
        if user is None:
            conn.execute(
                """
                INSERT INTO users (username, password_hash, role, allowed_days,
                                   allowed_hours_per_day, used_minutes_total, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ADMIN_USERNAME,
                    generate_password_hash(ADMIN_PASSWORD),
                    "admin",
                    0,
                    0,
                    0,
                    _now_str(),
                ),
            )


def get_user_by_username(username: str):
    with _lock, get_db() as conn:
        return conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()


def get_user_by_id(user_id: int):
    with _lock, get_db() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def list_users():
    with _lock, get_db() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY id").fetchall()
        return [dict(r) for r in rows]


def create_user(
    username: str,
    password: str,
    role: str = "user",
    allowed_days: int = 0,
    allowed_hours_per_day: int = 24,
):
    try:
        with _lock, get_db() as conn:
            conn.execute(
                """
                INSERT INTO users (username, password_hash, role, allowed_days,
                                   allowed_hours_per_day, used_minutes_total, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    username,
                    generate_password_hash(password),
                    role,
                    allowed_days,
                    allowed_hours_per_day,
                    0,
                    _now_str(),
                ),
            )
        return True
    except sqlite3.IntegrityError:
        return False


def update_user(
    user_id: int,
    allowed_days: int = None,
    allowed_hours_per_day: int = None,
    password: str = None,
):
    with _lock, get_db() as conn:
        if allowed_days is not None:
            conn.execute(
                "UPDATE users SET allowed_days = ? WHERE id = ?",
                (allowed_days, user_id),
            )
        if allowed_hours_per_day is not None:
            conn.execute(
                "UPDATE users SET allowed_hours_per_day = ? WHERE id = ?",
                (allowed_hours_per_day, user_id),
            )
        if password:
            conn.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (generate_password_hash(password), user_id),
            )


def delete_user(user_id: int):
    with _lock, get_db() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def reset_used_minutes(user_id: int):
    with _lock, get_db() as conn:
        conn.execute(
            "UPDATE users SET used_minutes_total = 0, created_at = ? WHERE id = ?",
            (_now_str(), user_id),
        )


def total_allowed_minutes(user_row: dict) -> int:
    return user_row["allowed_days"] * user_row["allowed_hours_per_day"] * 60


def remaining_minutes(user_row: dict) -> int:
    return max(0, total_allowed_minutes(user_row) - user_row["used_minutes_total"])


def add_used_minutes(user_id: int, minutes: int):
    with _lock, get_db() as conn:
        conn.execute(
            "UPDATE users SET used_minutes_total = used_minutes_total + ? WHERE id = ?",
            (minutes, user_id),
        )
        row = conn.execute(
            "SELECT allowed_days, allowed_hours_per_day, used_minutes_total FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        return dict(row) if row else None


def log_action(username: str, action: str, details: str = ""):
    with _lock, get_db() as conn:
        conn.execute(
            "INSERT INTO logs (timestamp, username, action, details) VALUES (?, ?, ?, ?)",
            (_now_str(), username, action, details),
        )


def get_logs(limit: int = 200):
    with _lock, get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


# mod upload tracking helpers


def record_mod_upload(filename: str, mod_name: str, username: str):
    try:
        with _lock, get_db() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO mod_uploads (filename, mod_name, uploaded_by, uploaded_at) VALUES (?, ?, ?, ?)",
                (filename, mod_name, username, _now_str()),
            )
    except sqlite3.IntegrityError:
        pass


def get_mod_upload_record(filename: str):
    with _lock, get_db() as conn:
        return conn.execute(
            "SELECT * FROM mod_uploads WHERE filename = ?", (filename,)
        ).fetchone()


def delete_mod_upload_record(filename: str):
    with _lock, get_db() as conn:
        conn.execute("DELETE FROM mod_uploads WHERE filename = ?", (filename,))


# ------------------------------------------------------------------
# Account lifetime timer: time ticks from account creation regardless
# of whether the Factorio server is running.
# ------------------------------------------------------------------


def _tick_account_time():
    """根据每个用户的创建时间，把已用时长同步到当前实际经过的分钟数。"""
    now = datetime.now()
    with _lock, get_db() as conn:
        rows = conn.execute(
            """
            SELECT id, created_at, used_minutes_total,
                   allowed_days, allowed_hours_per_day
            FROM users
            """
        ).fetchall()
        for row in rows:
            created_at = row["created_at"]
            if not created_at:
                continue
            try:
                created = datetime.fromisoformat(created_at)
            except ValueError:
                continue
            elapsed_seconds = (now - created).total_seconds()
            expected_used = int(elapsed_seconds / 60.0)
            total_allowed = row["allowed_days"] * row["allowed_hours_per_day"] * 60
            new_used = min(expected_used, total_allowed)
            to_add = new_used - row["used_minutes_total"]
            if to_add > 0:
                conn.execute(
                    "UPDATE users SET used_minutes_total = ? WHERE id = ?",
                    (new_used, row["id"]),
                )


def _account_timer_loop():
    while not _stop_account_timer.wait(TIME_CHECK_INTERVAL):
        try:
            _tick_account_time()
        except Exception:
            # 定时器不要因异常退出
            pass


def start_account_timer():
    """启动账号生命周期计时器，幂等。"""
    global _account_timer_thread
    if _account_timer_thread is None or not _account_timer_thread.is_alive():
        _stop_account_timer.clear()
        _account_timer_thread = threading.Thread(target=_account_timer_loop, daemon=True)
        _account_timer_thread.start()
