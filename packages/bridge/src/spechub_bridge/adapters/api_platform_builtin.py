"""Built-in ApiPlatformAdapter plugins: `apifox` (primary for user testing) and `yapi` (intranet ready).

Contract generation is 100% Swagger-free: models extract neutral JSON directly from source code.
"""

from __future__ import annotations

import json
import re
from typing import Any
import httpx

from spechub_bridge.adapters.base import ApiPlatformAdapter
from spechub_bridge.local_store import BridgeError

_INTERNAL_IP_RE = re.compile(r"\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}\b")
_JAVA_CLASS_RE = re.compile(r"\bcom\.[a-z0-9_]+\.[a-z0-9_.]+\.(?:service|mapper|dao|entity|impl)\b", re.I)


def compute_api_preview_hash(target_group: str, publish_mode: str, apis: list[dict[str, Any]]) -> str:
    from spechub_content.delivery import preview_hash
    return preview_hash(target_group, publish_mode, apis)


def validate_contract_redlines(apis: list[dict[str, Any]]) -> None:
    """Enforce company contract redlines: never leak internal IPs or internal Java implementation classes."""
    if not apis:
        raise BridgeError("EMPTY_API_LIST", "apis 列表不能为空。")
    for api in apis:
        for required_k in ("method", "path", "name"):
            if not str(api.get(required_k) or "").strip():
                raise BridgeError("INVALID_CONTRACT_SCHEMA", f"接口契约缺少必填字段: {required_k}")
        raw = json.dumps(api, ensure_ascii=False)
        if m_ip := _INTERNAL_IP_RE.search(raw):
            raise BridgeError(
                "CONTRACT_REDLINE_VIOLATION",
                f"接口契约 {api.get('path')} 中禁止包含内网 IP 地址 ({m_ip.group(0)})，请清理后重试。",
            )
        if m_cls := _JAVA_CLASS_RE.search(raw):
            raise BridgeError(
                "CONTRACT_REDLINE_VIOLATION",
                f"接口契约 {api.get('path')} 中禁止暴露后端内部实现包类名 ({m_cls.group(0)})。",
            )


def diff_neutral_contracts(
    existing_by_key: dict[tuple[str, str], dict[str, Any]],
    incoming_apis: list[dict[str, Any]],
    target_group: str,
    publish_mode: str,
) -> dict[str, Any]:
    validate_contract_redlines(incoming_apis)
    preview_hash = compute_api_preview_hash(target_group, publish_mode, incoming_apis)

    added = 0
    modified = 0
    deprecated = 0
    unchanged = 0
    diffs: list[dict[str, Any]] = []

    for api in incoming_apis:
        method = str(api["method"]).upper()
        path = str(api["path"]).strip()
        key = (method, path)
        if api.get("status") == "deprecated":
            deprecated += 1
            diffs.append({"method": method, "path": path, "change_type": "deprecated", "field_changes": ["标记接口废弃"]})
            continue
        old = existing_by_key.get(key)
        if old is None:
            added += 1
            diffs.append({"method": method, "path": path, "change_type": "added", "field_changes": [f"新增接口: {api['name']}"]})
        else:
            changes = _compare_fields(old, api)
            if changes:
                modified += 1
                diffs.append({"method": method, "path": path, "change_type": "modified", "field_changes": changes})
            else:
                unchanged += 1

    return {
        "preview_hash": preview_hash,
        "summary": {"added": added, "modified": modified, "deprecated": deprecated, "unchanged": unchanged},
        "diffs": diffs,
    }


