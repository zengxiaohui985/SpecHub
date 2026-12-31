"""Script-free, portable technical design document compiled from the validated receipt."""
from jinja2 import Environment, StrictUndefined

from .design import contract_sections, feature_sections

CHANGE_KINDS = {
    "new": "新增",
    "change": "变更",
    "bugfix": "修复",
    "unknown": "类型待定",
}

LABELS = {
    "core_submit": "核心提交", "auth_or_perm": "身份与权限", "sensitive_data": "敏感数据",
    "state_transition": "状态流转", "new_api": "新增接口", "contract_change": "契约变动",
    "write": "写入与副作用", "access": "权限边界", "interaction": "交互与恢复", "contract": "接口契约",
}

_TEMPLATE = Environment(autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True).from_string("""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} · 技术设计</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f3f5f8;color:#172b40;font:15px/1.7 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
main{max-width:940px;margin:auto;background:#fff;padding:clamp(20px,5vw,56px)}
header{border-top:4px solid #10645c;padding-top:20px}
header>div,footer,.meta{font-size:13px;color:#506378}
header b{color:#10645c;letter-spacing:2px;margin-right:10px}
.badge{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:600;background:#e6f2f0;color:#10645c;margin-left:8px;vertical-align:1px}
h1{font-size:clamp(23px,4vw,32px);line-height:1.38;margin:14px 0 8px}
p{margin:5px 0}
header p.summary{white-space:pre-line;font-size:17px;margin:10px 0 8px}
h2{font-size:19px;margin:30px 0 12px;padding-bottom:6px;border-bottom:1px solid #e6ecf2}
h3{font-size:15px;margin:0 0 8px;color:#274059}
small{font-size:13px;color:#546780;font-weight:500;margin-left:8px}
code{font:600 13px/1.55 ui-monospace,SFMono-Regular,Menlo,monospace;color:#116861}
.tags{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 4px}
.card-head .tags{margin:0}
.tag{display:inline-block;padding:2px 9px;border-radius:6px;font-size:12px;font-weight:600;background:#fdecc8;color:#764612}
.tag-id{background:#eaf3f2;color:#10645c;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
aside{margin-top:22px;padding:14px 20px;background:#fff8ec;border:1px solid #f0dfc4;border-radius:10px}
aside h2{margin:0 0 8px;padding:0;border:0;font-size:17px;color:#764612}
aside ul{margin:8px 0 0;padding-left:20px;color:#5f3a11}
aside li{padding:3px 0}
.split{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px;margin-top:12px}
.panel{padding:14px 16px;border:1px solid #dee5ed;border-radius:8px;background:#fafcfe}
.panel.preserve{background:#f2f8f7;border-color:#cfe3e0}
.panel ul,.plain-list{margin:0;padding-left:18px}
.panel li,.plain-list li{padding:3px 0}
.cards{display:grid;gap:14px}
.card{padding:16px 18px;border:1px solid #dee5ed;border-radius:10px;background:#fff}
.card-head{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 10px;margin-bottom:8px}
.card-head strong{font-size:16px}
.kv{margin:6px 0;font-size:14px}
.kv>span{font-weight:600;color:#475c72;margin-right:6px}
.chain{margin:6px 0;padding:8px 12px;background:#f5f8fa;border-left:3px solid #10645c;border-radius:4px;font:13.5px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;color:#1b364d}
.ev-list{list-style:none;margin:8px 0 0;padding:0;display:grid;gap:4px}
.ev-list li{font-size:13px;color:#42576c;background:#f7f9fb;padding:4px 9px;border-radius:5px}
.ev-sym{margin-left:8px;color:#546780}
.alt-list{margin:4px 0 8px;padding-left:18px;font-size:14px;color:#33485e}
.alt-list li{padding:2px 0}
.defense{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px;margin-top:10px;padding:10px 12px;background:#f8fafc;border:1px solid #e3eaf1;border-radius:7px;font-size:14px}
.defense b{display:block;font-size:12px;color:#506378;margin-bottom:2px}
.defense .ce b{color:#865010}
.grid-list{list-style:none;margin:0;padding:0}
.grid-list li{display:grid;grid-template-columns:136px 1fr;gap:12px;padding:12px 0;border-top:1px solid #dee5ed}
.grid-list li:first-child{border-top:0;padding-top:4px}
.step-list{list-style:none;margin:0;padding:0}
.step-list li{display:grid;grid-template-columns:36px 1fr;gap:12px;padding:12px 0;border-top:1px solid #dee5ed}
.step-list li:first-child{border-top:0;padding-top:4px}
.step-num{width:28px;height:28px;line-height:28px;text-align:center;border-radius:50%;background:#e6f2f0;color:#10645c;font:700 13px/28px ui-monospace,SFMono-Regular,Menlo,monospace}
.verify{margin-top:4px;font-size:14px;color:#42576c}
.verify b{color:#10645c;font-weight:600;margin-right:6px}
tr:target{background:#fff5d7}a.tag{text-decoration:none}a.tag:hover{text-decoration:underline}
table{border-collapse:collapse;width:100%;text-align:left;font-size:14px}
th,td{vertical-align:top;padding:11px 12px;border-bottom:1px solid #dee5ed}
th{background:#edf3f6;font-weight:600}
td:first-child{width:13%}
td:nth-child(2){width:24%}
.sub{display:block;font-size:12.5px;color:#546780;margin-top:2px}
footer{border-top:1px solid #dee5ed;margin-top:34px;padding-top:14px;line-height:1.8}
@media(min-width:641px){.changes td:nth-child(2){width:42%}}
@media(max-width:640px){
  .split,.defense,.grid-list li{grid-template-columns:1fr;gap:6px}
  thead{display:none}
  tr,td{display:block}
  tr{border-top:1px solid #dee5ed;padding:9px 0}
  td,td:first-child,td:nth-child(2){width:auto;padding:3px 0;border:0}
  td:before{content:attr(data-field);color:#53647a;font-weight:600;margin-right:8px}
}
nav{display:flex;gap:10px 22px;flex-wrap:wrap;margin:16px 0}
nav a{font-size:14px;color:#10645c;font-weight:600;text-underline-offset:5px}
.spec{border-left:3px solid #a5cdc6;padding:6px 0 6px 18px;margin:20px 0 26px}
.spec h3{margin:14px 0 2px;font-size:14px;color:#116861}
.spec .card-head strong{font-size:18px}
.spec li,.spec p{white-space:pre-line}
.spec:target,.card:target{border-color:#10645c}
.contents{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,235px),1fr));gap:6px 16px;padding:18px;background:#f2f7f7}
.contents a{text-decoration:none}.contents a:hover{text-decoration:underline}
.spec .card{margin-top:18px}
@media print{.contents{display:none}
  nav{display:none}
  body{background:#fff}
  main{padding:0;max-width:none}
  .card,.panel,aside,tr,.grid-list li,.step-list li{break-inside:avoid}
  h2,h3{break-after:avoid}
}
</style></head>
<body><main>
{% set detail = design.get("detail") %}
{% macro group(title, entries) %}
{% if entries %}<h3>{{ title }}</h3>
<ul class="plain-list">{% for text in entries %}<li>{{ text }}</li>{% endfor %}</ul>{% endif %}
{% endmacro %}
<header>
  <div><b>技术设计</b>{{ story_key }} · {{ track }}<span class="badge">{{ change_kind_label }}</span></div>
  <h1>{{ title }}</h1>
</header>
{% set toc = namespace(entries=[]) %}
{% macro heading(key, title) %}
  {% set label = (toc.entries|length + 1)|string ~ '. ' ~ title %}
  {% set toc.entries = toc.entries + [(key, label)] %}
  <h2 id="{{ key }}">{{ label }}</h2>
{% endmacro %}
{% macro rationale(d) %}
  <section class="card" id="decision-{{ d.id }}">
    <div class="card-head">
      <code>{{ d.id }}</code>
      {% for rule in d.get("rule_ids", []) %}<span class="badge">规则 {{ rule }}</span>{% endfor %}
      <strong>{{ d.choice }}</strong>
      {% if d.check_ids %}<span class="tags">{% for cid in d.check_ids %}<a class="tag tag-id" href="#case-{{ cid }}">{{ cid }}</a>{% endfor %}</span>{% endif %}
    </div>
    {% if d.reason %}<p class="kv"><span>选型理由</span>{{ d.reason }}</p>{% endif %}
    {% if d.alternatives %}
    <div class="kv"><span>备选方案</span>
      <ul class="alt-list">{% for alt in d.alternatives %}<li>{{ alt }}</li>{% endfor %}</ul>
    </div>
    {% endif %}
    {% if d.counterexample or d.response %}
    <div class="defense">
      {% if d.counterexample %}<div class="ce"><b>反例 / 边界风险</b>{{ d.counterexample }}</div>{% endif %}
      {% if d.response %}<div><b>应对措施</b>{{ d.response }}</div>{% endif %}
    </div>
    {% endif %}
  </section>

{% endmacro %}
{% set chapters %}
{% if detail %}
{{ heading("scope", "设计范围与已确认事项") }}
<p>{{ detail.scope }}</p>
<div class="spec">

{{ group("必须保持的行为", data.must_preserve) }}
</div>

{% if detail.clarifications %}
{{ heading("clarifications", "需求疑问与处理依据") }}
<ol class="plain-list">{% for q in detail.clarifications %}<li>{{ q }}</li>{% endfor %}</ol>
{% endif %}
{% endif %}
{{ heading("architecture", "总体设计与调用关系") }}
<p>{{ design.summary }}</p>
{% if detail %}<p>{{ detail.architecture }}</p>{% endif %}
{% if design.flows %}
<h3>现有调用链与源码依据</h3>
<div class="cards">
  {% for flow in design.flows %}
  <section class="card">
    <div class="card-head"><strong>{{ flow.entry }}</strong></div>
    {% if flow.chain %}<div class="chain">{{ flow.chain }}</div>{% endif %}
    {% if flow.impact %}<p class="kv"><span>影响说明</span>{{ flow.impact }}</p>{% endif %}
    {% if flow.evidence %}
    <ul class="ev-list">
      {% for ev in flow.evidence %}
      <li><code>{{ ev.repo }}</code> · <code>{{ ev.file }}:{{ ev.line }}</code>{% if ev.symbol %}<span class="ev-sym">{{ ev.symbol }}</span>{% endif %}</li>
      {% endfor %}
    </ul>
    {% endif %}
  </section>
  {% endfor %}
</div>
{% endif %}

{% if design.reuse %}
<h3>已有能力复用</h3>
<ul class="plain-list">{% for item in design.reuse %}<li>{{ item }}</li>{% endfor %}</ul>
{% endif %}


{% if detail %}
{{ heading("functions", "功能详细设计") }}
{% set shown = namespace(ids=[]) %}
<nav>{% for f in detail.features %}<a href="#feature-{{ loop.index }}">{{ loop.index }} · {{ f.name }}</a>{% endfor %}</nav>
{% for f in detail.features %}
<section class="spec" id="feature-{{ loop.index }}">
  <div class="card-head"><strong>{{ loop.index }} · {{ f.name }}</strong>
  {% for key in f.decision_ids %}<a class="tag tag-id" href="#decision-{{ key }}">{{ key }} 设计依据</a>{% endfor %}</div>
  {% for title, entries in feature_sections(f) %}
    {% if loop.index <= 2 %}<p class="kv"><span>{{ title }}</span>{{ entries[0] }}</p>
    {% elif loop.index == 3 %}<h3>{{ title }}</h3><ol class="plain-list">{% for text in entries %}<li>{{ text }}</li>{% endfor %}</ol>
    {% else %}{{ group(title, entries) }}{% endif %}
  {% endfor %}
  {% for key in f.decision_ids %}
    {% if key not in shown.ids %}
      {% set shown.ids = shown.ids + [key] %}
      {{ rationale(decisions[key]) }}
    {% endif %}
  {% endfor %}
</section>
{% endfor %}

{{ heading("changes", "计划改动文件") }}
<table class="changes"><thead><tr><th>动作</th><th>文件</th><th>具体变动</th></tr></thead><tbody>
{% for file in detail.files %}<tr><td data-field="动作">{{ file.action }}</td><td data-field="文件"><code>{{ file.path }}</code></td><td data-field="具体变动">{{ file.purpose }}</td></tr>{% endfor %}
</tbody></table>

{% if detail.contracts %}
{{ heading("interfaces", "接口契约") }}
{% for c in detail.contracts %}
<section class="spec"><code>{{ c.name }}</code>
{% for title, entries in contract_sections(c) %}{{ group(title, entries) }}{% endfor %}
</section>
{% endfor %}

{% endif %}
{{ heading("data", "数据模型与数据库变更") }}
<ul class="plain-list">{% for text in detail.data %}<li>{{ text }}</li>{% endfor %}</ul>

{% else %}
{{ heading("choices", "设计依据") }}
{% for d in design.decisions %}{{ rationale(d) }}{% endfor %}
{% endif %}
{% if not detail and (data.planned_files or data.must_preserve) %}
<h2>改动范围与必须保持的行为</h2>
<div class="split">
  {% if data.planned_files %}
  <div class="panel">
    <h3>计划改动文件</h3>
    <ul>{% for f in data.planned_files %}<li><code>{{ f }}</code></li>{% endfor %}</ul>
  </div>
  {% endif %}
  {% if data.must_preserve %}
  <div class="panel preserve">
    <h3>必须保持的行为</h3>
    <ul>{% for item in data.must_preserve %}<li>{{ item }}</li>{% endfor %}</ul>
  </div>
  {% endif %}
</div>
{% endif %}

{% if design.safeguards or data.risk_tags %}
{{ heading('safety', '安全与专项设计') }}
{% if data.risk_tags %}<div class="tags">{% for tag in data.risk_tags %}<span class="tag">{{ labels.get(tag, tag) }}</span>{% endfor %}</div>{% endif %}
<ol class="grid-list">
  {% for s in design.safeguards %}
  <li><strong>{{ labels.get(s.topic, s.topic) }}</strong><div>{{ s.action }}</div></li>
  {% endfor %}
</ol>
{% endif %}

{% if design.steps %}
{{ heading('steps', '实施步骤与验证方法') }}
<ol class="step-list">
  {% for step in design.steps %}
  <li>
    <div class="step-num">{{ loop.index }}</div>
    <div>
      <div><strong>{{ step.action }}</strong></div>
      {% if step.verify %}<div class="verify"><b>验证方式</b>{{ step.verify }}</div>{% endif %}
    </div>
  </li>
  {% endfor %}
</ol>
{% endif %}

{% if not data.quality_checks and data.get('quality_gap_reason') %}<aside>验收限制 · {{ data.quality_gap_reason }}</aside>{% endif %}
{% if data.quality_checks %}
{{ heading('checks', '验收场景与预期结果') }}
<table>
  <thead><tr><th>编号</th><th>仓库与对象</th><th>场景</th><th>预期结果</th></tr></thead>
  <tbody>
    {% for c in data.quality_checks %}
    <tr id="case-{{ c.check_id }}">
      <td data-field="编号"><code>{{ c.check_id }}</code></td>
      <td data-field="仓库与对象"><code>{{ c.repo }}</code><span class="sub">{{ c.subject }}</span></td>
      <td data-field="场景">{{ c.scenario }}</td>
      <td data-field="预期结果">{{ c.expected }}</td>
    </tr>
    {% endfor %}
  </tbody>
</table>
{% endif %}

{% if detail %}
{{ heading('release', '部署配置与回退') }}
<ul class="plain-list">{% for text in detail.operations %}<li>{{ text }}</li>{% endfor %}</ul>
{% endif %}

{% if design.gaps %}
{{ heading("pending", "待核实事项") }}
<ul class="plain-list">{% for g in design.gaps %}<li>{{ g }}</li>{% endfor %}</ul>
{% endif %}
{% endset %}
<nav class="contents" aria-label="设计目录">
{% for key, title in toc.entries %}<a href="#{{ key }}">{{ title }}</a>{% endfor %}
</nav>
{{ chapters }}
<footer>
  本文档中的验证方式与验收场景仅表达设计预期，不代表已执行测试；待核实事项与边界风险需在实施与验证阶段逐项核对。<br>
  技术设计 · {{ story_key }} · {{ track }}　/　设计批次 {{ execution_id }}
</footer>
</main></body></html>""")


def render(value, *, title, story_key, track, execution_id) -> str:
    design = value["design"]
    return _TEMPLATE.render(
        feature_sections=feature_sections, contract_sections=contract_sections,
        data=value, labels=LABELS,
        design=design, decisions={d["id"]: d for d in design["decisions"]},
        change_kind_label=CHANGE_KINDS.get(value["change_kind"], value["change_kind"]),
        title=title,
        story_key=story_key,
        track=track,
        execution_id=execution_id,
    )
