"""HTTP client talking from Local Bridge to SpecHub Team Server (`/api/v1`)."""

from __future__ import annotations

from ipaddress import ip_address
from typing import Any
import httpx

from spechub_bridge.config import LocalBridgeConfig
from spechub_bridge.local_store import BridgeError, LocalBridgeStore


class ServerApiClient:
    def __init__(self, cfg: LocalBridgeConfig, store: LocalBridgeStore) -> None:
        self.cfg = cfg
        self.store = store

    @property
    def base_url(self) -> str:
        return self.cfg.server_url.rstrip("/")

    def _client(self, timeout: float) -> httpx.Client:
        # Local Bridge traffic must stay on the machine even with a global proxy.
        host = httpx.URL(self.base_url).host
        try:
            local = ip_address(host).is_loopback
        except ValueError:
            local = host.rstrip(".").lower() == "localhost"
        return httpx.Client(timeout=timeout, trust_env=not local)

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.cfg.personal_key.strip():
            h["Authorization"] = f"Bearer {self.cfg.personal_key.strip()}"
        return h

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: float = 25.0,
        is_write: bool = False,
        flush_outbox: bool = True,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        try:
            with self._client(timeout) as client:
                resp = client.request(method, url, headers=self._headers(), json=json_body, params=params)
        except httpx.HTTPError as exc:
            hint = "写操作结果未知，严禁盲目自动重试，请先调用 task_inspect 核对服务端真实状态！" if is_write else "请检查服务端是否已启动。"
            raise BridgeError(
                "OFFLINE_OR_TIMEOUT",
                f"连接 SpecHub 服务端 ({url}) 失败 ({type(exc).__name__})。{hint}",
                retryable=not is_write,
            ) from None

        try:
            body = resp.json()
        except ValueError:
            raise BridgeError("SERVER_ERROR", f"服务端返回非 JSON 响应: HTTP {resp.status_code} {resp.text[:200]}") from None

        if not isinstance(body, dict) or not body.get("ok"):
            code = str((body or {}).get("code") or f"HTTP_{resp.status_code}")
            msg = str((body or {}).get("message") or resp.text[:250])
            details = (body or {}).get("details") or {}
            raise BridgeError(code, msg, details=details, retryable=(resp.status_code == 409))

        # Best-effort drain offline artifact outbox whenever server is reachable
        if flush_outbox:
            self.flush_outbox_best_effort()
        return body["data"]

    def flush_outbox_best_effort(self) -> int:
        flushed = 0
        try:
            # A local outbox failure cannot invalidate an acknowledged server write.
            pending = self.store.drain_outbox()
            if not pending:
                return 0
            with self._client(10.0) as client:
                for item_id, story_id, payload in pending:
                    r = client.post(
                        f"{self.base_url}/api/v1/stories/{story_id}/artifacts",
                        headers=self._headers(),
                        json=payload,
                    )
                    if r.status_code < 400 and r.json().get("ok"):
                        self.store.delete_outbox_item(item_id)
                        flushed += 1
                    elif r.status_code in (400, 409) and str(r.json().get("code", "")).startswith("RECEIPT_"):
                        # Retain rejected evidence for inspection, but a completed
                        # Run can never accept its stale receipt on a later flush.
                        continue
                    else:
                        break
        except Exception:  # noqa: BLE001
            pass
        return flushed

    def record_audit_best_effort(
        self,
        *,
        track_id: str | None,
        run_id: str | None,
        tool_name: str,
        role: str,
        status: str,
        error_code: str | None,
        duration_ms: int,
        summary: dict[str, Any] | None = None,
    ) -> None:
        try:
            with self._client(3.0) as client:
                client.post(
                    f"{self.base_url}/api/v1/audit/tool-calls",
                    headers=self._headers(),
                    json={
                        "items": [
                            {
                                "track_id": track_id,
                                "run_id": run_id,
                                "tool_name": tool_name,
                                "role": role,
                                "status": status,
                                "error_code": error_code,
                                "duration_ms": duration_ms,
                                "summary": summary or {},
                            }
                        ]
                    },
                )
        except Exception:  # noqa: BLE001
            # Audit failure MUST NEVER disrupt actual tool execution
            pass
