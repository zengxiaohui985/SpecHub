"""Embedded lightweight Web Team Board (`/board`) with Live Trace & Observability Metrics, plus `/admin` console."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

web_router = APIRouter()

_BOARD_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SpecHub 团队协同看板与可观测监控</title>
<style>
:root{--bg:#f6f8fa;--card:#fff;--bd:#d0d7de;--fg:#1f2328;--sub:#57606a;--blue:#0969da;--green:#1a7f37;--amber:#9a6700;--red:#cf222e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;font-size:14px}
header{background:var(--card);border-bottom:1px solid var(--bd);padding:12px 24px;display:flex;justify-content:space-between;align-items:center;position:sticky;top:0;z-index:10}
.brand{font-weight:700;font-size:17px}.tabs{display:flex;align-items:center;gap:6px}
.tabs button,.btn{border:1px solid var(--bd);background:var(--card);padding:6px 12px;border-radius:6px;cursor:pointer;font-size:13px;color:var(--fg);text-decoration:none}
.tabs button.active{background:#ddf4ff;border-color:#54aeff;color:var(--blue);font-weight:600}
main{max-width:1240px;margin:20px auto;padding:0 20px 40px}
.story-card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:16px 18px;margin-bottom:14px}
.story-hdr{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;flex-wrap:wrap;gap:8px}
.badge{display:inline-block;padding:2px 8px;border-radius:99px;font-size:12px;font-weight:600;background:#eaeef2;color:var(--sub);margin-left:4px}
.b-ok{background:#dafbe1;color:var(--green)}.b-warn{background:#fff8c5;color:var(--amber)}.b-info{background:#ddf4ff;color:var(--blue)}.b-err{background:#ffebe9;color:var(--red)}
.track-row{display:flex;justify-content:space-between;align-items:center;padding:10px 12px;background:var(--bg);border:1px solid var(--bd);border-radius:8px;margin-top:8px;flex-wrap:wrap;gap:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:18px}
.stat{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:14px 16px}
.stat .lbl{font-size:12px;color:var(--sub)}.stat .num{font-size:22px;font-weight:700;margin-top:6px}.stat .sub{font-size:12px;color:var(--sub);margin-top:4px}
.section{margin-top:20px}.section h3{margin:0 0 10px;font-size:15px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--bd);border-radius:8px;overflow:hidden}
th,td{text-align:left;padding:9px 11px;border-bottom:1px solid #eaeef2;font-size:13px;vertical-align:top}
th{background:#f6f8fa;font-weight:600;color:var(--sub)}
.empty{color:var(--sub);padding:14px;background:var(--card);border:1px solid var(--bd);border-radius:8px}
.drawer-bg{position:fixed;inset:0;background:rgba(0,0,0,.35);display:none;justify-content:flex-end;z-index:50}
.drawer{width:min(760px,95vw);background:#fff;height:100%;overflow:auto;padding:20px 24px;box-shadow:-4px 0 24px rgba(0,0,0,.15)}
.drawer-hdr{display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--bd);padding-bottom:12px;margin-bottom:16px}
.tl-item{border-left:3px solid #d0d7de;padding:6px 12px;margin:8px 0;background:#fafbfc;border-radius:0 6px 6px 0}
.tl-item.err{border-left-color:var(--red);background:#fff8f7}.tl-item.warn{border-left-color:var(--amber);background:#fffdf2}.tl-item.ok{border-left-color:var(--green)}
code{background:#eff1f3;padding:1px 5px;border-radius:4px;font-size:12px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px}
</style>
</head>
<body>
<header>
  <div class="brand">SpecHub · 团队协同看板 &amp; 平台监控</div>
  <div class="tabs">
    <button id="tab-board" class="active" onclick="switchTab('board')">Story 双端视图</button>
    <button id="tab-metrics" onclick="switchTab('metrics')">平台监控与调优度量</button>
    <label style="font-size:12px;color:var(--sub);margin:0 8px"><input type="checkbox" id="auto-refresh" checked> 每 10s 自动刷新</label>
    <button onclick="refreshCurrent()">立即刷新</button>
    <a class="btn" href="/admin">/admin 成员与 Key</a>
  </div>
</header>
<main>
  <div id="view-board">加载中...</div>
  <div id="view-metrics" style="display:none"></div>
</main>

<div id="trace-bg" class="drawer-bg" onclick="if(event.target===this) closeTrace()">
  <div class="drawer">
    <div class="drawer-hdr">
      <div><b id="trace-title">执行追踪 Trace</b></div>
      <div>
        <button class="btn" onclick="reloadTrace()">刷新</button>
        <button class="btn" onclick="closeTrace()">关闭</button>
      </div>
    </div>
    <div id="trace-body">加载中...</div>
  </div>
</div>

<script>
let currentTab = 'board';
let activeTraceTrackId = null;

function esc(s){
  return String(s??'').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function fmtTs(iso){
  if(!iso) return '-';
  const d = new Date(iso);
  if(Number.isNaN(d.getTime())) return iso.replace('T',' ').slice(0,19);
  const pad = n => String(n).padStart(2,'0');
  return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}
async function api(path, opts={}){
  const key = localStorage.getItem('spechub_key') || '';
  const headers = {'Content-Type':'application/json', ...(key ? {'Authorization':'Bearer '+key} : {})};
  const r = await fetch(path, {...opts, headers});
  return r.json();
}
function switchTab(t){
  currentTab = t;
  document.getElementById('tab-board').classList.toggle('active', t==='board');
  document.getElementById('tab-metrics').classList.toggle('active', t==='metrics');
  document.getElementById('view-board').style.display = t==='board' ? 'block' : 'none';
  document.getElementById('view-metrics').style.display = t==='metrics' ? 'block' : 'none';
  refreshCurrent();
}
function refreshCurrent(){
  if(currentTab==='board') loadBoard(); else loadMetrics();
  if(activeTraceTrackId) reloadTrace();
}

async function loadBoard(){
  const res = await api('/api/v1/board/stories');
  const box = document.getElementById('view-board');
  if(!res.ok){ box.innerHTML = '<div class="empty">加载失败：'+esc(res.message)+'</div>'; return; }
  if(!res.data.length){ box.innerHTML = '<div class="empty">暂无进行中的 Story，在 OpenCode / Codex 中调用 task_init 后此处自动实时展示。</div>'; return; }
  box.innerHTML = res.data.map(s => `
    <div class="story-card">
      <div class="story-hdr">
        <div><b>${esc(s.story_key)}</b> · ${esc(s.title)}
          <span class="badge ${s.req_status==='confirmed'?'b-ok':'b-warn'}">需求: ${esc(s.req_status)}</span>
          <span class="badge b-info">接口契约: ${esc(s.api_contract_status)} (v${s.api_contract_version})</span>
        </div>
        <span class="badge">${esc(s.status)}</span>
      </div>
      ${s.tracks.map(t => `
        <div class="track-row">
          <div>
            <b>[${esc(t.track_key)}]</b> 阶段: <code>${esc(t.current_stage)}</code>
            ${t.rework_count ? `<span class="badge b-warn">返工 ${t.rework_count}</span>` : ''}
            ${t.contract_drift_pending ? `<span class="badge b-warn">契约变更待前端对齐</span>` : ''}
            <span class="badge ${t.status==='completed'?'b-ok':(t.status==='blocked'?'b-err':'')}">${esc(t.status)}</span>
          </div>
          <div>
            ${(t.mr_links||[]).map(m => `<a class="btn" href="${esc(m.url)}" target="_blank">PR/MR #${esc(m.mr_iid)}</a>`).join(' ')}
            <button class="btn" onclick="openTrace('${esc(t.track_id)}', '${esc(s.story_key)} / ${esc(t.track_key)}')">查看执行追踪 Trace</button>
          </div>
        </div>
      `).join('')}
    </div>
  `).join('');
}

async function openTrace(trackId, title){
  activeTraceTrackId = trackId;
  document.getElementById('trace-title').textContent = '执行追踪 Trace · ' + title;
  document.getElementById('trace-bg').style.display = 'flex';
  await reloadTrace();
}
function closeTrace(){
  activeTraceTrackId = null;
  document.getElementById('trace-bg').style.display = 'none';
}
async function reloadTrace(){
  if(!activeTraceTrackId) return;
  const res = await api('/api/v1/tracks/' + activeTraceTrackId + '/trace');
  const body = document.getElementById('trace-body');
  if(!res.ok){ body.innerHTML = '<div class="empty">加载失败：'+esc(res.message)+'</div>'; return; }
  const d = res.data;
  body.innerHTML = `
    <div style="margin-bottom:14px">
      阶段 <code>${esc(d.current_stage)}</code> · 状态 <span class="badge ${d.status==='blocked'?'b-err':'b-info'}">${esc(d.status)}</span>
      · 返工 <b>${d.rework_count}</b> 次 · 连续失败 <b>${d.consecutive_fail_count}</b> 次
    </div>
    <h4>子角色执行记录 (Runs)</h4>
    ${d.runs.length ? `<table><tr><th>角色</th><th>模型</th><th>状态</th><th>Token (In/Out/Cache)</th><th>耗时</th><th>来源</th></tr>
      ${d.runs.map(r => `<tr>
        <td><b>${esc(r.role)}</b><div class="mono" style="color:var(--sub)">${esc(r.execution_id)}</div></td>
        <td>${esc(r.model_name)}</td>
        <td><span class="badge ${r.status==='succeeded'?'b-ok':(r.status==='failed'?'b-err':'b-info')}">${esc(r.status)}</span></td>
        <td class="mono"><b>${r.total_tokens.toLocaleString()}</b> (${r.input_tokens}/${r.output_tokens}/${r.cached_tokens})</td>
        <td>${r.duration_ms!=null ? (r.duration_ms/1000).toFixed(1)+'s' : '-'}</td>
        <td><code>${esc(r.usage_source)}</code></td>
      </tr>`).join('')}
    </table>` : '<div class="empty">暂无 Run 记录</div>'}

    <h4 style="margin-top:18px">确认门禁记录 (Gates)</h4>
    ${d.gates.length ? `<table><tr><th>门禁</th><th>结果</th><th>渠道</th><th>等待耗时</th><th>备注</th></tr>
      ${d.gates.map(g => `<tr>
        <td><code>${esc(g.gate_type)}</code></td>
        <td><span class="badge ${g.decision==='approve'?'b-ok':(g.decision==='reject'?'b-err':'b-warn')}">${esc(g.decision||g.status)}</span></td>
        <td>${esc(g.channel||'-')}</td>
        <td>${g.wait_ms!=null ? (g.wait_ms/1000).toFixed(1)+'s' : '-'}</td>
        <td>${esc(g.comment||g.summary||'')}</td>
      </tr>`).join('')}
    </table>` : '<div class="empty">暂无门禁记录</div>'}

    <h4 style="margin-top:18px">实时事件与工具调用流水 (最新在前)</h4>
    ${d.timeline.length ? d.timeline.map(it => {
      const cls = it.status==='error'||it.status==='forbidden' ? 'err' : (it.status==='warn'?'warn':(it.status==='ok'?'ok':''));
      return `<div class="tl-item ${cls}">
        <div style="display:flex;justify-content:space-between">
          <div>
            <span class="badge">${it.kind==='tool_call'?'MCP工具':'事件'}</span>
            <b>${esc(it.title)}</b> · 角色 <code>${esc(it.actor)}</code>
            ${it.error_code ? `<span class="badge b-err">${esc(it.error_code)}</span>` : ''}
            ${it.duration_ms!=null ? `<span style="color:var(--sub);font-size:12px"> ${it.duration_ms}ms</span>` : ''}
          </div>
          <span class="mono" style="color:var(--sub)">${fmtTs(it.ts)}</span>
        </div>
        ${it.detail && Object.keys(it.detail).length ? `<div class="mono" style="margin-top:4px;color:var(--sub);word-break:break-all">${esc(JSON.stringify(it.detail))}</div>` : ''}
      </div>`;
    }).join('') : '<div class="empty">暂无流水</div>'}
  `;
}

async function loadMetrics(){
  const res = await api('/api/v1/metrics/overview');
  const box = document.getElementById('view-metrics');
  if(!res.ok){ box.innerHTML = '<div class="empty">加载失败：'+esc(res.message)+'</div>'; return; }
  const d = res.data;
  const pct = v => (v*100).toFixed(1) + '%';

  box.innerHTML = `
    <div class="grid">
      <div class="stat"><div class="lbl">Story / 交付流</div><div class="num">${d.total_stories} / ${d.total_tracks}</div><div class="sub">进行中 ${d.active_tracks} · 熔断 ${d.blocked_tracks} · 完成 ${d.completed_tracks}</div></div>
      <div class="stat"><div class="lbl">一次评审通过率</div><div class="num">${d.first_pass_rate!==null ? pct(d.first_pass_rate) : '-'}</div><div class="sub">已完成 Track 中 0 返工占比</div></div>
      <div class="stat"><div class="lbl">累计消耗总 Token</div><div class="num">${(d.total_tokens||0).toLocaleString()}</div><div class="sub">Prompt 缓存命中率 ${pct(d.cache_hit_rate||0)}</div></div>
      <div class="stat"><div class="lbl">MCP 工具异常率</div><div class="num" style="color:${d.tool_error_count?'var(--red)':'var(--green)'}">${pct(d.tool_error_rate||0)}</div><div class="sub">总调用 ${d.total_tool_calls} · 异常/拦截 ${d.tool_error_count}</div></div>
      <div class="stat"><div class="lbl">规范人工豁免数</div><div class="num">${d.exempted_findings||0}</div><div class="sub">用于反哺降低 Linter 误报</div></div>
    </div>

    <div class="section">
      <h3>1. 模型耗时与 Token 成本对比</h3>
      ${(d.models||[]).length ? `<table><tr><th>模型</th><th>执行次数</th><th>Input</th><th>Output</th><th>Cache</th><th>缓存命中</th><th>总 Token</th><th>总耗时(s)</th><th>均耗(s)</th></tr>
        ${d.models.map(m=>`<tr><td><b>${esc(m.model_name)}</b></td><td>${m.runs}</td><td>${m.input_tokens.toLocaleString()}</td><td>${m.output_tokens.toLocaleString()}</td><td>${m.cached_tokens.toLocaleString()}</td><td>${pct(m.cache_hit_rate||0)}</td><td><b>${m.total_tokens.toLocaleString()}</b></td><td>${(m.ai_duration_ms/1000).toFixed(1)}</td><td>${(m.avg_duration_ms/1000).toFixed(1)}</td></tr>`).join('')}
      </table>` : '<div class="empty">暂无模型执行数据</div>'}
    </div>

    <div class="section">
      <h3>2. 各角色阶段性能、Token 与停下问人次数</h3>
      ${(d.roles||[]).length ? `<table><tr><th>角色</th><th>总次数</th><th>成功 / 失败 / 在途</th><th>总 Token</th><th>均耗 Token</th><th>均耗时(s)</th><th>主动问人 (need_human)</th></tr>
        ${d.roles.map(r=>`<tr><td><b>${esc(r.role)}</b></td><td>${r.runs}</td><td>${r.succeeded} / <span style="color:${r.failed?'var(--red)':'inherit'}">${r.failed}</span> / ${r.in_flight}</td><td>${r.total_tokens.toLocaleString()}</td><td>${r.avg_tokens.toLocaleString()}</td><td>${(r.avg_duration_ms/1000).toFixed(1)}</td><td>${r.need_human_count}</td></tr>`).join('')}
      </table>` : '<div class="empty">暂无角色执行数据</div>'}
    </div>

    <div class="section">
      <h3>3. MCP 工具调用热力榜与错误码排行（定位 Prompt / 工具签名瓶颈）</h3>
      ${(d.tools||[]).length ? `<table><tr><th>工具名</th><th>调用次数</th><th>异常/拦截</th><th>异常率</th><th>均耗时(ms)</th><th>P95 耗时(ms)</th></tr>
        ${d.tools.map(t=>`<tr><td><code>${esc(t.tool_name)}</code></td><td>${t.calls}</td><td style="color:${t.errors?'var(--red)':'inherit'}"><b>${t.errors}</b></td><td>${pct(t.error_rate)}</td><td>${t.avg_ms}</td><td>${t.p95_ms}</td></tr>`).join('')}
      </table>` : '<div class="empty">暂无工具调用数据</div>'}
    </div>

    <div class="section">
      <h3>4. 高频错误码 Top 排行 &amp; 最近异常流水</h3>
      ${(d.error_codes||[]).length ? `<table><tr><th>错误码</th><th>次数</th><th>涉及工具</th><th>涉及角色</th><th>最近报错信息</th></tr>
        ${d.error_codes.map(e=>`<tr><td><span class="badge b-err">${esc(e.error_code)}</span></td><td><b>${e.count}</b></td><td>${e.tools.map(x=>'<code>'+esc(x)+'</code>').join(' ')}</td><td>${esc(e.roles.join(', '))}</td><td class="mono">${esc(e.last_message)}</td></tr>`).join('')}
      </table>` : '<div class="empty">当前零异常记录 🎉</div>'}
      ${(d.recent_errors||[]).length ? `<div style="margin-top:10px"><table><tr><th>时间</th><th>角色</th><th>工具</th><th>错误码</th><th>详情</th></tr>
        ${d.recent_errors.map(e=>`<tr><td class="mono">${fmtTs(e.created_at)}</td><td><code>${esc(e.role)}</code></td><td><code>${esc(e.tool_name)}</code></td><td><span class="badge b-err">${esc(e.error_code)}</span></td><td class="mono">${esc(e.message)}</td></tr>`).join('')}
      </table></div>` : ''}
    </div>

    <div class="section">
      <h3>5. 确认门禁决策统计 &amp; 规范规则误报豁免率</h3>
      ${(d.gates||[]).length ? `<table><tr><th>门禁类型</th><th>总计</th><th>通过</th><th>驳回</th><th>微调 (tweak)</th><th>待确认</th><th>人均等待(s)</th></tr>
        ${d.gates.map(g=>`<tr><td><code>${esc(g.gate_type)}</code></td><td>${g.total}</td><td>${g.approve}</td><td>${g.reject}</td><td>${g.tweak}</td><td>${g.pending}</td><td>${g.avg_wait_s}</td></tr>`).join('')}
      </table>` : '<div class="empty">暂无门禁决策记录</div>'}
      ${(d.rules_summary||[]).length ? `<div style="margin-top:10px"><table><tr><th>规则编码</th><th>总命中</th><th>未修复</th><th>已修复</th><th>人工豁免</th><th>豁免率(误报参考)</th></tr>
        ${d.rules_summary.map(r=>`<tr><td><code>${esc(r.rule_code)}</code></td><td>${r.total}</td><td>${r.open}</td><td>${r.fixed}</td><td>${r.exempted}</td><td><b>${pct(r.exemption_rate)}</b></td></tr>`).join('')}
      </table></div>` : ''}
    </div>
  `;
}

setInterval(() => {
  if(document.getElementById('auto-refresh').checked) refreshCurrent();
}, 10000);
loadBoard();
</script>
</body></html>
"""

