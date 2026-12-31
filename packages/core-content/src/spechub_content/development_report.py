"""Script-free, portable development implementation and self-check record."""
from jinja2 import Environment, StrictUndefined

_TEMPLATE = Environment(
    autoescape=True, undefined=StrictUndefined, trim_blocks=True, lstrip_blocks=True
).from_string("""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ title }} · {{ document_name }}</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f3f5f8;color:#172b40;font:15px/1.7 system-ui,"PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
main{max-width:940px;margin:auto;background:#fff;padding:clamp(20px,5vw,56px)}
header{border-top:4px solid #10645c;padding-top:20px}
header>div,footer{font-size:13px;color:#506378}
header b{color:#10645c;letter-spacing:2px;margin-right:10px}
h1{font-size:clamp(23px,4vw,32px);line-height:1.38;margin:14px 0 8px}
h2{font-size:19px;margin:30px 0 12px;padding-bottom:6px;border-bottom:1px solid #e6ecf2;scroll-margin-top:16px}
h3{font-size:15px;margin:0 0 8px;color:#116861}
.contents{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,235px),1fr));gap:6px 16px;margin:18px 0 8px;padding:16px 18px;background:#f2f7f7;border-radius:8px}
.contents a{font-size:14px;color:#10645c;font-weight:600;text-decoration:none}
.contents a:hover{text-decoration:underline;text-underline-offset:4px}
section:target>h2{color:#10645c;border-bottom-color:#10645c}
.block{margin:14px 0 18px}
.block.titled{border-left:3px solid #a5cdc6;padding:4px 0 4px 16px}
.lines{margin:0;padding-left:20px}
.lines li{padding:3px 0;white-space:pre-line}
table{border-collapse:collapse;width:100%;text-align:left;font-size:14px;margin-top:8px}
th,td{vertical-align:top;padding:10px 12px;border-bottom:1px solid #dee5ed;white-space:pre-line;overflow-wrap:anywhere}
th{background:#edf3f6;font-weight:600;white-space:nowrap}
footer{border-top:1px solid #dee5ed;margin-top:34px;padding-top:14px;line-height:1.8}
@media(max-width:640px){
  .block.titled{padding-left:12px}
  thead{display:none}
  tr,td{display:block}
  tr{border-top:1px solid #dee5ed;padding:9px 0}
  td{padding:3px 0;border:0}
  td:before{content:attr(data-field);color:#53647a;font-weight:600;margin-right:8px}
}
@media print{
  .contents{display:none}
  body{background:#fff}
  main{padding:0;max-width:none}
  .block,tr,li{break-inside:avoid}
  h2,h3{break-after:avoid}
}
</style></head>
<body><main>
<header>
  <div><b>{{ document_name }}</b>{{ story_key }} · {{ track }}</div>
  <h1>{{ title }}</h1>
</header>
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
    {% set bcols = block.get("columns") %}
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
<footer>{{ document_name }} · {{ story_key }} · {{ track }}　/　执行批次 {{ execution_id }}</footer>
</main></body></html>""")


def render(*, title: str, story_key: str, track: str, execution_id: str, sections: list[dict],
           document_name: str = "开发实施与自检记录") -> str:
    return _TEMPLATE.render(
        document_name=document_name, title=title,
        story_key=story_key,
        track=track,
        execution_id=execution_id,
        sections=sections,
    )
