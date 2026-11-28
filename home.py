"""
FlowDesk — Full-Stack Project, Task & Knowledge Workspace
Backend powered by Starlette, Pydantic, Uvicorn, and SQLite.

Run with:
    python home.py
Then open:
    http://127.0.0.1:8000
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import shutil
import socket
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, Optional, Type, TypeVar

import uvicorn
from pydantic import BaseModel, Field, ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "flowdesk.db"
SECRET_PATH = BASE_DIR / ".session_secret"
SESSION_COOKIE_NAME = "flowdesk_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 7  # 7 days

TaskStatus = Literal["todo", "in_progress", "review", "done"]
TaskPriority = Literal["low", "medium", "high", "urgent"]
ThemeMode = Literal["light", "dark"]
NoteColor = Literal["slate", "indigo", "emerald", "amber", "rose"]
ModelT = TypeVar("ModelT", bound=BaseModel)


def _load_or_create_secret() -> bytes:
    """Persist a local HMAC secret so sessions survive server restarts."""
    if SECRET_PATH.exists():
        raw = SECRET_PATH.read_text(encoding="utf-8").strip()
        if raw:
            return raw.encode("utf-8")
    generated = secrets.token_hex(32)
    SECRET_PATH.write_text(generated, encoding="utf-8")
    return generated.encode("utf-8")


SESSION_SECRET = _load_or_create_secret()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt_hex, digest_hex = stored_hash.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 120_000)
    return hmac.compare_digest(actual, expected)


def create_session_token(user_id: int) -> str:
    exp = int((datetime.now(timezone.utc) + timedelta(seconds=SESSION_MAX_AGE)).timestamp())
    payload = json.dumps({"uid": user_id, "exp": exp}, separators=(",", ":")).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(SESSION_SECRET, encoded.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{encoded}.{sig}"


def parse_session_token(token: Optional[str]) -> Optional[int]:
    if not token or "." not in token:
        return None
    encoded, sig = token.rsplit(".", 1)
    expected_sig = hmac.new(SESSION_SECRET, encoded.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None
    try:
        padding = "=" * (-len(encoded) % 4)
        payload = json.loads(base64.urlsafe_b64decode(encoded + padding).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(datetime.now(timezone.utc).timestamp()):
            return None
        return int(payload["uid"])
    except (ValueError, KeyError, TypeError):
        return None


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role_title TEXT NOT NULL DEFAULT 'Product Builder',
                theme TEXT NOT NULL DEFAULT 'dark',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'todo',
                priority TEXT NOT NULL DEFAULT 'medium',
                tag TEXT NOT NULL DEFAULT 'General',
                due_date TEXT DEFAULT '',
                position INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                tag TEXT NOT NULL DEFAULT 'Note',
                pinned INTEGER NOT NULL DEFAULT 0,
                color TEXT NOT NULL DEFAULT 'slate',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                entity_title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )
        seed_demo_account(db)


def log_activity(db: sqlite3.Connection, user_id: int, action: str, entity_type: str, entity_title: str) -> None:
    db.execute(
        """
        INSERT INTO activity_log (user_id, action, entity_type, entity_title, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (user_id, action, entity_type, entity_title[:120], utc_now_iso()),
    )


