"""Embedded self-contained SpecHub Web Console (`/login`, `/board`, `/admin`).

Zero external CDN dependencies (intranet-ready), auto Light/Dark theme with manual toggle,
dedicated `/login` page (HttpOnly `spechub_key` cookie), and 6 focused views:
`我的需求` / `团队看板` / `效能度量` / `运行监控` / `成员管理` (admin) / `平台配置` (admin).
"""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse

web_router = APIRouter()

_THEME_VARS = r"""
:root{
  --bg:#f4f6f9;--sidebar:#f9fafb;--card:#ffffff;--content:#f6f8fa;
  --bd:#e2e7ee;--bd-soft:#edf0f4;--fg:#18202b;--sub:#637083;--ph:#94a0b2;
  --pri:#2563eb;--pri-fg:#ffffff;--pri-soft:#eff4ff;
  --ok:#16a34a;--ok-soft:#eafaf0;
  --warn:#d97706;--warn-soft:#fff7e6;
  --err:#dc2626;--err-soft:#fef1f1;
  --c1:#3b82f6;--c2:#8b5cf6;--c3:#10b981;--c4:#f59e0b;
  --shadow:0 1px 2px rgba(15,23,42,.04);
  --drawer-shadow:-12px 0 36px rgba(15,23,42,.16);
}
[data-theme="dark"]{
  --bg:#0d1117;--sidebar:#11161f;--card:#161b22;--content:#0f141c;
  --bd:#2b323d;--bd-soft:#212731;--fg:#e6edf3;--sub:#919dad;--ph:#606d7e;
  --pri:#3b82f6;--pri-fg:#ffffff;--pri-soft:rgba(59,130,246,.16);
  --ok:#22c55e;--ok-soft:rgba(34,197,94,.16);
  --warn:#f59e0b;--warn-soft:rgba(245,158,11,.16);
  --err:#ef4444;--err-soft:rgba(239,68,68,.16);
  --c1:#60a5fa;--c2:#a78bfa;--c3:#34d399;--c4:#fbbf24;
  --shadow:none;
  --drawer-shadow:-12px 0 40px rgba(0,0,0,.5);
}
"""

