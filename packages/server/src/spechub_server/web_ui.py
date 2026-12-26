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

/* Mini 5-step dot bar */
.mini-prog{width:176px;flex-shrink:0;display:flex;flex-direction:column;gap:6px}
.mini-dots{display:flex;align-items:center}
.mdot{width:10px;height:10px;border-radius:99px;flex-shrink:0;background:var(--bd)}
.mdot.done{background:var(--ok)}
.mdot.pri{background:var(--pri);box-shadow:0 0 0 3px var(--pri-soft);animation:shPulse 2s ease-in-out infinite}
.mdot.warn{background:var(--warn);box-shadow:0 0 0 3px var(--warn-soft);animation:shPulse 2s ease-in-out infinite}
.mdot.err{background:var(--err);box-shadow:0 0 0 3px var(--err-soft)}
.mline{height:2px;flex:1;min-width:14px;background:var(--bd)}
.mline.done{background:var(--ok)}
.mini-lbl{font-size:12px;color:var(--sub)}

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

.review-nav{background:var(--feature);color:var(--feature-fg);border-radius:12px;padding:10px 16px;display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap}
.review-nav .rn-btn{background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.18);color:#fff;border-radius:7px;padding:5px 11px;font-size:12px;cursor:pointer}
.review-nav .rn-btn:hover:not(:disabled){background:rgba(255,255,255,.18)}
.review-nav .rn-btn:disabled{opacity:.4;cursor:not-allowed}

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

