"""Built-in RequirementSourceAdapter plugins: `inline`, `file`, and optimized `zentao` (all 6 enhancements)."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
from html.parser import HTMLParser
from http.client import HTTPException
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from spechub_bridge.adapters.base import RequirementSourceAdapter
from spechub_bridge.adapters.doc_extractor import (
    extract_docx_to_markdown,
    extract_xlsx_to_markdown,
    maybe_extract_sidecar_markdown,
)
from spechub_bridge.config import config_file_path, default_spechub_home
from spechub_bridge.local_store import BridgeError

# Process-level runtime token cache for Zentao (Enhancement #6)
_ZENTAO_TOKEN_CACHE: dict[str, str] = {}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ==================== 1. INLINE ADAPTER ====================


class InlineRequirementAdapter(RequirementSourceAdapter):
    name = "inline"

    def fetch(self, *, source_ref: str | None, inline_content: str | None, target_dir: Path) -> dict[str, Any]:
        text = (inline_content or "").strip()
        if not text:
            raise BridgeError("EMPTY_REQUIREMENT", "inline 需求源必须提供非空的 inline_content。")
        target_dir.mkdir(parents=True, exist_ok=True)
        out = target_dir / "raw-source.md"
        out.write_text(text + "\n", encoding="utf-8")
        first_line = text.splitlines()[0].lstrip("# ").strip()[:60]
        return {
            "source_type": "inline",
            "source_ref": source_ref or "inline",
            "title": first_line or "对话输入需求",
            "raw_doc_path": str(out),
            "attachments": [],
            "sha256": _sha256_bytes(out.read_bytes()),
        }


# ==================== 2. LOCAL FILE ADAPTER (.md / .docx / .xlsx / .txt) ====================


class FileRequirementAdapter(RequirementSourceAdapter):
    name = "file"

    def fetch(self, *, source_ref: str | None, inline_content: str | None, target_dir: Path) -> dict[str, Any]:
        if not source_ref:
            raise BridgeError("INVALID_ARGUMENTS", "file 需求源必须在 source_ref 中传入本地文档路径。")
        src = Path(source_ref).expanduser().resolve()
        # Reject before making a workspace copy or extracting any text.
        homes = (default_spechub_home(), Path.home() / ".spechub")
        protected = [config_file_path(), *(home / "config.json" for home in homes)]
        if (any(src == path.resolve() or (path.is_file() and src.exists() and src.samefile(path))
                for path in protected)
                or any(src.is_relative_to((home / "backups").resolve()) or
                       (src.parent == home.resolve() and src.name.startswith("config.json."))
                       for home in homes)):
            raise BridgeError("PROTECTED_SOURCE", "SpecHub 个人配置和备份不能作为需求文档导入。")
        if not src.exists() or not src.is_file():
            raise BridgeError("FILE_NOT_FOUND", f"未找到本地需求文档: {src}")

        target_dir.mkdir(parents=True, exist_ok=True)
        copied = target_dir / f"source-{src.name}"
        if copied != src:
            shutil.copy2(src, copied)

        suffix = src.suffix.lower()
        if suffix == ".docx":
            md_text = extract_docx_to_markdown(src)
        elif suffix == ".xlsx":
            md_text = extract_xlsx_to_markdown(src)
        else:
            md_text = src.read_text(encoding="utf-8", errors="replace")

        if not md_text.strip():
            raise BridgeError("EMPTY_REQUIREMENT", f"需求文档 {src.name} 提取内容为空。")

        out = target_dir / "raw-source.md"
        out.write_text(md_text.strip() + "\n", encoding="utf-8")
        return {
            "source_type": "file",
            "source_ref": str(src),
            "title": src.stem,
            "raw_doc_path": str(out),
            "attachments": [{"name": src.name, "status": "copied", "path": str(copied)}],
            "sha256": _sha256_bytes(out.read_bytes()),
        }


# ==================== 3. OPTIMIZED ZENTAO ADAPTER (6 ENHANCEMENTS) ====================


def _origin_tuple(url: str) -> tuple[str, str, int]:
    try:
        p = urlsplit(url)
        if p.scheme in ("http", "https") and p.hostname and p.username is None:
            return p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80)
    except ValueError:
        pass
    raise BridgeError("ZENTAO_INVALID_URL", "非法的禅道 URL 格式。")


class _SameOriginRedirectHandler(HTTPRedirectHandler):
    """Enhancement #2: Allow 301/302/303/307/308 redirects ONLY when target origin matches configured Zentao origin."""

    def __init__(self, allowed_origin: tuple[str, str, int]) -> None:
        super().__init__()
        self.allowed_origin = allowed_origin

    def redirect_request(self, req: Request, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Request | None:
        resolved = urljoin(req.full_url, newurl)
        if _origin_tuple(resolved) != self.allowed_origin:
            raise BridgeError("ZENTAO_EXTERNAL_REDIRECT_BLOCKED", "已拦截禅道跨站重定向请求。")
        new_req = super().redirect_request(req, fp, code, msg, headers, resolved)
        if new_req is not None:
            for k in ("Token", "Cookie"):
                val = req.get_header(k)
                if val:
                    new_req.add_unredirected_header(k, val)
        return new_req


class _CleanRichTextParser(HTMLParser):
    """Enhancement #4: Strip `<style>`/`<script>` CSS garbage from Word pastes & preserve `<code>` backticks."""

    def __init__(self, image_cb: Callable[[str], str]) -> None:
        super().__init__()
        self.image_cb = image_cb
        self.parts: list[str] = []
        self.links: list[str] = []
        self.lists: list[int | None] = []
        self.pre = False
        self.in_code = False
        self.ignored_depth = 0
        self.table = 0
        self.has_content = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("style", "script", "head", "meta", "link"):
            self.ignored_depth += 1
            return
        if self.ignored_depth > 0:
            return

        attr = dict(attrs)
        if t == "img":
            self.has_content = True
            src = (attr.get("src") or "").strip()
            label = attr.get("alt") or attr.get("title") or "图片"
            self.parts.append(f"![{label}](<{self.image_cb(src)}>)")
        elif t == "a":
            href = attr.get("href") or ""
            self.links.append(href)
            if href:
                self.has_content = True
                self.parts.append("[")
        elif t == "pre":
            self.pre = True
            self.parts.append("\n~~~\n")
        elif t == "code" and not self.pre:
            self.in_code = True
            self.parts.append("`")
        elif t in ("ol", "ul"):
            start = attr.get("start") or "1"
            self.lists.append(int(start) if t == "ol" and start.isdecimal() else None)
        elif t == "li":
            marker = "-"
            if self.lists and self.lists[-1] is not None:
                marker = f"{self.lists[-1]}."
                self.lists[-1] += 1
            self.parts.append("\n" + "  " * max(0, len(self.lists) - 1) + marker + " ")
        elif t in ("table", "tr", "td", "th", "caption", "thead", "tbody", "tfoot"):
            if t == "table":
                self.table += 1
                self.parts.append("\n")
            span = "".join(
                f' {k}="{v}"' for k, v in attrs if k in ("rowspan", "colspan") and v and v.isdecimal()
            )
            self.parts.append(f"<{t}{span}>")
        elif t in ("p", "div", "br", "blockquote"):
            if t == "br" or (self.parts and not self.parts[-1].endswith(("\n", " "))):
                self.parts.append("<br>" if self.table else "\n")
        elif re.fullmatch(r"h[1-6]", t):
            self.parts.append("\n" + "#" * int(t[1]) + " ")
        elif t in ("b", "strong", "s", "del", "strike"):
            self.parts.append("**" if t in ("b", "strong") else "~~")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("style", "script", "head", "meta", "link"):
            if self.ignored_depth > 0:
                self.ignored_depth -= 1
            return
        if self.ignored_depth > 0:
            return

        if t == "a":
            href = self.links.pop() if self.links else ""
            if href:
                self.parts.append(f"](<{href}>)")
        elif t == "pre":
            self.pre = False
            self.parts.append("\n~~~\n")
        elif t == "code" and self.in_code:
            self.in_code = False
            self.parts.append("`")
        elif t in ("ol", "ul"):
            if self.lists:
                self.lists.pop()
            self.parts.append("\n")
        elif t in ("p", "div", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n")
        elif t in ("b", "strong", "s", "del", "strike"):
            self.parts.append("**" if t in ("b", "strong") else "~~")
        elif t in ("table", "tr", "td", "th", "caption", "thead", "tbody", "tfoot"):
            self.parts.append(f"</{t}>")
            if t == "table":
                self.table -= 1
                self.parts.append("\n")

    def handle_data(self, text: str) -> None:
        if self.ignored_depth > 0:
            return
        if text.strip():
            self.has_content = True
        self.parts.append(text if self.pre else text.replace("\xa0", " "))


def _render_html(value: Any, image_cb: Callable[[str], str]) -> str:
    if not value:
        return ""
    if not isinstance(value, str):
        raise BridgeError("ZENTAO_INVALID_RICH_TEXT", "禅道富文本字段格式异常。")
    parser = _CleanRichTextParser(image_cb)
    parser.feed(value)
    parser.close()
    return "".join(parser.parts).strip() if parser.has_content else ""


def _parse_story_id(ref: str) -> int:
    ref = ref.strip()
    if re.fullmatch(r"[1-9][0-9]*", ref):
        return int(ref)
    _origin_tuple(ref)
    parts = urlsplit(ref)
    query = parse_qs(parts.query, keep_blank_values=True)
    match = re.search(r"/(?:story(?:-view)?-|story/|stories/)([0-9]+)(?:\.html)?/?$", parts.path)
    module = query.get("m", [""])[0].lower()
    if (module and module != "story") or re.search(r"/(?:bugs?|tasks?)[/-]", parts.path, re.I):
        raise BridgeError("NOT_STORY_URL", "传入链接不是禅道需求 (story) 链接。")
    ids = [match[1]] if match else []
    explicit = query.get("storyID", []) + query.get("storyId", [])
    if match or explicit or module == "story" or parts.path.rstrip("/").endswith("/story"):
        ids.extend(explicit + query.get("id", []))
    if len(set(ids)) != 1 or not re.fullmatch(r"[1-9][0-9]*", ids[0]):
        raise BridgeError("INVALID_STORY_ID", f"无法解析唯一的禅道需求编号: {ref}")
    return int(ids[0])


def _decode_data_uri_image(data_uri: str, directory: Path, index: int) -> Path:
    """Enhancement #1: Decode `data:image/<ext>;base64,...` inline pasted screenshots locally!"""
    m = re.match(r"^data:image/(png|jpeg|jpg|gif|webp|bmp|svg\+xml);base64,(.+)$", data_uri, re.I | re.S)
    if not m:
        raise BridgeError("INVALID_DATA_URI", "不支持的内联图片格式。")
    fmt = m.group(1).lower()
    ext = "svg" if fmt == "svg+xml" else ("jpg" if fmt == "jpeg" else fmt)
    raw = base64.b64decode(m.group(2), validate=False)
    if not raw or len(raw) > 25 * 1024 * 1024:
        raise BridgeError("INVALID_IMAGE_SIZE", "内联截图为空或超过 25MB 安全上限。")
    directory.mkdir(parents=True, exist_ok=True)
    out = directory / f"pasted-image-{index}.{ext}"
    out.write_bytes(raw)
    return out


class ZentaoRequirementAdapter(RequirementSourceAdapter):
    name = "zentao"

    def _base_root_and_origin(self) -> tuple[str, tuple[str, str, int]]:
        base = str(self.options.get("base_url") or "").strip().rstrip("/").removesuffix("/api.php/v1")
        if not base or "?" in base or "#" in base:
            raise BridgeError(
                "ZENTAO_CONFIG_MISSING",
                "未在 ~/.spechub/config.json 的 requirement_sources.zentao 中配置合法的 base_url。",
            )
        return base + "/", _origin_tuple(base)

    def _authenticate(self, root: str, orig: tuple[str, str, int], opener: Any, *, force_refresh: bool = False) -> str:
        static_token = str(self.options.get("token") or "").strip()
        if static_token and not force_refresh:
            return static_token
        if not force_refresh and root in _ZENTAO_TOKEN_CACHE:
            return _ZENTAO_TOKEN_CACHE[root]

        account = str(self.options.get("account") or "").strip()
        password = str(self.options.get("password") or "")
        if not account or not password:
            if static_token:
                return static_token
            raise BridgeError("ZENTAO_AUTH_MISSING", "禅道凭证缺失：请在 ~/.spechub/config.json 配置 token 或 account+password。")

        body = json.dumps({"account": account, "password": password}).encode("utf-8")
        req = Request(urljoin(root, "api.php/v1/tokens"), data=body, headers={"Content-Type": "application/json"})
        timeout = int(self.options.get("timeout", 20))
        try:
            with opener.open(req, timeout=timeout) as resp:
                data = json.load(resp)
        except HTTPError as exc:
            exc.close()
            raise BridgeError("ZENTAO_LOGIN_FAILED", f"禅道登录获取令牌失败: HTTP {exc.code}") from None

        tok = data.get("token") if isinstance(data, dict) else None
        if not isinstance(tok, str) or not tok.strip():
            raise BridgeError("ZENTAO_LOGIN_FAILED", "禅道返回了无效的运行时令牌。")
        _ZENTAO_TOKEN_CACHE[root] = tok.strip()
        return _ZENTAO_TOKEN_CACHE[root]

    def fetch(self, *, source_ref: str | None, inline_content: str | None, target_dir: Path) -> dict[str, Any]:
        if not source_ref:
            raise BridgeError("INVALID_STORY_ID", "禅道抓取必须传入需求编号或链接 (source_ref)。")
        story_id = _parse_story_id(source_ref)
        root, orig = self._base_root_and_origin()
        timeout = int(self.options.get("timeout", 20))
        opener = build_opener(ProxyHandler({}), _SameOriginRedirectHandler(orig))

        token = self._authenticate(root, orig, opener)
        story_url = urljoin(root, f"api.php/v1/stories/{story_id}")

        def _fetch_story_json(tok: str) -> dict[str, Any]:
            req = Request(story_url, headers={"Token": tok, "Cookie": f"zentaosid={tok}"})
            with opener.open(req, timeout=timeout) as resp:
                return json.load(resp)

        try:
            payload = _fetch_story_json(token)
        except HTTPError as exc:
            code = exc.code
            exc.close()
            # Enhancement #6: Auto-refresh cached token once on 401
            if code == 401 and self.options.get("account") and self.options.get("password"):
                token = self._authenticate(root, orig, opener, force_refresh=True)
                try:
                    payload = _fetch_story_json(token)
                except HTTPError as exc2:
                    exc2.close()
                    raise BridgeError(f"ZENTAO_HTTP_{exc2.code}", f"禅道请求失败: HTTP {exc2.code}") from None
            else:
                raise BridgeError(f"ZENTAO_HTTP_{code}", f"禅道请求失败: HTTP {code}") from None

        story = payload.get("data", payload) if isinstance(payload, dict) else None
        if not isinstance(story, dict) or str(story.get("id")) != str(story_id):
            raise BridgeError("STORY_MISMATCH", f"禅道返回的需求 ID 与请求的 {story_id} 不匹配。")

        title = str(story.get("title") or "").strip()
        if not title:
            raise BridgeError("MISSING_STORY_TITLE", "禅道需求缺少标题。")

        images: dict[str, int] = {}

        def _collect_img(src: str) -> str:
            if src and src not in images:
                images[src] = len(images) + 1
            return f"img_placeholder_{images.get(src, 0)}"

        # First pass: collect image references
        self._normalize_story(story, title, _collect_img)

        target_dir.mkdir(parents=True, exist_ok=True)
        assets_dir = target_dir / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)

        # Download images (supporting both inline Base64 data URIs and same-origin URLs with Cookie+Token)
        img_replacements: dict[str, str] = {}
        image_records: list[dict[str, Any]] = []
        partial = False

        for src, idx in images.items():
            if src.lower().startswith("data:image/"):
                try:
                    saved = _decode_data_uri_image(src, assets_dir, idx)
                    rel = f"assets/{saved.name}"
                    img_replacements[src] = rel
                    image_records.append({"index": idx, "status": "decoded_base64", "path": str(saved)})
                except BridgeError as exc:
                    partial = True
                    # Never dump raw multi-KB base64 string into output!
                    img_replacements[src] = f"failed-inline-image-{idx}"
                    image_records.append({"index": idx, "status": "failed", "error": exc.code})
            else:
                ext_m = re.search(r"\.(png|jpe?g|gif|webp|bmp|svg|avif)$", src.split("?", 1)[0], re.I)
                fname = f"image-{idx}" + (ext_m[0] if ext_m else ".png")
                try:
                    saved = self._download_file(opener, root, orig, token, timeout, src, assets_dir, fname)
                    img_replacements[src] = f"assets/{saved.name}"
                    image_records.append({"index": idx, "status": "downloaded", "path": str(saved)})
                except (BridgeError, OSError, HTTPException) as exc:
                    partial = True
                    img_replacements[src] = src
                    err_code = exc.code if isinstance(exc, BridgeError) else "IO_ERROR"
                    image_records.append({"index": idx, "status": "failed", "error": err_code, "source": src})

        # Second pass: render clean Markdown with local asset filenames
        normalized = self._normalize_story(story, title, lambda s: img_replacements.get(s, s))

        # Download attachments & auto-extract `.docx` / `.xlsx` / `.csv` to `.extracted.md` (Enhancement #3)
        attachment_records: list[dict[str, Any]] = []
        for idx, (f_id, name, ref) in enumerate(self._extract_attachments(story), 1):
            safe_name = re.sub(r'[/\\:*?"<>|\x00-\x1f]', "_", name or f"attachment-{idx}").strip(" .")
            if f_id:
                safe_name = f"{f_id}-{safe_name}"
            rec: dict[str, Any] = {"id": f_id, "name": safe_name}
            try:
                saved = self._download_file(opener, root, orig, token, timeout, ref, assets_dir, safe_name)
                rec["status"] = "downloaded"
                rec["path"] = str(saved)
                sidecar = maybe_extract_sidecar_markdown(saved)
                if sidecar:
                    rec["extracted_markdown_path"] = str(sidecar)
            except (BridgeError, OSError, HTTPException) as exc:
                partial = True
                rec["status"] = "failed"
                rec["error"] = exc.code if isinstance(exc, BridgeError) else "IO_ERROR"
            attachment_records.append(rec)

        # Enhancement #5: Lifecycle status factual warning (closed / cancelled / draft)
        story_status = str(story.get("status") or "")
        closed_reason = str(story.get("closedReason") or "")
        lifecycle_warning: str | None = None
        if story_status in ("closed", "cancelled") or closed_reason in ("cancel", "subdivided", "duplicate"):
            lifecycle_warning = (
                f"⚠️ 禅道客观状态预警：该需求在禅道上的当前状态为 '{story_status}' (关闭原因: '{closed_reason}')，"
                "请先向开发者确认该需求是否仍需执行！"
            )

        raw_md_path = target_dir / "raw-source.md"
        md_sections = [f"# [{story_id}] {title}"]
        if lifecycle_warning:
            md_sections.append(f"> {lifecycle_warning}")
        if normalized.get("description"):
            md_sections.append("## 需求描述\n\n" + normalized["description"])
        if normalized.get("acceptance"):
            md_sections.append("## 验收标准\n\n" + normalized["acceptance"])
        if normalized.get("comments"):
            c_lines = ["## 评论记录（按时间升序）"]
            for c in normalized["comments"]:
                meta = " · ".join(x for x in (c.get("author"), c.get("time")) if x)
                c_lines.append(f"### {meta or '评论'}\n\n{c['content']}")
            md_sections.append("\n\n".join(c_lines))
        raw_md_path.write_text("\n\n".join(md_sections) + "\n", encoding="utf-8")

        return {
            "source_type": "zentao",
            "source_ref": str(story_id),
            "title": title,
            "story_status": story_status,
            "closed_reason": closed_reason or None,
            "stage": story.get("stage"),
            "parent_id": story.get("parent") or None,
            "lifecycle_warning": lifecycle_warning,
            "version": story.get("version"),
            "last_edited_at": story.get("lastEditedDate"),
            "raw_doc_path": str(raw_md_path),
            "attachments": attachment_records,
            "images": image_records,
            "partial": partial,
            "sha256": _sha256_bytes(raw_md_path.read_bytes()),
        }

    def _normalize_story(self, story: dict[str, Any], title: str, img_cb: Callable[[str], str]) -> dict[str, Any]:
        res: dict[str, Any] = {"id": int(story["id"]), "title": title}
        for src_k, dst_k in (("spec", "description"), ("verify", "acceptance"), ("sourceNote", "source_note")):
            txt = _render_html(story.get(src_k), img_cb)
            if txt:
                res[dst_k] = txt
        actions = story.get("actions") or []
        if isinstance(actions, dict):
            actions = list(actions.values())
        comments = []
        for act in actions:
            if not isinstance(act, dict):
                continue
            c_txt = _render_html(act.get("comment"), img_cb)
            if not c_txt:
                continue
            actor = act.get("actor")
            if isinstance(actor, dict):
                actor = actor.get("realname") or actor.get("account")
            comments.append({"content": c_txt, "author": actor, "time": act.get("date")})
        if comments and all(isinstance(c.get("time"), str) for c in comments):
            comments.sort(key=lambda c: c["time"])
        if comments:
            res["comments"] = comments
        return res

    def _extract_attachments(self, story: dict[str, Any]) -> list[tuple[str, str, str]]:
        files: dict[Any, tuple[str, str, str]] = {}
        for key in ("files", "attachments", "file"):
            raw = story.get(key) or []
            if isinstance(raw, dict):
                raw = [raw] if {"id", "title", "name", "url", "webPath", "pathname"} & raw.keys() else list(raw.values())
            for item in raw:
                if not isinstance(item, dict) or str(item.get("deleted")) == "1":
                    continue
                url = str(item.get("url") or item.get("webPath") or item.get("pathname") or "")
                f_id = str(item.get("id") or "")
                k = ("id", f_id) if f_id else ("url", url or len(files))
                name = str(item.get("title") or item.get("name") or item.get("filename") or "")
                ext = str(item.get("extension") or "")
                if name and ext and not name.lower().endswith("." + ext.lower()):
                    name += "." + ext
                if k not in files or not files[k][2]:
                    files[k] = (f_id, name, url)
        return list(files.values())

    def _download_file(
        self,
        opener: Any,
        root: str,
        orig: tuple[str, str, int],
        token: str,
        timeout: int,
        ref: str,
        directory: Path,
        filename: str,
    ) -> Path:
        if not ref:
            raise BridgeError("MISSING_FILE_URL", "附件缺少下载链接。")
        full_url = urljoin(root, ref).split("#", 1)[0]
        if _origin_tuple(full_url) != orig:
            raise BridgeError("EXTERNAL_URL_FORBIDDEN", "禁止下载跨站外部附件。")
        req = Request(full_url, headers={"Token": token, "Cookie": f"zentaosid={token}"})
        try:
            with opener.open(req, timeout=timeout) as resp:
                mime = resp.headers.get_content_type()
                first = resp.read(65536)
                if (
                    not first
                    or mime in ("text/html", "application/json")
                    or re.match(br"\s*<(?:!doctype\s+html|html|head|body|form)\b", first, re.I)
                ):
                    raise BridgeError("INVALID_FILE_RESPONSE", "附件响应疑似 HTML 登录页而非二进制文件。")
                out = directory / filename
                with out.open("wb") as f:
                    f.write(first)
                    while chunk := resp.read(65536):
                        f.write(chunk)
                clen = resp.headers.get("Content-Length")
                if clen is not None and out.stat().st_size != int(clen):
                    out.unlink(missing_ok=True)
                    raise BridgeError("INCOMPLETE_FILE", "附件传输字节数不完整。")
                return out
        except HTTPError as exc:
            code = exc.code
            exc.close()
            raise BridgeError(f"ZENTAO_FILE_HTTP_{code}", f"附件下载失败: HTTP {code}") from None