def _compare_fields(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    changes: list[str] = []
    for sec in ("query", "body_fields", "response_fields"):
        old_map = {f.get("name"): f for f in (old.get(sec) or []) if isinstance(f, dict) and f.get("name")}
        new_map = {f.get("name"): f for f in (new.get(sec) or []) if isinstance(f, dict) and f.get("name")}
        for k, nf in new_map.items():
            if k not in old_map:
                changes.append(f"{sec} 新增字段 {k} ({nf.get('type', 'string')}): {nf.get('desc', '')}")
            elif old_map[k].get("type") != nf.get("type") or bool(old_map[k].get("required")) != bool(nf.get("required")):
                changes.append(f"{sec} 修改字段 {k} 类型或必填约束")
        for k in old_map:
            if k not in new_map:
                changes.append(f"{sec} 移除字段 {k}")
    return changes


def neutral_to_openapi3(apis: list[dict[str, Any]], target_group: str, publish_mode: str) -> dict[str, Any]:
    """In-memory conversion from SpecHub neutral contract JSON to OpenAPI 3.0 payload for Apifox import."""
    paths: dict[str, Any] = {}
    for api in apis:
        method = str(api["method"]).lower()
        path = str(api["path"])
        is_deprecated = api.get("status") == "deprecated"
        status_tag = "开发中(Draft)" if publish_mode == "draft_mock" else "已校准(Published)"

        params = []
        for q in api.get("query") or []:
            params.append(
                {
                    "name": q["name"],
                    "in": "query",
                    "required": bool(q.get("required", False)),
                    "description": q.get("desc", ""),
                    "schema": {"type": q.get("type", "string"), **({"enum": q["enum"]} if q.get("enum") else {})},
                }
            )
        for h in api.get("headers") or []:
            params.append(
                {
                    "name": h["name"],
                    "in": "header",
                    "required": bool(h.get("required", False)),
                    "description": h.get("desc", ""),
                    "schema": {"type": "string"},
                }
            )

        op: dict[str, Any] = {
            "summary": api["name"],
            "description": "\n\n".join(filter(None, [api.get("description", "")] + [
                label + "　" + api[field] for field, label in (
                    ("validation", "参数校验"), ("errors", "异常与错误码"),
                    ("request_example", "请求示例"), ("response_example", "响应示例"))
                if isinstance(api.get(field), str) and api[field]])),
            "tags": [target_group, status_tag],
            "deprecated": is_deprecated,
            "parameters": params,
            "responses": {
                "200": {
                    "description": "OK",
                    "content": {
                        "application/json": {
                            "schema": _fields_to_json_schema(api.get("response_fields") or [])
                        }
                    },
                }
            },
        }
        if api.get("body_fields"):
            op["requestBody"] = {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": _fields_to_json_schema(api["body_fields"])
                    }
                },
            }
        paths.setdefault(path, {})[method] = op

    return {
        "openapi": "3.0.3",
        "info": {"title": f"SpecHub Sync - {target_group}", "version": "1.0.0"},
        "paths": paths,
    }


def _fields_to_json_schema(fields: list[dict[str, Any]]) -> dict[str, Any]:
    props: dict[str, Any] = {}
    req: list[str] = []
    for f in fields:
        name = str(f.get("name") or "")
        if not name:
            continue
        prop: dict[str, Any] = {"type": f.get("type", "string"), "description": f.get("desc", "")}
        if "example" in f:
            prop["example"] = f["example"]
        if f.get("enum"):
            prop["enum"] = f["enum"]
        props[name] = prop
        if f.get("required"):
            req.append(name)
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if req:
        schema["required"] = req
    return schema


# ==================== 1. APIFOX ADAPTER ====================