/* Team Kanban & Grouped Story List — Fluid 5-Column Grid */
.sel-wrap{position:relative;display:inline-flex;align-items:center}
.sel-wrap select{appearance:none;-webkit-appearance:none;padding:7px 28px 7px 11px;cursor:pointer}
.sel-wrap::after{content:"▾";position:absolute;right:10px;pointer-events:none;font-size:12px;color:var(--sub)}
.toolbar-sep{width:100%;height:1px;background:var(--bd-soft);margin:2px 0}
.kanban{display:grid;grid-template-columns:repeat(5,minmax(224px,1fr));gap:12px;overflow-x:auto;padding-bottom:8px;align-items:stretch}
.kcol{background:var(--content);border:1px solid var(--bd);border-radius:14px;min-width:224px;display:flex;flex-direction:column;overflow:hidden}
.kcol-hdr{background:var(--card);border-bottom:1px solid var(--bd);padding:12px 14px;display:flex;justify-content:space-between;align-items:center;gap:8px;flex-shrink:0}
.kcol-hdr-left{display:flex;align-items:center;gap:10px;min-width:0}
.kcol-idx{width:24px;height:24px;border-radius:6px;display:flex;align-items:center;justify-content:center;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;font-weight:700;flex-shrink:0}
.kcol-title{font-size:12px;font-weight:700;color:var(--fg);line-height:1.25;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kcol-sub{font-size:12px;color:var(--sub);line-height:1.25;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kcol-cnt{min-width:24px;height:24px;padding:0 8px;border-radius:99px;font-size:12px;display:inline-flex;align-items:center;justify-content:center;flex-shrink:0}
.kcol-body{padding:12px;display:flex;flex-direction:column;gap:10px;flex:1;min-height:300px;max-height:calc(100vh - 340px);overflow-y:auto}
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
.detail-head{display:flex;flex-direction:column;gap:8px}
.detail-title{font-size:20px;font-weight:700;margin:0;line-height:1.35}
.journey-card{background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:18px 24px;overflow-x:auto;box-shadow:var(--shadow)}
.journey{display:flex;align-items:flex-start;min-width:520px}
.jstep{display:flex;align-items:flex-start;flex:1}
.jstep:last-child{flex:0 0 auto}
.jnode{display:flex;flex-direction:column;align-items:center;text-align:center;gap:6px;min-width:86px}
.jcircle{width:28px;height:28px;border-radius:99px;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;border:1.5px solid var(--bd);background:var(--content);color:var(--sub)}
.jcircle.done{background:var(--ok);border-color:var(--ok);color:#fff}
.jcircle.cur{border:2px solid var(--pri);background:var(--pri-soft);color:var(--pri);animation:shPulse 2s ease-in-out infinite}
.jcircle.warn{border:2px solid var(--warn);background:var(--warn-soft);color:var(--warn);animation:shPulse 2s ease-in-out infinite}
.jcircle.err{border:2px solid var(--err);background:var(--err-soft);color:var(--err)}
.jline{height:2px;flex:1;margin:13px 8px 0;background:var(--bd)}
.jline.done{background:var(--ok)}
.jlbl{font-size:12px;font-weight:600;color:var(--sub)}
.jlbl.on{color:var(--fg)}
.jsub{font-size:12px;color:var(--sub)}

.callout{border:1px solid var(--bd);border-radius:12px;padding:16px 20px;display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap}
.callout.warn{background:var(--warn-soft);border-color:var(--warn-bd)}
.callout.err{background:var(--err-soft);border-color:var(--err-bd)}
.callout.ok{background:var(--ok-soft);border-color:var(--ok-bd)}
.callout.pri{background:var(--pri-soft);border-color:var(--pri-bd)}
.callout-title{font-size:14px;font-weight:600;color:var(--fg)}
.callout-desc{font-size:12px;color:var(--sub);margin-top:3px}

.detail-grid{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:20px;align-items:start}
.span-8{grid-column:span 8}.span-4{grid-column:span 4}
.span-7{grid-column:span 7}.span-6{grid-column:span 6}.span-5{grid-column:span 5}.span-12{grid-column:span 12}
.detail-main{background:var(--card);border:1px solid var(--bd);border-radius:16px;overflow:hidden;box-shadow:var(--shadow)}
.tabs{display:flex;gap:22px;padding:0 20px;border-bottom:1px solid var(--bd);overflow-x:auto;white-space:nowrap}
.tab-btn{padding:12px 0;border:none;border-bottom:2px solid transparent;background:none;color:var(--sub);font-size:13px;font-weight:500;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.tab-btn:hover{color:var(--fg)}
.tab-btn.active{color:var(--pri);border-bottom-color:var(--pri);font-weight:600}
.tab-body{padding:20px;display:flex;flex-direction:column;gap:20px}
.rail{display:flex;flex-direction:column;gap:14px;position:sticky;top:76px}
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

/* Artifacts Full-Width Document Studio (Stage-Grouped Chinese Navigation) */
.tab-body.flush{padding:0;gap:0}
.art-studio{display:grid;grid-template-columns:272px minmax(0,1fr);min-height:660px}
@media (max-width:960px){.art-studio{grid-template-columns:1fr}}
.art-nav{background:var(--sidebar);border-right:1px solid var(--bd);padding:16px 12px;display:flex;flex-direction:column;justify-content:flex-start;gap:14px;overflow-y:auto;width:100%;height:auto;position:static}
@media (max-width:960px){.art-nav{border-right:none;border-bottom:1px solid var(--bd);max-height:none}}
.stage-grp{display:flex;flex-direction:column;gap:4px}
.stage-hdr{display:flex;align-items:center;justify-content:space-between;padding:0 8px 4px;font-size:12px;font-weight:700;color:var(--sub)}
.stage-num{display:inline-flex;align-items:center;justify-content:center;width:18px;height:18px;border-radius:5px;background:var(--recessed);color:var(--fg-2);font-size:12px;font-weight:700;margin-right:6px}
.doc-item{width:100%;text-align:left;padding:10px 11px;border-radius:9px;border:1px solid transparent;background:transparent;color:var(--fg);cursor:pointer;display:flex;flex-direction:column;gap:4px;transition:background .12s,border-color .12s;position:relative}
.doc-item:hover{background:var(--hover)}
.doc-item.active{background:var(--card);border-color:var(--bd);box-shadow:var(--shadow-ctrl)}
.doc-item.active::before{content:"";position:absolute;left:0;top:8px;bottom:8px;width:3px;border-radius:0 3px 3px 0;background:var(--pri)}
.doc-item-top{display:flex;align-items:center;justify-content:space-between;gap:8px}
.doc-item-title{font-size:13px;font-weight:600;color:var(--fg);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.doc-item-sub{font-size:12px;color:var(--sub);display:flex;align-items:center;justify-content:space-between;gap:6px}
.art-item{width:100%;text-align:left;padding:10px 11px;border-radius:10px;border:1px solid var(--bd);background:var(--content);color:var(--fg);cursor:pointer;display:flex;flex-direction:column;gap:3px;transition:border-color .14s}
.art-item.active{background:var(--pri-soft);border-color:var(--pri-bd)}
.art-main{display:flex;flex-direction:column;min-width:0;background:var(--card)}
.art-header{padding:16px 22px 14px;border-bottom:1px solid var(--bd-soft);display:flex;flex-direction:column;gap:12px}
.art-cn-title{font-size:17px;font-weight:700;margin:0;line-height:1.3;display:flex;align-items:center;gap:10px;flex-wrap:wrap;color:var(--fg)}
.art-meta-line{font-size:12px;color:var(--sub);margin-top:4px;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.art-toolbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.art-toolbar .spacer{flex:1 1 auto}
.art-body-wrap{padding:14px 20px 18px;display:flex;flex-direction:column;gap:10px;flex:1;min-width:0}
.art-ver-banner{border:1px solid var(--warn-bd);background:var(--warn-soft);color:var(--warn);border-radius:9px;padding:9px 13px;font-size:12px;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.art-frame{width:100%;height:72vh;min-height:500px;border:1px solid var(--bd);border-radius:10px;background:var(--card);display:block}
.art-chk{display:inline-flex;align-items:center;gap:5px;font-size:12px;color:var(--sub);cursor:pointer;user-select:none}
.art-foot{padding:9px 22px;border-top:1px solid var(--bd-soft);background:var(--content);display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;font-size:12px;color:var(--sub)}
pre.doc{margin:0;white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;line-height:1.65;color:var(--fg);max-height:72vh;overflow:auto;background:var(--content);border:1px solid var(--bd);border-radius:10px;padding:14px 16px}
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
  .rail{position:static}
  .kpi-4,.kpi-5{grid-template-columns:repeat(2,minmax(0,1fr))}
  .kanban{grid-template-columns:repeat(5,260px)}
}
@media (max-width:760px){
  .app{flex-direction:column}
  .app>aside{width:100%;height:auto;position:static;border-right:none;border-bottom:1px solid var(--bd)}
  .stat-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
  .side-top{padding:10px 12px;gap:10px}
  .nav-group{display:none}
  nav{flex-direction:row;overflow-x:auto;padding-bottom:2px}
  .nav-btn{width:auto;white-space:nowrap}
  .side-foot{display:none}
  header{padding:10px 14px}
  main{padding:16px 14px 36px}
  .row-card,.sgroup-row{flex-direction:column;align-items:stretch;gap:12px}
  .mini-prog{width:100%}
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
        <p class="hdr-sub">只把需要你拍板的放最上面，其余安静追踪</p>
      </div>
      <div class="hdr-actions">
        <label class="chk"><input type="checkbox" id="auto-refresh" checked> 15s 自动刷新</label>
        <button class="btn" id="theme-btn" onclick="toggleTheme()">深色模式</button>
        <button class="btn" onclick="refreshCurrent(true)">刷新</button>
        <button class="btn btn-pri" onclick="openModal('guide-modal')">+ 起单说明</button>
      </div>
    </header>

    <main>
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
            <div class="sec-hdr"><div><h2 class="sec-title">各组织研发效能对比</h2><p class="sec-sub">父组织自动汇总全部下级子组织；点击表头排序，点击组织行锁定筛选作用域</p></div></div>
            <div id="eff-orgs-table" class="table-wrap"></div>
          </div>
          <div class="card span-5">
            <div class="sec-hdr"><div><h2 class="sec-title">模型 Token 构成对比</h2><p class="sec-sub">实色=输入 / 斜纹=输出 / 反斜纹=缓存命中，直接标出明细不靠悬停</p></div></div>
            <div id="chart-models"></div>
          </div>
        </div>
        <div class="two-col">
          <div class="card span-6">
            <div class="sec-hdr"><div><h2 class="sec-title">各角色阶段均耗与成本</h2><p class="sec-sub">含总指挥主会话成本，辅助选型 Flash 与强模型</p></div></div>
            <div id="roles-table" class="table-wrap"></div>
          </div>
          <div class="card span-6">
            <div class="sec-hdr"><div><h2 class="sec-title">确认节点决策与等待耗时</h2><p class="sec-sub">统计通过、退回与微调比例及人均等待时长</p></div></div>
            <div id="gates-table" class="table-wrap"></div>
          </div>
        </div>
        <div class="card">
          <div class="sec-hdr"><div><h2 class="sec-title">规范扫描与误报豁免率</h2><p class="sec-sub">高豁免率规则需优先调优减少误报</p></div></div>
          <div id="rules-table" class="table-wrap"></div>
        </div>
      </section>

      <!-- VIEW: RUNTIME MONITORING (Alerts-First Triage) -->
      <section id="view-monitor" class="hidden" style="display:flex;flex-direction:column;gap:16px">
        <div id="mon-kpis" class="stat-strip"></div>
        <div class="two-col" style="align-items:start">
          <div class="card span-7">
            <div class="sec-hdr"><div><h2 class="sec-title">需要立即介入的运行告警</h2><p class="sec-sub">熔断保护与长时在途任务优先置顶，支持直达现场处置</p></div></div>
            <div id="mon-alerts" style="display:flex;flex-direction:column;gap:10px"></div>
          </div>
          <div class="card span-5">
            <div class="sec-hdr">
              <div><h2 class="sec-title">错误码分布排行</h2><p class="sec-sub">点击任一错误码联动过滤下方异常流水</p></div>
              <button id="btn-clr-err" class="btn btn-sm hidden" onclick="clearErrFilter()">清除筛选 ×</button>
            </div>
            <div id="chart-errors"></div>
          </div>
        </div>
        <div class="two-col" style="align-items:start">
          <div class="card span-7">
            <div class="sec-hdr"><div><h2 class="sec-title">最近异常与拦截流水</h2><p id="err-filter-lbl" class="sec-sub">全部错误码</p></div></div>
            <div id="recent-errors-table" class="table-wrap"></div>
          </div>
          <div class="card span-5">
            <div class="sec-hdr">
              <div><h2 class="sec-title">MCP 工具调用热力榜</h2><p class="sec-sub">按异常数 / 调用量 / P95 排序</p></div>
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

<!-- NEW STORY GUIDE MODAL -->
<div id="guide-modal" class="modal-bg" role="dialog" aria-modal="true" aria-labelledby="guide-modal-title" onclick="if(event.target===this)closeModal('guide-modal')">
  <div class="modal">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <h2 id="guide-modal-title" style="margin:0;font-size:15px;font-weight:700">在终端发起一条新需求</h2>
      <button class="btn btn-sm" aria-label="关闭说明弹窗" onclick="closeModal('guide-modal')">关闭</button>
    </div>
    <p style="margin:0;font-size:12px;color:var(--sub);line-height:1.6">打开 OpenCode 2.x 并切换到 <code>spechub</code>，发送下面任意一句话即可。创建后会自动同步到这里：</p>
    <pre class="code-doc">用 spechub 做禅道需求 #78155
用 spechub 做一个后端需求，文档在 ./req.docx，仓库 demo-service
继续 SH-20261225-02（中断或重启后无损续跑）</pre>
    <div style="display:flex;justify-content:flex-end"><button class="btn btn-pri" onclick="closeModal('guide-modal')">知道了</button></div>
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
const ALL_GATES = [
  ["confirm_design_scope", "① 范围"],
  ["confirm_design", "② 设计"],
  ["confirm_code", "③ 代码"],
  ["git_authorize", "④ 提交"]
];
const STEPS = [
  { key: "req",      label: "需求提取", owner: "AI" },
  { key: "scope",    label: "范围确认", owner: "你" },
  { key: "design",   label: "方案设计", owner: "AI" },
  { key: "dev",      label: "编码自检", owner: "AI" },
  { key: "delivery", label: "评审交付", owner: "你 + AI" }
];
const STAGE_TO_STEP = {
  REQUIREMENT_RUNNING: 0,
  SCOPE_CONFIRMING: 1,
  DESIGN_RUNNING: 2,
  DESIGN_CONFIRMING: 2,
  DEVELOPMENT_RUNNING: 3,
  REVIEW_RUNNING: 4,
  TEST_ANALYSIS_RUNNING: 4,
  CODE_CONFIRMING: 4,
  TWEAK_RUNNING: 4,
  DELIVERY_RUNNING: 4,
  COMMIT_CONFIRMING: 4,
  COMPLETED: 5
};
const STAGE_TEXT = {
  REQUIREMENT_RUNNING: "AI 正在提取需求",
  SCOPE_CONFIRMING: "等你确认范围",
  DESIGN_RUNNING: "AI 正在设计方案",
  DESIGN_CONFIRMING: "等你确认方案",
  DEVELOPMENT_RUNNING: "AI 正在编码自检",
  REVIEW_RUNNING: "AI 正在评审代码",
  TEST_ANALYSIS_RUNNING: "AI 正在执行独立测试分析",
  CODE_CONFIRMING: "等你确认代码",
  TWEAK_RUNNING: "AI 正在轻量微调",
  DELIVERY_RUNNING: "AI 正在整理交付物",
  COMMIT_CONFIRMING: "等你确认提交",
  COMPLETED: "已完成交付"
};
const GATE_LABELS = {
  confirm_design_scope: "确认需求范围与拟改仓库",
  confirm_design: "确认方案设计",
  confirm_code: "确认代码评审结果",
  git_authorize: "确认提交与发布"
};
const GATE_SHORT = {
  confirm_design_scope: "范围确认",
  confirm_design: "方案确认",
  confirm_code: "代码确认",
  git_authorize: "提交确认"
};
const ROLE_LABELS = {
  orchestrator: "总指挥调度（主对话）",
  requirement: "需求提取",
  design: "方案设计",
  development: "编码自检",
  "code-review": "独立评审",
  "test-analysis": "独立测试分析",
  delivery: "交付收尾"
};
const STATUS_LABELS = {
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
  in_flight: "进行中"
};
const DECISION_LABELS = { approve: "通过", reject: "退回", tweak: "微调", defer: "暂缓提交" };
const VIEW_META = {
  my:         ["我的需求", "只把需要你拍板的放最上面，其余安静追踪"],
  team:       ["团队看板", "按组织与阶段看清全队前后端进展、效率与消耗"],
  efficiency: ["效能度量", "看成本与质量：各组织对比、通过率、模型消耗与缓存命中"],
  monitor:    ["运行监控", "看健康与排障：熔断告警、卡单与工具异常"],
  orgs:       ["组织架构", "系统管理：维护多级树形组织、层级归属与负责人"],
  roles:      ["角色权限", "系统管理：内置系统管理员/总监/组长/组员，成员关联角色、角色关联权限"],
  members:    ["成员管理", "系统管理：维护团队账号密码、所属组织、关联角色与 CLI 访问 Key"],
  settings:   ["平台配置", "系统管理：服务端运行状态与项目信任仓库登记表"]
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
  teamShowOrgStats: true,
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
  detailTab: "overview",  // overview | confirm | artifacts | findings | metrics
  selectedArtifactId: null,
  selectedVersionId: null,
  artifactViewMode: null,
  showArtTechPath: false,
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
  if(tb) tb.textContent = t === "dark" ? "浅色 · 白透黑" : "深色 · 黑透白";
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
    return { view: "detail", trackId: decodeURIComponent(segs[1]), tab: params.get("tab") || "overview" };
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
    state.selectedTrackId = r.trackId;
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
  return !myName || !t.owner_username || t.owner_username === myName;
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
function isWaitingResume(t){
  return t.status === "active" && !t.pending_gate && isRunningStage(t.current_stage) && !t.has_active_run && !isAutoWaking(t) && !isWakeFailed(t);
}
function isDeferredCommit(t){
  return t.status === "active" && !t.pending_gate && t.current_stage === "COMMIT_CONFIRMING" && !!t.last_deferred_gate;
}
function statusMeta(t){
  if(t.status === "cancelled") return { label: "已作废", cls: "", dot: "var(--sub)" };
  if(t.status === "blocked")   return { label: "已暂停·待排查", cls: "b-err", dot: "var(--err)" };
  if(t.status === "completed") return { label: "已完成", cls: "b-ok", dot: "var(--ok)" };
  if(t.pending_gate)           return { label: STAGE_TEXT[t.current_stage] || "等你确认", cls: "b-warn", dot: "var(--warn)" };
  if(isDeferredCommit(t))      return { label: "已暂缓提交", cls: "", dot: "var(--sub)" };
  if(isAutoWaking(t))          return { label: wakeStatusOf(t) === "delivering" ? "唤醒指令投递中…" : "已唤醒续跑中", cls: "b-pri", dot: "var(--pri)" };
  if(isWakeFailed(t))          return { label: "自动唤醒未送达", cls: "b-err", dot: "var(--err)" };
  if(isWaitingResume(t))       return { label: `待终端接手 · ${STEPS[STAGE_TO_STEP[t.current_stage]??0]?.label || ""}`, cls: "b-warn", dot: "var(--warn)" };
  return { label: STAGE_TEXT[t.current_stage] || "进行中", cls: "b-pri", dot: "var(--pri)" };
}
function renderMiniProgress(t){
  const cur = STAGE_TO_STEP[t.current_stage] ?? 0;
  const isDone = t.status === "completed";
  const isWarn = !!t.pending_gate && t.status === "active";
  const isErr = t.status === "blocked";
  const isCancel = t.status === "cancelled";
  const dots = STEPS.map((st, idx) => {
    const done = isDone || idx < cur;
    const active = !isDone && !isCancel && idx === cur;
    let cls = "mdot";
    if(done) cls += " done";
    else if(active) cls += isErr ? " err" : (isWarn ? " warn" : " pri");
    const line = idx < STEPS.length - 1 ? `<div class="mline ${done ? 'done' : ''}"></div>` : "";
    return `<div class="${cls}" title="${st.label}"></div>${line}`;
  }).join("");
  const lbl = isCancel ? "已作废" : isDone ? "5/5 全部完成" : `第 ${cur + 1}/5 步 · ${STEPS[cur]?.label || ""}`;
  return `<div class="mini-prog"><div class="mini-dots">${dots}</div><div class="mini-lbl tnum">${lbl}</div></div>`;
}
function formatEventHuman(ev){
  const p = ev.detail || {};
  switch(ev.title){
    case "story_created":
      return { cls: "", title: "创建需求", desc: `来源：${p.external_source==="zentao" && p.external_ref ? `禅道 #${p.external_ref}` : (p.external_source||"对话/文档")}` };
    case "track_initialized":
      return { cls: "", title: "创建需求并启动流程", desc: `规范：${p.stack_profile||"-"}` };
    case "track_dispatched":
      return { cls: "", title: `开始${ROLE_LABELS[p.role]||p.role||"子任务"}`, desc: "系统已派发后台执行" };
    case "stage_changed":
      return { cls: "ok", title: `完成${ROLE_LABELS[p.role]||p.role||"当前阶段"}`, desc: `推进至：${STAGE_TEXT[p.to]||p.to||"-"}` };
    case "gate_requested":
      return { cls: "warn", title: `发起${GATE_SHORT[p.gate_type]||"人工确认"}，等你拍板`, desc: "确认前不会继续修改或进入下一步" };
    case "gate_decided": {
      const d = DECISION_LABELS[p.decision] || p.decision || "处理";
      return { cls: p.decision==="approve"?"ok":(p.decision==="reject"?"err":"warn"), title: `你${d}了${GATE_SHORT[p.gate_type]||"确认"}`, desc: `渠道：${p.channel==="web"?"网页端":"终端"} · 下一阶段：${STAGE_TEXT[p.next_stage]||p.next_stage||"-"}` };
    }
    case "run_paused_need_human": {
      const qs = Array.isArray(p.questions) && p.questions.length ? p.questions.join("；") : "等待补充业务确认";
      return { cls: "warn", title: `${ROLE_LABELS[ev.actor]||ev.actor||"AI"}暂停并请求确认`, desc: qs };
    }
    case "circuit_broken":
      return { cls: "err", title: "连续失败触发自动暂停", desc: `已达 ${p.consecutive_fail_count||3} 次上限，等待排查后恢复` };
    case "circuit_reset":
      return { cls: "ok", title: "已解除暂停并恢复", desc: p.reason || "已清零失败计数" };
    case "lint_exempted":
      return { cls: "warn", title: "批准规范误报豁免", desc: `${(p.rule_codes||[]).join("、")} · 理由：${p.reason||"-"}` };
    case "story_cancelled":
    case "track_cancelled":
      return { cls: "err", title: "需求已作废", desc: p.reason || "人工取消" };
    case "track_completed":
      return { cls: "ok", title: "交付完成", desc: "已完成全部阶段闭环" };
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
  if(lower.includes("03-review/") || lower.includes("review")){
    const cn = hasZh ? baseNoExt : "独立代码评审报告";
    return { stage: 3, scope, name: cn, shortDesc: "变更范围、风险与规范复核", label: cn, badge: "代码评审", cls: "b-ok" };
  }
  if(ext === "diff" || ext === "patch"){
    const cn = hasZh ? baseNoExt : "代码变更差异";
    return { stage: 3, scope, name: cn, shortDesc: "逐行增删变更对比", label: cn, badge: "变更差异", cls: "" };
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
  if(p.startsWith("01-requirement/")) return 10;
  if(p.endsWith("/01-scope-decisions.md") || p === "01-scope-decisions.md") return 15;
  if(p === "02-design/design.md" || p.endsWith("/02-design/design.md")) return 20;
  if(p.endsWith("/ddl.sql") || p === "02-design/ddl.sql") return 25;
  if(p.includes("02-design/")) return 30;
  if(p.includes("03-development/") || p.includes("review")) return 40;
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
  const fg = dark ? "#e2e8f0" : "#1f2328";
  const fg2 = dark ? "#cbd5e1" : "#374151";
  const bd = dark ? "#263042" : "#dce1ea";
  const soft = dark ? "#1a202c" : "#f5f7fa";
  const sub = dark ? "#94a3b8" : "#556070";
  const lnk = dark ? "#60a5fa" : "#1d4ed8";
  const hasToc = tocItems.length >= 2;
  const tocHtml = hasToc
    ? `<aside class="md-toc" aria-label="本文目录"><div class="toc-title">本文目录</div>${tocItems.map(it => `<a class="toc-a lvl-${it.lvl}" href="#${it.id}">${esc(it.text)}</a>`).join("")}</aside>`
    : "";
  return `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><base href="about:srcdoc"><style>
html{scroll-behavior:smooth}
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;padding:0;color:${fg};line-height:1.72;font-size:14px;word-wrap:break-word;background:${bg}}
.layout{display:grid;grid-template-columns:${hasToc ? "minmax(0,1fr) 216px" : "minmax(0,1fr)"};max-width:1160px;margin:0 auto;align-items:start}
.prose{padding:24px 32px 44px;min-width:0;max-width:860px}
.md-toc{position:sticky;top:0;max-height:100vh;overflow-y:auto;padding:22px 16px;border-left:1px solid ${bd};font-size:12px}
.toc-title{font-weight:700;color:${sub};margin-bottom:8px;padding:0 6px}
.toc-a{display:block;padding:5px 8px;border-radius:6px;color:${sub};text-decoration:none;line-height:1.45;margin-bottom:2px}
.toc-a:hover{background:${soft};color:${fg}}
.toc-a.lvl-3{padding-left:18px;font-size:12px}
h1,h2,h3,h4{line-height:1.35;margin:1.35em 0 .6em;font-weight:700;color:${fg};scroll-margin-top:20px}
h1:target,h2:target,h3:target{color:${lnk}}
h1{font-size:21px;border-bottom:1px solid ${bd};padding-bottom:8px;margin-top:0}
h2{font-size:17px;border-bottom:1px solid ${bd};padding-bottom:6px}
h3{font-size:15px}
p,li{color:${fg2}}
table{border-collapse:collapse;width:100%;margin:14px 0;display:block;overflow-x:auto;font-size:13px}
th,td{border:1px solid ${bd};padding:7px 12px;text-align:left}
th{background:${soft};color:${fg};font-weight:600}
pre{background:${soft};border:1px solid ${bd};padding:13px 15px;border-radius:8px;overflow:auto;font-size:12.5px;line-height:1.58}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;background:${soft};padding:2px 5px;border-radius:4px;font-size:12.5px}
pre code{background:none;padding:0}
blockquote{margin:12px 0;padding:8px 14px;color:${sub};background:${soft};border-left:3px solid ${lnk};border-radius:0 8px 8px 0}
img{max-width:100%}
a{color:${lnk};text-decoration:none}
hr{border:0;border-top:1px solid ${bd};margin:20px 0}
input[type="checkbox"]{margin-right:6px}
@media (max-width:820px){.layout{grid-template-columns:1fr}.md-toc{display:none}.prose{padding:18px 20px 32px}}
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
function buildCodeDocHtml(text, lang, fileFindings, showFindings, showFixed){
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
html,body{margin:0;padding:0;background:${bg};color:${fg}}
.codebox{counter-reset:ln;margin:0;padding:12px 0;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;line-height:1.55;overflow-x:auto;min-width:100%;box-sizing:border-box}
.ln{counter-increment:ln;white-space:pre;min-height:1.55em;padding-right:16px;min-width:max-content}
.ln::before{content:counter(ln);display:inline-block;width:3.4em;padding-right:1em;text-align:right;color:${lnFg};user-select:none;-webkit-user-select:none}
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
html,body{margin:0;padding:0;background:${bg};color:${fg}}
.codebox{counter-reset:ln;margin:0;padding:12px 0;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12.5px;line-height:1.55;overflow-x:auto}
.ln{counter-increment:ln;white-space:pre;min-height:1.55em;padding-right:16px;min-width:max-content}
.ln::before{content:counter(ln);display:inline-block;width:3.4em;padding-right:1em;text-align:right;color:${lnFg};user-select:none;-webkit-user-select:none}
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
  $("analytics-hint").textContent = v === "efficiency" ? "含总指挥主对话 Token" : "基于实时工具调用与运行态巡检";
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
  const hdr = $("hdr-left");
  if(state.view === "detail"){
    const found = findTrack(state.selectedTrackId);
    const backLbl = state.prevView === "team" ? "团队看板" : "我的需求";
    hdr.innerHTML = `<div class="crumb">
      <button class="crumb-back" data-act="switch-view" data-view="${esc(state.prevView)}">← 返回${backLbl}</button>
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
    if(t.status === "cancelled") return;
    teamActive++;
    if(isMyTrack(t)){
      myActive++;
      if(t.pending_gate || t.status === "blocked") myNeedMe++;
    }
  }));
  const mb = $("nav-my-badge");
  if(myNeedMe > 0){ mb.textContent = String(myNeedMe); mb.className = "badge b-warn tnum"; }
  else { mb.textContent = String(myActive); mb.className = "badge tnum"; }
  $("nav-team-badge").textContent = String(teamActive);
  const alertCnt = state.metrics ? ((state.metrics.tool_error_count||0) + (state.metrics.stuck_runs||[]).length + (state.metrics.blocked_items||[]).length) : 0;
  const eb = $("nav-err-badge");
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
  const needMe    = items.filter(x => x.t.status !== "cancelled" && (!!x.t.pending_gate || x.t.status === "blocked" || isWaitingResume(x.t)));
  const actionable = getMyActionableList();
  const firstAct  = actionable[0] || needMe[0] || null;
  const running   = items.filter(x => x.t.status === "active" && !x.t.pending_gate && !isWaitingResume(x.t));
  const completed = items.filter(x => x.t.status === "completed");
  const cancelled = items.filter(x => x.t.status === "cancelled");
  const myFirstPass = completed.length ? Math.round((completed.filter(x => !x.t.rework_count).length / completed.length) * 100) : null;

  const rowHtml = ({ s, t }, mode) => {
    const sm = statusMeta(t);
    const repo = (t.change_repos||[]).length ? t.change_repos.join(", ") : "";
    const btnCls = mode === "warn" ? (t.status === "blocked" ? "btn btn-err-solid" : (t.pending_gate ? "btn btn-pri" : "btn")) : "btn";
    const btnLbl = t.status === "blocked" ? "去处理" : (t.pending_gate ? "立即复核 →" : (isWaitingResume(t) ? "查看续跑" : "查看详情"));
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
          ${repo ? `<span>·</span><span class="mono">${esc(repo)}</span>` : ""}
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
    ? `下一条：${esc(firstAct.s.story_key)} · ${esc(statusMeta(firstAct.t).label)}`
    : "当前没有积压待拍板，所有需求均在自动推进";
  const nextTab = firstAct && (firstAct.t.pending_gate || firstAct.t.status === "blocked") ? "confirm" : "overview";

  $("view-my").innerHTML = `
    <div class="two-col" style="align-items:stretch">
      <div class="feature-card span-5">
        <div>
          <div class="f-lbl">当前需要你拍板</div>
          <div style="display:flex;align-items:baseline;gap:10px;margin-top:6px">
            <span class="f-val tnum">${needMe.length}</span>
            <span class="f-sub">条需求等待确认或接手</span>
          </div>
        </div>
        <div class="f-div"></div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap">
          <div class="f-sub" style="min-width:0;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${nextHint}</div>
          ${firstAct ? `<button class="f-btn" data-act="open-detail" data-tid="${esc(firstAct.t.track_id)}" data-tab="${nextTab}">${actionable.length > 1 ? "开始连续复核 →" : "进入复核 →"}</button>` : ""}
        </div>
      </div>
      <div class="card span-7" style="display:flex;flex-direction:column;justify-content:space-between;gap:14px">
        <div class="sec-hdr" style="margin:0">
          <div>
            <h2 class="sec-title">本人交付节奏概览</h2>
            <p class="sec-sub">进入详情后顶部支持「上一条 / 下一条待确认」连续复核</p>
          </div>
          <button class="btn btn-sm" onclick="switchView('efficiency')">查看效能趋势 →</button>
        </div>
        <div class="kpi-3">
          <button class="kpi clickable" style="background:var(--content);border-color:var(--bd-soft)" onclick="document.getElementById('grp-run')?.scrollIntoView({behavior:'smooth'})">
            <div class="kpi-lbl">AI 执行中</div>
            <div class="kpi-val tnum">${running.length}</div>
            <div class="kpi-sub">后台自动推进</div>
          </button>
          <div class="kpi" style="background:var(--content);border-color:var(--bd-soft)">
            <div class="kpi-lbl">已完成交付</div>
            <div class="kpi-val tnum">${completed.length}</div>
            <div class="kpi-sub" style="color:${myFirstPass!==null?'var(--ok)':'var(--sub)'}">${myFirstPass!==null ? `一次通过率 ${myFirstPass}%` : "暂无归档"}</div>
          </div>
          <div class="kpi" style="background:var(--content);border-color:var(--bd-soft)">
            <div class="kpi-lbl">本人累计需求</div>
            <div class="kpi-val tnum">${items.length - cancelled.length}</div>
            <div class="kpi-sub">${cancelled.length ? `另 ${cancelled.length} 条已作废` : "状态均有效"}</div>
          </div>
        </div>
      </div>
    </div>
    ${section("grp-need", "需要你处理", "var(--warn)", needMe, "warn", "当前没有等你拍板的需求")}
    ${section("grp-run", "AI 正在推进", "var(--pri)", running, "normal", "当前没有后台运行中的需求")}
    ${completed.length ? section("grp-done", "已完成", "var(--ok)", completed, "normal", "") : ""}
    ${cancelled.length ? `
      <div style="padding-top:10px;border-top:1px solid var(--bd-soft);display:flex;flex-direction:column;gap:10px">
        <button class="btn-link" onclick="state.showCancelledMy=!state.showCancelledMy;renderMyView()">
          <span class="chev ${state.showCancelledMy?'open':''}">›</span>
          <span>已作废的需求（${cancelled.length} 条 · 默认收起不打扰）</span>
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
function teamRangeBounds(){
  const now = new Date();
  if(state.teamRange === "all") return { fromMs: null, toMs: null, hint: "全部历史需求（最多近 300 条）" };
  if(state.teamRange === "custom"){
    const fromMs = state.teamDateFrom ? new Date(state.teamDateFrom + "T00:00:00").getTime() : null;
    const toMs = state.teamDateTo ? new Date(state.teamDateTo + "T23:59:59.999").getTime() : null;
    const lbl = `${state.teamDateFrom||"最早"} ~ ${state.teamDateTo||"至今"}`;
    return { fromMs, toMs, hint: `自定义区间：${lbl}` };
  }
  const days = state.teamRange === "30d" ? 30 : 7;
  const start = new Date(now.getFullYear(), now.getMonth(), now.getDate() - (days - 1));
  return { fromMs: start.getTime(), toMs: null, hint: `默认近 ${days} 天 · 进行中与待确认单始终保留` };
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
    if(q){
      const hay = (s.story_key+" "+s.title+" "+(s.tracks||[]).map(t => (t.change_repos||[]).join(" ")+" "+(t.owner_display_name||"")+" "+(t.org_name||"")).join(" ")).toLowerCase();
      if(!hay.includes(q)) return;
    }
    const baseTracks = (s.tracks||[]).filter(t => {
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
  const blockedCnt = liveTracks.filter(x => x.t.status === "blocked").length;
  const waitCnt = liveTracks.filter(x => !!x.t.pending_gate && x.t.status === "active").length;
  const doneCnt = liveTracks.filter(x => x.t.status === "completed").length;
  const sumTok = visiblePairs.reduce((a, x) => a + (x.t.total_tokens||0), 0);
  const sumDur = visiblePairs.reduce((a, x) => a + (x.t.ai_duration_ms||0), 0);
  const cancelVisTok = cancelledVisible.reduce((a, x) => a + (x.t.total_tokens||0), 0);
  const tokSub = state.showCancelledTeam && cancelledVisible.length
    ? `${sumDur > 0 ? `AI ${fmtDur(sumDur)} · ` : ""}含已作废 ${fmtTok(cancelVisTok)}`
    : (hiddenCancelCnt > 0
      ? `${sumDur > 0 ? `AI ${fmtDur(sumDur)} · ` : ""}不含已作废 ${fmtTok(hiddenCancelTok)}`
      : `${sumDur > 0 ? `AI 执行共 ${fmtDur(sumDur)} · ` : ""}共 ${visiblePairs.length} 条流`);

  const kpiHtml = `<div class="kpi-4">
    <div class="kpi">
      <div class="kpi-lbl">全队活跃流</div>
      <div class="kpi-val tnum" style="color:var(--pri)">${activeCnt}</div>
      <div class="kpi-sub">${blockedCnt ? `含 ${blockedCnt} 条已暂停` : "运行平稳"}</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">等待人工拍板</div>
      <div class="kpi-val tnum" style="color:${waitCnt ? 'var(--warn)' : 'var(--ok)'}">${waitCnt}</div>
      <div class="kpi-sub">${waitCnt ? "优先处理琥珀色卡片" : "暂无卡点"}</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">已完成交付</div>
      <div class="kpi-val tnum" style="color:${doneCnt ? 'var(--ok)' : 'var(--fg)'}">${doneCnt}</div>
      <div class="kpi-sub">${state.teamRange==="7d"?"近 7 天":(state.teamRange==="30d"?"近 30 天":(state.teamRange==="custom"?"所选区间":"全部时间"))}</div>
    </div>
    <div class="kpi">
      <div class="kpi-lbl">累计消耗 Token</div>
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
        <div><h2 class="sec-title">按组织统计对比</h2><p class="sec-sub">父组织自动汇总下级子组织数据；点击任意组织行锁定看板筛选范围</p></div>
        ${state.teamOrgId !== "all" ? `<button class="btn btn-sm" onclick="state.teamOrgId='all';syncHash();renderTeamView()">恢复全部组织 ×</button>` : ""}
      </div>
      <div class="table-wrap"><table><thead><tr><th>组织名称</th><th class="num">成员数</th><th class="num">需求数</th><th class="num">进行中 / 已完成</th><th class="num">一次通过率</th><th class="num">累计 Token</th><th class="num">均 AI 耗时</th><th class="num">筛选</th></tr></thead><tbody>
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
            <td class="num"><span class="drill-ind">${act ? "✓ 已聚焦" : "筛选 →"}</span></td>
          </tr>`;
        }).join("")}
      </tbody></table></div>
    </div>` : "";

  const toolbar = `<div class="toolbar">
    <div class="tb-left">
      <input id="team-search" class="input" style="min-width:170px;max-width:240px;flex:1" value="${esc(state.teamSearch)}" placeholder="搜索需求标题、单号、仓库、组织…" oninput="state.teamSearch=this.value;renderTeamViewKeepFocus()">
      ${state.orgs.length ? `<span class="sel-wrap"><select aria-label="按组织筛选" onchange="state.teamOrgId=this.value;syncHash();renderTeamView()">${buildOrgOptionsHtml(state.teamOrgId, "全部组织")}</select></span>` : ""}
      <span class="sel-wrap"><select onchange="state.teamSide=this.value;renderTeamView()">
        <option value="all" ${state.teamSide==="all"?"selected":""}>全部端</option>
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
      ${state.orgs.length ? `<button class="btn btn-sm" onclick="state.teamShowOrgStats=!state.teamShowOrgStats;renderTeamView()">${state.teamShowOrgStats?"收起组织统计":"按组织统计"}</button>` : ""}
      <div class="seg">
        <button class="pill ${state.teamLayout==="kanban"?"active":""}" onclick="state.teamLayout='kanban';renderTeamView()">按阶段泳道</button>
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
          <div style="display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--sub)">
            <input type="date" class="input" value="${esc(state.teamDateFrom)}" onchange="state.teamDateFrom=this.value;renderTeamView()">
            <span>至</span>
            <input type="date" class="input" value="${esc(state.teamDateTo)}" onchange="state.teamDateTo=this.value;renderTeamView()">
          </div>` : ""}
      </div>
      <span style="font-size:12px;color:var(--sub)">${esc(bounds.hint)}</span>
    </div>
  </div>`;

  if(state.teamLayout === "kanban"){
    const cols = [
      { idx: "01", lbl: "需求提取",   sub: "AI 自动抓取整理", color: "var(--sub)",  soft: "var(--mut-soft)", fn: t => (STAGE_TO_STEP[t.current_stage]??0) === 0 },
      { idx: "02", lbl: "范围确认",   sub: "等你拍板范围",     color: "var(--warn)", soft: "var(--warn-soft)", fn: t => (STAGE_TO_STEP[t.current_stage]??0) === 1 },
      { idx: "03", lbl: "方案设计",   sub: "AI 出方案 / 待确认", color: "var(--pri)",  soft: "var(--pri-soft)", fn: t => (STAGE_TO_STEP[t.current_stage]??0) === 2 },
      { idx: "04", lbl: "编码自检",   sub: "AI 编码与扫描",    color: "var(--c2)",   soft: "rgba(139,92,246,.13)", fn: t => (STAGE_TO_STEP[t.current_stage]??0) === 3 },
      { idx: "05", lbl: "评审与交付", sub: "评审 · PR · 完成", color: "var(--ok)",   soft: "var(--ok-soft)", fn: t => (STAGE_TO_STEP[t.current_stage]??0) >= 4 }
    ];
    const html = cols.map(c => {
      let cards = visiblePairs.filter(x => c.fn(x.t));
      const totalCnt = cards.length;
      let hiddenDoneCnt = 0;
      if(c.idx === "05" && !state.teamShowAllDone){
        const nonDone = cards.filter(x => x.t.status !== "completed");
        const doneList = cards.filter(x => x.t.status === "completed");
        if(doneList.length > 6){
          hiddenDoneCnt = doneList.length - 6;
          cards = [...nonDone, ...doneList.slice(0, 6)];
        }
      }
      const cntBg = totalCnt ? c.soft : "var(--content)";
      const cntFg = totalCnt ? c.color : "var(--sub)";
      return `<div class="kcol">
        <div class="kcol-hdr" style="border-top:3px solid ${c.color}">
          <div class="kcol-hdr-left">
            <span class="kcol-idx" style="background:${c.soft};color:${c.color}">${c.idx}</span>
            <div style="min-width:0">
              <div class="kcol-title">${c.lbl}</div>
              <div class="kcol-sub">${c.sub}</div>
            </div>
          </div>
          <span class="kcol-cnt tnum" style="background:${cntBg};color:${cntFg};font-weight:${totalCnt?700:500}">${totalCnt}</span>
        </div>
        <div class="kcol-body">
          ${cards.length ? cards.map(({ s, t }) => {
            const sm = statusMeta(t);
            const ownerName = t.owner_display_name || t.owner_username || "未分配";
            return `<div class="kcard ${t.status==='cancelled'?'muted':''}" style="border-left:3px solid ${sm.dot}" tabindex="0" role="button" data-act="open-detail" data-tid="${esc(t.track_id)}" data-tab="overview">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
                <span class="mono" style="color:var(--sub);font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.story_key)}</span>
                <span class="badge badge-sq ${sideKey(t)==='frontend'?'b-pri':''}">${sideLabel(t)}</span>
              </div>
              <div class="kcard-title">${esc(s.title)}</div>
              <div style="display:flex;gap:5px;flex-wrap:wrap">
                <span class="badge ${sm.cls}"><span class="dot" style="background:${sm.dot}"></span>${esc(sm.label)}</span>
                ${t.contract_drift_pending ? `<span class="badge b-warn">接口待对齐</span>` : ""}
              </div>
              <div class="kcard-meta tnum">${esc(srcText(s))}${t.org_name && t.org_name!=="未分配组织" ? ` · ${esc(t.org_name)}` : ""}${t.ai_duration_ms>0 ? ` · AI ${fmtDur(t.ai_duration_ms)}` : ""}</div>
              <div class="kcard-foot">
                <span style="display:inline-flex;align-items:center;gap:6px;min-width:0"><span class="kavatar">${esc(ownerName.slice(0,1))}</span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(ownerName)}</span></span>
                <span class="tnum" style="color:var(--fg);font-weight:600;flex-shrink:0">${fmtTok(t.total_tokens)} tok</span>
              </div>
            </div>`;
          }).join("") : `<div class="kcol-empty">暂无需求</div>`}
          ${hiddenDoneCnt > 0 ? `<button class="kmore-btn" onclick="state.teamShowAllDone=true;renderTeamView()">展开其余 ${hiddenDoneCnt} 条已完成</button>` : ""}
          ${(c.idx==="05" && state.teamShowAllDone && visiblePairs.filter(x=>c.fn(x.t) && x.t.status==="completed").length>6) ? `<button class="kmore-btn" onclick="state.teamShowAllDone=false;renderTeamView()">收起历史已完成</button>` : ""}
        </div>
      </div>`;
    }).join("");
    const prevScrolls = [...document.querySelectorAll("#view-team .kcol-body")].map(el => el.scrollTop);
    $("view-team").innerHTML = `${kpiHtml}${toolbar}${orgChipsHtml}${orgStatsHtml}<div class="kanban">${html}</div>`;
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
  const found = findTrack(trackId); if(!found) return;
  state.selectedTrackId = trackId;
  state.detailTab = tab;
  state.selectedArtifactId = null;
  state.selectedVersionId = null;
  state.artifactViewMode = null;
  state.showArtTechPath = false;
  state.showCodeFindings = true;
  state.showFixedFindingsOnCode = false;
  state.artifactBodyCache = {};
  state.artifactVersionsCache = {};
  state._artLatestByKey = {};
  state._artFetchInflight = {};
  state._artVerInflight = {};
  state.traceData = null;
  state.artifactsData = null;
  switchView("detail");
  await reloadDetail();
}
async function reloadDetail(){
  if(!state.selectedTrackId) return;
  const found = findTrack(state.selectedTrackId); if(!found) return;
  const { story, track } = found;
  const [trRes, artRes] = await Promise.all([
    api(`/api/v1/tracks/${track.track_id}/trace`),
    api(`/api/v1/stories/${story.story_id}/artifacts/latest?track_id=${track.track_id}&include_content=false`)
  ]);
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
  if(state.view === "detail") renderDetailView();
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

  if(mode === "preview" && (spec.kind === "md" || spec.kind === "html" || spec.kind === "code" || spec.kind === "diff")){
    const frame = document.createElement("iframe");
    frame.className = "art-frame";
    // Security red line: empty sandbox — never add allow-same-origin or allow-scripts.
    frame.setAttribute("sandbox", "");
    frame.setAttribute("referrerpolicy", "no-referrer");
    frame.setAttribute("title", meta.name || "文档预览");
    // Assign via DOM property `srcdoc`, never interpolate into HTML string templates.
    if(spec.kind === "html"){
      frame.srcdoc = previewText;
    } else if(spec.kind === "md"){
      frame.srcdoc = buildMdDocHtml(previewText);
    } else if(spec.kind === "diff"){
      frame.srcdoc = buildDiffDocHtml(previewText);
    } else {
      frame.srcdoc = buildCodeDocHtml(previewText, spec.lang, fileFindings, state.showCodeFindings, state.showFixedFindingsOnCode);
    }
    slot.appendChild(frame);
  } else {
    let out = fullText;
    if(spec.kind === "json" && mode === "preview"){
      try { out = JSON.stringify(JSON.parse(fullText), null, 2); } catch(_) {}
    }
    const pre = document.createElement("pre");
    pre.className = "doc";
    pre.textContent = out.slice(0, _PREVIEW_LIMIT_TRIGGER);
    slot.appendChild(pre);
  }
}
function setDetailTab(tab){
  state.detailTab = tab;
  syncHash();
  renderDetailView();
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
  const stageRows = [
    { kind: "role", key: "requirement", label: "需求提取" },
    { kind: "gate", key: "confirm_design_scope", label: "① 范围确认" },
    { kind: "role", key: "design", label: "方案设计" },
    { kind: "gate", key: "confirm_design", label: "② 方案确认" },
    { kind: "role", key: "development", label: "编码自检" },
    { kind: "role", key: "code-review", label: "独立评审" },
    { kind: "gate", key: "confirm_code", label: "③ 代码确认" },
    { kind: "role", key: "delivery", label: "交付收尾" },
    { kind: "gate", key: "git_authorize", label: "④ 提交确认" }
  ];

  const rowsHtml = stageRows.map(sr => {
    if(sr.kind === "role"){
      const list = subRuns.filter(r => r.role === sr.key);
      if(!list.length){
        return `<tr style="opacity:.58"><td style="font-weight:500">${sr.label}</td><td class="num tnum">-</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td class="num"><span class="badge">未开始</span></td></tr>`;
      }
      let dur = 0, tok = 0, inT = 0, outT = 0, cacheT = 0;
      list.forEach(r => {
        if(r.duration_ms > 0) dur += r.duration_ms;
        else if(r.status === "in_flight" && r.started_at) dur += Math.max(0, nowMs - new Date(r.started_at).getTime());
        tok += r.total_tokens || 0; inT += r.input_tokens || 0; outT += r.output_tokens || 0; cacheT += r.cached_tokens || 0;
      });
      const last = list[list.length - 1];
      const badge = list.some(r => r.status === "in_flight") ? runStatusBadge("in_flight") : runStatusBadge(last.status);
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
        return `<tr style="opacity:.58"><td style="font-weight:500">${sr.label}</td><td class="num tnum">-</td><td class="num">-</td><td class="num">-</td><td class="num">-</td><td class="num"><span class="badge">未开始</span></td></tr>`;
      }
      let wMs = 0, pending = false;
      list.forEach(g => {
        if(g.wait_ms > 0) wMs += g.wait_ms;
        else if(g.status === "pending" && g.created_at){ pending = true; wMs += Math.max(0, nowMs - new Date(g.created_at).getTime()); }
      });
      const last = list[list.length - 1];
      const badge = pending ? `<span class="badge b-warn">等你确认</span>`
        : (last.decision === "approve" ? `<span class="badge b-ok">已通过</span>`
        : (last.decision === "reject" ? `<span class="badge b-err">已退回</span>`
        : `<span class="badge b-warn">${esc(DECISION_LABELS[last.decision]||last.status)}</span>`));
      return `<tr>
        <td style="font-weight:600">${sr.label}</td>
        <td class="num tnum">${list.length}</td>
        <td class="num tnum" style="color:var(--sub)">${wMs > 0 ? (pending?"已等 ":"等 ")+fmtDur(wMs) : "-"}</td>
        <td class="num" style="color:var(--sub)">-</td>
        <td class="num" style="color:var(--sub)">人工拍板节点</td>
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
      <td style="font-weight:600;color:var(--sub)">总指挥调度（全程）</td>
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
      : (r.status === "in_flight" && r.started_at ? `已跑 ${fmtDur(Math.max(0, nowMs - new Date(r.started_at).getTime()))}` : "-"));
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
    <div class="kpi-3">
      <div class="kpi" style="background:var(--content)">
        <div class="kpi-lbl">AI 执行耗时</div>
        <div class="kpi-val tnum">${tm.aiMs > 0 ? fmtDur(tm.aiMs) : "-"}</div>
        <div class="kpi-sub">${tm.aiHasLive ? "含进行中子任务 · " : ""}不含主对话跨度</div>
      </div>
      <div class="kpi" style="background:var(--content)">
        <div class="kpi-lbl">人工确认等待</div>
        <div class="kpi-val tnum">${tm.waitMs > 0 ? fmtDur(tm.waitMs) : "-"}</div>
        <div class="kpi-sub">${tm.waitHasLive ? "含当前待确认 · " : ""}共 ${gates.length} 次节点</div>
      </div>
      <div class="kpi" style="background:var(--content)">
        <div class="kpi-lbl">端到端总跨度</div>
        <div class="kpi-val tnum">${tm.spanMs > 0 ? fmtDur(tm.spanMs) : "-"}</div>
        <div class="kpi-sub">${track.status==="completed"?"创建至完成":(track.status==="cancelled"?"创建至末次执行":"创建至当前")}</div>
      </div>
    </div>

    <div style="display:flex;flex-direction:column;gap:10px">
      <div style="font-size:12px;font-weight:600;color:var(--sub)">分阶段耗时与消耗汇总</div>
      <div class="table-wrap"><table>
        <thead><tr><th>阶段</th><th class="num">轮次</th><th class="num">耗时</th><th class="num">Token</th><th class="num">输入 / 输出 / 缓存</th><th class="num">状态</th></tr></thead>
        <tbody>${rowsHtml}${orchRowHtml}</tbody>
      </table></div>
      <div style="font-size:12px;color:var(--sub)">注：各子阶段耗时与 Token 精确统计；总指挥调度为整条交付流主对话累计，暂不按阶段拆分。</div>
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
function renderDetailView(){
  const root = $("view-detail");
  const found = findTrack(state.selectedTrackId);
  if(!found){
    root.innerHTML = `<div class="empty">未找到该需求，请返回列表。</div>`; return;
  }
  const { story: s, track: t } = found;
  const sm = statusMeta(t);
  const curStep = STAGE_TO_STEP[t.current_stage] ?? 0;
  const isDone = t.status === "completed";
  const isCancel = t.status === "cancelled";

  // 5-Step Journey
  const journey = STEPS.map((st, idx) => {
    const done = isDone || idx < curStep;
    const cur = !isDone && !isCancel && idx === curStep;
    const isWarn = cur && !!t.pending_gate;
    const isErr = cur && t.status === "blocked";
    const cCls = done ? "done" : (isErr ? "err" : (isWarn ? "warn" : (cur ? "cur" : "")));
    const sub = done ? "已完成" : (cur ? (isErr ? "已暂停" : (isWarn ? "等你处理" : "进行中")) : st.owner);
    const line = idx < STEPS.length - 1 ? `<div class="jline ${done ? 'done' : ''}"></div>` : "";
    return `<div class="jstep"><div class="jnode">
      <div class="jcircle ${cCls} tnum">${done ? "✓" : idx + 1}</div>
      <div><div class="jlbl ${done||cur?'on':''}">${st.label}</div><div class="jsub">${sub}</div></div>
    </div>${line}</div>`;
  }).join("");

  // Hero Callout
  let callout = "";
  const allowed = canMutateTrack(t);
  if(t.status === "blocked"){
    callout = `<div class="callout err">
      <div><div class="callout-title" style="color:var(--err)">任务已自动暂停，等你排查</div><div class="callout-desc">${esc(t.blocked_reason || "连续失败达到上限，已暂停保护。")}</div></div>
      ${allowed ? `<button class="btn btn-err-solid" onclick="setDetailTab('confirm')">去处理</button>` : ""}
    </div>`;
  } else if(t.pending_gate && state.detailTab !== "confirm"){
    const pg = t.pending_gate;
    const qs = Array.isArray((pg.payload||{}).open_questions) ? pg.payload.open_questions : [];
    const openCnt = qs.filter(x => !String(x).includes("已关闭")).length;
    const sumLine = pg.summary ? esc(pg.summary) : `AI 已完成当前阶段工作并停在此处等你拍板${openCnt ? `（含 ${openCnt} 条待核对问题）` : ""}。`;
    callout = `<div class="callout warn">
      <div style="min-width:0;flex:1">
        <div class="callout-title">现在轮到你：${esc(GATE_LABELS[pg.gate_type] || "确认当前结果")}</div>
        <div class="callout-desc">${sumLine}</div>
      </div>
      ${allowed ? `<button class="btn btn-pri" data-act="detail-tab" data-tab="confirm">去查看并确认 →</button>` : `<span class="badge">仅负责人或管理员可确认</span>`}
    </div>`;
  } else if(t.status === "completed"){
    callout = `<div class="callout ok">
      <div class="callout-title" style="color:var(--ok)">已完成全部 5 个阶段并交付</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">${(t.mr_links||[]).map(mr => renderMrLink(mr, "btn btn-sm")).join("")}</div>
    </div>`;
  } else if(t.status === "cancelled"){
    callout = `<div class="callout" style="background:var(--content)"><div class="callout-desc" style="margin:0">该需求已作废取消，以下仅保留历史记录供回溯。</div></div>`;
  } else if(isDeferredCommit(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    const dg = t.last_deferred_gate || {};
    const reason = dg.comment ? `暂缓说明：${esc(dg.comment)}。` : "";
    callout = `<div class="callout" style="background:var(--content)">
      <div style="min-width:0;flex:1">
        <div class="callout-title">已暂缓提交（当前代码与交付进度已保留）</div>
        <div class="callout-desc">${reason}就绪后可点击右侧按钮重新开启提交授权，或在 OpenCode 发送 <code>${esc(resumeCmd)}</code> 继续。</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        ${allowed ? `<button class="btn btn-pri" onclick="reopenCommitGate()">恢复提交确认</button>` : ""}
        <button class="btn" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">复制指令</button>
      </div>
    </div>`;
  } else if(isAutoWaking(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    const wt = (t.auto_wake && t.auto_wake.session_title) ? `「${esc(t.auto_wake.session_title)}」` : "";
    const delivering = wakeStatusOf(t) === "delivering";
    callout = `<div class="callout ok" style="background:var(--pri-soft);border-color:color-mix(in srgb,var(--pri) 28%,transparent)">
      <div style="min-width:0;flex:1">
        <div class="callout-title" style="color:var(--pri)">${delivering ? `唤醒指令投递中${wt}…` : `已自动唤醒 OpenCode 会话${wt}`}</div>
        <div class="callout-desc">${delivering ? "正在等待本地 Bridge 确认投递结果（超过 15 秒未回执将自动转为手动续跑提示）。" : "本地 Bridge 已确认送达拍板意见，终端通常 2～5 秒内自动接手继续执行。"}</div>
      </div>
      <button class="btn btn-sm" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">备用指令</button>
    </div>`;
  } else if(isWakeFailed(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    const reason = (t.auto_wake && t.auto_wake.wake_error) ? String(t.auto_wake.wake_error) : "未能确认 OpenCode 会话收到唤醒指令";
    callout = `<div class="callout warn" style="border-color:var(--err-bd);background:var(--err-soft)">
      <div style="min-width:0;flex:1">
        <div class="callout-title" style="color:var(--err)">自动唤醒未送达</div>
        <div class="callout-desc">${esc(reason)}。请在 OpenCode 窗口手动发送 <code>${esc(resumeCmd)}</code> 即可拉取最新拍板并继续。</div>
      </div>
      <button class="btn btn-err" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">复制指令</button>
    </div>`;
  } else if(isWaitingResume(t)){
    const resumeCmd = `继续 ${s.story_key}`;
    callout = `<div class="callout warn">
      <div style="min-width:0;flex:1">
        <div class="callout-title">等待 OpenCode 终端接手</div>
        <div class="callout-desc">当前服务端暂无在途执行（状态已就绪）。若终端曾中断或按了 ESC，请在 OpenCode 窗口发送 <code>${esc(resumeCmd)}</code> 即可自动拉取最新意见并继续。</div>
      </div>
      <button class="btn" data-act="copy-resume" data-cmd="${esc(resumeCmd)}">复制指令</button>
    </div>`;
  }

  const lastWarns = state.lastWarningsByTrack[t.track_id] || [];
  if(lastWarns.length){
    callout = `<div class="callout warn" style="margin-bottom:10px">
      <div style="min-width:0;flex:1">
        <div class="callout-title">操作提示与跨端影响提醒</div>
        <div class="callout-desc" style="display:flex;flex-direction:column;gap:3px">${lastWarns.map(w => `<span>• ${esc(w)}</span>`).join("")}</div>
      </div>
      <button class="btn btn-sm" data-act="dismiss-warns" data-tid="${esc(t.track_id)}">知道了</button>
    </div>` + callout;
  }

  // Left Tabs Body
  const tr = state.traceData;
  const arts = state.artifactsData || [];
  const { docs: _docArts, receipts: _receiptArts } = splitAndSortArtifacts(arts);
  const docArtsCount = _docArts.length;
  let activeArt = null;
  let leftHtml = "";

  if(state.detailTab === "overview"){
    const pgPayload = (t.pending_gate && t.pending_gate.payload) || {};
    const pts = parseSummaryPoints(pgPayload.requirement_summary);
    const eventsOnly = tr ? (tr.timeline||[]).filter(it => it.kind === "event") : [];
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
      <summary><span><span class="chev">›</span> 底层工具调用日志（仅排查平台问题用 · ${toolCalls.length} 条）</span><span class="mono">默认折叠</span></summary>
      <div style="display:flex;flex-direction:column;gap:4px;max-height:300px;overflow:auto">
        ${toolCalls.map(it => `<div class="dbg-row">
          <span><b style="color:var(--fg)">${esc(it.title)}</b> · ${esc(ROLE_LABELS[it.actor]||it.actor)}${it.error_code ? ` · <span style="color:var(--err)">${esc(it.error_code)}</span>` : ""}${it.duration_ms!=null ? ` · ${it.duration_ms}ms` : ""}</span>
          <span class="tnum">${fmtTs(it.ts).slice(11)}</span>
        </div>`).join("")}
      </div>
    </details>` : "";

    leftHtml = `${summaryBlock}<div style="display:flex;flex-direction:column;gap:12px"><div style="font-size:12px;font-weight:600;color:var(--sub)">关键进展</div>${mileBlock}</div>${dbgBlock}`;
  } else if(state.detailTab === "confirm"){
    if(t.status === "blocked"){
      leftHtml = `<div style="display:flex;flex-direction:column;gap:14px">
        <div class="callout err" style="padding:14px 16px"><div><div class="callout-title" style="color:var(--err)">已自动暂停</div><div class="callout-desc">${esc(t.blocked_reason || "连续失败达到上限")}</div></div></div>
        ${allowed ? `<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;justify-content:space-between">
          <button class="btn btn-ok" onclick="submitResetBreaker()">解除暂停并恢复</button>
          <button class="btn btn-err-ghost" onclick="submitCancelStory()">作废该需求</button>
        </div>` : `<div class="empty">仅负责人 ${esc(t.owner_display_name||"")} 或管理员可操作。</div>`}
      </div>`;
    } else if(t.pending_gate){
      const pg = t.pending_gate;
      if(!allowed){
        leftHtml = `<div class="empty">该需求归属 <b>${esc(t.owner_display_name||t.owner_username)}</b>，仅负责人或管理员可执行确认。</div>`;
      } else {
        const isScope = pg.gate_type === "confirm_design_scope";
        const isCode = pg.gate_type === "confirm_code";
        const payload = pg.payload || {};
        const rawVerdict = String(payload.review_conclusion || payload.review_verdict || "").trim();
        const reviewPassed = ["评审通过", "approved", "passed"].includes(rawVerdict.toLowerCase());
        const tweakAllowed = typeof payload.tweak_allowed === "boolean" ? payload.tweak_allowed : false;
        const defaultReposList = Array.isArray(payload.change_repos) && payload.change_repos.length ? payload.change_repos : (t.change_repos || []);
        const defaultRepos = defaultReposList.join(", ");
        const regRepos = Array.isArray(s.project_repos) ? s.project_repos : [];
        const defaultNotes = String(payload.scope_notes || "");
        const qs = Array.isArray(payload.open_questions) ? payload.open_questions : [];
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
            <div style="font-size:12px;font-weight:600">核心改动与核实要点</div>
            <ul style="margin:0;padding-left:18px;display:flex;flex-direction:column;gap:5px;font-size:12px;line-height:1.6">${hl.map(x => `<li>${esc(x)}</li>`).join("")}</ul>
          </div>`);
        }

        if(isScope && payload.requirement_summary){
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
        if(chFiles.length){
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
        if(isScope) tryDocLink("01-requirement/req.md", "查看需求说明书");
        tryDocLink(payload.design_doc || "02-design/design.md", "查看技术设计方案");
        if(payload.review_report) tryDocLink(payload.review_report, "查看独立代码评审报告");
        if(docLinks.length){
          ctxBlocks.push(`<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center"><span style="font-size:12px;color:var(--sub)">关联文档：</span>${docLinks.join("")}</div>`);
        }

        // Generic fallback for any extra meaningful keys (commit msg, env vars, api diff, notes, options, etc.)
        const handledKeys = new Set([
          "phase","story_key","external_source","external_ref","directory_manifest_sha256","payload_sha256",
          "code_tree_sha","artifacts","change_repos","reference_repos","scope_notes","requirement_summary",
          "revision_note","open_questions","review_conclusion","review_verdict","tweak_allowed","lint","compile","commit_push",
          "highlights","issues","changed_files","design_doc","review_report","target_branch","confirmed_options","figma_url","choices",
          "is_review_stale","reviewed_diff_sha256","current_diff_sha256","scope_gaps","test_analysis_summary"
        ]);
        const extraRows = Object.entries(payload).filter(([k,v]) => !handledKeys.has(k) && v !== null && v !== undefined && v !== "");
        if(extraRows.length){
          ctxBlocks.push(`<div style="border:1px solid var(--bd-soft);border-radius:10px;padding:10px 12px;background:var(--content);display:flex;flex-direction:column;gap:6px;font-size:12px">
            <div style="font-weight:600;color:var(--sub)">更多待核对信息</div>
            ${extraRows.map(([k,v]) => `<div class="kv-row"><span class="kv-k mono">${esc(k)}</span><span class="kv-v" style="max-width:75%">${esc(typeof v === "string" ? v : JSON.stringify(v))}</span></div>`).join("")}
          </div>`);
        }

        const gateHint = isScope
          ? "确认通过后将锁定原始 req.md 并进入「方案设计」。修改仓库会先重算确认快照再提交。"
          : (isCode ? "确认通过后将进入「交付与提交」；若评审已通过，可选择「轻量微调」免重跑评审。"
          : (pg.gate_type === "git_authorize" ? "确认通过后将执行最终提交、推送及创建 PR/MR。" : "确认通过后将自动推进至下一阶段。"));

        const choices = Array.isArray(payload.choices)
          ? payload.choices.filter(c => c && typeof c === "object" && c.label && ["approve","tweak","reject","defer","cancel"].includes(String(c.decision||"").toLowerCase()))
          : [];
        const choicesHtml = choices.length ? `
          <div style="display:flex;flex-direction:column;gap:8px">
            <div style="font-size:12px;font-weight:600">可选处置方案（与终端实时同步）</div>
            <div style="display:flex;flex-direction:column;gap:8px" id="cf-choices">
              ${choices.map((c, ci) => {
                const dec = String(c.decision).toLowerCase();
                const decLbl = dec==="approve"?"通过":(dec==="tweak"?"微调":(dec==="defer"?"暂缓":(dec==="reject"?"退回":"作废")));
                const decCls = dec==="approve"?"b-ok":(dec==="reject"?"b-err":(dec==="cancel"||dec==="defer"?"":"b-warn"));
                return `<button type="button" class="art-item" style="flex-direction:row;align-items:flex-start;justify-content:space-between;gap:10px" data-act="apply-choice" data-idx="${ci}">
                  <div style="display:flex;flex-direction:column;gap:2px;min-width:0;flex:1">
                    <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
                      <span class="badge badge-sq ${decCls}">${ci+1} · ${decLbl}</span>
                      <span style="font-weight:600;color:var(--fg)">${esc(c.label)}</span>
                    </div>
                    ${c.description ? `<div style="font-size:12px;color:var(--sub);line-height:1.45">${esc(c.description)}</div>` : ""}
                  </div>
                  <span class="btn btn-sm ${dec==='approve'?'btn-pri':(dec==='cancel'?'btn-err':'')}" style="pointer-events:none">执行</span>
                </button>`;
              }).join("")}
            </div>
          </div>` : "";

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
          const badgeCls = st==="completed"
            ? (conc==="MISMATCH"?"b-err":(conc==="MATCH"&&!taSum.is_stale?"b-ok":"b-warn"))
            : (st==="failed"?"b-err":"");
          const stLabel = st==="completed"
            ? (taSum.is_stale ? `已过期 (${conc||"需重跑"})` : (conc==="MATCH"?"静态符合":(conc==="MISMATCH"?"存在明确偏差":(conc==="NEEDS_CONFIRMATION"?"存在待确认项":"存在未验证项"))))
            : (st==="skipped"?"本轮已跳过":(st==="failed"?"执行失败":(st==="running"?"分析进行中":"未执行")));
          const linkBtns = [];
          if(taSum.report_artifact_id){
            linkBtns.push(`<a class="btn btn-sm" href="/api/v1/artifacts/${encodeURIComponent(taSum.report_artifact_id)}/raw" target="_blank" rel="noopener">查看测试分析报告</a>`);
          }
          if(taSum.cases_artifact_id){
            linkBtns.push(`<a class="btn btn-sm" href="/api/v1/artifacts/${encodeURIComponent(taSum.cases_artifact_id)}/raw" target="_blank" rel="noopener">查看测试用例清单</a>`);
          }
          testSummaryHtml = `<div style="border:1px solid var(--bd);border-radius:12px;padding:12px 14px;background:var(--card);display:flex;flex-direction:column;gap:8px">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
                <span style="font-size:13px;font-weight:600">独立测试分析</span>
                <span class="badge ${badgeCls}">${esc(stLabel)}</span>
                ${taSum.depth ? `<span class="badge">深度: ${esc(taSum.depth)}</span>` : ""}
                <span style="font-size:12px;color:var(--sub)">静态分析，实际执行 0 条</span>
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap">
                ${linkBtns.join("")}
                <button type="button" class="btn btn-sm" onclick="rerunTestAnalysis('${esc(t.track_id)}', ${Number(t.version||0)}, this)">重跑测试分析</button>
              </div>
            </div>
            ${taSum.decision_reason ? `<div style="font-size:12px;color:var(--sub)">策略依据：${esc(taSum.decision_reason)}</div>` : ""}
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
          ? `<div style="display:flex;align-items:center;gap:6px;margin-top:4px;font-size:12px;color:var(--ok)"><span class="badge b-ok">自动唤醒已连接</span><span>${wakeInfo.session_title ? `会话「${esc(wakeInfo.session_title)}」· ` : ""}拍板后将自动在终端续跑，无需切回输入</span></div>`
          : `<div style="display:flex;align-items:center;gap:6px;margin-top:4px;font-size:12px;color:var(--sub)"><span class="badge">未连自动唤醒</span><span>未检测到新版 Bridge 监听（如刚更新请执行 <code>opencode reload</code>）；拍板后如终端未动，可复制「继续」指令恢复</span></div>`;
        leftHtml = `<div style="display:flex;flex-direction:column;gap:16px">
          <div class="callout warn" style="padding:14px 16px;flex-direction:column;align-items:flex-start;gap:4px">
            <div class="callout-title">${esc(GATE_LABELS[pg.gate_type] || "待确认")}</div>
            ${pg.summary ? `<div style="font-size:13px;color:var(--fg);font-weight:500;line-height:1.5">${esc(pg.summary)}</div>` : ""}
            <div class="callout-desc" style="margin:0">${gateHint}</div>
            ${wakeChipHtml}
          </div>
          ${staleWarnHtml}
          ${scopeGapsHtml}
          ${testSummaryHtml}

          ${ctxBlocks.length ? `<div style="display:flex;flex-direction:column;gap:14px;padding:14px 16px;border:1px solid var(--bd);border-radius:12px;background:var(--card)">${ctxBlocks.join("")}</div>` : ""}

          ${choicesHtml}

          ${isScope ? `
            <div><label class="field-lbl" for="cf-repos">拟修改仓库（必填${regRepos.length?"，从项目登记清单勾选":"，英文逗号分隔"}）</label>
              ${repoPickerHtml}</div>
            <div><label class="field-lbl" for="cf-notes">本端范围裁剪与补充口径（不会改动原始 req.md）</label>
              <textarea id="cf-notes" rows="3" placeholder="例如：公告不改、只做提交拦截、人社失败返回 null…">${esc(defaultNotes)}</textarea></div>
            ${reqLocked ? `<label class="chk" style="color:var(--warn)"><input type="checkbox" id="cf-unlock-req"> 退回时同时解锁共享需求原文 <code>req.md</code> 重提（会影响同需求其他端）</label>` : ""}
          ` : `<div><label class="field-lbl" for="cf-notes">你的确认意见（退回或微调时必填）</label>
            <textarea id="cf-notes" rows="3" placeholder="例如：同意进入提交 / 某处逻辑请按某某调整…"></textarea></div>`}
          ${qs.length ? `<div style="display:flex;flex-direction:column;gap:8px">
            <div style="font-size:12px;font-weight:600">AI 标记的待确认问题（${qs.filter(q => !String(q).includes("已关闭")).length} 条未闭环）</div>
            <div class="q-list">${qs.map(q => {
              const sQ = String(q);
              const m = sQ.match(/^(Q-\d+)\s*(.*)$/i);
              const code = m ? m[1] : "•";
              const body = m ? m[2] : sQ;
              const resolved = sQ.includes("已关闭");
              return `<div class="q-item ${resolved?'done':''}"><span class="badge badge-sq ${resolved?'b-ok':'b-warn'} mono">${esc(code)}</span><span>${esc(body)}</span></div>`;
            }).join("")}</div>
          </div>` : ""}
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding-top:14px;border-top:1px solid var(--bd-soft)">
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              <button class="btn btn-pri" onclick="submitGateDecision('approve', this)">${isScope ? "确认通过，进入方案设计" : (isCode ? "确认通过，进入提交与交付" : "确认通过")}</button>
              ${isCode && tweakAllowed ? `<button class="btn" onclick="submitGateDecision('tweak', this)">轻量微调（免重评）</button>` : ""}
              ${pg.gate_type === "git_authorize" ? `<button class="btn" onclick="submitGateDecision('defer', this)">暂缓提交（保留进度）</button>` : ""}
              <button class="btn" onclick="submitGateDecision('reject', this)">${isScope ? "退回重新提取" : (pg.gate_type === "git_authorize" ? "退回重出交付" : "退回修改")}</button>
            </div>
            <button class="btn btn-err-ghost" onclick="submitCancelStory()">作废该需求</button>
          </div>
        </div>`;
      }
    } else {
      const gates = (tr && tr.gates) || [];
      leftHtml = gates.length ? `<div class="table-wrap"><table><thead><tr><th>确认节点</th><th>结果</th><th>渠道</th><th class="num">等待</th><th>意见</th></tr></thead><tbody>
        ${gates.map(g => `<tr><td>${esc(GATE_SHORT[g.gate_type]||g.gate_type)}</td><td><span class="badge ${g.decision==="approve"?"b-ok":(g.decision==="reject"?"b-err":"b-warn")}">${esc(DECISION_LABELS[g.decision]||g.decision||g.status)}</span></td><td>${g.channel==="web"?"网页端":(g.channel==="terminal"?"终端":esc(g.channel||"-"))}</td><td class="num tnum">${fmtDur(g.wait_ms)}</td><td style="color:var(--sub)">${esc(g.comment||g.summary||"-")}</td></tr>`).join("")}
      </tbody></table></div>` : `<div class="empty">当前没有待你确认的事项。</div>`;
    }
  } else if(state.detailTab === "artifacts"){
    if(!_docArts.length){
      leftHtml = `<div style="padding:28px 20px"><div class="empty">当前尚无已同步的研发文档产物（系统内部执行回执已自动过滤）。</div></div>`;
    } else {
      activeArt = resolveActiveArtifact(_docArts);
      const curMeta = artifactMeta(activeArt, s);
      // Disambiguate duplicate Chinese titles within the same list (e.g. multiple SQL scripts)
      const nameTotals = {};
      _docArts.forEach(a => { const n = artifactMeta(a, s).name; nameTotals[n] = (nameTotals[n] || 0) + 1; });
      const nameSeq = {};
      const displayTitleOf = a => {
        const n = artifactMeta(a, s).name;
        if((nameTotals[n] || 0) <= 1) return n;
        nameSeq[n] = (nameSeq[n] || 0) + 1;
        return `${n}（${nameSeq[n]}）`;
      };
      const titleById = {};
      _docArts.forEach(a => { titleById[a.artifact_id] = displayTitleOf(a); });

      const stagesDef = [
        [1, "一", "需求基线"],
        [2, "二", "方案设计"],
        [3, "三", "代码评审"],
        [4, "四", "交付产物"],
        [5, "五", "其他文档"]
      ];
      const stageGroupsHtml = stagesDef.map(([stNum, cnIdx, stLbl]) => {
        const grpList = _docArts.filter(a => artifactMeta(a, s).stage === stNum);
        if(!grpList.length) return "";
        return `<div class="stage-grp">
          <div class="stage-hdr">
            <span><span class="stage-num">${cnIdx}</span>${stLbl}</span>
            <span class="tnum">${grpList.length}</span>
          </div>
          ${grpList.map(a => {
            const am = artifactMeta(a, s);
            const isAct = activeArt && a.artifact_id === activeArt.artifact_id;
            const dTitle = titleById[a.artifact_id] || am.name;
            return `<button type="button" class="doc-item ${isAct?'active':''}" data-act="pick-art" data-aid="${esc(a.artifact_id)}">
              <div class="doc-item-top">
                <span class="doc-item-title">${esc(dTitle)}</span>
                ${am.badge ? `<span class="badge badge-sq ${am.cls}">${esc(am.badge)}</span>` : ""}
              </div>
              <div class="doc-item-sub">
                <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(am.shortDesc)}</span>
                <span class="tnum" style="flex-shrink:0">${a.size_bytes != null ? fmtBytes(a.size_bytes) : ""}</span>
              </div>
            </button>`;
          }).join("")}
        </div>`;
      }).join("");

      const activeTitle = titleById[activeArt.artifact_id] || curMeta.name;
      leftHtml = `<div class="art-studio">
        <aside class="art-nav" aria-label="文档阶段目录">${stageGroupsHtml}</aside>
        <div class="art-main">
          <div class="art-header">
            <div>
              <h3 class="art-cn-title">
                <span>${esc(activeTitle)}</span>
                ${curMeta.badge ? `<span class="badge ${curMeta.cls}">${esc(curMeta.badge)}</span>` : ""}
              </h3>
              <div id="art-head-meta" class="art-meta-line tnum">归属：${esc(curMeta.scope)} · 第 ${activeArt.version} 版${activeArt.size_bytes != null ? " · 大小 " + fmtBytes(activeArt.size_bytes) : ""}</div>
            </div>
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
    leftHtml = fs.length ? `<div class="table-wrap"><table><thead><tr><th>规则</th><th>状态</th><th>位置</th><th>说明 / 豁免理由</th></tr></thead><tbody>
      ${fs.map(f => `<tr><td class="mono">${esc(f.rule_code)}</td><td><span class="badge ${f.status==="exempted"?"b-warn":(f.status==="fixed"?"b-ok":"b-err")}">${f.status==="exempted"?"已豁免":(f.status==="fixed"?"已修复":"待修复")}</span></td><td class="mono" style="color:var(--sub)">${esc(f.file_path)}:${f.line_no||"-"}</td><td>${esc(f.exemption_reason||f.message)}</td></tr>`).join("")}
    </tbody></table></div>` : `<div class="empty">进入「编码自检」阶段后，这里会自动展示代码规范扫描结果。</div>`;
  }

  // Right Sticky Rail (compact summary — full per-stage & per-run details live in `耗时与消耗` tab!)
  const tm = computeTrackTiming(t, tr);
  const { subRuns, orchRuns } = tm;
  const subTot = subRuns.reduce((a, r) => a + (r.total_tokens||0), 0);
  const subIn = subRuns.reduce((a, r) => a + (r.input_tokens||0), 0);
  const subOut = subRuns.reduce((a, r) => a + (r.output_tokens||0), 0);
  const subCache = subRuns.reduce((a, r) => a + (r.cached_tokens||0), 0);
  const orchTot = orchRuns.reduce((a, r) => a + (r.total_tokens||0), 0);
  const orchIn = orchRuns.reduce((a, r) => a + (r.input_tokens||0), 0);
  const orchOut = orchRuns.reduce((a, r) => a + (r.output_tokens||0), 0);
  const orchCache = orchRuns.reduce((a, r) => a + (r.cached_tokens||0), 0);
  const grandTot = tr ? (subTot + orchTot) : (t.total_tokens || 0);
  const orchModel = orchRuns.length ? orchRuns[orchRuns.length - 1].model_name : "";
  const orchHit = (orchIn + orchCache) > 0 ? Math.round((orchCache / (orchIn + orchCache)) * 100) : 0;

  const tabs = [
    { k: "overview",  lbl: "进展总览" },
    { k: "confirm",   lbl: t.pending_gate ? (GATE_SHORT[t.pending_gate.gate_type] || "待确认") : (t.status==="blocked"?"暂停处理":"确认记录"), dot: !!t.pending_gate || t.status==="blocked" },
    { k: "artifacts", lbl: `文档与产物${docArtsCount ? ` (${docArtsCount})` : ""}` },
    { k: "findings",  lbl: "规范检查" },
    { k: "metrics",   lbl: "耗时与消耗" }
  ];
  const isArtFull = state.detailTab === "artifacts";

  const actionable = getMyActionableList();
  const actIdx = actionable.findIndex(x => x.t.track_id === t.track_id);
  const prevAct = actIdx > 0 ? actionable[actIdx - 1] : null;
  const nextAct = actIdx >= 0 && actIdx < actionable.length - 1 ? actionable[actIdx + 1] : null;
  const reviewBarHtml = actionable.length > 0 ? `
    <div class="review-nav">
      <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
        <button class="rn-btn" data-act="switch-view" data-view="${esc(state.prevView||'my')}">← 返回${state.prevView==='team'?'团队看板':'我的需求'}</button>
        <span style="font-size:12px;color:var(--feature-sub)">连续复核队列：${actIdx >= 0 ? `第 <b>${actIdx + 1}</b> / ${actionable.length} 条待你处理` : `当前查看历史或运行中需求（另有 ${actionable.length} 条待你处理）`}</span>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        ${actIdx >= 0 ? `
          <button class="rn-btn" ${prevAct ? `data-act="open-detail" data-tid="${esc(prevAct.t.track_id)}" data-tab="confirm"` : "disabled"}>← 上一条待确认</button>
          <button class="rn-btn" ${nextAct ? `data-act="open-detail" data-tid="${esc(nextAct.t.track_id)}" data-tab="confirm"` : "disabled"}>下一条待确认 →</button>
        ` : `<button class="rn-btn" data-act="open-detail" data-tid="${esc(actionable[0].t.track_id)}" data-tab="confirm">跳转待我确认 →</button>`}
      </div>
    </div>` : "";

  root.innerHTML = `
    ${reviewBarHtml}
    <div class="detail-head">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <span class="badge ${sm.cls}"><span class="dot" style="background:${sm.dot}"></span>${esc(sm.label)}</span>
        <span class="badge badge-sq">${sideLabel(t)}</span>
        <span style="font-size:12px;color:var(--sub)">${esc(srcText(s))}</span>
      </div>
      <h2 class="detail-title">${esc(s.title)}</h2>
    </div>

    <div class="journey-card"><div class="journey">${journey}</div></div>
    ${callout}

    <div class="detail-grid">
      <div class="${isArtFull ? 'span-12' : 'span-8'} detail-main">
        <div class="tabs" style="justify-content:space-between;align-items:center">
          <div style="display:flex;gap:22px">
            ${tabs.map(tb => `<button class="tab-btn ${state.detailTab===tb.k?'active':''}" data-act="detail-tab" data-tab="${esc(tb.k)}">
              <span>${tb.lbl}</span>${tb.dot ? `<span class="dot" style="background:${t.status==='blocked'?'var(--err)':'var(--warn)'}"></span>` : ""}
            </button>`).join("")}
          </div>
          ${isArtFull ? `<span style="font-size:12px;color:var(--ok);white-space:nowrap">● 已展开全宽沉浸阅读</span>` : ""}
        </div>
        <div class="tab-body ${isArtFull ? 'flush' : ''}">${leftHtml}</div>
      </div>

      ${isArtFull ? "" : `<div class="span-4 rail">
        <div class="card" style="display:flex;flex-direction:column;gap:12px">
          <div style="font-size:12px;font-weight:600;color:var(--fg)">基本信息</div>
          <div class="kv-row"><span class="kv-k">负责人</span><span class="kv-v" style="font-weight:500">${esc(t.owner_display_name||t.owner_username)}</span></div>
          <div class="kv-row"><span class="kv-k">交付端</span><span class="kv-v">${sideLabel(t)}（${esc(t.stack_profile||"-")}）</span></div>
          <div class="kv-row"><span class="kv-k">拟改仓库</span><span class="kv-v mono">${(t.change_repos||[]).length ? esc(t.change_repos.join(", ")) : `<span style="color:var(--warn)">待确认指定</span>`}</span></div>
          <div class="kv-row"><span class="kv-k">需求来源</span><span class="kv-v">${esc(srcText(s))}</span></div>
          <div class="kv-row"><span class="kv-k">最近更新</span><span class="kv-v tnum">${esc(fmtShortTs(s.updated_at))}</span></div>
          ${(t.mr_links||[]).length ? `<div class="kv-row"><span class="kv-k">代码合并</span><span class="kv-v" style="display:flex;gap:6px;flex-wrap:wrap;justify-content:flex-end">${t.mr_links.map(mr => renderMrLink(mr, "btn btn-sm")).join("")}</span></div>` : ""}
        </div>

        <div class="card" style="display:flex;flex-direction:column;gap:14px">
          <div style="display:flex;justify-content:space-between;align-items:baseline;gap:8px">
            <span style="font-size:12px;font-weight:600">AI 消耗明细</span>
            <span class="tnum" style="font-size:16px;font-weight:700">${fmtTok(grandTot)} tok</span>
          </div>
          ${!tr ? `<div style="font-size:12px;color:var(--sub)">加载中…</div>` : `
            <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;padding-bottom:12px;border-bottom:1px solid var(--bd-soft)">
              <div><div style="font-size:12px;color:var(--sub)">AI 执行</div><div class="tnum" style="font-size:13px;font-weight:700;margin-top:2px">${tm.aiMs>0?fmtDur(tm.aiMs):"-"}</div></div>
              <div><div style="font-size:12px;color:var(--sub)">等你确认</div><div class="tnum" style="font-size:13px;font-weight:700;margin-top:2px">${tm.waitMs>0?fmtDur(tm.waitMs):"-"}</div></div>
              <div><div style="font-size:12px;color:var(--sub)">总跨度</div><div class="tnum" style="font-size:13px;font-weight:700;margin-top:2px">${tm.spanMs>0?fmtDur(tm.spanMs):"-"}</div></div>
            </div>
            <div style="display:flex;flex-direction:column;gap:8px;padding-bottom:12px;border-bottom:1px solid var(--bd-soft)">
              <div style="display:flex;justify-content:space-between;font-size:12px">
                <span style="font-weight:500">具体干活（子任务 · ${subRuns.length} 次）</span>
                <span class="tnum" style="font-weight:600">${fmtTok(subTot)}</span>
              </div>
              ${subRuns.length ? renderMiniBar(subIn, subOut, subCache) : ""}
            </div>
            ${orchRuns.length ? `
              <div style="display:flex;flex-direction:column;gap:8px;padding-bottom:12px;border-bottom:1px solid var(--bd-soft)">
                <div style="display:flex;justify-content:space-between;font-size:12px">
                  <span style="font-weight:500">总指挥调度（主对话累计）</span>
                  <span class="tnum" style="font-weight:600">${fmtTok(orchTot)}</span>
                </div>
                ${renderMiniBar(orchIn, orchOut, orchCache)}
                <div style="font-size:12px;color:var(--sub);line-height:1.5">${esc(orchModel.split("/").pop() || orchModel)} · 缓存命中约 ${orchHit}%</div>
              </div>` : ""}
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
              <div class="legend">
                <span><span class="lg-dot" style="background:var(--c1)"></span>输入</span>
                <span><span class="lg-dot" style="background:var(--c2)"></span>输出</span>
                <span><span class="lg-dot" style="background:var(--c3)"></span>缓存</span>
              </div>
              ${state.detailTab !== "metrics" ? `<button class="btn-link" style="color:var(--pri);font-weight:500" onclick="setDetailTab('metrics')">查看分阶段明细 →</button>` : ""}
            </div>
          `}
        </div>
      </div>`}
    </div>
  `;
  if(state.detailTab === "artifacts" && activeArt){
    mountArtifactPreview(s, t, tr, activeArt);
  }
}

/* ===== CONFIRMATION ACTIONS ===== */
async function applyGateChoice(idx){
  const found = findTrack(state.selectedTrackId);
  if(!found || !found.track.pending_gate) return;
  const raw = (found.track.pending_gate.payload || {}).choices;
  const list = Array.isArray(raw) ? raw.filter(c => c && typeof c === "object" && c.label && ["approve","tweak","reject","defer","cancel"].includes(String(c.decision||"").toLowerCase())) : [];
  const ch = list[idx]; if(!ch) return;
  const dec = String(ch.decision).toLowerCase();
  if(dec === "cancel"){ await submitCancelStory(); return; }
  const ta = $("cf-notes");
  if(ta && !ta.value.trim() && ch.comment) ta.value = String(ch.comment);
  if((dec === "reject" || dec === "tweak") && ta && !ta.value.trim()){
    ta.value = String(ch.label || "");
  }
  await submitGateDecision(dec);
}
async function rerunTestAnalysis(trackId, expectedVersion, btn){
  if(!confirm("确认重新执行本 Track 的独立测试分析？待处理的确认点③将被置为过期并在分析完成后重新发起。")) return;
  if(btn) btn.disabled = true;
  try{
    const res = await fetch(`/api/v1/tracks/${encodeURIComponent(trackId)}/test-analysis/action`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "rerun", expected_version: expectedVersion, policy: "full", reason: "看板发起重新测试分析" })
    });
    const j = await res.json();
    if(!res.ok || !j.ok){ alert(j.message || "发起重跑失败"); return; }
    location.reload();
  }catch(e){ alert("请求失败: " + e); }
  finally{ if(btn) btn.disabled = false; }
}
async function submitGateDecision(decision, btn=null){
  const found = findTrack(state.selectedTrackId);
  if(!found || !found.track.pending_gate) return;
  let pg = found.track.pending_gate;
  const notes = ($("cf-notes")?.value || "").trim();
  if((decision === "reject" || decision === "tweak") && !notes){
    toast("退回或微调时必须填写具体意见", "err");
    $("cf-notes")?.focus();
    return;
  }
  await withBtnLoading(btn, async () => {
    const options = {};
    if(pg.gate_type === "confirm_design_scope" && decision === "approve"){
      const chkBox = $("cf-repos-checks");
      const repos = chkBox
        ? [...chkBox.querySelectorAll("input[data-repo-chk]:checked")].map(el => el.dataset.repoChk).filter(Boolean)
        : ($("cf-repos")?.value || "").split(",").map(s => s.trim()).filter(Boolean);
      if(!repos.length){ toast("请至少选择或填写 1 个拟修改仓库名", "err"); return; }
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
        await reloadDetail();
        return;
      }
      toast("操作失败：" + r.message, "err"); return;
    }
    if(Array.isArray(r.data.warnings) && r.data.warnings.length){
      state.lastWarningsByTrack[found.track.track_id] = r.data.warnings.map(String);
      toast(r.data.warnings.join("；"), "err");
    } else {
      delete state.lastWarningsByTrack[found.track.track_id];
    }
    if(decision === "defer"){
      toast("已暂缓提交，当前代码与交付进度已保留", "ok");
    } else if(r.data.auto_wake_active){
      const wt = r.data.auto_wake_session_title ? `「${r.data.auto_wake_session_title}」` : "";
      toast(`已确认，正在向 OpenCode 会话${wt}投递唤醒指令…`, "ok");
      setTimeout(() => { if(state.view === "detail"){ refreshAll(false); reloadDetail(); } }, 3500);
      setTimeout(() => { if(state.view === "detail"){ refreshAll(false); reloadDetail(); } }, 16500);
    } else if(!(Array.isArray(r.data.warnings) && r.data.warnings.length)) {
      toast(`已推进至 ${STAGE_TEXT[r.data.next_stage] || r.data.next_stage}`, "ok");
    }
    state.detailTab = "overview";
    syncHash();
    await refreshAll(false);
    await reloadDetail();
  });
}
async function reopenCommitGate(btn=null){
  const found = findTrack(state.selectedTrackId); if(!found) return;
  await withBtnLoading(btn, async () => {
    const r = await api(`/api/v1/tracks/${found.track.track_id}/reopen-commit-gate`, { method: "POST" });
    if(!r.ok){ toast("恢复提交确认失败：" + r.message, "err"); return; }
    toast("已重新开启提交授权确认", "ok");
    state.detailTab = "confirm";
    syncHash();
    await refreshAll(false);
    await reloadDetail();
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
    toast("已解除暂停并恢复", "ok");
    state.detailTab = "overview";
    syncHash();
    await refreshAll(false);
    await reloadDetail();
  });
}
async function submitCancelStory(){
  const found = findTrack(state.selectedTrackId); if(!found) return;
  const { story, track } = found;
  openConfirmModal({
    title: `作废需求 ${story.story_key}？`,
    desc: "作废后该需求将移出待办与活跃看板，历史 Token 消耗和确认记录仍会保留用于复盘统计。",
    warn: "作废后不可直接恢复，请确认不再需要继续推进当前交付流。",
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
async function loadMetricsOnly(){
  const r = await api("/api/v1/metrics/overview" + metricsQS());
  if(r.ok){
    state.metrics = r.data; updateNavBadges();
    if(state.view === "efficiency") renderEfficiency();
    if(state.view === "monitor") renderMonitor();
  }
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
      <span>选中日期 <b>${esc(sel.iso_date || sel.date)}</b>：新建交付流 <b>${sel.tracks||0} 条</b> · 完成 <b>${sel.completed||0} 条</b> · 消耗 <b>${fmtTok(sel.tokens||0)} tok</b></span>
      <button class="btn btn-sm" onclick="switchView('team')">去团队看板看明细 →</button>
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
  const scopeTitle = activeOrg ? activeOrg.name : "全团队全部组织";
  $("eff-hero").innerHTML = `
    <div class="feature-card span-4">
      <div>
        <div class="f-lbl">${esc(scopeTitle)} · 周期交付产出</div>
        <div style="display:flex;align-items:baseline;gap:10px;margin-top:6px">
          <span class="f-val tnum">${d.completed_tracks}</span>
          <span class="f-sub">已完成 / 共 ${d.total_tracks} 条交付流（${d.total_stories} Story）</span>
        </div>
      </div>
      <div class="f-div"></div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:12px">
        <div>
          <div class="f-lbl">一次评审通过率</div>
          <div class="tnum" style="font-size:20px;font-weight:700;margin-top:2px">${d.first_pass_rate!==null ? fmtPct(d.first_pass_rate) : "-"}</div>
        </div>
        <div>
          <div class="f-lbl">Prompt 缓存命中</div>
          <div class="tnum" style="font-size:20px;font-weight:700;margin-top:2px">${fmtPct(d.cache_hit_rate)}</div>
        </div>
        <div>
          <div class="f-lbl">累计消耗总 Token</div>
          <div class="tnum mono" style="font-size:15px;font-weight:600;margin-top:2px">${fmtTok(d.total_tokens)}</div>
          <div class="f-lbl" style="margin-top:1px">单流均 ${fmtTok(avgPerTrack)}</div>
        </div>
        <div>
          <div class="f-lbl">规范人工豁免</div>
          <div class="tnum" style="font-size:15px;font-weight:600;margin-top:2px">${d.exempted_findings} 处</div>
          <div class="f-lbl" style="margin-top:1px">在途 ${d.active_tracks} 条</div>
        </div>
      </div>
    </div>
    <div class="card span-8" style="display:flex;flex-direction:column;justify-content:space-between">
      <div class="sec-hdr" style="margin-bottom:8px">
        <div>
          <h2 class="sec-title">每日研发走势与周期均线</h2>
          <p class="sec-sub">实线为每日实测，虚线为周期日均；点击任意节点查看当日产出与消耗</p>
        </div>
        <div class="seg" role="group" aria-label="趋势图指标切换">
          <button class="pill ${state.effTrendMetric==='tracks'?'active':''}" onclick="state.effTrendMetric='tracks';renderEfficiency()">交付流（条）</button>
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
  $("eff-orgs-table").innerHTML = orgsSum.length ? `<table><thead><tr><th>组织名称</th><th class="num">人数</th>${sortTh("total_tracks","交付流")}${sortTh("first_pass_rate","一次通过率")}${sortTh("total_tokens","总 Token")}${sortTh("avg_ai_duration_ms","均 AI 耗时")}<th class="num">筛选</th></tr></thead><tbody>
    ${orgsSum.map(o => {
      const act = state.metricsOrgId === o.org_id;
      return `<tr class="drill-row ${act?'active-row':''}" tabindex="0" onclick="state.metricsOrgId=(state.metricsOrgId==='${esc(o.org_id)}'?'':'${esc(o.org_id)}');syncMetricsOrgSelect();syncHash();loadMetricsOnly()" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();state.metricsOrgId=(state.metricsOrgId==='${esc(o.org_id)}'?'':'${esc(o.org_id)}');syncMetricsOrgSelect();syncHash();loadMetricsOnly();}">
        <td><div style="font-weight:600">${esc(o.org_name)}</div><div style="color:var(--sub);font-size:12px">${esc(o.org_path)}</div></td>
        <td class="num tnum">${o.active_members}</td>
        <td class="num tnum"><b>${o.total_tracks}</b> <span style="color:var(--sub)">(${o.completed_tracks}完)</span></td>
        <td class="num tnum">${o.first_pass_rate!==null ? fmtPct(o.first_pass_rate) : "-"}</td>
        <td class="num mono tnum">${fmtTok(o.total_tokens)}</td>
        <td class="num tnum">${o.avg_ai_duration_ms ? fmtDur(o.avg_ai_duration_ms) : "-"}</td>
        <td class="num"><span class="drill-ind">${act ? "✓ 已聚焦" : "筛选 →"}</span></td>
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
    : `<div class="empty">暂无模型成本数据</div>`;

  const roles = d.roles || [];
  $("roles-table").innerHTML = roles.length ? `<table><thead><tr><th>角色</th><th class="num">次数</th><th class="num">总 Token</th><th class="num">均 Token</th><th class="num">均耗时</th><th class="num">停下问人</th></tr></thead><tbody>
    ${roles.map(r => `<tr><td style="font-weight:600">${esc(ROLE_LABELS[r.role]||r.role)}</td><td class="num tnum">${r.runs}</td><td class="num tnum">${fmtTok(r.total_tokens)}</td><td class="num tnum">${fmtTok(r.avg_tokens)}</td><td class="num tnum">${fmtDur(r.avg_duration_ms)}</td><td class="num"><span class="badge ${r.need_human_count?"b-warn":""} tnum">${r.need_human_count}</span></td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">暂无角色数据</div>`;

  const gates = d.gates || [];
  $("gates-table").innerHTML = gates.length ? `<table><thead><tr><th>确认节点</th><th class="num">通过</th><th class="num">退回</th><th class="num">微调</th><th class="num">均等待</th></tr></thead><tbody>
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
  const stuck = d.stuck_runs || [], blocked = d.blocked_items || [];
  $("mon-kpis").innerHTML = [
    { lbl: "MCP 工具总调用", val: d.total_tool_calls||0, color: "var(--fg)" },
    { lbl: "工具异常 / 拦截", val: `${d.tool_error_count||0} (${fmtPct(d.tool_error_rate)})`, color: (d.tool_error_count||0) ? "var(--err)" : "var(--ok)" },
    { lbl: "当前熔断任务", val: blocked.length, color: blocked.length ? "var(--err)" : "var(--fg)" },
    { lbl: "长时在途 (>10m)", val: stuck.length, color: stuck.length ? "var(--warn)" : "var(--fg)" }
  ].map(k => `<div class="stat-cell"><span class="stat-k">${k.lbl}</span><span class="stat-v tnum" style="color:${k.color}">${k.val}</span></div>`).join("");

  const alerts = [];
  blocked.forEach(b => alerts.push(`<div class="alert-card">
    <div style="min-width:0;flex:1">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:4px">
        <span class="badge b-err">▲ 熔断保护</span>
        <code class="mono">${esc(b.track_key)}</code>
        <span style="font-size:12px;color:var(--sub)">${esc(b.current_stage)}</span>
      </div>
      <div style="font-size:12px;color:var(--fg-2)">${esc(b.blocked_reason||"连续失败满上限，已自动中止保护")}</div>
    </div>
    <button class="btn btn-err btn-sm" data-act="open-detail" data-tid="${esc(b.track_id)}" data-tab="confirm">进入处理 →</button>
  </div>`));
  stuck.forEach(s => alerts.push(`<div class="alert-card warn">
    <div style="min-width:0;flex:1">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:4px">
        <span class="badge b-warn">● 长时在途</span>
        <code class="mono">${esc(s.execution_id)}</code>
        <span style="font-size:12px;color:var(--sub)">${esc(ROLE_LABELS[s.role]||s.role)} · 已运行 ${Math.round(s.elapsed_s/60)} 分钟</span>
      </div>
      <div style="font-size:12px;color:var(--fg-2)">尚未收到结账回执，建议核查终端是否等待人工输入</div>
    </div>
    <button class="btn btn-sm" data-act="open-detail" data-tid="${esc(s.track_id)}" data-tab="overview">查看现场 →</button>
  </div>`));
  $("mon-alerts").innerHTML = alerts.length ? alerts.join("") : `<div class="empty" style="color:var(--ok);border-color:var(--ok-bd);background:var(--ok-soft)">当前零熔断、零长时卡住任务，运行健康。</div>`;

  const errs = d.error_codes || [];
  $("btn-clr-err").classList.toggle("hidden", !state.errFilter);
  $("chart-errors").innerHTML = errs.length ? `<div style="display:flex;flex-direction:column;gap:8px">${errs.map(e => {
    const act = state.errFilter === e.error_code;
    return `<button class="org-chip ${act?'active':''}" style="width:100%;justify-content:space-between;padding:9px 12px" data-act="toggle-err" data-code="${esc(e.error_code)}">
      <span style="display:flex;align-items:center;gap:8px;min-width:0"><span class="chk-mark" aria-hidden="true">${act?'✓':''}</span><code class="mono">${esc(e.error_code)}</code></span>
      <span class="mono tnum" style="font-weight:700">${e.count} 次</span>
    </button>`;
  }).join("")}</div>` : `<div class="empty">当前零异常记录</div>`;

  const tools = [...(d.tools||[])].sort((a,b) => (b[state.toolSort]||0)-(a[state.toolSort]||0));
  $("tools-table").innerHTML = tools.length ? `<table><thead><tr><th>工具名</th><th class="num">调用</th><th class="num">异常</th><th style="min-width:90px">异常率</th><th class="num">P95</th></tr></thead><tbody>
    ${tools.map(t => `<tr><td><code>${esc(t.tool_name)}</code></td><td class="num tnum">${t.calls}</td><td class="num tnum" style="color:${t.errors?"var(--err)":"var(--ok)"};font-weight:600">${t.errors}</td>
      <td><div style="display:flex;align-items:center;gap:6px"><div class="thin-bar" style="flex:1;height:6px"><div style="height:100%;width:${t.error_rate*100}%;background:${t.error_rate>0.3?"var(--err)":"var(--warn)"}"></div></div><span class="tnum" style="width:36px;text-align:right">${Math.round(t.error_rate*100)}%</span></div></td>
      <td class="num mono tnum">${t.p95_ms}ms</td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">暂无工具调用数据</div>`;

  const rec = (d.recent_errors||[]).filter(e => !state.errFilter || e.error_code===state.errFilter);
  $("err-filter-lbl").textContent = state.errFilter ? `已筛选错误码：${state.errFilter}` : "显示全部错误码";
  $("recent-errors-table").innerHTML = rec.length ? `<table><thead><tr><th>时间</th><th>工具 / 角色</th><th>错误码</th><th>详情</th></tr></thead><tbody>
    ${rec.map(e => `<tr><td class="mono tnum" style="white-space:nowrap;color:var(--sub)">${fmtShortTs(e.created_at)}</td><td style="white-space:nowrap"><code>${esc(e.tool_name)}</code><div style="color:var(--sub);font-size:12px">${esc(ROLE_LABELS[e.role]||e.role)}</div></td><td><span class="badge b-err mono">${esc(e.error_code)}</span></td><td style="color:var(--sub)">${esc(e.message)}</td></tr>`).join("")}
  </tbody></table>` : `<div class="empty">无匹配异常记录</div>`;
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
          <div><h2 class="sec-title">多级组织树</h2><p class="sec-sub">数字为含下级汇总人数</p></div>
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
            <label class="chk"><input type="checkbox" ${state.orgIncludeChildren?'checked':''} onchange="state.orgIncludeChildren=this.checked;renderOrgsPage()"> 包含下级子组织成员</label>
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
          <div><h2 class="sec-title">角色列表</h2><p class="sec-sub">内置 4 角色 + 自定义角色</p></div>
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
            <p class="sec-sub">${esc(sel.description || "成员关联角色，角色关联权限；日常 4 个研发流程确认默认对所有参与研发流程的成员开放")}</p>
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
          <div style="font-size:12px;font-weight:700;margin-bottom:8px">数据可见范围（团队看板、效能度量、协同管理范围）</div>
          <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px">
            ${[["all","全部组织","可查看全团队所有组织的数据"],["org_and_children","本组织及下级","仅看所属组织及其全部子组织"],["self","仅本人","仅查看与操作本人负责的需求"]].map(([val,lbl,desc]) => `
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
        <input id="mem-search" class="input" style="min-width:170px;max-width:240px;flex:1" value="${esc(state.memberSearch)}" placeholder="搜索姓名或登录账号…" oninput="state.memberSearch=this.value;renderMembersKeepFocus()">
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
                    ${u.must_change_password ? `<span class="badge b-warn">待首登改密</span>` : ""}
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
          <div><label class="field-lbl">初始登录密码（留空则自动生成强密码）</label><input id="mm-pwd" class="input mono" style="width:100%" placeholder="至少 6 位，或留空自动生成"></div>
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
      <div class="callout warn" style="padding:10px 12px"><div class="callout-desc" style="margin:0">以下明文凭据<b>仅展示这一次</b>，请复制发给对应成员。</div></div>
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
      `<span class="badge ${s.auth_mode==="off"?"b-warn":"b-ok"}">认证模式：${esc(s.auth_mode)}</span>`,
      `<span class="badge">熔断阈值：连续失败 ${s.max_consecutive_failures} 次</span>`,
      `<span class="badge tnum">${s.org_count||0} 组织 · ${s.role_count||0} 角色 · ${s.user_count||0} 成员 · ${s.story_count||0} Story</span>`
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
async function refreshAll(manual=false){
  const [meRes, stRes, mtRes, sysRes, orgRes] = await Promise.all([
    api("/api/v1/me"), api("/api/v1/board/stories"), api("/api/v1/metrics/overview" + metricsQS()), api("/api/v1/system/info"), api("/api/v1/orgs")
  ]);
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
    $("foot-role").textContent = roleOrg + (sysRes.ok && sysRes.data.auth_mode==="off" ? " · 免密" : "");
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
  if(stRes.ok) state.stories = stRes.data || [];
  if(mtRes.ok) state.metrics = mtRes.data;
  if(sysRes.ok) $("foot-db").textContent = sysRes.data.db_engine;
  state.bootLoaded = true;
  updateNavBadges();
  if(state.view === "my") renderMyView();
  if(state.view === "team") renderTeamView();
  if(state.view === "detail"){
    renderDetailView();
    if(!state.traceData && findTrack(state.selectedTrackId)) reloadDetail();
  }
  if(state.view === "efficiency") renderEfficiency();
  if(state.view === "monitor") renderMonitor();
  if(state.view === "orgs" && manual) loadOrgsPage();
  if(state.view === "roles" && manual) loadRolesPage();
  if(state.view === "members" && manual) loadMembers();
  if(state.view === "settings" && manual) loadSettings();
  if(manual) toast("已刷新最新数据", "ok");
}
async function refreshCurrent(manual=false){
  await refreshAll(manual);
  if(state.view === "detail") await reloadDetail();
}

setInterval(() => {
  if(document.hidden) return;
  if(!$("auto-refresh").checked) return;
  if(document.querySelector(".modal-bg.open")) return;
  const tag = document.activeElement && document.activeElement.tagName;
  if(tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if(state.view === "detail" && (state.detailTab === "confirm" || state.detailTab === "artifacts")) return;
  if(["orgs","roles","members","settings"].includes(state.view)) return;
  refreshAll(false);
  if(state.view === "detail") reloadDetail();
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

window.addEventListener("popstate", () => applyHashRoute(true));
window.addEventListener("hashchange", () => applyHashRoute(true));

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
    state.selectedArtifactId = el.dataset.aid || null;
    state.selectedVersionId = null;
    state.artifactViewMode = null;
    state.showArtTechPath = false;
    state.detailTab = "artifacts";
    syncHash();
    renderDetailView();
  }
  else if(act === "dismiss-warns"){
    delete state.lastWarningsByTrack[el.dataset.tid || ""];
    renderDetailView();
  }
  else if(act === "apply-choice"){ applyGateChoice(Number(el.dataset.idx || 0)); }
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
