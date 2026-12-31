"""Three delivery outputs from one execution-bound receipt. No Git writes here."""
import hashlib
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import development_report
from .requirements import Text


def enabled(ctx):
    return (ctx or {}).get("role") == "delivery" and (ctx.get("specialist") or {}).get("delivery_template") == 2


def work_plan():
    return {
        "repos": {"工程名": {"change": "变更说明", "commit_message": "提交说明", "excluded": {"相对路径": "原因"}}},
        "mr_description": "合并请求说明",
        "apis": ["source,change,method,path,name,headers[],query[],body_fields[],response_fields[],validation,errors,request_example,response_example,difference"],
        "field": "name,type,required(bool),desc,enum[]可选",
        "configs": ["source,change,key,purpose,required(bool),default,environment,missing,sensitive(bool)"],
        "unchanged": {"工程/文件": "标记为 api 或 config 但无对外变化的原因"},
        "optional": "平台同步时附 target_group 和 api_preview_hash，field 仅说明字段格式"
    }


class Row(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


LongText = Annotated[str, Field(min_length=1, max_length=8192)]


class Repo(Row):
    change: Text
    commit_message: LongText
    excluded: dict[Text, Text] = Field(default_factory=dict)


class Parameter(Row):
    name: Text
    type: Text
    required: bool
    desc: Text
    enum: list[str | int] = Field(default_factory=list)


class Endpoint(Row):
    source: Text
    change: Literal["新增", "修改"]
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
    path: Text
    name: Text
    headers: list[Parameter] = Field(default_factory=list)
    query: list[Parameter] = Field(default_factory=list)
    body_fields: list[Parameter]
    response_fields: list[Parameter]
    validation: Text
    errors: Text
    request_example: LongText
    response_example: LongText
    difference: Text


class Config(Row):
    source: Text
    change: Literal["新增", "修改"]
    key: Text
    purpose: Text
    required: bool
    default: Text
    environment: Text
    missing: Text
    sensitive: bool = False


class Delivery(Row):
    repos: dict[Text, Repo]
    mr_description: LongText
    apis: list[Endpoint]
    configs: list[Config]
    # A changed controller may be an internal refactor. Require a reason, not a fictional endpoint.
    unchanged: dict[Text, Text] = Field(default_factory=dict)
    target_group: Text | None = None
    api_preview_hash: str | None = Field(default=None, pattern="^[a-f0-9]{64}$")


SECRET = re.compile(r"password|passwd|credential|secret|token|(?:private|api|sm4|aes|access|sign|encryption)[._-]?key|密钥|口令|密码", re.I)


def preview_hash(target_group, publish_mode, apis):
    canonical = json.dumps(dict(target_group=target_group, publish_mode=publish_mode, apis=apis),
                           ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def validate(obj, repos, changed):
    try:
        data = Delivery.model_validate(obj.get("delivery"))
    except ValidationError as exc:
        return [dict(field="delivery." + ".".join(map(str, e["loc"])), reason=e["msg"])
                for e in exc.errors(include_input=False)[:16]]
    errors = []

    def issue(key, why):
        errors.append(dict(field=key, reason=why))

    files = obj.get("delivery_files")
    if not isinstance(files, list) or not all(
            isinstance(f, dict) and f.get("repo") in repos and isinstance(f.get("path"), str)
            and isinstance(f.get("untracked", False), bool) and isinstance(f.get("tags"), list)
            and all(isinstance(tag, str) for tag in f["tags"]) for f in files):
        return [dict(field="delivery_files", reason="缺少真实变更索引")]
    paths = {f["repo"] + "/" + f["path"]: f for f in files}
    if len(paths) != len(files) or set(paths) != changed:
        issue("delivery_files", "文件清单与本轮代码不一致")
    if not repos or set(data.repos) != set(repos) or set(obj["delivery"]["repos"]) != set(repos):
        issue("repos", "提交计划应逐一对应本轮工程")
    allowed = set(paths)
    for repo, plan in data.repos.items():
        if set(plan.excluded) != set(obj["delivery"]["repos"].get(repo, {}).get("excluded", {})):
            issue(repo, "排除路径必须逐字匹配变更索引")
        if "\x00" in plan.commit_message or plan.commit_message.startswith("-"):
            issue(repo, "请提供有效提交说明")
        for path in plan.excluded:
            key = repo + "/" + path
            if not paths.get(key, {}).get("untracked"):
                issue(key, "仅可排除本轮未跟踪文件，已跟踪文件须先核实代码范围")
            allowed.discard(key)
        if not any(f["repo"] == repo and k in allowed for k, f in paths.items()):
            issue(repo, "工程没有可交付变更，请核实工程范围")
    seen = set()
    for a in data.apis:
        if not a.path.startswith("/") or (a.method, a.path) in seen:
            issue(a.path, "接口路径无效或请求方式和路径重复")
        seen.add((a.method, a.path))
        for group in (a.query, a.headers, a.body_fields, a.response_fields):
            if len({f.name for f in group}) != len(group):
                issue(a.path, "同一参数分组内的字段名不能重复")
    if bool(data.api_preview_hash) != bool(data.target_group):
        issue("target_group", "接口同步须同时提供目标分组和预览指纹")
    if data.api_preview_hash and data.api_preview_hash != preview_hash(data.target_group, "published", obj["delivery"]["apis"]):
        issue("api_preview_hash", "请使用最终接口文档重新预览")
    if not data.apis and data.api_preview_hash:
        issue("api_preview_hash", "无接口变更不能申请接口同步")
    for c in data.configs:
        if (c.sensitive or SECRET.search(c.key)) and c.default not in ("无", "不展示", "外部注入"):
            issue(c.key, "敏感配置禁止填写值，默认值仅允许无、不展示或外部注入")
        if (c.source, c.key, c.environment) in seen:
            issue(c.key, "同一来源及环境重复配置")
        seen.add((c.source, c.key, c.environment))
    sources = {"api": {a.source for a in data.apis}, "config": {c.source for c in data.configs}}
    if not (sources["api"] | sources["config"] | set(data.unchanged)) <= allowed:
        issue("source", "来源须为交付清单中的 工程/文件")
    for path in sorted(allowed):
        missing = [tag for tag, recorded in sources.items() if tag in paths[path]["tags"] and path not in recorded]
        if missing and path not in data.unchanged:
            issue(path, "请补充 " + "、".join(missing) + "，无此类变化则在 unchanged 按路径说明原因")
        if not missing and path in data.unchanged and any(path in recorded for recorded in sources.values()):
            issue(path, "变更与未变化说明重复")
    return errors


def authorization(obj):
    """The same per-repo paths and messages drive both gate 4 and actual Git staging."""
    data = obj["delivery"]
    repos = {}
    for name, row in data["repos"].items():
        excluded = row.get("excluded", {})
        paths = sorted(f["path"] for f in obj["delivery_files"] if f["repo"] == name and f["path"] not in excluded)
        repos[name] = dict(files=paths, excluded=excluded, commit_message=row["commit_message"])
    return dict(execution_id=obj["execution_id"], repos=repos, api_count=len(data["apis"]),
                config_count=len(data["configs"]), mr_description=data["mr_description"],
                target_group=data.get("target_group"), api_preview_hash=data.get("api_preview_hash"))


def execution_binding(gate_id, payload):
    """Stable across approval comments and retries, different for a reopened gate."""
    from .case_suite import digest
    plan = payload["delivery_plan"]
    return dict(gate_id=str(gate_id), execution_id=plan["execution_id"], plan_sha256=digest(plan),
                branch=payload["target_branch"], snapshot_sha256=digest(payload["code_tree_sha"]))


def sections(obj, branch):
    data = obj["delivery"]
    plans = authorization(obj)["repos"]
    changes, messages, endpoints = [], [], []
    for repo, plan in plans.items():
        rows = [[f["path"], f.get("action", "变更"), "排除 · " + plan["excluded"][f["path"]]
                 if f["path"] in plan["excluded"] else "纳入"] for f in obj["delivery_files"] if f["repo"] == repo]
        changes.append(dict(title=repo, lines=[data["repos"][repo]["change"]],
                            columns=["文件", "变更", "提交范围"], rows=rows))
        messages.append(dict(title=repo, lines=[plan["commit_message"]]))
    messages.append(dict(title="合并请求说明", lines=[data["mr_description"]]))
    for api in data["apis"]:
        fields = [[where, f["name"], f["type"], "是" if f["required"] else "否",
                   f["desc"] + (" · " + " / ".join(map(str, f["enum"])) if f.get("enum") else "")]
                  for group, where in (("headers","请求头"), ("query","查询"), ("body_fields","请求"), ("response_fields","响应"))
                  for f in api.get(group, [])]
        endpoints.append(dict(title=f'{api["change"]} · {api["method"]} {api["path"]}　{api["name"]}',
            lines=[label + "　" + api[k] for k, label in (
                ("source","依据"), ("validation","参数校验"), ("errors","异常与错误码"),
                ("request_example","请求示例"), ("response_example","响应示例"), ("difference","契约差异"))],
            columns=["位置","字段","类型","必填","说明与枚举"] if fields else [], rows=fields))
    configs = [dict(title=c["change"] + " · " + c["key"], lines=[
        c["source"] + "　·　" + c["environment"], c["purpose"],
        ("必填" if c["required"] else "选填") + "　·　默认值　" + c["default"], "缺失影响　" + c["missing"]])
        for c in data["configs"]]
    if data.get("unchanged"):
        changes.append(dict(title="已核对的未变化项", columns=["文件","依据"], rows=list(data["unchanged"].items())))
    return [dict(title="需求基本信息", blocks=[dict(lines=[f"开发分支　{branch or '未记录'}",
                f"涉及 {len(plans)} 个工程，纳入 {sum(len(p['files']) for p in plans.values())} 个文件",
                "本说明仅记录提交计划，实际提交和推送结果以执行回执为准。"])]),
            dict(title="代码变更", blocks=changes),
            dict(title="接口文档", blocks=endpoints or [dict(lines=["本次无接口变更。"])]),
            dict(title="环境变量及配置", blocks=configs or [dict(lines=["本次无新增或修改配置。"])]),
            dict(title="代码提交", blocks=messages)]


def documents(obj, story_key, track_key, branch, title):
    obj = json.loads(json.dumps(obj, sort_keys=True))
    data = obj["delivery"]
    html = development_report.render(title=title or story_key, story_key=story_key, track=track_key,
        execution_id=obj["execution_id"], sections=sections(obj, branch), document_name="研发交付说明书")
    docs = {"delivery.html": html, "mr_description.md": data["mr_description"] + "\n",
            "commit-notes.md": "\n".join(f'## {repo}\n\n{row["commit_message"]}\n' for repo, row in data["repos"].items())}
    if data["apis"]:
        docs["api_final.json"] = json.dumps(data["apis"], ensure_ascii=False, indent=2) + "\n"
    return docs