class ApifoxAdapter(ApiPlatformAdapter):
    name = "apifox"

    def _headers_and_base(self) -> tuple[str, str, dict[str, str]]:
        token = str(self.options.get("access_token") or "").strip()
        project_id = str(self.options.get("project_id") or "").strip()
        base_url = str(self.options.get("base_url") or "https://api.apifox.com").rstrip("/")
        api_version = str(self.options.get("api_version") or "2024-03-28")
        if not token or not project_id:
            raise BridgeError(
                "APIFOX_CONFIG_MISSING",
                "未配置 Apifox 凭证：请在 ~/.spechub/config.json 的 api_platform.options 中填写 project_id 与 access_token。",
            )
        headers = {
            "Authorization": f"Bearer {token}",
            "X-Apifox-Api-Version": api_version,
            "Content-Type": "application/json",
        }
        return base_url, project_id, headers

    def _export_oas(self) -> dict[str, Any]:
        base_url, project_id, headers = self._headers_and_base()
        url = f"{base_url}/v1/projects/{project_id}/export-openapi?locale=zh-CN"
        with httpx.Client(timeout=25.0) as client:
            resp = client.post(url, headers=headers, json={"scope": {"type": "ALL"}, "oasVersion": "3.0"})
            if resp.status_code >= 400:
                raise BridgeError("ADAPTER_ERROR", f"Apifox 导出契约失败: HTTP {resp.status_code} {resp.text[:200]}")
            payload = resp.json()
            if isinstance(payload, dict) and "paths" not in payload and "data" in payload:
                inner = payload["data"]
                if isinstance(inner, str):
                    return json.loads(inner)
                if isinstance(inner, dict):
                    return inner
            return payload if isinstance(payload, dict) else {}

    def _oas_to_neutral_map(self, oas: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
        result: dict[tuple[str, str], dict[str, Any]] = {}
        for path, methods in (oas.get("paths") or {}).items():
            if not isinstance(methods, dict):
                continue
            for method, op in methods.items():
                if method.upper() not in ("GET", "POST", "PUT", "DELETE", "PATCH") or not isinstance(op, dict):
                    continue
                tags = op.get("tags") or []
                body_schema = (
                    (((op.get("requestBody") or {}).get("content") or {}).get("application/json") or {}).get("schema")
                    or {}
                )
                res_schema = (
                    (((((op.get("responses") or {}).get("200") or {}).get("content") or {}).get("application/json")) or {}).get("schema")
                    or {}
                )
                result[(method.upper(), path)] = {
                    "api_id": f"{method.upper()}:{path}",
                    "name": op.get("summary") or path,
                    "method": method.upper(),
                    "path": path,
                    "group": tags[0] if tags else "",
                    "description": op.get("description") or "",
                    "status": "deprecated" if op.get("deprecated") else "published",
                    "query": [
                        {
                            "name": p.get("name"),
                            "required": bool(p.get("required")),
                            "type": (p.get("schema") or {}).get("type", "string"),
                            "desc": p.get("description", ""),
                        }
                        for p in (op.get("parameters") or [])
                        if isinstance(p, dict) and p.get("in") == "query"
                    ],
                    "body_fields": _schema_to_fields(body_schema),
                    "response_fields": _schema_to_fields(res_schema),
                }
        return result

    def api_list(self, keyword: str = "", group: str = "") -> dict[str, Any]:
        oas = self._export_oas()
        items = []
        for (_, _), item in self._oas_to_neutral_map(oas).items():
            if group and item.get("group") != group:
                continue
            if keyword and keyword.lower() not in (item["name"] + " " + item["path"]).lower():
                continue
            items.append(
                {
                    "api_id": item["api_id"],
                    "method": item["method"],
                    "path": item["path"],
                    "name": item["name"],
                    "group": item["group"],
                    "status": item["status"],
                }
            )
        return {"adapter": "apifox", "items": items}

    def api_get(self, api_id: str = "", method: str = "", path: str = "") -> dict[str, Any]:
        if api_id and ":" in api_id and not (method and path):
            method, path = api_id.split(":", 1)
        oas = self._export_oas()
        found = self._oas_to_neutral_map(oas).get((method.upper(), path))
        if not found:
            raise BridgeError("API_NOT_FOUND", f"Apifox 上未找到接口: {method.upper()} {path}")
        return found

    def api_diff(self, apis: list[dict[str, Any]], target_group: str, publish_mode: str) -> dict[str, Any]:
        # Support offline local dry-run preview when access_token is not yet configured
        if not self.options.get("access_token") or not self.options.get("project_id"):
            return diff_neutral_contracts({}, apis, target_group, publish_mode)
        oas = self._export_oas()
        existing = self._oas_to_neutral_map(oas)
        return diff_neutral_contracts(existing, apis, target_group, publish_mode)

    def api_publish(
        self,
        apis: list[dict[str, Any]],
        target_group: str,
        publish_mode: str,
        preview_hash: str,
    ) -> dict[str, Any]:
        validate_contract_redlines(apis)
        actual_hash = compute_api_preview_hash(target_group, publish_mode, apis)
        if actual_hash != preview_hash:
            raise BridgeError("SNAPSHOT_MISMATCH", "待发布接口内容与 api_diff 预检 preview_hash 不一致！")

        base_url, project_id, headers = self._headers_and_base()
        oas_payload = neutral_to_openapi3(apis, target_group, publish_mode)
        url = f"{base_url}/v1/projects/{project_id}/import-openapi?locale=zh-CN"
        import_body = {
            "input": json.dumps(oas_payload, ensure_ascii=False),
            "options": {
                "endpointOverwriteBehavior": "OVERWRITE_EXISTING",
                "schemaOverwriteBehavior": "OVERWRITE_EXISTING",
            },
        }
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(url, headers=headers, json=import_body)
            if resp.status_code >= 400:
                raise BridgeError("ADAPTER_ERROR", f"Apifox 导入发布接口失败: HTTP {resp.status_code} {resp.text[:250]}")
            data = resp.json()
        return {
            "adapter": "apifox",
            "published_count": len(apis),
            "publish_mode": publish_mode,
            "raw_counters": (data.get("data") or {}).get("counters", {}),
        }


# ==================== 2. YAPI ADAPTER ====================


class YApiAdapter(ApiPlatformAdapter):
    name = "yapi"

    def _cfg(self) -> tuple[str, str, int]:
        base_url = str(self.options.get("base_url") or "").rstrip("/")
        token = str(self.options.get("token") or "").strip()
        project_id = int(self.options.get("project_id") or 0)
        if not base_url or not token:
            raise BridgeError("YAPI_CONFIG_MISSING", "未配置 YApi base_url 或项目 token。")
        return base_url, token, project_id

    def api_list(self, keyword: str = "", group: str = "") -> dict[str, Any]:
        base_url, token, project_id = self._cfg()
        with httpx.Client(timeout=20.0) as client:
            resp = client.get(
                f"{base_url}/api/interface/list",
                params={"token": token, "project_id": project_id, "page": 1, "limit": 500},
            )
            body = resp.json()
        if body.get("errcode") != 0:
            raise BridgeError("ADAPTER_ERROR", f"YApi 查询失败: {body.get('errmsg')}")
        raw_list = (body.get("data") or {}).get("list") or []
        items = []
        for it in raw_list:
            title = str(it.get("title") or "")
            path = str(it.get("path") or "")
            if keyword and keyword.lower() not in (title + " " + path).lower():
                continue
            items.append(
                {
                    "api_id": str(it.get("_id")),
                    "method": str(it.get("method") or "").upper(),
                    "path": path,
                    "name": title,
                    "status": it.get("status", "undone"),
                }
            )
        return {"adapter": "yapi", "items": items}

    def api_get(self, api_id: str = "", method: str = "", path: str = "") -> dict[str, Any]:
        base_url, token, _ = self._cfg()
        target_id = api_id
        if not target_id and method and path:
            for it in self.api_list(keyword=path)["items"]:
                if it["method"] == method.upper() and it["path"] == path:
                    target_id = it["api_id"]
                    break
        if not target_id:
            raise BridgeError("API_NOT_FOUND", f"YApi 未找到接口: {api_id or f'{method} {path}'}")

        with httpx.Client(timeout=20.0) as client:
            resp = client.get(f"{base_url}/api/interface/get", params={"id": target_id, "token": token})
            body = resp.json()
        if body.get("errcode") != 0 or not body.get("data"):
            raise BridgeError("API_NOT_FOUND", f"YApi 获取详情失败: {body.get('errmsg')}")
        d = body["data"]
        req_schema = json.loads(d["req_body_other"]) if d.get("req_body_other") else {}
        res_schema = json.loads(d["res_body"]) if d.get("res_body") else {}
        return {
            "api_id": str(d.get("_id")),
            "name": d.get("title", ""),
            "method": str(d.get("method", "")).upper(),
            "path": d.get("path", ""),
            "description": d.get("markdown") or d.get("desc") or "",
            "status": d.get("status", "undone"),
            "query": [
                {"name": q.get("name"), "required": q.get("required") == "1", "type": "string", "desc": q.get("desc", "")}
                for q in (d.get("req_query") or [])
            ],
            "body_fields": _schema_to_fields(req_schema),
            "response_fields": _schema_to_fields(res_schema),
        }

    def api_diff(self, apis: list[dict[str, Any]], target_group: str, publish_mode: str) -> dict[str, Any]:
        if not self.options.get("base_url") or not self.options.get("token"):
            return diff_neutral_contracts({}, apis, target_group, publish_mode)
        existing: dict[tuple[str, str], dict[str, Any]] = {}
        for summary in self.api_list()["items"]:
            key = (summary["method"], summary["path"])
            if any((str(a["method"]).upper(), str(a["path"]).strip()) == key for a in apis):
                existing[key] = self.api_get(api_id=summary["api_id"])
        return diff_neutral_contracts(existing, apis, target_group, publish_mode)

    def api_publish(
        self,
        apis: list[dict[str, Any]],
        target_group: str,
        publish_mode: str,
        preview_hash: str,
    ) -> dict[str, Any]:
        validate_contract_redlines(apis)
        if compute_api_preview_hash(target_group, publish_mode, apis) != preview_hash:
            raise BridgeError("SNAPSHOT_MISMATCH", "待发布接口内容与 preview_hash 不一致！")
        base_url, token, _ = self._cfg()
        oas_payload = neutral_to_openapi3(apis, target_group, publish_mode)
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"{base_url}/api/open/import_data",
                data={
                    "type": "swagger",
                    "token": token,
                    "merge": "good",
                    "json": json.dumps(oas_payload, ensure_ascii=False),
                },
            )
            body = resp.json()
        if body.get("errcode") != 0:
            raise BridgeError("ADAPTER_ERROR", f"YApi 导入发布失败: {body.get('errmsg')}")
        return {"adapter": "yapi", "published_count": len(apis), "publish_mode": publish_mode}


def _schema_to_fields(schema: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(schema, dict):
        return []
    req_set = set(schema.get("required") or [])
    out = []
    for k, prop in (schema.get("properties") or {}).items():
        if isinstance(prop, dict):
            out.append(
                {
                    "name": k,
                    "type": prop.get("type", "string"),
                    "required": k in req_set,
                    "desc": prop.get("description", ""),
                }
            )
    return out
