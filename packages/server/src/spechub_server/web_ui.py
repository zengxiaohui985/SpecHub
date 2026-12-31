"""Embedded self-contained SpecHub Web Console (`/login`, `/board`, `/admin`).

Zero external CDN dependencies (intranet-ready), auto Light/Dark theme with manual toggle,
dedicated `/login` page (username + password -> HttpOnly `spechub_session` cookie),
action-first `我的需求`, org-aware `团队看板` & `效能度量`, full-workspace Requirement Detail view,
plus `系统管理` (`组织架构` / `角色权限` / `成员管理` / `平台配置`).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, RedirectResponse, Response

web_router = APIRouter()
_STATIC_DIR = Path(__file__).resolve().parent / "static"

_THEME_VARS = r"""
:root{
  --bg:#eff1f5;--sidebar:#f7f8fa;--card:#ffffff;--content:#f5f7fa;
  --recessed:#e6e9f0;--control:#ffffff;--hover:rgba(15,23,42,.04);--selected:rgba(29,78,216,.09);
  --bd:#dce1ea;--bd-soft:#eaedf3;--fg:#111827;--fg-2:#374151;--sub:#556070;--ph:#626d7f;
  --feature:#151c28;--feature-2:#1f293b;--feature-fg:#f8fafc;--feature-sub:#9fb0c8;--feature-line:rgba(255,255,255,.12);
  --pri:#1d4ed8;--pri-hover:#1e40af;--pri-fg:#ffffff;--pri-soft:rgba(29,78,216,.09);--pri-bd:rgba(29,78,216,.32);
  --ok:#15803d;--ok-soft:rgba(21,128,61,.10);--ok-bd:rgba(21,128,61,.28);
  --warn:#b45309;--warn-soft:rgba(180,83,9,.10);--warn-bd:rgba(180,83,9,.32);
  --err:#b91c1c;--err-soft:rgba(185,28,28,.09);--err-bd:rgba(185,28,28,.30);
  --mut-soft:rgba(85,96,112,.11);
  --c1:#1d4ed8;--c2:#6d28d9;--c3:#0f766e;--c4:#b45309;
  --shadow:0 1px 2px rgba(15,23,42,.04);
  --shadow-ctrl:0 1px 2px rgba(15,23,42,.10),0 0 0 1px rgba(15,23,42,.06);
  --ring:0 0 0 2px var(--card),0 0 0 4px var(--pri);
}
[data-theme="dark"]{
  --bg:#0b0e14;--sidebar:#10141c;--card:#151a24;--content:#1a202c;
  --recessed:#0e121a;--control:#232b3a;--hover:rgba(255,255,255,.045);--selected:rgba(96,165,250,.15);
  --bd:#263042;--bd-soft:#1e2635;--fg:#f1f5f9;--fg-2:#cbd5e1;--sub:#94a3b8;--ph:#7b8aa0;
  --feature:#1c2536;--feature-2:#253147;--feature-fg:#f8fafc;--feature-sub:#a7b7ce;--feature-line:rgba(255,255,255,.14);
  --pri:#2563eb;--pri-hover:#3b82f6;--pri-fg:#ffffff;--pri-soft:rgba(59,130,246,.16);--pri-bd:rgba(96,165,250,.38);
  --ok:#22c55e;--ok-soft:rgba(34,197,94,.14);--ok-bd:rgba(34,197,94,.34);
  --warn:#f59e0b;--warn-soft:rgba(245,158,11,.15);--warn-bd:rgba(245,158,11,.38);
  --err:#f87171;--err-soft:rgba(248,113,113,.14);--err-bd:rgba(248,113,113,.36);
  --mut-soft:rgba(148,163,184,.15);
  --c1:#60a5fa;--c2:#a78bfa;--c3:#2dd4bf;--c4:#fbbf24;
  --shadow:0 1px 0 rgba(255,255,255,.03) inset;
  --shadow-ctrl:0 1px 2px rgba(0,0,0,.35),0 0 0 1px rgba(255,255,255,.08);
  --ring:0 0 0 2px var(--card),0 0 0 4px #60a5fa;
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
:focus-visible{outline:none;box-shadow:var(--ring)!important}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--bg);color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",system-ui,sans-serif;font-size:13px;padding:20px}
.box{width:min(420px,100%);background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:28px 26px;box-shadow:0 14px 40px rgba(15,23,42,.08);display:flex;flex-direction:column;gap:18px}
.brand{display:flex;align-items:center;gap:12px}
.logo{width:38px;height:38px;border-radius:10px;background:var(--feature);color:var(--feature-fg);display:flex;align-items:center;justify-content:center;flex-shrink:0}
h1{margin:0;font-size:19px;font-weight:700;line-height:1.2}
.sub{font-size:12px;color:var(--sub);margin-top:2px}
.note{padding:11px 13px;border-radius:10px;background:var(--pri-soft);border:1px solid var(--pri-bd);color:var(--pri);font-size:12px;line-height:1.55}
.err{padding:10px 12px;border-radius:9px;background:var(--err-soft);border:1px solid var(--err-bd);color:var(--err);font-size:12px;display:none}
label{font-size:12px;font-weight:600;display:block;margin-bottom:6px;color:var(--fg)}
.pwd-wrap{position:relative;display:flex;align-items:center}
input{width:100%;padding:10px 12px;border-radius:9px;border:1px solid var(--bd);background:var(--content);color:var(--fg);font-size:13px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;outline:none;transition:border-color .14s}
.pwd-wrap input{padding-right:46px}
input::placeholder{color:var(--ph)}
input:focus{border-color:var(--pri)}
.pwd-eye{position:absolute;right:6px;border:none;background:transparent;color:var(--sub);cursor:pointer;padding:4px 7px;border-radius:6px;font-size:12px}
.pwd-eye:hover{color:var(--fg);background:var(--hover)}
.btn{width:100%;min-height:38px;padding:9px 14px;border-radius:9px;border:1px solid var(--bd);background:var(--card);color:var(--fg);font-size:13px;font-weight:600;cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:6px;transition:background .14s,border-color .14s,opacity .14s}
.btn:hover:not(:disabled){background:var(--content);border-color:var(--sub)}
.btn:disabled{opacity:.55;cursor:not-allowed}
.btn-pri{background:var(--pri);border-color:var(--pri);color:#fff}
.btn-pri:hover:not(:disabled){background:var(--pri-hover);border-color:var(--pri-hover)}
.spin{width:13px;height:13px;border-radius:99px;border:2px solid currentColor;border-top-color:transparent;display:inline-block;animation:shSpin .7s linear infinite}
@keyframes shSpin{to{transform:rotate(360deg)}}
.foot{display:flex;justify-content:space-between;align-items:center;font-size:12px;color:var(--sub);padding-top:10px;border-top:1px solid var(--bd-soft)}
.link-btn{border:none;background:none;color:var(--pri);cursor:pointer;font-size:12px;padding:2px 4px;border-radius:4px}
</style>
</head>
<body>
<div class="box">
  <div class="brand">
    <div class="logo" aria-hidden="true">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L3 7l9 5 9-5-9-5z"/><path d="M3 12l9 5 9-5"/><path d="M3 17l9 5 9-5"/></svg>
    </div>
    <div><h1>SpecHub</h1><div class="sub">规范驱动研发协作台</div></div>
  </div>
  <div id="mode-note" class="note" style="display:none">
    当前服务端为<b>本机单人免密模式（<code>auth_mode=off</code>）</b>，可直接进入看板；也可在下方使用团队账号密码（默认 <code>admin</code>）登录切换身份。
  </div>
  <div id="err-box" class="err" role="alert" aria-live="assertive"></div>
  <form onsubmit="doLogin(event)" style="display:flex;flex-direction:column;gap:12px">
    <div>
      <label for="uname-input">登录账号 <span style="color:var(--err)">*</span></label>
      <input id="uname-input" type="text" placeholder="请输入账号（例如 admin）" autocomplete="username">
    </div>
    <div>
      <label for="pwd-input">登录密码 <span style="color:var(--err)">*</span></label>
      <div class="pwd-wrap">
        <input id="pwd-input" type="password" placeholder="请输入登录密码" autocomplete="current-password">
        <button type="button" class="pwd-eye" aria-label="显示或隐藏密码" onclick="togglePwd('pwd-input', this)">显示</button>
      </div>
    </div>
    <button id="login-submit-btn" type="submit" class="btn btn-pri">账号密码登录</button>
  </form>
  <button id="guest-btn" class="btn" style="display:none" onclick="location.href='/board'">以本地开发者 (local-dev) 直接进入</button>
  <details style="border-top:1px solid var(--bd-soft);padding-top:10px">
    <summary style="font-size:12px;color:var(--sub);cursor:pointer;user-select:none">使用个人 CLI 访问 Key 登录（兼容方式）</summary>
    <form onsubmit="doKeyLogin(event)" style="display:flex;flex-direction:column;gap:8px;margin-top:10px">
      <div class="pwd-wrap">
        <input id="key-input" type="password" placeholder="sh_xxxxxxxxxxxxxxxxxxxxxxxx" autocomplete="off">
        <button type="button" class="pwd-eye" aria-label="显示或隐藏访问 Key" onclick="togglePwd('key-input', this)">显示</button>
      </div>
      <button id="key-submit-btn" type="submit" class="btn">使用访问 Key 登录</button>
    </form>
  </details>
  <div class="foot">
    <span>网页使用独立 HttpOnly 会话，与 CLI Key 隔离</span>
    <button type="button" class="link-btn" onclick="toggleTheme()">切换深浅色</button>
  </div>
</div>
<script>
function applyTheme(t){ document.documentElement.setAttribute("data-theme", t); }
function toggleTheme(){
  const next = (document.documentElement.getAttribute("data-theme")||"light")==="dark" ? "light" : "dark";
  localStorage.setItem("spechub_theme", next); applyTheme(next);
}
function togglePwd(id, btn){
  const el = document.getElementById(id);
  if(!el) return;
  const show = el.type === "password";
  el.type = show ? "text" : "password";
  btn.textContent = show ? "隐藏" : "显示";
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

async function submitLoginPayload(payload, btnId){
  const errBox = document.getElementById("err-box");
  const btn = document.getElementById(btnId);
  const orig = btn ? btn.innerHTML : "";
  errBox.style.display = "none";
  if(btn){ btn.disabled = true; btn.innerHTML = '<span class="spin"></span> 登录中…'; }
  try{
    const r = await fetch("/api/v1/auth/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await r.json();
    if(!data.ok){
      errBox.textContent = data.message || "登录失败，请检查账号或密码。";
      errBox.style.display = "block";
      return;
    }
    localStorage.removeItem("spechub_key");
    location.href = "/board";
  }catch(_e){
    errBox.textContent = "网络异常，请稍后重试。";
    errBox.style.display = "block";
  }finally{
    if(btn){ btn.disabled = false; btn.innerHTML = orig; }
  }
}
async function doLogin(e){
  e.preventDefault();
  const username = document.getElementById("uname-input").value.trim();
  const password = document.getElementById("pwd-input").value;
  if(!username || !password){
    const errBox = document.getElementById("err-box");
    errBox.textContent = "请输入登录账号和密码"; errBox.style.display = "block";
    (!username ? document.getElementById("uname-input") : document.getElementById("pwd-input")).focus();
    return;
  }
  await submitLoginPayload({ username, password }, "login-submit-btn");
}
async function doKeyLogin(e){
  e.preventDefault();
  const key = document.getElementById("key-input").value.trim();
  if(!key){
    const errBox = document.getElementById("err-box");
    errBox.textContent = "请输入个人访问 Key（以 sh_ 开头）"; errBox.style.display = "block";
    document.getElementById("key-input").focus();
    return;
  }
  await submitLoginPayload({ personal_key: key }, "key-submit-btn");
}
</script>
</body>
</html>
"""
)

_QUALITY_CSS = """
.quality{display:grid;gap:12px;min-width:0;font-size:13px;line-height:1.65;overflow-wrap:anywhere}
.quality summary{cursor:pointer;padding:6px 0}
.quality article{border-top:1px solid var(--bd-soft);padding:10px 0}
.quality select{max-width:100%;width:auto;font-size:12px}
.quality .q-line{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.quality .q-muted{font-size:12px;color:var(--sub);font-weight:400}
.quality .q-source{padding:10px 12px;border-radius:10px;background:var(--content);font-size:12px}
.quality .q-source{margin:6px 0}
.quality [data-q-extra]{margin-top:8px}
.quality [data-q-extra] input[type=text]{width:100%}
.quality [hidden]{display:none!important}
"""

_APP_HTML = (
    r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SpecHub · 研发协作台</title>
<script src="/static/marked.min.js"></script>
<script src="/static/highlight.min.js"></script>
<style>
"""
    + _THEME_VARS
    + r"""
*{box-sizing:border-box}
:focus-visible{outline:none;box-shadow:var(--ring)!important}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}}
html,body{margin:0;padding:0;background:var(--bg);color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",system-ui,sans-serif;font-size:13px;line-height:1.5;-webkit-font-smoothing:antialiased}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,monospace;font-size:12px}
code{background:var(--content);border:1px solid var(--bd-soft);padding:1px 5px;border-radius:5px}
.tnum{font-variant-numeric:tabular-nums}
.hidden{display:none!important}
.app{display:flex;min-height:100vh}

/* Sidebar */
.app>aside{width:228px;flex-shrink:0;background:var(--sidebar);border-right:1px solid var(--bd);display:flex;flex-direction:column;justify-content:space-between;position:sticky;top:0;height:100vh}
.side-top{padding:16px 12px;display:flex;flex-direction:column;gap:14px;overflow-y:auto}
.brand{display:flex;align-items:center;gap:10px;padding:4px 6px;border:none;background:none;color:var(--fg);cursor:pointer;text-align:left;width:100%;border-radius:9px}
.brand:hover{background:var(--hover)}
.brand-logo{width:32px;height:32px;border-radius:9px;background:var(--feature);color:var(--feature-fg);display:flex;align-items:center;justify-content:center;flex-shrink:0}
.brand-name{font-weight:700;font-size:14px;line-height:1.2}
.brand-sub{font-size:12px;color:var(--sub);margin-top:1px}
nav{display:flex;flex-direction:column;gap:2px}
.nav-group{font-size:12px;color:var(--sub);padding:12px 10px 4px;font-weight:600;letter-spacing:.02em}
.nav-btn{width:100%;display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;border-radius:8px;border:1px solid transparent;background:transparent;color:var(--fg-2);font-size:13px;font-weight:500;cursor:pointer;text-align:left;transition:background .14s,color .14s,border-color .14s;position:relative}
.nav-btn:hover{background:var(--hover);color:var(--fg)}
.nav-btn.active{background:var(--card);color:var(--fg);font-weight:600;border-color:var(--bd);box-shadow:var(--shadow-ctrl)}
.nav-btn.active::before{content:"";position:absolute;left:0;top:7px;bottom:7px;width:3px;border-radius:0 3px 3px 0;background:var(--pri)}
.nav-lbl{display:flex;align-items:center;gap:8px;min-width:0}
.side-foot{padding:12px 14px;border-top:1px solid var(--bd);display:flex;flex-direction:column;gap:10px;font-size:12px}
.user-row{display:flex;align-items:center;gap:9px;min-width:0}
.avatar{width:30px;height:30px;border-radius:99px;background:var(--feature);color:var(--feature-fg);display:flex;align-items:center;justify-content:center;font-weight:700;font-size:12px;flex-shrink:0}
.user-meta{min-width:0;flex:1}
.user-name{font-weight:600;color:var(--fg);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.user-role{color:var(--sub);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.foot-meta{display:flex;justify-content:space-between;align-items:center;gap:8px;padding-top:8px;border-top:1px solid var(--bd-soft);color:var(--sub)}
.dot-live{width:7px;height:7px;border-radius:99px;background:var(--ok);display:inline-block;margin-right:6px;animation:shPulse 2s ease-in-out infinite}
@keyframes shPulse{0%,100%{transform:scale(1);opacity:1}50%{transform:scale(1.22);opacity:.65}}

/* Layout Shell — Fluid full-width workspace (wide-screen utilization >= 88%) */
.main-wrap{flex:1;min-width:0;display:flex;flex-direction:column}
header{position:sticky;top:0;z-index:20;background:var(--card);border-bottom:1px solid var(--bd);padding:11px 24px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.hdr-left{min-width:0}
.hdr-title{font-size:16px;font-weight:700;margin:0;line-height:1.25}
.hdr-sub{font-size:12px;color:var(--sub);margin:2px 0 0}
.crumb{display:flex;align-items:center;gap:8px;font-size:12px;flex-wrap:wrap}
.crumb-back{border:none;background:none;padding:0;color:var(--sub);font-size:12px;font-weight:500;cursor:pointer}
.crumb-back:hover{color:var(--pri)}
.hdr-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
main{padding:20px 24px 48px;max-width:1920px;width:100%;margin:0 auto;display:flex;flex-direction:column;gap:18px;min-width:0}

/* Controls — Tactile recessed segments & crisp buttons */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;min-height:32px;padding:0 12px;border-radius:8px;border:1px solid var(--bd);background:var(--card);color:var(--fg);font-size:12px;font-weight:500;cursor:pointer;text-decoration:none;white-space:nowrap;transition:border-color .14s,background .14s,transform .1s}
.btn:hover:not(:disabled){border-color:var(--sub);background:var(--content)}
.btn:active:not(:disabled){transform:scale(.98)}
.btn:disabled{opacity:.5;cursor:not-allowed}
.btn-sm{min-height:28px;padding:0 10px;font-size:12px}
.btn-pri{background:var(--pri);border-color:var(--pri);color:var(--pri-fg);font-weight:600}
.btn-pri:hover:not(:disabled){background:var(--pri-hover);border-color:var(--pri-hover)}
.btn-err-solid{background:var(--err);border-color:var(--err);color:#fff;font-weight:600}
.btn-err-solid:hover:not(:disabled){opacity:.92;background:var(--err)}
.btn-err-ghost{color:var(--err);border-color:transparent;background:transparent}
.btn-err-ghost:hover:not(:disabled){text-decoration:underline;border-color:transparent;background:transparent}
.btn-err{color:var(--err);border-color:var(--err-bd)}
.btn-err:hover:not(:disabled){border-color:var(--err);background:var(--err-soft)}
.btn-ok{background:var(--ok);border-color:var(--ok);color:#fff;font-weight:600}
.btn-link{border:none;background:none;padding:0;color:var(--sub);font-size:12px;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.btn-link:hover{color:var(--fg)}
.spin{width:12px;height:12px;border-radius:99px;border:2px solid currentColor;border-top-color:transparent;display:inline-block;animation:shSpin .7s linear infinite}
@keyframes shSpin{to{transform:rotate(360deg)}}
.pwd-wrap{position:relative;display:flex;align-items:center}
.pwd-wrap .input{padding-right:48px}
.pwd-eye{position:absolute;right:5px;border:none;background:transparent;color:var(--sub);cursor:pointer;padding:3px 7px;border-radius:6px;font-size:12px}
.pwd-eye:hover{color:var(--fg);background:var(--hover)}
.input,select,textarea{padding:7px 11px;border-radius:8px;border:1px solid var(--bd);background:var(--content);color:var(--fg);font-size:12px;font-family:inherit;outline:none;transition:border-color .14s}
.input:focus,select:focus,textarea:focus{border-color:var(--pri)}
.input::placeholder,textarea::placeholder{color:var(--ph)}
textarea{width:100%;resize:vertical;line-height:1.6}
.chk{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--sub);cursor:pointer;user-select:none}
.chk input{accent-color:var(--pri)}

/* Badges & Chips */
.badge{display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border-radius:99px;font-size:12px;line-height:18px;font-weight:500;white-space:nowrap;background:var(--mut-soft);color:var(--sub)}
.badge-sq{border-radius:6px;padding:2px 7px}
.b-pri{background:var(--pri-soft);color:var(--pri)}
.b-ok{background:var(--ok-soft);color:var(--ok)}
.b-warn{background:var(--warn-soft);color:var(--warn)}
.b-err{background:var(--err-soft);color:var(--err)}
.dot{width:6px;height:6px;border-radius:99px;display:inline-block;flex-shrink:0}
.dot-lg{width:8px;height:8px;border-radius:99px;display:inline-block;flex-shrink:0}

/* Cards */
.card{background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:18px 20px;box-shadow:var(--shadow)}
.kpi-3{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}
.kpi-4{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.kpi-5{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px}
.kpi{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px 16px;text-align:left;box-shadow:var(--shadow);transition:border-color .14s}
.kpi.clickable{cursor:pointer}
.kpi.clickable:hover{border-color:var(--pri-bd)}
.kpi-lbl{font-size:12px;color:var(--sub)}
.kpi-val{font-size:24px;font-weight:700;margin-top:4px;line-height:1.15;color:var(--fg)}
.kpi-sub{font-size:12px;color:var(--sub);margin-top:4px}

/* Action-First Personal Rows */
.grp{display:flex;flex-direction:column;gap:10px}
.grp-hdr{display:flex;align-items:center;gap:8px;font-size:12px;font-weight:600;color:var(--fg)}
.row-card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:16px 20px;display:flex;align-items:center;justify-content:space-between;gap:20px;cursor:pointer;box-shadow:var(--shadow);transition:border-color .14s,background .14s}
.row-card:hover{border-color:var(--pri-bd)}
.row-card.warn{border-color:var(--warn-bd)}
.row-card.muted{opacity:.62}
.row-main{min-width:0;flex:1;display:flex;flex-direction:column;gap:5px}
.row-top{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.row-title{font-size:14px;font-weight:600;color:var(--fg);line-height:1.35}
.row-meta{font-size:12px;color:var(--sub);display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.row-right{display:flex;align-items:center;gap:16px;flex-shrink:0}
.row-cost{text-align:right}
.row-cost-val{font-size:12px;font-weight:600;color:var(--fg)}
.row-cost-lbl{font-size:12px;color:var(--sub)}

.mini-prog{width:clamp(336px,30vw,450px);max-width:100%;display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:5px;list-style:none;flex-shrink:0;margin:0;padding:0}
.flow-cell,.jstep{--tone:var(--sub);--bar:var(--bd)}
.flow-cell{display:grid;gap:7px;justify-items:center;font-size:12px;color:var(--tone);white-space:nowrap}
.flow-cell:before{content:"";display:block;width:100%;height:5px;border-radius:8px;background:var(--bar)}
.flow-cell.done,.jstep.done{--tone:var(--ok);--bar:var(--ok)}
.flow-cell.pri,.jstep.pri{--tone:var(--pri);--bar:var(--pri)}
.flow-cell.warn,.jstep.warn{--tone:var(--warn);--bar:var(--warn)}
.flow-cell.err,.jstep.err{--tone:var(--err);--bar:var(--err)}
.flow-cell.skip:before{background:repeating-linear-gradient(110deg,var(--sub) 0 2px,transparent 2px 5px);opacity:.6}
.flow-cell[aria-current]{font-weight:700}
.flow-cell[aria-current]:before{box-shadow:0 0 0 3px color-mix(in srgb,var(--bar) 14%,transparent)}
.row-title,.row-meta,.kcard-title,.kcard-meta{overflow-wrap:anywhere}
.row-meta .mono{min-width:0;white-space:normal}

@media(max-width:420px){
  .mini-prog{grid-template-columns:repeat(3,minmax(0,1fr));row-gap:10px}
}
/* Toolbar & Recessed Segmented Controls */
.toolbar{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:10px 14px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;box-shadow:var(--shadow)}
.tb-left{display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex:1;min-width:0}
.seg{display:inline-flex;gap:2px;background:var(--recessed);border-radius:9px;padding:3px;box-shadow:inset 0 1px 2px rgba(15,23,42,.08)}
.pill{padding:5px 11px;border-radius:6px;border:1px solid transparent;background:transparent;color:var(--sub);font-size:12px;cursor:pointer;font-weight:500;white-space:nowrap;transition:background .14s,color .14s,box-shadow .14s}
.pill:hover{color:var(--fg)}
.pill.active{background:var(--control);color:var(--fg);font-weight:600;box-shadow:var(--shadow-ctrl)}

/* Deep-ink Feature Card, Continuous Review Bar, Org Chips, Trend Chart, Monitor Strip */
.feature-card{background:var(--feature);color:var(--feature-fg);border-radius:14px;padding:20px 22px;display:flex;flex-direction:column;justify-content:space-between;gap:14px;box-shadow:0 6px 20px rgba(15,23,42,.12)}
.feature-card .f-lbl{font-size:12px;color:var(--feature-sub);font-weight:500}
.feature-card .f-val{font-size:32px;font-weight:700;line-height:1.1;letter-spacing:-.02em}
.feature-card .f-sub{font-size:12px;color:var(--feature-sub)}
.feature-card .f-div{height:1px;background:var(--feature-line)}
.feature-card .f-btn{background:#ffffff;color:#111827;border:none;border-radius:8px;padding:8px 14px;font-size:12px;font-weight:600;cursor:pointer;display:inline-flex;align-items:center;gap:6px;transition:opacity .14s}
.feature-card .f-btn:hover{opacity:.92}


.scope-strip{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.org-chip{display:inline-flex;align-items:center;gap:8px;padding:6px 12px;border-radius:9px;border:1px solid var(--bd);background:var(--card);color:var(--fg-2);font-size:12px;cursor:pointer;transition:background .14s,border-color .14s}
.org-chip:hover{border-color:var(--sub);background:var(--content)}
.org-chip.active{background:var(--selected);border-color:var(--pri);color:var(--fg);font-weight:600}
.org-chip .chk-mark{width:14px;height:14px;border-radius:4px;border:1px solid var(--bd);display:inline-flex;align-items:center;justify-content:center;font-size:10px;flex-shrink:0}
.org-chip.active .chk-mark{background:var(--pri);border-color:var(--pri);color:#fff}

.stat-strip{background:var(--card);border:1px solid var(--bd);border-radius:12px;box-shadow:var(--shadow);display:grid;grid-template-columns:repeat(4,minmax(0,1fr));overflow:hidden}
.stat-cell{padding:12px 16px;border-right:1px solid var(--bd-soft);display:flex;flex-direction:column;gap:2px}
.stat-cell:last-child{border-right:none}
.stat-k{font-size:12px;color:var(--sub)}
.stat-v{font-size:20px;font-weight:700;color:var(--fg)}

.alert-card{background:var(--card);border:1px solid var(--err-bd);border-left:4px solid var(--err);border-radius:11px;padding:12px 14px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.alert-card.warn{border-color:var(--warn-bd);border-left-color:var(--warn)}

.sort-th button{border:none;background:none;color:inherit;font-weight:600;font-size:12px;cursor:pointer;display:inline-flex;align-items:center;gap:4px;padding:0}
.sort-th button:hover{color:var(--fg)}
tr.drill-row{cursor:pointer;transition:background .12s}
tr.drill-row:hover{background:var(--hover)}
tr.drill-row.active-row{background:var(--selected)}
.drill-ind{display:inline-flex;align-items:center;gap:4px;font-size:12px;color:var(--sub);white-space:nowrap}
tr.drill-row.active-row .drill-ind{color:var(--pri);font-weight:600}

/* Accessible Texture Token Stacked Bar */
.tok-row{display:flex;flex-direction:column;gap:6px;padding:10px 0;border-bottom:1px solid var(--bd-soft)}
.tok-row:last-child{border-bottom:none;padding-bottom:0}
.tok-bar{height:14px;border-radius:5px;background:var(--recessed);overflow:hidden;display:flex;gap:1px}
.seg-in{background:var(--c1)}
.seg-out{background:repeating-linear-gradient(45deg,var(--c2),var(--c2) 4px,rgba(255,255,255,.32) 4px,rgba(255,255,255,.32) 7px)}
.seg-cache{background:repeating-linear-gradient(-45deg,var(--c3),var(--c3) 3px,rgba(255,255,255,.28) 3px,rgba(255,255,255,.28) 6px)}
.tok-inline{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--sub)}
.swatch{width:10px;height:10px;border-radius:3px;display:inline-block;margin-right:5px;vertical-align:-1px}

/* Pure SVG Trend Chart */
.chart-svg{width:100%;height:190px;display:block}
.chart-tip{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:8px 12px;border-radius:8px;background:var(--content);border:1px solid var(--bd-soft);font-size:12px;margin-top:8px}

/* Subtle Loading Skeleton */
.skel{border-radius:10px;background:linear-gradient(90deg,var(--content) 25%,var(--bd-soft) 50%,var(--content) 75%);background-size:200% 100%;animation:shSkel 1.4s ease infinite;min-height:68px}
@keyframes shSkel{0%{background-position:200% 0}100%{background-position:-200% 0}}

/* Team board and grouped story list */
.sel-wrap{position:relative;display:inline-flex;align-items:center}
.sel-wrap select{appearance:none;-webkit-appearance:none;padding:7px 28px 7px 11px;cursor:pointer}
.sel-wrap::after{content:"▾";position:absolute;right:10px;pointer-events:none;font-size:12px;color:var(--sub)}
.toolbar-sep{width:100%;height:1px;background:var(--bd-soft);margin:2px 0}
.kanban{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:10px;align-items:stretch}
.kcol{background:var(--content);border:1px solid var(--bd);border-radius:14px;min-width:0;display:flex;flex-direction:column;overflow:hidden}
.kcol-hdr{background:var(--card);border-top:3px solid var(--lane);border-bottom:1px solid var(--bd);padding:12px 10px;display:flex;justify-content:space-between;align-items:center;gap:4px}
.kcol-hdr-left{display:flex;align-items:center;gap:7px;min-width:0}
.kcol-idx,.kcol-cnt{min-width:22px;height:22px;display:grid;place-items:center;color:var(--lane);background:color-mix(in srgb,var(--lane) 10%,transparent);font-size:12px;font-weight:600;flex-shrink:0}
.kcol-idx{border-radius:6px}
.kcol-cnt{border-radius:99px;padding:0 5px}
.kcol-title{font-size:13px;font-weight:700;color:var(--fg);line-height:1.3}
.kcol-sub{font-size:12px;color:var(--sub);line-height:1.3;margin-top:2px}
.kcol-body{padding:8px;display:flex;flex-direction:column;gap:10px;flex:1;min-height:160px;max-height:max(320px,calc(100vh - 340px));overflow-y:auto}
.board-group{display:grid;gap:10px}
.board-group-cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,235px),1fr));gap:10px}
.kanban .kcard{padding:12px 10px}
.kcard .badge{white-space:normal}
.kcard-foot{flex-wrap:wrap}
@media(max-width:1320px){.kanban{grid-template-columns:repeat(3,minmax(0,1fr))}.kcol-body{min-height:104px}.kanban .kcol-empty{min-height:84px}}
@media(max-width:620px){.kanban{grid-template-columns:repeat(2,minmax(0,1fr))}.kcol-idx{display:none}.kcol-hdr{padding:10px 8px}.kcol-body{padding:5px}.kanban .kcard{padding:8px}}

.kcol-empty{flex:1;min-height:140px;border:1px dashed var(--bd);border-radius:12px;display:flex;align-items:center;justify-content:center;font-size:12px;color:var(--sub);opacity:.62}
.kcard{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:13px 14px;display:flex;flex-direction:column;gap:9px;cursor:pointer;box-shadow:0 2px 6px rgba(15,23,42,.05),0 1px 2px rgba(15,23,42,.03);transition:transform .14s,box-shadow .14s,border-color .14s}
.kcard:hover{border-color:var(--pri-bd);transform:translateY(-1px);box-shadow:0 8px 18px rgba(15,23,42,.09)}
.kcard.muted{opacity:.6}
.kcard-title{font-size:12px;font-weight:600;line-height:1.45;color:var(--fg)}
.kcard-meta{font-size:12px;color:var(--sub)}
.kcard-foot{display:flex;justify-content:space-between;align-items:center;gap:8px;padding-top:9px;border-top:1px solid var(--bd-soft);font-size:12px;color:var(--sub)}
.kavatar{width:20px;height:20px;border-radius:99px;background:var(--pri-soft);color:var(--pri);display:inline-flex;align-items:center;justify-content:center;font-size:12px;font-weight:600;flex-shrink:0}
.kmore-btn{width:100%;padding:8px;border-radius:9px;border:1px dashed var(--bd);background:var(--card);color:var(--sub);font-size:12px;cursor:pointer}
.kmore-btn:hover{border-color:var(--pri-bd);color:var(--pri)}
.sgroup{background:var(--card);border:1px solid var(--bd);border-radius:16px;overflow:hidden;box-shadow:var(--shadow)}
.sgroup-hdr{padding:12px 20px;background:var(--content);border-bottom:1px solid var(--bd);display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
.sgroup-row{padding:14px 20px;display:flex;align-items:center;justify-content:space-between;gap:16px;cursor:pointer;border-bottom:1px solid var(--bd-soft);transition:background .12s}
.sgroup-row:last-child{border-bottom:none}
.sgroup-row:hover{background:var(--content)}

/* Full-Workspace Requirement Detail View */
@media(max-width:1040px){
  .row-card,.sgroup-row{flex-wrap:wrap;gap:14px}
  .mini-prog{order:3;width:100%}
}

.callout{border:1px solid var(--bd);border-radius:12px;padding:16px 20px;display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap}
.callout.warn{background:var(--warn-soft);border-color:var(--warn-bd)}
.callout.err{background:var(--err-soft);border-color:var(--err-bd)}
.callout.ok{background:var(--ok-soft);border-color:var(--ok-bd)}
.callout.pri{background:var(--pri-soft);border-color:var(--pri-bd)}
.callout-title{font-size:14px;font-weight:600;color:var(--fg)}
.callout-desc{font-size:12px;color:var(--sub);margin-top:3px}

.span-8{grid-column:span 8}.span-4{grid-column:span 4}
.span-7{grid-column:span 7}.span-6{grid-column:span 6}.span-5{grid-column:span 5}.span-12{grid-column:span 12}
.tabs{display:flex;gap:22px;padding:0 20px;border-bottom:1px solid var(--bd);overflow-x:auto;white-space:nowrap}
.tab-btn{padding:12px 0;border:none;border-bottom:2px solid transparent;background:none;color:var(--sub);font-size:13px;font-weight:500;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.tab-btn:hover{color:var(--fg)}
.tab-btn.active{color:var(--pri);border-bottom-color:var(--pri);font-weight:600}
.tab-body{padding:20px;display:flex;flex-direction:column;gap:20px}
.kv-row{display:flex;justify-content:space-between;align-items:flex-start;gap:10px;font-size:12px}
.kv-k{color:var(--sub);white-space:nowrap}
.kv-v{text-align:right;color:var(--fg);word-break:break-word}

/* Timeline */
.tl-list{display:flex;flex-direction:column}
.tl-row{display:flex;gap:12px}
.tl-rail{display:flex;flex-direction:column;align-items:center;flex-shrink:0;padding-top:5px}
.tl-dot{width:9px;height:9px;border-radius:99px;background:var(--pri);flex-shrink:0}
.tl-dot.ok{background:var(--ok)}.tl-dot.warn{background:var(--warn)}.tl-dot.err{background:var(--err)}
.tl-line{width:1px;flex:1;background:var(--bd);margin:4px 0}
.tl-content{padding-bottom:16px;flex:1;min-width:0}
.tl-row:last-child .tl-content{padding-bottom:0}
.tl-top{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap}
.tl-title{font-size:12px;font-weight:600;color:var(--fg)}
.tl-desc{font-size:12px;color:var(--sub);margin-top:2px;line-height:1.55}

/* Collapsible raw logs */
details.dbg{border:1px solid var(--bd);border-radius:12px;background:var(--content);padding:11px 14px}
details.dbg>summary{cursor:pointer;font-size:12px;color:var(--sub);display:flex;justify-content:space-between;align-items:center;list-style:none;user-select:none}
details.dbg>summary::-webkit-details-marker{display:none}
details.dbg[open]>summary{color:var(--fg);margin-bottom:10px;padding-bottom:10px;border-bottom:1px solid var(--bd)}
.dbg-row{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:12px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--sub);padding:3px 0;flex-wrap:wrap}

/* Artifacts Full-Width Split-Pane Document Studio */
.tab-body.flush{padding:0;gap:0}
.art-studio{display:grid;grid-template-columns:280px minmax(0,1fr);height:calc(100vh - 110px);min-height:560px;overflow:hidden}
.art-studio.nav-collapsed{grid-template-columns:minmax(0,1fr)}
.art-studio.nav-collapsed .art-nav{display:none}
@media (max-width:960px){.art-studio{grid-template-columns:1fr;height:auto;overflow:visible}}
.art-nav{background:var(--sidebar);border-right:1px solid var(--bd);padding:10px 10px 16px;display:flex;flex-direction:column;justify-content:flex-start;gap:10px;overflow-y:auto;overscroll-behavior:contain;width:100%;height:100%;min-height:0;position:static}
@media (max-width:960px){.art-nav{border-right:none;border-bottom:1px solid var(--bd);height:auto;max-height:280px}}
.art-nav-search{position:sticky;top:-10px;z-index:2;background:var(--sidebar);padding:4px 0 6px;margin:-4px 0 0}
.art-nav-search input{width:100%;height:30px;padding:0 10px;border-radius:8px;border:1px solid var(--bd);background:var(--card);color:var(--fg);font-size:12px;outline:none}
.art-nav-search input:focus{border-color:var(--pri)}
.stage-grp{display:flex;flex-direction:column;gap:3px}
.stage-hdr{width:100%;border:0;background:transparent;display:flex;align-items:center;justify-content:space-between;padding:5px 8px;border-radius:7px;font-size:12px;font-weight:700;color:var(--sub);cursor:pointer;text-align:left;transition:background .12s,color .12s}
.stage-hdr:hover{background:var(--hover);color:var(--fg)}
.stage-caret{display:inline-block;width:12px;font-size:11px;color:var(--sub);margin-right:4px;text-align:center}
.stage-num{display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;border-radius:5px;background:var(--recessed);color:var(--fg-2);font-size:12px;font-weight:700;margin-right:6px}
.stage-grp-list{display:flex;flex-direction:column;gap:2px}
.stage-grp.collapsed .stage-grp-list{display:none}
.doc-item{width:100%;text-align:left;padding:8px 10px;border-radius:8px;border:1px solid transparent;background:transparent;color:var(--fg);cursor:pointer;display:flex;flex-direction:column;gap:3px;transition:background .12s,border-color .12s;position:relative}
.doc-item:hover{background:var(--hover)}
.doc-item.active{background:var(--card);border-color:var(--bd);box-shadow:var(--shadow-ctrl)}
.doc-item.active::before{content:"";position:absolute;left:0;top:7px;bottom:7px;width:3px;border-radius:0 3px 3px 0;background:var(--pri)}
.doc-item-top{display:flex;align-items:center;justify-content:space-between;gap:6px}
.doc-item-title{font-size:12.5px;font-weight:600;color:var(--fg);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.doc-item-sub{font-size:11.5px;color:var(--sub);display:flex;align-items:center;justify-content:space-between;gap:6px}
.art-item{width:100%;text-align:left;padding:10px 11px;border-radius:10px;border:1px solid var(--bd);background:var(--content);color:var(--fg);cursor:pointer;display:flex;flex-direction:column;gap:3px;transition:border-color .14s}
.art-item.active{background:var(--pri-soft);border-color:var(--pri-bd)}
.art-main{display:flex;flex-direction:column;min-width:0;min-height:0;height:100%;overflow:hidden;background:var(--card)}
.art-header{padding:11px 18px 10px;border-bottom:1px solid var(--bd-soft);display:flex;flex-direction:column;gap:8px;flex-shrink:0}
.art-title-row{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap}
.art-cn-title{font-size:16px;font-weight:700;margin:0;line-height:1.3;display:flex;align-items:center;gap:8px;flex-wrap:wrap;color:var(--fg)}
.art-meta-line{font-size:11.5px;color:var(--sub);display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.art-toolbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.art-toolbar .spacer{flex:1 1 auto}
.art-body-wrap{padding:0;display:flex;flex-direction:column;gap:0;flex:1;min-width:0;min-height:0;overflow:hidden}
.art-ver-banner{border-bottom:1px solid var(--warn-bd);background:var(--warn-soft);color:var(--warn);padding:7px 18px;font-size:12px;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;flex-shrink:0}
.art-frame{width:100%;flex:1;height:100%;min-height:0;border:0;border-radius:0;background:var(--card);display:block}
@media (max-width:960px){.art-frame{height:68vh;flex:none}}
.art-chk{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--sub);cursor:pointer;user-select:none}
.art-foot{padding:6px 18px;border-top:1px solid var(--bd-soft);background:var(--content);display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;font-size:11.5px;color:var(--sub);flex-shrink:0}
pre.doc{margin:0;white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;line-height:1.65;color:var(--fg);flex:1;height:100%;min-height:0;max-height:none;overflow:auto;background:var(--content);border:0;border-radius:0;padding:16px 20px}
pre.code-doc{margin:0;white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;line-height:1.6;color:var(--fg);background:var(--content);border:1px solid var(--bd);border-radius:10px;padding:12px}

/* Token stacked bars & tables */
.mini-bar{height:8px;border-radius:99px;background:var(--content);overflow:hidden;display:flex}
.stack-bar{height:16px;border-radius:6px;background:var(--content);overflow:hidden;display:flex}
.legend{display:flex;flex-wrap:wrap;gap:12px;font-size:12px;color:var(--sub)}
.lg-dot{width:8px;height:8px;border-radius:99px;display:inline-block;margin-right:5px;vertical-align:middle}
.two-col{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:14px}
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
.err-btn{width:100%;border:none;background:transparent;color:inherit;text-align:left;padding:7px 9px;border-radius:8px;cursor:pointer;margin-bottom:6px;display:flex;flex-direction:column;gap:5px}
.err-btn:hover{background:var(--content)}
.err-btn.active{background:var(--pri-soft)}
.thin-bar{height:7px;border-radius:99px;background:var(--content);overflow:hidden}
.empty{padding:26px 16px;text-align:center;color:var(--sub);background:var(--content);border:1px dashed var(--bd);border-radius:12px;font-size:12px}
.perm-checks{display:flex;flex-wrap:wrap;gap:8px;font-size:12px}
.perm-checks label{display:inline-flex;align-items:center;gap:4px;cursor:pointer;color:var(--sub)}
.q-list{border:1px solid var(--bd);border-radius:12px;overflow:hidden}
.q-item{display:flex;align-items:flex-start;gap:10px;padding:10px 13px;font-size:12px;border-bottom:1px solid var(--bd-soft);line-height:1.5}
.q-item:last-child{border-bottom:none}
.q-item.done{opacity:.6}
.field-lbl{font-size:12px;font-weight:600;margin-bottom:6px;display:block;color:var(--fg)}
.sys-strip{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.alert-item{padding:11px 14px;border-radius:10px;background:var(--err-soft);border:1px solid var(--err-bd);display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:12px;color:var(--err);flex-wrap:wrap}
.alert-item.warn{background:var(--warn-soft);border-color:var(--warn-bd);color:var(--warn)}
.modal-bg{position:fixed;inset:0;z-index:60;background:rgba(15,23,42,.48);backdrop-filter:blur(3px);display:flex;align-items:center;justify-content:center;padding:16px;opacity:0;pointer-events:none;transition:opacity .18s ease}
.modal-bg.open{opacity:1;pointer-events:auto}
.modal{background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:22px;width:min(480px,96vw);display:flex;flex-direction:column;gap:14px;box-shadow:0 20px 50px rgba(0,0,0,.25);transform:scale(.96);transition:transform .18s ease}
.modal-bg.open .modal{transform:scale(1)}
.toast{position:fixed;bottom:20px;right:20px;z-index:80;background:var(--card);border:1px solid var(--bd);border-left:4px solid var(--pri);border-radius:10px;padding:10px 14px;box-shadow:0 10px 30px rgba(0,0,0,.18);font-size:12px;font-weight:500;max-width:380px}
.toast.err{border-left-color:var(--err)}.toast.ok{border-left-color:var(--ok)}
.chev{display:inline-block;transition:transform .14s}
.chev.open{transform:rotate(90deg)}

@media (max-width:1180px){
  .span-8,.span-4,.span-7,.span-6,.span-5{grid-column:span 12}
  .kpi-4,.kpi-5{grid-template-columns:repeat(2,minmax(0,1fr))}

}
@media (min-width:761px){.mobile-account{display:none}}
.toolbar .tb-left{flex:1 1 540px}
.toolbar .sel-wrap,.toolbar select{max-width:100%}
.toolbar .seg{max-width:100%;flex-wrap:wrap}
@media (max-width:760px){
  .app{flex-direction:column}
  .app>aside{width:100%;height:auto;position:static;border-right:none;border-bottom:1px solid var(--bd)}
  .stat-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
  .side-top{padding:10px 12px;gap:10px}
  .nav-group{display:none}
  nav{flex-direction:row;overflow-x:auto;padding-bottom:2px}
  #admin-nav-group:not(.hidden){display:contents}
  .nav-btn{width:auto;white-space:nowrap;flex-shrink:0}
  .side-top{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center}
  .side-top nav{grid-column:1/-1}
  .mobile-account{display:flex;gap:14px}
  .toolbar .tb-left{flex-basis:100%}
  #analytics-filter-bar .seg{display:grid;grid-template-columns:repeat(5,1fr);width:100%}
  .toolbar .pill{padding:7px 6px}
  #analytics-filter-bar .pill{padding:7px 0;white-space:normal}
  #team-search,#mem-search{flex-basis:100%!important;max-width:none!important}
  .hdr-sub{display:none}
  .kcard .badge{max-width:100%;overflow-wrap:anywhere}
  .alert-card{flex-wrap:wrap}
  .team-dates{flex-wrap:wrap}
  .team-dates input{min-width:0;flex:1;width:115px}
  .stat-cell{padding:11px 12px}
  .side-foot{display:none}
  header{padding:10px 14px}
  main{padding:16px 14px 36px}
  .row-card,.sgroup-row{flex-direction:column;align-items:stretch;gap:12px}
  .mini-prog{width:100%;order:0}
  .row-right{justify-content:space-between;padding-top:10px;border-top:1px solid var(--bd-soft)}
  .row-cost{text-align:left}
  .kpi-3{grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
}
</style>
</head>
<body>
<div class="app">
  <aside>
    <div class="side-top">
      <button class="brand" onclick="switchView('my')">
        <div class="brand-logo">
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2L3 7l9 5 9-5-9-5z"/><path d="M3 12l9 5 9-5"/><path d="M3 17l9 5 9-5"/></svg>
        </div>
        <div>
          <div class="brand-name">SpecHub</div>
          <div class="brand-sub">研发协作台</div>
        </div>
      </button>
      <div class="mobile-account">
        <button class="btn-link" onclick="openAccountModal()">账号凭据</button>
        <button class="btn-link" onclick="doLogout()">退出</button>
      </div>
      <nav aria-label="工作台导航">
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

        <div class="nav-group">数据与排查</div>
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
          <div class="nav-group">系统管理</div>
          <button id="nav-orgs" class="nav-btn hidden" data-view="orgs" onclick="switchView('orgs')">
            <span class="nav-lbl">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="9" y="3" width="6" height="5" rx="1"/><rect x="2" y="16" width="6" height="5" rx="1"/><rect x="16" y="16" width="6" height="5" rx="1"/><path d="M12 8v4m0 0H5v4m7-4h7v4"/></svg>
              组织架构
            </span>
          </button>
          <button id="nav-roles" class="nav-btn hidden" data-view="roles" onclick="switchView('roles')">
            <span class="nav-lbl">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M12 2l7 4v6c0 5-3.5 9-7 10-3.5-1-7-5-7-10V6l7-4z"/><path d="M9 12l2 2 4-4"/></svg>
              角色权限
            </span>
          </button>
          <button id="nav-members" class="nav-btn hidden" data-view="members" onclick="switchView('members')">
            <span class="nav-lbl">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><circle cx="9" cy="8" r="3.5"/><path d="M2 20c0-3.3 3-6 7-6s7 2.7 7 6"/><path d="M17 11a3 3 0 1 0 0-6"/><path d="M22 20c0-2.7-2-4.9-5-5.6"/></svg>
              成员管理
            </span>
          </button>
          <button id="nav-settings" class="nav-btn hidden" data-view="settings" onclick="switchView('settings')">
            <span class="nav-lbl">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09c-.66 0-1.25.4-1.51 1z"/></svg>
              平台配置
            </span>
          </button>
        </div>
      </nav>
    </div>
    <div class="side-foot">
      <div class="user-row">
        <div id="foot-avatar" class="avatar">本</div>
        <div class="user-meta">
          <div id="foot-user" class="user-name">-</div>
          <div id="foot-role" class="user-role">加载中</div>
        </div>
      </div>
      <div class="foot-meta">
        <span><span class="dot-live"></span><span id="foot-db">在线</span></span>
        <span style="display:flex;gap:10px;align-items:center">
          <button class="btn-link" onclick="openAccountModal()">账号凭据</button>
          <button class="btn-link" onclick="doLogout()">退出</button>
        </span>
      </div>
    </div>
  </aside>

  <div class="main-wrap">
    <header>
      <div id="hdr-left" class="hdr-left">
        <h1 class="hdr-title">我的需求</h1>
        <p class="hdr-sub">前端和后端分别计为一项任务</p>
      </div>
      <div class="hdr-actions">
        <label class="chk"><input type="checkbox" id="auto-refresh" title="每 15 秒尝试刷新，编辑、确认和阅读文档时暂停" checked> 每 15 秒刷新</label>
        <button class="btn" id="theme-btn" onclick="toggleTheme()">深色模式</button>
        <button class="btn" onclick="refreshCurrent(true)">刷新</button>
        <button class="btn btn-pri" onclick="openModal('guide-modal')">发起需求指南</button>
      </div>
    </header>

    <main>
      <div id="refresh-warning" class="callout warn hidden" role="status"></div>
      <div id="history-limit" class="hidden" role="status" style="font-size:12px;color:var(--sub)">在办和暂停的需求全部显示。历史需求只加载最近更新的 300 条，列表筛选和统计仅覆盖已加载的数据。</div>
      <!-- VIEW: MY REQUIREMENTS -->
      <section id="view-my" style="display:flex;flex-direction:column;gap:20px"></section>

      <!-- VIEW: TEAM BOARD -->
      <section id="view-team" class="hidden" style="display:flex;flex-direction:column;gap:16px"></section>

      <!-- VIEW: FULL-WORKSPACE REQUIREMENT DETAIL -->
      <section id="view-detail" class="hidden" style="display:flex;flex-direction:column;gap:18px"></section>

      <!-- SHARED ANALYTICS FILTER BAR -->
      <div id="analytics-filter-bar" class="toolbar hidden">
        <div class="tb-left">
          <div class="seg" role="group" aria-label="统计时间范围">
            <button class="pill active" data-since="" onclick="setWindow('')">全部时间</button>
            <button class="pill" data-since="720" onclick="setWindow('720')">近 30 天</button>
            <button class="pill" data-since="168" onclick="setWindow('168')">近 7 天</button>
            <button class="pill" data-since="24" onclick="setWindow('24')">近 24 小时</button>
            <button class="pill" data-since="1" onclick="setWindow('1')">近 1 小时</button>
          </div>
          <span class="sel-wrap"><select id="metrics-org-sel" aria-label="按组织筛选" onchange="state.metricsOrgId=this.value;syncHash();loadMetricsOnly()"></select></span>
          <button id="btn-clr-morg" class="btn btn-sm hidden" onclick="state.metricsOrgId='';syncMetricsOrgSelect();syncHash();loadMetricsOnly()">恢复全部组织 ×</button>
          <label class="chk" style="margin-left:6px">
            <input type="checkbox" id="excl-cancel" onchange="loadMetricsOnly()"> 排除已作废需求
          </label>
        </div>
        <span id="analytics-hint" style="font-size:12px;color:var(--sub)"></span>
      </div>

      <!-- VIEW: EFFICIENCY METRICS (Analytical Chain: Deep-ink Anchor + Pure-SVG Trend + Sortable Org Drilldown + Textured Breakdown) -->
      <section id="view-efficiency" class="hidden" style="display:flex;flex-direction:column;gap:16px">
        <div id="eff-hero" class="two-col" style="align-items:stretch"></div>
        <div class="two-col" style="align-items:start">
          <div class="card span-7">
            <div class="sec-hdr"><div><h2 class="sec-title">组织效能对比</h2><p class="sec-sub">含下级组织。无返工指任务在代码确认时从未被退回。</p></div></div>
            <div id="eff-orgs-table" class="table-wrap"></div>
          </div>
          <div class="card span-5">
            <div class="sec-hdr"><div><h2 class="sec-title">各模型 Token 用量</h2><p class="sec-sub">实色表示输入，斜纹表示输出，反斜纹表示缓存命中。</p></div></div>
            <div id="chart-models"></div>
          </div>
        </div>
        <div class="two-col">
          <div class="card span-6">
            <div class="sec-hdr"><div><h2 class="sec-title">各角色耗时与 Token 用量</h2></div></div>
            <div id="roles-table" class="table-wrap"></div>
          </div>
          <div class="card span-6">
            <div class="sec-hdr"><div><h2 class="sec-title">人工确认结果与耗时</h2><p class="sec-sub">按确认次数统计，平平均等待时间只计已处理的请求。</p></div></div>
            <div id="gates-table" class="table-wrap"></div>
          </div>
        </div>
        <div class="card">
          <div class="sec-hdr"><div><h2 class="sec-title">代码规范检查与豁免</h2><p class="sec-sub">豁免率为已豁免项占该规则全部检查结果的比例。</p></div></div>
          <div id="rules-table" class="table-wrap"></div>
        </div>
      </section>

      <!-- VIEW: RUNTIME MONITORING (Alerts-First Triage) -->
      <section id="view-monitor" class="hidden" style="display:flex;flex-direction:column;gap:16px">
        <div id="mon-kpis" class="stat-strip"></div>
        <div class="two-col" style="align-items:start">
          <div class="card span-7">
            <div class="sec-hdr"><div><h2 class="sec-title">需跟进的任务</h2><p class="sec-sub">运行满 10 分钟仍未返回结果的任务会在这里显示。</p></div></div>
            <div id="mon-alerts" style="display:flex;flex-direction:column;gap:10px"></div>
          </div>
          <div class="card span-5">
            <div class="sec-hdr">
              <div><h2 class="sec-title">按错误码统计</h2><p class="sec-sub">点击错误码可筛选最近 20 条记录。</p></div>
              <button id="btn-clr-err" class="btn btn-sm hidden" onclick="clearErrFilter()">清除筛选 ×</button>
            </div>
            <div id="chart-errors"></div>
          </div>
        </div>
        <div class="two-col" style="align-items:start">
          <div class="card span-7">
            <div class="sec-hdr"><div><h2 class="sec-title">最近 20 条异常与拦截记录</h2><p id="err-filter-lbl" class="sec-sub">全部错误码</p></div></div>
            <div id="recent-errors-table" class="table-wrap"></div>
          </div>
          <div class="card span-5">
            <div class="sec-hdr">
              <div><h2 class="sec-title">MCP 工具调用统计</h2><p class="sec-sub">95% 的调用耗时不超过 P95 所示的值。</p></div>
              <div class="seg">
                <button class="pill active" data-sort="errors" onclick="setToolSort('errors')">异常</button>
                <button class="pill" data-sort="calls" onclick="setToolSort('calls')">调用</button>
                <button class="pill" data-sort="p95_ms" onclick="setToolSort('p95_ms')">P95</button>
              </div>
            </div>
            <div id="tools-table" class="table-wrap"></div>
          </div>
        </div>
      </section>

      <!-- VIEW: ORGANIZATIONS MANAGEMENT (ADMIN) -->
      <section id="view-orgs" class="hidden" style="display:flex;flex-direction:column;gap:16px"></section>

      <!-- VIEW: ROLES & PERMISSIONS (ADMIN) -->
      <section id="view-roles" class="hidden" style="display:flex;flex-direction:column;gap:16px"></section>

      <!-- VIEW: MEMBERS MANAGEMENT (ADMIN) -->
      <section id="view-members" class="hidden" style="display:flex;flex-direction:column;gap:16px"></section>

      <!-- VIEW: PLATFORM SETTINGS (ADMIN ONLY) -->
      <section id="view-settings" class="hidden" style="display:flex;flex-direction:column;gap:16px">
        <div class="card">
          <div class="sec-hdr"><div><h2 class="sec-title">服务状态</h2><p class="sec-sub">禅道、Apifox 等外部平台的个人凭据请在本机配置。</p></div></div>
          <div id="sys-strip" class="sys-strip"></div>
        </div>
        <div class="two-col">
          <div class="card span-5">
            <div class="sec-hdr"><div><h2 class="sec-title">项目配置</h2><p class="sec-sub">项目编码相同时会更新已有配置。</p></div></div>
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
            <div class="sec-hdr"><div><h2 class="sec-title">已登记项目与仓库</h2><p class="sec-sub">选择「编辑」可修改项目配置。</p></div></div>
            <div id="projects-table" class="table-wrap"></div>
          </div>
        </div>
      </section>
    </main>
  </div>
</div>

<!-- NEW STORY GUIDE MODAL -->
<div id="guide-modal" class="modal-bg" role="dialog" aria-modal="true" aria-labelledby="guide-modal-title" onclick="if(event.target===this)closeModal('guide-modal')">
  <div class="modal">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <h2 id="guide-modal-title" style="margin:0;font-size:15px;font-weight:700">在 OpenCode 中发起或继续需求</h2>
      <button class="btn btn-sm" aria-label="关闭说明弹窗" onclick="closeModal('guide-modal')">关闭</button>
    </div>
    <p style="margin:0;font-size:12px;color:var(--sub);line-height:1.6">切换到 <code>spechub</code>，按实际情况替换示例中的单号、路径或仓库名。创建后可在看板查看进度。</p>
    <pre class="code-doc">用 spechub 做禅道需求 #78155
用 spechub 做一个后端需求，文档在 ./req.docx，仓库 demo-service
继续 SH-20261225-02</pre>
  </div>
</div>

<!-- DYNAMIC SYSTEM MODAL -->
<div id="sys-modal" class="modal-bg" role="dialog" aria-modal="true" aria-labelledby="sys-modal-title" onclick="if(event.target===this && !state.modalLocked)closeModal('sys-modal')">
  <div class="modal" style="width:min(540px,96vw);max-height:88vh;overflow:auto">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:12px">
      <h2 id="sys-modal-title" style="margin:0;font-size:15px;font-weight:700">-</h2>
      <button id="sys-modal-x" class="btn btn-sm" aria-label="关闭弹窗" onclick="closeModal('sys-modal')">关闭</button>
    </div>
    <div id="sys-modal-body" style="display:flex;flex-direction:column;gap:12px"></div>
    <div id="sys-modal-foot" style="display:flex;justify-content:flex-end;gap:8px;padding-top:8px;border-top:1px solid var(--bd-soft)"></div>
  </div>
</div>

<div id="toast" class="toast hidden" role="status" aria-live="polite"></div>

<script>
const INITIAL_VIEW = "__INITIAL_VIEW__";
// One ordered workflow for the role strip, board lanes, detail timeline and metrics.
// Human decisions never count as worker agents.
const WORKFLOW = [
  { stage:"REQUIREMENT_RUNNING", key:"requirement", label:"需求分析", sub:"梳理业务范围", color:"var(--pri)" },
  { stage:"SCOPE_CONFIRMING", key:"confirm_design_scope", label:"范围确认", gate:1 },
  { stage:"DESIGN_RUNNING", key:"design", label:"方案设计", sub:"设计技术方案", color:"var(--c2)" },
  { stage:"DESIGN_CONFIRMING", key:"confirm_design", label:"方案确认", gate:2 },
  { stage:"DEVELOPMENT_RUNNING", key:"development", label:"代码开发", sub:"实现与自检", color:"var(--c1)" },
  { stage:"REVIEW_RUNNING", key:"code-review", label:"代码评审", sub:"独立审查变更", color:"var(--c4)" },
  { stage:"TEST_ANALYSIS_RUNNING", key:"test-analysis", label:"测试分析", sub:"静态分析与复测", color:"var(--c3)" },
  { stage:"CODE_CONFIRMING", key:"confirm_code", label:"代码确认", gate:3 },
  { stage:"DELIVERY_RUNNING", key:"delivery", label:"交付准备", sub:"整理交付材料", color:"var(--ok)" },
  { stage:"COMMIT_CONFIRMING", key:"git_authorize", label:"提交授权", gate:4 }
];
const AGENT_STEPS = WORKFLOW.filter(step => !step.gate);
const GATE_SHORT = Object.fromEntries(WORKFLOW.filter(step => step.gate).map(step => [step.key, step.label]));
const ROLE_LABELS = {orchestrator:"主会话调度", ...Object.fromEntries(AGENT_STEPS.map(step => [step.key, step.label]))};
const STAGE_TEXT = Object.fromEntries(WORKFLOW.map(step => [step.stage, step.label]));
Object.assign(STAGE_TEXT, {TWEAK_RUNNING:"代码微调", COMPLETED:"已交付"});
function currentStep(t){
  const stage = t.current_stage === "TWEAK_RUNNING" ? "DEVELOPMENT_RUNNING" : t.current_stage;
  return WORKFLOW.find(step => step.stage === stage);
}
const GATE_LABELS = {
  confirm_design_scope: "确认需求范围和待修改仓库",
  confirm_design: "确认技术方案",
  confirm_code: "确认代码变更、评审与测试结果",
  git_authorize: "授权提交和推送代码"
};

const STATUS_LABELS = {
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  in_flight: "进行中"
};
const DECISION_LABELS = { approve: "通过", reject: "退回", tweak: "微调", defer: "暂缓提交" };
const VIEW_META = {
  my:         ["我的需求", "前端和后端分别计为一项任务"],
  team:       ["团队看板", "前端和后端分别计为一项任务"],
  efficiency: ["效能度量", "按任务统计交付情况、耗时和 Token 用量"],
  monitor:    ["运行监控", "时间筛选只影响工具记录，不影响当前任务"],
  orgs:       ["组织架构", "管理组织层级和负责人"],
  roles:      ["角色权限", "设置各角色可查看的数据和可执行的操作"],
  members:    ["成员管理", "管理账号、所属组织和角色"],
  settings:   ["平台配置", "查看服务状态，设置项目和信任仓库"]
};
const DATA_SCOPE_LABELS = {
  all: "全部组织",
  org_and_children: "本组织及下级",
  self: "仅本人"
};

const state = {
  view: INITIAL_VIEW || "my",
  prevView: "my",
  me: null,
  stories: [],
  orgs: [],
  roles: [],
  permissionsCatalog: [],
  users: [],
  metrics: null,
  projects: [],
  teamLayout: "kanban",   // kanban | list
  teamRange: "7d",        // 7d | 30d | all | custom
  teamDateFrom: "",
  teamDateTo: "",
  teamShowAllDone: false,
  teamShowOrgStats: false,
  teamSearch: "",
  teamOrgId: "all",
  teamSide: "all",
  teamOwner: "all",
  metricsOrgId: "",
  selectedOrgId: null,
  orgIncludeChildren: true,
  selectedRoleId: null,
  roleDraftPerms: null,
  roleDraftScope: "org_and_children",
  memberSearch: "",
  memberOrgFilter: "all",
  memberRoleFilter: "all",
  memberStatusFilter: "all",
  modalLocked: false,
  pwdPromptShown: false,
  showCancelledMy: false,
  showCancelledTeam: false,
  selectedTrackId: null,
  detailTab: "overview",  // detailPages, history or phase-<workflow key>
  selectedArtifactId: null,
  selectedVersionId: null,
  artifactViewMode: null,
  showArtTechPath: false,
  artNavCollapsed: false,
  artSearchQuery: "",
  artStageCollapsed: {},
  jsonWrap: true,
  showCodeFindings: true,
  showFixedFindingsOnCode: false,
  artifactBodyCache: {},
  artifactVersionsCache: {},
  lastWarningsByTrack: {},
  _artLatestByKey: {},
  _artFetchInflight: {},
  _artVerInflight: {},
  traceData: null,
  artifactsData: null,
  toolSort: "errors",
  errFilter: null,
  sinceHours: "",
  effTrendMetric: "tracks", // tracks | tokens
  effTrendIdx: -1,
  effOrgSortKey: "total_tracks",
  effOrgSortAsc: false,
  bootLoaded: false,
  pendingConfirmCb: null,
  lastIssuedKey: ""
};

const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
const safeHttpUrl = u => {
  const s = String(u ?? "").trim();
  return /^https?:\/\//i.test(s) ? s : "";
};
const renderMrLink = (mr, cls="btn btn-sm") => {
  const url = safeHttpUrl(mr && mr.url);
  const label = `PR #${esc(mr && mr.mr_iid)}`;
  return url ? `<a class="${cls}" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${label}</a>` : `<span class="badge">${label}</span>`;
};
const sideLabel = t => (t.track_type === "frontend" || t.track_key === "frontend") ? "前端" : "后端";
const sideKey = t => (t.track_type === "frontend" || t.track_key === "frontend") ? "frontend" : "backend";
const fmtTok = n => {
  const v = Number(n) || 0;
  if (v >= 100000000) return (v / 100000000).toFixed(2).replace(/\.00$/, "") + "亿";
  if (v >= 10000) return (v / 10000).toFixed(1).replace(/\.0$/, "") + "万";
  return v.toLocaleString("zh-CN");
};
const fmtPct = v => ((Number(v) || 0) * 100).toFixed(1) + "%";
function fmtTs(iso){
  if(!iso) return "-";
  const d = new Date(iso);
  if(Number.isNaN(d.getTime())) return String(iso).replace("T"," ").slice(0,19);
  const p = n => String(n).padStart(2,"0");
  return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}
function fmtShortTs(iso){
  if(!iso) return "-";
  const d = new Date(iso);
  if(Number.isNaN(d.getTime())) return String(iso).slice(5,16);
  const now = new Date();
  const p = n => String(n).padStart(2,"0");
  const hm = `${p(d.getHours())}:${p(d.getMinutes())}`;
  if(d.toDateString() === now.toDateString()) return `今天 ${hm}`;
  const y = new Date(now); y.setDate(now.getDate()-1);
  if(d.toDateString() === y.toDateString()) return `昨天 ${hm}`;
  return `${p(d.getMonth()+1)}-${p(d.getDate())} ${hm}`;
}
function fmtDur(ms){
  if(ms == null || ms <= 0) return "-";
  const s = Math.round(ms/1000);
  if(s < 60) return s + "s";
  if(s >= 3600) return Math.floor(s/3600)+"h "+Math.floor(s%3600/60)+"m";
  return `${Math.floor(s/60)}m ${s%60}s`;
}
function srcText(s){
  if(s.external_source === "zentao" && s.external_ref) return `禅道 #${s.external_ref}`;
  if(s.external_source === "file") return "本地文档";
  return s.external_source || "对话/文档";
}
function toast(msg, kind=""){
  const el = $("toast");
  el.textContent = msg; el.className = "toast " + kind;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add("hidden"), 3200);
}
function isDarkTheme(){
  return (document.documentElement.getAttribute("data-theme") || "light") === "dark";
}
function applyTheme(t){
  document.documentElement.setAttribute("data-theme", t);
  const tb = $("theme-btn");
  if(tb) tb.textContent = t === "dark" ? "浅色模式" : "深色模式";
}
function toggleTheme(){
  const next = isDarkTheme() ? "light" : "dark";
  localStorage.setItem("spechub_theme", next); applyTheme(next);
  if(state.view === "detail" && state.detailTab === "artifacts"){
    const found = findTrack(state.selectedTrackId);
    const active = resolveActiveArtifact(state.artifactsData || []);
    if(found && active) mountArtifactPreview(found.story, found.track, state.traceData, active);
  }
}
function initTheme(){
  const saved = localStorage.getItem("spechub_theme");
  const sysDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (sysDark ? "dark" : "light"));
}
function openModal(id){ $(id).classList.add("open"); }
function closeModal(id){ $(id).classList.remove("open"); }
function togglePwdField(id, btn){
  const el = $(id); if(!el) return;
  const show = el.type === "password";
  el.type = show ? "text" : "password";
  if(btn) btn.textContent = show ? "隐藏" : "显示";
}
async function withBtnLoading(btn, fn){
  if(!btn) return await fn();
  if(btn.disabled) return;
  const orig = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = `<span class="spin"></span> 处理中…`;
  try { return await fn(); }
  finally { btn.disabled = false; btn.innerHTML = orig; }
}
function openConfirmModal({ title, desc, warn="", okText="确认执行", danger=true, onConfirm }){
  state.pendingConfirmCb = onConfirm;
  openSysModal(
    title,
    `<p style="margin:0;font-size:13px;color:var(--fg-2);line-height:1.6">${esc(desc)}</p>`
    + (warn ? `<div class="callout err" style="padding:10px 12px"><div class="callout-desc" style="margin:0;color:var(--err)">${esc(warn)}</div></div>` : ""),
    `<button class="btn" onclick="closeModal('sys-modal')">取消（Esc）</button>`
    + `<button id="sys-confirm-ok" class="btn ${danger?'btn-err-solid':'btn-pri'}" onclick="runSysConfirm(this)">${esc(okText)}</button>`,
    false
  );
}
async function runSysConfirm(btn){
  const cb = state.pendingConfirmCb;
  if(!cb) return;
  await withBtnLoading(btn, async () => {
    await cb();
  });
}
function syncHash(){
  let h = `#/${state.view}`;
  if(state.view === "detail" && state.selectedTrackId){
    h = `#/detail/${encodeURIComponent(state.selectedTrackId)}?tab=${encodeURIComponent(state.detailTab || "overview")}`;
  } else if(state.view === "team" && state.teamOrgId && state.teamOrgId !== "all"){
    h = `#/team?org=${encodeURIComponent(state.teamOrgId)}`;
  } else if((state.view === "efficiency" || state.view === "monitor") && state.metricsOrgId){
    h = `#/${state.view}?org=${encodeURIComponent(state.metricsOrgId)}`;
  }
  try{
    if(location.hash !== h){
      if(location.protocol === "http:" || location.protocol === "https:"){
        history.pushState(null, "", h);
      } else {
        location.hash = h;
      }
    }
  }catch(_e){
    try{ location.hash = h; }catch(_e2){}
  }
}
function parseHashRoute(){
  let raw = "";
  try{ raw = (location.hash || "").replace(/^#\/?/, ""); }catch(_e){ return null; }
  if(!raw) return null;
  const [path, qs] = raw.split("?");
  const segs = path.split("/");
  const params = new URLSearchParams(qs || "");
  if(segs[0] === "detail" && segs[1]){
    try { return { view: "detail", trackId: decodeURIComponent(segs[1]), tab: params.get("tab") || "overview" }; }
    catch { return null; }
  }
  if(["my","team","efficiency","monitor","orgs","roles","members","settings"].includes(segs[0])){
    return { view: segs[0], org: params.get("org") || "" };
  }
  return null;
}
function applyHashRoute(fromNavEvent=false){
  const r = parseHashRoute();
  if(!r) return false;
  if(r.view === "detail" && r.trackId){
    if(state.selectedTrackId !== r.trackId) resetDetail(r.trackId);
    state.detailTab = r.tab || "overview";
    switchView("detail", true);
    if(findTrack(r.trackId)) reloadDetail();
    return true;
  }
  if(r.view === "team"){
    state.teamOrgId = r.org || "all";
  } else if(r.view === "efficiency" || r.view === "monitor"){
    if(r.org !== state.metricsOrgId){
      state.metricsOrgId = r.org || "";
      syncMetricsOrgSelect();
      if(fromNavEvent) loadMetricsOnly();
    }
  }
  switchView(r.view, true);
  return true;
}

async function api(path, opts={}){
  try{
    const r = await fetch(path, { ...opts, headers: { "Content-Type":"application/json", ...(opts.headers||{}) }, credentials: "same-origin" });
    if(r.status === 401){
      location.href = "/login";
      return { ok:false, message:"登录已失效" };
    }
    const data = await r.json();
    if(!data || typeof data !== "object") return {ok:false, message:"服务返回的数据格式不正确"};
    if(!r.ok) return {...data, ok:false, message:data.message || "请求失败 (HTTP "+r.status+")"};
    return data;
  } catch {
    const read = !opts.method || opts.method === "GET";
    return {ok:false, message:read ? "未能获取数据，请检查连接后刷新" : "未收到有效回执，请刷新核实操作结果后再重试"};
  }
}
async function doLogout(){
  await fetch("/api/v1/auth/logout", { method: "POST", credentials: "same-origin" });
  localStorage.removeItem("spechub_key");
  location.href = "/login";
}
function hasPerm(code){
  return !!(state.me && Array.isArray(state.me.permissions) && state.me.permissions.includes(code));
}
function canMutateTrack(t){
  if(t && typeof t.can_mutate === "boolean") return t.can_mutate;
  if(!state.me) return false;
  if(state.me.role_code === "admin") return true;
  if(!t.owner_username || t.owner_username === state.me.username) return hasPerm("workflow:participate") || hasPerm("workflow:manage_others");
  return hasPerm("workflow:manage_others");
}
function flattenOrgTree(list, parentId=null, depth=0){
  const out = [];
  const children = (list || []).filter(o => (o.parent_id || null) === parentId);
  children.forEach(o => {
    out.push({ ...o, depth });
    out.push(...flattenOrgTree(list, o.org_id, depth + 1));
  });
  if(parentId === null && out.length < (list || []).length){
    const seen = new Set(out.map(x => x.org_id));
    (list || []).forEach(o => { if(!seen.has(o.org_id)) out.push({ ...o, depth: 0 }); });
  }
  return out;
}
function orgDescendantSet(list, rootId){
  const set = new Set([rootId]);
  let changed = true;
  while(changed){
    changed = false;
    (list || []).forEach(o => {
      if(o.parent_id && set.has(o.parent_id) && !set.has(o.org_id)){ set.add(o.org_id); changed = true; }
    });
  }
  return set;
}
function buildOrgOptionsHtml(selectedVal, allLabel="", excludeSubtreeOf=null){
  const blocked = excludeSubtreeOf ? orgDescendantSet(state.orgs, excludeSubtreeOf) : null;
  let html = allLabel ? `<option value="${allLabel==='__EMPTY__'?'':'all'}" ${(selectedVal==='all'||selectedVal==='')?'selected':''}>${esc(allLabel==='__EMPTY__'?'全部组织':allLabel)}</option>` : "";
  flattenOrgTree(state.orgs).forEach(o => {
    if(blocked && blocked.has(o.org_id)) return;
    const indent = o.depth ? "　".repeat(o.depth) + "└ " : "";
    html += `<option value="${esc(o.org_id)}" ${selectedVal===o.org_id?'selected':''}>${indent}${esc(o.name)}</option>`;
  });
  return html;
}
function openSysModal(title, bodyHtml, footHtml, locked=false){
  state.modalLocked = !!locked;
  $("sys-modal-title").textContent = title;
  $("sys-modal-body").innerHTML = bodyHtml;
  $("sys-modal-foot").innerHTML = footHtml;
  $("sys-modal-x").classList.toggle("hidden", !!locked);
  openModal("sys-modal");
}
function isMyTrack(t){
  const myName = state.me ? state.me.username : "";
  return !myName || t.owner_username === myName;
}
function findTrack(trackId){
  for(const s of state.stories){
    for(const t of (s.tracks||[])){
      if(t.track_id === trackId) return { story: s, track: t };
    }
  }
  return null;
}
function isRunningStage(stage){ return String(stage || "").endsWith("_RUNNING"); }
function wakeStatusOf(t){
  const w = t && t.auto_wake;
  if(!w) return "idle";
  if(w.wake_status) return String(w.wake_status);
  return w.just_triggered ? "delivered" : "idle";
}
function isAutoWaking(t){
  const ws = wakeStatusOf(t);
  return t.status === "active" && !t.pending_gate && isRunningStage(t.current_stage) && !t.has_active_run && (ws === "delivering" || ws === "delivered");
}
function isWakeFailed(t){
  return t.status === "active" && !t.pending_gate && isRunningStage(t.current_stage) && !t.has_active_run && wakeStatusOf(t) === "failed";
}
function waitingForCodeRequest(t){
  return t.status === "active" && t.current_stage === "CODE_CONFIRMING" && !t.pending_gate &&
    !t.has_active_run && ["skipped","no_retest"].includes(t.workflow?.test) &&
    !["delivering","delivered"].includes(wakeStatusOf(t));
}
function manualChecks(progress){
  return Number(progress?.counts?.NEEDS_CONFIRMATION || 0) + Number(progress?.counts?.UNVERIFIED || 0);
}
function testProgressText(p, current){
  const matches = Number(p.counts.MATCH);
  const round = current ? `本轮 ${matches - Number(p.historical_match)}/${Number(p.current_count)} 符合` : "本轮未复核";
  const manual = manualChecks(p);
  return `${round}，累计 ${matches}/${Number(p.total)} 符合` + (manual ? `，${manual} 条需人工核实` : "");
}
function isWaitingResume(t){
  return t.status === "active" && !t.pending_gate && isRunningStage(t.current_stage) && !t.has_active_run && !isAutoWaking(t) && !isWakeFailed(t);
}
function isDeferredCommit(t){
  return t.status === "active" && !t.pending_gate && t.current_stage === "COMMIT_CONFIRMING" && !!t.last_deferred_gate;
}
function receiptNotice(info){
  if(!info) return null;
  if(info.state==="pending"){
    const delayed = Date.now()-Date.parse(info.since) >= 90000;
    return {label:"待记账", tone:delayed?"warn":"pri", attention:delayed,
      desc:delayed ? "回执已提交，尚未记账。请在终端核对本轮执行和回执，确认一致后继续记账，请勿重复派发。" : "回执已提交，正在等待记账。请勿重复派发。"};
  }
  if(info.state==="record_failed") return {label:"补记失败", tone:"err", attention:true,
    desc:"自动补记多次未成功。请核对终端报错、代码版本和本轮产物，处理后再记账，请勿重复派发。"};
  if(info.state!=="invalid") return null;
  const reason = ({
    RECEIPT_OUTCOME_INVALID:"缺少有效的执行结果 outcome。",
    RECEIPT_MISMATCH:"回执与当前执行不匹配。",
    RECEIPT_SECRET:"回执包含执行凭证，请移除凭证并核对执行结果。",
    RECEIPT_REVIEW_INVALID:"评审结论、代码指纹、报告路径或问题清单不完整。",
    RECEIPT_TEST_INVALID:"回执缺少测试结论。"
  })[info.code] || "回执格式不正确。";
  return {label:"回执异常", tone:"err", attention:true, desc:reason+"请由原角色核实并重新提交本轮回执，请勿重复派发。"};
}
function activeReceipt(t){
  return t.status==="active" && t.has_active_run ? receiptNotice(t.receipt_status) : null;
}
function receiptAlerts(metrics){
  return (metrics?.receipt_alerts || []).filter(item => receiptNotice(item.receipt_status)?.attention);
}
function longRunning(t){
  // Same ten-minute signal as the monitor. An open Run alone cannot prove that the client is still working.
  return !activeReceipt(t) && t.has_active_run && t.active_run_started_at && Date.now()-Date.parse(t.active_run_started_at) >= 600000;
}
function needsAttention(t){
  return t.status === "blocked" || (t.status === "active" &&
    (t.pending_gate || waitingForCodeRequest(t) || isWaitingResume(t) || isDeferredCommit(t) || isWakeFailed(t) || activeReceipt(t)?.attention || longRunning(t)));
}
function statusMeta(t){
  const stage = currentStep(t);
  const label = t.current_stage === "TWEAK_RUNNING" ? "代码微调"
    : (stage?.key === "test-analysis" && t.workflow?.test_mode === "retest" ? "失败项复测" : stage?.label || "任务");
  const meta = (label, tone, sub) => ({label, tone, sub, cls:tone ? "b-"+tone : "", dot:"var(--"+(tone||"sub")+")"});
  if(t.status === "cancelled") return meta("已作废","","已作废");
  if(t.status === "blocked") return meta(label+" · 已暂停","err","已暂停");
  if(t.status === "completed") return meta("已交付","ok","已完成");
  if(t.pending_gate) return meta("待"+(GATE_SHORT[t.pending_gate.gate_type] || label),"warn","待确认");
  const receipt = activeReceipt(t);
  if(receipt) return meta(label+" · "+receipt.label,receipt.tone,receipt.label);
  if(isDeferredCommit(t)) return meta("已暂缓提交","warn","暂缓提交");
  if(waitingForCodeRequest(t)) return meta("待终端发起代码确认","warn","待发起");
  if(stage?.gate){
    if(t.workflow?.commit_authorized && stage.gate === 4) return meta("已授权 · 等待提交结果","pri","待提交");
    return meta(label+" · 待发起","","待发起");
  }
  if(isAutoWaking(t)) return meta(label+" · 唤醒中","pri","唤醒中");
  if(isWakeFailed(t)) return meta(label+" · 唤醒失败","err","唤醒失败");
  if(isWaitingResume(t)){
    if(stage?.key === "test-analysis" && t.workflow?.test === "need_human") return meta(label+" · 待澄清","warn","待澄清");
    if(stage?.key === "test-analysis" && t.workflow?.test === "failed") return meta(label+" · 执行失败","err","执行失败");
    return meta(label+" · 待接手","warn","待接手");
  }
  if(longRunning(t)) return meta(label+" · 长时间未结束","warn","待核实");
  return meta(label+"中","pri",t.current_stage === "TWEAK_RUNNING" ? "微调中" : label === "失败项复测" ? "复测中" : "进行中");
}
function workflowSteps(t){
  const info = t.workflow || {};
  const current = t.status === "completed" ? WORKFLOW.length : WORKFLOW.indexOf(currentStep(t));
  const sm = statusMeta(t);
  return WORKFLOW.map((st, idx) => {
    const active = current === idx && t.status !== "cancelled";
    let tone = "", sub = "未开始", compact = st.label;
    if(idx === current){
      tone = sm.tone;
      sub = sm.sub;
      if(t.current_stage === "TWEAK_RUNNING") compact = "代码微调";
    } else if(idx < current){
      tone = "done";
      sub = st.gate ? "已确认" : "已完成";
      if(st.key === "requirement" && info.shared_requirement) sub = "复用需求";
      if(st.key === "code-review" && info.review_reused){
        tone = "skip"; sub = "沿用上轮"; compact = "沿用评审";
      }
      if(st.key === "test-analysis"){
        if(info.test === "completed"){
          const verdicts = {MATCH:"静态符合", MISMATCH:"存在偏差", NEEDS_CONFIRMATION:"待确认", UNVERIFIED:"证据不足"};
          sub = verdicts[info.test_conclusion] || "已分析";
          const manual = manualChecks(info.test_progress);
          if(manual && info.test_conclusion === "MATCH"){
            tone = "warn"; sub = manual+" 条待核实"; compact = "待核实";
          } else if(info.test_conclusion && info.test_conclusion !== "MATCH"){
            tone = info.test_conclusion === "MISMATCH" ? "err" : "warn";
            compact = info.test_conclusion === "MISMATCH" ? "存在偏差" : "待核实";
          }
        } else {
          tone = "skip";
          sub = ({skipped:"已跳过", no_retest:"无需复测"})[info.test] || "无记录";
          compact = ({skipped:"跳过测试", no_retest:"无需复测"})[info.test] || "无记录";
        }
      }
    }
    return {...st, active, tone, sub, compact};
  });
}
function renderMiniProgress(t){
  const cells = workflowSteps(t).filter(step => !step.gate).map(step =>
    `<li class="flow-cell ${step.tone}" ${step.active?'aria-current="step"':""} title="${step.label} · ${step.sub}" aria-label="${step.label} · ${step.sub}">${step.compact}</li>`
  ).join("");
  return `<ol class="mini-prog" aria-label="六个 Agent 阶段">${cells}</ol>`;
}
function renderJourney(t,focus=null,tr=null){
  return workflowSteps(t).map(step => {
    const symbol = step.tone === "done" ? "✓" : step.tone === "skip" ? "—" :
      step.tone === "err" || (!step.active && step.tone === "warn") ? "!" : step.gate || "";
    const rows=step.gate?tr?.gates:tr?.runs;
    const records=(rows||[]).filter(r=>(step.gate?r.gate_type:r.role)===step.key);
    const last=records.at(-1);
    const at=last?.decided_at||last?.finished_at;
    const meta=step.sub==="未开始"?"":!["已完成","已确认"].includes(step.sub)?step.sub:
      records.length>1?records.length+" 轮":at?fmtShortTs(at).slice(-5):step.sub;
    const tab=t.pending_gate?.gate_type===step.key||step.active&&t.status==="blocked"?"confirm":"phase-"+step.key;
    return `<li class="jstep ${step.gate ? "human" : "worker"} ${step.tone}" ${step.active?'aria-current="step"':""}>
      <button class="phase-btn" type="button" data-phase="${step.key}" data-act="detail-tab" data-tab="${tab}" aria-pressed="${focus===step.key}" aria-label="${step.label}，${esc(step.sub)}，查看节点记录">
      <span class="jcircle" aria-hidden="true">${symbol}</span>
      <span class="jlbl">${step.label}</span>
      ${meta?`<span class="jsub">${esc(meta)}</span>`:""}
      </button>
    </li>`;
  }).join("");
}

function formatEventHuman(ev){
  const p = ev.detail || {};
  switch(ev.title){
    case "story_created":
      return { cls: "", title: "创建需求", desc: `来源：${p.external_source==="zentao" && p.external_ref ? `禅道 #${p.external_ref}` : (p.external_source||"对话/文档")}` };
    case "track_initialized":
      return { cls: "", title: "创建任务", desc: `规范：${p.stack_profile||"-"}` };
    case "track_dispatched":
      return { cls: "", title: `开始${ROLE_LABELS[p.role]||p.role||"子任务"}`, desc: "" };
    case "test_analysis_decided":
      if(p.trigger_source === "manual_override") return { cls:"", title:"调整测试策略", desc:p.reason || p.policy };
      return { cls:"", title:p.depth === "skip" ? (p.skip_code === "no_mismatch" ? "无需复测" : "本轮跳过测试分析") : "安排测试分析", desc:p.reason || "" };
    case "stage_changed":
      if(!p.role) return { cls:"", title:"流程已更新", desc:STAGE_TEXT[p.to] || p.to || "-" };
      return { cls: "ok", title: `完成${ROLE_LABELS[p.role]||p.role||"当前阶段"}`, desc: `推进至：${STAGE_TEXT[p.to]||p.to||"-"}` };
    case "gate_requested":
      return { cls: "warn", title: `发起${GATE_SHORT[p.gate_type]||"人工确认"}`, desc: "" };
    case "gate_decided": {
      const d = DECISION_LABELS[p.decision] || p.decision || "处理";
      return { cls: p.decision==="approve"?"ok":(p.decision==="reject"?"err":"warn"), title: `${GATE_SHORT[p.gate_type]||"确认"} · ${d}`, desc: [p.channel==="web" ? "网页端" : (p.channel==="terminal" ? "终端" : ""), p.decision==="defer" ? "" : (p.gate_type==="git_authorize" && p.decision==="approve" ? "等待提交结果" : STAGE_TEXT[p.next_stage])].filter(Boolean).join(" · ") };
    }
    case "run_paused_need_human": {
      const qs = Array.isArray(p.questions) && p.questions.length ? p.questions.join("；") : "等待补充业务确认";
      return { cls: "warn", title: `${ROLE_LABELS[ev.actor]||ev.actor||"AI"}暂停并请求确认`, desc: qs };
    }
    case "circuit_broken":
      return { cls: "err", title: "连续失败触发自动暂停", desc: `已达 ${p.consecutive_fail_count||3} 次上限，等待排查后恢复` };
    case "circuit_reset":
      return { cls: "ok", title: "已解除暂停", desc: p.reason || "已清零失败计数" };
    case "lint_exempted":
      return { cls: "warn", title: "已批准规则豁免", desc: `${(p.rule_codes||[]).join("、")} · 理由：${p.reason||"-"}` };
    case "story_cancelled":
    case "track_cancelled":
      return { cls: "err", title: ev.title === "track_cancelled" ? "任务已作废" : "需求已作废", desc: p.reason || "人工取消" };
    case "track_completed":
      return { cls: "ok", title: "交付完成", desc: "" };
    default:
      return { cls: "", title: ev.title, desc: Object.keys(p).length ? JSON.stringify(p) : "" };
  }
}
function parseSummaryPoints(text){
  const raw = String(text || "").trim();
  if(!raw) return [];
  const parts = raw.split(/[；;\n]+/).map(s => s.replace(/^[①②③④⑤⑥⑦⑧⑨⑩\-\*\d\.、\s]+/, "").trim()).filter(s => s.length >= 4);
  if(parts.length >= 2) return parts.slice(0, 6);
  return [raw];
}
function artifactMeta(a, story){
  const p = String((a && a.rel_path) || "").replace(/\\/g, "/");
  const lower = p.toLowerCase();
  const rawName = p.split("/").pop() || p;
  const baseNoExt = rawName.replace(/\.[^.]+$/, "");
  const ext = (rawName.includes(".") ? rawName.split(".").pop() : "").toLowerCase();
  const hasZh = /[\u4e00-\u9fa5]/.test(baseNoExt);
  const scope = a && a.track_id ? (lower.includes("/frontend/") ? "前端" : "后端") : "全端共享";

  const namedDocs=new Map([
    ["api_draft.json",[2,"接口契约草案","拟定的接口与字段"]],
    ["delivery.html",[4,"研发交付说明书","代码提交范围、接口文档与环境配置"]],
    ["commit-notes.md",[4,"逐仓提交说明","各工程的提交信息"]],
    ["api_final.json",[4,"最终接口契约","交付时的接口与字段"]],
    ["commit_message.md",[4,"提交说明","本次提交的说明文本"]],
    ["mr_description.md",[4,"合并请求说明","合并范围与变更说明"]],
    ["release-checklist.md",[4,"发布检查清单","交付前的核对事项"]]
  ]);
  const named=namedDocs.get(rawName.toLowerCase());
  if(named&&lower.includes(named[0]===2?"02-design/":"04-delivery/")){
    const [stage,name,shortDesc]=named;
    return {stage,scope,name,shortDesc,label:name,badge:stage===2?"设计方案":"交付材料",cls:"b-pri"};
  }
  if(lower.endsWith("/01-analysis/requirement.html")){
    return {stage:1, scope, name:"需求分析报告", shortDesc:"业务规则、保留行为与验收场景", label:"需求分析报告", badge:"需求分析", cls:"b-pri"};
  }
  if(lower === "01-requirement/req.md"){
    const locked = story && story.req_status === "confirmed";
    return {
      stage: 1, scope, name: "需求说明书",
      shortDesc: locked ? "已锁定只读 · 共享基线" : "待确认锁定 · 共享基线",
      label: locked ? "原始需求基线（已锁定只读）" : "需求原文（待确认）",
      badge: locked ? "已锁定" : "待确认", cls: locked ? "b-ok" : "b-warn"
    };
  }
  if(lower === "01-requirement/raw-source.md" || rawName.toLowerCase() === "raw-source.md"){
    return { stage: 1, scope, name: "原始需求来源备份", shortDesc: "外部单据抓取原稿", label: "原始需求来源备份", badge: "只读备份", cls: "" };
  }
  if(lower === "01-requirement/clarifications.md" || rawName.toLowerCase() === "clarifications.md"){
    return { stage: 1, scope, name: "需求补充澄清记录", shortDesc: "后续沟通追加口径", label: "需求补充澄清记录", badge: "补充澄清", cls: "b-pri" };
  }
  if(lower.endsWith("/01-scope-decisions.md") || rawName.toLowerCase() === "01-scope-decisions.md"){
    return { stage: 2, scope, name: "本端范围确认单", shortDesc: "仓库清单与范围裁剪口径", label: "本端范围确认单", badge: "范围确认", cls: "b-pri" };
  }
  if(lower === "02-design/design.html" || lower.endsWith("/02-design/design.html")){
    return { stage: 2, scope, name: "技术设计说明书", shortDesc: "方案取舍、代码依据与验收场景", label: "技术设计说明书", badge: "设计说明", cls: "b-pri" };
  }
  if(lower === "02-design/design.md" || lower.endsWith("/02-design/design.md") || rawName.toLowerCase() === "design.md"){
    return { stage: 2, scope, name: "技术设计方案", shortDesc: "改动清单、接口与回滚方案", label: "技术设计方案", badge: "设计方案", cls: "b-pri" };
  }
  if(ext === "sql" || lower.endsWith("/ddl.sql") || lower === "02-design/ddl.sql"){
    const cn = hasZh ? baseNoExt : "数据库变更脚本";
    return { stage: 2, scope, name: cn, shortDesc: "表结构与索引变更语句", label: cn, badge: "数据库脚本", cls: "b-warn" };
  }
  if(lower.includes("contract") || lower.includes("openapi") || (lower.includes("api") && (ext === "json" || ext === "yaml" || ext === "yml" || ext === "md"))){
    const cn = hasZh ? baseNoExt : "接口契约文档";
    return { stage: 2, scope, name: cn, shortDesc: "前后端联调接口定义", label: cn, badge: "接口契约", cls: "b-pri" };
  }
  if(lower.includes("/03-development/") && lower.endsWith("/development.html")){
    return { stage: 3, scope, name: "开发实施与自检记录", shortDesc: "功能实现、真实文件差异、验证记录和待核实项", label: "开发实施与自检记录", badge: "开发记录", cls: "b-pri" };
  }
  if(lower.includes("/03-review/") && lower.endsWith("/sql-review.html")){
    return {stage: 3, scope, name: "SQL 评审报告", shortDesc: "逐项审查、依据与结论", label: "SQL 评审报告", badge: "SQL 评审", cls: "b-pri"};
  }
  if(lower.includes("03-review/") || lower.includes("review")){
    const project=baseNoExt.match(/^(.+?)_(?:story|bug|hotfix)_/i)?.[1];
    const cn = project ? project+" · 代码评审" : hasZh ? baseNoExt : "独立代码评审报告";
    return { stage: 3, scope, name: cn, shortDesc: "变更范围、风险与规范复核", label: cn, badge: "代码评审", cls: "b-ok" };
  }
  if(ext === "diff" || ext === "patch"){
    const cn = hasZh ? baseNoExt : "代码变更差异";
    return { stage: 3, scope, name: cn, shortDesc: "逐行增删变更对比", label: cn, badge: "变更差异", cls: "" };
  }
  if(lower.includes("03-test/")){
    if(rawName.toLowerCase() === "test-report.html"){
      return { stage: 3, scope, name: "独立测试分析报告", shortDesc: "业务预期对照与偏差结论", label: "独立测试分析报告", badge: "测试报告", cls: "b-pri" };
    }
    if(rawName.toLowerCase() === "test-cases.html"){
      return { stage: 3, scope, name: "测试用例清单", shortDesc: "静态推演场景与边界用例", label: "测试用例清单", badge: "测试用例", cls: "b-pri" };
    }
    if(rawName.toLowerCase() === "test-plan.json"){
      return { stage: 3, scope, name: "测试预期基线", shortDesc: "需求阶段冻结的预期用例", label: "测试预期基线", badge: "测试基线", cls: "" };
    }
    if(rawName.toLowerCase() === "test-result.json"){
      return { stage: 3, scope, name: "测试分析结果数据", shortDesc: "结构化结论与证据明细", label: "测试分析结果数据", badge: "测试结果", cls: "" };
    }
    const cn = hasZh ? baseNoExt : "测试分析产物";
    return { stage: 3, scope, name: cn, shortDesc: "独立测试分析过程资料", label: cn, badge: "测试分析", cls: "b-pri" };
  }
  if(lower.includes("03-development/") || lower.includes("self-check") || lower.includes("test")){
    const cn = hasZh ? baseNoExt : "开发自检说明";
    return { stage: 3, scope, name: cn, shortDesc: "实现要点与自测验证", label: cn, badge: "开发自检", cls: "" };
  }
  if(lower.includes("04-delivery/") || lower.includes("delivery") || lower.includes("release")){
    const cn = hasZh ? baseNoExt : "交付与合入说明";
    return { stage: 4, scope, name: cn, shortDesc: "上线影响评估与合入摘要", label: cn, badge: "交付说明", cls: "b-ok" };
  }
  if(lower.startsWith("01-requirement/")){
    const cn = hasZh ? baseNoExt : "需求补充附件";
    return { stage: 1, scope, name: cn, shortDesc: "需求阶段归档资料", label: cn, badge: "需求资料", cls: "" };
  }
  if(lower.includes("02-design/")){
    const cn = hasZh ? baseNoExt : "设计补充文档";
    return { stage: 2, scope, name: cn, shortDesc: "方案设计阶段归档资料", label: cn, badge: "设计资料", cls: "b-pri" };
  }
  const extCnMap = { md: "说明文档", html: "网页预览文档", json: "结构化数据文档", yaml: "配置文档", yml: "配置文档", xml: "接口配置文档", sh: "自动化脚本" };
  const fallbackName = hasZh ? baseNoExt : (extCnMap[ext] || "研发过程文档");
  return { stage: 5, scope, name: fallbackName, shortDesc: `${scope} · 第 ${a.version} 版`, label: fallbackName, badge: a.track_id ? scope : "共享", cls: a.track_id ? "b-pri" : "" };
}
function downloadTextFile(filename, content){
  try{
    const blob = new Blob([String(content ?? "")], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    return true;
  }catch(_e){
    return false;
  }
}
function fmtBytes(n){
  const b = Number(n || 0);
  if(b >= 1024 * 1024) return (b / (1024 * 1024)).toFixed(1) + " MB";
  if(b >= 1024) return (b / 1024).toFixed(1) + " KB";
  return b + " B";
}
function isReceiptArtifact(a){
  const p = String((a && a.rel_path) || "").replace(/\\/g, "/").toLowerCase();
  const name = p.split("/").pop() || "";
  return p.includes("/receipts/") || p.includes("/.receipts/") || p.startsWith("receipts/") || /^exec_.*\.json$/.test(name) || (a && a.kind === "receipt");
}
function artifactSortRank(a){
  const p = String((a && a.rel_path) || "").replace(/\\/g, "/").toLowerCase();
  if(p === "01-requirement/req.md") return 0;
  if(p.endsWith("/01-analysis/requirement.html")) return 5;
  if(p.startsWith("01-requirement/")) return 10;
  if(p.endsWith("/01-scope-decisions.md") || p === "01-scope-decisions.md") return 15;
  if(p.endsWith("/02-design/design.html")) return 19;
  if(p === "02-design/design.md" || p.endsWith("/02-design/design.md")) return 20;
  if(p.endsWith("/ddl.sql") || p === "02-design/ddl.sql") return 25;
  if(p.includes("02-design/")) return 30;
  if(p.includes("03-development/") || p.includes("review")) return 40;
  if(p.includes("03-test/")) return 45;
  if(p.includes("04-delivery/")) return 50;
  return 60;
}
function splitAndSortArtifacts(arts){
  const docs = [];
  const receipts = [];
  (arts || []).forEach(a => {
    if(isReceiptArtifact(a)) receipts.push(a);
    else docs.push(a);
  });
  const cmp = (x, y) => {
    const d = artifactSortRank(x) - artifactSortRank(y);
    return d !== 0 ? d : String(x.rel_path || "").localeCompare(String(y.rel_path || ""));
  };
  docs.sort(cmp);
  receipts.sort((x, y) => String(y.rel_path || "").localeCompare(String(x.rel_path || "")));
  return { docs, receipts };
}
function resolveActiveArtifact(arts){
  const { docs } = splitAndSortArtifacts(arts || []);
  if(!docs.length) return null;
  if(state.selectedArtifactId){
    const hit = docs.find(a => a.artifact_id === state.selectedArtifactId);
    if(hit) return hit;
  }
  return docs[0];
}
function artVerCacheKey(storyId, trackId, relPath){
  return `${storyId}::${trackId || ""}::${relPath || ""}`;
}
function artifactTypeSpec(relPath){
  const p = String(relPath || "").toLowerCase();
  if(p.endsWith(".md") || p.endsWith(".markdown")) return { kind: "md", defaultMode: "preview", labels: ["阅读视图", "原始文本"] };
  if(p.endsWith(".html") || p.endsWith(".htm")) return { kind: "html", defaultMode: "preview", labels: ["阅读视图", "原始文本"] };
  if(p.endsWith(".json")) return { kind: "json", defaultMode: "preview", labels: ["格式化视图", "原始文本"] };
  if(p.endsWith(".sql")) return { kind: "code", lang: "sql", defaultMode: "preview", labels: ["高亮阅读", "原始文本"], copyLabel: "复制脚本" };
  if(p.endsWith(".yaml") || p.endsWith(".yml")) return { kind: "code", lang: "yaml", defaultMode: "preview", labels: ["高亮阅读", "原始文本"] };
  if(p.endsWith(".xml") || p.endsWith(".xsd") || p.endsWith(".wsdl")) return { kind: "code", lang: "xml", defaultMode: "preview", labels: ["高亮阅读", "原始文本"] };
  if(p.endsWith(".toml") || p.endsWith(".ini") || p.endsWith(".properties") || p.endsWith(".conf")) return { kind: "code", lang: "ini", defaultMode: "preview", labels: ["高亮阅读", "原始文本"] };
  if(p.endsWith(".sh") || p.endsWith(".bash")) return { kind: "code", lang: "bash", defaultMode: "preview", labels: ["高亮阅读", "原始文本"] };
  if(p.endsWith(".diff") || p.endsWith(".patch")) return { kind: "diff", defaultMode: "preview", labels: ["差异视图", "原始文本"] };
  return { kind: "text", defaultMode: "source", labels: null };
}
function copyText(text){
  const val = String(text ?? "");
  return new Promise(resolve => {
    if(navigator.clipboard && window.isSecureContext){
      navigator.clipboard.writeText(val).then(() => resolve(true)).catch(() => resolve(fallbackCopyText(val)));
    } else {
      resolve(fallbackCopyText(val));
    }
  });
}
function fallbackCopyText(text){
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;left:-9999px;top:0;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return !!ok;
  } catch(_) {
    return false;
  }
}
const _HLJS_GITHUB_CSS = `pre code.hljs{display:block;overflow-x:auto;padding:1em}code.hljs{padding:3px 5px}.hljs{color:#24292e;background:#fff}.hljs-doctag,.hljs-keyword,.hljs-meta .hljs-keyword,.hljs-template-tag,.hljs-template-variable,.hljs-type,.hljs-variable.language_{color:#d73a49}.hljs-title,.hljs-title.class_,.hljs-title.class_.inherited__,.hljs-title.function_{color:#6f42c1}.hljs-attr,.hljs-attribute,.hljs-literal,.hljs-meta,.hljs-number,.hljs-operator,.hljs-selector-attr,.hljs-selector-class,.hljs-selector-id,.hljs-variable{color:#005cc5}.hljs-meta .hljs-string,.hljs-regexp,.hljs-string{color:#032f62}.hljs-built_in,.hljs-symbol{color:#e36209}.hljs-code,.hljs-comment,.hljs-formula{color:#6a737d}.hljs-name,.hljs-quote,.hljs-selector-pseudo,.hljs-selector-tag{color:#22863a}.hljs-subst{color:#24292e}.hljs-section{color:#005cc5;font-weight:700}.hljs-bullet{color:#735c0f}.hljs-emphasis{color:#24292e;font-style:italic}.hljs-strong{color:#24292e;font-weight:700}.hljs-addition{color:#22863a;background-color:#f0fff4}.hljs-deletion{color:#b31d28;background-color:#ffeef0}`;
const _HLJS_DARK_CSS = `pre code.hljs{display:block;overflow-x:auto;padding:1em}code.hljs{padding:3px 5px}.hljs{color:#e2e8f0;background:#151a24}.hljs-doctag,.hljs-keyword,.hljs-meta .hljs-keyword,.hljs-template-tag,.hljs-template-variable,.hljs-type,.hljs-variable.language_{color:#ff7b72}.hljs-title,.hljs-title.class_,.hljs-title.class_.inherited__,.hljs-title.function_{color:#d2a8ff}.hljs-attr,.hljs-attribute,.hljs-literal,.hljs-meta,.hljs-number,.hljs-operator,.hljs-selector-attr,.hljs-selector-class,.hljs-selector-id,.hljs-variable{color:#79c0ff}.hljs-meta .hljs-string,.hljs-regexp,.hljs-string{color:#a5d6ff}.hljs-built_in,.hljs-symbol{color:#ffa657}.hljs-code,.hljs-comment,.hljs-formula{color:#8b949e}.hljs-name,.hljs-quote,.hljs-selector-pseudo,.hljs-selector-tag{color:#7ee787}.hljs-subst{color:#e2e8f0}.hljs-section{color:#79c0ff;font-weight:700}.hljs-bullet{color:#f2cc60}.hljs-emphasis{color:#e2e8f0;font-style:italic}.hljs-strong{color:#e2e8f0;font-weight:700}.hljs-addition{color:#7ee787;background-color:rgba(46,160,67,.18)}.hljs-deletion{color:#ffa198;background-color:rgba(248,81,73,.18)}`;
const _PREVIEW_LIMIT_TRIGGER = 5000000;
const _PREVIEW_LIMIT_SLICE = 2000000;
function buildMdDocHtml(mdText){
  const dark = isDarkTheme();
  let body = (window.marked && typeof window.marked.parse === "function")
    ? window.marked.parse(mdText || "", { gfm: true, breaks: false })
    : `<pre>${esc(mdText || "")}</pre>`;
  // Inject pure-HTML anchor IDs on headings for zero-JS TOC inside sandbox="" iframe
  const tocItems = [];
  body = body.replace(/<h([1-3])([^>]*)>([\s\S]*?)<\/h\1>/gi, (m, lvl, attrs, inner) => {
    const plain = inner.replace(/<[^>]+>/g, "").trim();
    if(!plain) return m;
    const id = "sec-" + tocItems.length;
    tocItems.push({ lvl: Number(lvl), id, text: plain });
    return `<h${lvl}${attrs} id="${id}">${inner}</h${lvl}>`;
  });
  const bg = dark ? "#151a24" : "#ffffff";
  const fg = dark ? "#e5eaf1" : "#17202c";
  const fg2 = dark ? "#cbd5e1" : "#2f3742";
  const bd = dark ? "#263042" : "#e3e8ef";
  const bdSoft = dark ? "rgba(148,163,184,.14)" : "rgba(15,23,42,.07)";
  const codeBd = dark ? "rgba(148,163,184,.20)" : "rgba(15,23,42,.08)";
  const soft = dark ? "#1b2230" : "#f4f6f9";
  const sub = dark ? "#94a3b8" : "#5a6678";
  const lnk = dark ? "#60a5fa" : "#1d4ed8";
  const hasToc = tocItems.length >= 2;
  const tocHtml = hasToc
    ? `<aside class="md-toc" aria-label="本文目录"><div class="toc-title">本文目录</div>${tocItems.map(it => `<a class="toc-a lvl-${it.lvl}" href="#${it.id}">${esc(it.text)}</a>`).join("")}</aside>`
    : "";
  // Wrap tables so horizontal scrolling works while preserving full-width table layout
  body = body.replace(/<table>([\s\S]*?)<\/table>/gi, '<div class="md-table-wrap"><table>$1</table></div>');
  // Pre-highlight fenced code blocks on parent page (zero <script> inside sandbox="" iframe)
  if(window.hljs && typeof window.hljs.highlight === "function"){
    const decodeEnt = s => String(s || "")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"')
      .replace(/&#39;|&#x27;/gi, "'")
      .replace(/&amp;/g, "&");
    body = body.replace(/<pre><code class="language-([a-z0-9_+-]+)">([\s\S]*?)<\/code><\/pre>/gi, (m, lang, inner) => {
      try {
        const l = String(lang || "").toLowerCase();
        if(!window.hljs.getLanguage || !window.hljs.getLanguage(l)) return m;
        const hl = window.hljs.highlight(decodeEnt(inner), { language: l, ignoreIllegals: true }).value;
        return `<pre><code class="hljs language-${esc(l)}">${hl}</code></pre>`;
      } catch(_) {
        return m;
      }
    });
  }
  const hlCss = dark ? _HLJS_DARK_CSS : _HLJS_GITHUB_CSS;
  return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><base href="about:srcdoc"><style>
${hlCss}
html{scroll-behavior:smooth}
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;padding:0;color:${fg2};line-height:1.75;font-size:15px;word-wrap:break-word;background:${bg};-webkit-font-smoothing:${dark ? "antialiased" : "auto"}}
.layout{display:grid;grid-template-columns:${hasToc ? "minmax(0,1fr) 220px" : "minmax(0,1fr)"};max-width:1180px;margin:0 auto;align-items:start}
.prose{padding:28px 36px 52px;min-width:0;max-width:920px;text-autospace:normal}
.prose>h2,.prose>h3,.prose>h4,.prose>p,.prose>ul,.prose>ol,.prose>blockquote{max-width:72ch;max-width:46ic}
.md-toc{position:sticky;top:0;max-height:100vh;overflow-y:auto;padding:28px 16px;border-left:1px solid ${bdSoft};font-size:12.5px}
.toc-title{font-weight:600;font-size:11.5px;letter-spacing:.04em;color:${sub};margin-bottom:10px;padding:0 8px}
.toc-a{display:block;padding:5px 8px;border-radius:6px;color:${sub};text-decoration:none;line-height:1.45;margin-bottom:2px;transition:background .12s,color .12s}
.toc-a:hover{background:${soft};color:${fg}}
.toc-a.lvl-3{padding-left:20px;font-size:12px}
h1,h2,h3,h4{font-weight:700;color:${fg};scroll-margin-top:24px;text-wrap:balance}
h1:target,h2:target,h3:target{color:${lnk}}
h1{font-size:23px;line-height:1.26;letter-spacing:-.02em;margin:0 0 .9em;padding-bottom:.5em;border-bottom:1px solid ${bd}}
h2{font-size:18px;line-height:1.32;letter-spacing:-.01em;margin:2.05em 0 .55em}
h3{font-size:15.5px;line-height:1.38;margin:1.55em 0 .45em}
h4{font-size:14.5px;line-height:1.42;margin:1.25em 0 .35em}
p{margin:0 0 .92em;text-wrap:pretty}
ul,ol{margin:.2em 0 1.05em;padding-left:1.45em}
li{margin:.32em 0;line-height:1.72;text-wrap:pretty}
li>ul,li>ol{margin:.24em 0 .24em}
.md-table-wrap{margin:1.2em 0 1.45em;overflow-x:auto;border:1px solid ${bd};border-radius:8px;background:${bg}}
table{border-collapse:collapse;width:100%;display:table;font-size:13px;font-variant-numeric:tabular-nums;margin:0}
th,td{border-bottom:1px solid ${bd};border-right:1px solid ${bdSoft};padding:9px 13px;text-align:left;line-height:1.5;vertical-align:top}
th:last-child,td:last-child{border-right:0}
tbody tr:last-child td{border-bottom:0}
th{background:${soft};color:${sub};font-weight:600;font-size:12.5px;letter-spacing:.01em;white-space:nowrap}
td{min-width:68px}
pre{background:${soft};border:1px solid ${bd};padding:14px 16px;border-radius:8px;overflow:auto;font-size:12.8px;line-height:1.62;margin:1.05em 0 1.35em;text-autospace:no-autospace;font-variant-numeric:tabular-nums}
code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.86em;background:${soft};border:1px solid ${codeBd};color:${fg};padding:.08em .34em;border-radius:5px;text-autospace:no-autospace}
pre code,pre code.hljs{font-size:inherit;background:none;border:0;padding:0;color:inherit;display:block;overflow-x:visible}
blockquote{margin:1.05em 0 1.25em;padding:10px 16px;color:${sub};background:${soft};border-left:3px solid ${lnk};border-radius:0 8px 8px 0;font-size:14px;line-height:1.7;text-wrap:pretty}
blockquote>p:last-child{margin-bottom:0}
img{max-width:100%;border-radius:8px}
a{color:${lnk};text-decoration:none}
a:hover{text-decoration:underline;text-underline-offset:3px}
hr{border:0;border-top:1px solid ${bdSoft};margin:2em 0}
input[type="checkbox"]{margin-right:7px;vertical-align:-1px}
@media (max-width:820px){.layout{grid-template-columns:1fr}.md-toc{display:none}.prose{padding:20px 20px 36px}}
</style></head><body><div class="layout"><article class="prose">${body}</article>${tocHtml}</div></body></html>`;
}
function splitHighlightedLines(html){
  const lines = String(html || "").split(/\r?\n/);
  const out = [];
  const openTags = [];
  for(const rawLine of lines){
    const prefix = openTags.join("");
    const re = /<\/?span(?:\s[^>]*)?>/gi;
    let m;
    while((m = re.exec(rawLine)) !== null){
      if(m[0].startsWith("</")) openTags.pop();
      else openTags.push(m[0]);
    }
    out.push(prefix + rawLine + "</span>".repeat(openTags.length));
  }
  return out;
}
function findingsForArtifact(relPath, findings){
  const normRel = String(relPath || "").replace(/\\/g, "/").replace(/^\/+/, "");
  if(!normRel || !Array.isArray(findings)) return [];
  return findings.filter(f => {
    const fp = String(f.file_path || "").replace(/\\/g, "/").replace(/^\/+/, "");
    return !!fp && (fp === normRel || fp.endsWith("/" + normRel) || normRel.endsWith("/" + fp));
  });
}
function buildCodeDocHtml(text, lang, fileFindings, showFindings, showFixed, wrapLines){
  let highlighted;
  try {
    if(window.hljs && typeof window.hljs.highlight === "function"){
      highlighted = window.hljs.highlight(text || "", { language: lang, ignoreIllegals: true }).value;
    } else {
      highlighted = esc(text || "");
    }
  } catch(_) {
    highlighted = esc(text || "");
  }
  const byLine = new Map();
  if(showFindings && Array.isArray(fileFindings)){
    fileFindings.forEach(f => {
      if(f.status === "fixed" && !showFixed) return;
      const ln = Number(f.line_no || 0);
      if(ln > 0){
        if(!byLine.has(ln)) byLine.set(ln, []);
        byLine.get(ln).push(f);
      }
    });
  }
  const lines = splitHighlightedLines(highlighted);
  const bodyHtml = lines.map((lineHtml, idx) => {
    const ln = idx + 1;
    const hit = byLine.get(ln) || [];
    const hasOpenErr = hit.some(f => f.status === "open" && !/warn|info|minor/i.test(String(f.severity || "")));
    const hasWarn = hit.some(f => f.status === "exempted" || (f.status === "open" && /warn|info|minor/i.test(String(f.severity || ""))));
    const cls = hasOpenErr ? "ln f-err" : (hasWarn ? "ln f-warn" : (hit.length ? "ln f-ok" : "ln"));
    const notes = hit.map(f => {
      const nCls = f.status === "exempted" ? "f-warn" : (f.status === "fixed" ? "f-ok" : "f-err");
      const tag = f.status === "exempted" ? `已豁免：${f.exemption_reason || f.message || ""}` : (f.status === "fixed" ? `已修复：${f.message || ""}` : (f.message || ""));
      return `<div class="finding-note ${nCls}"><span class="fn-rule">[${esc(f.rule_code || "RULE")}]</span> ${esc(tag)}</div>`;
    }).join("");
    return `<div class="${cls}">${lineHtml || " "}</div>${notes}`;
  }).join("");
  const dark = isDarkTheme();
  const hlCss = dark ? _HLJS_DARK_CSS : _HLJS_GITHUB_CSS;
  const bg = dark ? "#151a24" : "#ffffff";
  const fg = dark ? "#e2e8f0" : "#24292e";
  const lnFg = dark ? "#64748b" : "#8c959f";
  const errBg = dark ? "rgba(248,113,113,.16)" : "#ffebe9";
  const errFg = dark ? "#fca5a5" : "#cf222e";
  const warnBg = dark ? "rgba(245,158,11,.16)" : "#fff8c5";
  const warnFg = dark ? "#fcd34d" : "#9a6700";
  const okBg = dark ? "rgba(34,197,94,.16)" : "#dafbe1";
  const noteErrBg = dark ? "rgba(248,113,113,.14)" : "#fff5f5";
  const noteErrBd = dark ? "rgba(248,113,113,.4)" : "#ff8182";
  const noteErrFg = dark ? "#fecaca" : "#a40e26";
  const noteWarnBg = dark ? "rgba(245,158,11,.14)" : "#fffbeb";
  const noteWarnBd = dark ? "rgba(245,158,11,.4)" : "#d4a72c";
  const noteWarnFg = dark ? "#fde68a" : "#7d4e00";
  const noteOkBg = dark ? "rgba(34,197,94,.14)" : "#f0fff4";
  const noteOkBd = dark ? "rgba(34,197,94,.4)" : "#4ac26b";
  const noteOkFg = dark ? "#bbf7d0" : "#116329";
  return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><base href="about:srcdoc"><style>
${hlCss}
html,body{margin:0;padding:0;background:${bg};color:${fg};-webkit-font-smoothing:${dark ? "antialiased" : "auto"}}
.codebox{counter-reset:ln;margin:0;padding:14px 0;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;line-height:1.62;font-variant-numeric:tabular-nums;overflow-x:${wrapLines ? "hidden" : "auto"};min-width:100%;box-sizing:border-box}
.ln{counter-increment:ln;position:relative;white-space:${wrapLines ? "pre-wrap" : "pre"};${wrapLines ? "word-break:break-word;" : ""}min-height:1.62em;padding:0 18px 0 4.5em;${wrapLines ? "min-width:0;" : "min-width:max-content;"}}
.ln::before{content:counter(ln);position:absolute;left:0;top:0;width:3.5em;padding-right:.9em;text-align:right;color:${lnFg};border-right:1px solid ${dark ? "rgba(148,163,184,.14)" : "rgba(15,23,42,.06)"};user-select:none;-webkit-user-select:none}
.ln.f-err{background:${errBg}}
.ln.f-err::before{color:${errFg};font-weight:700}
.ln.f-warn{background:${warnBg}}
.ln.f-warn::before{color:${warnFg};font-weight:700}
.ln.f-ok{background:${okBg}}
.finding-note{margin:2px 16px 4px 4.4em;padding:5px 10px;border-radius:6px;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;font-size:12px;line-height:1.45;white-space:pre-wrap;word-break:break-word;border:1px solid ${lnFg}}
.finding-note.f-err{background:${noteErrBg};border-color:${noteErrBd};color:${noteErrFg}}
.finding-note.f-warn{background:${noteWarnBg};border-color:${noteWarnBd};color:${noteWarnFg}}
.finding-note.f-ok{background:${noteOkBg};border-color:${noteOkBd};color:${noteOkFg}}
.fn-rule{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-weight:600}
</style></head><body><div class="codebox hljs">${bodyHtml}</div></body></html>`;
}
function buildDiffDocHtml(text){
  const dark = isDarkTheme();
  const lines = String(text || "").split(/\r?\n/);
  const bodyHtml = lines.map(raw => {
    let cls = "ln";
    if(raw.startsWith("+++") || raw.startsWith("---") || raw.startsWith("diff ") || raw.startsWith("index ")) cls = "ln d-meta";
    else if(raw.startsWith("@@")) cls = "ln d-hunk";
    else if(raw.startsWith("+")) cls = "ln d-add";
    else if(raw.startsWith("-")) cls = "ln d-del";
    return `<div class="${cls}">${esc(raw) || " "}</div>`;
  }).join("");
  const bg = dark ? "#151a24" : "#ffffff";
  const fg = dark ? "#e2e8f0" : "#24292e";
  const lnFg = dark ? "#64748b" : "#8c959f";
  const metaBg = dark ? "#1a202c" : "#f6f8fa";
  const hunkBg = dark ? "rgba(59,130,246,.18)" : "#ddf4ff";
  const hunkFg = dark ? "#93c5fd" : "#0969da";
  const addBg = dark ? "rgba(34,197,94,.16)" : "#e6ffec";
  const addFg = dark ? "#86efac" : "#116329";
  const delBg = dark ? "rgba(248,113,113,.16)" : "#ffebe9";
  const delFg = dark ? "#fca5a5" : "#a40e26";
  return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><base href="about:srcdoc"><style>
html,body{margin:0;padding:0;background:${bg};color:${fg};-webkit-font-smoothing:${dark ? "antialiased" : "auto"}}
.codebox{counter-reset:ln;margin:0;padding:14px 0;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;line-height:1.62;font-variant-numeric:tabular-nums;overflow-x:auto}
.ln{counter-increment:ln;white-space:pre;min-height:1.62em;padding-right:18px;min-width:max-content}
.ln::before{content:counter(ln);display:inline-block;width:3.5em;padding-right:1em;margin-right:.6em;text-align:right;color:${lnFg};border-right:1px solid ${dark ? "rgba(148,163,184,.14)" : "rgba(15,23,42,.06)"};user-select:none;-webkit-user-select:none}
.ln.d-meta{background:${metaBg};font-weight:600;color:${fg}}
.ln.d-hunk{background:${hunkBg};color:${hunkFg}}
.ln.d-add{background:${addBg};color:${addFg}}
.ln.d-del{background:${delBg};color:${delFg}}
</style></head><body><div class="codebox">${bodyHtml}</div></body></html>`;
}

/* ===== NAVIGATION & HEADER ===== */
function canAccessView(v){
  if(v === "orgs") return hasPerm("admin:orgs");
  if(v === "roles") return hasPerm("admin:roles");
  if(v === "members") return hasPerm("admin:users");
  if(v === "settings") return hasPerm("admin:projects");
  return true;
}
function switchView(v, skipHash=false){
  if(state.me && !canAccessView(v)){
    toast("当前角色无权访问此管理页面", "err"); v = "my";
  }
  if(v !== "detail") state.prevView = v;
  state.view = v;
  if(!skipHash) syncHash();
  document.querySelectorAll(".nav-btn").forEach(b => b.classList.toggle("active", b.dataset.view === (v === "detail" ? state.prevView : v)));
  if(window.matchMedia("(max-width: 760px)").matches){
    document.querySelector("nav .nav-btn.active")?.scrollIntoView({block:"nearest", inline:"nearest"});
  }
  $("view-my").classList.toggle("hidden", v !== "my");
  $("view-team").classList.toggle("hidden", v !== "team");
  $("view-detail").classList.toggle("hidden", v !== "detail");
  $("analytics-filter-bar").classList.toggle("hidden", !(v === "efficiency" || v === "monitor"));
  $("view-efficiency").classList.toggle("hidden", v !== "efficiency");
  $("view-monitor").classList.toggle("hidden", v !== "monitor");
  $("view-orgs").classList.toggle("hidden", v !== "orgs");
  $("view-roles").classList.toggle("hidden", v !== "roles");
  $("view-members").classList.toggle("hidden", v !== "members");
  $("view-settings").classList.toggle("hidden", v !== "settings");
  $("analytics-hint").textContent = v === "efficiency" ? "含主会话 Token" : "基于实时工具调用与运行态巡检";
  renderHeader();
  if(v === "my") renderMyView();
  if(v === "team") renderTeamView();
  if(v === "detail") renderDetailView();
  if(v === "efficiency") renderEfficiency();
  if(v === "monitor") renderMonitor();
  if(v === "orgs") loadOrgsPage();
  if(v === "roles") loadRolesPage();
  if(v === "members") loadMembers();
  if(v === "settings") loadSettings();
  window.scrollTo({ top: 0, behavior: "instant" });
}
function renderHeader(){
  $("history-limit").classList.toggle("hidden", !state.historyLimited || !["my","team"].includes(state.view));
  const hdr = $("hdr-left");
  if(state.view === "detail"){
    const found = findTrack(state.selectedTrackId);
    const backLbl = VIEW_META[state.prevView]?.[0] || "我的需求";
    hdr.innerHTML = `<div class="crumb">
      <span class="detail-brand">${detailIcon("logo",22)}SpecHub</span>
      <button class="crumb-back" data-act="switch-view" data-view="${esc(state.prevView)}">${backLbl}</button>
      <span style="color:var(--sub)">/</span>
      <span class="mono" style="font-weight:700">${found ? esc(found.story.story_key) : ""}</span>
      ${found ? `<span class="badge badge-sq">${sideLabel(found.track)}</span>` : ""}
    </div>`;
    return;
  }
  const m = VIEW_META[state.view] || VIEW_META.my;
  hdr.innerHTML = `<h1 class="hdr-title">${m[0]}</h1><p class="hdr-sub">${m[1]}</p>`;
}
function updateNavBadges(){
  let myActive = 0, myNeedMe = 0, teamActive = 0;
  state.stories.forEach(s => (s.tracks||[]).forEach(t => {
    if(!["active","blocked"].includes(t.status) || s.status === "cancelled") return;
    teamActive++;
    if(isMyTrack(t)){
      myActive++;
      if(needsAttention(t)) myNeedMe++;
    }
  }));
  const mb = $("nav-my-badge");
  mb.title = myNeedMe ? "需要你跟进的任务" : "本人在办及暂停的任务";
  $("nav-team-badge").title = "团队在办和暂停任务";
  if(myNeedMe > 0){ mb.textContent = String(myNeedMe); mb.className = "badge b-warn tnum"; }
  else { mb.textContent = String(myActive); mb.className = "badge tnum"; }
  $("nav-team-badge").textContent = String(teamActive);
  const alertCnt = new Set([...(state.metrics?.stuck_runs||[]), ...(state.metrics?.blocked_items||[]), ...receiptAlerts(state.metrics)].map(a=>a.track_id)).size;
  const eb = $("nav-err-badge");
  eb.title = "当前筛选范围内需跟进的任务";
  eb.textContent = String(alertCnt);
  eb.classList.toggle("hidden", alertCnt === 0);
}

/* ===== VIEW 1: 我的需求 (ACTION-FIRST MODERN-REFINED OUTER PAGE) ===== */
function getMyActionableList(){
  const list = [];
  state.stories.forEach(s => (s.tracks||[]).forEach(t => {
    if(isMyTrack(t) && t.status !== "cancelled" && (!!t.pending_gate || t.status === "blocked")){
      list.push({ s, t });
    }
  }));
  return list;
}
function renderMyView(){
  if(!state.bootLoaded && !state.stories.length){
    $("view-my").innerHTML = `<div class="two-col"><div class="skel span-5" style="min-height:136px"></div><div class="skel span-7" style="min-height:136px"></div></div><div class="skel"></div><div class="skel"></div>`;
    return;
  }
  const items = [];
  state.stories.forEach(s => (s.tracks||[]).forEach(t => { if(isMyTrack(t)) items.push({ s, t }); }));
  const needMe = items.filter(x => needsAttention(x.t));
  const actionable = getMyActionableList();
  const firstAct  = actionable[0] || needMe[0] || null;
  const running = items.filter(x => x.t.status === "active" && !needsAttention(x.t));
  const completed = items.filter(x => x.t.status === "completed");
  const cancelled = items.filter(x => x.t.status === "cancelled");
  const myFirstPass = completed.length ? Math.round((completed.filter(x => !x.t.rework_count).length / completed.length) * 100) : null;

  const rowHtml = ({ s, t }, mode) => {
    const sm = statusMeta(t);
    const repo = (t.change_repos||[]).length ? t.change_repos.join(", ") : "";
    const btnCls = mode === "warn" ? (t.status === "blocked" ? "btn btn-err-solid" : (t.pending_gate ? "btn btn-pri" : "btn")) : "btn";
    const btnLbl = t.status === "blocked" ? "查看并处理" : (t.pending_gate ? "查看确认项 →" : (isWaitingResume(t) || waitingForCodeRequest(t) ? "如何继续" : "查看详情"));
    const targetTab = (t.pending_gate || t.status === "blocked") ? "confirm" : "overview";
    return `<div class="row-card ${mode==='warn'?'warn':(t.status==='cancelled'?'muted':'')}" tabindex="0" role="button" data-act="open-detail" data-tid="${esc(t.track_id)}" data-tab="${esc(targetTab)}">
      <div class="row-main">
        <div class="row-top">
          <span class="badge ${sm.cls}"><span class="dot" style="background:${sm.dot}"></span>${esc(sm.label)}</span>
          <span class="badge badge-sq">${sideLabel(t)}</span>
          <span class="mono" style="color:var(--sub)">${esc(s.story_key)}</span>
          ${t.rework_count ? `<span class="badge b-warn">返工 ${t.rework_count}</span>` : ""}
        </div>
        <div class="row-title">${esc(s.title)}</div>
        <div class="row-meta">
          <span>${esc(srcText(s))}</span><span>·</span><span>更新于 ${esc(fmtShortTs(s.updated_at))}</span>
          ${t.quality ? qualityBadge(t) : repo ? `<span>·</span><span class="mono">${esc(repo)}</span>` : ""}
        </div>
      </div>
      ${renderMiniProgress(t)}
      <div class="row-right">
        <div class="row-cost"><div class="row-cost-val tnum">${fmtTok(t.total_tokens)} tok</div><div class="row-cost-lbl">累计消耗</div></div>
        <button class="${btnCls}" data-stop="1" data-act="open-detail" data-tid="${esc(t.track_id)}" data-tab="${esc(targetTab)}">${btnLbl}</button>
      </div>
    </div>`;
  };
  const section = (id, title, color, list, mode, emptyTxt) => `
    <div id="${id}" class="grp">
      <div class="grp-hdr"><span class="dot-lg" style="background:${color}"></span><span>${title}</span><span class="badge tnum">${list.length}</span></div>
      ${list.length ? `<div style="display:flex;flex-direction:column;gap:10px">${list.map(x => rowHtml(x, mode)).join("")}</div>`
        : `<div class="empty">${emptyTxt}</div>`}
    </div>`;

  const nextHint = firstAct
    ? `${esc(firstAct.s.story_key)} · ${esc(statusMeta(firstAct.t).label)}`
    : "暂无待处理任务";
  const nextTab = firstAct && (firstAct.t.pending_gate || firstAct.t.status === "blocked") ? "confirm" : "overview";

  $("view-my").innerHTML = `
    <div class="two-col" style="align-items:stretch">
      <div class="feature-card span-5">
        <div>
          <div class="f-lbl">待我处理</div>
          <div style="display:flex;align-items:baseline;gap:10px;margin-top:6px">
            <span class="f-val tnum">${needMe.length}</span>
            <span class="f-sub">项任务</span>
          </div>
        </div>
        <div class="f-div"></div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">
          <div class="f-sub" style="min-width:0;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${nextHint}</div>
          ${firstAct ? `<button class="f-btn" data-act="open-detail" data-tid="${esc(firstAct.t.track_id)}" data-tab="${nextTab}">${actionable.length > 1 ? "逐项处理 →" : "查看详情 →"}</button>` : ""}
        </div>
      </div>
      <div class="card span-7" style="display:flex;flex-direction:column;justify-content:space-between;gap:14px">
        <div class="sec-hdr" style="margin:0">
          <div>
            <h2 class="sec-title">我的任务</h2>
          </div>
          <button class="btn btn-sm" onclick="switchView('efficiency')">查看效能趋势 →</button>
        </div>
        <div class="kpi-3">
          <button class="kpi clickable" style="background:var(--content);border-color:var(--bd-soft)" onclick="document.getElementById('grp-run')?.scrollIntoView({behavior:'smooth'})">
            <div class="kpi-lbl">进行中</div>
            <div class="kpi-val tnum">${running.length}</div>
            <div class="kpi-sub">含等待调度</div>
          </button>
          <div class="kpi" style="background:var(--content);border-color:var(--bd-soft)">
            <div class="kpi-lbl">已交付</div>
            <div class="kpi-val tnum">${completed.length}</div>
            <div class="kpi-sub" style="color:${myFirstPass!==null?'var(--ok)':'var(--sub)'}">${myFirstPass!==null ? `无返工交付率 ${myFirstPass}%` : "暂无记录"}</div>
          </div>
          <div class="kpi" style="background:var(--content);border-color:var(--bd-soft)">
            <div class="kpi-lbl">任务总数</div>
            <div class="kpi-val tnum">${items.length - cancelled.length}</div>
            <div class="kpi-sub">${cancelled.length ? `另 ${cancelled.length} 条已作废` : "不含已作废"}</div>
          </div>
        </div>
      </div>
    </div>
    ${section("grp-need", "待我处理", "var(--warn)", needMe, "warn", "暂无待处理任务")}
    ${section("grp-run", "进行中", "var(--pri)", running, "normal", "暂无进行中的任务")}
    ${completed.length ? section("grp-done", "已完成", "var(--ok)", completed, "normal", "") : ""}
    ${cancelled.length ? `
      <div style="padding-top:10px;border-top:1px solid var(--bd-soft);display:flex;flex-direction:column;gap:10px">
        <button class="btn-link" onclick="state.showCancelledMy=!state.showCancelledMy;renderMyView()">
          <span class="chev ${state.showCancelledMy?'open':''}">›</span>
          <span>已作废（${cancelled.length}）</span>
        </button>
        ${state.showCancelledMy ? `<div style="display:flex;flex-direction:column;gap:8px">${cancelled.map(x => rowHtml(x, "normal")).join("")}</div>` : ""}
      </div>` : ""}
  `;
}

/* ===== VIEW 2: 团队看板 ===== */
function fmtDateInput(d){
  const p = n => String(n).padStart(2,"0");
  return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())}`;
}
function setTeamRange(r){
  state.teamRange = r;
  state.teamShowAllDone = false;
  if(r === "custom" && (!state.teamDateFrom || !state.teamDateTo)){
    const now = new Date(), start = new Date();
    start.setDate(now.getDate() - 6);
    state.teamDateFrom = fmtDateInput(start);
    state.teamDateTo = fmtDateInput(now);
  }
  renderTeamView();
}
function resetTeamFilters(){
  Object.assign(state,{teamSearch:"",teamSide:"all",teamOwner:"all",teamOrgId:"all",showCancelledTeam:false,
    teamRange:"7d",teamDateFrom:"",teamDateTo:"",teamShowAllDone:false});
  syncHash();
  renderTeamView();
}
function setTeamDate(key, date){
  const start = key === "teamDateFrom" ? date : state.teamDateFrom;
  const end = key === "teamDateTo" ? date : state.teamDateTo;
  if(start && end && start > end) toast("开始日期不能晚于结束日期","err");
  else state[key] = date;
  renderTeamView();
}
function teamRangeBounds(){
  const now = new Date();
  if(state.teamRange === "all") return { fromMs: null, toMs: null, hint: "已加载的全部需求" };
  if(state.teamRange === "custom"){
    const fromMs = state.teamDateFrom ? new Date(state.teamDateFrom + "T00:00:00").getTime() : null;
    const toMs = state.teamDateTo ? new Date(state.teamDateTo + "T23:59:59.999").getTime() : null;
    const lbl = `${state.teamDateFrom||"最早"} ~ ${state.teamDateTo||"至今"}`;
    return { fromMs, toMs, hint: `自定义区间：${lbl}` };
  }
  const days = state.teamRange === "30d" ? 30 : 7;
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - (days - 1));
  return { fromMs: start.getTime(), toMs: null, hint: `近 ${days} 天 · 在办与暂停任务始终保留` };
}
function trackMatchesTeamRange(s, t, bounds){
  if(state.teamRange === "all") return true;
  const refIso = t.completed_at || t.updated_at || s.updated_at;
  const ts = refIso ? new Date(refIso).getTime() : 0;
  if(state.teamRange === "7d" || state.teamRange === "30d"){
    if(t.status === "active" || t.status === "blocked") return true;
    return !bounds.fromMs || (ts > 0 && ts >= bounds.fromMs);
  }
  if(bounds.fromMs && ts < bounds.fromMs) return false;
  if(bounds.toMs && ts > bounds.toMs) return false;
  return true;
}
function renderTeamView(){
  const owners = new Map();
  state.stories.forEach(s => (s.tracks||[]).forEach(t => { if(t.owner_username) owners.set(t.owner_username, t.owner_display_name||t.owner_username); }));
  const q = state.teamSearch.trim().toLowerCase();
  const bounds = teamRangeBounds();
  const teamOrgSet = (state.teamOrgId && state.teamOrgId !== "all") ? orgDescendantSet(state.orgs, state.teamOrgId) : null;

  const allInRangePairs = [];
  const visiblePairs = [];
  const filteredStories = [];
  let hiddenCancelTok = 0;
  let hiddenCancelCnt = 0;
  state.stories.forEach(s => {
    const baseTracks = (s.tracks||[]).filter(t => {
      if(q && ![s.story_key, s.title, s.external_ref, s.project_key, ...(t.change_repos||[]),
          t.owner_username, t.owner_display_name, t.org_name].join(" ").toLowerCase().includes(q)) return false;
      if(state.teamSide !== "all" && sideKey(t) !== state.teamSide) return false;
      if(state.teamOwner !== "all" && t.owner_username !== state.teamOwner) return false;
      if(!trackMatchesTeamRange(s, t, bounds)) return false;
      return true;
    });
    baseTracks.forEach(t => {
      const isCancelled = (s.status === "cancelled" || t.status === "cancelled");
      if(!isCancelled || state.showCancelledTeam) allInRangePairs.push({ s, t });
    });
    const orgMatchedTracks = teamOrgSet ? baseTracks.filter(t => t.org_id && teamOrgSet.has(t.org_id)) : baseTracks;
    const matchedTracks = orgMatchedTracks.filter(t => {
      const isCancelled = (s.status === "cancelled" || t.status === "cancelled");
      if(isCancelled && !state.showCancelledTeam){
        hiddenCancelTok += (t.total_tokens || 0);
        hiddenCancelCnt += 1;
        return false;
      }
      return true;
    });
    if(!matchedTracks.length) return;
    filteredStories.push({ story: s, tracks: matchedTracks });
    matchedTracks.forEach(t => visiblePairs.push({ s, t }));
  });

  // Team summary KPIs (cost tracks follow `显示已作废` honestly; hidden cancel spend is called out explicitly!)
  const liveTracks = visiblePairs.filter(x => x.s.status !== "cancelled" && x.t.status !== "cancelled");
  const cancelledVisible = visiblePairs.filter(x => x.s.status === "cancelled" || x.t.status === "cancelled");
  const activeCnt = liveTracks.filter(x => x.t.status === "active" || x.t.status === "blocked").length;
  const followCnt = liveTracks.filter(x => !x.t.pending_gate && needsAttention(x.t)).length;
  const waitCnt = liveTracks.filter(x => !!x.t.pending_gate && x.t.status === "active").length;
  const doneCnt = liveTracks.filter(x => x.t.status === "completed").length;
  const sumTok = visiblePairs.reduce((a, x) => a + (x.t.total_tokens||0), 0);
  const sumDur = visiblePairs.reduce((a, x) => a + (x.t.ai_duration_ms||0), 0);
  const cancelVisTok = cancelledVisible.reduce((a, x) => a + (x.t.total_tokens||0), 0);
  const tokSub = state.showCancelledTeam && cancelledVisible.length
    ? `${sumDur > 0 ? `AI ${fmtDur(sumDur)} · ` : ""}含已作废 ${fmtTok(cancelVisTok)}`
    : (hiddenCancelCnt > 0
      ? `${sumDur > 0 ? `AI ${fmtDur(sumDur)} · ` : ""}不含已作废 ${fmtTok(hiddenCancelTok)}`
      : `${sumDur > 0 ? `AI 执行 ${fmtDur(sumDur)} · ` : ""}共 ${visiblePairs.length} 项任务`);

  const kpiHtml = `<div class="kpi-4">
    <div class="kpi">
      <div class="kpi-lbl">在办任务</div>
      <div class="kpi-val tnum" style="color:var(--pri)">${activeCnt}</div>
      <div class="kpi-sub">${followCnt ? `其中 ${followCnt} 项需跟进` : "含待确认和暂停"}</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">待人工确认</div>
      <div class="kpi-val tnum" style="color:${waitCnt ? 'var(--warn)' : 'var(--ok)'}">${waitCnt}</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">已交付</div>
      <div class="kpi-val tnum" style="color:${doneCnt ? 'var(--ok)' : 'var(--fg)'}">${doneCnt}</div>
      <div class="kpi-sub">${state.teamRange==="7d"?"近 7 天":(state.teamRange==="30d"?"近 30 天":(state.teamRange==="custom"?"所选区间":"全部时间"))}</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">累计 Token 用量</div>
      <div class="kpi-val tnum">${fmtTok(sumTok)}</div>
      <div class="kpi-sub tnum">${esc(tokSub)}</div>
    </div>
  </div>`;

  const orgStatsList = flattenOrgTree(state.orgs).filter(o => !teamOrgSet || teamOrgSet.has(o.org_id)).map(o => {
    const sub = orgDescendantSet(state.orgs, o.org_id);
    const items = allInRangePairs.filter(x => x.t.org_id && sub.has(x.t.org_id));
    const live = items.filter(x => x.s.status !== "cancelled" && x.t.status !== "cancelled");
    const done = live.filter(x => x.t.status === "completed");
    const fp = done.length ? Math.round((done.filter(x => !x.t.rework_count).length / done.length) * 100) : null;
    const tok = items.reduce((a, x) => a + (x.t.total_tokens||0), 0);
    const durs = items.map(x => x.t.ai_duration_ms||0).filter(v => v > 0);
    const avgDur = durs.length ? Math.round(durs.reduce((a,b)=>a+b, 0) / durs.length) : 0;
    return { o, total: items.length, active: live.filter(x => x.t.status==="active"||x.t.status==="blocked").length, done: done.length, fp, tok, avgDur };
  });
  const orgChipsHtml = state.orgs.length > 0 ? `
    <div class="scope-strip" role="group" aria-label="快速按组织筛选看板">
      <button class="org-chip ${state.teamOrgId==='all'?'active':''}" onclick="state.teamOrgId='all';syncHash();renderTeamView()">
        <span class="chk-mark" aria-hidden="true">${state.teamOrgId==='all'?'✓':''}</span>
        <span>全部组织</span>
        <span class="badge tnum">${allInRangePairs.length} 条</span>
      </button>
      ${orgStatsList.slice(0, 8).map(r => {
        const act = state.teamOrgId === r.o.org_id;
        return `<button class="org-chip ${act?'active':''}" onclick="state.teamOrgId=(state.teamOrgId==='${esc(r.o.org_id)}'?'all':'${esc(r.o.org_id)}');syncHash();renderTeamView()">
          <span class="chk-mark" aria-hidden="true">${act?'✓':''}</span>
          <span>${esc(r.o.name)}</span>
          <span class="badge tnum">${r.active} 在途 / ${r.done} 完成</span>
        </button>`;
      }).join("")}
    </div>` : "";

  const orgStatsHtml = (state.teamShowOrgStats && state.orgs.length > 0) ? `
    <div class="card" style="padding:14px 16px">
      <div class="sec-hdr" style="margin-bottom:10px">
        <div><h2 class="sec-title">组织统计</h2><p class="sec-sub">含下级组织。点击组织行可筛选任务。</p></div>
        ${state.teamOrgId !== "all" ? `<button class="btn btn-sm" onclick="state.teamOrgId='all';syncHash();renderTeamView()">恢复全部组织 ×</button>` : ""}
      </div>
      <div class="table-wrap"><table><thead><tr><th>组织名称</th><th class="num">成员数</th><th class="num">任务数</th><th class="num">进行中 / 已完成</th><th class="num">无返工交付率</th><th class="num">累计 Token</th><th class="num">平均执行耗时</th><th class="num">筛选</th></tr></thead><tbody>
        ${orgStatsList.map(r => {
          const act = state.teamOrgId === r.o.org_id;
          return `<tr class="drill-row ${act?'active-row':''}" tabindex="0" onclick="state.teamOrgId=(state.teamOrgId==='${esc(r.o.org_id)}'?'all':'${esc(r.o.org_id)}');syncHash();renderTeamView()" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();state.teamOrgId=(state.teamOrgId==='${esc(r.o.org_id)}'?'all':'${esc(r.o.org_id)}');syncHash();renderTeamView();}">
            <td><span style="padding-left:${r.o.depth*14}px;font-weight:${r.o.depth===0?700:600}">${r.o.depth?'└ ':''}${esc(r.o.name)}</span></td>
            <td class="num tnum">${r.o.total_member_count||0}</td>
            <td class="num tnum" style="font-weight:600">${r.total}</td>
            <td class="num tnum">${r.active} / <span style="color:var(--ok)">${r.done}</span></td>
            <td class="num tnum">${r.fp!==null ? r.fp+"%" : "-"}</td>
            <td class="num mono tnum">${fmtTok(r.tok)}</td>
            <td class="num tnum">${r.avgDur ? fmtDur(r.avgDur) : "-"}</td>
            <td class="num"><span class="drill-ind">${act ? "✓ 已筛选" : "筛选 →"}</span></td>
          </tr>`;
        }).join("")}
      </tbody></table></div>
    </div>` : "";

  const filtered = q || state.teamSide !== "all" || state.teamOwner !== "all" || state.teamOrgId !== "all"
    || state.teamRange !== "7d" || state.showCancelledTeam;
  const toolbar = `<div class="toolbar">
    <div class="tb-left">
      <input id="team-search" class="input" style="min-width:170px;max-width:240px;flex:1" value="${esc(state.teamSearch)}" type="search" aria-label="搜索团队需求" placeholder="搜单号、标题、成员或仓库" oninput="if(!event.isComposing){state.teamSearch=this.value;renderTeamViewKeepFocus()}" oncompositionend="state.teamSearch=this.value;renderTeamViewKeepFocus()">
      ${state.orgs.length ? `<span class="sel-wrap"><select aria-label="按组织筛选" onchange="state.teamOrgId=this.value;syncHash();renderTeamView()">${buildOrgOptionsHtml(state.teamOrgId, "全部组织")}</select></span>` : ""}
      <span class="sel-wrap"><select onchange="state.teamSide=this.value;renderTeamView()">
        <option value="all" ${state.teamSide==="all"?"selected":""}>全部（前后端）</option>
        <option value="backend" ${state.teamSide==="backend"?"selected":""}>仅后端</option>
        <option value="frontend" ${state.teamSide==="frontend"?"selected":""}>仅前端</option>
      </select></span>
      <span class="sel-wrap"><select onchange="state.teamOwner=this.value;renderTeamView()">
        <option value="all" ${state.teamOwner==="all"?"selected":""}>全部成员</option>
        ${[...owners.entries()].map(([u,d]) => `<option value="${esc(u)}" ${state.teamOwner===u?"selected":""}>${esc(d)}</option>`).join("")}
      </select></span>
      <label class="chk" style="margin-left:4px"><input type="checkbox" ${state.showCancelledTeam?"checked":""} onchange="state.showCancelledTeam=this.checked;renderTeamView()"> 显示已作废</label>
    </div>
    <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
      ${filtered ? '<button class="btn-link" onclick="resetTeamFilters()">重置筛选</button>' : ""}
      ${state.orgs.length ? `<button class="btn btn-sm" onclick="state.teamShowOrgStats=!state.teamShowOrgStats;renderTeamView()">${state.teamShowOrgStats?"收起组织统计":"按组织统计"}</button>` : ""}
      <div class="seg">
        <button class="pill ${state.teamLayout==="kanban"?"active":""}" onclick="state.teamLayout='kanban';renderTeamView()">按 Agent 分组</button>
        <button class="pill ${state.teamLayout==="list"?"active":""}" onclick="state.teamLayout='list';renderTeamView()">按需求分组</button>
      </div>
    </div>
    <div class="toolbar-sep"></div>
    <div style="width:100%;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <div class="seg">
          <button class="pill ${state.teamRange==="7d"?"active":""}" onclick="setTeamRange('7d')">近 7 天</button>
          <button class="pill ${state.teamRange==="30d"?"active":""}" onclick="setTeamRange('30d')">近 30 天</button>
          <button class="pill ${state.teamRange==="all"?"active":""}" onclick="setTeamRange('all')">全部时间</button>
          <button class="pill ${state.teamRange==="custom"?"active":""}" onclick="setTeamRange('custom')">自定义</button>
        </div>
        ${state.teamRange==="custom" ? `
          <div class="team-dates" style="display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--sub)">
            <input type="date" class="input" value="${esc(state.teamDateFrom)}" aria-label="开始日期" onchange="setTeamDate('teamDateFrom',this.value)">
            <span>至</span>
            <input type="date" class="input" value="${esc(state.teamDateTo)}" aria-label="结束日期" onchange="setTeamDate('teamDateTo',this.value)">
          </div>` : ""}
      </div>
      <span style="font-size:12px;color:var(--sub)">${esc(bounds.hint)}</span>
    </div>
  </div>`;

  if(state.teamLayout === "kanban"){
    if(!visiblePairs.length && filtered){
      $("view-team").innerHTML = `${kpiHtml}${toolbar}<div class="empty">没有符合当前筛选条件的任务</div>`;
      return;
    }
    const lanes = new Map(AGENT_STEPS.map(step => [step.key, []]));
    const decisions = [], finished = [], other = [];
    for(const pair of visiblePairs){
      const {s,t} = pair;
      const step = currentStep(t);
      if(t.status === "cancelled" || s.status === "cancelled") other.push(pair);
      else if(t.status === "completed") finished.push(pair);
      else if(step?.gate || t.pending_gate) decisions.push(pair);
      else if(step) lanes.get(step.key).push(pair);
      else other.push(pair);
    }
    const cardsHtml = cards => cards.map(({s,t}) => {
      const sm = statusMeta(t);
      const owner = t.owner_display_name || t.owner_username || "未分配";
      const hint = t.workflow?.test === "skipped" ? "测试已跳过" : t.workflow?.test === "no_retest" ? "无需复测" :
        ({MISMATCH:"测试发现偏差", NEEDS_CONFIRMATION:"测试结果待确认", UNVERIFIED:"测试证据不足"})[t.workflow?.test_conclusion];
      const showHint = hint && ["CODE_CONFIRMING","DELIVERY_RUNNING","COMMIT_CONFIRMING","COMPLETED"].includes(t.current_stage);
      return `<div class="kcard ${t.status==='cancelled'?'muted':''}" tabindex="0" role="button" data-act="open-detail" data-tid="${esc(t.track_id)}" data-tab="${t.pending_gate?'confirm':'overview'}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
          <span class="mono" style="color:var(--sub);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.story_key)}</span>
          <span class="badge badge-sq ${sideKey(t)==='frontend'?'b-pri':''}">${sideLabel(t)}</span>
        </div>
        <div class="kcard-title">${esc(s.title)}</div>
        <div style="display:flex;gap:5px;flex-wrap:wrap">
          <span class="badge ${sm.cls}"><span class="dot" style="background:${sm.dot}"></span>${longRunning(t) && t.status==="active" ? "长时间未结束" : esc(sm.label)}</span>
          ${t.quality ? qualityBadge(t) : showHint ? `<span class="badge">${hint}</span>` : ""}
          ${manualChecks(t.workflow?.test_progress) ? `<span class="badge b-warn">${manualChecks(t.workflow.test_progress)} 条待核实</span>` : ""}
          ${t.contract_drift_pending ? '<span class="badge b-warn">接口待对齐</span>' : ""}
        </div>
        <div class="kcard-meta tnum">${esc(srcText(s))}${t.org_name && t.org_name!=="未分配组织" ? " · "+esc(t.org_name) : ""}${t.ai_duration_ms>0 ? " · AI "+fmtDur(t.ai_duration_ms) : ""}</div>
        <div class="kcard-foot">
          <span style="display:flex;align-items:center;gap:5px;min-width:0"><span class="kavatar">${esc(owner.slice(0,1))}</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(owner)}</span></span>
          <span class="tnum" style="color:var(--fg);font-weight:600;flex-shrink:0">${fmtTok(t.total_tokens)} tok</span>
        </div>
      </div>`;
    }).join("");
    const html = AGENT_STEPS.map((step,i) => {
      const cards = lanes.get(step.key);
      return `<section class="kcol" data-role="${step.key}" style="--lane:${step.color}">
        <div class="kcol-hdr">
          <div class="kcol-hdr-left">
            <span class="kcol-idx">${String(i+1).padStart(2,"0")}</span>
            <div style="min-width:0"><div class="kcol-title">${step.label}</div><div class="kcol-sub">${step.sub}</div></div>
          </div>
          <span class="kcol-cnt tnum">${cards.length}</span>
        </div>
        <div class="kcol-body">${cards.length ? cardsHtml(cards) : '<div class="kcol-empty">暂无需求</div>'}</div>
      </section>`;
    }).join("");
    function group(label, pairs, fold=false){
      if(!pairs.length) return "";
      const hidden = fold && !state.teamShowAllDone ? Math.max(0, pairs.length-6) : 0;
      return `<section class="board-group"><div class="grp-hdr">${label}<span class="badge tnum">${pairs.length}</span>
        ${fold && pairs.length > 6 ? `<button class="btn-link" onclick="state.teamShowAllDone=!state.teamShowAllDone;renderTeamView()">${hidden ? "展开其余 "+hidden+" 条" : "收起"}</button>` : ""}
      </div><div class="board-group-cards">${cardsHtml(pairs.slice(0,pairs.length-hidden))}</div></section>`;
    }
    const prevScrolls = [...document.querySelectorAll("#view-team .kcol-body")].map(el => el.scrollTop);
    $("view-team").innerHTML = `${kpiHtml}${toolbar}${orgChipsHtml}${orgStatsHtml}
      ${group("人工确认与授权",decisions)}
      <div class="kanban" aria-label="六个 Agent 工作阶段">${html}</div>
      ${group("已交付",finished,true)}${group("已作废或阶段不明",other)}`;

    document.querySelectorAll("#view-team .kcol-body").forEach((el, i) => {
      if(prevScrolls[i]) el.scrollTop = prevScrolls[i];
    });
    return;
  }

  $("view-team").innerHTML = `${kpiHtml}${toolbar}${orgChipsHtml}${orgStatsHtml}` + (filteredStories.length ? filteredStories.map(({ story: s, tracks }) => {
    const sTok = tracks.reduce((a, t) => a + (t.total_tokens||0), 0);
    const sDur = tracks.reduce((a, t) => a + (t.ai_duration_ms||0), 0);
    const multi = tracks.length > 1;
    return `
    <div class="sgroup">
      <div class="sgroup-hdr">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
          <span class="mono" style="font-weight:700;color:var(--pri)">${esc(s.story_key)}</span>
          <span style="font-size:14px;font-weight:600">${esc(s.title)}</span>
          ${s.status==="cancelled" ? `<span class="badge">已作废</span>` : ""}
        </div>
        <span style="font-size:12px;color:var(--sub)" class="tnum">${multi ? `合计 ${fmtTok(sTok)} tok${sDur>0 ? " · AI "+fmtDur(sDur) : ""} · ` : ""}${esc(srcText(s))} · ${esc(fmtShortTs(s.updated_at))}</span>
      </div>
      ${tracks.map(t => {
        const sm = statusMeta(t);
        return `<div class="sgroup-row" tabindex="0" role="button" data-act="open-detail" data-tid="${esc(t.track_id)}" data-tab="overview">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;flex:1;min-width:0">
            <span class="badge badge-sq ${sideKey(t)==='frontend'?'b-pri':''}">${sideLabel(t)}</span>
            <span style="font-weight:500">${esc(t.owner_display_name||t.owner_username)}</span>
            <span class="badge ${sm.cls}">${esc(sm.label)}</span>
            ${t.contract_drift_pending ? `<span class="badge b-warn">接口变更待对齐</span>` : ""}
          </div>
          ${renderMiniProgress(t)}
          <div style="display:flex;align-items:center;gap:14px;flex-shrink:0">
            <span class="tnum" style="color:var(--sub)">${fmtTok(t.total_tokens)} tok</span>
            <span style="color:var(--pri);font-weight:500">查看 →</span>
          </div>
        </div>`;
      }).join("")}
    </div>`;
  }).join("") : `<div class="empty">所选时间与筛选条件下暂无需求</div>`);
}
function renderTeamViewKeepFocus(){
  const pos = document.activeElement?.selectionStart ?? state.teamSearch.length;
  renderTeamView();
  const inp = $("team-search");
  if(inp){ inp.focus(); inp.setSelectionRange(pos, pos); }
}

/* ===== VIEW 3: FULL-WORKSPACE REQUIREMENT DETAIL ===== */
async function openDetail(trackId, tab="overview"){
  if(!findTrack(trackId)){ toast("该任务不在当前列表中，请刷新后重试","err"); return; }
  resetDetail(trackId);
  state.detailTab = tab;
  switchView("detail");
  window.scrollTo(0,0);
  await reloadDetail();
}
let detailRequest = 0;
function resetDetail(trackId){
  detailRequest++;
  state.selectedTrackId = trackId;
  state.taskReportId = null;
  state.taskReposOpen = false;
  state.selectedArtifactId = null;
  state.selectedVersionId = null;
  state.artifactViewMode = null;
  state.showArtTechPath = false;
  state.artNavCollapsed = false;
  state.artSearchQuery = "";
  state.artStageCollapsed = {};
  state.showCodeFindings = true;
  state.showFixedFindingsOnCode = false;
  state.artifactBodyCache = {};
  state.artifactVersionsCache = {};
  state._artLatestByKey = {};
  state._artFetchInflight = {};
  state._artVerInflight = {};
  state.traceData = null;
  state.artifactsData = null;
}
async function reloadDetail(){
  if(state.view !== "detail") return false;
  const found = findTrack(state.selectedTrackId); if(!found) return false;
  const request = ++detailRequest;
  const { story, track } = found;
  const [trRes, artRes] = await Promise.all([
    api(`/api/v1/tracks/${track.track_id}/trace`),
    api(`/api/v1/stories/${story.story_id}/artifacts/latest?track_id=${track.track_id}&include_content=false`)
  ]);
  if(request !== detailRequest || state.view !== "detail" || state.selectedTrackId !== track.track_id) return false;
  if(trRes.ok) state.traceData = trRes.data;
  if(artRes.ok){
    const rows = artRes.data || [];
    const prevSelected = state.selectedArtifactId;
    const prevItem = prevSelected && state.artifactsData ? state.artifactsData.find(x => x.artifact_id === prevSelected) : null;
    rows.forEach(a => {
      const vk = artVerCacheKey(story.story_id, a.track_id, a.rel_path);
      if(state._artLatestByKey[vk] && state._artLatestByKey[vk] !== a.artifact_id){
        delete state.artifactVersionsCache[vk];
      }
      state._artLatestByKey[vk] = a.artifact_id;
    });
    state.artifactsData = rows;
    if(prevItem && !rows.some(x => x.artifact_id === prevSelected)){
      const sameLogical = rows.find(x => x.rel_path === prevItem.rel_path && (x.track_id || "") === (prevItem.track_id || ""));
      if(sameLogical) state.selectedArtifactId = sameLogical.artifact_id;
    }
  }
  renderDetailView();
  const ok = trRes.ok && artRes.ok;
  if(!ok) toast("详情未完整加载，部分信息可能过期，请刷新重试","err");
  return ok;
}
async function ensureArtifactBody(artifactId){
  if(!artifactId || state.artifactBodyCache[artifactId] || state._artFetchInflight[artifactId]) return;
  state._artFetchInflight[artifactId] = true;
  try {
    const res = await api(`/api/v1/artifacts/${encodeURIComponent(artifactId)}`);
    if(res.ok && res.data){
      state.artifactBodyCache[artifactId] = res.data;
    } else {
      state.artifactBodyCache[artifactId] = { _error: res.message || "加载产物内容失败" };
    }
  } catch(_) {
    state.artifactBodyCache[artifactId] = { _error: "网络错误，加载产物内容失败" };
  } finally {
    delete state._artFetchInflight[artifactId];
  }
  if(state.view === "detail" && state.detailTab === "artifacts"){
    const found = findTrack(state.selectedTrackId);
    const active = resolveActiveArtifact(state.artifactsData || []);
    const targetId = state.selectedVersionId || (active && active.artifact_id);
    if(found && active && targetId === artifactId){
      mountArtifactPreview(found.story, found.track, state.traceData, active);
    }
  }
}
async function ensureArtifactVersions(storyId, trackId, relPath){
  const vk = artVerCacheKey(storyId, trackId, relPath);
  if(state.artifactVersionsCache[vk] || state._artVerInflight[vk]) return;
  state._artVerInflight[vk] = true;
  try {
    const params = new URLSearchParams({ story_id: storyId, rel_path: relPath });
    if(trackId) params.set("track_id", trackId);
    const res = await api(`/api/v1/artifacts/versions?${params.toString()}`);
    if(res.ok && Array.isArray(res.data)){
      state.artifactVersionsCache[vk] = res.data;
    } else {
      toast("产物版本列表未加载，请刷新重试","err");
      return;
    }
  } finally {
    delete state._artVerInflight[vk];
  }
  if(state.view === "detail" && state.detailTab === "artifacts"){
    const found = findTrack(state.selectedTrackId);
    const active = resolveActiveArtifact(state.artifactsData || []);
    if(found && active && artVerCacheKey(found.story.story_id, active.track_id, active.rel_path) === vk){
      mountArtifactPreview(found.story, found.track, state.traceData, active);
    }
  }
}
function toggleArtTechPath(){
  state.showArtTechPath = !state.showArtTechPath;
  const btn = $("art-tech-btn"), code = $("art-tech-path");
  if(btn) btn.textContent = state.showArtTechPath ? "隐藏存储路径" : "开发者信息（存储路径）";
  if(code) code.classList.toggle("hidden", !state.showArtTechPath);
}
function mountArtifactPreview(story, track, tr, latestArt){
  const slot = $("art-preview-slot");
  const headMeta = $("art-head-meta");
  const tbSlot = $("art-toolbar-slot");
  if(!slot || !latestArt) return;
  if(tbSlot) tbSlot.innerHTML = "";

  const meta = artifactMeta(latestArt, story);
  const vk = artVerCacheKey(story.story_id, latestArt.track_id, latestArt.rel_path);
  const versions = state.artifactVersionsCache[vk] || null;
  const targetId = state.selectedVersionId || latestArt.artifact_id;
  const verMeta = (versions && versions.find(v => v.artifact_id === targetId)) || latestArt;
  const isHistorical = targetId !== latestArt.artifact_id;
  if(headMeta){
    const parts = [
      `归属：${meta.scope}`,
      `第 ${verMeta.version} 版`,
      verMeta.size_bytes != null ? `大小 ${fmtBytes(verMeta.size_bytes)}` : "",
      verMeta.created_at ? `更新于 ${fmtShortTs(verMeta.created_at)}` : ""
    ].filter(Boolean);
    headMeta.textContent = parts.join(" · ");
  }

  ensureArtifactVersions(story.story_id, latestArt.track_id, latestArt.rel_path);
  const cached = state.artifactBodyCache[targetId];

  const spec = artifactTypeSpec(latestArt.rel_path);
  const mode = spec.labels
    ? ((state.artifactViewMode === "preview" || state.artifactViewMode === "source") ? state.artifactViewMode : spec.defaultMode)
    : "source";

  const fileFindings = spec.kind === "code" ? findingsForArtifact(latestArt.rel_path, (tr && tr.findings) || []) : [];
  const openCnt = fileFindings.filter(f => f.status === "open").length;
  const exCnt = fileFindings.filter(f => f.status === "exempted").length;
  const fixedCnt = fileFindings.filter(f => f.status === "fixed").length;

  // Toolbar (DOM event listeners only, zero inline handlers)
  const bar = document.createElement("div");
  bar.className = "art-toolbar";
  const navToggleBtn = document.createElement("button");
  navToggleBtn.type = "button";
  navToggleBtn.className = "btn btn-sm";
  navToggleBtn.textContent = state.artNavCollapsed ? "展开目录" : "收起目录";
  navToggleBtn.title = state.artNavCollapsed ? "显示左侧文档列表" : "收起左侧列表以放大阅读区";
  navToggleBtn.addEventListener("click", () => {
    state.artNavCollapsed = !state.artNavCollapsed;
    const studio = document.querySelector(".art-studio");
    if(studio) studio.classList.toggle("nav-collapsed", state.artNavCollapsed);
    navToggleBtn.textContent = state.artNavCollapsed ? "展开目录" : "收起目录";
    navToggleBtn.title = state.artNavCollapsed ? "显示左侧文档列表" : "收起左侧列表以放大阅读区";
  });
  bar.appendChild(navToggleBtn);
  if(spec.labels){
    const seg = document.createElement("div");
    seg.className = "seg";
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", "视图切换");
    const mkPill = (label, m) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "pill" + (mode === m ? " active" : "");
      b.textContent = label;
      b.addEventListener("click", () => {
        state.artifactViewMode = m;
        mountArtifactPreview(story, track, tr, latestArt);
      });
      return b;
    };
    seg.appendChild(mkPill(spec.labels[0], "preview"));
    seg.appendChild(mkPill(spec.labels[1], "source"));
    bar.appendChild(seg);
  }

  if(spec.kind === "json" && mode === "preview"){
    const lblWrap = document.createElement("label");
    lblWrap.className = "art-chk";
    const chkWrap = document.createElement("input");
    chkWrap.type = "checkbox";
    chkWrap.checked = !!state.jsonWrap;
    chkWrap.addEventListener("change", () => {
      state.jsonWrap = chkWrap.checked;
      mountArtifactPreview(story, track, tr, latestArt);
    });
    lblWrap.appendChild(chkWrap);
    lblWrap.appendChild(document.createTextNode("自动换行"));
    bar.appendChild(lblWrap);
  }

  if(spec.kind === "code" && fileFindings.length){
    const badge = document.createElement("button");
    badge.type = "button";
    badge.className = "badge " + (openCnt ? "b-err" : (exCnt ? "b-warn" : "b-ok"));
    badge.style.cursor = "pointer";
    badge.title = "点击前往「规范检查」标签页";
    badge.textContent = `规范扫描：${openCnt} 待修复 · ${exCnt} 已豁免${fixedCnt ? ` · ${fixedCnt} 已修复` : ""}`;
    badge.addEventListener("click", () => setDetailTab("findings"));
    bar.appendChild(badge);

    const lblShow = document.createElement("label");
    lblShow.className = "art-chk";
    const chkShow = document.createElement("input");
    chkShow.type = "checkbox";
    chkShow.checked = !!state.showCodeFindings;
    chkShow.addEventListener("change", () => {
      state.showCodeFindings = chkShow.checked;
      mountArtifactPreview(story, track, tr, latestArt);
    });
    lblShow.appendChild(chkShow);
    lblShow.appendChild(document.createTextNode("标注规范问题"));
    bar.appendChild(lblShow);

    if(fixedCnt > 0 && state.showCodeFindings){
      const lblFix = document.createElement("label");
      lblFix.className = "art-chk";
      const chkFix = document.createElement("input");
      chkFix.type = "checkbox";
      chkFix.checked = !!state.showFixedFindingsOnCode;
      chkFix.addEventListener("change", () => {
        state.showFixedFindingsOnCode = chkFix.checked;
        mountArtifactPreview(story, track, tr, latestArt);
      });
      lblFix.appendChild(chkFix);
      lblFix.appendChild(document.createTextNode("含已修复"));
      bar.appendChild(lblFix);
    }
  }

  const sp = document.createElement("span");
  sp.className = "spacer";
  bar.appendChild(sp);

  // Version dropdown (Chinese phrasing)
  const verList = versions && versions.length ? versions : [latestArt];
  if(verList.length > 1){
    const selWrap = document.createElement("span");
    selWrap.className = "sel-wrap";
    const verSel = document.createElement("select");
    verSel.id = "art-version-select";
    verSel.setAttribute("aria-label", "切换历史版本");
    verSel.style.cssText = "height:28px;font-size:12px;padding:0 26px 0 9px";
    verList.forEach(v => {
      const opt = document.createElement("option");
      opt.value = v.artifact_id;
      const isLat = v.artifact_id === latestArt.artifact_id;
      opt.textContent = `第 ${v.version} 版${isLat ? "（最新）" : ""}`;
      if(v.artifact_id === targetId) opt.selected = true;
      verSel.appendChild(opt);
    });
    verSel.addEventListener("change", () => {
      const chosen = verSel.value;
      state.selectedVersionId = (chosen === latestArt.artifact_id) ? null : chosen;
      mountArtifactPreview(story, track, tr, latestArt);
    });
    selWrap.appendChild(verSel);
    bar.appendChild(selWrap);
  } else {
    const onlyBadge = document.createElement("span");
    onlyBadge.className = "badge";
    onlyBadge.textContent = `仅第 ${latestArt.version} 版`;
    bar.appendChild(onlyBadge);
  }

  const hasText = cached && typeof cached.content_text === "string";

  // HTTP-safe copy button (lives in parent DOM, works even when iframe has sandbox="")
  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "btn btn-sm";
  copyBtn.textContent = spec.copyLabel || "复制全文";
  copyBtn.disabled = !hasText;
  copyBtn.addEventListener("click", async () => {
    if(!hasText) return;
    const ok = await copyText(cached.content_text);
    toast(ok ? `已复制「${meta.name}」全文到剪贴板` : "复制失败，请切换原始文本手动复制", ok ? "ok" : "err");
  });
  bar.appendChild(copyBtn);

  // Download button
  const dlBtn = document.createElement("button");
  dlBtn.type = "button";
  dlBtn.className = "btn btn-sm";
  dlBtn.textContent = "下载文件";
  dlBtn.disabled = !hasText;
  dlBtn.addEventListener("click", () => {
    if(!hasText) return;
    const rawName = String(latestArt.rel_path || "").split("/").pop() || "document.txt";
    const ext = rawName.includes(".") ? "." + rawName.split(".").pop() : ".txt";
    const dlName = `${meta.name}-第${verMeta.version}版${ext}`;
    const ok = downloadTextFile(dlName, cached.content_text);
    toast(ok ? `已开始下载：${dlName}` : "下载失败，请先复制全文保存", ok ? "ok" : "err");
  });
  bar.appendChild(dlBtn);

  if(tbSlot) tbSlot.appendChild(bar);

  // Skip tearing down and recreating iframe/pre if body render signature is identical (preserves scroll position!)
  const renderSig = [
    targetId,
    verMeta.sha256 || "",
    hasText ? "ready" : (cached && cached._error ? "err" : "loading"),
    mode,
    isHistorical ? "hist" : "lat",
    isDarkTheme() ? "dark" : "light",
    state.showCodeFindings ? "1" : "0",
    state.showFixedFindingsOnCode ? "1" : "0",
    state.jsonWrap ? "1" : "0",
    fileFindings.length
  ].join("|");
  if(tbSlot && slot.dataset.renderSig === renderSig && slot.childElementCount > 0){
    return;
  }
  slot.innerHTML = "";
  slot.dataset.renderSig = renderSig;
  if(!tbSlot) slot.appendChild(bar);

  if(isHistorical){
    const banner = document.createElement("div");
    banner.className = "art-ver-banner";
    const msg = document.createElement("span");
    msg.textContent = `当前正在查看 第 ${verMeta.version} 版（历史版本），最新为 第 ${latestArt.version} 版`;
    const backBtn = document.createElement("button");
    backBtn.type = "button";
    backBtn.className = "btn btn-sm";
    backBtn.textContent = "切回最新版";
    backBtn.addEventListener("click", () => {
      state.selectedVersionId = null;
      mountArtifactPreview(story, track, tr, latestArt);
    });
    banner.appendChild(msg);
    banner.appendChild(backBtn);
    slot.appendChild(banner);
  }

  if(!cached){
    const loading = document.createElement("div");
    loading.className = "skel";
    loading.style.minHeight = "260px";
    slot.appendChild(loading);
    ensureArtifactBody(targetId);
    return;
  }
  if(cached._error){
    const errBox = document.createElement("div");
    errBox.className = "empty";
    errBox.textContent = cached._error;
    slot.appendChild(errBox);
    return;
  }

  const fullText = String(cached.content_text || "");
  const isTruncated = fullText.length > _PREVIEW_LIMIT_TRIGGER;
  const previewText = isTruncated ? fullText.slice(0, _PREVIEW_LIMIT_SLICE) : fullText;

  if(isTruncated && mode === "preview"){
    const warn = document.createElement("div");
    warn.className = "art-ver-banner";
    warn.textContent = `文档内容较大（${fmtBytes(fullText.length)} 字符），预览仅展示前 200 万字符，可切换「原始文本」查看更多。`;
    slot.appendChild(warn);
  }

  if(mode === "preview" && (spec.kind === "md" || spec.kind === "html" || spec.kind === "code" || spec.kind === "diff" || spec.kind === "json")){
    const frame = document.createElement("iframe");
    frame.className = "art-frame";
    // Security red line: empty sandbox — never add allow-same-origin or allow-scripts.
    frame.setAttribute("sandbox", "");
    frame.setAttribute("referrerpolicy", "no-referrer");
    frame.setAttribute("title", meta.name || "文档预览");
    // Assign via DOM property `srcdoc`, never interpolate into HTML string templates.
    if(spec.kind === "html"){
      // Use the board's own selector for local companion links inside srcdoc.
      if(tbSlot && /[/]03-test[/]exec_[a-f0-9]+[/]test-(cases|report)[.]html$/.test(latestArt.rel_path)){
        const base = latestArt.rel_path.split("/").slice(0,-1);
        const added = new Set();
        for(const match of previewText.matchAll(/<a class="file-link" href="([.][.][/]exec_[a-f0-9]+[/])?(test-(?:cases|report)[.]html)"/g)){
          const path = match[1] ? [...base.slice(0,-1),match[1].split("/")[1],match[2]].join("/") : [...base,match[2]].join("/");
          const linked = (state.artifactsData||[]).find(a=>a.track_id===latestArt.track_id && a.rel_path===path);
          if(!linked || added.has(path))continue;
          added.add(path);
          const button = document.createElement("button");
          button.type="button";
          button.className="btn btn-sm";
          button.dataset.act="pick-art";
          button.dataset.aid=linked.artifact_id;
          button.textContent=match[1]?"来源报告 · "+match[1].split("/")[1]:match[2]==="test-cases.html"?"查看用例":"查看报告";
          bar.appendChild(button);
        }
        frame.srcdoc = previewText.replace('<head>', '<head><style>.file-link{display:none}</style>');
      } else frame.srcdoc = previewText;
    } else if(spec.kind === "md"){
      frame.srcdoc = buildMdDocHtml(previewText);
    } else if(spec.kind === "diff"){
      frame.srcdoc = buildDiffDocHtml(previewText);
    } else if(spec.kind === "json"){
      let pretty = previewText;
      if(!isTruncated){
        try { pretty = JSON.stringify(JSON.parse(previewText), null, 2); } catch(_) {}
      }
      frame.srcdoc = buildCodeDocHtml(pretty, "json", [], false, false, !!state.jsonWrap);
    } else {
      frame.srcdoc = buildCodeDocHtml(previewText, spec.lang, fileFindings, state.showCodeFindings, state.showFixedFindingsOnCode, false);
    }
    slot.appendChild(frame);
  } else {
    const pre = document.createElement("pre");
    pre.className = "doc";
    pre.textContent = fullText.slice(0, _PREVIEW_LIMIT_TRIGGER);
    slot.appendChild(pre);
  }
}
function setDetailTab(tab){
  state.detailTab = tab;
  state.taskReportId = null;
  syncHash();
  renderDetailView();
  window.scrollTo(0,0);
}
function renderMiniBar(inT, outT, cacheT){
  const sum = Math.max(1, (inT||0) + (outT||0) + (cacheT||0));
  return `<div class="mini-bar">
    <div style="width:${((inT||0)/sum)*100}%;background:var(--c1)" title="输入 ${Number(inT||0).toLocaleString()}"></div>
    <div style="width:${((outT||0)/sum)*100}%;background:var(--c2)" title="输出 ${Number(outT||0).toLocaleString()}"></div>
    <div style="width:${((cacheT||0)/sum)*100}%;background:var(--c3)" title="缓存命中 ${Number(cacheT||0).toLocaleString()}"></div>
  </div>`;
}
function computeTrackTiming(track, tr){
  const runs = (tr && tr.runs) || [];
  const gates = (tr && tr.gates) || [];
  const subRuns = runs.filter(r => r.role !== "orchestrator");
  const orchRuns = runs.filter(r => r.role === "orchestrator");
  const nowMs = Date.now();

  let aiMs = 0, aiHasLive = false;
  subRuns.forEach(r => {
    if(r.duration_ms != null && r.duration_ms > 0) aiMs += r.duration_ms;
    else if(r.status === "in_flight" && r.started_at){
      const d = nowMs - new Date(r.started_at).getTime();
      if(d > 0){ aiMs += d; aiHasLive = true; }
    }
  });

  let waitMs = 0, waitHasLive = false;
  gates.forEach(g => {
    if(g.wait_ms != null && g.wait_ms > 0) waitMs += g.wait_ms;
    else if(g.status === "pending" && g.created_at){
      const d = nowMs - new Date(g.created_at).getTime();
      if(d > 0){ waitMs += d; waitHasLive = true; }
    }
  });

  const startIso = (tr && tr.created_at) || (subRuns[0] && subRuns[0].started_at) || null;
  let endMs = nowMs;
  if(tr && tr.completed_at) endMs = new Date(tr.completed_at).getTime();
  else if(track.status === "cancelled"){
    const lastTs = runs.map(r => r.finished_at || r.started_at).filter(Boolean).map(x => new Date(x).getTime());
    if(lastTs.length) endMs = Math.max(...lastTs);
  }
  const spanMs = startIso ? Math.max(0, endMs - new Date(startIso).getTime()) : 0;

  return { runs, subRuns, orchRuns, gates, aiMs, aiHasLive, waitMs, waitHasLive, spanMs };
}
function runStatusBadge(status){
  if(status === "succeeded") return `<span class="badge b-ok">已完成</span>`;
  if(status === "in_flight") return `<span class="badge b-pri">进行中</span>`;
  if(status === "failed") return `<span class="badge b-err">失败</span>`;
  if(status === "cancelled") return `<span class="badge">已取消</span>`;
  return `<span class="badge">${esc(STATUS_LABELS[status]||status||"-")}</span>`;
}
function renderMetricsTab(track, tr){
  if(!tr) return `<div class="empty">正在加载耗时与消耗明细…</div>`;
  const tm = computeTrackTiming(track, tr);
  const { subRuns, orchRuns, gates, runs } = tm;
  const nowMs = Date.now();
  const stageRows = workflowSteps(track).map(step => ({
    kind:step.gate ? "gate" : "role", key:step.key, label:step.gate ? "人工 · "+step.label : step.label,
    note: step.tone === "skip" || step.active || (step.key === "requirement" && track.workflow?.shared_requirement) ? step.sub : ""
  }));

  const rowsHtml = stageRows.map(sr => {
    if(sr.kind === "role"){
      const list = subRuns.filter(r => r.role === sr.key);
      if(!list.length){
        return `<tr style="opacity:.58"><td style="font-weight:500">${sr.label}</td><td class="num tnum">-</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td class="num"><span class="badge">${sr.note || "未开始"}</span></td></tr>`;
      }
      let dur = 0, tok = 0, inT = 0, outT = 0, cacheT = 0;
      list.forEach(r => {
        if(r.duration_ms > 0) dur += r.duration_ms;
        else if(r.status === "in_flight" && r.started_at) dur += Math.max(0, nowMs - new Date(r.started_at).getTime());
        tok += r.total_tokens || 0; inT += r.input_tokens || 0; outT += r.output_tokens || 0; cacheT += r.cached_tokens || 0;
      });
      const last = list[list.length - 1];
      const badge = sr.note ? `<span class="badge">${sr.note}</span>` : runStatusBadge(last.status);
      return `<tr>
        <td style="font-weight:600">${sr.label}</td>
        <td class="num tnum">${list.length}</td>
        <td class="num tnum">${dur > 0 ? fmtDur(dur) : "-"}</td>
        <td class="num tnum" style="font-weight:600">${fmtTok(tok)}</td>
        <td class="num tnum" style="color:var(--sub)">${fmtTok(inT)} / ${fmtTok(outT)} / ${fmtTok(cacheT)}</td>
        <td class="num">${badge}</td>
      </tr>`;
    } else {
      const list = gates.filter(g => g.gate_type === sr.key);
      if(!list.length){
        return `<tr style="opacity:.58"><td style="font-weight:500">${sr.label}</td><td class="num tnum">-</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td class="num"><span class="badge">${sr.note || "未开始"}</span></td></tr>`;
      }
      let wMs = 0, pending = false;
      list.forEach(g => {
        if(g.wait_ms > 0) wMs += g.wait_ms;
        else if(g.status === "pending" && g.created_at){ pending = true; wMs += Math.max(0, nowMs - new Date(g.created_at).getTime()); }
      });
      const last = list[list.length - 1];
      const badge = pending ? `<span class="badge b-warn">待确认</span>`
        : (last.decision === "approve" ? `<span class="badge b-ok">已通过</span>`
        : (last.decision === "reject" ? `<span class="badge b-err">已退回</span>`
        : `<span class="badge b-warn">${esc(DECISION_LABELS[last.decision]||last.status)}</span>`));
      return `<tr>
        <td style="font-weight:600">${sr.label}</td>
        <td class="num tnum">${list.length}</td>
        <td class="num tnum" style="color:var(--sub)">${wMs > 0 ? (pending?"已等 ":"等 ")+fmtDur(wMs) : "-"}</td>
        <td class="num" style="color:var(--sub)">-</td>
        <td class="num" style="color:var(--sub)">人工确认</td>
        <td class="num">${badge}</td>
      </tr>`;
    }
  }).join("");

  let orchRowHtml = "";
  if(orchRuns.length){
    const oTot = orchRuns.reduce((a,r)=>a+(r.total_tokens||0),0);
    const oIn = orchRuns.reduce((a,r)=>a+(r.input_tokens||0),0);
    const oCache = orchRuns.reduce((a,r)=>a+(r.cached_tokens||0),0);
    const oHit = (oIn + oCache) > 0 ? Math.round((oCache / (oIn + oCache)) * 100) : 0;
    orchRowHtml = `<tr style="background:var(--content)">
      <td style="font-weight:600;color:var(--sub)">主会话调度</td>
      <td class="num" style="color:var(--sub)">-</td>
      <td class="num" style="color:var(--sub)">不计入 AI 耗时</td>
      <td class="num tnum" style="font-weight:600">${fmtTok(oTot)}</td>
      <td class="num tnum" style="color:var(--sub)">缓存命中 ${oHit}%（跨阶段）</td>
      <td class="num"><span class="badge">跨阶段</span></td>
    </tr>`;
  }

  const runDetailRows = runs.map((r, i) => {
    const isOrch = r.role === "orchestrator";
    const durStr = isOrch ? "会话跨度"
      : (r.duration_ms > 0 ? fmtDur(r.duration_ms)
      : (r.status === "in_flight" && r.started_at ? `已运行 ${fmtDur(Math.max(0, nowMs - new Date(r.started_at).getTime()))}` : "-"));
    const badge = isOrch ? `<span class="badge b-pri">主对话</span>` : runStatusBadge(r.status);
    return `<tr>
      <td class="tnum" style="color:var(--sub)">#${i+1}</td>
      <td style="font-weight:500">${esc(ROLE_LABELS[r.role]||r.role)}</td>
      <td class="mono" style="color:var(--sub)">${esc((r.model_name||"-").split("/").pop())}</td>
      <td>${badge}</td>
      <td class="num tnum">${durStr}</td>
      <td class="num tnum" style="font-weight:600">${fmtTok(r.total_tokens)}</td>
      <td class="num tnum" style="color:var(--sub)">${fmtTok(r.input_tokens)} / ${fmtTok(r.output_tokens)} / ${fmtTok(r.cached_tokens)}</td>
      <td class="mono tnum" style="color:var(--sub);white-space:nowrap">${fmtShortTs(r.started_at)}</td>
    </tr>`;
  }).join("");

  return `
    <div class="kpi-4">
      <div class="kpi" style="background:var(--content)">
        <div class="kpi-lbl">累计 Token</div>
        <div class="kpi-val tnum">${fmtTok(track.total_tokens??runs.reduce((sum,r)=>sum+(r.total_tokens||0),0))}</div>
        <div class="kpi-sub">子任务 ${fmtTok(subRuns.reduce((sum,r)=>sum+(r.total_tokens||0),0))} · 主会话 ${fmtTok(orchRuns.reduce((sum,r)=>sum+(r.total_tokens||0),0))}</div>
      </div>
      <div class="kpi" style="background:var(--content)">
        <div class="kpi-lbl">AI 执行耗时</div>
        <div class="kpi-val tnum">${tm.aiMs > 0 ? fmtDur(tm.aiMs) : "-"}</div>
        <div class="kpi-sub">${tm.aiHasLive ? "含运行中的子任务，" : ""}不含主会话</div>
      </div>
      <div class="kpi" style="background:var(--content)">
        <div class="kpi-lbl">人工确认等待</div>
        <div class="kpi-val tnum">${tm.waitMs > 0 ? fmtDur(tm.waitMs) : "-"}</div>
        <div class="kpi-sub">${tm.waitHasLive ? "含当前待确认 · " : ""}共 ${gates.length} 次确认</div>
      </div>
      <div class="kpi" style="background:var(--content)">
        <div class="kpi-lbl">总历时</div>
        <div class="kpi-val tnum">${tm.spanMs > 0 ? fmtDur(tm.spanMs) : "-"}</div>
        <div class="kpi-sub">${track.status==="completed"?"创建至完成":(track.status==="cancelled"?"创建至末次执行":"创建至当前")}</div>
      </div>
    </div>

    <div class="task-sheet">
      <div class="task-line"><h3>分阶段耗时与用量</h3>
        <span class="task-muted">输入 / 输出 / 缓存</span>
        <div class="task-usage">${renderMiniBar(...["input_tokens","output_tokens","cached_tokens"].map(k=>runs.reduce((sum,r)=>sum+(r[k]||0),0)))}</div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr><th>阶段</th><th class="num">轮次</th><th class="num">耗时</th><th class="num">Token</th><th class="num">输入 / 输出 / 缓存</th><th class="num">状态</th></tr></thead>
        <tbody>${rowsHtml}${orchRowHtml}</tbody>
      </table></div>
      <div style="font-size:12px;color:var(--sub)">主会话的 Token 按任务汇总，不拆分到各阶段。</div>
    </div>

    <div style="display:flex;flex-direction:column;gap:10px;padding-top:16px;border-top:1px solid var(--bd-soft)">
      <div style="font-size:12px;font-weight:600;color:var(--sub)">每轮执行明细（共 ${runs.length} 条）</div>
      ${runs.length ? `<div class="table-wrap"><table>
        <thead><tr><th>#</th><th>角色</th><th>模型</th><th>状态</th><th class="num">耗时</th><th class="num">Token</th><th class="num">输入 / 输出 / 缓存</th><th>开始时间</th></tr></thead>
        <tbody>${runDetailRows}</tbody>
      </table></div>` : `<div class="empty">暂无 AI 执行记录</div>`}
    </div>
  `;
}
/*__QUALITY_SCRIPT__*/
/*__DETAIL_SCRIPT__*/
function renderDetailView(){
  const root = $("view-detail");
  const found = findTrack(state.selectedTrackId);
  if(!found){
    root.innerHTML = state.bootLoaded ? '<div class="empty">该需求不在当前可见列表中，请刷新或返回列表。</div>' : '<div class="empty">正在加载需求…</div>';
    return;
  }
  const { story: s, track: t } = found;
  const sm = statusMeta(t);
  const phase=workflowSteps(t).find(st=>state.detailTab==="phase-"+st.key);
  if(!phase&&state.detailTab!=="history"&&!Object.hasOwn(detailPages,state.detailTab))state.detailTab="overview";
  const focus=phase?.key||(state.detailTab==="confirm"?t.pending_gate?.gate_type:null);

  // Hero Callout
  let callout = "";
  const allowed = canMutateTrack(t);
  if(t.status === "blocked"){
    callout = `<div class="callout err">
      <div><div class="callout-title" style="color:var(--err)">任务已暂停</div><div class="callout-desc">${esc(t.blocked_reason || "连续失败次数已达上限。")}</div></div>
      ${allowed ? `<button class="btn btn-err-solid" onclick="setDetailTab('confirm')">查看并处理</button>` : ""}
    </div>`;
  } else if(t.pending_gate && state.detailTab !== "confirm"){
    const pg = t.pending_gate;
    const qs = Array.isArray((pg.payload||{}).open_questions) ? pg.payload.open_questions : [];
    const openCnt = qs.filter(x => !String(x).includes("已关闭")).length;
    const sumLine = pg.summary ? esc(String(pg.summary).length>160?String(pg.summary).slice(0,160)+"…":pg.summary) : (openCnt ? `还有 ${openCnt} 个问题待核实` : "");
    callout = `<div class="callout warn">
      <div style="min-width:0;flex:1">
        <div class="callout-title">${allowed ? esc(GATE_LABELS[pg.gate_type] || "确认当前结果") : esc(statusMeta(t).label)}</div>
        ${sumLine ? `<div class="callout-desc">${sumLine}</div>` : ""}
      </div>
      ${allowed ? `<button class="btn btn-pri" data-act="detail-tab" data-tab="confirm">查看并确认 →</button>` : `<span class="badge">当前账号无确认权限</span>`}
    </div>`;
  } else if(t.status === "completed"){
    callout = `<div class="callout ok">
      <div class="callout-title" style="color:var(--ok)">已交付</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">${(t.mr_links||[]).map(mr => renderMrLink(mr, "btn btn-sm")).join("")}</div>
    </div>`;
  } else if(t.status === "cancelled"){
    callout = `<div class="callout" style="background:var(--content)"><div class="callout-desc" style="margin:0">任务已作废，历史记录仍可查看。</div></div>`;
  } else if(isDeferredCommit(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    const dg = t.last_deferred_gate || {};
    const reason = dg.comment ? `暂缓说明：${esc(dg.comment)}。` : "";
    callout = `<div class="callout" style="background:var(--content)">
      <div style="min-width:0;flex:1">
        <div class="callout-title">已暂缓提交</div>
        <div class="callout-desc">${reason}准备好后可重新申请授权，或在 OpenCode 中发送 <code>${esc(resumeCmd)}</code> 继续。</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        ${allowed ? `<button class="btn btn-pri" onclick="reopenCommitGate()">重新申请提交授权</button>` : ""}
        <button class="btn" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">复制指令</button>
      </div>
    </div>`;
  } else if(waitingForCodeRequest(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    callout = `<div class="callout warn">
      <div style="min-width:0;flex:1">
        <div class="callout-title">待终端发起代码确认</div>
        <div class="callout-desc">${t.workflow.test==="skipped" ? "本轮已跳过测试分析" : "本轮无需复测"}。${allowed ? `若终端没有继续，请在 OpenCode 中发送 <code>${esc(resumeCmd)}</code>。` : "请联系负责人在 OpenCode 中继续。"}</div>
      </div>
      ${allowed ? `<button class="btn" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">复制指令</button>` : ""}
    </div>`;
  } else if(activeReceipt(t)){
    const receipt = activeReceipt(t);
    callout = `<div class="callout ${receipt.attention ? "warn" : ""}"><div>
      <div class="callout-title">${esc(receipt.label)}</div>
      <div class="callout-desc">${esc(receipt.desc)}</div>
    </div></div>`;
  } else if(longRunning(t)){
    callout = `<div class="callout warn"><div>
      <div class="callout-title">${esc(STAGE_TEXT[t.current_stage])}已持续 ${Math.floor((Date.now()-Date.parse(t.active_run_started_at))/60000)} 分钟，尚未收到结束回执</div>
      <div class="callout-desc">请在终端核对执行状态。流程仍保留在途记录，核实前请勿重复派发。</div>
    </div></div>`;
  } else if(isAutoWaking(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    const wt = (t.auto_wake && t.auto_wake.session_title) ? `「${esc(t.auto_wake.session_title)}」` : "";
    const delivering = wakeStatusOf(t) === "delivering";
    callout = `<div class="callout ok" style="background:var(--pri-soft);border-color:color-mix(in srgb,var(--pri) 28%,transparent)">
      <div style="min-width:0;flex:1">
        <div class="callout-title" style="color:var(--pri)">${delivering ? `正在发送继续执行指令${wt}…` : `已向 OpenCode 发送指令${wt}`}</div>
        <div class="callout-desc">${delivering ? "正在等待终端确认接收。" : "指令已送达，等待终端开始执行。"}</div>
      </div>
      <button class="btn btn-sm" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">备用指令</button>
    </div>`;
  } else if(isWakeFailed(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    const reason = (t.auto_wake && t.auto_wake.wake_error) ? String(t.auto_wake.wake_error) : "未能确认 OpenCode 会话收到唤醒指令";
    callout = `<div class="callout warn" style="border-color:var(--err-bd);background:var(--err-soft)">
      <div style="min-width:0;flex:1">
        <div class="callout-title" style="color:var(--err)">未确认指令是否送达</div>
        <div class="callout-desc">${esc(reason)}。如终端未继续，请在 OpenCode 中发送 <code>${esc(resumeCmd)}</code> 。</div>
      </div>
      <button class="btn btn-err" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">复制指令</button>
    </div>`;
  } else if(isWaitingResume(t) && t.workflow?.test==="need_human" && t.current_stage==="TEST_ANALYSIS_RUNNING"){
    callout = `<div class="callout warn"><div>
      <div class="callout-title">测试分析待澄清</div>
      <div class="callout-desc">请${allowed ? "" : "联系负责人"}在 OpenCode 中回答测试 Agent 的问题，补充信息后继续。</div>
    </div></div>`;
  } else if(isWaitingResume(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    callout = `<div class="callout warn">
      <div style="min-width:0;flex:1">
        <div class="callout-title">等待 OpenCode 继续执行</div>
        <div class="callout-desc">请在 OpenCode 中发送 <code>${esc(resumeCmd)}</code> 。</div>
      </div>
      <button class="btn" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">复制指令</button>
    </div>`;
  }

  // Keep actionable warnings visible, avoid repeating the gate instructions on every tab.
  if(!["overview","confirm"].includes(state.detailTab))callout="";
  if(state.detailTab==="confirm" && (t.status==="blocked" || (!t.pending_gate && t.current_stage==="TEST_ANALYSIS_RUNNING" && !isWakeFailed(t) && !isAutoWaking(t) && !longRunning(t))))callout="";
  const lastWarns = state.lastWarningsByTrack[t.track_id] || [];
  if(lastWarns.length){
    callout = `<div class="callout warn" style="margin-bottom:10px">
      <div style="min-width:0;flex:1">
        <div class="callout-title">操作提醒</div>
        <div class="callout-desc" style="display:flex;flex-direction:column;gap:3px">${lastWarns.map(w => `<span>• ${esc(w)}</span>`).join("")}</div>
      </div>
      <button class="btn btn-sm" data-act="dismiss-warns" data-tid="${esc(t.track_id)}">知道了</button>
    </div>` + callout;
  }

  // The workflow and the five detail views share the same trace.
  const tr = state.traceData;
  const arts = state.artifactsData || [];
  const { docs: _docArts, receipts: _receiptArts } = splitAndSortArtifacts(arts);
  const docArtsCount = _docArts.length;
  let activeArt = null;
  let leftHtml = "";

  if(phase){
    leftHtml=stagePage(phase,s,t,tr,_docArts);
  } else if(state.detailTab === "overview"){
    const pgPayload = (t.pending_gate && t.pending_gate.payload) || {};
    const pts = parseSummaryPoints(pgPayload.requirement_summary);
    const allEvents = (tr?.timeline||[]).filter(it=>it.kind==="event");
    const eventsOnly = allEvents.filter(it=>["story_created","track_initialized","track_dispatched","test_analysis_decided","stage_changed","gate_requested","gate_decided","run_paused_need_human","circuit_broken","circuit_reset","lint_exempted","story_cancelled","track_cancelled","track_completed"].includes(it.title));
    const milestones=new Set(eventsOnly);
    const extraEvents=allEvents.filter(it=>!milestones.has(it));
    const toolCalls = tr ? (tr.timeline||[]).filter(it => it.kind === "tool_call") : [];

    const summaryBlock = pts.length ? `
      <div style="display:flex;flex-direction:column;gap:8px;padding-bottom:18px;border-bottom:1px solid var(--bd-soft)">
        <div style="font-size:12px;font-weight:600;color:var(--sub)">AI 整理的需求要点</div>
        <ul style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:6px;font-size:12px;line-height:1.6">
          ${pts.map(p => `<li>${esc(p)}</li>`).join("")}
        </ul>
      </div>` : "";

    const mileBlock = !tr ? `<div class="empty">正在加载进展记录…</div>`
      : (eventsOnly.length ? `<div class="tl-list">${eventsOnly.map((ev, i) => {
          const h = formatEventHuman(ev);
          const line = i < eventsOnly.length - 1 ? `<div class="tl-line"></div>` : "";
          return `<div class="tl-row">
            <div class="tl-rail"><div class="tl-dot ${h.cls}"></div>${line}</div>
            <div class="tl-content">
              <div class="tl-top"><span class="tl-title">${esc(h.title)}</span><span class="mono tnum" style="color:var(--sub)">${fmtShortTs(ev.ts)}</span></div>
              ${h.desc ? `<div class="tl-desc">${esc(h.desc)}</div>` : ""}
            </div>
          </div>`;
        }).join("")}</div>` : `<div class="empty">暂无关键进展记录</div>`);

    const dbgBlock = toolCalls.length ? `<details class="dbg">
      <summary><span><span class="chev">›</span> 工具调用记录（${toolCalls.length} 条）</span></summary>
      <div style="display:flex;flex-direction:column;gap:4px;max-height:300px;overflow:auto">
        ${toolCalls.map(it => `<div class="dbg-row">
          <span><b style="color:var(--fg)">${esc(it.title)}</b> · ${esc(ROLE_LABELS[it.actor]||it.actor)}${it.error_code ? ` · <span style="color:var(--err)">${esc(it.error_code)}</span>` : ""}${it.duration_ms!=null ? ` · ${it.duration_ms}ms` : ""}</span>
          <span class="tnum">${fmtTs(it.ts).slice(11)}</span>
        </div>`).join("")}
      </div>
    </details>` : "";

    const latestDocs=_docArts.slice().sort((a,b)=>String(b.created_at||"").localeCompare(String(a.created_at||""))).slice(0,4);
    const timing=computeTrackTiming(t,tr);
    leftHtml=`${summaryCards(t,tr)}<div class="task-columns">
      <div class="task-sheet">
        ${summaryBlock}
        <h3>最近动态</h3>
        ${mileBlock}
        ${extraEvents.length?`<details class="dbg"><summary>其他流程记录（${extraEvents.length}）</summary>
          ${extraEvents.map(e=>`<div class="dbg-row">${esc(fmtShortTs(e.ts))} · ${esc(e.title)}<div>${esc(formatEventHuman(e).desc)}</div></div>`).join("")}</details>`:""}
        ${dbgBlock}
      </div>
      <div class="task-side">
        ${t.quality?`<div class="task-info"><h3>${t.quality.gate_id===t.pending_gate?.gate_id?"质量报告":"上次质量报告"}</h3><div>${esc(t.quality.review||"暂无评审结论")}</div>
          ${manualChecks(t.workflow?.test_progress)?`<div>${manualChecks(t.workflow.test_progress)} 条用例需人工核实</div>`:""}
          <button class="task-link" data-act="detail-tab" data-tab="findings">${t.quality.pending} 项待跟进 · ${t.quality.conflicts} 项分歧 →</button></div>`:""}
        <div class="task-info"><h3>最新文档</h3>
          ${latestDocs.map(a=>`<button class="task-link task-doc" title="${esc(a.rel_path)}" data-act="pick-art-open" data-aid="${esc(a.artifact_id)}">${detailIcon("artifacts")}${esc(artifactMeta(a,s).name)}</button>`).join("")||'<span class="task-muted">暂无已同步文档</span>'}
          ${docArtsCount?`<button class="task-link" data-act="detail-tab" data-tab="artifacts">全部文档（${docArtsCount}）→</button>`:""}
        </div>
        <div class="task-info"><h3>执行概况</h3>
          <div class="kv-row">AI 执行<span>${timing.aiMs?fmtDur(timing.aiMs):"—"}</span></div>
          <div class="kv-row">确认等待<span>${timing.waitMs?fmtDur(timing.waitMs):"—"}</span></div>
          <button class="task-link" data-act="detail-tab" data-tab="metrics">查看用量 · ${fmtTok(t.total_tokens||0)} tok →</button>
        </div>
      </div></div>`;
  } else if(state.detailTab==="history"){
    leftHtml=gateHistory(tr);
  } else if(state.detailTab === "confirm"){
    if(t.status === "blocked"){
      leftHtml = `<div style="display:flex;flex-direction:column;gap:14px">
        <div class="callout err" style="padding:14px 16px"><div><div class="callout-title" style="color:var(--err)">已自动暂停</div><div class="callout-desc">${esc(t.blocked_reason || "连续失败达到上限")}</div></div></div>
        ${allowed ? `<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;justify-content:space-between">
          <button class="btn btn-ok" onclick="submitResetBreaker()">解除暂停</button>
          <button class="btn btn-err-ghost" onclick="submitCancelStory()">作废整个需求</button>
        </div>` : `<div class="empty">当前账号无操作权限。</div>`}
      </div>`;
    } else if(t.pending_gate){
      const pg = t.pending_gate;
      if(!allowed){
        leftHtml = `<div class="empty">当前账号无确认权限。${t.owner_username ? `请联系负责人 <b>${esc(t.owner_display_name||t.owner_username)}</b>。` : "该任务尚未分配负责人。"}</div>`;
      } else {
        const isScope = pg.gate_type === "confirm_design_scope";
        const isCode = pg.gate_type === "confirm_code";
        const payload = pg.payload || {};
        const rawVerdict = String(payload.review_conclusion || payload.review_verdict || "").trim();
        const reviewPassed = ["评审通过", "approved", "passed"].includes(rawVerdict.toLowerCase());
        const defaultReposList = Array.isArray(payload.change_repos) && payload.change_repos.length ? payload.change_repos : (t.change_repos || []);
        const defaultRepos = defaultReposList.join(", ");
        const regRepos = Array.isArray(s.project_repos) ? s.project_repos : [];
        const defaultNotes = String(payload.scope_notes || "");
        const questions=payload.open_questions?.length?payload.open_questions:payload.top_open_questions;
        const qs=Array.isArray(questions)?questions.map(q=>typeof q==="string"?q:
          [q?.id,q?.question||q?.title||q?.text||JSON.stringify(q)].filter(Boolean).join(" ")):[];
        const reqLocked = s.req_status === "confirmed";
        const repoPickerHtml = regRepos.length ? `
          <div class="perm-checks" id="cf-repos-checks" style="padding:10px 12px;border:1px solid var(--bd);border-radius:10px;background:var(--content)">
            ${regRepos.map(rn => `<label><input type="checkbox" data-repo-chk="${esc(rn)}" ${defaultReposList.includes(rn)?"checked":""}> <code>${esc(rn)}</code></label>`).join("")}
          </div>` : `
          <input id="cf-repos" class="input mono" style="width:100%" value="${esc(defaultRepos)}" placeholder="例如：project_back_sh_born">`;

        // Build rich context block from pg.summary & pg.payload so user never has to go back to terminal!
        const ctxBlocks = [];
        const statusChips = [];
        if(rawVerdict){
          statusChips.push(`<span class="badge ${reviewPassed?'b-ok':'b-err'}">评审结论：${esc(rawVerdict==="approved"?"通过":(rawVerdict==="rejected"?"不通过":rawVerdict))}</span>`);
        }
        if(payload.lint){
          const lOk = String(payload.lint).includes("通过") || String(payload.lint).includes("0");
          statusChips.push(`<span class="badge ${lOk?'b-ok':'b-warn'}">规范扫描：${esc(payload.lint)}</span>`);
        }
        if(payload.compile){
          statusChips.push(`<span class="badge">编译：${esc(payload.compile)}</span>`);
        }
        if(payload.commit_push){
          statusChips.push(`<span class="badge">提交：${esc(payload.commit_push)}</span>`);
        }
        if(payload.target_branch || t.target_branch){
          statusChips.push(`<span class="badge mono">分支：${esc(payload.target_branch || t.target_branch)}</span>`);
        }
        if(statusChips.length){
          ctxBlocks.push(`<div style="display:flex;flex-wrap:wrap;gap:6px">${statusChips.join("")}</div>`);
        }

        const hl = Array.isArray(payload.highlights) ? payload.highlights : [];
        if(hl.length){
          ctxBlocks.push(`<div style="display:flex;flex-direction:column;gap:6px">
            <h3>核心改动与核实要点</h3>
            <ul style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:5px;font-size:14px;line-height:1.75">${hl.map(x => `<li>${esc(x)}</li>`).join("")}</ul>
          </div>`);
        }

        const analysis=isScope && payload.requirement_review;
        if(analysis){
          ctxBlocks.push(requirementSummary(analysis));
        } else if(isScope && payload.requirement_summary){
          const rPts = parseSummaryPoints(payload.requirement_summary);
          if(rPts.length){
            ctxBlocks.push(`<div style="display:flex;flex-direction:column;gap:6px">
              <div style="font-size:12px;font-weight:600">需求原文摘要</div>
              <ul style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:5px;font-size:12px;line-height:1.6">${rPts.map(x => `<li>${esc(x)}</li>`).join("")}</ul>
            </div>`);
          }
        }
        if(payload.revision_note){
          ctxBlocks.push(`<div style="font-size:12px;color:var(--sub);padding:9px 12px;border-radius:9px;background:var(--content);border:1px solid var(--bd-soft)"><b>修订说明：</b>${esc(payload.revision_note)}</div>`);
        }

        const issues = Array.isArray(payload.issues) ? payload.issues : [];
        if(issues.length){
          ctxBlocks.push(`<div style="display:flex;flex-direction:column;gap:6px">
            <div style="font-size:12px;font-weight:600">发现的问题（${issues.length} 条）</div>
            <div class="q-list">${issues.map(it => {
              const obj = typeof it === "object" && it ? it : { title: String(it) };
              const sev = String(obj.severity || "提示");
              const sevCls = /block|major|critical/i.test(sev) ? "b-err" : "b-warn";
              return `<div class="q-item"><span class="badge badge-sq ${sevCls}">${esc(sev)}</span><span><b>${esc(obj.title||obj.id||"")}</b>${obj.file ? ` <code style="margin-left:4px">${esc(obj.file)}${obj.line?":"+obj.line:""}</code>` : ""}${obj.description ? `<div style="color:var(--sub);margin-top:2px">${esc(obj.description)}</div>` : ""}</span></div>`;
            }).join("")}</div>
          </div>`);
        }

        const chFiles = Array.isArray(payload.changed_files) ? payload.changed_files : [];
        if(chFiles.length && !payload.delivery_plan){
          ctxBlocks.push(`<div style="display:flex;flex-direction:column;gap:6px">
            <div style="font-size:12px;font-weight:600">变更文件清单（${chFiles.length} 个）</div>
            <div style="border:1px solid var(--bd);border-radius:10px;background:var(--content);padding:9px 12px;display:flex;flex-direction:column;gap:4px">
              ${chFiles.map(fp => `<div class="mono" style="word-break:break-all;font-size:12px">${esc(fp)}</div>`).join("")}
            </div>
          </div>`);
        }

        const docLinks = [];
        const tryDocLink = (rawPath, label) => {
          if(!rawPath) return;
          const rp = String(rawPath);
          const hit = arts.find(a => a.rel_path === rp || a.rel_path.endsWith("/" + rp) || a.rel_path.endsWith(rp));
          if(hit && hit.artifact_id) docLinks.push(`<button class="btn btn-sm" data-act="pick-art-open" data-aid="${esc(hit.artifact_id)}">${esc(label)} →</button>`);
        };
        if(pg.gate_type==="git_authorize" && payload.delivery_plan){
          const plan=payload.delivery_plan;
          ctxBlocks.push(`<div class="task-info" style="overflow-wrap:anywhere"><h3>本次提交范围</h3>
            <div>分支　<code>${esc(payload.target_branch)}</code></div>
            <div>接口变更 ${esc(plan.api_count)} 项 · 配置变更 ${esc(plan.config_count)} 项 · ${plan.api_preview_hash?"同步接口至 "+esc(plan.target_group):"不同步接口平台"}</div>
            ${Object.entries(plan.repos).map(([repo,r])=>`<h4>${esc(repo)}</h4>
              <div style="white-space:pre-wrap">${esc(r.commit_message)}</div>
              <details><summary>纳入提交 · ${r.files.length} 个文件</summary>
              ${r.files.map(f=>`<div class="mono">${esc(f)}</div>`).join("")}</details>
              ${Object.entries(r.excluded).map(([f,reason])=>`<div style="color:var(--warn)">排除并保留本地　${esc(f)} · ${esc(reason)}</div>`).join("")}`).join("")}
            <details><summary>合并请求说明</summary><div style="white-space:pre-wrap">${esc(plan.mr_description)}</div></details></div>`);
          tryDocLink("04-delivery/"+plan.execution_id+"/delivery.html", "查看研发交付说明书");
        } else if(payload.design_review){
          const d=payload.design_review;
          ctxBlocks.push(`<div><strong>总体技术方案</strong><p>${esc(d.summary)}</p>
            <div class="sub">${esc(d.file_count)} 个计划文件 · ${esc(d.decision_count)} 项决策 · ${esc(d.check_count)} 个验收场景</div>
            ${d.preserve.length ? "<p><b>保持不变</b></p><ul>"+d.preserve.map(v=>"<li>"+esc(v)+"</li>").join("")+"</ul>" : ""}
            ${d.gaps.length ? "<p><b>待核实</b></p><ul>"+d.gaps.map(v=>"<li>"+esc(v)+"</li>").join("")+"</ul>" : ""}</div>`);
          tryDocLink("tracks/"+t.track_key+"/02-design/design.html", "查看技术设计说明书");
          tryDocLink("tracks/"+t.track_key+"/02-design/design.md", "查看开发用 Markdown");
        } else {
          tryDocLink(payload.design_doc || "02-design/design.md", "查看技术设计方案");
        }
        if(payload.review_report) tryDocLink(payload.review_report, "查看独立代码评审报告");
        if(docLinks.length){
          ctxBlocks.push(`<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center"><span style="font-size:12px;color:var(--sub)">关联文档：</span>${docLinks.join("")}</div>`);
        }

        // Generic fallback for any extra meaningful keys (commit msg, env vars, api diff, notes, options, etc.)
        const handledKeys = new Set([
          "phase","story_key","external_source","external_ref","directory_manifest_sha256","payload_sha256",
          "code_tree_sha","artifacts","change_repos","reference_repos","scope_notes","requirement_summary","requirement_review","design_review",
          "revision_note","open_questions","top_open_questions","review_conclusion","review_verdict","tweak_allowed","lint","compile","commit_push",
          "highlights","issues","changed_files","design_doc","review_report","target_branch","confirmed_options","figma_url","choices",
          "is_review_stale","reviewed_diff_sha256","current_diff_sha256","scope_gaps","test_analysis_summary"
        ]);
        if(payload.delivery_plan) ["repos","repo_branches","delivery_plan","api_preview_hash"].forEach(k=>handledKeys.add(k));
        const extraRows = Object.entries(payload).filter(([k,v]) => !handledKeys.has(k) && v !== null && v !== undefined && v !== "");
        if(extraRows.length){
          ctxBlocks.push(`<details class="task-more"><summary>更多待核对信息 · ${extraRows.length} 项</summary>
            ${extraRows.map(([k,v]) => `<div class="kv-row"><span class="kv-k mono">${esc(k)}</span><span class="kv-v" style="max-width:75%">${esc(typeof v === "string" ? v : JSON.stringify(v))}</span></div>`).join("")}
          </details>`);
        }

        const staleWarnHtml = payload.is_review_stale === true
          ? `<div class="callout warn" style="padding:10px 12px;margin:0"><div class="callout-desc" style="margin:0;color:var(--warn)"><b>⚠ 当前代码为微调后版本，尚未重新独立评审</b>（旧评审指纹：<code>${esc(String(payload.reviewed_diff_sha256||"").slice(0,18))}</code> ≠ 当前：<code>${esc(String(payload.current_diff_sha256||"").slice(0,18))}</code>）。</div></div>`
          : "";
        const scopeGaps = Array.isArray(payload.scope_gaps) ? payload.scope_gaps : [];
        const scopeGapsHtml = scopeGaps.length
          ? `<div class="callout err" style="padding:10px 12px;margin:0"><div class="callout-desc" style="margin:0;color:var(--err)"><b>⚠ 较原设计文件清单缺少以下变更文件：</b>${scopeGaps.map(f => `<code>${esc(f)}</code>`).join("、")}</div></div>`
          : "";
        const taSum = isCode && payload.test_analysis_summary && typeof payload.test_analysis_summary === "object"
          ? payload.test_analysis_summary : null;
        let testSummaryHtml = "";
        if(taSum){
          const st = String(taSum.status || "not_run");
          const conc = String(taSum.conclusion || "");
          const counts = taSum.counts || {};
          const progress = taSum.progress;
          const pendingCases = t.quality?.gate_id===pg.gate_id ? t.quality.retest : progress?.counts?.MISMATCH;
          const badgeCls = st==="completed"
            ? (conc==="MISMATCH"?"b-err":(conc==="MATCH"&&!taSum.is_stale&&!manualChecks(progress)?"b-ok":"b-warn"))
            : (st==="failed"?"b-err":"");
          const stLabel = st==="completed"
            ? (taSum.is_stale ? `结果已过期` : (conc==="MATCH"?(manualChecks(progress)?"本轮符合，仍有待核实项":"静态符合"):(conc==="MISMATCH"?"存在明确偏差":(conc==="NEEDS_CONFIRMATION"?"存在待确认项":"存在未验证项"))))
            : (st==="skipped"?(t.workflow?.test==="no_retest" ? "无需复测" : "本轮已跳过"):(st==="failed"?"执行失败":({running:"分析进行中",pending:"待派发",need_human:"待澄清"}[st] || "未执行")));
          const linkBtns = [];
          if(taSum.report_artifact_id){
            linkBtns.push(`<button type="button" class="btn btn-sm" data-act="pick-art-open" data-aid="${esc(taSum.report_artifact_id)}">查看测试分析报告 →</button>`);
          }
          if(taSum.cases_artifact_id){
            linkBtns.push(`<button type="button" class="btn btn-sm" data-act="pick-art-open" data-aid="${esc(taSum.cases_artifact_id)}">查看测试用例清单 →</button>`);
          }
          testSummaryHtml = `<div style="border:1px solid var(--bd);border-radius:12px;padding:12px 14px;background:var(--card);display:flex;flex-direction:column;gap:8px">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <span style="font-size:13px;font-weight:600">独立测试分析</span>
                <span class="badge ${badgeCls}">${esc(stLabel)}</span>
                ${taSum.depth && taSum.depth!=="skip" ? `<span class="badge">${esc(({full:"完整分析",light:"轻量分析",skip:"跳过分析"})[taSum.depth] || taSum.depth)}</span>` : ""}
                ${st==="completed" ? `<span style="font-size:12px;color:var(--sub)">仅分析代码，未运行用例</span>` : ""}
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                ${linkBtns.join("")}
                ${progress && !pendingCases ? (t.workflow?.test==="no_retest" ? "" : "无需复测") : `<button type="button" class="btn btn-sm" onclick="rerunTestAnalysis('${esc(t.track_id)}', ${Number(t.version||0)})">${progress ? "仅复测存在偏差的用例" : "发起测试分析"}</button>`}
              </div>
            </div>
            ${progress ? `<div>${testProgressText(progress, st==="completed")}。此前符合的 ${Number(st==="completed" ? progress.historical_match : progress.counts.MATCH)} 条未重复分析。待复测 ${Number(pendingCases)}，待确认 ${Number(progress.counts.NEEDS_CONFIRMATION)}，证据不足 ${Number(progress.counts.UNVERIFIED)}，不适用 ${Number(progress.counts.NOT_APPLICABLE)}</div>` : ""}
            ${taSum.decision_reason ? `<div style="font-size:12px;color:var(--sub)">策略依据：${esc(taSum.decision_reason)}</div>` : ""}
            ${taSum.pack_missing ? `<div style="font-size:12px;color:var(--warn)">覆盖边界：${esc(taSum.coverage_scope || "仅通用分析（未加载当前技术栈专项规范包）")}</div>` : ""}
            ${taSum.has_evidence_gap ? `<div style="font-size:12px;color:var(--warn)">证据缺口：存在未读取的二进制/超限/不可读文件${Array.isArray(taSum.unreadable_files)&&taSum.unreadable_files.length?`（${esc(taSum.unreadable_files.join("、"))}）`:""}</div>` : ""}
            ${taSum.rules_check_status==="unknown" ? `<div style="font-size:12px;color:var(--warn)">规则核验状态：未核验当前规则版本（缺少本地规则校验来源）</div>` : ""}
            ${taSum.is_stale && Array.isArray(taSum.stale_reasons) && taSum.stale_reasons.length ? `<div style="font-size:12px;color:var(--warn)">过期原因：${esc(taSum.stale_reasons.join("；"))}</div>` : ""}
            ${taSum.last_error ? `<div style="font-size:12px;color:var(--err)">失败原因：${esc(taSum.last_error)}</div>` : ""}
            ${st==="completed" ? `<div style="display:flex;gap:10px;flex-wrap:wrap;font-size:12px">
              <span>明确偏差：<b>${Number(counts.MISMATCH||0)}</b></span>
              <span>待确认：<b>${Number(counts.NEEDS_CONFIRMATION||0)}</b></span>
              <span>未验证：<b>${Number(counts.UNVERIFIED||0)}</b></span>
              <span>静态符合：<b>${Number(counts.MATCH||0)}</b></span>
              <span>不适用：<b>${Number(counts.NOT_APPLICABLE||0)}</b></span>
            </div>` : ""}
          </div>`;
        }
        const wakeInfo = t.auto_wake || {};
        const wakeChipHtml = wakeInfo.active
          ? `确认后将尝试唤醒终端${wakeInfo.session_title ? "「"+esc(wakeInfo.session_title)+"」":""}。`
          : `未连接自动唤醒。确认后如需继续，请在 OpenCode 输入 <code>继续 ${esc(s.story_key)}</code>。`;
        const liveReport = isCode && t.quality?.gate_id===pg.gate_id;
        const gateStep=WORKFLOW.find(st=>st.key===pg.gate_type);
        const actionTitle={confirm_design_scope:"请确认需求范围",confirm_design:"请确认设计方案",confirm_code:"请确认代码",git_authorize:"请确认是否授权提交"};
        leftHtml = `<div class="task-columns gate-work">
          <div class="task-sheet">
          <div class="gate-banner"><span class="role-icon">${detailIcon("confirm",23)}</span>
            <div><div class="task-line"><h2>${actionTitle[pg.gate_type]||esc(gateStep.label)}</h2>
            <span class="badge b-pri">确认点 ${gateStep.gate} / 4</span></div>
            ${liveReport?`<div class="task-summary">评审与静态分析共 ${Number(t.quality.pending)||0} 项待跟进，${Number(t.quality.conflicts)||0} 项结论分歧。确认后进入交付准备，提交代码需另行授权。</div>`:pg.summary?`<div class="task-summary">${esc(pg.summary)}</div>`:""}</div>
          <button type="button" class="task-link task-jump">前往确认区 ↓</button></div>
          ${isScope?requirementReading(t,tr,_docArts):""}
          ${staleWarnHtml}
          ${scopeGapsHtml}
          ${liveReport?`<section class="quality" id="quality-live">正在核对质量报告…</section>
            <details class="task-more"><summary>原始报告、用例与变更详情</summary>
            ${pg.summary?`<div class="task-summary">${esc(pg.summary)}</div>`:""}`:""}
          ${testSummaryHtml}

          ${ctxBlocks.length ? `<div style="display:flex;flex-direction:column;gap:14px;padding:14px 16px;border:1px solid var(--bd);border-radius:12px;background:var(--card)">${ctxBlocks.join("")}</div>` : ""}

          ${liveReport?"</details>":""}
          ${qs.length ? `<div style="display:flex;flex-direction:column;gap:8px">
            <div style="font-size:15px;font-weight:600">待核实问题（${qs.filter(q => !String(q).includes("已关闭")).length} 条待确认）</div>
            <div class="q-list">${qs.map(q => {
              const sQ = String(q);
              const m = sQ.match(/^(Q-?\d+)\s*(.*)$/i);
              const code = m ? m[1] : "•";
              const body = m ? m[2] : sQ;
              const resolved = sQ.includes("已关闭");
              return `<div class="q-item ${resolved?'done':''}"><span class="badge badge-sq ${resolved?'b-ok':'b-warn'} mono">${esc(code)}</span><span>${esc(body)}</span></div>`;
            }).join("")}</div>
          </div>` : ""}
          ${isScope?`<div><label class="field-lbl" for="cf-repos">拟修改仓库（必填${regRepos.length?"":"，仅填目录名，英文逗号分隔，基准分支写入补充意见"}）</label>${repoPickerHtml}</div>`:""}
          ${isScope?"":stageHistory(gateStep,tr,pg.gate_id)}
          </div>
          <div class="task-side" data-gate-form="${esc(pg.gate_id)}">
            <div class="task-info task-decision" tabindex="-1">
              ${gateMenu(pg)}
              ${liveReport?'<div class="task-muted" role="status" data-q-count hidden></div>':""}
              <div id="choice-panel" hidden>
              <div class="choice-effect" role="status"></div>
              <div>
                <label class="field-lbl" for="cf-notes">${isScope?"范围补充或退回意见":"确认意见"}</label>
                <textarea id="cf-notes" rows="3" placeholder="退回或微调时请填写具体修改要求">${isScope?esc(defaultNotes):""}</textarea>
                <button type="button" class="task-link" id="cf-suggest" hidden>填入该选项的建议意见</button>
              </div>
              ${isScope&&reqLocked?`<label class="chk" id="cf-unlock-label" style="color:var(--warn)" hidden><input type="checkbox" id="cf-unlock-req"> 解锁并重新分析共享需求原文（会影响其他端）</label>`:""}
              <button type="button" id="cf-submit" class="btn btn-pri" disabled>请先选择处理方式</button>
              <div class="task-wake">${wakeChipHtml}</div>
              </div>
            </div>
            ${pg.choices?.some(c=>c.decision==="cancel")?"":`<details class="task-danger"><summary>更多操作</summary>
              <button class="btn btn-err-ghost" onclick="submitCancelStory()">作废整个需求</button>
            </details>`}
          </div>
        </div>`;
      }
    } else {
      const hasActiveRun = Boolean(t.has_active_run || t.active_run);
      const skipButton = allowed ? `<button type="button" class="btn btn-sm" onclick="skipTestAnalysis('${esc(t.track_id)}', ${Number(t.version||0)})">跳过本轮（需填原因）</button>` : "";
      const taActionHtml = activeReceipt(t)
        ? `<div class="callout">${esc(activeReceipt(t).label)} · ${esc(activeReceipt(t).desc)}</div>`
        : t.current_stage === "TEST_ANALYSIS_RUNNING"
        ? (hasActiveRun
            ? `<div class="callout" style="padding:14px 16px;flex-direction:column;align-items:flex-start;gap:6px;margin-bottom:14px">
                <div class="callout-title">${longRunning(t) ? "测试分析等待回执" : '<span class="spin" style="margin-right:6px"></span>独立测试分析执行中'}</div>
                <div class="callout-desc" style="margin:0">分析完成后进入代码确认。</div>
              </div>`
            : t.workflow?.test==="need_human"
              ? `<div class="callout warn">测试分析待澄清，请${allowed ? "" : "联系负责人"}在 OpenCode 中补充信息后继续。${skipButton}</div>`
            : (allowed
                ? `<div class="callout warn" style="padding:14px 16px;flex-direction:column;align-items:flex-start;gap:8px;margin-bottom:14px">
                    <div class="callout-title">测试分析尚未完成</div>
                    <div class="callout-desc" style="margin:0">可重试，或填写原因后跳过本轮，进入代码确认。</div>
                    <div style="display:flex;gap:8px;flex-wrap:wrap">
                      <button type="button" class="btn btn-pri btn-sm" onclick="rerunTestAnalysis('${esc(t.track_id)}', ${Number(t.version||0)})">重试测试分析</button>
                      ${skipButton}
                    </div>
                  </div>`
                : ""))
        : "";
      leftHtml = taActionHtml + gateHistory(tr);
    }
  } else if(state.detailTab === "artifacts"){
    if(!_docArts.length){
      leftHtml = `<div style="padding:28px 20px"><div class="empty">暂无已同步的文档。</div></div>`;
    } else {
      activeArt = resolveActiveArtifact(_docArts);
      const curMeta = artifactMeta(activeArt, s);
      // Disambiguate duplicate titles using distinguishing filename suffix (common prefix stripped)
      const byName = {};
      _docArts.forEach(a => {
        const n = artifactMeta(a, s).name;
        if(!byName[n]) byName[n] = [];
        byName[n].push(a);
      });
      const titleById = {};
      const descById = {};
      Object.entries(byName).forEach(([n, grp]) => {
        if(grp.length <= 1){
          titleById[grp[0].artifact_id] = n;
          descById[grp[0].artifact_id] = artifactMeta(grp[0], s).shortDesc;
          return;
        }
        const stems = grp.map(a => String(a.rel_path || "").split("/").pop().replace(/\.[^.]+$/, ""));
        let lcp = stems[0] || "";
        for(const st of stems.slice(1)){
          let i = 0;
          while(i < lcp.length && i < st.length && lcp[i] === st[i]) i++;
          lcp = lcp.slice(0, i);
        }
        // Keep lcp ending at a separator when reasonable
        const cut = Math.max(lcp.lastIndexOf("_"), lcp.lastIndexOf("-"), lcp.lastIndexOf("."));
        const prefixLen = (cut >= 4) ? (cut + 1) : (lcp.length >= 6 ? lcp.length : 0);
        grp.forEach((a, idx) => {
          const tail = stems[idx].slice(prefixLen).replace(/^[_.-]+/, "");
          const ext = (String(a.rel_path || "").split(".").pop() || "").toLowerCase();
          const labelTail = tail || stems[idx] || `#${idx + 1}`;
          titleById[a.artifact_id] = `${labelTail}${ext ? "." + ext : ""}`;
          descById[a.artifact_id] = artifactMeta(a, s).badge ? `${n} · ${artifactMeta(a, s).shortDesc}` : artifactMeta(a, s).shortDesc;
        });
      });

      const stagesDef = [
        [1, "一", "需求基线"],
        [2, "二", "方案设计"],
        [3, "三", "评审与测试"],
        [4, "四", "交付产物"],
        [5, "五", "其他文档"]
      ];
      const q = String(state.artSearchQuery || "").trim().toLowerCase();
      const stageGroupsHtml = stagesDef.map(([stNum, cnIdx, stLbl]) => {
        const rawGrp = _docArts.filter(a => artifactMeta(a, s).stage === stNum);
        if(!rawGrp.length) return "";
        const grpList = q
          ? rawGrp.filter(a => {
              const hay = `${titleById[a.artifact_id] || ""} ${descById[a.artifact_id] || ""} ${a.rel_path || ""}`.toLowerCase();
              return hay.includes(q);
            })
          : rawGrp;
        if(q && !grpList.length) return "";
        const containsActive = grpList.some(a => activeArt && a.artifact_id === activeArt.artifact_id);
        let collapsed = false;
        if(!q){
          if(state.artStageCollapsed[stNum] !== undefined){
            collapsed = !!state.artStageCollapsed[stNum];
          } else if(grpList.length > 8 && !containsActive){
            collapsed = true;
          }
        }
        return `<div class="stage-grp ${collapsed ? "collapsed" : ""}" data-stage="${stNum}">
          <button type="button" class="stage-hdr" data-act="toggle-art-stage" data-stage="${stNum}" aria-expanded="${collapsed ? "false" : "true"}">
            <span><span class="stage-caret">${collapsed ? "▸" : "▾"}</span><span class="stage-num">${cnIdx}</span>${stLbl}</span>
            <span class="tnum">${q ? `${grpList.length}/${rawGrp.length}` : rawGrp.length}</span>
          </button>
          <div class="stage-grp-list">
          ${grpList.map(a => {
            const am = artifactMeta(a, s);
            const isAct = activeArt && a.artifact_id === activeArt.artifact_id;
            const dTitle = titleById[a.artifact_id] || am.name;
            const dSub = descById[a.artifact_id] || am.shortDesc;
            return `<button type="button" class="doc-item ${isAct?'active':''}" data-act="pick-art" data-aid="${esc(a.artifact_id)}" title="${esc(a.rel_path || dTitle)}">
              <div class="doc-item-top">
                <span class="doc-item-title">${esc(dTitle)}</span>
                ${am.badge ? `<span class="badge badge-sq ${am.cls}">${esc(am.badge)}</span>` : ""}
              </div>
              <div class="doc-item-sub">
                <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(dSub)}</span>
                <span class="tnum" style="flex-shrink:0">${a.size_bytes != null ? fmtBytes(a.size_bytes) : ""}</span>
              </div>
            </button>`;
          }).join("")}
          </div>
        </div>`;
      }).join("");

      const activeTitle = titleById[activeArt.artifact_id] || curMeta.name;
      leftHtml = `<div class="art-studio ${state.artNavCollapsed ? "nav-collapsed" : ""}">
        <aside class="art-nav" aria-label="文档阶段目录">
          <div class="art-nav-search"><input id="art-nav-search" type="search" placeholder="筛选文档名称 / 路径…" value="${esc(state.artSearchQuery || "")}" aria-label="筛选文档"></div>
          ${stageGroupsHtml || `<div class="empty" style="padding:14px">未匹配到相关文档</div>`}
        </aside>
        <div class="art-main">
          <div class="art-header">
            <div class="art-title-row">
              <h3 class="art-cn-title">
                <span>${esc(activeTitle)}</span>
                ${curMeta.badge ? `<span class="badge ${curMeta.cls}">${esc(curMeta.badge)}</span>` : ""}
              </h3>
              <div id="art-head-meta" class="art-meta-line tnum">归属：${esc(curMeta.scope)} · 第 ${activeArt.version} 版${activeArt.size_bytes != null ? " · 大小 " + fmtBytes(activeArt.size_bytes) : ""}</div>
            </div>
            ${t.pending_gate?.gate_type==="confirm_design_scope"?'<button type="button" class="task-link req-back" data-act="detail-tab" data-tab="confirm">← 返回范围确认</button>':""}
            <div id="art-toolbar-slot"></div>
          </div>
          <div id="art-preview-slot" class="art-body-wrap"></div>
          <div class="art-foot">
            <span>安全隔离渲染 · 支持章节目录跳转、深浅色同步与离线下载</span>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <button id="art-tech-btn" type="button" class="btn btn-sm" style="min-height:24px;padding:0 8px" onclick="toggleArtTechPath()">${state.showArtTechPath ? "隐藏存储路径" : "开发者信息（存储路径）"}</button>
              <code id="art-tech-path" class="mono ${state.showArtTechPath ? '' : 'hidden'}">${esc(activeArt.rel_path)}</code>
            </div>
          </div>
        </div>
      </div>`;
    }
  } else if(state.detailTab === "metrics"){
    leftHtml = renderMetricsTab(t, tr);
  } else {
    const fs = (tr && tr.findings) || [];
    const scanHtml = fs.length ? `<div class="table-wrap"><table><thead><tr><th>规则</th><th>状态</th><th>位置</th><th>说明 / 豁免理由</th></tr></thead><tbody>
      ${fs.map(f => `<tr><td class="mono">${esc(f.rule_code)}</td><td><span class="badge ${f.status==="exempted"?"b-warn":(f.status==="fixed"?"b-ok":"b-err")}">${f.status==="exempted"?"已豁免":(f.status==="fixed"?"已修复":"待修复")}</span></td><td class="mono" style="color:var(--sub)">${esc(f.file_path)}:${f.line_no||"-"}</td><td>${esc(f.exemption_reason||f.message)}</td></tr>`).join("")}
    </tbody></table></div>` : `<div class="empty">${tr?"暂无规范扫描记录。":"正在加载规范扫描记录…"}</div>`;
    leftHtml=`${t.quality?`<section class="quality" id="quality-history">正在加载质量报告…</section>`:
      `<div class="task-sheet"><h3>阶段结论</h3>${summaryCards(t,tr)}
      <span class="task-muted">此需求暂无综合质量报告，以下为已同步的原始资料。</span>
      ${docList(stageDocs("confirm_code",_docArts),s)||"暂无评审和测试文档"}</div>`}
      <div class="task-sheet"><h3>规范扫描${tr?" · "+fs.length+" 项":""}</h3>${scanHtml}</div>`;
  }

  const reading=state.detailTab==="artifacts";
  const restoreReading=rememberDetailReading(root,t);
  root.innerHTML=`<div class="workbench">
    ${flowRail(t,tr,focus,docArtsCount)}
    <div class="work-area">
      ${taskHeading(s,t,sm)}
      ${callout}
      <div class="work-content ${reading?"reading":""}">${leftHtml}</div>
      ${reading?"":returnDock(t)}
    </div></div>`;
  bindTaskDetail(root,t);
  restoreReading();
  const qualityLive=$("quality-live"), archive=$("quality-history");
  if(qualityLive) mountQuality(qualityLive,t,t.quality.gate_id,true);
  if(archive)mountQuality(archive,t,state.taskReportId||t.quality.gate_id,false);
  if(state.detailTab === "artifacts" && activeArt){
    const navEl = document.querySelector(".art-nav");
    if(navEl){
      if(state._artNavScrollTop) navEl.scrollTop = state._artNavScrollTop;
      navEl.addEventListener("scroll", () => { state._artNavScrollTop = navEl.scrollTop; }, { passive: true });
    }
    const searchInp = $("art-nav-search");
    if(searchInp){
      const applyFilter = () => {
        const q = String(searchInp.value || "").trim().toLowerCase();
        state.artSearchQuery = searchInp.value || "";
        document.querySelectorAll(".art-nav .stage-grp").forEach(grp => {
          const items = [...grp.querySelectorAll(".doc-item")];
          let shown = 0;
          items.forEach(it => {
            const hay = ((it.textContent || "") + " " + (it.getAttribute("title") || "")).toLowerCase();
            const match = !q || hay.includes(q);
            it.style.display = match ? "" : "none";
            if(match) shown++;
          });
          grp.style.display = (!q || shown > 0) ? "" : "none";
          const stNum = Number(grp.dataset.stage || 0);
          const countEl = grp.querySelector(".stage-hdr .tnum");
          if(countEl) countEl.textContent = q ? `${shown}/${items.length}` : String(items.length);
          if(q){
            grp.classList.remove("collapsed");
          } else if(state.artStageCollapsed[stNum] !== undefined){
            grp.classList.toggle("collapsed", !!state.artStageCollapsed[stNum]);
          }
          const hdr = grp.querySelector(".stage-hdr");
          const caret = grp.querySelector(".stage-caret");
          const col = grp.classList.contains("collapsed");
          if(hdr) hdr.setAttribute("aria-expanded", col ? "false" : "true");
          if(caret) caret.textContent = col ? "▸" : "▾";
        });
        let emptyEl = document.getElementById("art-nav-empty");
        const anyVisible = [...document.querySelectorAll(".art-nav .stage-grp")].some(g => g.style.display !== "none");
        if(q && !anyVisible){
          if(!emptyEl && navEl){
            emptyEl = document.createElement("div");
            emptyEl.id = "art-nav-empty";
            emptyEl.className = "empty";
            emptyEl.style.padding = "14px";
            emptyEl.textContent = "未匹配到相关文档";
            navEl.appendChild(emptyEl);
          }
        } else if(emptyEl){
          emptyEl.remove();
        }
      };
      searchInp.addEventListener("input", applyFilter);
    }
    mountArtifactPreview(s, t, tr, activeArt);
  }
}

/* ===== CONFIRMATION ACTIONS ===== */
function rerunTestAnalysis(trackId, expectedVersion){
  const found = findTrack(trackId);
  const wakeActive = Boolean(found && found.track && found.track.auto_wake && found.track.auto_wake.active);
  openConfirmModal({
    title: "重新发起测试分析？",
    desc: wakeActive
      ? "已有用例时，只复测上次发现偏差的用例。系统将尝试唤醒终端。"
      : "已有用例时，只复测上次发现偏差的用例。请在确认后到 OpenCode 输入「继续」。",
    warn: found?.track.pending_gate ? "当前的代码确认请求将失效。" : "",
    okText: "确认发起",
    danger: false,
    onConfirm: async () => {
      const r = await api(`/api/v1/tracks/${encodeURIComponent(trackId)}/test-analysis/action`, {
        method: "POST",
        body: JSON.stringify({ action: "rerun", expected_version: expectedVersion, policy: "full", reason: "看板发起重新测试分析" })
      });
      if(!r.ok){ toast("发起测试分析失败：" + r.message, "err"); return; }
      closeModal("sys-modal");
      toast(wakeActive ? "已请求终端开始测试分析" : "已发起测试分析，请在终端输入「继续」", "ok");
      await refreshAll(false);
    }
  });
}
function skipTestAnalysis(trackId, expectedVersion){
  openSysModal(
    "跳过本轮独立测试分析",
    `<p style="margin:0 0 10px;font-size:13px;color:var(--fg-2);line-height:1.6">跳过仅作用于本轮测试分析，开发自检、代码评审及安全规则保持不变。原因将被记录到审计事件中。</p>
     <label class="field-lbl" for="ta-skip-reason">跳过原因（必填）</label>
     <textarea id="ta-skip-reason" rows="3" placeholder="例如：本次测试分析工具超时，已人工复核相关代码分支…"></textarea>`,
    `<button class="btn" onclick="closeModal('sys-modal')">取消</button>
     <button class="btn btn-pri" id="ta-skip-submit">跳过并进入代码确认</button>`
  );
  const btn = $("ta-skip-submit");
  if(btn) btn.onclick = async () => {
    const reason = ($("ta-skip-reason")?.value || "").trim();
    if(!reason){ toast("必须填写跳过原因", "err"); $("ta-skip-reason")?.focus(); return; }
    await withBtnLoading(btn, async () => {
      const r = await api(`/api/v1/tracks/${encodeURIComponent(trackId)}/test-analysis/action`, {
        method: "POST",
        body: JSON.stringify({ action: "skip", expected_version: expectedVersion, reason })
      });
      if(!r.ok){ toast("跳过失败：" + r.message, "err"); return; }
      closeModal("sys-modal");
      if(state.selectedTrackId===trackId){
        state.detailTab = "overview";
        syncHash();
      }
      toast("已跳过本轮测试分析，等待终端发起代码确认", "ok");
      await refreshAll(false);
    });
  };
}
async function submitGateDecision(choice, btn){
  const found = findTrack(state.selectedTrackId);
  if(!found || !found.track.pending_gate) return;
  let pg = found.track.pending_gate;
  if(!pg.choices?.includes(choice) || choice.disabled_reason || btn.disabled) return;
  const decision = choice.decision;
  if(decision==="cancel")return submitCancelStory();
  const notes = ($("cf-notes")?.value || "").trim();
  if((decision === "reject" || decision === "tweak") && !notes){
    toast("请填写修改意见", "err");
    $("cf-notes")?.focus();
    return;
  }
  await withBtnLoading(btn, async () => {
    const options = {choice_index:choice.index};
    const quality = $("quality-live");
    if(pg.gate_type==="confirm_code" && quality){
      if(!quality.dataset.sha){ toast("请等待质量报告加载完成或重试","err"); return; }
      const rows=qRead(quality);
      if(rows.some(i=>i.action==="revise")&&(decision!=="reject"||rows.some(i=>i.action!=="revise"))){
        toast("请单独提交修订，并选择退回复测","err"); return;
      }
      if(decision!=="reject" && rows.some(i=>i.action==="fix")){
        toast("有需要整改的项目，请选择退回开发","err"); return;
      }
      if(rows.some(i=>!i.reason&&!notes)){ toast("请填写处理依据或统一确认意见","err"); return; }
      options.quality=rows;
      options.quality_sha=quality.dataset.sha;
    }
    if(pg.gate_type === "confirm_design_scope" && decision === "approve"){
      const chkBox = $("cf-repos-checks");
      const repos = chkBox
        ? [...chkBox.querySelectorAll("input[data-repo-chk]:checked")].map(el => el.dataset.repoChk).filter(Boolean)
        : ($("cf-repos")?.value || "").split(",").map(s => s.trim()).filter(Boolean);
      if(!repos.length){ toast("请至少选择或填写 1 个拟修改仓库名", "err"); return; }
      if(repos.some(name => /[，,、；;：:]|基准分支/.test(name))){
        toast("请只填写仓库目录名，多个仓库用英文逗号分隔。基准分支写入补充意见。","err");
        $("cf-repos")?.focus();
        return;
      }
      const frozen = Array.isArray((pg.payload||{}).change_repos) ? pg.payload.change_repos : [];
      const norm = arr => [...new Set(arr.map(x => String(x).trim()).filter(Boolean))].sort().join("|");
      if(norm(repos) !== norm(frozen)){
        const up = await api(`/api/v1/gates/${pg.gate_id}/update-scope`, {
          method: "POST",
          body: JSON.stringify({ change_repos: repos })
        });
        if(!up.ok){ toast("更新仓库快照失败：" + up.message, "err"); return; }
        pg = { ...pg, gate_id: up.data.gate_id, payload: up.data.payload, payload_sha256: up.data.payload_sha256 };
      }
      if(notes) options.scope_notes = notes;
    }
    if(pg.gate_type === "confirm_design_scope" && decision === "reject" && $("cf-unlock-req")?.checked){
      options.unlock_shared_req = true;
    }
    const r = await api(`/api/v1/gates/${pg.gate_id}/confirm`, {
      method: "POST",
      body: JSON.stringify({ decision, payload_sha256: pg.payload_sha256, comment: notes || null, channel: "web", options })
    });
    if(!r.ok){
      if(r.code === "GATE_ALREADY_DECIDED" || r.code === "GATE_EXPIRED"){
        toast(r.message || "该确认已被他人处理，已为你刷新最新状态", "err");
        await refreshAll(false);
        return;
      }
      toast("操作失败：" + r.message, "err"); return;
    }
    qDrafts.delete(pg.gate_id);
    detailDrafts.delete(found.track.pending_gate.gate_id);
    if(Array.isArray(r.data.warnings) && r.data.warnings.length){
      state.lastWarningsByTrack[found.track.track_id] = r.data.warnings.map(String);
      toast(r.data.warnings.join("；"), "err");
    } else {
      delete state.lastWarningsByTrack[found.track.track_id];
    }
    if(decision === "defer"){
      toast("已暂缓提交，交付进度已保留", "ok");
    } else if(r.data.auto_wake_active){
      const wt = r.data.auto_wake_session_title ? `「${r.data.auto_wake_session_title}」` : "";
      toast(`已保存处理结果，正在唤醒 OpenCode 会话${wt}…`, "ok");
      setTimeout(() => { if(state.view==="detail" && state.detailTab==="overview" && state.selectedTrackId===found.track.track_id) refreshAll(false); }, 3500);
      setTimeout(() => { if(state.view==="detail" && state.detailTab==="overview" && state.selectedTrackId===found.track.track_id) refreshAll(false); }, 16500);
    } else if(!(Array.isArray(r.data.warnings) && r.data.warnings.length)) {
      toast(pg.gate_type==="git_authorize" && decision==="approve" ? "已授权，等待提交结果" : `已进入${STAGE_TEXT[r.data.next_stage] || r.data.next_stage}`, "ok");
    }
    state.detailTab = "overview";
    syncHash();
    await refreshAll(false);
  });
}
async function reopenCommitGate(btn=null){
  const found = findTrack(state.selectedTrackId); if(!found) return;
  await withBtnLoading(btn, async () => {
    const r = await api(`/api/v1/tracks/${found.track.track_id}/reopen-commit-gate`, { method: "POST" });
    if(!r.ok){ toast("重新申请提交授权失败：" + r.message, "err"); return; }
    toast("已重新开启提交授权确认", "ok");
    state.detailTab = "confirm";
    syncHash();
    await refreshAll(false);
  });
}
async function submitResetBreaker(btn=null){
  const found = findTrack(state.selectedTrackId); if(!found) return;
  const t = found.track;
  await withBtnLoading(btn, async () => {
    const r = await api(`/api/v1/tracks/${t.track_id}/user-events`, {
      method: "POST",
      body: JSON.stringify({ expected_version: t.version, action: "reset_circuit_breaker", payload: { reason: "网页端人工确认解除暂停" } })
    });
    if(!r.ok){ toast("解除失败：" + r.message, "err"); return; }
    toast("已解除暂停", "ok");
    state.detailTab = "overview";
    syncHash();
    await refreshAll(false);
  });
}
async function submitCancelStory(){
  const found = findTrack(state.selectedTrackId); if(!found) return;
  const { story, track } = found;
  openConfirmModal({
    title: `作废整个需求 ${story.story_key}？`,
    desc: "该需求下所有任务（包括前端和后端）都会作废，待确认事项将失效。历史记录会保留。",
    warn: "作废后无法直接恢复，也不会撤销已提交的代码。",
    okText: "确认作废",
    danger: true,
    onConfirm: async () => {
      const r = await api(`/api/v1/tracks/${track.track_id}/user-events`, {
        method: "POST",
        body: JSON.stringify({ expected_version: track.version, action: "cancel_story", payload: { reason: "网页端人工取消" } })
      });
      if(!r.ok){ toast("作废失败：" + r.message, "err"); return; }
      closeModal("sys-modal");
      toast(`需求 ${story.story_key} 已作废`, "ok");
      await refreshAll(false);
      switchView(state.prevView || "my");
    }
  });
}

/* ===== ANALYTICS (EFFICIENCY & MONITOR) ===== */
function setToolSort(s){ state.toolSort = s; document.querySelectorAll("[data-sort]").forEach(p => p.classList.toggle("active", p.dataset.sort===s)); renderMonitor(); }
function clearErrFilter(){ state.errFilter = null; renderMonitor(); }
function toggleErrFilter(code){ state.errFilter = state.errFilter===code ? null : code; renderMonitor(); }
function setWindow(h){ state.sinceHours = h; state.effTrendIdx = -1; document.querySelectorAll("[data-since]").forEach(p => p.classList.toggle("active", p.dataset.since===h)); loadMetricsOnly(); }
function setEffOrgSort(key){
  if(state.effOrgSortKey === key) state.effOrgSortAsc = !state.effOrgSortAsc;
  else { state.effOrgSortKey = key; state.effOrgSortAsc = false; }
  renderEfficiency();
}
function metricsQS(){
  const qs = [];
  if(state.sinceHours) qs.push("since_hours=" + encodeURIComponent(state.sinceHours));
  if(state.metricsOrgId) qs.push("org_id=" + encodeURIComponent(state.metricsOrgId));
  if($("excl-cancel")?.checked) qs.push("exclude_cancelled=true");
  return qs.length ? ("?" + qs.join("&")) : "";
}
let metricsRequest = 0;
async function loadMetricsOnly(){
  const id = ++metricsRequest;
  const qs = metricsQS();
  state.errFilter = null;
  state.effTrendIdx = -1;
  const r = await api("/api/v1/metrics/overview" + qs);
  if(id !== metricsRequest || qs !== metricsQS()) return;
  if(!r.ok){
    showRefreshWarning("统计数据未更新，页面可能仍显示上一次筛选的结果");
    return;
  }
  state.metrics = r.data;
  updateNavBadges();
  if(state.view === "efficiency") renderEfficiency();
  if(state.view === "monitor") renderMonitor();
}
function renderEffTrendSvg(trend){
  if(!trend || !trend.length) return `<div class="empty">所选周期暂无每日趋势数据</div>`;
  const isTok = state.effTrendMetric === "tokens";
  const vals = trend.map(x => isTok ? Number(((x.tokens||0) / 10000).toFixed(1)) : Number(x.tracks || 0));
  const maxV = Math.max(...vals, 1) * 1.18;
  const avgV = vals.reduce((s,v) => s + v, 0) / vals.length;
  const W = 660, H = 180, padL = 42, padR = 22, padT = 20, padB = 26;
  const xAt = i => trend.length === 1 ? (W / 2) : (padL + (i / (trend.length - 1)) * (W - padL - padR));
  const yAt = v => padT + (1 - v / maxV) * (H - padT - padB);
  const pts = trend.map((_, i) => `${xAt(i).toFixed(1)},${yAt(vals[i]).toFixed(1)}`).join(" ");
  const avgY = yAt(avgV).toFixed(1);
  const selIdx = (state.effTrendIdx >= 0 && state.effTrendIdx < trend.length) ? state.effTrendIdx : (trend.length - 1);
  const sel = trend[selIdx];
  return `
    <svg class="chart-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="每日研发效能趋势图">
      ${[0, 0.5, 1].map(r => {
        const y = padT + r * (H - padT - padB);
        const v = (maxV * (1 - r)).toFixed(isTok ? 1 : 0);
        return `<line x1="${padL}" y1="${y}" x2="${W-padR}" y2="${y}" stroke="var(--bd-soft)" stroke-width="1"/>
                <text x="${padL-6}" y="${y+4}" text-anchor="end" fill="var(--sub)" font-size="11">${v}</text>`;
      }).join("")}
      <line x1="${padL}" y1="${avgY}" x2="${W-padR}" y2="${avgY}" stroke="var(--sub)" stroke-width="1.3" stroke-dasharray="5 4"/>
      <text x="${W-padR}" y="${Number(avgY)-5}" text-anchor="end" fill="var(--sub)" font-size="11">日均 ${isTok ? avgV.toFixed(1)+"万" : avgV.toFixed(1)+"条"}</text>
      <polyline fill="none" stroke="var(--c1)" stroke-width="2.4" stroke-linejoin="round" points="${pts}"/>
      ${trend.map((d, i) => {
        const cx = xAt(i), cy = yAt(vals[i]), act = i === selIdx;
        const showLbl = trend.length <= 8 || i % 2 === 0 || act;
        return `<g style="cursor:pointer" onclick="state.effTrendIdx=${i};renderEfficiency()">
          <circle cx="${cx}" cy="${cy}" r="${act?6:4}" fill="${act?'var(--card)':'var(--c1)'}" stroke="var(--c1)" stroke-width="${act?2.6:1.4}"/>
          ${(act || vals[i] > 0) && showLbl ? `<text x="${cx}" y="${cy-10}" text-anchor="middle" fill="${act?'var(--fg)':'var(--sub)'}" font-size="11" font-weight="${act?700:500}">${vals[i]}</text>` : ""}
          ${showLbl ? `<text x="${cx}" y="${H-6}" text-anchor="middle" fill="${act?'var(--fg)':'var(--sub)'}" font-size="11" font-weight="${act?700:400}">${esc(d.date)}</text>` : ""}
        </g>`;
      }).join("")}
    </svg>
    <div class="chart-tip tnum">
      <span>选中日期 <b>${esc(sel.iso_date || sel.date)}</b>：新建任务 <b>${sel.tracks||0} 条</b> · 完成 <b>${sel.completed||0} 条</b> · 消耗 <b>${fmtTok(sel.tokens||0)} tok</b></span>
      <button class="btn btn-sm" onclick="switchView('team')">打开团队看板 →</button>
    </div>`;
}
function renderEfficiency(){
  const d = state.metrics;
  $("btn-clr-morg")?.classList.toggle("hidden", !state.metricsOrgId);
  if(!d){
    $("eff-hero").innerHTML = `<div class="skel span-4" style="min-height:220px"></div><div class="skel span-8" style="min-height:220px"></div>`;
    return;
  }
  const avgPerTrack = d.total_tracks ? Math.round((d.total_tokens||0) / d.total_tracks) : 0;
  const activeOrg = state.orgs.find(o => o.org_id === state.metricsOrgId);
  const scopeTitle = activeOrg ? activeOrg.name : "全部可见组织";
  $("eff-hero").innerHTML = `
    <div class="feature-card span-4">
      <div>
        <div class="f-lbl">${esc(scopeTitle)} · 已交付任务</div>
        <div style="display:flex;align-items:baseline;gap:10px;margin-top:6px">
          <span class="f-val tnum">${d.completed_tracks}</span>
          <span class="f-sub">共 ${d.total_tracks} 项任务，涉及 ${d.total_stories} 条需求</span>
        </div>
      </div>
      <div class="f-div"></div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
        <div>
          <div class="f-lbl">无返工交付率</div>
          <div class="tnum" style="font-size:20px;font-weight:700;margin-top:2px">${d.first_pass_rate!==null ? fmtPct(d.first_pass_rate) : "-"}</div>
        </div>
        <div>
          <div class="f-lbl">缓存命中率</div>
          <div class="tnum" style="font-size:20px;font-weight:700;margin-top:2px">${fmtPct(d.cache_hit_rate)}</div>
        </div>
        <div>
          <div class="f-lbl">Token 总用量</div>
          <div class="tnum mono" style="font-size:15px;font-weight:600;margin-top:2px">${fmtTok(d.total_tokens)}</div>
          <div class="f-lbl" style="margin-top:1px">每项任务平均 ${fmtTok(avgPerTrack)}</div>
        </div>
        <div>
          <div class="f-lbl">已豁免</div>
          <div class="tnum" style="font-size:15px;font-weight:600;margin-top:2px">${d.exempted_findings} 处</div>
          <div class="f-lbl" style="margin-top:1px">在途 ${d.active_tracks} 条</div>
        </div>
      </div>
    </div>
    <div class="card span-8" style="display:flex;flex-direction:column;justify-content:space-between">
      <div class="sec-hdr" style="margin-bottom:8px">
        <div>
          <h2 class="sec-title">每日研发走势 · 最近 ${d.daily_trend?.length || 0} 个自然日</h2>
          <p class="sec-sub">虚线表示所示日期的平均值。</p>
        </div>
        <div class="seg" role="group" aria-label="趋势图指标切换">
          <button class="pill ${state.effTrendMetric==='tracks'?'active':''}" onclick="state.effTrendMetric='tracks';renderEfficiency()">新建任务</button>
          <button class="pill ${state.effTrendMetric==='tokens'?'active':''}" onclick="state.effTrendMetric='tokens';renderEfficiency()">Token（万）</button>
        </div>
      </div>
      <div>${renderEffTrendSvg(d.daily_trend || [])}</div>
    </div>`;

  const sortTh = (key, lbl) => {
    const cur = state.effOrgSortKey === key;
    const arrow = cur ? (state.effOrgSortAsc ? "↑" : "↓") : "↕";
    return `<th class="num sort-th" aria-sort="${cur?(state.effOrgSortAsc?'ascending':'descending'):'none'}"><button onclick="setEffOrgSort('${key}')">${lbl} <span style="opacity:${cur?1:.45}">${arrow}</span></button></th>`;
  };
  const orgsSum = [...(d.orgs_summary || [])].sort((a, b) => {
    const k = state.effOrgSortKey || "total_tracks";
    const va = a[k] == null ? -1 : Number(a[k]);
    const vb = b[k] == null ? -1 : Number(b[k]);
    return (va - vb) * (state.effOrgSortAsc ? 1 : -1);
  });
  $("eff-orgs-table").innerHTML = orgsSum.length ? `<table><thead><tr><th>组织名称</th><th class="num">人数</th>${sortTh("total_tracks","任务")}${sortTh("first_pass_rate","无返工交付率")}${sortTh("total_tokens","总 Token")}${sortTh("avg_ai_duration_ms","平均执行耗时")}<th class="num">筛选</th></tr></thead><tbody>
    ${orgsSum.map(o => {
      const act = state.metricsOrgId === o.org_id;
      return `<tr class="drill-row ${act?'active-row':''}" tabindex="0" onclick="state.metricsOrgId=(state.metricsOrgId==='${esc(o.org_id)}'?'':'${esc(o.org_id)}');syncMetricsOrgSelect();syncHash();loadMetricsOnly()" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();state.metricsOrgId=(state.metricsOrgId==='${esc(o.org_id)}'?'':'${esc(o.org_id)}');syncMetricsOrgSelect();syncHash();loadMetricsOnly();}">
        <td><div style="font-weight:600">${esc(o.org_name)}</div><div style="color:var(--sub);font-size:12px">${esc(o.org_path)}</div></td>
        <td class="num tnum">${o.active_members}</td>
        <td class="num tnum"><b>${o.total_tracks}</b> <span style="color:var(--sub)">(${o.completed_tracks}完)</span></td>
        <td class="num tnum">${o.first_pass_rate!==null ? fmtPct(o.first_pass_rate) : "-"}</td>
        <td class="num mono tnum">${fmtTok(o.total_tokens)}</td>
        <td class="num tnum">${o.avg_ai_duration_ms ? fmtDur(o.avg_ai_duration_ms) : "-"}</td>
        <td class="num"><span class="drill-ind">${act ? "✓ 已筛选" : "筛选 →"}</span></td>
      </tr>`;
    }).join("")}
  </tbody></table>` : `<div class="empty">暂无组织效能数据</div>`;

  const models = d.models || [], maxTok = Math.max(...models.map(m => m.total_tokens), 1);
  $("chart-models").innerHTML = models.length ? models.map(m => `
    <div class="tok-row">
      <div class="bar-hdr"><span style="font-weight:600">${esc(m.model_name)}</span><span class="mono tnum" style="color:var(--sub)">${fmtTok(m.total_tokens)} · 命中 ${fmtPct(m.cache_hit_rate)} · ${m.runs}次</span></div>
      <div class="tok-bar" aria-label="${esc(m.model_name)} Token 构成">
        <div class="seg-in" style="width:${(m.input_tokens/maxTok)*100}%"></div>
        <div class="seg-out" style="width:${(m.output_tokens/maxTok)*100}%"></div>
        <div class="seg-cache" style="width:${(m.cached_tokens/maxTok)*100}%"></div>
      </div>
      <div class="tok-inline tnum">
        <span><span class="swatch seg-in"></span>输入 ${fmtTok(m.input_tokens)}</span>
        <span><span class="swatch seg-out"></span>输出 ${fmtTok(m.output_tokens)}</span>
        <span><span class="swatch seg-cache"></span>缓存 ${fmtTok(m.cached_tokens)}</span>
      </div>
    </div>`).join("")
    : `<div class="empty">暂无模型用量数据</div>`;

  const roles = d.roles || [];
  $("roles-table").innerHTML = roles.length ? `<table><thead><tr><th>角色</th><th class="num">次数</th><th class="num">总 Token</th><th class="num">平均 Token</th><th class="num">平均耗时</th><th class="num">请求人工确认</th></tr></thead><tbody>
    ${roles.map(r => `<tr><td style="font-weight:600">${esc(ROLE_LABELS[r.role]||r.role)}</td><td class="num tnum">${r.runs}</td><td class="num tnum">${fmtTok(r.total_tokens)}</td><td class="num tnum">${fmtTok(r.avg_tokens)}</td><td class="num tnum">${fmtDur(r.avg_duration_ms)}</td><td class="num"><span class="badge ${r.need_human_count?"b-warn":""} tnum">${r.need_human_count}</span></td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">暂无角色数据</div>`;

  const gates = d.gates || [];
  $("gates-table").innerHTML = gates.length ? `<table><thead><tr><th>确认节点</th><th class="num">通过</th><th class="num">退回</th><th class="num">微调</th><th class="num">平均等待</th></tr></thead><tbody>
    ${gates.map(g => `<tr><td>${esc(GATE_SHORT[g.gate_type]||g.gate_type)}</td><td class="num tnum">${g.approve}</td><td class="num tnum">${g.reject}</td><td class="num tnum">${g.tweak}</td><td class="num tnum">${g.avg_wait_s}s</td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">暂无确认节点统计</div>`;

  const rules = d.rules_summary || [];
  $("rules-table").innerHTML = rules.length ? `<table><thead><tr><th>规则编码</th><th class="num">未修</th><th class="num">已修</th><th class="num">豁免</th><th class="num">豁免率</th></tr></thead><tbody>
    ${rules.map(r => `<tr><td class="mono">${esc(r.rule_code)}</td><td class="num tnum">${r.open}</td><td class="num tnum">${r.fixed}</td><td class="num tnum">${r.exempted}</td><td class="num"><span class="badge ${r.exemption_rate>0.25?"b-warn":"b-ok"} tnum">${fmtPct(r.exemption_rate)}</span></td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">进入开发阶段运行静态扫描后自动汇总</div>`;
}
function renderMonitor(){
  const d = state.metrics;
  $("btn-clr-morg")?.classList.toggle("hidden", !state.metricsOrgId);
  if(!d) return;
  $("analytics-hint").textContent = d.tool_calls_limited ? "工具统计仅含所选范围内最近 5,000 次调用" : "";
  const stuck = d.stuck_runs || [], blocked = d.blocked_items || [];
  $("mon-kpis").innerHTML = [
    { lbl: "MCP 工具总调用", val: d.total_tool_calls||0, color: "var(--fg)" },
    { lbl: "工具异常 / 拦截", val: `${d.tool_error_count||0} (${fmtPct(d.tool_error_rate)})`, color: (d.tool_error_count||0) ? "var(--err)" : "var(--ok)" },
    { lbl: "当前暂停任务", val: blocked.length, color: blocked.length ? "var(--err)" : "var(--fg)" },
    { lbl: "运行 ≥ 10 分钟", val: stuck.length, color: stuck.length ? "var(--warn)" : "var(--fg)" }
  ].map(k => `<div class="stat-cell"><span class="stat-k">${k.lbl}</span><span class="stat-v tnum" style="color:${k.color}">${k.val}</span></div>`).join("");

  const alerts = [];
  blocked.forEach(b => alerts.push(`<div class="alert-card">
    <div style="min-width:0;flex:1">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:4px">
        <span class="badge b-err">任务已暂停</span>
        <code class="mono">${esc(b.track_key)}</code>
        <span style="font-size:12px;color:var(--sub)">${esc(STAGE_TEXT[b.current_stage] || b.current_stage)}</span>
      </div>
      <div style="font-size:12px;color:var(--fg-2)">${esc(b.blocked_reason||"请查看任务记录核实暂停原因")}</div>
    </div>
    <button class="btn btn-err btn-sm" data-act="open-detail" data-tid="${esc(b.track_id)}" data-tab="confirm">进入处理 →</button>
  </div>`));
  const receiptIds = new Set();
  for(const item of d.receipt_alerts || []){
    const notice = receiptNotice(item.receipt_status);
    if(!notice) continue;
    receiptIds.add(item.track_id);
    if(!notice.attention && !stuck.some(s=>s.track_id===item.track_id)) continue;
    alerts.push(`<div class="alert-card warn"><div style="min-width:0;flex:1">
      <span class="badge b-${notice.tone}">${esc(notice.label)}</span>
      <code class="mono">${esc(findTrack(item.track_id)?.story.story_key || item.execution_id)}</code>
      <div>${esc(notice.desc)}</div></div>
      <button class="btn btn-sm" data-act="open-detail" data-tid="${esc(item.track_id)}" data-tab="overview">查看详情 →</button>
    </div>`);
  }
  stuck.filter(s=>!receiptIds.has(s.track_id)).forEach(s => alerts.push(`<div class="alert-card warn">
    <div style="min-width:0;flex:1">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:4px">
        <span class="badge b-warn">● 等待结果</span>
        <code class="mono" title="${esc(s.execution_id)}">${esc(findTrack(s.track_id)?.story.story_key || s.execution_id)}</code>
        <span style="font-size:12px;color:var(--sub)">${esc(ROLE_LABELS[s.role]||s.role)} · 已等待 ${fmtDur(s.elapsed_s*1000)}</span>
      </div>
      <div style="font-size:12px;color:var(--fg-2)">请在终端核实任务是否仍在执行。</div>
    </div>
    <button class="btn btn-sm" data-act="open-detail" data-tid="${esc(s.track_id)}" data-tab="overview">查看详情 →</button>
  </div>`));
  $("mon-alerts").innerHTML = alerts.length ? alerts.join("") : `<div class="empty" style="color:var(--ok);border-color:var(--ok-bd);background:var(--ok-soft)">暂无需要跟进的任务。</div>`;

  const errs = d.error_codes || [];
  $("btn-clr-err").classList.toggle("hidden", !state.errFilter);
  $("chart-errors").innerHTML = errs.length ? `<div style="display:flex;flex-direction:column;gap:8px">${errs.map(e => {
    const act = state.errFilter === e.error_code;
    return `<button class="org-chip ${act?'active':''}" style="width:100%;justify-content:space-between;padding:9px 12px" data-act="toggle-err" data-code="${esc(e.error_code)}">
      <span style="display:flex;align-items:center;gap:8px;min-width:0"><span class="chk-mark" aria-hidden="true">${act?'✓':''}</span><code class="mono">${esc(e.error_code)}</code></span>
      <span class="mono tnum" style="font-weight:700">${e.count} 次</span>
    </button>`;
  }).join("")}</div>` : `<div class="empty">所选范围内暂无异常</div>`;

  const tools = [...(d.tools||[])].sort((a,b) => (b[state.toolSort]||0)-(a[state.toolSort]||0));
  $("tools-table").innerHTML = tools.length ? `<table><thead><tr><th>工具名</th><th class="num">调用</th><th class="num">异常</th><th style="min-width:90px">异常率</th><th class="num">P95</th></tr></thead><tbody>
    ${tools.map(t => `<tr><td><code>${esc(t.tool_name)}</code></td><td class="num tnum">${t.calls}</td><td class="num tnum" style="color:${t.errors?"var(--err)":"var(--ok)"};font-weight:600">${t.errors}</td>
      <td><div style="display:flex;align-items:center;gap:6px"><div class="thin-bar" style="flex:1;height:6px"><div style="height:100%;width:${t.error_rate*100}%;background:${t.error_rate>0.3?"var(--err)":"var(--warn)"}"></div></div><span class="tnum" style="width:36px;text-align:right">${Math.round(t.error_rate*100)}%</span></div></td>
      <td class="num mono tnum">${t.p95_ms}ms</td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">暂无工具调用数据</div>`;

  const rec = (d.recent_errors||[]).filter(e => !state.errFilter || e.error_code===state.errFilter);
  $("err-filter-lbl").textContent = state.errFilter ? `已筛选错误码：${state.errFilter}` : "显示最近记录中的全部错误码";
  $("recent-errors-table").innerHTML = rec.length ? `<table><thead><tr><th>时间</th><th>工具 / 角色</th><th>错误码</th><th>详情</th></tr></thead><tbody>
    ${rec.map(e => `<tr><td class="mono tnum" style="white-space:nowrap;color:var(--sub)">${fmtShortTs(e.created_at)}</td><td style="white-space:nowrap"><code>${esc(e.tool_name)}</code><div style="color:var(--sub);font-size:12px">${esc(ROLE_LABELS[e.role]||e.role)}</div></td><td><span class="badge b-err mono">${esc(e.error_code)}</span></td><td style="color:var(--sub)">${esc(e.message)}</td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">最近 20 条记录中没有匹配项</div>`;
}

function syncMetricsOrgSelect(){
  const sel = $("metrics-org-sel");
  if(!sel) return;
  sel.innerHTML = buildOrgOptionsHtml(state.metricsOrgId || "", "__EMPTY__");
}

/* ===== PERSONAL ACCOUNT & CLI CREDENTIALS MODAL ===== */
function openAccountModal(forced=false){
  const me = state.me || {};
  openSysModal(
    forced ? "首次登录请修改初始密码" : "账号安全与 CLI 访问凭据",
    `
      ${forced ? `<div class="callout warn" style="padding:10px 12px"><div class="callout-desc" style="margin:0">管理员要求你在首次登录后修改初始密码，修改完成后即可正常使用工作台。</div></div>` : ""}
      <div style="display:flex;flex-direction:column;gap:8px;padding:12px;border:1px solid var(--bd);border-radius:12px;background:var(--content)">
        <div style="font-size:12px;font-weight:700">修改网页登录密码</div>
        <div><label class="field-lbl" for="acc-old-pwd">当前密码</label><div class="pwd-wrap"><input id="acc-old-pwd" type="password" class="input" style="width:100%" placeholder="请输入当前密码" autocomplete="current-password"><button type="button" class="pwd-eye" onclick="togglePwdField('acc-old-pwd',this)">显示</button></div></div>
        <div><label class="field-lbl" for="acc-new-pwd">新密码（至少 6 位）</label><div class="pwd-wrap"><input id="acc-new-pwd" type="password" class="input" style="width:100%" placeholder="请输入新密码" autocomplete="new-password"><button type="button" class="pwd-eye" onclick="togglePwdField('acc-new-pwd',this)">显示</button></div></div>
        <div><label class="field-lbl" for="acc-new-pwd2">确认新密码</label><div class="pwd-wrap"><input id="acc-new-pwd2" type="password" class="input" style="width:100%" placeholder="请再次输入新密码" autocomplete="new-password"><button type="button" class="pwd-eye" onclick="togglePwdField('acc-new-pwd2',this)">显示</button></div></div>
        <div><button class="btn btn-pri" onclick="submitMyPassword(${forced?'true':'false'}, this)">更新登录密码</button></div>
      </div>
      ${!forced ? `
      <div style="display:flex;flex-direction:column;gap:8px;padding:12px;border:1px solid var(--bd);border-radius:12px;background:var(--content)">
        <div style="font-size:12px;font-weight:700">本机 Bridge / OpenCode CLI 访问 Key</div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
          <span class="mono" style="color:var(--sub)">当前前缀：<b style="color:var(--fg)">${esc(me.key_prefix||"-")}…</b></span>
          <button class="btn btn-sm" onclick="submitResetMyKey()">重新生成 CLI Key</button>
        </div>
        <div id="acc-new-key-box" class="hidden" style="padding:8px 10px;border-radius:8px;background:var(--ok-soft);color:var(--ok);display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
          <code id="acc-new-key-val" style="color:var(--fg);word-break:break-all"></code>
          <button class="btn btn-sm" onclick="copyText($('acc-new-key-val').textContent).then(()=>toast('已复制 CLI Key','ok'))">复制</button>
        </div>
        <div style="font-size:12px;color:var(--sub)">配置在本机 <code>~/.spechub/config.json</code> 的 <code>personal_key</code> 字段中，与网页登录密码互不影响。</div>
      </div>` : ""}
    `,
    forced ? "" : `<button class="btn" onclick="closeModal('sys-modal')">关闭</button>`,
    forced
  );
}
async function submitMyPassword(forced=false, btn=null){
  const old_password = $("acc-old-pwd")?.value || "";
  const p1 = $("acc-new-pwd")?.value || "";
  const p2 = $("acc-new-pwd2")?.value || "";
  if(p1.length < 6){ toast("新密码至少 6 位", "err"); $("acc-new-pwd")?.focus(); return; }
  if(p1 !== p2){ toast("两次输入的新密码不一致", "err"); $("acc-new-pwd2")?.focus(); return; }
  await withBtnLoading(btn, async () => {
    const r = await api("/api/v1/me/password", { method: "POST", body: JSON.stringify({ old_password, new_password: p1 }) });
    if(!r.ok){ toast("修改失败：" + r.message, "err"); return; }
    toast("登录密码已更新", "ok");
    state.modalLocked = false;
    closeModal("sys-modal");
    refreshAll(false);
  });
}
async function submitResetMyKey(){
  openConfirmModal({
    title: "重新生成个人 CLI 访问 Key？",
    desc: "旧 Key 将立即失效，需更新本机 ~/.spechub/config.json 中的 personal_key 字段；不会影响当前网页登录会话。",
    okText: "确认重新生成",
    danger: true,
    onConfirm: async () => {
      const r = await api("/api/v1/me/reset-key", { method: "POST" });
      if(!r.ok){ toast("重置失败：" + r.message, "err"); return; }
      refreshAll(false);
      showOneTimeCredsModal("新的 CLI 访问 Key 已生成", state.me?.username || "", null, r.data.issued_key);
    }
  });
}

/* ===== SYSTEM MANAGEMENT 1: ORGANIZATIONS TREE ===== */
async function loadOrgsPage(){
  const [oRes, uRes] = await Promise.all([api("/api/v1/admin/orgs"), api("/api/v1/admin/users")]);
  if(!oRes.ok){ $("view-orgs").innerHTML = `<div class="card"><div class="empty">${esc(oRes.message||"需要组织架构管理权限")}</div></div>`; return; }
  state.orgs = oRes.data || [];
  if(uRes.ok) state.users = uRes.data || [];
  if(!state.selectedOrgId || !state.orgs.some(o => o.org_id === state.selectedOrgId)){
    state.selectedOrgId = state.orgs[0] ? state.orgs[0].org_id : null;
  }
  renderOrgsPage();
  return oRes.ok && (!hasPerm("admin:users") || uRes.ok);
}
function renderOrgsPage(){
  const flat = flattenOrgTree(state.orgs);
  const sel = state.orgs.find(o => o.org_id === state.selectedOrgId) || state.orgs[0];
  if(!sel){
    $("view-orgs").innerHTML = `<div class="card"><div class="sec-hdr"><div><h2 class="sec-title">组织架构</h2></div><button class="btn btn-pri" onclick="openOrgModal(null)">+ 新建组织</button></div><div class="empty">暂无组织数据</div></div>`;
    return;
  }
  state.selectedOrgId = sel.org_id;
  const subIds = state.orgIncludeChildren ? orgDescendantSet(state.orgs, sel.org_id) : new Set([sel.org_id]);
  const orgMembers = state.users.filter(u => u.org_id && subIds.has(u.org_id));
  const parentOrg = sel.parent_id ? state.orgs.find(o => o.org_id === sel.parent_id) : null;
  const childCount = state.orgs.filter(o => o.parent_id === sel.org_id).length;

  $("view-orgs").innerHTML = `
    <div class="two-col" style="align-items:start">
      <div class="card span-4" style="padding:14px">
        <div class="sec-hdr" style="margin-bottom:10px">
          <div><h2 class="sec-title">组织列表</h2><p class="sec-sub">人数包含下级组织成员。</p></div>
          <button class="btn btn-sm btn-pri" onclick="openOrgModal(null)">+ 新建</button>
        </div>
        <div style="display:flex;flex-direction:column;gap:4px">
          ${flat.map(o => {
            const act = o.org_id === sel.org_id;
            return `<button type="button" class="art-item ${act?'active':''}" style="flex-direction:row;align-items:center;justify-content:space-between;padding:8px 10px;margin-left:${o.depth*14}px" onclick="state.selectedOrgId='${esc(o.org_id)}';renderOrgsPage()">
              <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-weight:${act?700:500}">${o.depth?'└ ':''}${esc(o.name)}</span>
              <span class="badge tnum">${o.total_member_count||0}</span>
            </button>`;
          }).join("")}
        </div>
      </div>
      <div class="span-8" style="display:flex;flex-direction:column;gap:14px">
        <div class="card">
          <div class="sec-hdr">
            <div>
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <h2 class="sec-title" style="font-size:16px">${esc(sel.name)}</h2>
                <span class="badge mono">${esc(sel.org_code)}</span>
                <span class="badge ${sel.status==='active'?'b-ok':'b-err'}">${sel.status==='active'?'正常':'已停用'}</span>
              </div>
              <p class="sec-sub">层级路径：${esc(sel.path || sel.name)}</p>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap">
              <button class="btn btn-sm" onclick="openOrgModal(null, '${esc(sel.org_id)}')">+ 添加子组织</button>
              <button class="btn btn-sm" onclick="openOrgModal('${esc(sel.org_id)}')">编辑</button>
              <button class="btn btn-sm btn-err" onclick="deleteOrg('${esc(sel.org_id)}','${esc(sel.name)}')">删除</button>
            </div>
          </div>
          <div class="kpi-4">
            <div class="kpi"><div class="kpi-lbl">上级组织</div><div class="kpi-val" style="font-size:14px">${esc(parentOrg ? parentOrg.name : "顶层组织")}</div></div>
            <div class="kpi"><div class="kpi-lbl">组织负责人</div><div class="kpi-val" style="font-size:14px">${esc(sel.leader_name || "未指定")}</div></div>
            <div class="kpi"><div class="kpi-lbl">直属子组织</div><div class="kpi-val tnum" style="font-size:18px">${childCount}</div></div>
            <div class="kpi"><div class="kpi-lbl">汇总成员</div><div class="kpi-val tnum" style="font-size:18px">${sel.total_member_count||0} 人</div></div>
          </div>
        </div>
        <div class="card">
          <div class="sec-hdr">
            <div><h2 class="sec-title">组织成员（${orgMembers.length} 人）</h2></div>
            <label class="chk"><input type="checkbox" ${state.orgIncludeChildren?'checked':''} onchange="state.orgIncludeChildren=this.checked;renderOrgsPage()"> 包含下级组织成员</label>
          </div>
          <div class="table-wrap">${orgMembers.length ? `<table><thead><tr><th>成员 / 账号</th><th>所属组织</th><th>关联角色</th><th>状态</th></tr></thead><tbody>
            ${orgMembers.map(u => `<tr>
              <td><b>${esc(u.display_name)}</b> <span class="mono" style="color:var(--sub)">${esc(u.username)}</span></td>
              <td style="color:var(--sub)">${esc(u.org_name)}</td>
              <td><span class="badge">${esc(u.role_name)}</span></td>
              <td><span class="badge ${u.status==='active'?'b-ok':'b-err'}">${u.status==='active'?'正常':'已停用'}</span></td>
            </tr>`).join("")}
          </tbody></table>` : `<div class="empty">当前组织暂无成员</div>`}</div>
        </div>
      </div>
    </div>`;
}
function openOrgModal(orgId, defaultParentId=null){
  const o = orgId ? state.orgs.find(x => x.org_id === orgId) : null;
  const pid = o ? (o.parent_id || "") : (defaultParentId || "");
  const leaderId = o ? (o.leader_user_id || "") : "";
  openSysModal(
    o ? `编辑组织 · ${o.name}` : "新建组织",
    `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div><label class="field-lbl">组织编码 *</label><input id="mo-code" class="input mono" style="width:100%" value="${esc(o?.org_code||"")}" ${o?"disabled":""} placeholder="如 sh-born"></div>
        <div><label class="field-lbl">组织名称 *</label><input id="mo-name" class="input" style="width:100%" value="${esc(o?.name||"")}" placeholder="如 上海一件事组"></div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div><label class="field-lbl">上级组织</label><select id="mo-parent" class="input" style="width:100%">
          <option value="">无（作为顶层组织）</option>
          ${buildOrgOptionsHtml(pid, "", o ? o.org_id : null)}
        </select></div>
        <div><label class="field-lbl">组织负责人</label><select id="mo-leader" class="input" style="width:100%">
          <option value="">未指定</option>
          ${state.users.map(u => `<option value="${esc(u.user_id)}" ${leaderId===u.user_id?'selected':''}>${esc(u.display_name)} (${esc(u.username)})</option>`).join("")}
        </select></div>
      </div>
      ${o ? `<div><label class="field-lbl">状态</label><select id="mo-status" class="input" style="width:100%">
        <option value="active" ${o.status==='active'?'selected':''}>正常</option>
        <option value="disabled" ${o.status==='disabled'?'selected':''}>停用</option>
      </select></div>` : ""}
    `,
    `<button class="btn" onclick="closeModal('sys-modal')">取消</button><button class="btn btn-pri" onclick="submitOrgModal('${esc(orgId||"")}')">保存</button>`
  );
}
async function submitOrgModal(orgId){
  const name = $("mo-name")?.value.trim() || "";
  const code = $("mo-code")?.value.trim() || "";
  const parent_id = $("mo-parent")?.value || null;
  const leader_user_id = $("mo-leader")?.value || null;
  if(!name || (!orgId && !code)){ toast("请填写组织编码和名称", "err"); return; }
  let r;
  if(orgId){
    const body = { name, status: $("mo-status")?.value || "active" };
    if(parent_id) body.parent_id = parent_id; else body.clear_parent = true;
    if(leader_user_id) body.leader_user_id = leader_user_id; else body.clear_leader = true;
    r = await api(`/api/v1/admin/orgs/${orgId}`, { method: "PATCH", body: JSON.stringify(body) });
  } else {
    r = await api("/api/v1/admin/orgs", { method: "POST", body: JSON.stringify({ org_code: code, name, parent_id, leader_user_id }) });
  }
  if(!r.ok){ toast("保存失败：" + r.message, "err"); return; }
  if(!orgId && r.data && r.data.org_id) state.selectedOrgId = r.data.org_id;
  closeModal("sys-modal");
  toast("组织配置已保存", "ok");
  await loadOrgsPage();
  syncMetricsOrgSelect();
}
async function deleteOrg(orgId, name){
  openConfirmModal({
    title: `删除组织「${name}」？`,
    desc: "仅允许删除无子组织、无成员、无历史需求的空组织。",
    okText: "确认删除",
    danger: true,
    onConfirm: async () => {
      const r = await api(`/api/v1/admin/orgs/${orgId}`, { method: "DELETE" });
      if(!r.ok){ toast("删除失败：" + r.message, "err"); return; }
      closeModal("sys-modal");
      toast("组织已删除", "ok");
      state.selectedOrgId = null;
      await loadOrgsPage();
      syncMetricsOrgSelect();
    }
  });
}

/* ===== SYSTEM MANAGEMENT 2: ROLES & PERMISSIONS (RBAC) ===== */
async function loadRolesPage(){
  const [rRes, pRes] = await Promise.all([api("/api/v1/admin/roles"), api("/api/v1/admin/permissions")]);
  if(!rRes.ok){ $("view-roles").innerHTML = `<div class="card"><div class="empty">${esc(rRes.message||"需要角色权限管理权限")}</div></div>`; return; }
  state.roles = rRes.data || [];
  if(pRes.ok) state.permissionsCatalog = pRes.data || [];
  if(!state.selectedRoleId || !state.roles.some(r => r.role_id === state.selectedRoleId)){
    state.selectedRoleId = state.roles[0] ? state.roles[0].role_id : null;
  }
  syncRoleDraftFromSelected();
  renderRolesPage();
  return rRes.ok && pRes.ok;
}
function syncRoleDraftFromSelected(){
  const sel = state.roles.find(r => r.role_id === state.selectedRoleId) || state.roles[0];
  if(!sel) return;
  state.selectedRoleId = sel.role_id;
  state.roleDraftPerms = new Set(sel.permissions || []);
  state.roleDraftScope = sel.data_scope || "org_and_children";
}
function renderRolesPage(){
  const sel = state.roles.find(r => r.role_id === state.selectedRoleId) || state.roles[0];
  if(!sel){ $("view-roles").innerHTML = `<div class="card"><div class="empty">暂无角色数据</div></div>`; return; }
  const groups = {};
  state.permissionsCatalog.forEach(p => { (groups[p.group] = groups[p.group] || []).push(p); });
  const isSuper = sel.role_code === "admin";

  $("view-roles").innerHTML = `
    <div class="two-col" style="align-items:start">
      <div class="card span-4" style="padding:14px">
        <div class="sec-hdr" style="margin-bottom:10px">
          <div><h2 class="sec-title">角色列表</h2><p class="sec-sub">内置角色和自定义角色</p></div>
          <button class="btn btn-sm btn-pri" onclick="openNewRoleModal()">+ 新建角色</button>
        </div>
        <div style="display:flex;flex-direction:column;gap:6px">
          ${state.roles.map(r => {
            const act = r.role_id === sel.role_id;
            return `<button type="button" class="art-item ${act?'active':''}" onclick="state.selectedRoleId='${esc(r.role_id)}';syncRoleDraftFromSelected();renderRolesPage()">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
                <span style="font-weight:700">${esc(r.name)}</span>
                <span class="badge tnum">${r.member_count||0} 人</span>
              </div>
              <div style="display:flex;align-items:center;gap:6px;font-size:12px;color:var(--sub)">
                <span class="mono">${esc(r.role_code)}</span>
                ${r.is_system ? `<span class="badge badge-sq">内置</span>` : ""}
                <span>· ${esc(DATA_SCOPE_LABELS[r.data_scope]||r.data_scope)}</span>
              </div>
            </button>`;
          }).join("")}
        </div>
      </div>
      <div class="card span-8" style="display:flex;flex-direction:column;gap:16px">
        <div class="sec-hdr" style="padding-bottom:12px;border-bottom:1px solid var(--bd-soft)">
          <div style="flex:1;min-width:0">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
              <h2 class="sec-title" style="font-size:16px">${esc(sel.name)}</h2>
              <span class="badge mono">${esc(sel.role_code)}</span>
              <span class="badge">关联 ${sel.member_count||0} 名成员</span>
            </div>
            <p class="sec-sub">${esc(sel.description || "成员通过角色获得权限。能否确认任务还取决于任务归属和管理权限。")}</p>
          </div>
          <div style="display:flex;gap:8px">
            ${!sel.is_system ? `<button class="btn btn-sm btn-err" onclick="deleteRole('${esc(sel.role_id)}','${esc(sel.name)}')">删除角色</button>` : ""}
            <button class="btn btn-pri" onclick="saveRoleConfig()">保存权限配置</button>
          </div>
        </div>
        <div style="display:grid;grid-template-columns:1fr 2fr;gap:10px">
          <div><label class="field-lbl">角色名称</label><input id="role-edit-name" class="input" style="width:100%" value="${esc(sel.name)}"></div>
          <div><label class="field-lbl">角色说明</label><input id="role-edit-desc" class="input" style="width:100%" value="${esc(sel.description||"")}"></div>
        </div>
        <div>
          <div style="font-size:12px;font-weight:700;margin-bottom:8px">数据可见范围</div>
          <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px">
            ${[["all","全部组织","可查看全团队所有组织的数据"],["org_and_children","本组织及下级","本人负责的任务和本组织及下级组织的任务"],["self","仅本人","仅本人负责的任务"]].map(([val,lbl,desc]) => `
              <label style="padding:10px 12px;border-radius:10px;border:1px solid ${state.roleDraftScope===val?'var(--pri)':'var(--bd)'};background:${state.roleDraftScope===val?'var(--pri-soft)':'var(--content)'};cursor:pointer;display:flex;gap:8px;align-items:flex-start">
                <input type="radio" name="role-dscope" value="${val}" ${state.roleDraftScope===val?'checked':''} ${isSuper && val!=='all'?'disabled':''} onchange="state.roleDraftScope='${val}';renderRolesPage()" style="margin-top:2px">
                <div><div style="font-weight:600;font-size:12px">${lbl}</div><div style="font-size:12px;color:var(--sub);margin-top:2px">${desc}</div></div>
              </label>
            `).join("")}
          </div>
        </div>
        ${Object.entries(groups).map(([grpName, items]) => `
          <div>
            <div style="font-size:12px;font-weight:700;margin-bottom:8px">${esc(grpName)}</div>
            <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px">
              ${items.map(it => {
                const chk = state.roleDraftPerms && state.roleDraftPerms.has(it.code);
                const locked = isSuper && (it.code === "admin:roles" || it.code === "admin:users");
                return `<label style="padding:10px 12px;border-radius:10px;border:1px solid ${chk?'var(--pri)':'var(--bd)'};background:${chk?'var(--pri-soft)':'var(--content)'};cursor:pointer;display:flex;gap:8px;align-items:flex-start">
                  <input type="checkbox" ${chk?'checked':''} ${locked?'disabled':''} onchange="toggleRoleDraftPerm('${esc(it.code)}', this.checked)" style="margin-top:2px">
                  <div><div style="font-weight:600;font-size:12px">${esc(it.label)}</div><div style="font-size:12px;color:var(--sub);margin-top:2px">${esc(it.description)}</div></div>
                </label>`;
              }).join("")}
            </div>
          </div>
        `).join("")}
      </div>
    </div>`;
}
function toggleRoleDraftPerm(code, checked){
  if(!state.roleDraftPerms) state.roleDraftPerms = new Set();
  if(checked) state.roleDraftPerms.add(code); else state.roleDraftPerms.delete(code);
  renderRolesPage();
}
async function saveRoleConfig(){
  const sel = state.roles.find(r => r.role_id === state.selectedRoleId);
  if(!sel) return;
  const name = $("role-edit-name")?.value.trim() || sel.name;
  const description = $("role-edit-desc")?.value.trim() || "";
  const r = await api(`/api/v1/admin/roles/${sel.role_id}`, {
    method: "PATCH",
    body: JSON.stringify({ name, description, data_scope: state.roleDraftScope, permissions: [...(state.roleDraftPerms||[])] })
  });
  if(!r.ok){ toast("保存失败：" + r.message, "err"); return; }
  toast(`角色「${name}」权限已更新并立即生效`, "ok");
  await loadRolesPage();
  refreshAll(false);
}
function openNewRoleModal(){
  openSysModal(
    "新建自定义角色",
    `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div><label class="field-lbl">角色编码 *</label><input id="nr-code" class="input mono" style="width:100%" placeholder="如 qa_viewer"></div>
        <div><label class="field-lbl">角色名称 *</label><input id="nr-name" class="input" style="width:100%" placeholder="如 质量审计"></div>
      </div>
      <div><label class="field-lbl">角色说明</label><input id="nr-desc" class="input" style="width:100%" placeholder="简述职责定位"></div>
      <div><label class="field-lbl">默认数据可见范围</label><select id="nr-scope" class="input" style="width:100%">
        <option value="org_and_children">本组织及下级</option>
        <option value="all">全部组织</option>
        <option value="self">仅本人</option>
      </select></div>
    `,
    `<button class="btn" onclick="closeModal('sys-modal')">取消</button><button class="btn btn-pri" onclick="submitNewRole()">创建并配置权限</button>`
  );
}
async function submitNewRole(){
  const role_code = $("nr-code")?.value.trim() || "";
  const name = $("nr-name")?.value.trim() || "";
  const description = $("nr-desc")?.value.trim() || "";
  const data_scope = $("nr-scope")?.value || "org_and_children";
  if(!role_code || !name){ toast("请填写角色编码和名称", "err"); return; }
  const r = await api("/api/v1/admin/roles", { method: "POST", body: JSON.stringify({ role_code, name, description, data_scope, permissions: ["workflow:participate"] }) });
  if(!r.ok){ toast("创建失败：" + r.message, "err"); return; }
  state.selectedRoleId = r.data.role_id;
  closeModal("sys-modal");
  toast("已新建角色，请在右侧微调权限后保存", "ok");
  await loadRolesPage();
}
async function deleteRole(roleId, name){
  openConfirmModal({
    title: `删除自定义角色「${name}」？`,
    desc: "仅允许删除未关联任何成员的自定义角色。",
    okText: "确认删除",
    danger: true,
    onConfirm: async () => {
      const r = await api(`/api/v1/admin/roles/${roleId}`, { method: "DELETE" });
      if(!r.ok){ toast("删除失败：" + r.message, "err"); return; }
      closeModal("sys-modal");
      toast("角色已删除", "ok");
      state.selectedRoleId = null;
      await loadRolesPage();
    }
  });
}

/* ===== SYSTEM MANAGEMENT 3: MEMBERS MANAGEMENT (REFACTORED) ===== */
async function loadMembers(){
  const [uRes, oRes, rRes] = await Promise.all([
    api("/api/v1/admin/users"),
    api("/api/v1/orgs"),
    api("/api/v1/admin/roles")
  ]);
  if(!uRes.ok){ $("view-members").innerHTML = `<div class="card"><div class="empty">${esc(uRes.message||"需要成员管理权限")}</div></div>`; return; }
  state.users = uRes.data || [];
  if(oRes.ok) state.orgs = oRes.data || [];
  if(rRes.ok) state.roles = rRes.data || [];
  renderMembersPage();
  return uRes.ok && oRes.ok && rRes.ok;
}
function renderMembersPage(){
  const kw = state.memberSearch.trim().toLowerCase();
  const orgSet = (state.memberOrgFilter && state.memberOrgFilter !== "all") ? orgDescendantSet(state.orgs, state.memberOrgFilter) : null;
  const filtered = state.users.filter(u => {
    if(kw && !u.username.toLowerCase().includes(kw) && !u.display_name.toLowerCase().includes(kw)) return false;
    if(orgSet && (!u.org_id || !orgSet.has(u.org_id))) return false;
    if(state.memberRoleFilter !== "all" && u.role_id !== state.memberRoleFilter) return false;
    if(state.memberStatusFilter !== "all" && u.status !== state.memberStatusFilter) return false;
    return true;
  });

  $("view-members").innerHTML = `
    <div class="toolbar">
      <div class="tb-left">
        <input id="mem-search" class="input" style="min-width:170px;max-width:240px;flex:1" value="${esc(state.memberSearch)}" placeholder="搜索姓名或登录账号…" oninput="if(!event.isComposing){state.memberSearch=this.value;renderMembersKeepFocus()}" oncompositionend="state.memberSearch=this.value;renderMembersKeepFocus()">
        <span class="sel-wrap"><select onchange="state.memberOrgFilter=this.value;renderMembersPage()">${buildOrgOptionsHtml(state.memberOrgFilter, "全部组织")}</select></span>
        <span class="sel-wrap"><select onchange="state.memberRoleFilter=this.value;renderMembersPage()">
          <option value="all" ${state.memberRoleFilter==="all"?"selected":""}>全部角色</option>
          ${state.roles.map(r => `<option value="${esc(r.role_id)}" ${state.memberRoleFilter===r.role_id?"selected":""}>${esc(r.name)}</option>`).join("")}
        </select></span>
        <span class="sel-wrap"><select onchange="state.memberStatusFilter=this.value;renderMembersPage()">
          <option value="all" ${state.memberStatusFilter==="all"?"selected":""}>全部状态</option>
          <option value="active" ${state.memberStatusFilter==="active"?"selected":""}>仅正常</option>
          <option value="disabled" ${state.memberStatusFilter==="disabled"?"selected":""}>仅停用</option>
        </select></span>
      </div>
      <div style="display:flex;align-items:center;gap:10px">
        <span class="tnum" style="font-size:12px;color:var(--sub)">共 ${filtered.length} / ${state.users.length} 人</span>
        <button class="btn btn-pri" onclick="openMemberModal(null)">+ 新建成员</button>
      </div>
    </div>
    <div class="card">
      <div class="table-wrap">${filtered.length ? `<table><thead><tr><th>成员 / 账号</th><th>所属组织</th><th>关联角色</th><th>CLI Key</th><th>最近登录</th><th>状态</th><th style="text-align:right">操作</th></tr></thead><tbody>
        ${filtered.map(u => {
          const isSelf = state.me && state.me.user_id === u.user_id;
          return `<tr>
            <td>
              <div style="display:flex;align-items:center;gap:8px">
                <span class="kavatar">${esc((u.display_name||u.username||"?").slice(0,1))}</span>
                <div>
                  <div style="font-weight:600;display:flex;align-items:center;gap:6px">
                    <span>${esc(u.display_name)}${isSelf?"（当前）":""}</span>
                    ${u.must_change_password ? `<span class="badge b-warn">首次登录需改密</span>` : ""}
                  </div>
                  <div class="mono" style="color:var(--sub)">${esc(u.username)}</div>
                </div>
              </div>
            </td>
            <td>
              <div style="font-weight:500">${esc(u.org_name||"未分配")}</div>
              <div style="color:var(--sub);font-size:12px">${esc(u.org_path||"")}</div>
            </td>
            <td>
              <span class="badge ${u.role_code==='admin'?'b-pri':''}">${esc(u.role_name||"未分配")}</span>
              <div style="color:var(--sub);font-size:12px;margin-top:2px">${esc(DATA_SCOPE_LABELS[u.data_scope]||u.data_scope)}</div>
            </td>
            <td class="mono" style="color:var(--sub)">${esc(u.key_prefix)}…</td>
            <td class="tnum" style="color:var(--sub);white-space:nowrap">${u.last_login_at ? fmtShortTs(u.last_login_at) : "从未登录"}</td>
            <td><span class="badge ${u.status==='active'?'b-ok':'b-err'}">${u.status==='active'?'正常':'停用'}</span></td>
            <td style="text-align:right;white-space:nowrap">
              <div style="display:inline-flex;gap:6px">
                <button class="btn btn-sm" onclick="openMemberModal('${esc(u.user_id)}')">编辑</button>
                <button class="btn btn-sm" onclick="openResetCredModal('${esc(u.user_id)}')">重置凭据</button>
                ${isSelf ? "" : `<button class="btn btn-sm ${u.status==='active'?'btn-err':''}" onclick="toggleMemberStatus('${esc(u.user_id)}','${u.status==='active'?'disabled':'active'}')">${u.status==='active'?'停用':'启用'}</button>`}
              </div>
            </td>
          </tr>`;
        }).join("")}
      </tbody></table>` : `<div class="empty">没有符合筛选条件的成员</div>`}</div>
    </div>`;
}
function renderMembersKeepFocus(){
  renderMembersPage();
  const el = $("mem-search");
  if(el){ el.focus(); el.setSelectionRange(el.value.length, el.value.length); }
}
function rolePreviewHtml(roleId){
  const r = state.roles.find(x => x.role_id === roleId);
  if(!r) return "";
  return `<div style="padding:10px 12px;border-radius:10px;background:var(--content);border:1px solid var(--bd-soft);font-size:12px">
    <div><b>${esc(r.name)}</b> · 数据范围：<code>${esc(DATA_SCOPE_LABELS[r.data_scope]||r.data_scope)}</code></div>
    <div style="color:var(--sub);margin-top:4px">${esc(r.description || "权限由所选角色统一控制")}</div>
  </div>`;
}
function openMemberModal(uid){
  const u = uid ? state.users.find(x => x.user_id === uid) : null;
  const defOrg = u ? (u.org_id || "") : (state.orgs[0] ? state.orgs[0].org_id : "");
  const defRoleObj = state.roles.find(r => r.role_code === "member") || state.roles[0];
  const defRole = u ? (u.role_id || "") : (defRoleObj ? defRoleObj.role_id : "");
  openSysModal(
    u ? `编辑成员 · ${u.display_name}` : "新建团队成员",
    `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div><label class="field-lbl">登录账号 *</label><input id="mm-uname" class="input mono" style="width:100%" value="${esc(u?.username||"")}" ${u?"disabled":""} placeholder="如 zhangsan"></div>
        <div><label class="field-lbl">显示姓名 *</label><input id="mm-dname" class="input" style="width:100%" value="${esc(u?.display_name||"")}" placeholder="如 张三"></div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
        <div><label class="field-lbl">所属组织 *</label><select id="mm-org" class="input" style="width:100%">${buildOrgOptionsHtml(defOrg)}</select></div>
        <div><label class="field-lbl">关联角色 *</label><select id="mm-role" class="input" style="width:100%" onchange="$('mm-role-prev').innerHTML=rolePreviewHtml(this.value)">
          ${state.roles.map(r => `<option value="${esc(r.role_id)}" ${defRole===r.role_id?'selected':''}>${esc(r.name)}</option>`).join("")}
        </select></div>
      </div>
      <div id="mm-role-prev">${rolePreviewHtml(defRole)}</div>
      ${!u ? `
        <div style="border-top:1px solid var(--bd-soft);padding-top:10px;display:flex;flex-direction:column;gap:8px">
          <div><label class="field-lbl">初始登录密码（留空自动生成）</label><input id="mm-pwd" class="input mono" style="width:100%" placeholder="至少 6 位"></div>
          <label class="chk"><input id="mm-must-chg" type="checkbox" checked> 要求成员首次登录时修改初始密码</label>
        </div>` : ""}
    `,
    `<button class="btn" onclick="closeModal('sys-modal')">取消</button><button class="btn btn-pri" onclick="submitMemberModal('${esc(uid||"")}')">${u?"保存修改":"创建并生成凭据"}</button>`
  );
}
async function submitMemberModal(uid){
  const username = $("mm-uname")?.value.trim() || "";
  const display_name = $("mm-dname")?.value.trim() || "";
  const org_id = $("mm-org")?.value || null;
  const role_id = $("mm-role")?.value || null;
  if(!display_name || (!uid && !username)){ toast("请填写账号和姓名", "err"); return; }
  if(uid){
    const r = await api(`/api/v1/admin/users/${uid}`, { method: "PATCH", body: JSON.stringify({ display_name, org_id, role_id }) });
    if(!r.ok){ toast("更新失败：" + r.message, "err"); return; }
    closeModal("sys-modal");
    toast("成员信息已更新", "ok");
    await loadMembers();
  } else {
    const password = $("mm-pwd")?.value.trim() || null;
    const must_change_password = !!$("mm-must-chg")?.checked;
    const r = await api("/api/v1/admin/users", { method: "POST", body: JSON.stringify({ username, display_name, org_id, role_id, password, must_change_password }) });
    if(!r.ok){ toast("创建失败：" + r.message, "err"); return; }
    await loadMembers();
    showOneTimeCredsModal(`成员「${r.data.display_name}」已创建`, r.data.username, r.data.initial_password, r.data.issued_key);
  }
}
function showOneTimeCredsModal(title, username, password, cliKey){
  openSysModal(
    title,
    `
      <div class="callout warn" style="padding:10px 12px"><div class="callout-desc" style="margin:0">以下明文凭据<b>仅展示这一次</b>，请妥善保存，仅提供给对应成员。</div></div>
      ${password ? `<div><div class="field-lbl">网页登录账号与密码</div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:9px 11px;border-radius:9px;background:var(--content);border:1px solid var(--bd)">
          <code class="mono" style="border:none;background:none;padding:0">账号：${esc(username)}　密码：${esc(password)}</code>
          <button class="btn btn-sm" onclick="copyText('账号：${esc(username)}\\n密码：${esc(password)}').then(()=>toast('已复制账号密码','ok'))">复制</button>
        </div></div>` : ""}
      ${cliKey ? `<div><div class="field-lbl">OpenCode / Bridge CLI 个人访问 Key</div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:9px 11px;border-radius:9px;background:var(--content);border:1px solid var(--bd)">
          <code class="mono" style="border:none;background:none;padding:0;word-break:break-all">${esc(cliKey)}</code>
          <button class="btn btn-sm" onclick="copyText('${esc(cliKey)}').then(()=>toast('已复制 CLI Key','ok'))">复制</button>
        </div></div>` : ""}
    `,
    `<button class="btn btn-pri" onclick="closeModal('sys-modal')">我已保存</button>`
  );
}
function openResetCredModal(uid){
  const u = state.users.find(x => x.user_id === uid);
  if(!u) return;
  openSysModal(
    `重置凭据 · ${u.display_name} (${u.username})`,
    `
      <div style="padding:12px;border-radius:10px;border:1px solid var(--bd);background:var(--content);display:flex;justify-content:space-between;align-items:center;gap:12px">
        <div><div style="font-weight:600;font-size:12.5px">重置网页登录密码</div><div style="font-size:12px;color:var(--sub);margin-top:2px">生成临时密码并立即吊销其现有网页登录会话，不影响 CLI Key</div></div>
        <button class="btn btn-sm" onclick="doAdminResetCred('${esc(uid)}','pwd')">重置密码</button>
      </div>
      <div style="padding:12px;border-radius:10px;border:1px solid var(--bd);background:var(--content);display:flex;justify-content:space-between;align-items:center;gap:12px">
        <div><div style="font-weight:600;font-size:12.5px">重置 CLI 个人访问 Key</div><div style="font-size:12px;color:var(--sub);margin-top:2px">旧 sh_ Key 立即失效，成员需更新本机 config.json，不影响网页登录</div></div>
        <button class="btn btn-sm" onclick="doAdminResetCred('${esc(uid)}','key')">重置 Key</button>
      </div>
    `,
    `<button class="btn" onclick="closeModal('sys-modal')">关闭</button>`
  );
}
async function doAdminResetCred(uid, kind){
  const u = state.users.find(x => x.user_id === uid);
  const body = kind === "pwd" ? { reset_password: true, must_change_password: true } : { reset_key: true };
  const r = await api(`/api/v1/admin/users/${uid}`, { method: "PATCH", body: JSON.stringify(body) });
  if(!r.ok){ toast("重置失败：" + r.message, "err"); return; }
  await loadMembers();
  showOneTimeCredsModal(
    kind === "pwd" ? `已重置 ${u?.display_name||""} 的登录密码` : `已重置 ${u?.display_name||""} 的 CLI Key`,
    u?.username || "",
    r.data.temp_password || null,
    r.data.issued_key || null
  );
}
async function toggleMemberStatus(uid, nextStatus){
  const r = await api(`/api/v1/admin/users/${uid}`, { method: "PATCH", body: JSON.stringify({ status: nextStatus }) });
  if(!r.ok){ toast("操作失败：" + r.message, "err"); return; }
  toast(nextStatus === "active" ? "已启用该成员账号" : "已停用该成员并吊销会话", "ok");
  await loadMembers();
}

/* ===== PLATFORM SETTINGS ===== */
async function loadSettings(){
  const [sRes, pRes] = await Promise.all([api("/api/v1/system/info"), api("/api/v1/projects")]);
  if(sRes.ok){
    const s = sRes.data;
    $("sys-strip").innerHTML = [
      `<span class="badge b-ok">服务运行中</span>`,
      `<span class="badge b-pri">数据库：${esc(s.db_engine)}</span>`,
      `<span class="badge ${s.auth_mode==="off"?"b-warn":"b-ok"}">${s.auth_mode==="off" ? "未启用登录验证" : "已启用登录验证"}</span>`,
      `<span class="badge">连续失败 ${s.max_consecutive_failures} 次后暂停</span>`,
      `<span class="badge tnum">${s.org_count||0} 组织 · ${s.role_count||0} 角色 · ${s.user_count||0} 成员 · ${s.story_count||0} 条需求</span>`
    ].join("");
  }
  if(pRes.ok){
    state.projects = pRes.data || [];
    $("projects-table").innerHTML = state.projects.length ? `<table><thead><tr><th>项目</th><th>默认 Profile</th><th>已登记信任仓库</th><th>操作</th></tr></thead><tbody>
      ${state.projects.map(p => `<tr>
        <td><div class="mono" style="font-weight:600">${esc(p.project_key)}</div><div style="color:var(--sub)">${esc(p.name)}</div></td>
        <td class="mono">${esc(JSON.stringify(p.default_profiles||{}))}</td>
        <td>${(p.repos_registry||[]).map(rp => `<div><code>${esc(rp.name||"")}</code> ${rp.git_url?`<span class="mono" style="color:var(--sub)">${esc(rp.git_url)}</span>`:""}</div>`).join("") || `<span style="color:var(--sub)">未登记</span>`}</td>
        <td><button class="btn btn-sm" data-act="edit-project" data-key="${esc(p.project_key)}">编辑</button></td>
      </tr>`).join("")}
    </tbody></table>` : `<div class="empty">暂未登记项目，可在左侧表单录入项目编码与信任仓库清单。</div>`;
  }
  if(!sRes.ok) $("sys-strip").textContent = "无法获取服务状态";
  if(!pRes.ok) $("projects-table").textContent = "无法获取项目列表，请刷新重试";
  return sRes.ok && pRes.ok;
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
  toast(`项目 ${project_key} 已保存`, "ok"); loadSettings();
}

/* ===== REFRESH LOOP ===== */
function showRefreshWarning(message){
  const banner = $("refresh-warning");
  banner.textContent = message;
  banner.classList.toggle("hidden", !message);
}
let boardRequest = 0;
async function refreshAll(manual=false){
  const id = ++boardRequest;
  const statsId = ++metricsRequest;
  const qs = metricsQS();
  const [meRes, stRes, mtRes, sysRes, orgRes] = await Promise.all([
    api("/api/v1/me"), api("/api/v1/board/stories"), api("/api/v1/metrics/overview" + qs), api("/api/v1/system/info"), api("/api/v1/orgs")
  ]);
  if(id !== boardRequest) return;
  const currentStats = statsId === metricsRequest && qs === metricsQS();
  const failures = [];
  if(!meRes.ok) failures.push("账号");
  if(!stRes.ok) failures.push("需求");
  if(!sysRes.ok) failures.push("服务状态");
  if(!orgRes.ok) failures.push("组织");
  if(currentStats && !mtRes.ok) failures.push("统计");
  if(orgRes.ok){
    state.orgs = orgRes.data || [];
    syncMetricsOrgSelect();
  }
  if(meRes.ok){
    state.me = meRes.data;
    const dname = meRes.data.display_name || meRes.data.username || "-";
    $("foot-user").textContent = dname;
    $("foot-avatar").textContent = dname.slice(0,1);
    const roleOrg = [meRes.data.role_name, meRes.data.org_name].filter(Boolean).join(" · ");
    $("foot-role").textContent = roleOrg + (sysRes.ok && sysRes.data.auth_mode==="off" ? " · 未启用登录验证" : "");
    const pOrgs = hasPerm("admin:orgs"), pRoles = hasPerm("admin:roles"), pUsers = hasPerm("admin:users"), pProj = hasPerm("admin:projects");
    $("nav-orgs").classList.toggle("hidden", !pOrgs);
    $("nav-roles").classList.toggle("hidden", !pRoles);
    $("nav-members").classList.toggle("hidden", !pUsers);
    $("nav-settings").classList.toggle("hidden", !pProj);
    $("admin-nav-group").classList.toggle("hidden", !(pOrgs || pRoles || pUsers || pProj));
    if(!canAccessView(state.view)){
      switchView("my");
    }
    if(meRes.data.must_change_password && !state.pwdPromptShown){
      state.pwdPromptShown = true;
      openAccountModal(true);
    }
  }
  if(stRes.ok){ state.stories = stRes.data || []; state.historyLimited = stRes.history_limited; renderHeader(); }
  if(currentStats && mtRes.ok) state.metrics = mtRes.data;
  if(sysRes.ok) $("foot-db").textContent = sysRes.data.db_engine;
  state.bootLoaded = true;
  updateNavBadges();
  if(state.view === "my") renderMyView();
  if(state.view === "team") renderTeamView();
  if(state.view === "detail"){
    if(!findTrack(state.selectedTrackId)) renderDetailView();
    else if(!await reloadDetail() && state.view==="detail") failures.push("详情");
  }
  if(state.view === "efficiency") renderEfficiency();
  if(state.view === "monitor") renderMonitor();
  const loaders = {orgs:loadOrgsPage, roles:loadRolesPage, members:loadMembers, settings:loadSettings};
  const view = state.view;
  if(manual && loaders[view] && !await loaders[view]()) failures.push(VIEW_META[view][0]);
  if(id !== boardRequest) return;
  if(failures.length) showRefreshWarning(failures.join("、")+"未更新，部分数据可能过期，请刷新重试");
  else {
    if(currentStats) showRefreshWarning("");
    if(manual && currentStats) toast("数据已更新", "ok");
  }
}
async function refreshCurrent(manual=false){
  await refreshAll(manual);
}

setInterval(() => {
  if(document.hidden) return;
  if(!$("auto-refresh").checked) return;
  if(document.querySelector(".modal-bg.open")) return;
  const tag = document.activeElement && document.activeElement.tagName;
  if(tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if(state.view==="detail" && (["confirm","artifacts","findings"].includes(state.detailTab)
    || document.querySelector(".flow-rail.expanded"))) return;
  if(["orgs","roles","members","settings"].includes(state.view)) return;
  refreshAll(false);
}, 15000);

document.addEventListener("keydown", ev => {
  if(ev.key === "Escape"){
    if($("guide-modal")?.classList.contains("open")) closeModal("guide-modal");
    else if($("sys-modal")?.classList.contains("open") && !state.modalLocked) closeModal("sys-modal");
    return;
  }
  if((ev.key === "Enter" || ev.key === " ") && ev.target && ev.target.matches("[data-act][tabindex='0']")){
    ev.preventDefault();
    ev.target.click();
  }
});

// pushState does not fire hashchange. Back/forward fires it once per route change.
window.addEventListener("hashchange", () => {
  if(!applyHashRoute(true)) switchView(INITIAL_VIEW || "my", true);
});

document.addEventListener("click", ev => {
  const el = ev.target.closest("[data-act]");
  if(!el) return;
  if(el.dataset.stop) ev.stopPropagation();
  const act = el.dataset.act;
  if(act === "switch-view") switchView(el.dataset.view);
  else if(act === "open-detail") openDetail(el.dataset.tid, el.dataset.tab || "overview");
  else if(act === "detail-tab") setDetailTab(el.dataset.tab);
  else if(act === "toggle-err") toggleErrFilter(el.dataset.code);
  else if(act === "edit-project") editProject(el.dataset.key);
  else if(act === "toggle-art-stage"){
    const stNum = Number(el.dataset.stage || 0);
    const grp = el.closest(".stage-grp");
    const isNowCollapsed = grp ? grp.classList.contains("collapsed") : !!state.artStageCollapsed[stNum];
    const nextCollapsed = !isNowCollapsed;
    state.artStageCollapsed[stNum] = nextCollapsed;
    if(grp) grp.classList.toggle("collapsed", nextCollapsed);
    el.setAttribute("aria-expanded", nextCollapsed ? "false" : "true");
    const caret = el.querySelector(".stage-caret");
    if(caret) caret.textContent = nextCollapsed ? "▸" : "▾";
  }
  else if(act === "pick-art"){
    const aid = el.dataset.aid || null;
    if(aid && aid !== state.selectedArtifactId){
      state.selectedArtifactId = aid;
      state.selectedVersionId = null;
      state.artifactViewMode = null;
      state.showArtTechPath = false;
    }
    renderDetailView();
  }
  else if(act === "pick-art-open"){
    const aid = el.dataset.aid || null;
    const trackId = state.selectedTrackId;
    const ensureAndOpen = async () => {
      if(aid && (!Array.isArray(state.artifactsData) || !state.artifactsData.some(a => a.artifact_id === aid))){
        if(!await reloadDetail()) return;
      }
      if(state.selectedTrackId !== trackId || state.view !== "detail") return;
      state.selectedArtifactId = aid;
      state.selectedVersionId = null;
      state.artifactViewMode = null;
      state.showArtTechPath = false;
      setDetailTab("artifacts");
    };
    ensureAndOpen();
  }
  else if(act === "dismiss-warns"){
    delete state.lastWarningsByTrack[el.dataset.tid || ""];
    renderDetailView();
  }
  else if(act === "copy-resume"){
    const cmd = el.dataset.cmd || "";
    copyText(cmd).then(ok => toast(ok ? `已复制：${cmd}` : `请手动复制：${cmd}`, ok ? "ok" : ""));
  }
});

initTheme();
if(!applyHashRoute(false)){
  switchView(INITIAL_VIEW || "my", true);
}
refreshAll(false);
</script>
</body>
</html>
"""
)


_APP_HTML = _APP_HTML.replace("</style>", _QUALITY_CSS + (_STATIC_DIR / "detail.css").read_text(encoding="utf-8") + "</style>", 1)
_APP_HTML = _APP_HTML.replace("/*__DETAIL_SCRIPT__*/", (_STATIC_DIR / "detail.js").read_text(encoding="utf-8"))
_APP_HTML = _APP_HTML.replace("/*__QUALITY_SCRIPT__*/", (_STATIC_DIR / "quality.js").read_text(encoding="utf-8"))


@web_router.get("/", include_in_schema=False)
async def root_redirect() -> RedirectResponse:
    return RedirectResponse(url="/board")


@web_router.get("/login", response_class=HTMLResponse, include_in_schema=False)
async def login_page() -> str:
    return _LOGIN_HTML


@web_router.get("/static/marked.min.js", include_in_schema=False)
async def static_marked_js() -> Response:
    return Response(
        content=(_STATIC_DIR / "marked.min.js").read_bytes(),
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@web_router.get("/static/highlight.min.js", include_in_schema=False)
async def static_highlight_js() -> Response:
    return Response(
        content=(_STATIC_DIR / "highlight.min.js").read_bytes(),
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@web_router.get("/board", response_class=HTMLResponse, include_in_schema=False)
async def board_page() -> str:
    return _APP_HTML.replace("__INITIAL_VIEW__", "my")


@web_router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
async def admin_page() -> str:
    return _APP_HTML.replace("__INITIAL_VIEW__", "members")
