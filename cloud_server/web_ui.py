"""可安装的手机/桌面 PWA App 前端（仿 Obsidian 左侧文件树 + 首屏直达今日记录与 ToDo + 离线暂存队列）。"""

PWA_MANIFEST_JSON = """{
  "name": "Focus Vault · 每日记录 & ToDo",
  "short_name": "Focus Vault",
  "start_url": "/",
  "display": "standalone",
  "background_color": "#0f1720",
  "theme_color": "#0f1720",
  "description": "极简低阻力每日记录、ToDo 与灵感速记（兼容 Obsidian Markdown 目录）",
  "icons": [
    {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
    {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}
  ]
}
"""

PWA_SERVICE_WORKER_JS = """const CACHE_NAME = "focus-vault-pwa-v1";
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
<meta name="theme-color" content="#0f1720">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon-192.png" type="image/png">
<link rel="apple-touch-icon" href="/icon-192.png">
<title>Focus Vault · 每日记录 & ToDo</title>
<style>
  :root{
    --bg:#0f1720; --side:#141e2a; --card:#1a2736; --inp:#0d141d; --bd:#273a4e;
    --tx:#edf2f7; --sub:#94a8be; --ok:#5ec29a; --amber:#f0b464; --blue:#6ca8f1; --red:#e67e7e;
  }
  *{box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;}
  html,body{height:100%;margin:0;background:var(--bg);color:var(--tx);}
  .hidden{display:none!important;}
  .login-wrap{min-height:100vh;display:flex;align-items:center;justify-content:center;padding:20px;}
  .login-box{width:100%;max-width:360px;background:var(--card);border:1px solid var(--bd);border-radius:16px;padding:24px;}
  .login-err{color:var(--red);font-size:13px;margin-top:8px;min-height:18px;}

  .shell{display:flex;flex-direction:column;height:100vh;}
  .topbar{display:flex;align-items:center;justify-content:space-between;padding:9px 12px;background:var(--side);border-bottom:1px solid var(--bd);gap:8px;flex:0 0 auto;}
  .top-left,.top-right{display:flex;align-items:center;gap:6px;}
  .brand{font-weight:800;font-size:15px;}

  .workspace{display:flex;flex:1;min-height:0;position:relative;}
  .sidebar{width:270px;background:var(--side);border-right:1px solid var(--bd);display:flex;flex-direction:column;flex:0 0 auto;overflow:hidden;z-index:20;}
  .side-head{padding:10px;border-bottom:1px solid var(--bd);display:flex;flex-direction:column;gap:8px;}
  .side-actions{display:flex;gap:6px;}
  .tree{flex:1;overflow-y:auto;padding:8px;}
  .folder-hdr{font-size:12px;font-weight:700;color:var(--sub);padding:7px 6px 4px;cursor:pointer;display:flex;justify-content:space-between;user-select:none;}
  .file-item{padding:8px 10px;border-radius:8px;font-size:14px;cursor:pointer;margin-bottom:3px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
  .file-item:hover{background:var(--card);}
  .file-item.active{background:var(--card);color:var(--ok);font-weight:700;border-left:3px solid var(--ok);}

  .main{flex:1;display:flex;flex-direction:column;min-width:0;padding:12px;gap:10px;overflow-y:auto;}
  .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;}
  input,textarea{background:var(--inp);color:var(--tx);border:1px solid var(--bd);border-radius:9px;padding:10px 11px;font-size:15px;outline:none;width:100%;}
  input:focus,textarea:focus{border-color:var(--ok);}
  button{border:none;border-radius:8px;padding:8px 12px;font-weight:700;font-size:13px;cursor:pointer;white-space:nowrap;}
  .btn-ok{background:var(--ok);color:#0b1318;}
  .btn-sub{background:var(--card);color:var(--tx);border:1px solid var(--bd);}
  .btn-red{background:var(--card);color:var(--red);border:1px solid var(--bd);}
  .btn-sm{padding:6px 10px;font-size:12px;}

  .todo-box{background:var(--card);border:1px solid var(--bd);border-radius:11px;padding:8px 10px;display:flex;flex-direction:column;gap:6px;}
  .todo-row{display:flex;align-items:center;gap:9px;font-size:14px;padding:4px 2px;}
  .todo-row.done{opacity:.55;text-decoration:line-through;color:var(--sub);}
  .todo-chk{width:19px;height:19px;accent-color:var(--ok);cursor:pointer;flex:0 0 auto;}

  .editor{flex:1;min-height:260px;resize:none;line-height:1.65;font-size:15px;}
  .meta-bar{font-size:12px;color:var(--sub);display:flex;justify-content:space-between;align-items:center;}
  .backdrop{display:none;position:fixed;inset:0;background:rgba(0,0,0,.52);z-index:15;}
  .toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#1f3346;color:var(--ok);padding:10px 16px;border-radius:10px;border:1px solid var(--ok);display:none;z-index:40;font-size:13px;max-width:92vw;text-align:center;}

  @media (max-width: 780px){
    .sidebar{position:fixed;top:49px;bottom:0;left:0;width:82vw;max-width:300px;transform:translateX(-105%);transition:transform .2s ease;}
    .sidebar.open{transform:translateX(0);}
    .backdrop.open{display:block;}
  }
</style>
</head>
<body>

<div id="login-view" class="login-wrap">
  <div class="login-box">
    <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px;">
      <img src="/icon-192.png" alt="cat" style="width:36px;height:36px;border-radius:9px;">
      <div style="font-size:18px;font-weight:800;">Focus Vault</div>
    </div>
    <div style="font-size:13px;color:var(--sub);margin-bottom:16px;">每日记录 · 待办 · 灵感速记（兼容 Obsidian Markdown）</div>
    <input id="pwd" type="password" placeholder="输入访问密码" autocomplete="current-password" onkeydown="if(event.key==='Enter')doLogin()">
    <button class="btn-ok" style="width:100%;margin-top:12px;padding:11px;" onclick="doLogin()">进入 Vault</button>
    <div id="login-err" class="login-err"></div>
  </div>
</div>

<div id="app-view" class="shell hidden">
  <div class="topbar">
    <div class="top-left">
      <button class="btn-sub btn-sm" onclick="toggleDrawer()">☰ 文件</button>
      <button class="btn-ok btn-sm" onclick="openToday()">📅 今日</button>
      <button class="btn-sub btn-sm" onclick="openTodoList()">✅ 待办</button>
    </div>
    <div class="top-right">
      <button class="btn-sub btn-sm hidden" id="btn-install" onclick="installPwa()">📲 安装 App</button>
      <button class="btn-sub btn-sm" id="btn-drive" onclick="backupDrive()">☁️ 备份</button>
      <button class="btn-sub btn-sm" onclick="doLogout()">登出</button>
    </div>
  </div>

  <div class="workspace">
    <div class="backdrop" id="backdrop" onclick="toggleDrawer(false)"></div>
    <aside class="sidebar" id="sidebar">
      <div class="side-head">
        <input id="search" placeholder="搜索文件名或正文..." oninput="renderTree()">
        <div class="side-actions">
          <button class="btn-ok btn-sm" style="flex:1;" onclick="createNewNote()">＋ 新建灵感</button>
          <button class="btn-sub btn-sm" onclick="loadTree()">刷新</button>
        </div>
      </div>
      <div class="tree" id="tree"></div>
    </aside>

    <main class="main">
      <div class="row">
        <input id="file-title" style="flex:1;font-weight:700;" placeholder="文件名（修改后保存即重命名 .md）" onkeydown="if(event.key==='Enter')saveCurrent(true)">
        <button class="btn-ok" onclick="saveCurrent(true)">💾 保存</button>
        <button class="btn-red" onclick="deleteCurrent()">删除</button>
      </div>

      <div class="row">
        <input id="quick-todo" style="flex:1;" placeholder="＋ 记一条今日 ToDo，回车直接写入当前文件..." onkeydown="if(event.key==='Enter')addQuickTodo()">
        <button class="btn-sub" onclick="addQuickTodo()">＋ 待办</button>
      </div>

      <div id="todo-box" class="todo-box hidden"></div>

      <textarea id="editor" class="editor" placeholder="直接写下今天的想法、记录或复盘..." oninput="scheduleAutoSave()"></textarea>

      <div class="meta-bar">
        <span id="meta-path">未打开文件</span>
        <span id="meta-sync">在线就绪</span>
      </div>
    </main>
  </div>
</div>

<div class="toast" id="toast"></div>

<script>
const OFFLINE_QUEUE_KEY = "focus_vault_offline_queue_v1";
const LAST_CACHE_KEY = "focus_vault_cache_v1";
let treeData = {}, currentPath = "", autoSaveTimer = null, deferredPrompt = null;
const collapsedFolders = {};

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}
window.addEventListener("beforeinstallprompt", (e) => {
  e.preventDefault();
  deferredPrompt = e;
  document.getElementById("btn-install").classList.remove("hidden");
});
window.addEventListener("online", () => flushOfflineQueue());

async function installPwa(){
  if (!deferredPrompt) return;
  deferredPrompt.prompt();
  await deferredPrompt.userChoice;
  deferredPrompt = null;
  document.getElementById("btn-install").classList.add("hidden");
}

function toast(msg, isErr=false){
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.color = isErr ? "var(--red)" : "var(--ok)";
  el.style.borderColor = isErr ? "var(--red)" : "var(--ok)";
  el.style.display = "block";
  clearTimeout(window._tt);
  window._tt = setTimeout(() => el.style.display = "none", 2600);
}

function toggleDrawer(force){
  const sb = document.getElementById("sidebar");
  const bd = document.getElementById("backdrop");
  const open = force !== undefined ? force : !sb.classList.contains("open");
  sb.classList.toggle("open", open);
  bd.classList.toggle("open", open);
}

async function api(path, method="GET", body=null){
  const opts = {method, credentials:"same-origin", headers:{"Content-Type":"application/json"}};
  if (body !== null) opts.body = JSON.stringify(body);
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({ok:false, error:"invalid response"}));
  if (res.status === 401){ showLogin(); throw new Error("unauthorized"); }
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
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

function todayStr(){
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

function saveLocalCache(path, content){
  try{
    const cache = JSON.parse(localStorage.getItem(LAST_CACHE_KEY) || "{}");
    cache[path] = content;
    localStorage.setItem(LAST_CACHE_KEY, JSON.stringify(cache));
  }catch(_e){}
}
function queueOfflineSave(path, content){
  try{
    const q = JSON.parse(localStorage.getItem(OFFLINE_QUEUE_KEY) || "{}");
    q[path] = content;
    localStorage.setItem(OFFLINE_QUEUE_KEY, JSON.stringify(q));
    document.getElementById("meta-sync").textContent = "离线已暂存（联网自动同步）";
  }catch(_e){}
}
async function flushOfflineQueue(){
  let q = {};
  try{ q = JSON.parse(localStorage.getItem(OFFLINE_QUEUE_KEY) || "{}"); }catch(_e){}
  const paths = Object.keys(q);
  if (!paths.length) return;
  for (const p of paths){
    try{
      await api("/api/vault/file", "PUT", {path:p, content:q[p]});
      delete q[p];
    }catch(_e){ break; }
  }
  localStorage.setItem(OFFLINE_QUEUE_KEY, JSON.stringify(q));
  if (!Object.keys(q).length){
    document.getElementById("meta-sync").textContent = "✅ 离线内容已自动同步";
    loadTree();
  }
}

async function checkAuth(){
  try{
    const res = await fetch("/api/auth/me", {credentials:"same-origin"});
    const data = await res.json();
    if (data.authenticated){
      showApp();
      await flushOfflineQueue();
      await openToday();
      return;
    }
  }catch(_e){
    // 离线启动时优先回显最近缓存的今日文件，保证零阻力可写
    const p = `每日记录/${todayStr()}.md`;
    const cache = JSON.parse(localStorage.getItem(LAST_CACHE_KEY) || "{}");
    if (cache[p] !== undefined){
      showApp();
      applyFileToEditor(p, cache[p], "离线模式");
      return;
    }
  }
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
    if (!res.ok || !data.ok){ errEl.textContent = data.error || "密码错误"; return; }
    document.getElementById("pwd").value = "";
    showApp();
    await flushOfflineQueue();
    await openToday();
  }catch(e){ errEl.textContent = "网络异常：" + e.message; }
}

async function doLogout(){
  await fetch("/api/auth/logout", {method:"POST", credentials:"same-origin"}).catch(()=>{});
  showLogin();
}

async function loadTree(){
  const q = (document.getElementById("search").value || "").trim();
  const res = await api("/api/vault/tree" + (q ? ("?q=" + encodeURIComponent(q)) : ""));
  treeData = res.tree || {};
  renderTree();
}

function renderTree(){
  const box = document.getElementById("tree");
  box.innerHTML = "";
  const q = (document.getElementById("search").value || "").trim().toLowerCase();
  Object.keys(treeData).forEach(folder => {
    const items = (treeData[folder] || []).filter(f => !q || f.name.toLowerCase().includes(q) || (f.preview || "").toLowerCase().includes(q));
    const hdr = document.createElement("div");
    hdr.className = "folder-hdr";
    const closed = !!collapsedFolders[folder];
    hdr.innerHTML = `<span>${closed ? "▸" : "▾"} 📁 ${esc(folder)}</span><span>${items.length}</span>`;
    hdr.onclick = () => { collapsedFolders[folder] = !collapsedFolders[folder]; renderTree(); };
    box.appendChild(hdr);
    if (!closed){
      items.forEach(f => {
        const el = document.createElement("div");
        el.className = "file-item" + (f.path === currentPath ? " active" : "");
        const ico = folder === "每日记录" ? "📅 " : (folder === "待办清单" ? "✅ " : "📝 ");
        el.textContent = ico + f.name;
        el.onclick = () => { openFile(f.path); toggleDrawer(false); };
        box.appendChild(el);
      });
    }
  });
}

function applyFileToEditor(path, content, syncNote="已同步"){
  currentPath = path;
  const stem = path.split("/").pop().replace(/\\.md$/i, "");
  document.getElementById("file-title").value = stem;
  document.getElementById("editor").value = content;
  document.getElementById("meta-path").textContent = path;
  document.getElementById("meta-sync").textContent = syncNote;
  saveLocalCache(path, content);
  renderCheckboxes(content);
  renderTree();
}

async function openFile(path){
  const res = await api("/api/vault/file?path=" + encodeURIComponent(path));
  applyFileToEditor(res.file.path, res.file.content, "更新于 " + (res.file.updated_at || ""));
}

async function openToday(){
  const res = await api("/api/vault/file?today=" + encodeURIComponent(todayStr()));
  await loadTree();
  applyFileToEditor(res.file.path, res.file.content, "今日记录就绪");
}

async function openTodoList(){
  await loadTree();
  await openFile("待办清单/todo.md");
}

function renderCheckboxes(content){
  const box = document.getElementById("todo-box");
  box.innerHTML = "";
  const lines = (content || "").split(/\\r?\\n/);
  const matches = [];
  lines.forEach((ln, idx) => {
    const m = ln.match(/^(\\s*[-*]\\s+)\\[([ xX])\\](\\s+.*)$/);
    if (m && m[3].trim()) matches.push({idx, done:m[2].toLowerCase()==="x", text:m[3].trim()});
  });
  if (!matches.length){ box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  matches.forEach(item => {
    const row = document.createElement("div");
    row.className = "todo-row" + (item.done ? " done" : "");
    row.innerHTML = `<input type="checkbox" class="todo-chk" ${item.done ? "checked" : ""}><span>${esc(item.text)}</span>`;
    row.querySelector("input").onchange = () => toggleCheckboxLine(item.idx);
    box.appendChild(row);
  });
}

function toggleCheckboxLine(lineIdx){
  const ed = document.getElementById("editor");
  const lines = ed.value.split(/\\r?\\n/);
  if (lineIdx >= 0 && lineIdx < lines.length){
    lines[lineIdx] = lines[lineIdx].replace(/^(\\s*[-*]\\s+)\\[([ xX])\\]/, (_all, p1, mark) => `${p1}[${mark.toLowerCase()==="x" ? " " : "x"}]`);
    ed.value = lines.join("\\n");
    renderCheckboxes(ed.value);
    saveCurrent(false);
  }
}

function addQuickTodo(){
  const inp = document.getElementById("quick-todo");
  const text = inp.value.trim();
  if (!text) return;
  const ed = document.getElementById("editor");
  const lines = ed.value.split(/\\r?\\n/);
  const blankIdx = lines.findIndex(l => /^\\s*-\\s+\\[\\s\\]\\s*$/.test(l));
  if (blankIdx >= 0){
    lines[blankIdx] = `- [ ] ${text}`;
  }else{
    let lastTodo = -1;
    lines.forEach((l, i) => { if (/^\\s*[-*]\\s+\\[[ xX]\\]/.test(l)) lastTodo = i; });
    if (lastTodo >= 0) lines.splice(lastTodo + 1, 0, `- [ ] ${text}`);
    else lines.push(`- [ ] ${text}`);
  }
  ed.value = lines.join("\\n");
  inp.value = "";
  renderCheckboxes(ed.value);
  saveCurrent(false);
}

function scheduleAutoSave(){
  renderCheckboxes(document.getElementById("editor").value);
  clearTimeout(autoSaveTimer);
  autoSaveTimer = setTimeout(() => saveCurrent(false), 900);
}

async function saveCurrent(allowRename){
  if (!currentPath) return;
  const content = document.getElementById("editor").value;
  saveLocalCache(currentPath, content);
  const oldStem = currentPath.split("/").pop().replace(/\\.md$/i, "");
  const newStem = document.getElementById("file-title").value.trim();
  try{
    let targetPath = currentPath;
    if (allowRename && newStem && newStem !== oldStem){
      const folder = currentPath.includes("/") ? currentPath.slice(0, currentPath.lastIndexOf("/")) : "灵感速记";
      const target = `${folder}/${newStem.replace(/[\\\\/:*?"<>|]/g, "_")}.md`;
      await api("/api/vault/file", "PUT", {path:currentPath, content});
      const r = await api("/api/vault/rename", "POST", {old_path:currentPath, new_path:target});
      targetPath = r.file.path;
      currentPath = targetPath;
      document.getElementById("meta-path").textContent = currentPath;
      await loadTree();
      toast("✅ 已重命名并保存");
      return;
    }
    const res = await api("/api/vault/file", "PUT", {path:targetPath, content});
    document.getElementById("meta-sync").textContent = "✅ 已保存 " + (res.file.updated_at || "").slice(11, 16);
    if (allowRename) toast("✅ 已保存");
  }catch(e){
    if (!navigator.onLine || String(e.message).includes("Failed to fetch")){
      queueOfflineSave(currentPath, content);
      if (allowRename) toast("📡 当前离线，已暂存本地，联网自动同步");
    }else{
      toast(e.message, true);
    }
  }
}

async function createNewNote(){
  const title = prompt("输入新灵感标题（将保存至「灵感速记」目录）：");
  if (!title || !title.trim()) return;
  const safe = title.trim().replace(/[\\\\/:*?"<>|]/g, "_");
  const path = `灵感速记/${safe}.md`;
  await api("/api/vault/file", "PUT", {path, content:`# ${title.trim()}\\n\\n`});
  await loadTree();
  await openFile(path);
  toggleDrawer(false);
}

async function deleteCurrent(){
  if (!currentPath || !confirm(`确认删除 ${currentPath} ？`)) return;
  await api("/api/vault/file?path=" + encodeURIComponent(currentPath), "DELETE");
  toast("已删除");
  await openToday();
}

async function backupDrive(){
  try{
    const res = await api("/api/backup/gdrive", "POST", {});
    toast((res.ok ? "☁️ " : "⚠️ ") + res.message, !res.ok);
  }catch(e){ toast(e.message, true); }
}

function esc(s){
  return String(s || "").replace(/[&<>"']/g, m => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[m]));
}

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s"){
    e.preventDefault();
    saveCurrent(true);
  }
});

checkAuth();
</script>
</body>
</html>
"""
