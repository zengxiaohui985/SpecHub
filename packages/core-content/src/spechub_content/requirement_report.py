"""Script-free, portable document compiled from the validated receipt."""
from jinja2 import Environment, StrictUndefined

from .requirements import Analysis, TOPICS, source_hash

ISSUES = {"question": "业务待定", "conflict": "材料冲突", "missing": "材料缺失", "investigate": "设计核实"}

_TEMPLATE = Environment(autoescape=True, undefined=StrictUndefined).from_string("""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} · 需求分析</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f8;color:#172b40;font:15px/1.7 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
main{max-width:940px;margin:auto;background:white;padding:clamp(20px,5vw,56px)}
header{border-top:4px solid #10645c;padding-top:20px}header>div,footer,.meta{font-size:13px;color:#506378}
header b{color:#10645c;letter-spacing:2px;margin-right:12px}h1{font-size:clamp(23px,4vw,32px);line-height:1.4;margin:14px 0 8px}
p{margin:5px 0}header p{font-size:17px}h2{font-size:19px;margin:28px 0 12px}small{font-size:13px;color:#546780;font-weight:500;margin-left:8px}
ol{list-style:none;margin:0;padding:0}li{display:grid;grid-template-columns:76px 1fr;gap:12px;padding:14px 0;border-top:1px solid #dee5ed}
code{font:600 13px/1.6 ui-monospace,monospace;color:#116861}aside{margin-top:22px;padding:1px 20px 8px;background:#fff8ec;border-radius:10px}
aside h2{margin:14px 0 0;font-size:17px;color:#764612}aside li{border-color:#edddc5}aside li:first-child{border:0}
aside span{font-size:13px;font-weight:600;color:#865010}blockquote{font-size:14px;color:#546780;margin:5px 0 0;border-left:3px solid #d1dee5;padding-left:12px;white-space:pre-wrap}
table{border-collapse:collapse;width:100%;text-align:left;font-size:14px}th,td{vertical-align:top;padding:12px;border-bottom:1px solid #dee5ed}th{background:#edf3f6}
td:first-child{width:14%}td:last-child{width:17%}em{font-style:normal;color:#925800;font-weight:600}
footer{border-top:1px solid #dee5ed;margin-top:32px;padding-top:14px}
@media(max-width:600px){thead{display:none}tr,td{display:block}tr{border-top:1px solid #dee5ed;padding:9px 0}td,td:first-child,td:last-child{width:auto;padding:3px 0;border:0}td:before{content:attr(data-field);color:#53647a;margin-right:8px}li{grid-template-columns:1fr;gap:4px}}
@media print{main{padding:0}li,tr{break-inside:avoid}h2{break-after:avoid}}
</style></head>
<body><main>
<header><div><b>需求分析</b>{{ story_key }} · {{ track }}</div><h1>{{ title }}</h1>
<p>{{ data.goal }}</p><p class="meta">{{ data.rules|length }} 条业务规则　·　{{ data.scenarios|length }} 个验收场景　·　{{ data.issues|length }} 项待核实</p></header>
{% if data.issues %}<aside><h2>需要核实的事项</h2><ol>
{% for q in data.issues %}<li><span>{{ labels[q.kind] }}</span><div><strong>{{ q.question }}</strong><p>{{ q.impact }}</p></div></li>{% endfor %}
</ol></aside>{% endif %}
<h2>业务规则与保留行为<small>引文来自本轮需求原文</small></h2>
<ol>{% for rule in data.rules %}<li><code>{{ rule.id }}</code><div>
<strong>{% if rule.kind == 'preserve' %}保持不变 · {% endif %}{{ rule.text }}</strong>
<blockquote>{{ rule.quote }}</blockquote></div></li>{% endfor %}</ol>
<h2>验收场景</h2>
<table><thead><tr><th>规则</th><th>条件与操作</th><th>预期结果</th><th>依据</th></tr></thead><tbody>
{% for s in data.scenarios %}<tr><td data-field="规则"><code>{{ s.rule_id }}</code></td><td data-field="操作">{{ s.when }}</td>
<td data-field="预期">{{ s.expected }}</td><td data-field="依据">{% if s.basis == 'explicit' %}原文{% else %}<em>推导待核</em>{% endif %}</td></tr>{% endfor %}
</tbody></table>
{% if data.excluded %}<h2>已排除的调查方向</h2>{% for key, reason in data.excluded.items() %}<p><b>{{ topics[key][1] }}</b> · {{ reason }}</p>{% endfor %}{% endif %}
<footer>验收场景表达预期，不代表已执行测试。推导和待核实事项需结合后续决定核对。<br>
原文 req.md · {{ sha[:12] }}　/　分析批次 {{ execution_id }}</footer>
</main></body></html>""")


def render(value, *, title, story_key, track, source, execution_id):
    return _TEMPLATE.render(data=Analysis.model_validate(value), labels=ISSUES, topics=TOPICS,
                            title=title, story_key=story_key, track=track,
                            sha=source_hash(source), execution_id=execution_id)