def seed_sample_workspace(db: sqlite3.Connection, user_id: int) -> None:
    now = datetime.now(timezone.utc)

    def iso_offset(days: int = 0, hours: int = 0) -> str:
        return (now + timedelta(days=days, hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def date_offset(days: int) -> str:
        return (now + timedelta(days=days)).strftime("%Y-%m-%d")

    sample_tasks = [
        (
            "Finalize Q4 API schema & validation",
            "Verify Pydantic request models, error payloads, and rate limits across all REST endpoints.",
            "done",
            "high",
            "Backend",
            date_offset(-1),
            1,
            iso_offset(-4),
            iso_offset(-1),
        ),
        (
            "Design responsive Kanban board interactions",
            "Support drag-and-drop card transitions, quick priority badges, and keyboard navigation.",
            "done",
            "medium",
            "Frontend",
            date_offset(0),
            2,
            iso_offset(-3),
            iso_offset(0, -3),
        ),
        (
            "Implement SQLite full-text search filters",
            "Allow instant filtering across task titles, tags, and markdown notes from the top command bar.",
            "in_progress",
            "high",
            "Database",
            date_offset(1),
            1,
            iso_offset(-2),
            iso_offset(0, -2),
        ),
        (
            "Write automated endpoint integration tests",
            "Cover auth session cookies, CRUD persistence, and export endpoints using TestClient.",
            "in_progress",
            "urgent",
            "QA",
            date_offset(2),
            2,
            iso_offset(-2),
            iso_offset(0, -1),
        ),
        (
            "Review dark/light theme contrast ratios",
            "Ensure WCAG AA accessibility compliance on muted text, badges, and interactive focus rings.",
            "review",
            "medium",
            "Design",
            date_offset(3),
            1,
            iso_offset(-1),
            iso_offset(0, -4),
        ),
        (
            "Add JSON workspace backup & restore",
            "Let users download a portable snapshot of their tasks and knowledge notes anytime.",
            "todo",
            "low",
            "Feature",
            date_offset(5),
            1,
            iso_offset(-1),
            iso_offset(-1),
        ),
        (
            "Prepare production deployment checklist",
            "Configure HTTPS reverse proxy, cookie secure flags, and automated SQLite backups.",
            "todo",
            "medium",
            "DevOps",
            date_offset(7),
            2,
            iso_offset(0, -6),
            iso_offset(0, -6),
        ),
    ]

    for row in sample_tasks:
        db.execute(
            """
            INSERT INTO tasks (user_id, title, description, status, priority, tag, due_date, position, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, *row),
        )

    sample_notes = [
        (
            "Architecture & Tech Stack",
            "# FlowDesk Architecture\n\n- **Backend**: Python + Starlette + Uvicorn + SQLite3\n- **Auth**: PBKDF2-SHA256 password hashing + HMAC-signed HttpOnly cookies\n- **Frontend**: Semantic HTML5, CSS Grid/Flexbox design tokens, Vanilla ES6+ JavaScript\n\n## Key Shortcuts\n- Press `N` to create a task\n- Press `/` to focus global search\n- Drag cards across Kanban columns to persist status updates",
            "Architecture",
            1,
            "indigo",
            iso_offset(-3),
            iso_offset(-1),
        ),
        (
            "Sprint Launch Checklist",
            "## Pre-Release Verification\n- [x] Verify responsive mobile sidebar drawer\n- [x] Test dark & light mode persistence\n- [ ] Complete integration smoke test suite\n- [ ] Export sample workspace JSON backup\n\n> Keep iteration cycles tight and ship clean, observable changes.",
            "Sprint",
            1,
            "emerald",
            iso_offset(-2),
            iso_offset(0, -2),
        ),
        (
            "API Design Principles",
            "1. Validate all payloads strictly with Pydantic models.\n2. Return consistent JSON error messages with proper HTTP status codes.\n3. Keep SQLite writes atomic inside explicit transaction contexts.\n4. Log meaningful workspace actions for the live activity stream.",
            "Engineering",
            0,
            "amber",
            iso_offset(-1),
            iso_offset(-1),
        ),
    ]

    for row in sample_notes:
        db.execute(
            """
            INSERT INTO notes (user_id, title, content, tag, pinned, color, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, *row),
        )

    activities = [
        ("Completed", "task", "Finalize Q4 API schema & validation", iso_offset(-1)),
        ("Updated", "note", "Sprint Launch Checklist", iso_offset(0, -4)),
        ("Moved to Review", "task", "Review dark/light theme contrast ratios", iso_offset(0, -3)),
        ("Started", "task", "Write automated endpoint integration tests", iso_offset(0, -1)),
    ]
    for action, etype, etitle, ts in activities:
        db.execute(
            """
            INSERT INTO activity_log (user_id, action, entity_type, entity_title, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, action, etype, etitle, ts),
        )


def seed_demo_account(db: sqlite3.Connection) -> None:
    existing = db.execute("SELECT id FROM users WHERE email = ?", ("demo@flowdesk.dev",)).fetchone()
    if existing:
        return
    cur = db.execute(
        """
        INSERT INTO users (name, email, password_hash, role_title, theme, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            "Alex Rivera",
            "demo@flowdesk.dev",
            hash_password("demo1234"),
            "Lead Full-Stack Engineer",
            "dark",
            utc_now_iso(),
        ),
    )
    seed_sample_workspace(db, cur.lastrowid)


# --- Pydantic Schemas ---


class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=60)
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=6, max_length=128)
    role_title: str = Field(default="Product Builder", max_length=60)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


class PreferencesUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=60)
    role_title: Optional[str] = Field(default=None, min_length=1, max_length=60)
    theme: Optional[ThemeMode] = None


class TaskCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=140)
    description: str = Field(default="", max_length=2000)
    status: TaskStatus = "todo"
    priority: TaskPriority = "medium"
    tag: str = Field(default="General", max_length=32)
    due_date: str = Field(default="", max_length=20)


class TaskUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=140)
    description: Optional[str] = Field(default=None, max_length=2000)
    status: Optional[TaskStatus] = None
    priority: Optional[TaskPriority] = None
    tag: Optional[str] = Field(default=None, max_length=32)
    due_date: Optional[str] = Field(default=None, max_length=20)
    position: Optional[int] = None


class NoteCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=140)
    content: str = Field(default="", max_length=15000)
    tag: str = Field(default="Note", max_length=32)
    pinned: bool = False
    color: NoteColor = "slate"


class NoteUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=140)
    content: Optional[str] = Field(default=None, max_length=15000)
    tag: Optional[str] = Field(default=None, max_length=32)
    pinned: Optional[bool] = None
    color: Optional[NoteColor] = None


# --- Helpers ---


class ApiError(Exception):
    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail


async def api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


async def parse_body(request: Request, model_cls: Type[ModelT]) -> ModelT:
    try:
        raw = await request.json()
    except Exception:
        raise ApiError(400, "Invalid JSON request body.")
    try:
        return model_cls.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors()[0]
        loc = ".".join(str(x) for x in first.get("loc", []))
        msg = first.get("msg", "Invalid input")
        raise ApiError(422, f"{loc}: {msg}" if loc else msg)


def serialize_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "role_title": row["role_title"],
        "theme": row["theme"],
        "created_at": row["created_at"],
    }


