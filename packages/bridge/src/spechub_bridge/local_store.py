"""Local SQLite state for single-machine repo directory locks, workspace mapping, and offline outbox."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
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
                    owner_instance_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'watching',
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS track_sessions (
                    track_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    session_title TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS receipt_watches (
                    execution_id TEXT PRIMARY KEY,
                    track_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    story_key TEXT NOT NULL,
                    role TEXT NOT NULL,
                    receipt_path TEXT NOT NULL,
                    session_id TEXT NOT NULL DEFAULT '',
                    opencode_url TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'watching',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS delivery_commits (
                    track_id TEXT NOT NULL,
                    repo_name TEXT NOT NULL,
                    branch_name TEXT NOT NULL,
                    approved_diff_sha TEXT NOT NULL,
                    commit_sha TEXT NOT NULL,
                    tree_sha TEXT NOT NULL,
                    pushed INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (track_id, repo_name)
                );
                """
            )
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(gate_watches)").fetchall()}
            if "owner_instance_id" not in cols:
                conn.execute("ALTER TABLE gate_watches ADD COLUMN owner_instance_id TEXT NOT NULL DEFAULT ''")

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

    def find_workspace_dir(self, story_key: str) -> Path | None:
        with self._connect() as conn:
            row = conn.execute("SELECT workspace_dir FROM workspace_map WHERE story_key = ?", (story_key,)).fetchone()
            return Path(row["workspace_dir"]) if row and row["workspace_dir"] else None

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

    def acquire_repo_locks(self, repo_paths: list[Path], story_key: str, track_id: str, branch_name: str) -> list[str]:
        """Atomically acquire locks for all repos in deterministic order (`BEGIN IMMEDIATE`); returns newly locked paths."""
        now = datetime.now(timezone.utc).isoformat()
        ordered_paths = sorted({str(rp.resolve()) for rp in repo_paths})
        if not ordered_paths:
            return []
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("BEGIN IMMEDIATE")
            newly_locked: list[str] = []
            existing_owned: list[str] = []
            for norm in ordered_paths:
                row = conn.execute("SELECT * FROM local_repo_locks WHERE repo_path = ?", (norm,)).fetchone()
                if row:
                    if str(row["track_id"]) != track_id:
                        conn.execute("ROLLBACK")
                        raise BridgeError(
                            "LOCAL_REPO_LOCKED",
                            f"本地仓库目录 {norm} 当前正被本机另一条开发任务 ({row['story_key']}, 分支 {row['branch_name']}) 占用，"
                            "请先核实原任务，使用 spechub locks 查看。禁止直接修改数据库或强制切换分支。",
                            details={"locked_by_story": row["story_key"], "locked_by_track": row["track_id"]},
                        )
                    existing_owned.append(norm)
                else:
                    newly_locked.append(norm)

            for norm in newly_locked:
                conn.execute(
                    "INSERT INTO local_repo_locks(repo_path, story_key, track_id, branch_name, locked_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (norm, story_key, track_id, branch_name, now),
                )
            for norm in existing_owned:
                cur = conn.execute(
                    "UPDATE local_repo_locks SET branch_name = ?, locked_at = ? "
                    "WHERE repo_path = ? AND track_id = ?",
                    (branch_name, now, norm, track_id),
                )
                if cur.rowcount != 1:
                    conn.execute("ROLLBACK")
                    raise BridgeError("LOCAL_REPO_LOCKED", f"更新仓库锁 {norm} 失败：锁归属已变化。")
            conn.execute("COMMIT")
            return newly_locked
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def repo_locks(self, track_id: str | None = None) -> list[dict[str, str]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM local_repo_locks WHERE (? IS NULL OR track_id = ?) ORDER BY repo_path",
                (track_id, track_id),
            )
            return [dict(row) for row in rows]

    def release_snapshot(self, snapshot: list[dict[str, str]]) -> int:
        """Compare the whole owner set, including branch and lock time, under the write lock."""
        if not snapshot:
            return 0
        track_id = snapshot[0]["track_id"]
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute("SELECT * FROM local_repo_locks WHERE track_id = ? ORDER BY repo_path", (track_id,))
            if [dict(row) for row in rows] != snapshot:
                raise BridgeError("LOCK_CHANGED", "锁归属或时间已变化，请重新核实。")
            return conn.execute("DELETE FROM local_repo_locks WHERE track_id = ?", (track_id,)).rowcount

    def get_repo_lock(self, repo_path: Path) -> dict[str, str] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM local_repo_locks WHERE repo_path = ?", (str(repo_path.resolve()),)).fetchone()
            return dict(row) if row else None

    def release_specific_repo_locks(self, repo_paths: list[str], track_id: str) -> int:
        if not repo_paths:
            return 0
        removed = 0
        with self._connect() as conn:
            for norm in repo_paths:
                cur = conn.execute(
                    "DELETE FROM local_repo_locks WHERE repo_path = ? AND track_id = ?",
                    (norm, track_id),
                )
                removed += cur.rowcount
        return removed

    def release_track_locks(self, track_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM local_repo_locks WHERE track_id = ?", (track_id,))
            return cur.rowcount

    # ---------- Delivery commit checkpoints (for idempotent retry after local commit / failed push) ----------

    def record_delivery_commit(
        self,
        *,
        track_id: str,
        repo_name: str,
        branch_name: str,
        approved_diff_sha: str,
        commit_sha: str,
        tree_sha: str,
        pushed: bool,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO delivery_commits("
                "track_id, repo_name, branch_name, approved_diff_sha, commit_sha, tree_sha, pushed, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(track_id, repo_name) DO UPDATE SET "
                "branch_name=excluded.branch_name, approved_diff_sha=excluded.approved_diff_sha, "
                "commit_sha=excluded.commit_sha, tree_sha=excluded.tree_sha, "
                "pushed=excluded.pushed, updated_at=excluded.updated_at",
                (track_id, repo_name, branch_name, approved_diff_sha, commit_sha, tree_sha, 1 if pushed else 0, now),
            )

    def get_delivery_commit(self, track_id: str, repo_name: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM delivery_commits WHERE track_id = ? AND repo_name = ?",
                (track_id, repo_name),
            ).fetchone()
            return dict(row) if row else None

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
        owner_instance_id: str = "",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO gate_watches("
                "gate_id, track_id, story_key, gate_type, engine, session_id, session_title, opencode_url, owner_instance_id, status, last_error, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'watching', NULL, ?, ?) "
                "ON CONFLICT(gate_id) DO UPDATE SET "
                "session_id=excluded.session_id, session_title=excluded.session_title, "
                "opencode_url=excluded.opencode_url, owner_instance_id=excluded.owner_instance_id, "
                "status='watching', last_error=NULL, updated_at=excluded.updated_at",
                (gate_id, track_id, story_key, gate_type, engine, session_id, session_title, opencode_url, owner_instance_id, now, now),
            )

    def reserve_v1_wake(self, gate_id: str, track_id: str, session_id: str) -> bool:
        """At most one prompt per decided gate across local 1.x sessions, even on lost ACK."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            return conn.execute(
                "INSERT INTO gate_watches(gate_id, track_id, story_key, gate_type, engine, session_id,"
                " opencode_url, status, created_at, updated_at)"
                " VALUES (?, ?, '', '', 'opencode1', ?, '', 'sending', ?, ?) ON CONFLICT(gate_id) DO NOTHING",
                (gate_id, track_id, session_id, now, now),
            ).rowcount == 1

    def claim_gate_watch(self, gate_id: str, owner_instance_id: str, *, stale_after_s: int = 120) -> bool:
        """Atomically take ownership of a watch row (BEGIN IMMEDIATE + SQL CAS) only if unowned or stale."""
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status, owner_instance_id, updated_at FROM gate_watches WHERE gate_id = ?",
                (gate_id,),
            ).fetchone()
            if not row or str(row["status"]) != "watching":
                conn.execute("ROLLBACK")
                return False
            cur_owner = str(row["owner_instance_id"] or "")
            cur_updated = str(row["updated_at"] or "")
            if cur_owner and cur_owner != owner_instance_id:
                try:
                    ts = datetime.fromisoformat(cur_updated.replace("Z", "+00:00"))
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    if (now_dt - ts).total_seconds() <= stale_after_s:
                        conn.execute("ROLLBACK")
                        return False
                except ValueError:
                    conn.execute("ROLLBACK")
                    return False
            cur = conn.execute(
                "UPDATE gate_watches SET owner_instance_id = ?, updated_at = ? "
                "WHERE gate_id = ? AND status = 'watching' AND owner_instance_id = ? AND updated_at = ?",
                (owner_instance_id, now, gate_id, cur_owner, cur_updated),
            )
            conn.execute("COMMIT")
            return cur.rowcount == 1
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    def touch_gate_watch(self, gate_id: str, owner_instance_id: str) -> bool:
        """Atomically refresh heartbeat while still owned & watching; returns False if superseded or taken over."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            if owner_instance_id:
                cur = conn.execute(
                    "UPDATE gate_watches SET owner_instance_id = ?, updated_at = ? "
                    "WHERE gate_id = ? AND status = 'watching' AND (owner_instance_id = ? OR owner_instance_id = '')",
                    (owner_instance_id, now, gate_id, owner_instance_id),
                )
            else:
                cur = conn.execute(
                    "UPDATE gate_watches SET updated_at = ? WHERE gate_id = ? AND status = 'watching'",
                    (now, gate_id),
                )
            return cur.rowcount == 1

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

    def list_active_gate_watches(self, max_age_hours: int = 24, *, stale_after_s: int | None = None) -> list[dict[str, Any]]:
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
                    age_s = (now - ts).total_seconds()
                    if age_s > max_age_hours * 3600:
                        continue
                    cur_owner = str(d.get("owner_instance_id") or "")
                    if stale_after_s is not None and cur_owner and age_s <= stale_after_s:
                        # Still actively heartbeated by a live sibling Bridge process — do not steal.
                        continue
                except ValueError:
                    pass
                out.append(d)
        return out

    # ---------- Persistent Track <-> orchestrator session bindings ----------

    def bind_track_session(self, track_id: str, session_id: str, session_title: str = "") -> None:
        if not track_id or not session_id:
            return
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO track_sessions(track_id, session_id, session_title, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(track_id) DO UPDATE SET session_id=excluded.session_id, "
                "session_title=excluded.session_title, updated_at=excluded.updated_at",
                (track_id, session_id, (session_title or "").strip()[:160], now),
            )

    def get_track_session(self, track_id: str) -> dict[str, str] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM track_sessions WHERE track_id = ?", (track_id,)).fetchone()
            return dict(row) if row else None

    def list_bound_session_ids(self, *, exclude_track_id: str | None = None) -> set[str]:
        with self._connect() as conn:
            if exclude_track_id:
                rows = conn.execute(
                    "SELECT session_id FROM track_sessions WHERE track_id != ?", (exclude_track_id,)
                ).fetchall()
            else:
                rows = conn.execute("SELECT session_id FROM track_sessions").fetchall()
            return {str(r["session_id"]) for r in rows if r["session_id"]}

    # ---------- Persistent O3 receipt auto-backfill watches ----------

    def upsert_receipt_watch(
        self,
        *,
        execution_id: str,
        track_id: str,
        run_id: str,
        story_key: str,
        role: str,
        receipt_path: str,
        session_id: str = "",
        opencode_url: str = "",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO receipt_watches("
                "execution_id, track_id, run_id, story_key, role, receipt_path, session_id, opencode_url, status, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'watching', ?, ?) "
                "ON CONFLICT(execution_id) DO UPDATE SET "
                "session_id=excluded.session_id, opencode_url=excluded.opencode_url, "
                "status='watching', updated_at=excluded.updated_at",
                (execution_id, track_id, run_id, story_key, role, receipt_path, session_id, opencode_url, now, now),
            )

    def update_receipt_watch_status(self, execution_id: str, status: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE receipt_watches SET status = ?, updated_at = ? WHERE execution_id = ?",
                (status, now, execution_id),
            )

    def list_active_receipt_watches(self, max_age_hours: int = 24) -> list[dict[str, Any]]:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM receipt_watches WHERE status = 'watching' AND updated_at >= ? ORDER BY updated_at DESC",
                (cutoff,),
            ).fetchall()
            return [dict(r) for r in rows]
