"""Script-free, portable HTML report for code review and SQL review records."""
from jinja2 import Environment, StrictUndefined

_TEMPLATE = Environment(
    autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True
).from_string("""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} · {{ report_name }}</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f3f5f9;color:#16273b;font:15px/1.7 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere;word-break:break-word}
main{max-width:940px;margin:auto;background:#fff;padding:clamp(20px,5vw,56px)}
header{border-top:4px solid #1d4375;padding-top:20px}
header>div,footer{font-size:13px;color:#4d6075}
header b{color:#1d4375;letter-spacing:2px;margin-right:10px}
h1{font-size:clamp(23px,4vw,32px);line-height:1.38;margin:14px 0 8px;color:#102238}
h2{font-size:19px;margin:30px 0 12px;padding-bottom:6px;border-bottom:1px solid #dfe7f1;color:#132a46;scroll-margin-top:16px}
h3{font-size:15px;margin:0 0 8px;color:#1d4375;overflow-wrap:anywhere;word-break:break-word}
.source-note{margin:16px 0 6px;padding:12px 16px;background:#f4f7fc;border:1px solid #d4e0f0;border-left:3px solid #1d4375;border-radius:6px;font-size:14px;color:#2c425c;white-space:pre-line;overflow-wrap:anywhere;word-break:break-word}
.source-note strong{display:inline-block;margin-right:8px;color:#1d4375}
.contents{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,235px),1fr));gap:6px 16px;margin:18px 0 8px;padding:16px 18px;background:#f0f4fa;border-radius:8px}
.contents a{font-size:14px;color:#1d4375;font-weight:600;text-decoration:none}
.contents a:hover{text-decoration:underline;text-underline-offset:4px}
section:target>h2{color:#1d4375;border-bottom-color:#1d4375}
.block{margin:14px 0 18px}
.block.titled{border-left:3px solid #9cb5d6;padding:4px 0 4px 16px}
.lines{margin:0;padding-left:20px}
.lines li{padding:3px 0;white-space:pre-line;overflow-wrap:anywhere;word-break:break-word}
table{border-collapse:collapse;width:100%;text-align:left;font-size:14px;margin-top:8px;font-variant-numeric:tabular-nums}
th,td{vertical-align:top;padding:10px 12px;border-bottom:1px solid #dce4ef;white-space:pre-line;overflow-wrap:anywhere;word-break:break-word}
th:first-child,td:first-child{min-width:6em}thead th:first-child:nth-last-child(2){width:22%}
th{background:#ebf1f8;color:#163154;font-weight:600;white-space:nowrap}
footer{border-top:1px solid #dce4ef;margin-top:34px;padding-top:14px;line-height:1.8}
@media(max-width:640px){
  .block.titled{padding-left:12px}
  thead{display:none}
  td:first-child{min-width:0}
  tr,td{display:block}
  tr{border-top:1px solid #dce4ef;padding:9px 0}
  td{padding:3px 0;border:0}
  td:before{content:attr(data-field);color:#4d6075;font-weight:600;margin-right:8px}
}
@media print{
  .contents{display:none}
  body{background:#fff}
  main{padding:0;max-width:none}
  .block,.source-note,tr,li{break-inside:avoid}
  h2,h3{break-after:avoid}
}
</style></head>
<body><main>
<header>
  <div><b>{{ report_name }}</b>{{ story_key }} · {{ track }}</div>
  <h1>{{ title }}</h1>
</header>
{% if note and note.strip() %}
<aside class="source-note" aria-label="材料来源说明"><strong>材料来源说明</strong>{{ note.strip() }}</aside>
{% endif %}
{% if sections %}
<nav class="contents" aria-label="章节目录">
  {% for sec in sections %}
  <a href="#section-{{ loop.index }}">{{ loop.index }}. {{ sec["title"] }}</a>
  {% endfor %}
</nav>
{% endif %}
{% for sec in sections %}
<section id="section-{{ loop.index }}">
  <h2>{{ loop.index }}. {{ sec["title"] }}</h2>
  {% for block in sec["blocks"] %}
    {% set btitle = block.get("title") %}
    {% set blines = block.get("lines") %}
    {% set bcols = block.get("columns") or block.get("headers") %}
    {% set brows = block.get("rows", []) %}
    {% if btitle or blines or bcols %}
    <div class="block{% if btitle %} titled{% endif %}">
      {% if btitle %}<h3>{{ btitle }}</h3>{% endif %}
      {% if blines %}
      <ul class="lines">{% for line in blines %}<li>{{ line }}</li>{% endfor %}</ul>
      {% endif %}
      {% if bcols %}
      <table>
        <thead><tr>{% for col in bcols %}<th>{{ col }}</th>{% endfor %}</tr></thead>
        <tbody>
          {% for row in brows %}
          <tr>{% for cell in row %}<td data-field="{{ bcols[loop.index0] if loop.index0 < bcols|length else '' }}">{{ cell }}</td>{% endfor %}</tr>
          {% endfor %}
        </tbody>
      </table>
      {% endif %}
    </div>
    {% endif %}
  {% endfor %}
</section>
{% endfor %}
<footer>{{ report_name }} · {{ story_key }} · {{ track }}　/　执行批次 {{ execution_id }}</footer>
</main></body></html>""")


def render(
    *,
    title: str,
    story_key: str,
    track: str,
    execution_id: str,
    sections: list[dict],
    report_name: str = "代码评审报告",
    note: str = "",
) -> str:
    return _TEMPLATE.render(
        title=title,
        story_key=story_key,
        track=track,
        execution_id=execution_id,
        sections=sections,
        report_name=report_name,
        note=note,
    )
