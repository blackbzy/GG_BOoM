"""三空间呼吸感 PWA 前端：左侧一级导航区分「笔记 / 知识库 / 待办」，支持置顶、精简分类、浅/深双主题与离线暂存。"""

PWA_MANIFEST_JSON = """{
  "name": "Focus Vault · 笔记 / 知识库 / 待办",
  "short_name": "Focus Vault",
  "start_url": "/",
  "display": "standalone",
  "background_color": "#ffffff",
  "theme_color": "#2f6bff",
  "description": "极简低阻力笔记、知识库与待办（支持置顶、兼容 Obsidian Markdown 目录）",
  "icons": [
    {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
    {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}
  ]
}
"""

PWA_SERVICE_WORKER_JS = """const CACHE_NAME = "focus-vault-pwa-v2";
const SHELL_URLS = ["/", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((c) => c.addAll(SHELL_URLS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.pathname.startsWith("/api/")) return;
  event.respondWith(
    fetch(event.request)
      .then((resp) => {
        if (resp.ok && event.request.method === "GET") {
          const clone = resp.clone();
          caches.open(CACHE_NAME).then((c) => c.put(event.request, clone));
        }
        return resp;
      })
      .catch(() => caches.match(event.request).then((m) => m || caches.match("/")))
  );
});
"""

