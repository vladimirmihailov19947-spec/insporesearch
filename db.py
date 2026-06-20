"""
db.py — SQLite database layer for Inspo
WAL mode, all helper functions, no Flask imports.
"""
import sqlite3, os, uuid, json, hashlib, threading
from datetime import datetime, timedelta

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "contentраdar.db")
_db_lock = threading.Lock()

# ── Connection helper ──────────────────────────────────────────────────────────
def _conn():
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    """Create all tables if not exist. Enable WAL mode."""
    with _conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA cache_size=-64000")   # 64 MB page cache
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            email      TEXT UNIQUE,
            token      TEXT UNIQUE NOT NULL,
            plan       TEXT NOT NULL DEFAULT 'free',
            runs_used  INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            last_seen  TEXT
        );

        CREATE TABLE IF NOT EXISTS auth_codes (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            email      TEXT NOT NULL,
            code       TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            used       INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS research_cache (
            query_hash  TEXT PRIMARY KEY,
            query_text  TEXT NOT NULL,
            mode        TEXT NOT NULL,
            result_json TEXT NOT NULL,
            created_at  TEXT NOT NULL DEFAULT (datetime('now')),
            expires_at  TEXT NOT NULL,
            hit_count   INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS research_history (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id     INTEGER NOT NULL REFERENCES users(id),
            query_text  TEXT NOT NULL,
            mode        TEXT NOT NULL,
            source      TEXT NOT NULL,
            result_json TEXT NOT NULL,
            from_cache  INTEGER NOT NULL DEFAULT 0,
            created_at  TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS invite_codes (
            code     TEXT PRIMARY KEY,
            plan     TEXT NOT NULL DEFAULT 'paid',
            used_by  INTEGER REFERENCES users(id),
            used_at  TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_users_token ON users(token);
        CREATE INDEX IF NOT EXISTS idx_cache_expires ON research_cache(expires_at);
        CREATE INDEX IF NOT EXISTS idx_history_user ON research_history(user_id);
        """)
    # Seed a few beta invite codes for testing
    _seed_invite_codes(["BETA2024", "RESEARCH1", "CONTENT42", "EARLY100"])

def _seed_invite_codes(codes):
    """Add invite codes that don't exist yet (idempotent)."""
    with _conn() as c:
        for code in codes:
            c.execute(
                "INSERT OR IGNORE INTO invite_codes (code, plan) VALUES (?, 'paid')",
                (code.upper(),)
            )

# ── User helpers ───────────────────────────────────────────────────────────────
def create_anon_user() -> dict:
    """Create anonymous user with a fresh UUID token."""
    token = str(uuid.uuid4())
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO users (token) VALUES (?) RETURNING id, token, plan, runs_used",
            (token,)
        )
        row = cur.fetchone()
    return dict(row)

def get_user_by_token(token: str) -> dict | None:
    if not token:
        return None
    with _conn() as c:
        row = c.execute(
            "SELECT id, email, token, plan, runs_used, created_at FROM users WHERE token=?",
            (token,)
        ).fetchone()
    return dict(row) if row else None

def touch_user(user_id: int):
    with _conn() as c:
        c.execute(
            "UPDATE users SET last_seen=datetime('now') WHERE id=?", (user_id,)
        )

def link_email(token: str, email: str) -> bool:
    """Link email to existing anonymous user. Returns False if email already taken."""
    try:
        with _conn() as c:
            c.execute(
                "UPDATE users SET email=? WHERE token=?", (email.lower().strip(), token)
            )
        return True
    except sqlite3.IntegrityError:
        # email already exists — merge: keep existing plan, update token's last_seen
        return False

def increment_runs(user_id: int):
    with _conn() as c:
        c.execute("UPDATE users SET runs_used=runs_used+1 WHERE id=?", (user_id,))

def upgrade_plan(user_id: int, plan: str = "paid"):
    with _conn() as c:
        c.execute("UPDATE users SET plan=? WHERE id=?", (plan, user_id))

# ── Auth codes ─────────────────────────────────────────────────────────────────
def create_auth_code(email: str) -> str:
    """Generate 6-digit OTP valid for 15 minutes."""
    import random
    code = f"{random.randint(0, 999999):06d}"
    expires = (datetime.utcnow() + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
    with _conn() as c:
        # Invalidate old unused codes for this email
        c.execute("UPDATE auth_codes SET used=1 WHERE email=? AND used=0", (email,))
        c.execute(
            "INSERT INTO auth_codes (email, code, expires_at) VALUES (?,?,?)",
            (email.lower().strip(), code, expires)
        )
    return code

def verify_auth_code(email: str, code: str) -> bool:
    """Return True if code is valid and not expired, marks it used."""
    email = email.lower().strip()
    with _conn() as c:
        row = c.execute(
            "SELECT id FROM auth_codes "
            "WHERE email=? AND code=? AND used=0 AND expires_at > datetime('now') "
            "ORDER BY id DESC LIMIT 1",
            (email, code)
        ).fetchone()
        if not row:
            return False
        c.execute("UPDATE auth_codes SET used=1 WHERE id=?", (row["id"],))
    return True

# ── Invite codes ───────────────────────────────────────────────────────────────
def redeem_invite_code(code: str, user_id: int) -> str | None:
    """Returns plan name if redeemed successfully, None otherwise."""
    code = code.strip().upper()
    with _conn() as c:
        row = c.execute(
            "SELECT code, plan, used_by FROM invite_codes WHERE code=?", (code,)
        ).fetchone()
        if not row or row["used_by"] is not None:
            return None
        plan = row["plan"]
        c.execute(
            "UPDATE invite_codes SET used_by=?, used_at=datetime('now') WHERE code=?",
            (user_id, code)
        )
    return plan

# ── Cache ──────────────────────────────────────────────────────────────────────
def make_cache_key(query: str, mode: str, source_filter: str) -> str:
    payload = f"{query.strip().lower()}|{mode}|{source_filter}"
    return hashlib.sha256(payload.encode()).hexdigest()

def get_cache(query_hash: str) -> dict | None:
    with _conn() as c:
        row = c.execute(
            "SELECT query_hash, query_text, mode, result_json, created_at, hit_count "
            "FROM research_cache "
            "WHERE query_hash=? AND expires_at > datetime('now')",
            (query_hash,)
        ).fetchone()
    return dict(row) if row else None

def save_cache(query_hash: str, query_text: str, mode: str, result: dict):
    expires = (datetime.utcnow() + timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    with _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO research_cache "
            "(query_hash, query_text, mode, result_json, expires_at) VALUES (?,?,?,?,?)",
            (query_hash, query_text, mode, json.dumps(result, ensure_ascii=False), expires)
        )

def increment_cache_hits(query_hash: str):
    with _conn() as c:
        c.execute(
            "UPDATE research_cache SET hit_count=hit_count+1 WHERE query_hash=?",
            (query_hash,)
        )

def cleanup_expired_cache():
    with _conn() as c:
        cur = c.execute("DELETE FROM research_cache WHERE expires_at < datetime('now')")
        return cur.rowcount

# ── History ────────────────────────────────────────────────────────────────────
def save_history(user_id: int, query: str, mode: str, source: str,
                 result: dict, from_cache: bool = False) -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO research_history "
            "(user_id, query_text, mode, source, result_json, from_cache) "
            "VALUES (?,?,?,?,?,?)",
            (user_id, query, mode, source,
             json.dumps(result, ensure_ascii=False), 1 if from_cache else 0)
        )
        return cur.lastrowid

def get_history(user_id: int, limit: int = 20) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT id, query_text, mode, source, from_cache, created_at, result_json "
            "FROM research_history WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id, limit)
        ).fetchall()
    result = []
    for r in rows:
        d = dict(r)
        # Extract topic count without loading full result into memory
        try:
            rj = json.loads(d.pop("result_json") or "{}")
            topics = rj.get("topics") or rj.get("needs") or []
            d["topic_count"] = len(topics)
        except Exception:
            d.pop("result_json", None)
            d["topic_count"] = 0
        result.append(d)
    return result

def get_history_item(run_id: int, user_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute(
            "SELECT id, query_text, mode, source, result_json, from_cache, created_at "
            "FROM research_history WHERE id=? AND user_id=?",
            (run_id, user_id)
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    d["result"] = json.loads(d.pop("result_json"))
    return d

# ── Startup ────────────────────────────────────────────────────────────────────
def start_cache_cleanup_thread():
    """Run cache cleanup once at startup, then every 24h."""
    import time
    def _loop():
        while True:
            try:
                n = cleanup_expired_cache()
                if n:
                    print(f"[db] Cleaned {n} expired cache entries")
            except Exception as e:
                print(f"[db] Cache cleanup error: {e}")
            time.sleep(86400)
    threading.Thread(target=_loop, daemon=True).start()
