"""局域网手机端服务：
1. 接收 Android MacroDroid 前台 App 心跳（PC + Android 混合行为计算）。
2. 提供零安装移动端网页端（GET /notes）与 REST API（/api/notes, /api/plans），
   让手机浏览器直接打开「灵感速记 + 今日项目/ToDo」并集双 Tab，记录文本、改标题、一键 +1 步，
   并实时同步到电脑端与 Obsidian Vault！
"""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.parse
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .config import MobileTelemetryConfig
from .notes_store import NotesRepository

MOBILE_WEB_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>Focus Switch · 灵感速记 & 今日项目</title>
<style>
  :root{--bg:#0f1720;--card:#182432;--inp:#101822;--bd:#2b3e52;--tx:#edf2f7;--sub:#9fb3c8;--ok:#5ec29a;--amber:#f0b464;--blue:#6ca8f1;--red:#e67e7e;}
  *{box-sizing:border-box;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;}
  body{margin:0;background:var(--bg);color:var(--tx);padding-bottom:32px;}
  .tabs{display:flex;position:sticky;top:0;z-index:10;background:var(--card);border-bottom:1px solid var(--bd);}
  .tab{flex:1;text-align:center;padding:14px 8px;font-weight:700;color:var(--sub);cursor:pointer;border-bottom:3px solid transparent;}
  .tab.active{color:var(--ok);border-bottom-color:var(--ok);}
  .wrap{max-width:720px;margin:0 auto;padding:14px;}
  .panel{display:none;} .panel.active{display:block;}
  .card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px;margin-bottom:12px;}
  input,textarea,select{width:100%;background:var(--inp);color:var(--tx);border:1px solid var(--bd);border-radius:8px;padding:10px;font-size:15px;}
  textarea{min-height:130px;resize:vertical;line-height:1.5;}
  .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:10px;}
  button{border:none;border-radius:8px;padding:10px 14px;font-weight:700;font-size:14px;cursor:pointer;}
  .btn-ok{background:var(--ok);color:#0b1318;} .btn-sub{background:#253649;color:var(--tx);} .btn-red{background:var(--red);color:#111;}
  .note-item{padding:11px;border-radius:10px;background:var(--inp);border:1px solid var(--bd);margin-bottom:8px;cursor:pointer;}
  .note-item.sel{border-color:var(--ok);}
  .note-title{font-weight:700;font-size:15px;}
  .note-meta{font-size:12px;color:var(--sub);margin-top:3px;}
  .bar-bg{height:8px;background:#0e151d;border-radius:6px;overflow:hidden;margin:6px 0;}
  .bar-fg{height:100%;background:var(--ok);}
  .toast{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);background:#213447;color:var(--ok);padding:10px 16px;border-radius:10px;border:1px solid var(--ok);display:none;z-index:20;font-size:13px;}
</style>
</head>
<body>
<div class="tabs">
  <div class="tab active" id="t-notes" onclick="switchTab('notes')">💡 灵感速记 → Obsidian</div>
  <div class="tab" id="t-plans" onclick="switchTab('plans')">🧭 今日预期 & 项目/ToDo</div>
</div>
<div class="wrap">
  <div id="p-notes" class="panel active">
    <div class="card">
      <input id="note-title" placeholder="输入或修改灵感标题（保存后自动同步 Obsidian 文件名）">
      <textarea id="note-content" style="margin-top:8px;" placeholder="直接记录此刻的灵感、表达碎片、待整理想法..."></textarea>
      <div class="row">
        <select id="note-proj" style="flex:1;min-width:140px;"><option value="">（可选）关联短期项目</option></select>
        <button class="btn-ok" onclick="saveNote()">💾 保存</button>
        <button class="btn-sub" onclick="newNote()">＋ 新建</button>
        <button class="btn-red" id="btn-del" style="display:none;" onclick="delNote()">删除</button>
      </div>
    </div>
    <div class="card">
      <input id="search" placeholder="搜索灵感标题或内容..." oninput="renderNotes()">
      <div id="note-list" style="margin-top:10px;"></div>
    </div>
  </div>
  <div id="p-plans" class="panel">
    <div class="card" id="checkin-box">加载今日预期中...</div>
    <div id="proj-list"></div>
  </div>
</div>
<div class="toast" id="toast"></div>
<script>
const params = new URLSearchParams(location.search);
let token = params.get("token") || localStorage.getItem("focus_token") || "";
if (params.get("token")) localStorage.setItem("focus_token", token);
if (!token) { token = prompt("请输入 X-Focus-Token（默认 focus-cat-2026）:") || ""; localStorage.setItem("focus_token", token); }
let notes = [], plans = null, editingId = null;

function toast(msg){const el=document.getElementById("toast");el.textContent=msg;el.style.display="block";setTimeout(()=>el.style.display="none",2600);}
async function api(path, method="GET", body=null){
  const opts={method, headers:{"X-Focus-Token":token,"Content-Type":"application/json"}};
  if(body!==null) opts.body=JSON.stringify(body);
  const res=await fetch(path, opts);
  if(res.status===401){localStorage.removeItem("focus_token");toast("Token 校验失败，请刷新重输");throw new Error("401");}
  return res.json();
}
function switchTab(name){
  ["notes","plans"].forEach(k=>{
    document.getElementById("t-"+k).classList.toggle("active",k===name);
    document.getElementById("p-"+k).classList.toggle("active",k===name);
  });
}
async function loadAll(){
  const [nRes, pRes] = await Promise.all([api("/api/notes"), api("/api/plans")]);
  notes = nRes.notes || []; plans = pRes.plans || {projects:[],today_checkin:{}};
  fillProjectSelect(); renderNotes(); renderPlans();
}
function fillProjectSelect(){
  const sel=document.getElementById("note-proj");
  const cur=sel.value;
  sel.innerHTML='<option value="">（可选）关联短期项目</option>';
  (plans.projects||[]).forEach(p=>{const o=document.createElement("option");o.value=p.id;o.textContent=p.title;sel.appendChild(o);});
  sel.value=cur;
}
function newNote(){
  editingId=null; document.getElementById("note-title").value=""; document.getElementById("note-content").value="";
  document.getElementById("note-proj").value=""; document.getElementById("btn-del").style.display="none"; renderNotes();
}
function selectNote(id){
  const n=notes.find(x=>x.id===id); if(!n) return;
  editingId=n.id; document.getElementById("note-title").value=n.title; document.getElementById("note-content").value=n.content;
  document.getElementById("note-proj").value=n.project_id||""; document.getElementById("btn-del").style.display="inline-block"; renderNotes();
}
function renderNotes(){
  const q=(document.getElementById("search").value||"").toLowerCase();
  const box=document.getElementById("note-list"); box.innerHTML="";
  notes.filter(n=>!q||n.title.toLowerCase().includes(q)||n.content.toLowerCase().includes(q)).forEach(n=>{
    const d=document.createElement("div"); d.className="note-item"+(n.id===editingId?" sel":"");
    d.onclick=()=>selectNote(n.id);
    const preview=(n.content||"").replace(/\\s+/g," ").slice(0,48);
    d.innerHTML=`<div class="note-title">${esc(n.title)}</div><div class="note-meta">${esc(n.updated_at||"")} · ${esc(preview||"（空白正文）")}</div>`;
    box.appendChild(d);
  });
  if(!box.children.length) box.innerHTML='<div style="color:var(--sub);font-size:13px;">还没有灵感，直接在上面记一条吧～</div>';
}
async function saveNote(){
  const title=document.getElementById("note-title").value.trim();
  const content=document.getElementById("note-content").value;
  const project_id=document.getElementById("note-proj").value;
  if(!title && !content.trim()){toast("标题和正文不能同时为空");return;}
  if(editingId){
    await api("/api/notes","PUT",{id:editingId,title:title||"未命名灵感",content,project_id});
    toast("✅ 已更新标题/正文并同步至电脑");
  }else{
    const res=await api("/api/notes","POST",{title,content,project_id,source:"mobile"});
    editingId=res.note.id; document.getElementById("btn-del").style.display="inline-block";
    toast("✅ 新灵感已记录并同步至电脑");
  }
  await loadAll();
}
async function delNote(){
  if(!editingId || !confirm("确认删除这条灵感？")) return;
  await api("/api/notes?id="+encodeURIComponent(editingId),"DELETE");
  newNote(); toast("已删除"); await loadAll();
}
function renderPlans(){
  const chk=plans.today_checkin||{};
  document.getElementById("checkin-box").innerHTML=
    `<div style="font-weight:700;color:var(--amber);">今日预期（${esc(chk.date||"未设定")}）</div>`+
    `<div style="margin-top:6px;font-size:14px;">精力：${esc(chk.energy_level||"normal")} · 边界：${esc(chk.entertainment_budget||"暂未设定")}</div>`;
  const box=document.getElementById("proj-list"); box.innerHTML="";
  (plans.projects||[]).forEach(p=>{
    const pct=Math.min(100,Math.round((p.completed_steps||0)/Math.max(1,p.total_steps||1)*100));
    const el=document.createElement("div"); el.className="card";
    el.innerHTML=`<div style="display:flex;justify-content:space-between;align-items:center;">`+
      `<div style="font-weight:700;">${esc(p.title)}</div>`+
      `<button class="btn-ok" style="padding:6px 10px;font-size:12px;" onclick="bump('${esc(p.id)}')">+1 步</button></div>`+
      `<div class="bar-bg"><div class="bar-fg" style="width:${pct}%"></div></div>`+
      `<div class="note-meta">${pct}% (${p.completed_steps||0}/${p.total_steps||1}) · 疲惫微开头：${esc(p.micro_step_tired||"")}</div>`;
    box.appendChild(el);
  });
}
async function bump(pid){
  await api("/api/plans/bump","POST",{project_id:pid,delta:1});
  toast("🎉 进度已 +1 并同步到电脑！"); await loadAll();
}
function esc(s){return String(s||"").replace(/[&<>"']/g,m=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[m]));}
loadAll();
</script>
</body>
</html>
"""


@dataclass
class MobileState:
    app_name: str = ""
    package_name: str = ""
    screen_on: bool = False
    category: str = "offline"  # "entertainment" | "learning" | "neutral" | "offline"
    updated_at: float = 0.0
    is_fresh: bool = False


def get_lan_ip() -> str:
    """探测本机局域网 IPv4 地址，便于手机端 MacroDroid 与浏览器访问。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
        finally:
            s.close()
    except Exception:
        return "127.0.0.1"


class MobileTelemetryStore:
    """线程安全的手机实时状态存储与分类器。"""

    def __init__(
        self,
        cfg: MobileTelemetryConfig,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.cfg = cfg
        self._clock = clock or time.time
        self._lock = threading.Lock()
        self._state = MobileState()
        self.total_heartbeats: int = 0

    def classify_mobile_app(self, app_name: str, package_name: str, screen_on: bool) -> str:
        if not screen_on:
            return "offline"
        haystack = f"{app_name} {package_name}".lower().strip()
        if not haystack:
            return "neutral"
        if any(k in haystack for k in self.cfg.learning_apps):
            return "learning"
        if any(k in haystack for k in self.cfg.entertainment_apps):
            return "entertainment"
        return "neutral"

    def update(self, app_name: str, package_name: str = "", screen_on: bool = True) -> MobileState:
        now = self._clock()
        cat = self.classify_mobile_app(app_name, package_name, screen_on)
        with self._lock:
            self._state = MobileState(
                app_name=app_name.strip(),
                package_name=package_name.strip(),
                screen_on=bool(screen_on),
                category=cat,
                updated_at=now,
                is_fresh=True,
            )
            self.total_heartbeats += 1
            return MobileState(**asdict(self._state))

    def get_current(self) -> MobileState:
        now = self._clock()
        with self._lock:
            st = MobileState(**asdict(self._state))
        if st.updated_at <= 0 or (now - st.updated_at) > self.cfg.stale_seconds:
            st.is_fresh = False
            st.category = "offline"
            st.screen_on = False
        else:
            st.is_fresh = True
        return st


class MobileTelemetryServer:
    """轻量局域网 HTTP 服务：接收手机心跳 + 提供手机端双 Tab「灵感速记 & 项目/ToDo」页面与 API。"""

    def __init__(
        self,
        cfg: MobileTelemetryConfig,
        store: MobileTelemetryStore,
        status_provider: Callable[[], dict] | None = None,
        notes_repo: NotesRepository | None = None,
        plans_provider: Callable[[], dict[str, Any]] | None = None,
        plans_bumper: Callable[[str, int], dict[str, Any] | None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.store = store
        self.status_provider = status_provider
        self.notes_repo = notes_repo
        self.plans_provider = plans_provider
        self.plans_bumper = plans_bumper
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.bound_port: int = cfg.port

    def start(self) -> bool:
        if not self.cfg.enabled:
            return False

        server_ref = self
        store = self.store
        token = self.cfg.auth_token

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def _send_json(self, code: int, data: dict) -> None:
                body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_html(self, html: str) -> None:
                body = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _check_auth(self, query: dict[str, list[str]]) -> bool:
                if not token:
                    return True
                header_tok = self.headers.get("X-Focus-Token", "").strip()
                query_tok = (query.get("token", [""])[0] or "").strip()
                return header_tok == token or query_tok == token

            def _read_json_body(self) -> dict[str, Any] | None:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 262144)).decode("utf-8") if length > 0 else "{}"
                    return json.loads(raw) if raw.strip() else {}
                except Exception:
                    return None

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                query = urllib.parse.parse_qs(parsed.query)

                if path == "/health":
                    self._send_json(200, {"ok": True})
                    return
                if path in ("/notes", "/"):
                    self._send_html(MOBILE_WEB_HTML)
                    return

                if not self._check_auth(query):
                    self._send_json(401, {"ok": False, "error": "invalid token"})
                    return

                if path == "/api/status":
                    payload = {
                        "ok": True,
                        "mobile": asdict(store.get_current()),
                        "heartbeats": store.total_heartbeats,
                    }
                    if server_ref.status_provider:
                        payload["fusion"] = server_ref.status_provider()
                    self._send_json(200, payload)
                    return

                if path == "/api/notes":
                    if server_ref.notes_repo is None:
                        self._send_json(200, {"ok": True, "notes": []})
                        return
                    q = (query.get("q", [""])[0] or "").strip()
                    notes = [asdict(n) for n in server_ref.notes_repo.list_notes(query=q)]
                    self._send_json(200, {"ok": True, "notes": notes})
                    return

                if path == "/api/plans":
                    plans_data = server_ref.plans_provider() if server_ref.plans_provider else {}
                    self._send_json(200, {"ok": True, "plans": plans_data})
                    return

                self._send_json(404, {"ok": False, "error": "not found"})

            def do_POST(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                path = parsed.path
                query = urllib.parse.parse_qs(parsed.query)

                if not self._check_auth(query):
                    self._send_json(401, {"ok": False, "error": "invalid X-Focus-Token"})
                    return

                data = self._read_json_body()
                if data is None:
                    self._send_json(400, {"ok": False, "error": "invalid json"})
                    return

                if path == "/api/mobile/heartbeat":
                    app_name = str(data.get("app_name", data.get("app", "")))
                    pkg_name = str(data.get("package_name", data.get("package", "")))
                    screen_val = data.get("screen_on", True)
                    screen_on = (
                        screen_val.strip().lower() not in ("false", "0", "off", "no")
                        if isinstance(screen_val, str)
                        else bool(screen_val)
                    )
                    st = store.update(app_name=app_name, package_name=pkg_name, screen_on=screen_on)
                    self._send_json(200, {"ok": True, "mobile": asdict(st)})
                    return

                if path == "/api/notes":
                    if server_ref.notes_repo is None:
                        self._send_json(503, {"ok": False, "error": "notes store not ready"})
                        return
                    note = server_ref.notes_repo.create_note(
                        title=str(data.get("title", "")),
                        content=str(data.get("content", "")),
                        project_id=str(data.get("project_id", "")),
                        source=str(data.get("source", "mobile")),
                    )
                    self._send_json(200, {"ok": True, "note": asdict(note)})
                    return

                if path == "/api/plans/bump":
                    if server_ref.plans_bumper is None:
                        self._send_json(503, {"ok": False, "error": "plans not ready"})
                        return
                    pid = str(data.get("project_id", ""))
                    delta = int(data.get("delta", 1))
                    updated = server_ref.plans_bumper(pid, delta)
                    if updated is None:
                        self._send_json(404, {"ok": False, "error": "project not found"})
                        return
                    self._send_json(200, {"ok": True, "project": updated})
                    return

                self._send_json(404, {"ok": False, "error": "not found"})

            def do_PUT(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                if parsed.path != "/api/notes":
                    self._send_json(404, {"ok": False, "error": "not found"})
                    return
                if not self._check_auth(query):
                    self._send_json(401, {"ok": False, "error": "invalid X-Focus-Token"})
                    return
                if server_ref.notes_repo is None:
                    self._send_json(503, {"ok": False, "error": "notes store not ready"})
                    return
                data = self._read_json_body()
                if data is None or not data.get("id"):
                    self._send_json(400, {"ok": False, "error": "missing id"})
                    return
                updated = server_ref.notes_repo.update_note(
                    note_id=str(data["id"]),
                    title=str(data["title"]) if "title" in data else None,
                    content=str(data["content"]) if "content" in data else None,
                    project_id=str(data["project_id"]) if "project_id" in data else None,
                )
                if updated is None:
                    self._send_json(404, {"ok": False, "error": "note not found"})
                    return
                self._send_json(200, {"ok": True, "note": asdict(updated)})

            def do_DELETE(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                if parsed.path != "/api/notes":
                    self._send_json(404, {"ok": False, "error": "not found"})
                    return
                if not self._check_auth(query):
                    self._send_json(401, {"ok": False, "error": "invalid X-Focus-Token"})
                    return
                if server_ref.notes_repo is None:
                    self._send_json(503, {"ok": False, "error": "notes store not ready"})
                    return
                nid = (query.get("id", [""])[0] or "").strip()
                if not nid:
                    self._send_json(400, {"ok": False, "error": "missing id"})
                    return
                ok = server_ref.notes_repo.delete_note(nid)
                self._send_json(200 if ok else 404, {"ok": ok})

        try:
            self._httpd = ThreadingHTTPServer((self.cfg.host, self.cfg.port), Handler)
            self.bound_port = int(self._httpd.server_address[1])
            self._thread = threading.Thread(
                target=self._httpd.serve_forever, daemon=True, name="MobileTelemetryServer"
            )
            self._thread.start()
            return True
        except OSError:
            self._httpd = None
            return False

    def endpoint_url(self) -> str:
        return f"http://{get_lan_ip()}:{self.bound_port}/api/mobile/heartbeat"

    def mobile_notes_url(self) -> str:
        tok = urllib.parse.quote(self.cfg.auth_token)
        return f"http://{get_lan_ip()}:{self.bound_port}/notes?token={tok}"

    def stop(self) -> None:
        if self._httpd:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