def serialize_task(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"],
        "status": row["status"],
        "priority": row["priority"],
        "tag": row["tag"],
        "due_date": row["due_date"] or "",
        "position": row["position"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def serialize_note(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "content": row["content"],
        "tag": row["tag"],
        "pinned": bool(row["pinned"]),
        "color": row["color"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def set_auth_cookie(response: Response, user_id: int) -> None:
    token = create_session_token(user_id)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/",
    )


def get_optional_user(request: Request) -> Optional[dict[str, Any]]:
    user_id = parse_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    if user_id is None:
        return None
    with get_db() as db:
        row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return serialize_user(row) if row else None


def require_user(request: Request) -> dict[str, Any]:
    user = get_optional_user(request)
    if user is None:
        raise ApiError(401, "Authentication required.")
    return user


# --- Static Frontend Routes ---


async def serve_index(_request: Request) -> FileResponse:
    return FileResponse(BASE_DIR / "index.html", media_type="text/html")


async def serve_css(_request: Request) -> FileResponse:
    return FileResponse(BASE_DIR / "style.css", media_type="text/css")


async def serve_js(_request: Request) -> FileResponse:
    return FileResponse(BASE_DIR / "javascpirt.js", media_type="application/javascript")


# --- Health & Auth API ---


async def health_check(_request: Request) -> JSONResponse:
    with get_db() as db:
        db.execute("SELECT 1").fetchone()
    return JSONResponse({"status": "ok", "database": "connected", "timestamp": utc_now_iso()})


async def get_session(request: Request) -> JSONResponse:
    user = get_optional_user(request)
    return JSONResponse({"authenticated": user is not None, "user": user})


async def register(request: Request) -> JSONResponse:
    payload = await parse_body(request, RegisterRequest)
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ApiError(400, "Please enter a valid email address.")

    with get_db() as db:
        existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            raise ApiError(409, "An account with this email already exists.")

        now = utc_now_iso()
        cur = db.execute(
            """
            INSERT INTO users (name, email, password_hash, role_title, theme, created_at)
            VALUES (?, ?, ?, ?, 'dark', ?)
            """,
            (payload.name.strip(), email, hash_password(payload.password), payload.role_title.strip() or "Product Builder", now),
        )
        user_id = cur.lastrowid

        db.execute(
            """
            INSERT INTO tasks (user_id, title, description, status, priority, tag, due_date, position, created_at, updated_at)
            VALUES (?, ?, ?, 'todo', 'medium', 'Onboarding', '', 1, ?, ?)
            """,
            (
                user_id,
                "Create your first project milestone",
                "Edit this task, drag it to In Progress, or press N to add a new task.",
                now,
                now,
            ),
        )
        db.execute(
            """
            INSERT INTO notes (user_id, title, content, tag, pinned, color, created_at, updated_at)
            VALUES (?, ?, ?, 'Welcome', 1, 'indigo', ?, ?)
            """,
            (
                user_id,
                "Welcome to FlowDesk",
                "# Welcome!\n\nYour workspace is backed by **Python + SQLite**.\n\n- Every task, note, and theme preference persists in the database.\n- Use the **Kanban Board**, **Notes Studio**, and **Overview** views from the sidebar.",
                now,
                now,
            ),
        )
        log_activity(db, user_id, "Created account", "workspace", payload.name.strip())
        user_row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    resp = JSONResponse({"user": serialize_user(user_row)}, status_code=201)
    set_auth_cookie(resp, user_id)
    return resp


async def login(request: Request) -> JSONResponse:
    payload = await parse_body(request, LoginRequest)
    email = payload.email.strip().lower()
    with get_db() as db:
        user_row = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not user_row or not verify_password(payload.password, user_row["password_hash"]):
            raise ApiError(401, "Invalid email or password.")
        user = serialize_user(user_row)

    resp = JSONResponse({"user": user})
    set_auth_cookie(resp, user["id"])
    return resp


async def login_demo(_request: Request) -> JSONResponse:
    with get_db() as db:
        seed_demo_account(db)
        user_row = db.execute("SELECT * FROM users WHERE email = ?", ("demo@flowdesk.dev",)).fetchone()
        user = serialize_user(user_row)
    resp = JSONResponse({"user": user})
    set_auth_cookie(resp, user["id"])
    return resp


async def logout(_request: Request) -> JSONResponse:
    resp = JSONResponse({"message": "Signed out"})
    resp.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return resp


async def update_preferences(request: Request) -> JSONResponse:
    user = require_user(request)
    payload = await parse_body(request, PreferencesUpdate)

    updates: list[str] = []
    values: list[Any] = []
    if payload.name is not None:
        updates.append("name = ?")
        values.append(payload.name.strip())
    if payload.role_title is not None:
        updates.append("role_title = ?")
        values.append(payload.role_title.strip())
    if payload.theme is not None:
        updates.append("theme = ?")
        values.append(payload.theme)

    if not updates:
        return JSONResponse({"user": user})

    values.append(user["id"])
    with get_db() as db:
        db.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", values)
        updated_row = db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
    return JSONResponse({"user": serialize_user(updated_row)})


# --- Dashboard & Analytics ---


async def get_dashboard(request: Request) -> JSONResponse:
    user = require_user(request)
    with get_db() as db:
        task_rows = db.execute(
            "SELECT * FROM tasks WHERE user_id = ? ORDER BY position ASC, id DESC",
            (user["id"],),
        ).fetchall()
        note_rows = db.execute(
            "SELECT * FROM notes WHERE user_id = ? ORDER BY pinned DESC, updated_at DESC",
            (user["id"],),
        ).fetchall()
        activity_rows = db.execute(
            "SELECT * FROM activity_log WHERE user_id = ? ORDER BY id DESC LIMIT 12",
            (user["id"],),
        ).fetchall()

    tasks = [serialize_task(r) for r in task_rows]
    notes = [serialize_note(r) for r in note_rows]
    activity = [
        {
            "id": r["id"],
            "action": r["action"],
            "entity_type": r["entity_type"],
            "entity_title": r["entity_title"],
            "created_at": r["created_at"],
        }
        for r in activity_rows
    ]

    today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    status_counts = {"todo": 0, "in_progress": 0, "review": 0, "done": 0}
    priority_counts = {"low": 0, "medium": 0, "high": 0, "urgent": 0}
    overdue_count = 0

    for t in tasks:
        if t["status"] in status_counts:
            status_counts[t["status"]] += 1
        if t["priority"] in priority_counts:
            priority_counts[t["priority"]] += 1
        if t["due_date"] and t["due_date"] < today_str and t["status"] != "done":
            overdue_count += 1

    total = len(tasks)
    done = status_counts["done"]
    completion_rate = round((done / total) * 100) if total else 0

    day_labels = []
    day_map: dict[str, int] = {}
    now_date = datetime.now(timezone.utc).date()
    for offset in range(6, -1, -1):
        d = now_date - timedelta(days=offset)
        key = d.strftime("%Y-%m-%d")
        day_labels.append({"date": key, "label": d.strftime("%a")})
        day_map[key] = 0

    for t in tasks:
        d_key = t["updated_at"][:10]
        if d_key in day_map:
            day_map[d_key] += 1
    for n in notes:
        d_key = n["updated_at"][:10]
        if d_key in day_map:
            day_map[d_key] += 1

    weekly_activity = [{"date": d["date"], "label": d["label"], "count": day_map[d["date"]]} for d in day_labels]

    return JSONResponse(
        {
            "user": user,
            "tasks": tasks,
            "notes": notes,
            "activity": activity,
            "stats": {
                "total_tasks": total,
                "completed_tasks": done,
                "active_tasks": total - done,
                "overdue_tasks": overdue_count,
                "total_notes": len(notes),
                "pinned_notes": sum(1 for n in notes if n["pinned"]),
                "completion_rate": completion_rate,
                "by_status": status_counts,
                "by_priority": priority_counts,
                "weekly_activity": weekly_activity,
            },
        }
    )


# --- Tasks CRUD ---


async def list_tasks(request: Request) -> JSONResponse:
    user = require_user(request)
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM tasks WHERE user_id = ? ORDER BY position ASC, id DESC",
            (user["id"],),
        ).fetchall()
    return JSONResponse({"tasks": [serialize_task(r) for r in rows]})


async def create_task(request: Request) -> JSONResponse:
    user = require_user(request)
    payload = await parse_body(request, TaskCreate)
    now = utc_now_iso()
    title = payload.title.strip()
    if not title:
        raise ApiError(400, "Task title cannot be empty.")

    with get_db() as db:
        max_pos = db.execute(
            "SELECT COALESCE(MAX(position), 0) FROM tasks WHERE user_id = ? AND status = ?",
            (user["id"], payload.status),
        ).fetchone()[0]
        cur = db.execute(
            """
            INSERT INTO tasks (user_id, title, description, status, priority, tag, due_date, position, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user["id"],
                title,
                payload.description.strip(),
                payload.status,
                payload.priority,
                payload.tag.strip() or "General",
                payload.due_date.strip(),
                int(max_pos) + 1,
                now,
                now,
            ),
        )
        log_activity(db, user["id"], "Created", "task", title)
        row = db.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
    return JSONResponse({"task": serialize_task(row)}, status_code=201)


async def update_task(request: Request) -> JSONResponse:
    user = require_user(request)
    task_id = int(request.path_params["task_id"])
    payload = await parse_body(request, TaskUpdate)

    with get_db() as db:
        existing = db.execute(
            "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, user["id"]),
        ).fetchone()
        if not existing:
            raise ApiError(404, "Task not found.")

        updates: list[str] = []
        values: list[Any] = []
        if payload.title is not None:
            clean = payload.title.strip()
            if not clean:
                raise ApiError(400, "Task title cannot be empty.")
            updates.append("title = ?")
            values.append(clean)
        if payload.description is not None:
            updates.append("description = ?")
            values.append(payload.description.strip())
        if payload.status is not None:
            updates.append("status = ?")
            values.append(payload.status)
        if payload.priority is not None:
            updates.append("priority = ?")
            values.append(payload.priority)
        if payload.tag is not None:
            updates.append("tag = ?")
            values.append(payload.tag.strip() or "General")
        if payload.due_date is not None:
            updates.append("due_date = ?")
            values.append(payload.due_date.strip())
        if payload.position is not None:
            updates.append("position = ?")
            values.append(payload.position)

        if updates:
            updates.append("updated_at = ?")
            values.append(utc_now_iso())
            values.extend([task_id, user["id"]])
            db.execute(f"UPDATE tasks SET {', '.join(updates)} WHERE id = ? AND user_id = ?", values)

            task_name = payload.title.strip() if payload.title is not None else existing["title"]
            if payload.status is not None and payload.status != existing["status"]:
                label_map = {
                    "todo": "Moved to To Do",
                    "in_progress": "Started",
                    "review": "Moved to Review",
                    "done": "Completed",
                }
                log_activity(db, user["id"], label_map[payload.status], "task", task_name)
            else:
                log_activity(db, user["id"], "Updated", "task", task_name)

        row = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return JSONResponse({"task": serialize_task(row)})


async def delete_task(request: Request) -> JSONResponse:
    user = require_user(request)
    task_id = int(request.path_params["task_id"])
    with get_db() as db:
        existing = db.execute(
            "SELECT title FROM tasks WHERE id = ? AND user_id = ?",
            (task_id, user["id"]),
        ).fetchone()
        if not existing:
            raise ApiError(404, "Task not found.")
        db.execute("DELETE FROM tasks WHERE id = ? AND user_id = ?", (task_id, user["id"]))
        log_activity(db, user["id"], "Deleted", "task", existing["title"])
    return JSONResponse({"message": "Task deleted"})


# --- Notes CRUD ---


async def list_notes(request: Request) -> JSONResponse:
    user = require_user(request)
    with get_db() as db:
        rows = db.execute(
            "SELECT * FROM notes WHERE user_id = ? ORDER BY pinned DESC, updated_at DESC",
            (user["id"],),
        ).fetchall()
    return JSONResponse({"notes": [serialize_note(r) for r in rows]})


async def create_note(request: Request) -> JSONResponse:
    user = require_user(request)
    payload = await parse_body(request, NoteCreate)
    title = payload.title.strip()
    if not title:
        raise ApiError(400, "Note title cannot be empty.")
    now = utc_now_iso()
    with get_db() as db:
        cur = db.execute(
            """
            INSERT INTO notes (user_id, title, content, tag, pinned, color, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user["id"],
                title,
                payload.content,
                payload.tag.strip() or "Note",
                1 if payload.pinned else 0,
                payload.color,
                now,
                now,
            ),
        )
        log_activity(db, user["id"], "Created", "note", title)
        row = db.execute("SELECT * FROM notes WHERE id = ?", (cur.lastrowid,)).fetchone()
    return JSONResponse({"note": serialize_note(row)}, status_code=201)


async def update_note(request: Request) -> JSONResponse:
    user = require_user(request)
    note_id = int(request.path_params["note_id"])
    payload = await parse_body(request, NoteUpdate)

    with get_db() as db:
        existing = db.execute(
            "SELECT * FROM notes WHERE id = ? AND user_id = ?",
            (note_id, user["id"]),
        ).fetchone()
        if not existing:
            raise ApiError(404, "Note not found.")

        updates: list[str] = []
        values: list[Any] = []
        if payload.title is not None:
            clean = payload.title.strip()
            if not clean:
                raise ApiError(400, "Note title cannot be empty.")
            updates.append("title = ?")
            values.append(clean)
        if payload.content is not None:
            updates.append("content = ?")
            values.append(payload.content)
        if payload.tag is not None:
            updates.append("tag = ?")
            values.append(payload.tag.strip() or "Note")
        if payload.pinned is not None:
            updates.append("pinned = ?")
            values.append(1 if payload.pinned else 0)
        if payload.color is not None:
            updates.append("color = ?")
            values.append(payload.color)

        if updates:
            updates.append("updated_at = ?")
            values.append(utc_now_iso())
            values.extend([note_id, user["id"]])
            db.execute(f"UPDATE notes SET {', '.join(updates)} WHERE id = ? AND user_id = ?", values)
            note_name = payload.title.strip() if payload.title is not None else existing["title"]
            log_activity(db, user["id"], "Updated", "note", note_name)

        row = db.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
    return JSONResponse({"note": serialize_note(row)})


async def delete_note(request: Request) -> JSONResponse:
    user = require_user(request)
    note_id = int(request.path_params["note_id"])
    with get_db() as db:
        existing = db.execute(
            "SELECT title FROM notes WHERE id = ? AND user_id = ?",
            (note_id, user["id"]),
        ).fetchone()
        if not existing:
            raise ApiError(404, "Note not found.")
        db.execute("DELETE FROM notes WHERE id = ? AND user_id = ?", (note_id, user["id"]))
        log_activity(db, user["id"], "Deleted", "note", existing["title"])
    return JSONResponse({"message": "Note deleted"})


# --- Workspace Backup & Reset ---


async def export_workspace(request: Request) -> JSONResponse:
    user = require_user(request)
    with get_db() as db:
        tasks = [
            serialize_task(r)
            for r in db.execute("SELECT * FROM tasks WHERE user_id = ? ORDER BY id ASC", (user["id"],)).fetchall()
        ]
        notes = [
            serialize_note(r)
            for r in db.execute("SELECT * FROM notes WHERE user_id = ? ORDER BY id ASC", (user["id"],)).fetchall()
        ]

    payload = {
        "exported_at": utc_now_iso(),
        "user": {"name": user["name"], "email": user["email"], "role_title": user["role_title"]},
        "tasks": tasks,
        "notes": notes,
    }
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": 'attachment; filename="flowdesk-backup.json"'},
    )


async def reset_workspace(request: Request) -> JSONResponse:
    user = require_user(request)
    with get_db() as db:
        db.execute("DELETE FROM tasks WHERE user_id = ?", (user["id"],))
        db.execute("DELETE FROM notes WHERE user_id = ?", (user["id"],))
        db.execute("DELETE FROM activity_log WHERE user_id = ?", (user["id"],))
        seed_sample_workspace(db, user["id"])
    return JSONResponse({"message": "Workspace restored to sample data."})


def _is_port_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.15):
            return True
    except OSError:
        return False