CLOUD_WEB_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#2f6bff">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon-192.png" type="image/png">
<link rel="apple-touch-icon" href="/icon-192.png">
<title>Focus Vault · 笔记 / 知识库 / 待办</title>
<style>
  :root{
    --rail:#f3f5f8; --side:#fafbfd; --bg:#ffffff; --card:#ffffff;
    --hover:#eef2f7; --active-bg:#e8f0fe; --active-tx:#2f6bff;
    --inp:#f3f5f8; --bd:#e8ecf2; --tx:#1f2937; --sub:#7b8794;
    --primary:#3b7cff; --primary-hover:#2968eb;
    --pill-bg:#f0f2f6; --pill-tx:#64748b;
    --ok:#16a34a; --danger:#e05252; --pin:#f59e0b;
  }
  [data-theme="dark"]{
    --rail:#0d141d; --side:#121b26; --bg:#16202b; --card:#1b2836;
    --hover:#213042; --active-bg:#1e3250; --active-tx:#7eb0ff;
    --inp:#101822; --bd:#243447; --tx:#e8eef5; --sub:#8fa3b8;
    --primary:#3b7cff; --primary-hover:#5590ff;
    --pill-bg:#223244; --pill-tx:#9fb3c8;
    --ok:#5ec29a; --danger:#f07171; --pin:#fbbf24;
  }
  *{box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI","Microsoft YaHei",sans-serif;}
  html,body{height:100%;margin:0;background:var(--bg);color:var(--tx);}
  .hidden{display:none!important;}

  /* 登录页 */
  .login-wrap{min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;background:var(--side);}
  .login-box{width:100%;max-width:360px;background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:28px;box-shadow:0 12px 32px rgba(15,23,42,.06);}
  .login-err{color:var(--danger);font-size:13px;margin-top:10px;min-height:18px;}

  /* 三栏主布局 */
  .app{display:flex;height:100vh;width:100vw;overflow:hidden;}

  /* 1. 最左侧极窄一级图标栏 */
  .rail{width:66px;background:var(--rail);border-right:1px solid var(--bd);display:flex;flex-direction:column;align-items:center;padding:14px 6px;gap:6px;flex:0 0 auto;z-index:25;}
  .rail-avatar{width:38px;height:38px;border-radius:11px;margin-bottom:10px;box-shadow:0 2px 6px rgba(0,0,0,.08);}
  .rail-btn{width:52px;padding:9px 4px;border-radius:11px;border:none;background:transparent;color:var(--sub);cursor:pointer;display:flex;flex-direction:column;align-items:center;gap:4px;font-size:11px;font-weight:600;transition:background .15s,color .15s;}
  .rail-btn .ico{font-size:19px;line-height:1;}
  .rail-btn:hover{background:var(--hover);color:var(--tx);}
  .rail-btn.active{background:var(--active-bg);color:var(--active-tx);}
  .rail-spacer{flex:1;}

  /* 2. 中间列表/目录栏 */
  .mid{width:272px;background:var(--side);border-right:1px solid var(--bd);display:flex;flex-direction:column;flex:0 0 auto;overflow:hidden;z-index:20;}
  .mid-head{padding:14px 14px 10px;display:flex;flex-direction:column;gap:10px;}
  .search-inp{width:100%;background:var(--inp);color:var(--tx);border:1px solid transparent;border-radius:9px;padding:8px 12px;font-size:13.5px;outline:none;transition:border .15s,background .15s;}
  .search-inp:focus{background:var(--bg);border-color:var(--primary);}
  .new-row{display:flex;gap:7px;}
  .btn-primary{background:var(--primary);color:#fff;border:none;border-radius:9px;padding:9px 14px;font-size:13.5px;font-weight:600;cursor:pointer;transition:background .15s;}
  .btn-primary:hover{background:var(--primary-hover);}
  .btn-ghost{background:var(--bg);color:var(--tx);border:1px solid var(--bd);border-radius:9px;padding:7px 11px;font-size:13px;font-weight:500;cursor:pointer;}
  .btn-ghost:hover{background:var(--hover);}
  .btn-icon{background:transparent;color:var(--sub);border:none;border-radius:8px;padding:6px 8px;font-size:14px;cursor:pointer;}
  .btn-icon:hover{background:var(--hover);color:var(--tx);}
  .btn-icon.pinned{color:var(--pin);background:rgba(245,158,11,.12);}

  .mid-list{flex:1;overflow-y:auto;padding:4px 10px 24px;}
  .quick-item{display:flex;align-items:center;justify-content:space-between;padding:9px 11px;border-radius:9px;cursor:pointer;font-size:13.5px;color:var(--tx);margin-bottom:3px;transition:background .12s;}
  .quick-item:hover{background:var(--hover);}
  .quick-item.active{background:var(--active-bg);color:var(--active-tx);font-weight:600;}
  .quick-left{display:flex;align-items:center;gap:8px;min-width:0;}
  .quick-cnt{font-size:12px;color:var(--sub);font-weight:500;}
  .divider{height:1px;background:var(--bd);margin:10px 6px;}
  .sec-hdr{display:flex;align-items:center;justify-content:space-between;padding:8px 8px 5px;font-size:12px;font-weight:600;color:var(--sub);cursor:pointer;user-select:none;}
  .file-row{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:9px 11px;border-radius:9px;cursor:pointer;margin-bottom:3px;font-size:13.5px;color:var(--tx);transition:background .12s;}
  .file-row:hover{background:var(--hover);}
  .file-row.active{background:var(--active-bg);color:var(--active-tx);font-weight:600;}
  .file-name{flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .pin-mark{font-size:12px;color:var(--pin);flex:0 0 auto;}

  /* 3. 右侧主内容区 */
  .main{flex:1;display:flex;flex-direction:column;min-width:0;background:var(--bg);overflow:hidden;}
  .main-bar{height:52px;padding:0 20px;border-bottom:1px solid var(--bd);display:flex;align-items:center;justify-content:space-between;gap:10px;flex:0 0 auto;}
  .crumb{font-size:13px;color:var(--sub);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:flex;align-items:center;gap:6px;}
  .bar-actions{display:flex;align-items:center;gap:6px;flex:0 0 auto;}
  .mobile-menu-btn{display:none;}

  /* 笔记/知识库 纸张写作区 */
  .doc-scroll{flex:1;overflow-y:auto;padding:30px 44px 48px;}
  .doc-inner{max-width:760px;margin:0 auto;display:flex;flex-direction:column;min-height:100%;}
  .doc-title{width:100%;border:none;outline:none;background:transparent;color:var(--tx);font-size:26px;font-weight:700;padding:4px 0 14px;letter-spacing:-.2px;}
  .doc-title::placeholder{color:var(--sub);opacity:.6;}
  .doc-body{width:100%;flex:1;min-height:460px;border:none;outline:none;resize:none;background:transparent;color:var(--tx);font-size:15.5px;line-height:1.85;}
  .doc-body::placeholder{color:var(--sub);opacity:.6;}
  .doc-foot{height:34px;padding:0 20px;border-top:1px solid var(--bd);display:flex;align-items:center;justify-content:space-between;font-size:12px;color:var(--sub);flex:0 0 auto;}
  .word-cnt{color:var(--primary);font-weight:600;}

  /* 待办独立呼吸感工作区（参考 Things 3 + 有道待办） */
  .todo-scroll{flex:1;overflow-y:auto;padding:28px 42px 56px;}
  .todo-inner{max-width:820px;margin:0 auto;}
  .todo-heading{font-size:22px;font-weight:700;margin:0 0 18px;display:flex;align-items:center;gap:10px;}
  .todo-composer{display:flex;align-items:center;gap:10px;background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:10px 14px;box-shadow:0 2px 8px rgba(15,23,42,.03);margin-bottom:24px;flex-wrap:wrap;}
  .todo-composer:focus-within{border-color:var(--primary);}
  .todo-composer input[type="text"]{flex:1;min-width:180px;border:none;outline:none;background:transparent;color:var(--tx);font-size:15px;}
  .todo-meta-ctrl{display:flex;align-items:center;gap:6px;}
  .mini-sel,.mini-date{background:var(--inp);color:var(--tx);border:1px solid var(--bd);border-radius:8px;padding:5px 8px;font-size:12.5px;outline:none;cursor:pointer;}
  .todo-group-hdr{display:flex;align-items:center;gap:6px;font-size:13px;font-weight:600;color:var(--sub);margin:18px 0 10px;cursor:pointer;user-select:none;}
  .todo-item{display:flex;align-items:center;gap:12px;padding:12px 14px;border-radius:10px;background:var(--card);border-bottom:1px solid var(--bd);margin-bottom:4px;transition:background .12s;}
  .todo-item:hover{background:var(--hover);}
  .todo-item.done{opacity:.56;}
  .todo-chk{width:18px;height:18px;accent-color:var(--primary);cursor:pointer;flex:0 0 auto;}
  .todo-text{flex:1;font-size:14.5px;line-height:1.5;word-break:break-word;cursor:text;}
  .todo-item.done .todo-text{text-decoration:line-through;color:var(--sub);}
  .cat-pill{background:var(--pill-bg);color:var(--pill-tx);font-size:12px;padding:3px 9px;border-radius:6px;flex:0 0 auto;}
  .due-txt{font-size:12.5px;color:var(--sub);flex:0 0 auto;min-width:74px;text-align:right;}
  .due-txt.overdue{color:var(--danger);font-weight:500;}
  .todo-act{opacity:.35;display:flex;gap:2px;transition:opacity .12s;}
  .todo-item:hover .todo-act{opacity:1;}

  .backdrop{display:none;position:fixed;inset:0;background:rgba(0,0,0,.38);z-index:18;}
  .toast{position:fixed;bottom:24px;left:50%;transform:translateX(-50%);background:#1f2937;color:#fff;padding:10px 18px;border-radius:10px;font-size:13px;display:none;z-index:50;box-shadow:0 8px 24px rgba(0,0,0,.2);}

  /* 移动端 PWA 适配：底部 3 空间导航栏 + 左侧抽屉 */
  @media (max-width: 820px){
    .app{flex-direction:column;}
    .rail{order:3;width:100%;height:58px;flex-direction:row;justify-content:space-around;padding:4px 8px;border-right:none;border-top:1px solid var(--bd);}
    .rail-avatar,.rail-spacer,.rail-hide-m{display:none;}
    .rail-btn{width:auto;flex:1;padding:6px 4px;font-size:11px;}
    .mid{position:fixed;top:0;bottom:58px;left:0;width:82vw;max-width:300px;transform:translateX(-105%);transition:transform .2s ease;box-shadow:4px 0 20px rgba(0,0,0,.12);}
    .mid.open{transform:translateX(0);}
    .backdrop.open{display:block;}
    .mobile-menu-btn{display:inline-flex;}
    .doc-scroll{padding:18px 18px 32px;}
    .todo-scroll{padding:18px 16px 36px;}
    .todo-act{opacity:1;}
    .due-txt{min-width:auto;}
  }
</style>
</head>
<body>

<div id="login-view" class="login-wrap">
  <div class="login-box">
    <div style="display:flex;align-items:center;gap:12px;margin-bottom:10px;">
      <img src="/icon-192.png" alt="cat" style="width:42px;height:42px;border-radius:11px;">
      <div>
        <div style="font-size:18px;font-weight:800;">Focus Vault</div>
        <div style="font-size:12px;color:var(--sub);">笔记 · 知识库 · 待办</div>
      </div>
    </div>
    <input id="pwd" class="search-inp" type="password" placeholder="输入访问密码" style="padding:11px 12px;margin-top:8px;" autocomplete="current-password" onkeydown="if(event.key==='Enter')doLogin()">
    <button class="btn-primary" style="width:100%;margin-top:12px;padding:11px;" onclick="doLogin()">进入空间</button>
    <div id="login-err" class="login-err"></div>
  </div>
</div>

<div id="app-view" class="app hidden">
  <div class="backdrop" id="backdrop" onclick="toggleDrawer(false)"></div>

  <!-- 1. 一级空间导航栏 -->
  <nav class="rail">
    <img src="/icon-192.png" alt="cat" class="rail-avatar" title="Focus Vault">
    <button class="rail-btn active" id="nav-notes" onclick="switchSpace('notes')"><span class="ico">📝</span><span>笔记</span></button>
    <button class="rail-btn" id="nav-kb" onclick="switchSpace('kb')"><span class="ico">📚</span><span>知识库</span></button>
    <button class="rail-btn" id="nav-todo" onclick="switchSpace('todo')"><span class="ico">☑️</span><span>待办</span></button>
    <div class="rail-spacer"></div>
    <button class="rail-btn hidden" id="btn-install" onclick="installPwa()"><span class="ico">📲</span><span>安装</span></button>
    <button class="rail-btn" id="btn-drive" onclick="backupDrive()" title="备份到 Google Drive"><span class="ico">☁️</span><span>备份</span></button>
    <button class="rail-btn rail-hide-m" id="btn-theme" onclick="toggleTheme()" title="切换浅色/深色"><span class="ico">🌙</span><span>主题</span></button>
    <button class="rail-btn rail-hide-m" onclick="doLogout()" title="退出登录"><span class="ico">🚪</span><span>登出</span></button>
  </nav>

  <!-- 2. 中间侧边栏（笔记/知识库目录 OR 待办分类） -->
  <aside class="mid" id="mid-panel">
    <!-- 笔记 & 知识库侧边 -->
    <div id="mid-doc-wrap" style="display:flex;flex-direction:column;height:100%;">
      <div class="mid-head">
        <input id="doc-search" class="search-inp" placeholder="🔍 搜索标题或正文..." oninput="renderDocSidebar()">
        <div class="new-row">
          <button class="btn-primary" style="flex:1;" id="btn-new-doc" onclick="createNewDoc()">＋ 新建笔记</button>
          <button class="btn-ghost" title="新建子目录文件" onclick="createInNewFolder()">📁+</button>
        </div>
      </div>
      <div class="mid-list" id="doc-list"></div>
    </div>

    <!-- 待办侧边 -->
    <div id="mid-todo-wrap" class="hidden" style="display:flex;flex-direction:column;height:100%;">
      <div class="mid-head">
        <input id="todo-search" class="search-inp" placeholder="🔍 搜索全部待办..." oninput="renderTodoView()">
      </div>
      <div class="mid-list" id="todo-sidebar"></div>
    </div>
  </aside>

  <!-- 3. 右侧主工作区 -->
  <section class="main">
    <!-- 笔记 / 知识库 编辑器视图 -->
    <div id="main-doc-view" style="display:flex;flex-direction:column;height:100%;">
      <div class="main-bar">
        <div class="crumb">
          <button class="btn-icon mobile-menu-btn" onclick="toggleDrawer()">☰</button>
          <span id="doc-crumb">笔记</span>
        </div>
        <div class="bar-actions">
          <button class="btn-icon" id="btn-pin-doc" title="置顶 / 取消置顶" onclick="togglePinCurrentDoc()">📌 置顶</button>
          <button class="btn-icon" id="btn-move-space" title="在笔记与知识库之间移动" onclick="moveCurrentDocSpace()">⇄ 移至知识库</button>
          <button class="btn-ghost" onclick="saveCurrentDoc(true)">保存</button>
          <button class="btn-icon" title="删除当前文件" onclick="deleteCurrentDoc()">🗑️</button>
        </div>
      </div>
      <div class="doc-scroll">
        <div class="doc-inner">
          <input id="doc-title" class="doc-title" placeholder="输入标题..." onkeydown="if(event.key==='Enter'){event.preventDefault();saveCurrentDoc(true);document.getElementById('doc-body').focus();}">
          <textarea id="doc-body" class="doc-body" placeholder="安静写下此刻的想法、周记或整理好的知识..." oninput="onDocInput()"></textarea>
        </div>
      </div>
      <div class="doc-foot">
        <span id="doc-sync-status">就绪</span>
        <span id="doc-word-cnt" class="word-cnt">0 字</span>
      </div>
    </div>

    <!-- 待办独立视图 -->
    <div id="main-todo-view" class="hidden" style="display:flex;flex-direction:column;height:100%;">
      <div class="main-bar">
        <div class="crumb">
          <button class="btn-icon mobile-menu-btn" onclick="toggleDrawer()">☰</button>
          <span id="todo-crumb">待办 / 全部待办</span>
        </div>
        <div class="bar-actions">
          <button class="btn-icon" onclick="toggleTheme()">🌙/☀️</button>
        </div>
      </div>
      <div class="todo-scroll">
        <div class="todo-inner">
          <h1 class="todo-heading" id="todo-heading">全部待办</h1>
          <div class="todo-composer">
            <input id="todo-new-title" type="text" placeholder="＋ 添加待办事件，按回车保存" onkeydown="if(event.key==='Enter')addTodo()">
            <div class="todo-meta-ctrl">
              <input id="todo-new-date" type="date" class="mini-date" title="截止日期（可选）">
              <select id="todo-new-cat" class="mini-sel" title="分类">
                <option value="未分类">未分类</option>
                <option value="日常">日常</option>
                <option value="工作">工作</option>
                <option value="个人">个人</option>
              </select>
              <button class="btn-primary" style="padding:6px 12px;font-size:13px;" onclick="addTodo()">添加</button>
            </div>
          </div>
          <div id="todo-groups"></div>
        </div>
      </div>
    </div>
  </section>
</div>

<div class="toast" id="toast"></div>

<script>
const TODO_CATEGORIES = ["日常", "工作", "个人", "未分类"];
const OFFLINE_Q_KEY = "focus_vault_offline_q_v2";
const CACHE_KEY = "focus_vault_cache_v2";

let currentSpace = "notes"; // "notes" | "kb" | "todo"
let docTree = {};
let currentDoc = null; // {path, name, content, pinned, space, updated_at}
let todos = [];
let todoFilter = "all"; // "today" | "week" | "all" | "done" | "cat:日常" ...
let collapsed = {};
let showDoneGroup = true;
let autoSaveTimer = null;
let deferredPrompt = null;

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(()=>{});
window.addEventListener("beforeinstallprompt", e => {
  e.preventDefault(); deferredPrompt = e;
  document.getElementById("btn-install").classList.remove("hidden");
});
window.addEventListener("online", () => flushOfflineQueue());

function applyTheme(theme){
  document.documentElement.setAttribute("data-theme", theme);
  localStorage.setItem("focus_theme", theme);
  const btn = document.getElementById("btn-theme");
  if(btn) btn.innerHTML = theme === "dark" ? '<span class="ico">☀️</span><span>浅色</span>' : '<span class="ico">🌙</span><span>深色</span>';
}
function toggleTheme(){
  const cur = document.documentElement.getAttribute("data-theme") || "light";
  applyTheme(cur === "dark" ? "light" : "dark");
}
applyTheme(localStorage.getItem("focus_theme") || "light");

async function installPwa(){
  if(!deferredPrompt) return;
  deferredPrompt.prompt();
  await deferredPrompt.userChoice;
  deferredPrompt = null;
  document.getElementById("btn-install").classList.add("hidden");
}

function toast(msg){
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.display = "block";
  clearTimeout(window._tt);
  window._tt = setTimeout(() => el.style.display = "none", 2400);
}

function toggleDrawer(force){
  const mid = document.getElementById("mid-panel");
  const bd = document.getElementById("backdrop");
  const open = force !== undefined ? force : !mid.classList.contains("open");
  mid.classList.toggle("open", open);
  bd.classList.toggle("open", open);
}

function todayStr(){
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
}
function addDaysStr(days){
  const d = new Date(); d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`;
}

async function api(path, method="GET", body=null){
  const opts = {method, credentials:"same-origin", headers:{"Content-Type":"application/json"}};
  if(body !== null) opts.body = JSON.stringify(body);
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({ok:false, error:"invalid response"}));
  if(res.status === 401){ showLogin(); throw new Error("unauthorized"); }
  if(!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function showLogin(){
  document.getElementById("app-view").classList.add("hidden");
  document.getElementById("login-view").classList.remove("hidden");
  setTimeout(() => document.getElementById("pwd").focus(), 60);
}
function showApp(){
  document.getElementById("login-view").classList.add("hidden");
  document.getElementById("app-view").classList.remove("hidden");
}

async function checkAuth(){
  try{
    const res = await fetch("/api/auth/me", {credentials:"same-origin"});
    const data = await res.json();
    if(data.authenticated){
      showApp();
      await flushOfflineQueue();
      await switchSpace("notes");
      return;
    }
  }catch(_e){}
  showLogin();
}

async function doLogin(){
  const pwd = document.getElementById("pwd").value;
  const errEl = document.getElementById("login-err");
  errEl.textContent = "";
  try{
    const res = await fetch("/api/auth/login", {
      method:"POST", credentials:"same-origin",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({password:pwd})
    });
    const data = await res.json();
    if(!res.ok || !data.ok){ errEl.textContent = data.error || "密码错误"; return; }
    document.getElementById("pwd").value = "";
    showApp();
    await flushOfflineQueue();
    await switchSpace("notes");
  }catch(e){ errEl.textContent = "网络异常：" + e.message; }
}

async function doLogout(){
  await fetch("/api/auth/logout", {method:"POST", credentials:"same-origin"}).catch(()=>{});
  showLogin();
}

/* ==================== 一级空间切换：笔记 / 知识库 / 待办 ==================== */
async function switchSpace(space){
  if(currentSpace !== "todo" && currentDoc) await saveCurrentDoc(false);
  currentSpace = space;
  ["notes","kb","todo"].forEach(s => document.getElementById("nav-"+s).classList.toggle("active", s===space));

  const isTodo = space === "todo";
  document.getElementById("mid-doc-wrap").classList.toggle("hidden", isTodo);
  document.getElementById("main-doc-view").classList.toggle("hidden", isTodo);
  document.getElementById("mid-todo-wrap").classList.toggle("hidden", !isTodo);
  document.getElementById("main-todo-view").classList.toggle("hidden", !isTodo);

  if(isTodo){
    await loadTodos();
    renderTodoView();
  }else{
    document.getElementById("btn-new-doc").textContent = space === "kb" ? "＋ 新建知识文档" : "＋ 新建笔记";
    document.getElementById("btn-move-space").textContent = space === "kb" ? "⇄ 移至笔记" : "⇄ 移至知识库";
    await loadDocTree();
    const allFiles = flattenTree(docTree);
    if(space === "notes" && (!currentDoc || currentDoc.space !== "notes")){
      await openTodayNote();
    }else if(allFiles.length && (!currentDoc || currentDoc.space !== space)){
      await openDoc(allFiles[0].path);
    }else if(!allFiles.length){
      currentDoc = null;
      document.getElementById("doc-crumb").textContent = space === "kb" ? "知识库（暂无文档，点左侧新建）" : "笔记";
      document.getElementById("doc-title").value = "";
      document.getElementById("doc-body").value = "";
      updateWordCount();
    }
  }
  toggleDrawer(false);
}

/* ==================== 笔记 & 知识库模块 ==================== */
function flattenTree(tree){
  const arr = [];
  Object.values(tree || {}).forEach(list => list.forEach(item => arr.push(item)));
  return arr;
}

async function loadDocTree(){
  const res = await api("/api/vault/tree?space=" + encodeURIComponent(currentSpace));
  docTree = res.tree || {};
  renderDocSidebar();
}

function renderDocSidebar(){
  const box = document.getElementById("doc-list");
  box.innerHTML = "";
  const q = (document.getElementById("doc-search").value || "").trim().toLowerCase();

  if(currentSpace === "notes"){
    const todayEl = document.createElement("div");
    todayEl.className = "quick-item" + (currentDoc && currentDoc.path === `每日记录/${todayStr()}.md` ? " active" : "");
    todayEl.innerHTML = '<div class="quick-left"><span>📅</span><span>Today（今日笔记）</span></div>';
    todayEl.onclick = () => { openTodayNote(); toggleDrawer(false); };
    box.appendChild(todayEl);
    box.appendChild(Object.assign(document.createElement("div"), {className:"divider"}));
  }

  const allFiles = flattenTree(docTree).filter(f => !q || f.name.toLowerCase().includes(q) || (f.preview||"").toLowerCase().includes(q));
  const pinnedFiles = allFiles.filter(f => f.pinned);

  // 置顶区块（仿有道云笔记成功罐/友人帐置顶体验）
  if(pinnedFiles.length){
    const hdr = document.createElement("div");
    hdr.className = "sec-hdr";
    hdr.innerHTML = `<span>📌 置顶</span><span>${pinnedFiles.length}</span>`;
    box.appendChild(hdr);
    pinnedFiles.forEach(f => box.appendChild(buildFileRow(f)));
    box.appendChild(Object.assign(document.createElement("div"), {className:"divider"}));
  }

  // 分目录展示（未置顶项，避免重复拥挤）
  const folders = Object.keys(docTree);
  if(!allFiles.length){
    box.innerHTML += `<div style="padding:18px 10px;color:var(--sub);font-size:13px;text-align:center;">${currentSpace==="kb"?"知识库还没有文档，点上方「新建知识文档」开始沉淀":"还没有匹配的笔记"}</div>`;
    return;
  }

  folders.forEach(folder => {
    const items = (docTree[folder] || []).filter(f => !f.pinned && (!q || f.name.toLowerCase().includes(q) || (f.preview||"").toLowerCase().includes(q)));
    if(!items.length) return;
    const key = currentSpace + "::" + folder;
    const isClosed = !!collapsed[key];
    const displayFolder = folder.replace(/^知识库\\//, "");
    const hdr = document.createElement("div");
    hdr.className = "sec-hdr";
    hdr.innerHTML = `<span>${isClosed?"▸":"▾"} 📁 ${esc(displayFolder)}</span><span>${items.length}</span>`;
    hdr.onclick = () => { collapsed[key] = !collapsed[key]; renderDocSidebar(); };
    box.appendChild(hdr);
    if(!isClosed){
      items.forEach(f => box.appendChild(buildFileRow(f)));
    }
  });
}

function buildFileRow(f){
  const row = document.createElement("div");
  row.className = "file-row" + (currentDoc && currentDoc.path === f.path ? " active" : "");
  row.innerHTML = `<span class="file-name">📄 ${esc(f.name)}</span>` + (f.pinned ? '<span class="pin-mark">📌</span>' : '');
  row.onclick = () => { openDoc(f.path); toggleDrawer(false); };
  return row;
}

function applyDoc(file){
  currentDoc = file;
  document.getElementById("doc-crumb").textContent = file.path.replace(/\\.md$/i, "").replace(/\\//g, "  /  ");
  document.getElementById("doc-title").value = file.name;
  document.getElementById("doc-body").value = file.content || "";
  const pinBtn = document.getElementById("btn-pin-doc");
  pinBtn.classList.toggle("pinned", !!file.pinned);
  pinBtn.textContent = file.pinned ? "📌 已置顶" : "📌 置顶";
  document.getElementById("doc-sync-status").textContent = "更新于 " + (file.updated_at || "").replace("T", " ");
  updateWordCount();
  renderDocSidebar();
}

async function openDoc(path){
  if(currentDoc && currentDoc.path !== path) await saveCurrentDoc(false);
  const res = await api("/api/vault/file?path=" + encodeURIComponent(path));
  applyDoc(res.file);
}

async function openTodayNote(){
  const res = await api("/api/vault/file?today=" + encodeURIComponent(todayStr()));
  await loadDocTree();
  applyDoc(res.file);
}

async function createNewDoc(customSubfolder=""){
  const defaultTitle = currentSpace === "kb" ? "" : `${todayStr()} 随记`;
  const title = prompt(currentSpace === "kb" ? "输入知识文档标题：" : "输入笔记标题：", defaultTitle);
  if(!title || !title.trim()) return;
  const safe = title.trim().replace(/[\\\\/:*?"<>|]/g, "_");
  const baseDir = currentSpace === "kb"
    ? (customSubfolder ? `知识库/${customSubfolder}` : "知识库/未归类")
    : (customSubfolder ? `笔记/${customSubfolder}` : "笔记");
  const path = `${baseDir}/${safe}.md`;
  const res = await api("/api/vault/file", "PUT", {path, content:""});
  await loadDocTree();
  applyDoc(res.file);
  document.getElementById("doc-body").focus();
}

async function createInNewFolder(){
  const folder = prompt(currentSpace === "kb" ? "输入知识库目录名（如：技术 / 阅读 / 资源）：" : "输入笔记文件夹名（如：周记 / 项目）：");
  if(!folder || !folder.trim()) return;
  const cleanFolder = folder.trim().replace(/[\\\\:*?"<>|]/g, "_");
  await createNewDoc(cleanFolder);
}

function updateWordCount(){
  const txt = document.getElementById("doc-body").value || "";
  const cnt = txt.replace(/\\s+/g, "").length;
  document.getElementById("doc-word-cnt").textContent = `${cnt} 字`;
}

function onDocInput(){
  updateWordCount();
  clearTimeout(autoSaveTimer);
  autoSaveTimer = setTimeout(() => saveCurrentDoc(false), 850);
}

async function saveCurrentDoc(allowRename){
  if(!currentDoc) return;
  const content = document.getElementById("doc-body").value;
  const newName = document.getElementById("doc-title").value.trim();
  const folder = currentDoc.path.includes("/") ? currentDoc.path.slice(0, currentDoc.path.lastIndexOf("/")) : (currentSpace==="kb"?"知识库":"笔记");
  try{
    if(allowRename && newName && newName !== currentDoc.name){
      const target = `${folder}/${newName.replace(/[\\\\/:*?"<>|]/g, "_")}.md`;
      await api("/api/vault/file", "PUT", {path:currentDoc.path, content});
      const r = await api("/api/vault/rename", "POST", {old_path:currentDoc.path, new_path:target});
      currentDoc = r.file;
      await loadDocTree();
      applyDoc(r.file);
      toast("✅ 已重命名并保存");
      return;
    }
    const res = await api("/api/vault/file", "PUT", {path:currentDoc.path, content});
    currentDoc = res.file;
    document.getElementById("doc-sync-status").textContent = "✅ 已保存 " + (res.file.updated_at || "").slice(11, 16);
    if(allowRename) toast("✅ 已保存");
  }catch(e){
    if(!navigator.onLine || String(e.message).includes("Failed to fetch")){
      const q = JSON.parse(localStorage.getItem(OFFLINE_Q_KEY) || "{}");
      q[currentDoc.path] = content;
      localStorage.setItem(OFFLINE_Q_KEY, JSON.stringify(q));
      document.getElementById("doc-sync-status").textContent = "📡 离线已暂存，联网自动同步";
    }else if(allowRename){
      toast(e.message);
    }
  }
}

async function flushOfflineQueue(){
  let q = {};
  try{ q = JSON.parse(localStorage.getItem(OFFLINE_Q_KEY) || "{}"); }catch(_e){}
  for(const p of Object.keys(q)){
    try{ await api("/api/vault/file", "PUT", {path:p, content:q[p]}); delete q[p]; }catch(_e){ break; }
  }
  localStorage.setItem(OFFLINE_Q_KEY, JSON.stringify(q));
}

async function togglePinCurrentDoc(){
  if(!currentDoc) return;
  const res = await api("/api/vault/pin", "POST", {path:currentDoc.path, pinned:!currentDoc.pinned});
  currentDoc = res.file;
  await loadDocTree();
  applyDoc(res.file);
  toast(res.file.pinned ? "📌 已置顶到顶部" : "已取消置顶");
}

async function moveCurrentDocSpace(){
  if(!currentDoc) return;
  await saveCurrentDoc(false);
  const toKb = currentDoc.space !== "kb";
  const target = toKb ? `知识库/未归类/${currentDoc.name}.md` : `笔记/${currentDoc.name}.md`;
  const r = await api("/api/vault/rename", "POST", {old_path:currentDoc.path, new_path:target});
  toast(toKb ? "📚 已移入知识库" : "📝 已移回笔记");
  currentDoc = r.file;
  await loadDocTree();
  const rest = flattenTree(docTree);
  if(rest.length) await openDoc(rest[0].path);
  else { currentDoc = null; document.getElementById("doc-title").value=""; document.getElementById("doc-body").value=""; }
}

async function deleteCurrentDoc(){
  if(!currentDoc || !confirm(`确认删除「${currentDoc.name}」？`)) return;
  await api("/api/vault/file?path=" + encodeURIComponent(currentDoc.path), "DELETE");
  currentDoc = null;
  toast("已删除");
  await loadDocTree();
  const rest = flattenTree(docTree);
  if(rest.length) await openDoc(rest[0].path);
  else { document.getElementById("doc-title").value=""; document.getElementById("doc-body").value=""; updateWordCount(); }
}

/* ==================== 独立待办模块（Things 3 + 有道待办极简版） ==================== */
async function loadTodos(){
  const res = await api("/api/todos");
  todos = res.todos || [];
}

function renderTodoView(){
  const today = todayStr();
  const weekEnd = addDaysStr(7);
  const activeTodos = todos.filter(t => !t.done);
  const doneTodos = todos.filter(t => t.done);
  const todayCnt = activeTodos.filter(t => t.due_date && t.due_date <= today).length;
  const weekCnt = activeTodos.filter(t => t.due_date && t.due_date <= weekEnd).length;

  const side = document.getElementById("todo-sidebar");
  side.innerHTML = "";
  const topFilters = [
    {id:"today", ico:"📅", label:"今日", cnt:todayCnt},
    {id:"week", ico:"📆", label:"近七天", cnt:weekCnt},
    {id:"all", ico:"📋", label:"全部待办", cnt:activeTodos.length},
    {id:"done", ico:"☑️", label:"已完成", cnt:doneTodos.length},
  ];
  topFilters.forEach(f => {
    const el = document.createElement("div");
    el.className = "quick-item" + (todoFilter === f.id ? " active" : "");
    el.innerHTML = `<div class="quick-left"><span>${f.ico}</span><span>${f.label}</span></div><span class="quick-cnt">${f.cnt || ""}</span>`;
    el.onclick = () => { todoFilter = f.id; renderTodoView(); toggleDrawer(false); };
    side.appendChild(el);
  });

  side.appendChild(Object.assign(document.createElement("div"), {className:"divider"}));
  const catHdr = document.createElement("div");
  catHdr.className = "sec-hdr";
  catHdr.textContent = "分类";
  side.appendChild(catHdr);

  const catIcons = {"日常":"🌿", "工作":"💼", "个人":"✨", "未分类":"📥"};
  TODO_CATEGORIES.forEach(c => {
    const cnt = activeTodos.filter(t => (t.category || "未分类") === c).length;
    const fid = "cat:" + c;
    const el = document.createElement("div");
    el.className = "quick-item" + (todoFilter === fid ? " active" : "");
    el.innerHTML = `<div class="quick-left"><span>${catIcons[c]||"🏷️"}</span><span>${c}</span></div><span class="quick-cnt">${cnt || ""}</span>`;
    el.onclick = () => {
      todoFilter = fid;
      document.getElementById("todo-new-cat").value = c;
      renderTodoView();
      toggleDrawer(false);
    };
    side.appendChild(el);
  });

  // 过滤右侧待办列表
  const q = (document.getElementById("todo-search").value || "").trim().toLowerCase();
  let heading = "全部待办";
  let filtered = todos.filter(t => !q || t.title.toLowerCase().includes(q) || (t.category||"").toLowerCase().includes(q));
  if(todoFilter === "today"){ heading = "今日待办"; filtered = filtered.filter(t => !t.done && t.due_date && t.due_date <= today); }
  else if(todoFilter === "week"){ heading = "近七天"; filtered = filtered.filter(t => !t.done && t.due_date && t.due_date <= weekEnd); }
  else if(todoFilter === "done"){ heading = "已完成"; filtered = filtered.filter(t => t.done); }
  else if(todoFilter.startsWith("cat:")){
    const c = todoFilter.slice(4);
    heading = c;
    filtered = filtered.filter(t => (t.category || "未分类") === c);
  }

  document.getElementById("todo-heading").textContent = heading;
  document.getElementById("todo-crumb").textContent = "待办  /  " + heading;

  const box = document.getElementById("todo-groups");
  box.innerHTML = "";
  const ongoing = filtered.filter(t => !t.done);
  const finished = filtered.filter(t => t.done);

  if(todoFilter !== "done"){
    const g1 = document.createElement("div");
    g1.className = "todo-group-hdr";
    g1.textContent = `▾ 进行中  ${ongoing.length} 项`;
    box.appendChild(g1);
    if(!ongoing.length){
      box.innerHTML += '<div style="padding:22px 10px;color:var(--sub);font-size:13.5px;">目前没有进行中的待办，享受片刻清净吧 ☀️</div>';
    }else{
      ongoing.forEach(t => box.appendChild(buildTodoRow(t, today)));
    }
  }

  if(finished.length){
    const g2 = document.createElement("div");
    g2.className = "todo-group-hdr";
    g2.textContent = `${showDoneGroup?"▾":"▸"} 已完成  ${finished.length} 项`;
    g2.onclick = () => { showDoneGroup = !showDoneGroup; renderTodoView(); };
    box.appendChild(g2);
    if(showDoneGroup || todoFilter === "done"){
      finished.forEach(t => box.appendChild(buildTodoRow(t, today)));
    }
  }
}

function buildTodoRow(t, today){
  const row = document.createElement("div");
  row.className = "todo-item" + (t.done ? " done" : "");
  const isOverdue = !t.done && t.due_date && t.due_date < today;
  row.innerHTML =
    `<input type="checkbox" class="todo-chk" ${t.done?"checked":""}>` +
    `<div class="todo-text" title="双击修改内容">${t.pinned?'<span style="color:var(--pin);margin-right:5px;">📌</span>':''}${esc(t.title)}</div>` +
    `<span class="cat-pill">${esc(t.category || "未分类")}</span>` +
    (t.due_date ? `<span class="due-txt ${isOverdue?'overdue':''}">${esc(t.due_date)}</span>` : '') +
    `<div class="todo-act">` +
      `<button class="btn-icon ${t.pinned?'pinned':''}" title="置顶">📌</button>` +
      `<button class="btn-icon" title="删除">✕</button>` +
    `</div>`;
  row.querySelector(".todo-chk").onchange = (e) => updateTodoField(t.id, {done: e.target.checked});
  row.querySelector(".todo-text").ondblclick = () => {
    const nt = prompt("修改待办内容：", t.title);
    if(nt && nt.trim() && nt.trim() !== t.title) updateTodoField(t.id, {title: nt.trim()});
  };
  const actBtns = row.querySelectorAll(".todo-act button");
  actBtns[0].onclick = () => updateTodoField(t.id, {pinned: !t.pinned});
  actBtns[1].onclick = () => deleteTodoItem(t.id);
  return row;
}

async function addTodo(){
  const inp = document.getElementById("todo-new-title");
  const title = inp.value.trim();
  if(!title) return;
  const due_date = document.getElementById("todo-new-date").value || (todoFilter === "today" ? todayStr() : "");
  const category = document.getElementById("todo-new-cat").value || "未分类";
  await api("/api/todos", "POST", {title, due_date, category});
  inp.value = "";
  await loadTodos();
  renderTodoView();
  toast("✅ 已添加待办");
}

async function updateTodoField(id, patch){
  await api("/api/todos", "PUT", {id, ...patch});
  await loadTodos();
  renderTodoView();
}

async function deleteTodoItem(id){
  await api("/api/todos?id=" + encodeURIComponent(id), "DELETE");
  await loadTodos();
  renderTodoView();
}

async function backupDrive(){
  try{
    const res = await api("/api/backup/gdrive", "POST", {});
    toast((res.ok ? "☁️ " : "⚠️ ") + res.message);
  }catch(e){ toast(e.message); }
}

function esc(s){
  return String(s || "").replace(/[&<>"']/g, m => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[m]));
}

document.addEventListener("keydown", e => {
  if((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s"){
    if(currentSpace !== "todo"){ e.preventDefault(); saveCurrentDoc(true); }
  }
});

checkAuth();
</script>
</body>
</html>
"""
