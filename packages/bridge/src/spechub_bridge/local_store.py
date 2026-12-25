"""Local SQLite state for single-machine repo directory locks, workspace mapping, and offline outbox."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sanitize_title(raw: str) -> str:
    cleaned = re.sub(r'[/\\:*?"<>|\x00-\x1f\s]+', "-", (raw or "").strip()).strip(".-")
    return cleaned[:48] or "untitled"


class BridgeError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        attached_rules: list[dict[str, Any]] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.attached_rules = attached_rules or []
        self.retryable = retryable

    def to_envelope(self) -> dict[str, Any]:
        res: dict[str, Any] = {
            "ok": False,
            "code": self.code,
            "message": self.message,
            "details": self.details,
            "retryable": self.retryable,
        }
        if self.attached_rules:
            res["attached_rules"] = self.attached_rules
        return res


class LocalBridgeStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS local_repo_locks (
                    repo_path TEXT PRIMARY KEY,
                    story_key TEXT NOT NULL,
                    track_id TEXT NOT NULL,
                    branch_name TEXT NOT NULL,
                    locked_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workspace_map (
                    story_key TEXT PRIMARY KEY,
                    workspace_dir TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS artifact_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    story_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS gate_watches (
                    gate_id TEXT PRIMARY KEY,
                    track_id TEXT NOT NULL,
                    story_key TEXT NOT NULL,
                    gate_type TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    session_title TEXT NOT NULL DEFAULT '',
                    opencode_url TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'watching',
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    # ---------- Workspace directory lifecycle (.pending-<key> -> <key>-<title>) ----------

    def ensure_workspace_dir(
        self,
        workspace_root: Path,
        story_key: str,
        track_key: str,
        final_title: str | None = None,
    ) -> Path:
        workspace_root = workspace_root.expanduser().resolve()
        if workspace_root in (Path("/"), Path.home()):
            raise BridgeError("INVALID_WORKSPACE_ROOT", f"工作区根目录不能是系统根或用户主目录: {workspace_root}")
        for parent in [workspace_root, *workspace_root.parents]:
            if (parent / ".git").exists():
                raise BridgeError("INVALID_WORKSPACE_ROOT", f"工作区根目录禁止位于 Git 仓库内部: {workspace_root}")
        workspace_root.mkdir(parents=True, exist_ok=True)

        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute("SELECT workspace_dir FROM workspace_map WHERE story_key = ?", (story_key,)).fetchone()
            ws_dir = Path(row["workspace_dir"]) if row else (workspace_root / f".pending-{story_key}")

            if final_title and ws_dir.name.startswith(".pending-"):
                safe = sanitize_title(final_title)
                target = workspace_root / f"{story_key}-{safe}"
                if target.exists() and target != ws_dir:
                    target = workspace_root / f"{story_key}-{safe}-1"
                if ws_dir.exists():
                    ws_dir.rename(target)
                ws_dir = target

            (ws_dir / "01-requirement").mkdir(parents=True, exist_ok=True)
            for sub in ("02-design", "03-review", "04-delivery", ".receipts"):
                (ws_dir / "tracks" / track_key / sub).mkdir(parents=True, exist_ok=True)

            conn.execute(
                "INSERT INTO workspace_map(story_key, workspace_dir, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(story_key) DO UPDATE SET workspace_dir=excluded.workspace_dir, updated_at=excluded.updated_at",
                (story_key, str(ws_dir), now),
            )
            return ws_dir

    def get_workspace_dir(self, workspace_root: Path, story_key: str, track_key: str = "backend") -> Path:
        with self._connect() as conn:
            row = conn.execute("SELECT workspace_dir FROM workspace_map WHERE story_key = ?", (story_key,)).fetchone()
            if row and Path(row["workspace_dir"]).exists():
                ws = Path(row["workspace_dir"])
                for sub in ("02-design", "03-review", "04-delivery", ".receipts"):
                    (ws / "tracks" / track_key / sub).mkdir(parents=True, exist_ok=True)
                return ws
        return self.ensure_workspace_dir(workspace_root, story_key, track_key)

    # ---------- Single-machine repo directory lock (replaces server repo_locks!) ----------

    def acquire_repo_locks(self, repo_paths: list[Path], story_key: str, track_id: str, branch_name: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            for rp in repo_paths:
                norm = str(rp.resolve())
                row = conn.execute("SELECT * FROM local_repo_locks WHERE repo_path = ?", (norm,)).fetchone()
                if row and row["track_id"] != track_id:
                    raise BridgeError(
                        "LOCAL_REPO_LOCKED",
                        f"本地仓库目录 {norm} 当前正被本机另一条开发任务 ({row['story_key']}, 分支 {row['branch_name']}) 占用，"
                        "请先完成该任务的提交推送或暂存后再并行开发。",
                        details={"locked_by_story": row["story_key"], "locked_by_track": row["track_id"]},
                    )
            for rp in repo_paths:
                norm = str(rp.resolve())
                conn.execute(
                    "INSERT INTO local_repo_locks(repo_path, story_key, track_id, branch_name, locked_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(repo_path) DO UPDATE SET branch_name=excluded.branch_name, locked_at=excluded.locked_at",
                    (norm, story_key, track_id, branch_name, now),
                )

    def get_repo_lock(self, repo_path: Path) -> dict[str, str] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM local_repo_locks WHERE repo_path = ?", (str(repo_path.resolve()),)).fetchone()
            return dict(row) if row else None

    def release_track_locks(self, track_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM local_repo_locks WHERE track_id = ?", (track_id,))
            return cur.rowcount

    # ---------- Offline artifact outbox ----------

    def enqueue_outbox(self, story_id: str, payload: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO artifact_outbox(story_id, payload_json, created_at) VALUES (?, ?, ?)",
                (story_id, json.dumps(payload, ensure_ascii=False), now),
            )

    def drain_outbox(self) -> list[tuple[int, str, dict[str, Any]]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, story_id, payload_json FROM artifact_outbox ORDER BY id ASC").fetchall()
            return [(int(r["id"]), str(r["story_id"]), json.loads(r["payload_json"])) for r in rows]

    def delete_outbox_item(self, item_id: int) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM artifact_outbox WHERE id = ?", (item_id,))

    # ---------- Persistent pending-gate watchers for OpenCode auto-wakeup ----------

    def upsert_gate_watch(
        self,
        *,
        gate_id: str,
        track_id: str,
        story_key: str,
        gate_type: str,
        engine: str,
        session_id: str,
        session_title: str,
        opencode_url: str,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO gate_watches("
                "gate_id, track_id, story_key, gate_type, engine, session_id, session_title, opencode_url, status, last_error, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'watching', NULL, ?, ?) "
                "ON CONFLICT(gate_id) DO UPDATE SET "
                "session_id=excluded.session_id, session_title=excluded.session_title, "
                "opencode_url=excluded.opencode_url, status='watching', last_error=NULL, updated_at=excluded.updated_at",
                (gate_id, track_id, story_key, gate_type, engine, session_id, session_title, opencode_url, now, now),
            )

    def supersede_track_watches(self, track_id: str, keep_gate_id: str) -> list[str]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT gate_id FROM gate_watches WHERE track_id = ? AND gate_id != ? AND status = 'watching'",
                (track_id, keep_gate_id),
            ).fetchall()
            old_ids = [str(r["gate_id"]) for r in rows]
            if old_ids:
                conn.execute(
                    "UPDATE gate_watches SET status = 'superseded', updated_at = ? "
                    "WHERE track_id = ? AND gate_id != ? AND status = 'watching'",
                    (now, track_id, keep_gate_id),
                )
            return old_ids

    def update_gate_watch_status(self, gate_id: str, status: str, last_error: str | None = None) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE gate_watches SET status = ?, last_error = ?, updated_at = ? WHERE gate_id = ?",
                (status, (last_error or None), now, gate_id),
            )

    def list_active_gate_watches(self, max_age_hours: int = 24) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        out: list[dict[str, Any]] = []
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM gate_watches WHERE status = 'watching' ORDER BY updated_at DESC"
            ).fetchall()
            for r in rows:
                d = dict(r)
                try:
                    ts = datetime.fromisoformat(d["updated_at"])
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    if (now - ts).total_seconds() > max_age_hours * 3600:
                        continue
                except ValueError:
                    pass
                out.append(d)
        return out