async def polyglot_status(_request: Request) -> JSONResponse:
    specs = [
        ("Python", "home.py", "python", "python home.py", 8000, True),
        ("Java", "Application.java", "javac", "javac Application.java && java Application", 8080, False),
        ("Go", "main.go", "go", "go run main.go", 8082, False),
        ("Rust", "main.rs", "rustc", "rustc main.rs -O && ./main", 8083, False),
        ("C# / .NET", "Program.cs", "dotnet", "dotnet run", 8084, False),
        ("PHP", "index.php", "php", "php -S 127.0.0.1:8085 index.php", 8085, False),
        ("Ruby Rack", "config.ru", "rackup", "rackup -p 8086 config.ru", 8086, False),
    ]
    engines = []
    for lang, filename, binary, cmd, port, is_active in specs:
        fp = BASE_DIR / filename
        engines.append(
            {
                "language": lang,
                "file": filename,
                "exists": fp.exists() and fp.stat().st_size > 0,
                "bytes": fp.stat().st_size if fp.exists() else 0,
                "runtime_installed": shutil.which(binary) is not None,
                "command": cmd,
                "port": port,
                "online": True if is_active else _is_port_open(port),
                "primary": is_active,
            }
        )
    return JSONResponse({"engines": engines})


@asynccontextmanager
async def lifespan(_app: Starlette):
    init_db()
    yield