_LOGIN_HTML = (
    r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>登录 · SpecHub</title>
<style>
"""
    + _THEME_VARS
    + r"""
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--bg);color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",system-ui,sans-serif;font-size:13px;padding:20px}
.box{width:min(420px,100%);background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:28px 26px;box-shadow:0 12px 36px rgba(15,23,42,.08);display:flex;flex-direction:column;gap:18px}
.brand{display:flex;align-items:center;gap:12px}
.logo{width:38px;height:38px;border-radius:10px;background:var(--pri);color:#fff;display:flex;align-items:center;justify-content:center;flex-shrink:0}
h1{margin:0;font-size:19px;font-weight:700;line-height:1.2}
.sub{font-size:12px;color:var(--sub);margin-top:2px}
.note{padding:11px 13px;border-radius:10px;background:var(--pri-soft);color:var(--pri);font-size:12px;line-height:1.5}
.err{padding:10px 12px;border-radius:9px;background:var(--err-soft);color:var(--err);font-size:12px;display:none}
label{font-size:12px;font-weight:600;display:block;margin-bottom:6px}
input{width:100%;padding:10px 12px;border-radius:9px;border:1px solid var(--bd);background:var(--content);color:var(--fg);font-size:13px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;outline:none}
input:focus{border-color:var(--pri)}
.btn{width:100%;padding:10px 14px;border-radius:9px;border:1px solid var(--bd);background:var(--card);color:var(--fg);font-size:13px;font-weight:600;cursor:pointer}
.btn-pri{background:var(--pri);border-color:var(--pri);color:#fff}
.btn-pri:hover{opacity:.93}
.foot{display:flex;justify-content:space-between;align-items:center;font-size:12px;color:var(--sub);padding-top:10px;border-top:1px solid var(--bd-soft)}
.link-btn{border:none;background:none;color:var(--pri);cursor:pointer;font-size:12px;padding:0}
</style>
</head>
<body>
<div class="box">
  <div class="brand">
    <div class="logo">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L3 7l9 5 9-5-9-5z"/><path d="M3 12l9 5 9-5"/><path d="M3 17l9 5 9-5"/></svg>
    </div>
    <div><h1>SpecHub</h1><div class="sub">规范驱动研发协作平台</div></div>
  </div>
  <div id="mode-note" class="note" style="display:none">
    当前服务端为<b>本机单人免密模式（<code>auth_mode=off</code>）</b>，可直接进入看板；也可在下方输入管理员颁发的个人 Key 切换身份。
  </div>
  <div id="err-box" class="err"></div>
  <form onsubmit="doLogin(event)" style="display:flex;flex-direction:column;gap:12px">
    <div>
      <label for="key-input">个人访问 Key（<code>sh_</code> 开头）</label>
      <input id="key-input" type="password" placeholder="sh_xxxxxxxxxxxxxxxxxxxxxxxx" autocomplete="current-password">
    </div>
    <button type="submit" class="btn btn-pri">使用个人 Key 登录</button>
  </form>
  <button id="guest-btn" class="btn" style="display:none" onclick="location.href='/board'">以本地开发者 (local-dev) 直接进入</button>
  <div class="foot">
    <span>Key 仅写入 HttpOnly 安全 Cookie</span>
    <button class="link-btn" onclick="toggleTheme()">切换深浅色</button>
  </div>
</div>
<script>
function applyTheme(t){ document.documentElement.setAttribute("data-theme", t); }
function toggleTheme(){
  const next = (document.documentElement.getAttribute("data-theme")||"light")==="dark" ? "light" : "dark";
  localStorage.setItem("spechub_theme", next); applyTheme(next);
}
const saved = localStorage.getItem("spechub_theme");
const sysDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
applyTheme(saved || (sysDark ? "dark" : "light"));

fetch("/api/v1/auth/mode").then(r => r.json()).then(res => {
  if(res.ok && res.data.auth_mode === "off"){
    document.getElementById("mode-note").style.display = "block";
    document.getElementById("guest-btn").style.display = "block";
  }
}).catch(()=>{});

async function doLogin(e){
  e.preventDefault();
  const errBox = document.getElementById("err-box");
  errBox.style.display = "none";
  const key = document.getElementById("key-input").value.trim();
  if(!key){ errBox.textContent = "请输入个人访问 Key（以 sh_ 开头）"; errBox.style.display = "block"; return; }
  const r = await fetch("/api/v1/auth/login", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ personal_key: key })
  });
  const data = await r.json();
  if(!data.ok){
    errBox.textContent = data.message || "登录失败，请检查 Key 是否有效。";
    errBox.style.display = "block";
    return;
  }
  localStorage.removeItem("spechub_key");
  location.href = "/board";
}
</script>
</body>
</html>
"""
)

_APP_HTML = (
    r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SpecHub · 规范驱动研发协作平台</title>
<style>
"""
    + _THEME_VARS
    + r"""
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:var(--bg);color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",system-ui,sans-serif;font-size:13px;line-height:1.5;-webkit-font-smoothing:antialiased}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:12px}
code{background:var(--content);border:1px solid var(--bd-soft);padding:1px 5px;border-radius:5px}
.tnum{font-variant-numeric:tabular-nums}
.hidden{display:none!important}
.app{display:flex;min-height:100vh}

aside{width:236px;flex-shrink:0;background:var(--sidebar);border-right:1px solid var(--bd);display:flex;flex-direction:column;justify-content:space-between}
.side-top{padding:16px 14px}
.brand{display:flex;align-items:center;gap:10px;padding:0 4px 16px}
.brand-logo{width:32px;height:32px;border-radius:9px;background:var(--pri);color:var(--pri-fg);display:flex;align-items:center;justify-content:center;flex-shrink:0}
.brand-name{font-weight:700;font-size:15px;line-height:1.2}
.brand-sub{font-size:11px;color:var(--sub)}
.nav-group{font-size:11px;font-weight:600;color:var(--sub);padding:12px 11px 4px;letter-spacing:.04em}
nav{display:flex;flex-direction:column;gap:3px}
.nav-btn{width:100%;display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 11px;border-radius:8px;border:1px solid transparent;background:transparent;color:var(--sub);font-size:13px;font-weight:500;cursor:pointer;text-align:left;transition:background .15s,color .15s}
.nav-btn:hover{background:var(--content);color:var(--fg)}
.nav-btn.active{background:var(--pri-soft);color:var(--pri);font-weight:600}
.nav-lbl{display:flex;align-items:center;gap:9px;min-width:0}
.side-foot{padding:14px 16px;border-top:1px solid var(--bd);font-size:12px;color:var(--sub);display:flex;flex-direction:column;gap:8px}
.foot-row{display:flex;justify-content:space-between;align-items:center;gap:8px}
.dot-live{width:8px;height:8px;border-radius:99px;background:var(--ok);display:inline-block;margin-right:6px;animation:pulse 2s infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.4}}

.main-wrap{flex:1;min-width:0;display:flex;flex-direction:column}
header{position:sticky;top:0;z-index:20;background:var(--card);border-bottom:1px solid var(--bd);padding:12px 24px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.hdr-title{font-size:16px;font-weight:700;margin:0;line-height:1.25}
.hdr-sub{font-size:12px;color:var(--sub);margin:2px 0 0}
.hdr-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
main{padding:20px 24px 40px;max-width:1400px;width:100%;margin:0 auto;display:flex;flex-direction:column;gap:16px}

.btn{display:inline-flex;align-items:center;gap:5px;padding:6px 12px;border-radius:7px;border:1px solid var(--bd);background:var(--card);color:var(--fg);font-size:12px;font-weight:500;cursor:pointer;text-decoration:none;transition:border-color .15s,background .15s}
.btn:hover{border-color:var(--pri)}
.btn-sm{padding:4px 8px;font-size:11px}
.btn:disabled{opacity:.5;cursor:not-allowed}
.btn-pri{background:var(--pri);border-color:var(--pri);color:var(--pri-fg)}
.btn-pri:hover{opacity:.92;border-color:var(--pri)}
.btn-ok{background:var(--ok);border-color:var(--ok);color:#fff}
.btn-err{color:var(--err)}
.btn-err:hover{border-color:var(--err);background:var(--err-soft)}
.input,select,textarea{padding:7px 10px;border-radius:7px;border:1px solid var(--bd);background:var(--content);color:var(--fg);font-size:12px;font-family:inherit;outline:none}
.input:focus,select:focus,textarea:focus{border-color:var(--pri)}
.input::placeholder,textarea::placeholder{color:var(--ph)}
textarea{width:100%;resize:vertical;line-height:1.6}

.badge{display:inline-flex;align-items:center;gap:4px;padding:2px 8px;border-radius:99px;font-size:12px;line-height:18px;font-weight:500;white-space:nowrap;background:var(--content);color:var(--sub);border:1px solid var(--bd-soft)}
.b-pri{background:var(--pri-soft);color:var(--pri);border-color:transparent}
.b-ok{background:var(--ok-soft);color:var(--ok);border-color:transparent}
.b-warn{background:var(--warn-soft);color:var(--warn);border-color:transparent}
.b-err{background:var(--err-soft);color:var(--err);border-color:transparent}

.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px 18px;box-shadow:var(--shadow)}
.kpi-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px}
.kpi{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px 16px;text-align:left;box-shadow:var(--shadow);transition:border-color .15s}
.kpi.clickable{cursor:pointer}
.kpi.clickable:hover{border-color:var(--pri)}
.kpi-lbl{font-size:12px;color:var(--sub)}
.kpi-val{font-size:24px;font-weight:700;margin-top:6px;line-height:1.1}
.kpi-sub{font-size:12px;color:var(--sub);margin-top:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}

.toolbar{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:10px 12px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
.tb-left{display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex:1;min-width:0}
.pills{display:flex;align-items:center;gap:4px;overflow-x:auto;white-space:nowrap}
.pill{padding:5px 10px;border-radius:7px;border:none;background:transparent;color:var(--sub);font-size:12px;cursor:pointer;font-weight:500}
.pill:hover{background:var(--content);color:var(--fg)}
.pill.active{background:var(--pri-soft);color:var(--pri);font-weight:600}
.seg{display:flex;gap:2px;background:var(--content);border:1px solid var(--bd);border-radius:8px;padding:2px}

.story-card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px 18px;display:flex;flex-direction:column;gap:12px;box-shadow:var(--shadow);transition:border-color .15s}
.story-card:hover{border-color:var(--pri)}
.story-hdr{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
.story-title-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.story-key{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;font-weight:700;padding:2px 8px;border-radius:6px;background:var(--content);border:1px solid var(--bd)}
.story-title{font-size:14px;font-weight:600;margin:0}
.story-meta{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:6px;font-size:12px;color:var(--sub)}
.track-row{background:var(--content);border:1px solid var(--bd-soft);border-radius:10px;padding:12px 14px;display:flex;align-items:center;justify-content:space-between;gap:16px;flex-wrap:wrap}
.track-info{min-width:220px;flex:1.1;display:flex;flex-direction:column;gap:6px}
.track-badges{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.track-sub{font-size:12px;color:var(--sub);word-break:break-all}
.stepper{display:flex;align-items:center;gap:6px;flex:1.2;min-width:220px;max-width:340px}
.step{flex:1;min-width:0}
.step-bar{height:6px;border-radius:99px;background:var(--bd);opacity:.5}
.step.done .step-bar{background:var(--ok);opacity:1}
.step.cur .step-bar{background:var(--pri);opacity:1}
.step.err .step-bar{background:var(--err);opacity:1}
.step.cancel .step-bar{background:var(--sub);opacity:.8}
.step-lbl{font-size:11px;color:var(--sub);margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.step.cur .step-lbl,.step.done .step-lbl{color:var(--fg)}
.step.cur .step-lbl{font-weight:600}
.track-acts{display:flex;align-items:center;gap:8px;flex-wrap:wrap;justify-content:flex-end}

.kanban{display:grid;grid-template-columns:repeat(5,minmax(210px,1fr));gap:12px;overflow-x:auto;padding-bottom:6px}
.kcol{background:var(--content);border:1px solid var(--bd);border-radius:12px;padding:10px;display:flex;flex-direction:column;gap:8px;min-height:220px}
.kcol-hdr{display:flex;justify-content:space-between;align-items:center;font-size:12px;font-weight:600;padding:2px 4px}
.kcard{background:var(--card);border:1px solid var(--bd);border-radius:9px;padding:10px;display:flex;flex-direction:column;gap:7px;cursor:pointer;transition:border-color .15s}
.kcard:hover{border-color:var(--pri)}

.two-col{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:14px}
.span-5{grid-column:span 5}.span-6{grid-column:span 6}.span-7{grid-column:span 7}.span-12{grid-column:span 12}
.sec-hdr{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;margin-bottom:12px;flex-wrap:wrap}
.sec-title{font-size:14px;font-weight:600;margin:0}
.sec-sub{font-size:12px;color:var(--sub);margin:2px 0 0}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:9px 10px;text-align:left;border-bottom:1px solid var(--bd-soft);vertical-align:top}
th{color:var(--sub);font-weight:600;white-space:nowrap}
td.num,th.num{text-align:right}
.bar-row{display:flex;flex-direction:column;gap:5px;margin-bottom:12px}
.bar-hdr{display:flex;justify-content:space-between;gap:8px;font-size:12px}
.stack-bar{height:18px;border-radius:6px;background:var(--content);overflow:hidden;display:flex}
.err-btn{width:100%;border:none;background:transparent;color:inherit;text-align:left;padding:6px 8px;border-radius:8px;cursor:pointer;margin-bottom:6px;display:flex;flex-direction:column;gap:5px}
.err-btn:hover{background:var(--content)}
.err-btn.active{background:var(--pri-soft)}
.thin-bar{height:8px;border-radius:99px;background:var(--content);overflow:hidden}
.legend{display:flex;flex-wrap:wrap;gap:14px;padding-top:10px;border-top:1px solid var(--bd-soft);font-size:12px;color:var(--sub)}
.lg-dot{width:10px;height:10px;border-radius:3px;display:inline-block;margin-right:5px;vertical-align:middle}
.empty{padding:26px 16px;text-align:center;color:var(--sub);background:var(--content);border:1px dashed var(--bd);border-radius:10px;font-size:12px}
.perm-checks{display:flex;flex-wrap:wrap;gap:8px;font-size:12px}
.perm-checks label{display:inline-flex;align-items:center;gap:4px;cursor:pointer;color:var(--sub)}

.backdrop{position:fixed;inset:0;z-index:50;background:rgba(15,23,42,.38);display:none;justify-content:flex-end}
.backdrop.open{display:flex}
.drawer{width:min(760px,96vw);height:100%;background:var(--card);border-left:1px solid var(--bd);box-shadow:var(--drawer-shadow);display:flex;flex-direction:column}
.drawer-hdr{padding:16px 20px;border-bottom:1px solid var(--bd);display:flex;justify-content:space-between;align-items:flex-start;gap:12px}
.drawer-tabs{padding:0 20px;border-bottom:1px solid var(--bd);display:flex;gap:18px;overflow-x:auto;white-space:nowrap}
.dtab{padding:10px 0;border:none;border-bottom:2px solid transparent;background:transparent;color:var(--sub);font-size:13px;font-weight:500;cursor:pointer}
.dtab.active{color:var(--pri);border-bottom-color:var(--pri);font-weight:600}
.drawer-body{flex:1;overflow-y:auto;padding:18px 20px;display:flex;flex-direction:column;gap:14px}
.mile-list{display:flex;flex-direction:column;gap:8px;position:relative;padding-left:16px}
.mile-list::before{content:"";position:absolute;left:5px;top:8px;bottom:8px;width:2px;background:var(--bd)}
.mile-item{position:relative;background:var(--content);border:1px solid var(--bd-soft);border-radius:9px;padding:9px 12px;display:flex;flex-direction:column;gap:3px}
.mile-item::before{content:"";position:absolute;left:-15px;top:14px;width:10px;height:10px;border-radius:99px;background:var(--pri);border:2px solid var(--card)}
.mile-item.ok::before{background:var(--ok)}.mile-item.warn::before{background:var(--warn)}.mile-item.err::before{background:var(--err)}
.mile-top{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
details.dbg{border:1px solid var(--bd-soft);border-radius:9px;padding:8px 12px;background:var(--content)}
details.dbg>summary{cursor:pointer;font-size:12px;color:var(--sub);font-weight:500;user-select:none}
details.dbg[open]>summary{margin-bottom:10px;color:var(--fg)}
.drawer-cta{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:11px 14px;border-radius:10px;font-size:12px;background:var(--warn-soft);color:var(--warn);flex-wrap:wrap}
.drawer-cta.err{background:var(--err-soft);color:var(--err)}.drawer-cta.ok{background:var(--ok-soft);color:var(--ok)}
.mini-kpis{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.mini-kpi{background:var(--content);border:1px solid var(--bd-soft);border-radius:9px;padding:10px 12px}
.mini-kpi .lbl{font-size:11px;color:var(--sub)}.mini-kpi .val{font-size:17px;font-weight:700;margin-top:3px}.mini-kpi .sub{font-size:11px;color:var(--sub);margin-top:2px}
.tl-item{background:var(--card);border:1px solid var(--bd-soft);border-left:3px solid var(--bd);border-radius:0 7px 7px 0;padding:7px 10px;display:flex;flex-direction:column;gap:3px;font-size:12px}
.tl-item.ok{border-left-color:var(--ok)}.tl-item.warn{border-left-color:var(--warn)}.tl-item.err{border-left-color:var(--err)}.tl-item.info{border-left-color:var(--pri)}
pre.doc{margin:0;white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;line-height:1.6;color:var(--fg);background:var(--card);border:1px solid var(--bd-soft);border-radius:8px;padding:12px;max-height:360px;overflow:auto}
.modal-bg{position:fixed;inset:0;z-index:60;background:rgba(15,23,42,.42);display:none;align-items:center;justify-content:center;padding:16px}
.modal-bg.open{display:flex}
.modal{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:20px;width:min(520px,96vw);display:flex;flex-direction:column;gap:12px;box-shadow:0 20px 50px rgba(0,0,0,.25)}
.toast{position:fixed;bottom:20px;right:20px;z-index:80;background:var(--card);border:1px solid var(--bd);border-left:4px solid var(--pri);border-radius:8px;padding:10px 14px;box-shadow:0 10px 30px rgba(0,0,0,.18);font-size:12px;font-weight:500;max-width:380px}
.toast.err{border-left-color:var(--err)}.toast.ok{border-left-color:var(--ok)}
.field-lbl{font-size:12px;font-weight:600;margin-bottom:5px;display:block}
.sys-strip{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.alert-item{padding:10px 12px;border-radius:9px;background:var(--err-soft);border:1px solid transparent;display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:12px;color:var(--err)}
.alert-item.warn{background:var(--warn-soft);color:var(--warn)}

@media (max-width:980px){.span-5,.span-6,.span-7{grid-column:span 12}}
@media (max-width:760px){
  .app{flex-direction:column}
  aside{width:100%;border-right:none;border-bottom:1px solid var(--bd)}
  .side-top{padding:10px 12px}
  .brand{padding-bottom:8px}
  .nav-group{display:none}
  nav{flex-direction:row;overflow-x:auto;padding-bottom:2px}
  .nav-btn{width:auto;white-space:nowrap}
  .side-foot{display:none}
  header{padding:10px 14px}
  main{padding:14px}
}
</style>
</head>
<body>
<div class="app">
  <aside>
    <div class="side-top">
      <div class="brand">
        <div class="brand-logo">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L3 7l9 5 9-5-9-5z"/><path d="M3 12l9 5 9-5"/><path d="M3 17l9 5 9-5"/></svg>
        </div>
        <div>
          <div class="brand-name">SpecHub</div>
          <div class="brand-sub">规范驱动研发协作平台</div>
        </div>
      </div>
      <nav>
        <button class="nav-btn active" data-view="my" onclick="switchView('my')">
          <span class="nav-lbl">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>
            我的需求
          </span>
          <span id="nav-my-badge" class="badge tnum">0</span>
        </button>
        <button class="nav-btn" data-view="team" onclick="switchView('team')">
          <span class="nav-lbl">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>
            团队看板
          </span>
          <span id="nav-team-badge" class="badge tnum">0</span>
        </button>
        <button class="nav-btn" data-view="efficiency" onclick="switchView('efficiency')">
          <span class="nav-lbl">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M3 3v18h18"/><path d="M7 16v-5"/><path d="M12 16V8"/><path d="M17 16v-3"/></svg>
            效能度量
          </span>
        </button>
        <button class="nav-btn" data-view="monitor" onclick="switchView('monitor')">
          <span class="nav-lbl">
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
            运行监控
          </span>
          <span id="nav-err-badge" class="badge b-err tnum hidden">0</span>
        </button>
        <div id="admin-nav-group" class="hidden">
          <div class="nav-group">管理</div>
          <button class="nav-btn" data-view="members" onclick="switchView('members')">
            <span class="nav-lbl">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><circle cx="12" cy="8" r="4"/><path d="M4 20c0-4 3.6-7 8-7s8 3 8 7"/></svg>
              成员管理
            </span>
          </button>
          <button class="nav-btn" data-view="settings" onclick="switchView('settings')">
            <span class="nav-lbl">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.66 0-1.25.4-1.51 1z"/></svg>
              平台配置
            </span>
          </button>
        </div>
      </nav>
    </div>
    <div class="side-foot">
      <div class="foot-row"><span><span class="dot-live"></span>服务在线</span><span id="foot-db" class="mono">PostgreSQL</span></div>
      <div class="foot-row">
        <span id="foot-user" style="color:var(--fg);font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">-</span>
        <button class="btn btn-sm" onclick="doLogout()">退出 / 切换</button>
      </div>
    </div>
  </aside>

  <div class="main-wrap">
    <header>
      <div>
        <h1 id="page-title" class="hdr-title">我的需求</h1>
        <p id="page-sub" class="hdr-sub">仅展示我负责的需求与待确认事项 · 点开卡片即可对照原文完成范围裁剪与确认</p>
      </div>
      <div class="hdr-actions">
        <label style="display:flex;align-items:center;gap:5px;font-size:12px;color:var(--sub);cursor:pointer">
          <input type="checkbox" id="auto-refresh" checked> 15s 自动刷新
        </label>
        <button class="btn" id="theme-btn" onclick="toggleTheme()">切换深浅色</button>
        <button class="btn" onclick="refreshAll(true)">刷新</button>
        <button class="btn btn-pri" onclick="openModal('guide-modal')">+ 起单说明</button>
      </div>
    </header>

    <main>
      <!-- VIEW 1 & 2: MY REQUIREMENTS / TEAM BOARD -->
      <section id="view-board" style="display:flex;flex-direction:column;gap:14px">
        <div id="board-kpis" class="kpi-grid"></div>
        <div class="toolbar">
          <div class="tb-left">
            <input id="story-search" class="input" style="min-width:190px;max-width:280px;flex:1" placeholder="搜索单号、标题或仓库名…" oninput="renderBoard()">
            <select id="owner-filter" class="hidden" onchange="renderBoard()"></select>
            <div class="pills">
              <button class="pill active" data-filter="all" onclick="setFilter('all')">全部</button>
              <button class="pill" data-filter="pending_gate" onclick="setFilter('pending_gate')">待确认</button>
              <button class="pill" data-filter="active" onclick="setFilter('active')">进行中</button>
              <button class="pill" data-filter="blocked" onclick="setFilter('blocked')">已熔断</button>
              <button class="pill" data-filter="completed" onclick="setFilter('completed')">已完成</button>
              <button class="pill" data-filter="cancelled" onclick="setFilter('cancelled')">已作废</button>
            </div>
          </div>
          <div class="seg">
            <button class="pill active" data-layout="cards" onclick="setLayout('cards')">Story 卡片</button>
            <button class="pill" data-layout="kanban" onclick="setLayout('kanban')">5 阶段泳道</button>
          </div>
        </div>
        <div id="board-list" style="display:flex;flex-direction:column;gap:12px"></div>
      </section>

      <!-- SHARED FILTER BAR (for Efficiency & Monitor) -->
      <div id="analytics-filter-bar" class="toolbar hidden">
        <div class="tb-left">
          <div class="seg">
            <button class="pill active" data-since="" onclick="setWindow('')">全部时间</button>
            <button class="pill" data-since="24" onclick="setWindow('24')">近 24 小时</button>
            <button class="pill" data-since="1" onclick="setWindow('1')">近 1 小时</button>
          </div>
          <label style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--sub);cursor:pointer;margin-left:6px">
            <input type="checkbox" id="excl-cancel" onchange="loadMetricsOnly()"> 排除已作废需求
          </label>
        </div>
        <span id="analytics-hint" class="mono" style="font-size:12px;color:var(--sub)"></span>
      </div>

      <!-- VIEW 3: EFFICIENCY METRICS -->
      <section id="view-efficiency" class="hidden" style="display:flex;flex-direction:column;gap:14px">
        <div id="eff-kpis" class="kpi-grid"></div>
        <div class="two-col">
          <div class="card span-6">
            <div class="sec-hdr"><div><h2 class="sec-title">模型 Token 构成对比</h2><p class="sec-sub">Input / Output / Prompt Cache 分布与命中率</p></div></div>
            <div id="chart-models"></div>
          </div>
          <div class="card span-6">
            <div class="sec-hdr"><div><h2 class="sec-title">各角色阶段均耗与成本</h2><p class="sec-sub">含总指挥 (orchestrator) 主会话成本，辅助选型 Flash 与强模型</p></div></div>
            <div id="roles-table" class="table-wrap"></div>
          </div>
        </div>
        <div class="two-col">
          <div class="card span-6">
            <div class="sec-hdr"><div><h2 class="sec-title">确认节点决策与等待耗时</h2><p class="sec-sub">统计通过、退回与微调比例及人均等待时长</p></div></div>
            <div id="gates-table" class="table-wrap"></div>
          </div>
          <div class="card span-6">
            <div class="sec-hdr"><div><h2 class="sec-title">规范扫描与误报豁免率</h2><p class="sec-sub">高豁免率规则需优先调优减少误报</p></div></div>
            <div id="rules-table" class="table-wrap"></div>
          </div>
        </div>
      </section>

      <!-- VIEW 4: RUNTIME MONITORING -->
      <section id="view-monitor" class="hidden" style="display:flex;flex-direction:column;gap:14px">
        <div id="mon-kpis" class="kpi-grid"></div>
        <div id="mon-alerts" style="display:flex;flex-direction:column;gap:8px"></div>
        <div class="two-col">
          <div class="card span-5">
            <div class="sec-hdr">
              <div><h2 class="sec-title">错误码分布排行</h2><p class="sec-sub">点击任一错误码筛选右侧异常流水</p></div>
              <button id="btn-clr-err" class="btn btn-sm hidden" onclick="clearErrFilter()">清除筛选</button>
            </div>
            <div id="chart-errors"></div>
          </div>
          <div class="card span-7">
            <div class="sec-hdr">
              <div><h2 class="sec-title">MCP 工具调用热力榜</h2><p class="sec-sub">按异常数 / 调用量 / P95 响应耗时排序</p></div>
              <div class="seg">
                <button class="pill active" data-sort="errors" onclick="setToolSort('errors')">异常</button>
                <button class="pill" data-sort="calls" onclick="setToolSort('calls')">调用</button>
                <button class="pill" data-sort="p95_ms" onclick="setToolSort('p95_ms')">P95</button>
              </div>
            </div>
            <div id="tools-table" class="table-wrap"></div>
          </div>
        </div>
        <div class="card">
          <div class="sec-hdr"><div><h2 class="sec-title">最近异常与拦截流水</h2><p id="err-filter-lbl" class="sec-sub">全部错误码</p></div></div>
          <div id="recent-errors-table" class="table-wrap"></div>
        </div>
      </section>

      <!-- VIEW 5: MEMBERS MANAGEMENT (ADMIN ONLY) -->
      <section id="view-members" class="hidden" style="display:flex;flex-direction:column;gap:14px">
        <div class="card">
          <div class="sec-hdr"><div><h2 class="sec-title">新增成员并颁发个人 Key</h2><p class="sec-sub">生成以 <code>sh_</code> 开头的专属访问密钥，仅在此刻展示一次明文</p></div></div>
          <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
            <input id="new-uname" class="input" style="min-width:150px;flex:1" placeholder="账号（如 zhangsan）">
            <input id="new-dname" class="input" style="min-width:150px;flex:1" placeholder="姓名（如 张三）">
            <label style="display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--sub);cursor:pointer">
              <input id="new-is-admin" type="checkbox"> 设为管理员
            </label>
            <button class="btn btn-pri" onclick="issueUserKey()">颁发 Key</button>
          </div>
          <div id="issued-box" class="hidden" style="margin-top:12px;padding:10px 12px;border-radius:8px;background:var(--ok-soft);color:var(--ok);display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
            <span>已生成 Key（请立即复制保存）：<code id="issued-key-val" style="color:var(--fg)"></code></span>
            <button class="btn btn-sm" onclick="copyIssuedKey()">复制</button>
          </div>
        </div>
        <div class="card">
          <div class="sec-hdr"><div><h2 class="sec-title">成员列表与确认权限</h2><p class="sec-sub">支持启用/停用账号、切换管理员、逐项调整 4 项确认权与重置密钥</p></div></div>
          <div id="users-table" class="table-wrap"></div>
        </div>
      </section>

      <!-- VIEW 6: PLATFORM SETTINGS (ADMIN ONLY) -->
      <section id="view-settings" class="hidden" style="display:flex;flex-direction:column;gap:14px">
        <div class="card">
          <div class="sec-hdr"><div><h2 class="sec-title">服务端运行状态</h2><p class="sec-sub">个人外部平台账号（禅道 / Apifox / GitHub）仅存各自本机 <code>~/.spechub/config.json</code>（权限 <code>0600</code>），中心库不收集</p></div></div>
          <div id="sys-strip" class="sys-strip"></div>
        </div>
        <div class="two-col">
          <div class="card span-5">
            <div class="sec-hdr"><div><h2 class="sec-title">登记 / 更新项目与信任仓库</h2><p class="sec-sub">写入中心库 <code>projects</code> 表，用于核验仓库归属与默认技术栈 Profile</p></div></div>
            <div style="display:flex;flex-direction:column;gap:10px">
              <div><label class="field-lbl" for="proj-key">项目编码 (<code>project_key</code>)</label><input id="proj-key" class="input mono" style="width:100%" placeholder="例如：sh-born"></div>
              <div><label class="field-lbl" for="proj-name">项目名称</label><input id="proj-name" class="input" style="width:100%" placeholder="例如：上海出生一件事"></div>
              <div><label class="field-lbl" for="proj-be-prof">后端默认 Profile</label><input id="proj-be-prof" class="input mono" style="width:100%" value="java-backend"></div>
              <div><label class="field-lbl" for="proj-fe-prof">前端默认 Profile</label><input id="proj-fe-prof" class="input mono" style="width:100%" value="vue-frontend"></div>
              <div><label class="field-lbl" for="proj-repos">信任仓库清单（每行一个：<code>仓库名</code> 或 <code>仓库名=git_url</code>）</label>
                <textarea id="proj-repos" rows="4" class="mono" placeholder="project_back_sh_born=git@host:group/project_back_sh_born.git&#10;project_back_sh_ybsl"></textarea>
              </div>
              <div><button class="btn btn-pri" onclick="saveProject()">保存项目配置</button></div>
            </div>
          </div>
          <div class="card span-7">
            <div class="sec-hdr"><div><h2 class="sec-title">已登记项目与仓库</h2><p class="sec-sub">点击「编辑」回填左侧表单更新</p></div></div>
            <div id="projects-table" class="table-wrap"></div>
          </div>
        </div>
      </section>
    </main>
  </div>
</div>

<!-- REQUIREMENT DETAIL & CONFIRMATION DRAWER -->
<div id="drawer-bg" class="backdrop" onclick="if(event.target===this)closeDrawer()">
  <div class="drawer">
    <div class="drawer-hdr">
      <div style="min-width:0">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <h2 id="drawer-title" style="margin:0;font-size:15px;font-weight:700"></h2>
          <span id="drawer-badge" class="badge b-pri"></span>
        </div>
        <div id="drawer-sub" style="font-size:12px;color:var(--sub);margin-top:3px"></div>
      </div>
      <div style="display:flex;gap:6px;flex-shrink:0">
        <button class="btn" onclick="reloadDrawer()">刷新</button>
        <button class="btn" onclick="closeDrawer()">关闭</button>
      </div>
    </div>
    <div class="drawer-tabs">
      <button class="dtab active" data-dtab="trace" onclick="setDrawerTab('trace')">进展与消耗</button>
      <button class="dtab" data-dtab="confirm" id="dtab-confirm" onclick="setDrawerTab('confirm')">确认操作</button>
      <button class="dtab" data-dtab="artifacts" onclick="setDrawerTab('artifacts')">文档与产物</button>
      <button class="dtab" data-dtab="findings" onclick="setDrawerTab('findings')">规范检查</button>
    </div>
    <div id="drawer-body" class="drawer-body"></div>
  </div>
</div>

<!-- NEW STORY GUIDE MODAL -->
<div id="guide-modal" class="modal-bg" onclick="if(event.target===this)closeModal('guide-modal')">
  <div class="modal">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <h2 style="margin:0;font-size:15px;font-weight:700">在终端发起新需求</h2>
      <button class="btn" onclick="closeModal('guide-modal')">关闭</button>
    </div>
    <p style="margin:0;font-size:12px;color:var(--sub)">在 OpenCode 2.x 中切换至 <code>spechub</code> Agent，发送任意一句话即可实时同步至看板：</p>
    <pre class="doc">用 spechub 做禅道需求 #78155
用 spechub 做一个后端需求，文档在 ./req.docx，仓库 demo-service
继续 SH-20261225-02（中断或重启后无损续跑）</pre>
    <div style="display:flex;justify-content:flex-end"><button class="btn btn-pri" onclick="closeModal('guide-modal')">知道了</button></div>
  </div>
</div>

<div id="toast" class="toast hidden"></div>

<script>
const INITIAL_VIEW = "__INITIAL_VIEW__";
const ALL_GATES = [
  ["confirm_design_scope", "① 范围"],
  ["confirm_design", "② 设计"],
  ["confirm_code", "③ 代码"],
  ["git_authorize", "④ 提交"]
];
const STAGES = [
  { key: "req", label: "需求", stages: ["REQUIREMENT_RUNNING", "SCOPE_CONFIRMING"] },
  { key: "design", label: "设计", stages: ["DESIGN_RUNNING", "DESIGN_CONFIRMING"] },
  { key: "dev", label: "开发", stages: ["DEVELOPMENT_RUNNING"] },
  { key: "review", label: "评审", stages: ["REVIEW_RUNNING", "CODE_CONFIRMING", "TWEAK_RUNNING"] },
  { key: "delivery", label: "交付", stages: ["DELIVERY_RUNNING", "COMMIT_CONFIRMING", "COMPLETED"] }
];
const STAGE_LABELS = {
  REQUIREMENT_RUNNING: "需求提取中", SCOPE_CONFIRMING: "待确认① 范围",
  DESIGN_RUNNING: "方案设计中", DESIGN_CONFIRMING: "待确认② 设计",
  DEVELOPMENT_RUNNING: "编码自检中", REVIEW_RUNNING: "独立评审中",
  CODE_CONFIRMING: "待确认③ 代码", TWEAK_RUNNING: "微调校验中",
  DELIVERY_RUNNING: "交付准备中", COMMIT_CONFIRMING: "待确认④ 提交",
  COMPLETED: "已完成"
};
const GATE_LABELS = {
  confirm_design_scope: "确认① 范围与原文",
  confirm_design: "确认② 设计方案",
  confirm_code: "确认③ 代码评审",
  git_authorize: "确认④ 提交与发布"
};
const ROLE_LABELS = {
  orchestrator: "总指挥调度（主会话）",
  requirement: "需求提取",
  design: "方案设计",
  development: "编码实现",
  "code-review": "独立评审",
  delivery: "交付收尾"
};
const STATUS_LABELS = {
  succeeded: "完成",
  failed: "失败",
  cancelled: "已取消",
  in_flight: "进行中"
};
const DECISION_LABELS = { approve: "通过", reject: "退回", tweak: "微调" };
function formatEventHuman(ev){
  const p = ev.detail || {};
  switch(ev.title){
    case "story_created": {
      const src = p.external_source==="zentao" && p.external_ref ? `禅道 #${p.external_ref}` : (p.external_source||"对话/文档");
      return { cls: "", title: "创建需求", desc: `来源：${src}` };
    }
    case "track_initialized":
      return { cls: "", title: "建立交付流", desc: `起始阶段：${STAGE_LABELS[p.initial_stage]||p.initial_stage||"-"} · 规范：${p.stack_profile||"-"}` };
    case "track_dispatched":
      return { cls: "", title: `开始${ROLE_LABELS[p.role]||p.role||"子任务"}`, desc: `由系统派发后台执行` };
    case "stage_changed":
      return { cls: "ok", title: `${ROLE_LABELS[p.role]||p.role||"本阶段"}完成`, desc: `推进至：${STAGE_LABELS[p.to]||p.to||"-"}` };
    case "gate_requested":
      return { cls: "warn", title: `发起${GATE_LABELS[p.gate_type]||p.gate_type||"人工确认"}`, desc: "等待开发者确认后继续推进" };
    case "gate_decided": {
      const d = DECISION_LABELS[p.decision] || p.decision || "处理";
      return { cls: p.decision==="approve"?"ok":(p.decision==="reject"?"err":"warn"), title: `人工${d}了${GATE_LABELS[p.gate_type]||"确认"}`, desc: `渠道：${p.channel==="web"?"网页端":"终端"} · 下一阶段：${STAGE_LABELS[p.next_stage]||p.next_stage||"-"}` };
    }
    case "run_paused_need_human": {
      const qs = Array.isArray(p.questions) && p.questions.length ? p.questions.join("；") : "等待补充业务确认";
      return { cls: "warn", title: `${ROLE_LABELS[ev.actor]||ev.actor||"AI"}暂停并请求澄清`, desc: qs };
    }
    case "circuit_broken":
      return { cls: "err", title: "触发自动熔断", desc: `连续失败满 ${p.consecutive_fail_count||3} 次，等待人工排查` };
    case "circuit_reset":
      return { cls: "ok", title: "人工解除熔断", desc: p.reason || "已清零失败计数并恢复" };
    case "lint_exempted":
      return { cls: "warn", title: "批准规范误报豁免", desc: `${(p.rule_codes||[]).join("、")} · 理由：${p.reason||"-"}` };
    case "story_cancelled":
    case "track_cancelled":
      return { cls: "err", title: "已作废取消", desc: p.reason || "人工取消" };
    case "track_completed":
      return { cls: "ok", title: "交付完成", desc: "已完成提交发布流程" };
    default:
      return { cls: "", title: ev.title, desc: Object.keys(p).length ? JSON.stringify(p) : "" };
  }
}
const VIEW_META = {
  my: { title: "我的需求", sub: "仅展示我负责的需求与待确认事项 · 点开卡片即可对照原文完成范围裁剪与确认" },
  team: { title: "团队看板", sub: "全局查看全团队前后端并行进度、契约变更对齐提醒、PR/MR 与熔断状态" },
  efficiency: { title: "效能度量", sub: "关注成本与质量：一次通过率、Token 构成与缓存命中、角色均耗与规则豁免率" },
  monitor: { title: "运行监控", sub: "关注健康与排障：工具异常率、熔断与长时卡单告警、错误码排行与 P95 耗时" },
  members: { title: "成员管理", sub: "管理员专属：颁发 sh_ 个人密钥、启停账号、切换管理员与配置 4 项确认权" },
  settings: { title: "平台配置", sub: "管理员专属：服务端运行状态与项目信任仓库登记表（projects）" }
};

const state = {
  view: INITIAL_VIEW || "my",
  me: null,
  stories: [],
  metrics: null,
  projects: [],
  filter: "all",
  layout: "cards",
  toolSort: "errors",
  errFilter: null,
  sinceHours: "",
  drawer: null,
  drawerTab: "trace",
  traceData: null,
  artifactsData: null,
  lastIssuedKey: ""
};

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
const fmtTok = n => {
  const v = Number(n) || 0;
  if (v >= 100000000) return (v / 100000000).toFixed(2) + "亿";
  if (v >= 10000) return (v / 10000).toFixed(1) + "万";
  return v.toLocaleString();
};
const fmtPct = v => ((Number(v)||0)*100).toFixed(1) + "%";
function fmtTs(iso){
  if(!iso) return "-";
  const d = new Date(iso);
  if(Number.isNaN(d.getTime())) return String(iso).replace("T"," ").slice(0,19);
  const p = n => String(n).padStart(2,"0");
  return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
function fmtShortTs(iso){ return fmtTs(iso).slice(5,16); }
function fmtDur(ms){
  if(ms == null || ms <= 0) return "-";
  const s = Math.round(ms/1000);
  if(s < 60) return s + "s";
  return `${Math.floor(s/60)}m ${s%60}s`;
}
function toast(msg, kind=""){
  const el = $("toast");
  el.textContent = msg; el.className = "toast " + kind;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add("hidden"), 3200);
}
function applyTheme(t){
  document.documentElement.setAttribute("data-theme", t);
  $("theme-btn").textContent = t === "dark" ? "浅色模式" : "深色模式";
}
function toggleTheme(){
  const next = (document.documentElement.getAttribute("data-theme")||"light")==="dark" ? "light" : "dark";
  localStorage.setItem("spechub_theme", next); applyTheme(next);
}
function initTheme(){
  const saved = localStorage.getItem("spechub_theme");
  const sysDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (sysDark ? "dark" : "light"));
}
function openModal(id){ $(id).classList.add("open"); }
function closeModal(id){ $(id).classList.remove("open"); }

async function api(path, opts={}){
  const r = await fetch(path, { ...opts, headers: { "Content-Type":"application/json", ...(opts.headers||{}) }, credentials: "same-origin" });
  if(r.status === 401){
    location.href = "/login";
    return { ok: false, message: "登录已失效" };
  }
  return r.json();
}
async function doLogout(){
  await fetch("/api/v1/auth/logout", { method: "POST", credentials: "same-origin" });
  localStorage.removeItem("spechub_key");
  location.href = "/login";
}

function stageIndex(stage){ return Math.max(0, STAGES.findIndex(g => g.stages.includes(stage))); }
function renderStepper(stage, status){
  const idx = stageIndex(stage), done = status==="completed", err = status==="blocked", cancel = status==="cancelled";
  return `<div class="stepper">${STAGES.map((g, i) => {
    let cls = "step";
    if(cancel){ if(i===idx) cls += " cancel"; }
    else if(done || i < idx) cls += " done";
    else if(i === idx) cls += err ? " err" : " cur";
    return `<div class="${cls}"><div class="step-bar"></div><div class="step-lbl">${g.label}</div></div>`;
  }).join("")}</div>`;
}
function trackStatusBadge(t){
  if(t.pending_gate) return `<span class="badge b-warn">${esc(GATE_LABELS[t.pending_gate.gate_type]||"待确认")}</span>`;
  if(t.status==="completed") return `<span class="badge b-ok">已完成</span>`;
  if(t.status==="blocked") return `<span class="badge b-err">熔断 (${t.consecutive_fail_count}/3)</span>`;
  if(t.status==="cancelled") return `<span class="badge">已作废</span>`;
  return `<span class="badge b-pri">${esc(STAGE_LABELS[t.current_stage]||t.current_stage)}</span>`;
}
function canMutateTrack(t){
  if(!state.me) return false;
  if(state.me.is_admin) return true;
  return !t.owner_username || t.owner_username === state.me.username;
}
function findTrack(trackId){
  for(const s of state.stories){
    for(const t of (s.tracks||[])){
      if(t.track_id === trackId) return { story: s, track: t };
    }
  }
  return null;
}

function switchView(v){
  if((v==="members" || v==="settings") && state.me && !state.me.is_admin){
    toast("仅管理员可访问此页面", "err"); v = "my";
  }
  state.view = v;
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.view === v));
  const isBoard = v==="my" || v==="team";
  const isAna = v==="efficiency" || v==="monitor";
  $("view-board").classList.toggle("hidden", !isBoard);
  $("analytics-filter-bar").classList.toggle("hidden", !isAna);
  $("view-efficiency").classList.toggle("hidden", v!=="efficiency");
  $("view-monitor").classList.toggle("hidden", v!=="monitor");
  $("view-members").classList.toggle("hidden", v!=="members");
  $("view-settings").classList.toggle("hidden", v!=="settings");
  $("page-title").textContent = (VIEW_META[v]||VIEW_META.my).title;
  $("page-sub").textContent = (VIEW_META[v]||VIEW_META.my).sub;
  $("analytics-hint").textContent = v==="efficiency" ? "含总指挥主会话 Token" : "基于 tool_calls / runs 实时健康巡检";
  if(isBoard) renderBoard();
  if(v==="efficiency") renderEfficiency();
  if(v==="monitor") renderMonitor();
  if(v==="members") loadMembers();
  if(v==="settings") loadSettings();
}
function setFilter(f){ state.filter = f; document.querySelectorAll("[data-filter]").forEach(p => p.classList.toggle("active", p.dataset.filter===f)); renderBoard(); }
function setLayout(l){ state.layout = l; document.querySelectorAll("[data-layout]").forEach(p => p.classList.toggle("active", p.dataset.layout===l)); renderBoard(); }
function setToolSort(s){ state.toolSort = s; document.querySelectorAll("[data-sort]").forEach(p => p.classList.toggle("active", p.dataset.sort===s)); renderMonitor(); }
function clearErrFilter(){ state.errFilter = null; renderMonitor(); }
function toggleErrFilter(code){ state.errFilter = state.errFilter===code ? null : code; renderMonitor(); }
function setWindow(h){ state.sinceHours = h; document.querySelectorAll("[data-since]").forEach(p => p.classList.toggle("active", p.dataset.since===h)); loadMetricsOnly(); }
function metricsQS(){
  const qs = [];
  if(state.sinceHours) qs.push("since_hours=" + encodeURIComponent(state.sinceHours));
  if($("excl-cancel")?.checked) qs.push("exclude_cancelled=true");
  return qs.length ? ("?" + qs.join("&")) : "";
}
async function loadMetricsOnly(){
  const r = await api("/api/v1/metrics/overview" + metricsQS());
  if(r.ok){
    state.metrics = r.data; updateNavBadges();
    if(state.view==="efficiency") renderEfficiency();
    if(state.view==="monitor") renderMonitor();
  }
}

function updateNavBadges(){
  const myName = state.me ? state.me.username : "";
  const myStories = state.stories.filter(s => (s.tracks||[]).some(t => !myName || t.owner_username===myName || !t.owner_username));
  const myPending = myStories.flatMap(s => s.tracks||[]).filter(t => !!t.pending_gate).length;
  const mb = $("nav-my-badge");
  if(myPending > 0){ mb.textContent = `${myPending} 待确认`; mb.className = "badge b-warn tnum"; }
  else { mb.textContent = String(myStories.length); mb.className = "badge tnum"; }
  $("nav-team-badge").textContent = String(state.stories.length);
  const alertCnt = state.metrics ? ((state.metrics.tool_error_count||0) + (state.metrics.stuck_runs||[]).length + (state.metrics.blocked_items||[]).length) : 0;
  const eb = $("nav-err-badge");
  eb.textContent = String(alertCnt);
  eb.classList.toggle("hidden", alertCnt === 0);
}
function populateOwnerFilter(){
  const sel = $("owner-filter"), prev = sel.value || "all", names = new Map();
  state.stories.forEach(s => (s.tracks||[]).forEach(t => { if(t.owner_username) names.set(t.owner_username, t.owner_display_name||t.owner_username); }));
  sel.innerHTML = `<option value="all">全部成员</option>` + [...names.entries()].map(([u,d]) => `<option value="${esc(u)}">${esc(d)}</option>`).join("");
  if([...names.keys()].includes(prev)) sel.value = prev;
}
function filteredStories(){
  const q = ($("story-search").value||"").trim().toLowerCase();
  const ownerVal = $("owner-filter").value || "all";
  const myName = state.me ? state.me.username : "";
  return state.stories.filter(s => {
    const tracks = s.tracks || [];
    if(state.view==="my" && myName && !tracks.some(t => t.owner_username===myName || !t.owner_username)) return false;
    if(state.view==="team" && ownerVal!=="all" && !tracks.some(t => t.owner_username===ownerVal)) return false;
    if(q){
      const hay = (s.story_key+" "+s.title+" "+tracks.map(t => (t.change_repos||[]).join(" ")).join(" ")).toLowerCase();
      if(!hay.includes(q)) return false;
    }
    if(state.filter==="all") return true;
    if(state.filter==="pending_gate") return tracks.some(t => !!t.pending_gate);
    if(state.filter==="cancelled") return s.status==="cancelled";
    return tracks.some(t => t.status===state.filter);
  });
}

function renderBoard(){
  updateNavBadges();
  $("owner-filter").classList.toggle("hidden", state.view!=="team");
  const myName = state.me ? state.me.username : "";
  const scopeStories = state.view==="my" ? state.stories.filter(s => (s.tracks||[]).some(t => !myName || t.owner_username===myName || !t.owner_username)) : state.stories;
  const scopeTracks = scopeStories.flatMap(s => s.tracks||[]);
  const pendingCnt = scopeTracks.filter(t => !!t.pending_gate).length;
  const activeCnt = scopeTracks.filter(t => t.status==="active").length;
  const blockedCnt = scopeTracks.filter(t => t.status==="blocked").length;
  const m = state.metrics || {};

  $("board-kpis").innerHTML = [
    { lbl: state.view==="my"?"待我确认":"全队待确认", val: pendingCnt, sub: pendingCnt?"点击筛出待拍板需求":"全部确认已处理", c: pendingCnt?"var(--warn)":"var(--ok)", fn: "setFilter('pending_gate')" },
    { lbl: state.view==="my"?"我的活跃流":"团队活跃流", val: activeCnt, sub: blockedCnt?`含 ${blockedCnt} 条熔断待排查`:"无熔断异常", c: "var(--pri)", fn: "setFilter('active')" },
    { lbl: "累计 Token 消耗", val: fmtTok(m.total_tokens||0), sub: `缓存命中率 ${fmtPct(m.cache_hit_rate||0)}`, c: "var(--c2)", fn: "switchView('efficiency')" },
    { lbl: "工具异常率", val: fmtPct(m.tool_error_rate||0), sub: `${m.tool_error_count||0} / ${m.total_tool_calls||0} 次调用`, c: (m.tool_error_count||0)?"var(--err)":"var(--ok)", fn: "switchView('monitor')" }
  ].map(k => `<button class="kpi clickable" style="border-top:3px solid ${k.c}" onclick="${k.fn}"><div class="kpi-lbl">${k.lbl}</div><div class="kpi-val tnum">${k.val}</div><div class="kpi-sub">${k.sub}</div></button>`).join("");

  const list = filteredStories(), box = $("board-list");
  if(!list.length){ box.innerHTML = `<div class="empty">当前筛选条件下暂无需求。可在 OpenCode / Codex 中调用 <code>spechub</code> 发起。</div>`; return; }

  if(state.layout==="kanban"){
    box.innerHTML = `<div class="kanban">${STAGES.map(col => {
      const items = [];
      list.forEach(s => (s.tracks||[]).forEach(t => { if(col.stages.includes(t.current_stage)) items.push({ s, t }); }));
      return `<div class="kcol"><div class="kcol-hdr"><span>${col.label}</span><span class="badge tnum">${items.length}</span></div>
        ${items.length ? items.map(({ s, t }) => `<div class="kcard" onclick="openDrawer('${esc(t.track_id)}','${t.pending_gate && canMutateTrack(t)?"confirm":"trace"}')">
          <div style="display:flex;justify-content:space-between;gap:6px"><span class="mono" style="font-weight:700">${esc(s.story_key)}</span><span class="badge">${esc(t.track_key)}</span></div>
          <div style="font-weight:500">${esc(s.title)}</div>
          <div style="display:flex;gap:4px;flex-wrap:wrap">${trackStatusBadge(t)}${t.contract_drift_pending?`<span class="badge b-warn">契约待对齐</span>`:""}</div>
          <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--sub);padding-top:6px;border-top:1px solid var(--bd-soft)"><span>${esc(t.owner_display_name)}</span><span style="color:var(--pri)">详情 →</span></div>
        </div>`).join("") : `<div style="text-align:center;color:var(--sub);font-size:12px;padding:24px 0;opacity:.65">暂无</div>`}
      </div>`;
    }).join("")}</div>`;
    return;
  }

  box.innerHTML = list.map(s => {
    const srcText = s.external_source==="zentao" && s.external_ref ? `禅道 #${s.external_ref}` : (s.external_source||"对话/文档");
    return `<div class="story-card">
      <div class="story-hdr">
        <div style="min-width:0">
          <div class="story-title-row"><span class="story-key">${esc(s.story_key)}</span><h3 class="story-title">${esc(s.title)}</h3>${s.status==="cancelled"?`<span class="badge">已作废</span>`:""}</div>
          <div class="story-meta"><span>来源：${esc(srcText)}</span><span>·</span>
            <span class="badge ${s.req_status==="confirmed"?"b-ok":"b-warn"}">${s.req_status==="confirmed"?"req.md 已锁定只读":"需求待确认"}</span>
            <span class="badge ${s.api_contract_status==="published"?"b-ok":(s.api_contract_status==="draft_mock"?"b-pri":"")}">API 契约: ${esc(s.api_contract_status)}${s.api_contract_version?` v${s.api_contract_version}`:""}</span>
          </div>
        </div>
        <div class="mono" style="color:var(--sub);flex-shrink:0">${fmtShortTs(s.updated_at)}</div>
      </div>
      ${(s.tracks||[]).map(t => `<div class="track-row">
        <div class="track-info">
          <div class="track-badges">
            <span class="badge ${t.track_type==="frontend"?"b-pri":"b-ok"} mono">${esc(t.track_key)}</span>
            ${trackStatusBadge(t)}
            ${t.rework_count?`<span class="badge b-warn">返工 ${t.rework_count}</span>`:""}
            ${t.contract_drift_pending?`<span class="badge b-warn">契约变更待前端对齐</span>`:""}
          </div>
          <div class="track-sub">${esc(t.owner_display_name)} · <span class="tnum">累计 ${fmtTok(t.total_tokens)} tok</span>${(t.change_repos||[]).length?` · <code>${esc(t.change_repos.join(", "))}</code>`:""}</div>
        </div>
        ${renderStepper(t.current_stage, t.status)}
        <div class="track-acts">
          ${(t.mr_links||[]).map(mr => `<a class="btn" href="${esc(mr.url)}" target="_blank">PR #${esc(mr.mr_iid)}</a>`).join("")}
          ${t.pending_gate && canMutateTrack(t) ? `<button class="btn btn-pri" onclick="openDrawer('${esc(t.track_id)}','confirm')">去确认</button>` : ""}
          ${t.status==="blocked" && canMutateTrack(t) ? `<button class="btn btn-err" onclick="openDrawer('${esc(t.track_id)}','confirm')">解除熔断</button>` : ""}
          <button class="btn" onclick="openDrawer('${esc(t.track_id)}','trace')">查看详情</button>
        </div>
      </div>`).join("")}
    </div>`;
  }).join("");
}

function renderEfficiency(){
  const d = state.metrics; if(!d) return;
  const avgPerTrack = d.total_tracks ? Math.round((d.total_tokens||0) / d.total_tracks) : 0;
  $("eff-kpis").innerHTML = [
    { lbl: "Story / 交付流", val: `${d.total_stories} / ${d.total_tracks}`, sub: `进行中 ${d.active_tracks} · 已完成 ${d.completed_tracks}` },
    { lbl: "一次评审通过率", val: d.first_pass_rate!==null ? fmtPct(d.first_pass_rate) : "-", sub: "0 返工完成占比" },
    { lbl: "累计消耗总 Token", val: fmtTok(d.total_tokens), sub: `单交付流均值 ${fmtTok(avgPerTrack)}` },
    { lbl: "Prompt 缓存命中率", val: fmtPct(d.cache_hit_rate), sub: "越高成本越低、首字越快" },
    { lbl: "规范人工豁免数", val: d.exempted_findings, sub: "用于反哺 Linter 误报规则" }
  ].map(k => `<div class="kpi"><div class="kpi-lbl">${k.lbl}</div><div class="kpi-val tnum">${k.val}</div><div class="kpi-sub">${k.sub}</div></div>`).join("");

  const models = d.models || [], maxTok = Math.max(...models.map(m => m.total_tokens), 1);
  $("chart-models").innerHTML = models.length ? models.map(m => `
    <div class="bar-row">
      <div class="bar-hdr"><span style="font-weight:600">${esc(m.model_name)}</span><span class="mono tnum" style="color:var(--sub)">${fmtTok(m.total_tokens)} · 命中 ${fmtPct(m.cache_hit_rate)} · ${m.runs}次</span></div>
      <div class="stack-bar">
        <div style="width:${(m.input_tokens/maxTok)*100}%;background:var(--c1)" title="Input ${m.input_tokens.toLocaleString()}"></div>
        <div style="width:${(m.output_tokens/maxTok)*100}%;background:var(--c2)" title="Output ${m.output_tokens.toLocaleString()}"></div>
        <div style="width:${(m.cached_tokens/maxTok)*100}%;background:var(--c3)" title="Cache ${m.cached_tokens.toLocaleString()}"></div>
      </div>
    </div>`).join("") + `<div class="legend"><span><span class="lg-dot" style="background:var(--c1)"></span>Input</span><span><span class="lg-dot" style="background:var(--c2)"></span>Output</span><span><span class="lg-dot" style="background:var(--c3)"></span>Prompt Cache</span></div>`
    : `<div class="empty">暂无模型成本数据</div>`;

  const roles = d.roles || [];
  $("roles-table").innerHTML = roles.length ? `<table><thead><tr><th>角色</th><th class="num">次数</th><th class="num">总 Token</th><th class="num">均 Token</th><th class="num">均耗时</th><th class="num">停下问人</th></tr></thead><tbody>
    ${roles.map(r => `<tr><td class="mono" style="font-weight:600">${esc(r.role)}</td><td class="num tnum">${r.runs}</td><td class="num tnum">${fmtTok(r.total_tokens)}</td><td class="num tnum">${fmtTok(r.avg_tokens)}</td><td class="num tnum">${fmtDur(r.avg_duration_ms)}</td><td class="num"><span class="badge ${r.need_human_count?"b-warn":""} tnum">${r.need_human_count}</span></td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">暂无角色数据</div>`;

  const gates = d.gates || [];
  $("gates-table").innerHTML = gates.length ? `<table><thead><tr><th>确认节点</th><th class="num">通过</th><th class="num">退回</th><th class="num">微调</th><th class="num">均等待</th></tr></thead><tbody>
    ${gates.map(g => `<tr><td>${esc(GATE_LABELS[g.gate_type]||g.gate_type)}</td><td class="num tnum">${g.approve}</td><td class="num tnum">${g.reject}</td><td class="num tnum">${g.tweak}</td><td class="num tnum">${g.avg_wait_s}s</td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">暂无确认节点统计</div>`;

  const rules = d.rules_summary || [];
  $("rules-table").innerHTML = rules.length ? `<table><thead><tr><th>规则编码</th><th class="num">未修</th><th class="num">已修</th><th class="num">豁免</th><th class="num">豁免率</th></tr></thead><tbody>
    ${rules.map(r => `<tr><td class="mono">${esc(r.rule_code)}</td><td class="num tnum">${r.open}</td><td class="num tnum">${r.fixed}</td><td class="num tnum">${r.exempted}</td><td class="num"><span class="badge ${r.exemption_rate>0.25?"b-warn":"b-ok"} tnum">${fmtPct(r.exemption_rate)}</span></td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">进入开发阶段运行静态扫描后自动汇总</div>`;
}

function renderMonitor(){
  const d = state.metrics; if(!d) return;
  const stuck = d.stuck_runs || [], blocked = d.blocked_items || [];
  $("mon-kpis").innerHTML = [
    { lbl: "MCP 工具总调用", val: d.total_tool_calls||0, sub: "含成功与拦截记录" },
    { lbl: "工具异常 / 拦截", val: d.tool_error_count||0, sub: `异常率 ${fmtPct(d.tool_error_rate)}` },
    { lbl: "熔断任务", val: blocked.length, sub: "连续失败触发保护" },
    { lbl: "长时在途 (>10m)", val: stuck.length, sub: "疑似卡住待核查" }
  ].map(k => `<div class="kpi"><div class="kpi-lbl">${k.lbl}</div><div class="kpi-val tnum">${k.val}</div><div class="kpi-sub">${k.sub}</div></div>`).join("");

  const alerts = [];
  blocked.forEach(b => alerts.push(`<div class="alert-item"><span><b>熔断告警</b> · <code>${esc(b.track_key)}</code>（${esc(b.current_stage)}）：${esc(b.blocked_reason||"连续失败满上限")}</span><button class="btn btn-sm" onclick="openDrawer('${esc(b.track_id)}','confirm')">去处理</button></div>`));
  stuck.forEach(s => alerts.push(`<div class="alert-item warn"><span><b>长时在途提醒</b> · <code>${esc(s.execution_id)}</code>（${esc(s.role)}）已运行 ${Math.round(s.elapsed_s/60)} 分钟未结账</span><button class="btn btn-sm" onclick="openDrawer('${esc(s.track_id)}','trace')">查看现场</button></div>`));
  $("mon-alerts").innerHTML = alerts.join("");

  const errs = d.error_codes || [], maxErr = Math.max(...errs.map(e => e.count), 1);
  $("btn-clr-err").classList.toggle("hidden", !state.errFilter);
  $("chart-errors").innerHTML = errs.length ? errs.map(e => `
    <button class="err-btn ${state.errFilter===e.error_code?"active":""}" onclick="toggleErrFilter('${esc(e.error_code)}')">
      <div style="display:flex;justify-content:space-between;gap:8px;align-items:center"><code>${esc(e.error_code)}</code><span class="mono tnum" style="font-weight:700">${e.count}</span></div>
      <div class="thin-bar"><div style="height:100%;width:${Math.max(4,(e.count/maxErr)*100)}%;background:var(--c4);border-radius:99px"></div></div>
    </button>`).join("") : `<div class="empty">当前零异常记录</div>`;

  const tools = [...(d.tools||[])].sort((a,b) => (b[state.toolSort]||0)-(a[state.toolSort]||0));
  $("tools-table").innerHTML = tools.length ? `<table><thead><tr><th>工具名</th><th class="num">调用</th><th class="num">异常</th><th style="min-width:100px">异常率</th><th class="num">均耗</th><th class="num">P95</th></tr></thead><tbody>
    ${tools.map(t => `<tr><td><code>${esc(t.tool_name)}</code></td><td class="num tnum">${t.calls}</td><td class="num tnum" style="color:${t.errors?"var(--err)":"var(--ok)"};font-weight:600">${t.errors}</td>
      <td><div style="display:flex;align-items:center;gap:6px"><div class="thin-bar" style="flex:1;height:6px"><div style="height:100%;width:${t.error_rate*100}%;background:${t.error_rate>0.3?"var(--err)":"var(--warn)"}"></div></div><span class="tnum" style="width:36px;text-align:right">${Math.round(t.error_rate*100)}%</span></div></td>
      <td class="num mono tnum">${t.avg_ms}ms</td><td class="num mono tnum">${t.p95_ms}ms</td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">暂无工具调用数据</div>`;

  const rec = (d.recent_errors||[]).filter(e => !state.errFilter || e.error_code===state.errFilter);
  $("err-filter-lbl").textContent = state.errFilter ? `已筛选：${state.errFilter}` : "全部错误码";
  $("recent-errors-table").innerHTML = rec.length ? `<table><thead><tr><th>时间</th><th>工具 / 角色</th><th>错误码</th><th>详情</th></tr></thead><tbody>
    ${rec.map(e => `<tr><td class="mono tnum" style="white-space:nowrap;color:var(--sub)">${fmtShortTs(e.created_at)}</td><td style="white-space:nowrap"><code>${esc(e.tool_name)}</code><div style="color:var(--sub);font-size:11px">${esc(e.role)}</div></td><td><span class="badge b-err mono">${esc(e.error_code)}</span></td><td style="color:var(--sub)">${esc(e.message)}</td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">无匹配异常记录</div>`;
}

/* ===== MEMBERS MANAGEMENT ===== */
async function loadMembers(){
  const r = await api("/api/v1/admin/users");
  if(!r.ok){ $("users-table").innerHTML = `<div class="empty">${esc(r.message||"需要管理员权限")}</div>`; return; }
  $("users-table").innerHTML = `<table><thead><tr><th>账号 / 姓名</th><th>Key 前缀</th><th>确认权限</th><th>角色</th><th>状态</th><th>操作</th></tr></thead><tbody>
    ${r.data.map(u => {
      const isSelf = state.me && state.me.user_id === u.user_id;
      const gates = new Set(u.allowed_gates||[]);
      return `<tr>
        <td><div class="mono" style="font-weight:600">${esc(u.username)}</div><div style="color:var(--sub)">${esc(u.display_name)}${isSelf?"（当前）":""}</div></td>
        <td class="mono" style="color:var(--sub)">${esc(u.key_prefix)}...</td>
        <td><div class="perm-checks">${ALL_GATES.map(([gk, gl]) => `<label><input type="checkbox" ${gates.has(gk)?"checked":""} onchange="toggleUserGate('${esc(u.user_id)}','${gk}',this.checked,${JSON.stringify(u.allowed_gates||[]).replace(/"/g,'&quot;')})">${gl}</label>`).join("")}</div></td>
        <td><span class="badge ${u.is_admin?"b-pri":""}">${u.is_admin?"管理员":"成员"}</span></td>
        <td><span class="badge ${u.status==="active"?"b-ok":"b-err"}">${u.status==="active"?"正常":"停用"}</span></td>
        <td style="white-space:nowrap;display:flex;gap:5px;flex-wrap:wrap">
          <button class="btn btn-sm" onclick="resetUserKey('${esc(u.user_id)}','${esc(u.username)}')">重置 Key</button>
          ${isSelf ? "" : `<button class="btn btn-sm" onclick="patchUser('${esc(u.user_id)}',{is_admin:${!u.is_admin}})">${u.is_admin?"取消管理":"设为管理"}</button>`}
          ${isSelf ? "" : `<button class="btn btn-sm ${u.status==="active"?"btn-err":""}" onclick="patchUser('${esc(u.user_id)}',{status:'${u.status==="active"?"disabled":"active"}'})">${u.status==="active"?"停用":"启用"}</button>`}
        </td>
      </tr>`;
    }).join("")}
  </tbody></table>`;
}
async function toggleUserGate(uid, gk, checked, cur){
  const next = new Set(cur||[]);
  if(checked) next.add(gk); else next.delete(gk);
  await patchUser(uid, { allowed_gates: [...next] });
}
async function patchUser(uid, payload){
  const r = await api(`/api/v1/admin/users/${uid}`, { method:"PATCH", body: JSON.stringify(payload) });
  if(!r.ok){ toast("更新失败：" + r.message, "err"); loadMembers(); return; }
  if(r.data && r.data.issued_key){
    state.lastIssuedKey = r.data.issued_key;
    $("issued-key-val").textContent = state.lastIssuedKey;
    $("issued-box").classList.remove("hidden");
  }
  toast("成员信息已更新", "ok");
  loadMembers();
}
async function resetUserKey(uid, uname){
  if(!confirm(`确认重置 ${uname} 的个人 Key 吗？旧 Key 将立即失效。`)) return;
  await patchUser(uid, { reset_key: true });
}
async function issueUserKey(){
  const username = $("new-uname").value.trim(), display_name = $("new-dname").value.trim(), is_admin = $("new-is-admin").checked;
  if(!username || !display_name){ toast("请填写账号和姓名", "err"); return; }
  const r = await api("/api/v1/admin/users", { method:"POST", body: JSON.stringify({ username, display_name, is_admin }) });
  if(!r.ok){ toast("颁发失败：" + r.message, "err"); return; }
  state.lastIssuedKey = r.data.issued_key;
  $("issued-key-val").textContent = state.lastIssuedKey;
  $("issued-box").classList.remove("hidden");
  $("new-uname").value = ""; $("new-dname").value = ""; $("new-is-admin").checked = false;
  toast("已颁发新成员 Key", "ok");
  loadMembers();
}
function copyIssuedKey(){
  if(!state.lastIssuedKey) return;
  navigator.clipboard?.writeText(state.lastIssuedKey).then(() => toast("已复制到剪贴板", "ok")).catch(() => toast("请手动选中复制"));
}

/* ===== PLATFORM SETTINGS (`projects` table CRUD) ===== */
async function loadSettings(){
  const [sRes, pRes] = await Promise.all([api("/api/v1/system/info"), api("/api/v1/projects")]);
  if(sRes.ok){
    const s = sRes.data;
    $("sys-strip").innerHTML = [
      `<span class="badge b-ok">服务运行中</span>`,
      `<span class="badge b-pri">数据库：${esc(s.db_engine)}</span>`,
      `<span class="badge ${s.auth_mode==="off"?"b-warn":"b-ok"}">认证模式：${esc(s.auth_mode)}</span>`,
      `<span class="badge">熔断阈值：连续失败 ${s.max_consecutive_failures} 次</span>`,
      `<span class="badge tnum">${s.story_count} Story / ${s.track_count} Track / ${s.user_count} 成员</span>`
    ].join("");
  }
  if(pRes.ok){
    state.projects = pRes.data || [];
    $("projects-table").innerHTML = state.projects.length ? `<table><thead><tr><th>项目</th><th>默认 Profile</th><th>已登记信任仓库</th><th>操作</th></tr></thead><tbody>
      ${state.projects.map(p => `<tr>
        <td><div class="mono" style="font-weight:600">${esc(p.project_key)}</div><div style="color:var(--sub)">${esc(p.name)}</div></td>
        <td class="mono">${esc(JSON.stringify(p.default_profiles||{}))}</td>
        <td>${(p.repos_registry||[]).map(rp => `<div><code>${esc(rp.name||"")}</code> ${rp.git_url?`<span class="mono" style="color:var(--sub)">${esc(rp.git_url)}</span>`:""}</div>`).join("") || `<span style="color:var(--sub)">未登记</span>`}</td>
        <td><button class="btn btn-sm" onclick="editProject('${esc(p.project_key)}')">编辑</button></td>
      </tr>`).join("")}
    </tbody></table>` : `<div class="empty">暂未登记项目，可在左侧表单录入项目编码与信任仓库清单。</div>`;
  }
}
function editProject(key){
  const p = state.projects.find(x => x.project_key===key); if(!p) return;
  $("proj-key").value = p.project_key;
  $("proj-name").value = p.name;
  $("proj-be-prof").value = (p.default_profiles||{}).backend || "java-backend";
  $("proj-fe-prof").value = (p.default_profiles||{}).frontend || "vue-frontend";
  $("proj-repos").value = (p.repos_registry||[]).map(r => r.git_url ? `${r.name}=${r.git_url}` : r.name).join("\n");
}
async function saveProject(){
  const project_key = $("proj-key").value.trim(), name = $("proj-name").value.trim();
  if(!project_key || !name){ toast("请填写项目编码和项目名称", "err"); return; }
  const repos_registry = ($("proj-repos").value||"").split("\n").map(l => l.trim()).filter(Boolean).map(line => {
    const idx = line.indexOf("=");
    return idx > 0 ? { name: line.slice(0,idx).trim(), git_url: line.slice(idx+1).trim() } : { name: line };
  });
  const default_profiles = {
    backend: $("proj-be-prof").value.trim() || "java-backend",
    frontend: $("proj-fe-prof").value.trim() || "vue-frontend"
  };
  const r = await api("/api/v1/projects", { method:"POST", body: JSON.stringify({ project_key, name, repos_registry, default_profiles }) });
  if(!r.ok){ toast("保存失败：" + r.message, "err"); return; }
  toast(`项目 ${project_key} 已保存`, "ok");
  loadSettings();
}

/* ===== REQUIREMENT DETAIL & CONFIRMATION DRAWER ===== */
async function openDrawer(trackId, tab="trace"){
  const found = findTrack(trackId); if(!found) return;
  state.drawer = found; state.drawerTab = tab; state.traceData = null; state.artifactsData = null;
  $("drawer-bg").classList.add("open"); updateDrawerHeader(); await reloadDrawer();
}
function closeDrawer(){ state.drawer = null; $("drawer-bg").classList.remove("open"); }
function setDrawerTab(t){ state.drawerTab = t; document.querySelectorAll(".dtab").forEach(b => b.classList.toggle("active", b.dataset.dtab===t)); renderDrawerBody(); }
function updateDrawerHeader(){
  if(!state.drawer) return;
  const { story, track } = state.drawer;
  $("drawer-title").textContent = `${story.story_key} / ${track.track_key}`;
  $("drawer-badge").textContent = track.pending_gate ? (GATE_LABELS[track.pending_gate.gate_type]||"待确认") : (STAGE_LABELS[track.current_stage]||track.current_stage);
  $("drawer-badge").className = "badge " + (track.pending_gate?"b-warn":(track.status==="blocked"?"b-err":(track.status==="completed"?"b-ok":"b-pri")));
  $("drawer-sub").textContent = story.title;
  $("dtab-confirm").textContent = track.pending_gate ? `${GATE_LABELS[track.pending_gate.gate_type]||"待确认"}（待处理）` : (track.status==="blocked"?"熔断处理":"确认记录");
  document.querySelectorAll(".dtab").forEach(b => b.classList.toggle("active", b.dataset.dtab===state.drawerTab));
}
async function reloadDrawer(){
  if(!state.drawer) return;
  const { story, track } = state.drawer;
  const [trRes, artRes] = await Promise.all([
    api(`/api/v1/tracks/${track.track_id}/trace`),
    api(`/api/v1/stories/${story.story_id}/artifacts/latest?track_id=${track.track_id}`)
  ]);
  if(trRes.ok) state.traceData = trRes.data;
  if(artRes.ok) state.artifactsData = artRes.data;
  renderDrawerBody();
}
function renderDrawerBody(){
  const body = $("drawer-body"); if(!state.drawer){ body.innerHTML = ""; return; }
  const { story, track } = state.drawer;

  if(state.drawerTab==="confirm"){
    const allowed = canMutateTrack(track);
    if(track.status==="blocked"){
      body.innerHTML = `<div class="card" style="display:flex;flex-direction:column;gap:12px">
        <div><span class="badge b-err">已自动熔断</span> <span style="margin-left:6px;font-weight:600">${esc(track.blocked_reason||"连续失败达到上限")}</span></div>
        <div style="font-size:12px;color:var(--sub)">${allowed?"排查完报错原因后，可解除熔断继续执行。":"仅该需求负责人或管理员可解除熔断。"}</div>
        ${allowed?`<div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn btn-ok" onclick="submitResetBreaker()">解除熔断并恢复</button><button class="btn btn-err" onclick="submitCancelStory()">作废该需求</button></div>`:""}
      </div>`; return;
    }
    const pg = track.pending_gate;
    if(pg){
      if(!allowed){
        body.innerHTML = `<div class="empty">该需求归属 <b>${esc(track.owner_display_name)}</b>，仅负责人或管理员可执行确认操作。</div>`; return;
      }
      const isScope = pg.gate_type==="confirm_design_scope", isCode = pg.gate_type==="confirm_code";
      const reviewPassed = String((pg.payload||{}).review_conclusion||"") === "评审通过";
      const defaultRepos = ((pg.payload||{}).change_repos || track.change_repos || []).join(", ");
      const defaultNotes = String((pg.payload||{}).scope_notes || "");
      body.innerHTML = `<div class="card" style="display:flex;flex-direction:column;gap:12px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap"><b>${esc(GATE_LABELS[pg.gate_type]||pg.gate_type)}</b><span class="badge b-warn">等你确认</span></div>
        <div style="font-size:12px;color:var(--sub)">${esc(pg.summary||"")}</div>
        ${isScope ? `
          <div><label class="field-lbl" for="cf-repos">拟修改仓库 <code>change_repos</code>（必填，英文逗号分隔）</label><input id="cf-repos" class="input mono" style="width:100%" value="${esc(defaultRepos)}" placeholder="project_back_sh_born, project_back_sh_ybsl"></div>
          <div><label class="field-lbl" for="cf-notes">本端范围裁剪与补充口径 <code>scope_notes</code>（不篡改共享 <code>req.md</code>）</label><textarea id="cf-notes" rows="4" placeholder="例如：公告不改、只做提交拦截…">${esc(defaultNotes)}</textarea></div>
        ` : `<div><label class="field-lbl" for="cf-notes">确认说明 / 驳回或微调意见</label><textarea id="cf-notes" rows="3" placeholder="退回或微调时必须填写具体意见…"></textarea></div>`}
        <div style="display:flex;gap:8px;flex-wrap:wrap;padding-top:8px;border-top:1px solid var(--bd-soft)">
          <button class="btn btn-ok" onclick="submitGateDecision('approve')">✓ ${isScope?"确认原文并进入设计":"确认通过"}</button>
          ${isCode && reviewPassed ? `<button class="btn" onclick="submitGateDecision('tweak')">轻量微调（免重评）</button>` : ""}
          <button class="btn" onclick="submitGateDecision('reject')">${isScope?"原文提取有误，退回重提":"退回修改"}</button>
          <button class="btn btn-err" onclick="submitCancelStory()">作废需求</button>
        </div>
        <div style="font-size:12px;color:var(--sub)">快照哈希：<code>${esc(String(pg.payload_sha256||"").slice(0,16))}...</code> · 提交渠道：网页端</div>
      </div>`; return;
    }
    const gates = (state.traceData && state.traceData.gates) || [];
    body.innerHTML = gates.length ? `<table><thead><tr><th>确认节点</th><th>结果</th><th>渠道</th><th>等待</th><th>意见</th></tr></thead><tbody>
      ${gates.map(g => `<tr><td>${esc(GATE_LABELS[g.gate_type]||g.gate_type)}</td><td><span class="badge ${g.decision==="approve"?"b-ok":(g.decision==="reject"?"b-err":"b-warn")}">${esc(g.decision||g.status)}</span></td><td>${esc(g.channel||"-")}</td><td class="tnum">${fmtDur(g.wait_ms)}</td><td>${esc(g.comment||g.summary||"")}</td></tr>`).join("")}
    </tbody></table>` : `<div class="empty">当前需求暂无待处理或历史确认记录。</div>`; return;
  }

  if(state.drawerTab==="artifacts"){
    const arts = state.artifactsData || [];
    if(!arts.length){ body.innerHTML = `<div class="empty">暂无已同步的文档产物。</div>`; return; }
    body.innerHTML = arts.map(a => `<div class="card" style="display:flex;flex-direction:column;gap:8px;padding:12px 14px">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <code style="font-weight:600">${esc(a.rel_path)}</code>
        <span class="badge ${a.rel_path==="01-requirement/req.md" && story.req_status==="confirmed"?"b-ok":"b-pri"}">${a.rel_path==="01-requirement/req.md" && story.req_status==="confirmed"?"只读锁定 v"+a.version:"v"+a.version+" · "+(a.track_id?"本端":"共享")}</span>
      </div>
      <pre class="doc">${esc(a.content_text)}</pre>
    </div>`).join(""); return;
  }

  if(state.drawerTab==="findings"){
    const fs = (state.traceData && state.traceData.findings) || [];
    if(!fs.length){ body.innerHTML = `<div class="empty">暂无静态规范扫描记录。</div>`; return; }
    body.innerHTML = `<table><thead><tr><th>规则</th><th>状态</th><th>位置</th><th>说明 / 豁免理由</th></tr></thead><tbody>
      ${fs.map(f => `<tr><td class="mono">${esc(f.rule_code)}</td><td><span class="badge ${f.status==="exempted"?"b-warn":(f.status==="fixed"?"b-ok":"b-err")}">${esc(f.status)}</span></td><td class="mono">${esc(f.file_path)}:${f.line_no||"-"}</td><td>${esc(f.exemption_reason||f.message)}</td></tr>`).join("")}
    </tbody></table>`; return;
  }

  const tr = state.traceData; if(!tr){ body.innerHTML = `<div class="empty">正在加载进展与消耗…</div>`; return; }

  // 1. Top action banner (1-second status clarity)
  let ctaHtml = "";
  if(track.pending_gate){
    ctaHtml = `<div class="drawer-cta"><span><b>当前等待：</b>${esc(GATE_LABELS[track.pending_gate.gate_type]||"人工确认")} — 确认前流程会保持暂停。</span><button class="btn btn-pri btn-sm" onclick="setDrawerTab('confirm')">立即去确认</button></div>`;
  } else if(track.status==="blocked"){
    ctaHtml = `<div class="drawer-cta err"><span><b>已熔断暂停：</b>${esc(track.blocked_reason||"连续失败达到上限")}</span><button class="btn btn-sm" onclick="setDrawerTab('confirm')">去处理</button></div>`;
  } else if(track.status==="completed"){
    ctaHtml = `<div class="drawer-cta ok"><span><b>已完成交付：</b>全部阶段与确认均已闭环。</span></div>`;
  } else if(track.status==="cancelled"){
    ctaHtml = `<div class="drawer-cta" style="background:var(--content);color:var(--sub)"><span><b>已作废取消：</b>以下保留历史记录供回溯。</span></div>`;
  } else {
    ctaHtml = `<div class="drawer-cta" style="background:var(--pri-soft);color:var(--pri)"><span><b>当前阶段：</b>${esc(STAGE_LABELS[track.current_stage]||track.current_stage)}</span></div>`;
  }

  // 2. Separate subagent runs from orchestrator wrapper session
  const subRuns = (tr.runs||[]).filter(r => r.role !== "orchestrator");
  const orchRuns = (tr.runs||[]).filter(r => r.role === "orchestrator");
  const subTok = subRuns.reduce((a,b) => a + (b.total_tokens||0), 0);
  const subMs = subRuns.reduce((a,b) => a + (b.duration_ms||0), 0);
  const orchTok = orchRuns.reduce((a,b) => a + (b.total_tokens||0), 0);
  const stepNum = stageIndex(track.current_stage) + 1;

  const kpiHtml = `<div class="mini-kpis">
    <div class="mini-kpi"><div class="lbl">当前进度</div><div class="val tnum">第 ${stepNum} / 5 步</div><div class="sub">${esc(STAGE_LABELS[track.current_stage]||track.current_stage)}</div></div>
    <div class="mini-kpi"><div class="lbl">子角色执行消耗</div><div class="val tnum">${fmtTok(subTok)}</div><div class="sub">${subRuns.length} 次 · 共 ${fmtDur(subMs)}</div></div>
    <div class="mini-kpi"><div class="lbl">总指挥调度消耗</div><div class="val tnum">${fmtTok(orchTok)}</div><div class="sub">${orchRuns.length ? "主会话全程累计" : "暂无主会话数据"}</div></div>
  </div>`;

  // 3. Human-readable milestone timeline (ONLY business events, ZERO noisy RPC heartbeats!)
  const eventsOnly = (tr.timeline||[]).filter(it => it.kind === "event");
  const mileHtml = eventsOnly.length ? `<div class="mile-list">${eventsOnly.map(ev => {
    const h = formatEventHuman(ev);
    return `<div class="mile-item ${h.cls}">
      <div class="mile-top"><b style="font-size:13px">${esc(h.title)}</b><span class="mono tnum" style="color:var(--sub);font-size:11px">${fmtTs(ev.ts)}</span></div>
      ${h.desc ? `<div style="font-size:12px;color:var(--sub)">${esc(h.desc)}</div>` : ""}
    </div>`;
  }).join("")}</div>` : `<div class="empty">暂无关键进展记录</div>`;

  // 4. Clean grouped AI usage summary (with legend!)
  const allRuns = [...subRuns, ...orchRuns];
  const runsHtml = allRuns.length ? `<div class="card" style="padding:12px 14px;display:flex;flex-direction:column;gap:12px">
    ${allRuns.map(r => {
      const tot = Math.max(1, r.total_tokens||0);
      const isOrch = r.role === "orchestrator";
      return `<div style="display:flex;flex-direction:column;gap:5px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
            <b>${esc(ROLE_LABELS[r.role]||r.role)}</b>
            <span class="badge">${esc(r.model_name)}</span>
            ${isOrch ? `<span class="badge b-pri">主会话累计</span>` : `<span class="badge ${r.status==="succeeded"?"b-ok":(r.status==="failed"?"b-err":"")}">${esc(STATUS_LABELS[r.status]||r.status)}</span>`}
          </div>
          <span class="mono tnum" style="font-size:12px;color:var(--sub)">${isOrch ? fmtTok(r.total_tokens)+" tok" : `${fmtTok(r.total_tokens)} tok · ${fmtDur(r.duration_ms)}`}</span>
        </div>
        <div class="stack-bar" style="height:8px">
          <div style="width:${(r.input_tokens/tot)*100}%;background:var(--c1)" title="输入 ${r.input_tokens.toLocaleString()}"></div>
          <div style="width:${(r.output_tokens/tot)*100}%;background:var(--c2)" title="输出 ${r.output_tokens.toLocaleString()}"></div>
          <div style="width:${(r.cached_tokens/tot)*100}%;background:var(--c3)" title="缓存命中 ${r.cached_tokens.toLocaleString()}"></div>
        </div>
        <div class="tnum" style="font-size:11px;color:var(--sub)">输入 ${fmtTok(r.input_tokens)} · 输出 ${fmtTok(r.output_tokens)} · 缓存 ${fmtTok(r.cached_tokens)}</div>
      </div>`;
    }).join("")}
    <div class="legend" style="padding-top:8px"><span><span class="lg-dot" style="background:var(--c1)"></span>输入 Token</span><span><span class="lg-dot" style="background:var(--c2)"></span>输出 Token</span><span><span class="lg-dot" style="background:var(--c3)"></span>缓存命中</span></div>
  </div>` : `<div class="empty">暂无 AI 执行记录</div>`;

  // 5. Raw MCP tool logs tucked inside a collapsed <details> (for platform debugging ONLY!)
  const toolCalls = (tr.timeline||[]).filter(it => it.kind === "tool_call");
  const dbgHtml = toolCalls.length ? `<details class="dbg">
    <summary>查看底层 MCP 调用日志（仅排障用 · ${toolCalls.length} 条）</summary>
    <div style="display:flex;flex-direction:column;gap:6px">
      ${toolCalls.map(it => {
        const cls = (it.status==="error"||it.status==="forbidden")?"err":(it.status==="ok"?"ok":"info");
        return `<div class="tl-item ${cls}">
          <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap"><code>${esc(it.title)}</code><span style="color:var(--sub)">${esc(it.actor)}</span>${it.error_code?`<span class="badge b-err mono">${esc(it.error_code)}</span>`:""}${it.duration_ms!=null?`<span class="mono" style="color:var(--sub)">${it.duration_ms}ms</span>`:""}</div>
            <span class="mono tnum" style="color:var(--sub)">${fmtTs(it.ts)}</span>
          </div>
          ${it.detail && Object.keys(it.detail).length ? `<div class="mono" style="color:var(--sub);word-break:break-all">${esc(JSON.stringify(it.detail))}</div>` : ""}
        </div>`;
      }).join("")}
    </div>
  </details>` : "";

  body.innerHTML = `${ctaHtml}${kpiHtml}<div style="font-size:13px;font-weight:600">需求进展时间线</div>${mileHtml}<div style="font-size:13px;font-weight:600">AI 消耗明细</div>${runsHtml}${dbgHtml}`;
}

async function submitGateDecision(decision){
  if(!state.drawer || !state.drawer.track.pending_gate) return;
  const pg = state.drawer.track.pending_gate, notes = ($("cf-notes")?.value||"").trim();
  if((decision==="reject"||decision==="tweak") && !notes){ toast("退回或微调时必须填写具体意见", "err"); return; }
  const options = {};
  if(pg.gate_type==="confirm_design_scope" && decision==="approve"){
    const repos = ($("cf-repos")?.value||"").split(",").map(s => s.trim()).filter(Boolean);
    if(!repos.length){ toast("请至少填写 1 个拟修改仓库名", "err"); return; }
    options.change_repos = repos;
    if(notes) options.scope_notes = notes;
  }
  const r = await api(`/api/v1/gates/${pg.gate_id}/confirm`, { method:"POST", body: JSON.stringify({ decision, payload_sha256: pg.payload_sha256, comment: notes||null, channel: "web", options }) });
  if(!r.ok){ toast("操作失败：" + r.message, "err"); return; }
  toast(`已推进至 ${STAGE_LABELS[r.data.next_stage]||r.data.next_stage}`, "ok");
  await refreshAll(false);
  const u = findTrack(state.drawer.track.track_id);
  if(u){ state.drawer = u; updateDrawerHeader(); await reloadDrawer(); }
}
async function submitResetBreaker(){
  if(!state.drawer) return;
  const t = state.drawer.track;
  const r = await api(`/api/v1/tracks/${t.track_id}/user-events`, { method:"POST", body: JSON.stringify({ expected_version: t.version, action: "reset_circuit_breaker", payload: { reason: "网页端人工确认解除熔断" } }) });
  if(!r.ok){ toast("解除失败：" + r.message, "err"); return; }
  toast("已解除熔断并恢复", "ok");
  await refreshAll(false);
  const u = findTrack(t.track_id); if(u){ state.drawer = u; updateDrawerHeader(); await reloadDrawer(); }
}
async function submitCancelStory(){
  if(!state.drawer) return;
  const { story, track } = state.drawer;
  if(!confirm(`确认作废需求 ${story.story_key} 吗？`)) return;
  const r = await api(`/api/v1/tracks/${track.track_id}/user-events`, { method:"POST", body: JSON.stringify({ expected_version: track.version, action: "cancel_story", payload: { reason: "网页端人工取消" } }) });
  if(!r.ok){ toast("作废失败：" + r.message, "err"); return; }
  toast(`需求 ${story.story_key} 已作废`, "ok"); closeDrawer(); await refreshAll(false);
}

async function refreshAll(manual=false){
  const [meRes, stRes, mtRes, sysRes] = await Promise.all([
    api("/api/v1/me"), api("/api/v1/board/stories"), api("/api/v1/metrics/overview" + metricsQS()), api("/api/v1/system/info")
  ]);
  if(meRes.ok){
    state.me = meRes.data;
    $("foot-user").textContent = meRes.data.display_name || meRes.data.username;
    $("admin-nav-group").classList.toggle("hidden", !meRes.data.is_admin);
  }
  if(stRes.ok){ state.stories = stRes.data || []; populateOwnerFilter(); }
  if(mtRes.ok) state.metrics = mtRes.data;
  if(sysRes.ok) $("foot-db").textContent = sysRes.data.db_engine;
  updateNavBadges();
  if(state.view==="my" || state.view==="team") renderBoard();
  if(state.view==="efficiency") renderEfficiency();
  if(state.view==="monitor") renderMonitor();
  if(state.view==="members") loadMembers();
  if(state.view==="settings") loadSettings();
  if(manual) toast("已刷新最新数据", "ok");
}

setInterval(() => {
  if(!$("auto-refresh").checked) return;
  if(state.drawer && state.drawerTab==="confirm") return;
  if(state.view==="members" || state.view==="settings") return;
  refreshAll(false);
  if(state.drawer) reloadDrawer();
}, 15000);

initTheme();
switchView(INITIAL_VIEW || "my");
refreshAll(false);
</script>
</body>
</html>
"""
)


@web_router.get("/", include_in_schema=False)
async def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/board")


@web_router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page() -> str:
    return _LOGIN_HTML


@web_router.get("/board", response_class=HTMLResponse, include_in_schema=False)
async def board_page() -> str:
    return _APP_HTML.replace("__INITIAL_VIEW__", "my")


@web_router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
async def admin_page() -> str:
    return _APP_HTML.replace("__INITIAL_VIEW__", "members")
