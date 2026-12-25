"""Built-in GitHostAdapter plugins: `github` (PR) and `gitlab` (MR)."""

from __future__ import annotations

import re
from urllib.parse import quote_plus
import httpx

from spechub_bridge.adapters.base import GitHostAdapter
from spechub_bridge.local_store import BridgeError


def _parse_repo_slug(remote_url: str) -> str:
    """Extract `owner/repo` or `group/subgroup/repo` from SSH or HTTPS git remote URL."""
    url = remote_url.strip().removesuffix(".git")
    if m := re.match(r"^git@[^:]+:(.+)$", url):
        return m.group(1).strip("/")
    if m := re.match(r"^https?://[^/]+/(.+)$", url):
        return m.group(1).strip("/")
    if m := re.match(r"^ssh://git@[^/]+/(.+)$", url):
        return m.group(1).strip("/")
    raise BridgeError("INVALID_GIT_REMOTE", f"无法从 git remote 地址解析仓库路径: {remote_url}")


class GitHubHostAdapter(GitHostAdapter):
    name = "github"

    def create_or_get_mr(
        self,
        *,
        remote_url: str,
        source_branch: str,
        target_branch: str,
        title: str,
        description_md: str,
    ) -> dict[str, str]:
        token = str(self.options.get("token") or "").strip()
        api_base = str(self.options.get("api_base") or "https://api.github.com").rstrip("/")
        if not token:
            raise BridgeError(
                "GITHUB_TOKEN_MISSING",
                "未配置 GitHub Personal Access Token：请在 ~/.spechub/config.json 的 git_host.options.token 中配置。",
            )
        slug = _parse_repo_slug(remote_url)
        owner = slug.split("/")[0]
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        with httpx.Client(timeout=25.0) as client:
            # 1. Idempotency check: reuse existing open PR for same head->base
            q_resp = client.get(
                f"{api_base}/repos/{slug}/pulls",
                headers=headers,
                params={"state": "open", "head": f"{owner}:{source_branch}", "base": target_branch},
            )
            if q_resp.status_code == 200 and q_resp.json():
                pr = q_resp.json()[0]
                return {"mr_iid": str(pr["number"]), "url": pr["html_url"], "status": "reused_open"}

            # 2. Create new PR
            c_resp = client.post(
                f"{api_base}/repos/{slug}/pulls",
                headers=headers,
                json={
                    "title": title,
                    "head": source_branch,
                    "base": target_branch,
                    "body": description_md,
                },
            )
            if c_resp.status_code >= 400:
                raise BridgeError("ADAPTER_ERROR", f"GitHub 创建 PR 失败: HTTP {c_resp.status_code} {c_resp.text[:250]}")
            pr = c_resp.json()
            return {"mr_iid": str(pr["number"]), "url": pr["html_url"], "status": "created"}


class GitLabHostAdapter(GitHostAdapter):
    name = "gitlab"

    def create_or_get_mr(
        self,
        *,
        remote_url: str,
        source_branch: str,
        target_branch: str,
        title: str,
        description_md: str,
    ) -> dict[str, str]:
        token = str(self.options.get("token") or "").strip()
        base_url = str(self.options.get("base_url") or "").rstrip("/")
        if not base_url and remote_url.startswith("http"):
            m = re.match(r"^(https?://[^/]+)", remote_url)
            if m:
                base_url = m.group(1)
        if not token or not base_url:
            raise BridgeError("GITLAB_CONFIG_MISSING", "未配置 GitLab base_url 或 private token。")

        slug = quote_plus(_parse_repo_slug(remote_url))
        headers = {"PRIVATE-TOKEN": token}
        with httpx.Client(timeout=25.0) as client:
            q_resp = client.get(
                f"{base_url}/api/v4/projects/{slug}/merge_requests",
                headers=headers,
                params={"state": "opened", "source_branch": source_branch, "target_branch": target_branch},
            )
            if q_resp.status_code == 200 and q_resp.json():
                mr = q_resp.json()[0]
                return {"mr_iid": str(mr["iid"]), "url": mr["web_url"], "status": "reused_open"}

            c_resp = client.post(
                f"{base_url}/api/v4/projects/{slug}/merge_requests",
                headers=headers,
                json={
                    "source_branch": source_branch,
                    "target_branch": target_branch,
                    "title": title,
                    "description": description_md,
                },
            )
            if c_resp.status_code >= 400:
                raise BridgeError("ADAPTER_ERROR", f"GitLab 创建 MR 失败: HTTP {c_resp.status_code} {c_resp.text[:250]}")
            mr = c_resp.json()
            return {"mr_iid": str(mr["iid"]), "url": mr["web_url"], "status": "created"}