routes = [
    Route("/", serve_index, methods=["GET"]),
    Route("/style.css", serve_css, methods=["GET"]),
    Route("/javascpirt.js", serve_js, methods=["GET"]),
    Route("/api/health", health_check, methods=["GET"]),
    Route("/api/auth/session", get_session, methods=["GET"]),
    Route("/api/auth/register", register, methods=["POST"]),
    Route("/api/auth/login", login, methods=["POST"]),
    Route("/api/auth/demo", login_demo, methods=["POST"]),
    Route("/api/auth/logout", logout, methods=["POST"]),
    Route("/api/auth/preferences", update_preferences, methods=["PATCH"]),
    Route("/api/dashboard", get_dashboard, methods=["GET"]),
    Route("/api/tasks", list_tasks, methods=["GET"]),
    Route("/api/tasks", create_task, methods=["POST"]),
    Route("/api/tasks/{task_id:int}", update_task, methods=["PATCH"]),
    Route("/api/tasks/{task_id:int}", delete_task, methods=["DELETE"]),
    Route("/api/notes", list_notes, methods=["GET"]),
    Route("/api/notes", create_note, methods=["POST"]),
    Route("/api/notes/{note_id:int}", update_note, methods=["PATCH"]),
    Route("/api/notes/{note_id:int}", delete_note, methods=["DELETE"]),
    Route("/api/workspace/export", export_workspace, methods=["GET"]),
    Route("/api/workspace/reset", reset_workspace, methods=["POST"]),
    Route("/api/polyglot/status", polyglot_status, methods=["GET"]),
]

app = Starlette(
    routes=routes,
    lifespan=lifespan,
    exception_handlers={ApiError: api_error_handler},
)


if __name__ == "__main__":
    uvicorn.run("home:app", host="127.0.0.1", port=8000, reload=False)