_ADMIN_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><title>SpecHub 管理控制台</title>
<style>
body{margin:0;background:#f6f8fa;color:#1f2328;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;font-size:14px}
header{background:#fff;border-bottom:1px solid #d0d7de;padding:12px 24px;display:flex;justify-content:space-between}
main{max-width:980px;margin:24px auto;padding:0 20px}
.box{background:#fff;border:1px solid #d0d7de;border-radius:10px;padding:18px;margin-bottom:16px}
input,button{padding:7px 12px;border:1px solid #d0d7de;border-radius:6px;font-size:13px}
button{background:#0969da;color:#fff;border:none;cursor:pointer}
table{width:100%;border-collapse:collapse}th,td{padding:10px;border-bottom:1px solid #eaeef2;text-align:left}
</style></head>
<body>
<header><b>SpecHub · /admin 成员与 Key 管理控制台</b><a href="/board">← 返回团队看板与监控</a></header>
<main>
  <div class="box">
    <h3 style="margin-top:0">颁发新成员 Key（仅在创建时显示一次明文）</h3>
    <input id="uname" placeholder="工号/账号 (如 zhangsan)">
    <input id="dname" placeholder="姓名 (如 张三)">
    <button onclick="addUser()">颁发个人 Key</button>
    <div id="issued" style="margin-top:10px;color:#1a7f37;font-weight:600"></div>
  </div>
  <div class="box"><h3 style="margin-top:0">成员列表</h3><div id="ulist"></div></div>
</main>
<script>
async function loadUsers(){
  const r = await (await fetch('/api/v1/admin/users')).json();
  if(!r.ok) return;
  document.getElementById('ulist').innerHTML = '<table><tr><th>账号</th><th>姓名</th><th>Key前缀</th><th>状态</th></tr>' +
    r.data.map(u=>`<tr><td>${u.username}</td><td>${u.display_name}</td><td><code>${u.key_prefix}...</code></td><td>${u.status}</td></tr>`).join('') + '</table>';
}
async function addUser(){
  const username = document.getElementById('uname').value.trim();
  const display_name = document.getElementById('dname').value.trim();
  const r = await (await fetch('/api/v1/admin/users',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({username,display_name})})).json();
  document.getElementById('issued').textContent = r.ok ? ('已颁发 Key（请立即复制保存）：' + r.data.issued_key) : ('失败：' + r.message);
  loadUsers();
}
loadUsers();
</script></body></html>
"""


@web_router.get("/", include_in_schema=False)
async def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/board")


@web_router.get("/board", response_class=HTMLResponse, include_in_schema=False)
async def board_page() -> str:
    return _BOARD_HTML


@web_router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
async def admin_page() -> str:
    return _ADMIN_HTML
