"""Built-in UsageCollectorAdapter plugins for OpenCode 1.x/2.x (SQLite) and Codex (`sessions/*.jsonl`).

Fault-tolerant by design: any missing table/field gracefully returns `usage_source='unavailable'` without blocking.
"""

from __future__ import annotations

import json
import os
from contextlib import closing
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from spechub_bridge.adapters.base import UsageCollectorAdapter


def _unavailable() -> dict[str, Any]:
    return {
        "model_name": None,
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "total_tokens": 0,
        "usage_source": "unavailable",
        "usage_detail": None,
    }


class OpenCode2UsageCollector(UsageCollectorAdapter):
    name = "opencode2"

    def _locate_db(self) -> Path | None:
        if custom := self.options.get("db_path"):
            p = Path(str(custom)).expanduser()
            return p if p.exists() else None
        candidates = [
            Path.home() / ".local" / "share" / "opencode" / "opencode.db",
            Path.home() / "Library" / "Application Support" / "opencode" / "opencode.db",
        ]
        for c in candidates:
            if c.exists():
                return c
        try:
            proc = subprocess.run(
                ["opencode", "debug", "paths", "db"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                tokens = proc.stdout.strip().split()
                p = Path(tokens[-1]).expanduser()
                if p.exists():
                    return p
        except (OSError, subprocess.SubprocessError):
            pass
        return None

    def collect(
        self,
        engine_session_id: str | None,
        *,
        role: str | None = None,
        exclude_session_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        db_path = self._locate_db()
        if not db_path:
            return _unavailable()

        try:
            uri = f"file:{db_path}?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=2.0) as conn:
                conn.row_factory = sqlite3.Row
                tables = {
                    r["name"]
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                }

                # Priority 1: OpenCode 2.x native `session_v2` aggregated token & duration table
                if "session_v2" in tables:
                    row = None
                    if engine_session_id:
                        row = conn.execute(
                            "SELECT id, agent, model, cost, tokens_input, tokens_output, tokens_reasoning, "
                            "tokens_cache_read, tokens_cache_write, time_created, time_updated "
                            "FROM session_v2 WHERE id = ?",
                            (engine_session_id,),
                        ).fetchone()
                    elif role:
                        agent_id = "spechub" if role == "orchestrator" else f"spechub-{role}"
                        excl = sorted(s for s in (exclude_session_ids or set()) if s)
                        if excl:
                            placeholders = ",".join("?" for _ in excl)
                            row = conn.execute(
                                f"SELECT id, agent, model, cost, tokens_input, tokens_output, tokens_reasoning, "
                                f"tokens_cache_read, tokens_cache_write, time_created, time_updated "
                                f"FROM session_v2 WHERE agent = ? AND id NOT IN ({placeholders}) "
                                f"ORDER BY time_updated DESC LIMIT 1",
                                (agent_id, *excl),
                            ).fetchone()
                        else:
                            row = conn.execute(
                                "SELECT id, agent, model, cost, tokens_input, tokens_output, tokens_reasoning, "
                                "tokens_cache_read, tokens_cache_write, time_created, time_updated "
                                "FROM session_v2 WHERE agent = ? ORDER BY time_updated DESC LIMIT 1",
                                (agent_id,),
                            ).fetchone()

                    if row is not None:
                        model_name = _parse_oc2_model(row["model"])
                        inp = int(row["tokens_input"] or 0)
                        out = int(row["tokens_output"] or 0)
                        reasoning = int(row["tokens_reasoning"] or 0)
                        cache_r = int(row["tokens_cache_read"] or 0)
                        cache_w = int(row["tokens_cache_write"] or 0)
                        cached = cache_r + cache_w
                        total = inp + out + reasoning + cached
                        t_created = int(row["time_created"] or 0)
                        t_updated = int(row["time_updated"] or 0)
                        dur_ms = (t_updated - t_created) if (t_created and t_updated >= t_created) else None
                        if model_name or total > 0:
                            return {
                                "model_name": model_name,
                                "input_tokens": inp,
                                "output_tokens": out + reasoning,
                                "cached_tokens": cached,
                                "total_tokens": total,
                                "usage_source": "oc2_session_v2",
                                "usage_detail": {
                                    "session_id": row["id"],
                                    "agent": row["agent"],
                                    "reasoning_tokens": reasoning,
                                    "cache_read": cache_r,
                                    "cache_write": cache_w,
                                    "cost": float(row["cost"] or 0.0),
                                    "session_duration_ms": dur_ms,
                                },
                                "_resolved_session_id": row["id"],
                                "_resolved_duration_ms": dur_ms,
                            }

                if not engine_session_id:
                    return _unavailable()

                # Fallback: legacy / test `session_message` or `message` table
                msg_table = "session_message" if "session_message" in tables else ("message" if "message" in tables else None)
                if not msg_table:
                    return _unavailable()

                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({msg_table})").fetchall()}
                sid_col = "session_id" if "session_id" in cols else ("sessionID" if "sessionID" in cols else None)
                data_col = "data" if "data" in cols else ("content" if "content" in cols else None)
                if not sid_col or not data_col:
                    return _unavailable()

                rows = conn.execute(
                    f"SELECT {data_col} AS payload FROM {msg_table} WHERE {sid_col} = ?",
                    (engine_session_id,),
                ).fetchall()

                input_tok = 0
                output_tok = 0
                cached_tok = 0
                models: list[str] = []

                for r in rows:
                    raw = r["payload"]
                    if not raw:
                        continue
                    obj = json.loads(raw) if isinstance(raw, str) else {}
                    if not isinstance(obj, dict):
                        continue
                    m_val = obj.get("modelID") or obj.get("model") or (obj.get("info") or {}).get("modelID")
                    m_id = _parse_oc2_model(m_val)
                    if m_id:
                        models.append(m_id)
                    tokens = obj.get("tokens") or obj.get("usage") or {}
                    if isinstance(tokens, dict):
                        input_tok += int(tokens.get("input", tokens.get("input_tokens", 0)) or 0)
                        output_tok += int(tokens.get("output", tokens.get("output_tokens", 0)) or 0)
                        cache_obj = tokens.get("cache")
                        if isinstance(cache_obj, dict):
                            cached_tok += int(cache_obj.get("read", 0) or 0)
                        else:
                            cached_tok += int(tokens.get("cache_read_input_tokens", tokens.get("cached_tokens", 0)) or 0)

                if not models and input_tok == 0 and output_tok == 0:
                    return _unavailable()

                return {
                    "model_name": models[-1] if models else None,
                    "input_tokens": input_tok,
                    "output_tokens": output_tok,
                    "cached_tokens": cached_tok,
                    "total_tokens": input_tok + output_tok + cached_tok,
                    "usage_source": "oc2_db",
                    "usage_detail": {"distinct_models": list(dict.fromkeys(models))},
                }
        except Exception:  # noqa: BLE001
            return _unavailable()


def _parse_oc2_model(raw: Any) -> str | None:
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        if s.startswith("{"):
            try:
                raw = json.loads(s)
            except ValueError:
                return s
        else:
            return s
    if isinstance(raw, dict):
        mid = str(raw.get("id") or raw.get("modelID") or "").strip()
        pid = str(raw.get("providerID") or "").strip()
        if pid and mid:
            return f"{pid}/{mid}"
        return mid or None
    return None


class OpenCode1UsageCollector(UsageCollectorAdapter):
    """1.x uses session, including when a migrated database also contains session_v2."""

    name = "opencode1"

    def _connect(self) -> sqlite3.Connection:
        data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share")
        db = self.options.get("db_path") or os.getenv("OPENCODE_DB") or data / "opencode/opencode.db"
        uri = Path(db).expanduser().resolve().as_uri() + "?mode=ro"
        return sqlite3.connect(uri, uri=True, timeout=2)

    def is_root_orchestrator(self, sid: str) -> bool:
        try:
            with closing(self._connect()) as conn:
                return bool(conn.execute(
                    "SELECT 1 FROM session WHERE id=? AND agent='spechub' AND parent_id IS NULL", (sid,)
                ).fetchone())
        except (sqlite3.Error, ValueError, OSError):
            return False

    def verified_parent(self, child: str, role: str) -> str | None:
        """Never infer a parent from the most recently active session."""
        try:
            with closing(self._connect()) as conn:
                row = conn.execute(
                    "SELECT p.id FROM session c JOIN session p ON p.id=c.parent_id "
                    "WHERE c.id=? AND c.agent=? AND p.agent='spechub' AND p.parent_id IS NULL",
                    (child, f"spechub-{role}")).fetchone()
                return row[0] if row else None
        except (sqlite3.Error, ValueError, OSError):
            return None

    def session_agent(self, sid: str) -> str | None:
        try:
            with closing(self._connect()) as conn:
                row = conn.execute("SELECT agent FROM session WHERE id=?", (sid,)).fetchone()
                return row[0] if row else None
        except (sqlite3.Error, ValueError, OSError):
            return None

    def collect(self, engine_session_id: str | None, *, role: str | None = None) -> dict[str, Any]:
        try:
            with closing(self._connect()) as conn:
                conn.row_factory = sqlite3.Row
                columns = {r["name"] for r in conn.execute("PRAGMA table_info(session)")}
                agent = "spechub" if role == "orchestrator" else f"spechub-{role}"
                row = None
                if columns and engine_session_id:
                    row = conn.execute("SELECT * FROM session WHERE id=?", (engine_session_id,)).fetchone()
                elif role and {"agent", "time_updated"} <= columns:
                    row = conn.execute(
                        "SELECT * FROM session WHERE agent=? ORDER BY time_updated DESC LIMIT 1", (agent,)
                    ).fetchone()
                info = dict(row or {})
                if role and info.get("agent") and info["agent"] != agent:
                    return _unavailable()
                sid = info.get("id") or engine_session_id
                if not sid:
                    return _unavailable()
                model = _parse_oc2_model(info.get("model"))
                inp, out, reasoning, read, write = (
                    int(info.get("tokens_" + k) or 0) for k in ("input", "output", "reasoning", "cache_read", "cache_write")
                )
                source = "session"
                if not (inp or out or reasoning or read or write):
                    source = "message"
                    for row in conn.execute("SELECT data FROM message WHERE session_id=?", (sid,)):
                        msg = json.loads(row[0])
                        if msg.get("role") not in (None, "assistant"):
                            continue
                        tokens = msg.get("tokens") or {}
                        cache = tokens.get("cache") or {}
                        inp += int(tokens.get("input") or 0)
                        out += int(tokens.get("output") or 0)
                        reasoning += int(tokens.get("reasoning") or 0)
                        read += int(cache.get("read") or 0)
                        write += int(cache.get("write") or 0)
                        model = model or _parse_oc2_model(msg) or _parse_oc2_model(msg.get("model"))
                total = inp + out + reasoning + read + write
                if not total:
                    return _unavailable()
                return {
                    "model_name": model, "input_tokens": inp, "output_tokens": out + reasoning,
                    "cached_tokens": read + write, "total_tokens": total, "usage_source": "oc1_session",
                    "usage_detail": {"session_id": sid, "agent": info.get("agent"), "table": source,
                                     "cost": info.get("cost"), "reasoning_tokens": reasoning,
                                     "cache_read": read, "cache_write": write},
                    "_resolved_session_id": sid,
                }
        except (sqlite3.Error, ValueError, OSError, AttributeError, TypeError, OverflowError):
            return _unavailable()


class CodexUsageCollector(UsageCollectorAdapter):
    name = "codex"

    def collect(self, engine_session_id: str | None) -> dict[str, Any]:
        if not engine_session_id:
            return _unavailable()
        sessions_dir = Path(str(self.options.get("sessions_dir") or (Path.home() / ".codex" / "sessions"))).expanduser()
        if not sessions_dir.exists():
            return _unavailable()

        try:
            matches = list(sessions_dir.rglob(f"*{engine_session_id}*.jsonl"))
            if not matches:
                return _unavailable()
            target = sorted(matches, key=lambda p: p.stat().st_mtime, reverse=True)[0]
            input_tok = 0
            output_tok = 0
            cached_tok = 0
            model_name: str | None = None

            for line in target.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                obj = json.loads(line)
                if not isinstance(obj, dict):
                    continue
                if isinstance(obj.get("model"), str):
                    model_name = obj["model"]
                usage = obj.get("usage") or (obj.get("payload") or {}).get("info", {}).get("total_token_usage")
                if isinstance(usage, dict):
                    input_tok = max(input_tok, int(usage.get("input_tokens", 0) or 0))
                    output_tok = max(output_tok, int(usage.get("output_tokens", 0) or 0))
                    cached_tok = max(cached_tok, int(usage.get("cached_input_tokens", 0) or 0))

            return {
                "model_name": model_name,
                "input_tokens": input_tok,
                "output_tokens": output_tok,
                "cached_tokens": cached_tok,
                "total_tokens": input_tok + output_tok,
                "usage_source": "codex_jsonl",
                "usage_detail": {"log_file": target.name},
            }
        except Exception:  # noqa: BLE001
            return _unavailable()
