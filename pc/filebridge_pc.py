# -*- coding: utf-8 -*-
"""
FileBridge 电脑端（Windows）—— 手机 / 电脑 局域网互传文件

功能
  * 电脑 → 手机：把文件加入“共享列表”，手机 App 点击即可下载
  * 手机 → 电脑：手机 App 选择文件上传，自动保存到电脑的“接收文件夹”
  * 自动发现：监听 UDP 8764，手机 App 点“自动查找电脑”即可找到本机
  * 6 位配对码保护，防止同一局域网里的其他人随意访问
  * 没装 App 的手机也能用浏览器打开 http://电脑IP:8765 进行收发

只依赖 Python 标准库，可用 PyInstaller 打包成单个 exe：
  pyinstaller --onefile --windowed --name FileBridge filebridge_pc.py
"""
import hashlib
import json
import os
import queue
import secrets
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote_plus, urlparse

APP_NAME = "FileBridge"
VERSION = "1.0.0"
HTTP_PORT = 8765          # 文件传输端口（被占用时自动往后找）
DISCOVERY_PORT = 8764     # 自动发现端口（UDP）
CHUNK = 1024 * 1024       # 1MB 读写块

_INVALID_CHARS = '<>:"/\\|?*'
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


# ----------------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------------
def human(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def file_id(path):
    return hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:16]


def safe_name(name):
    name = (name or "").replace("\\", "/").split("/")[-1]
    name = "".join("_" if (c in _INVALID_CHARS or ord(c) < 32) else c for c in name)
    name = name.strip().strip(".")
    if not name:
        name = "file_" + time.strftime("%Y%m%d_%H%M%S")
    stem, ext = os.path.splitext(name)
    if stem.upper() in _RESERVED:
        name = "_" + name
    if len(name) > 200:
        name = stem[: 200 - len(ext)] + ext
    return name


def unique_path(folder, name):
    folder = Path(folder)
    stem, ext = os.path.splitext(name)
    candidate = folder / name
    i = 1
    while candidate.exists():
        candidate = folder / f"{stem} ({i}){ext}"
        i += 1
    return candidate


def local_ips():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips or ["127.0.0.1"]


def config_dir():
    base = os.environ.get("APPDATA") or str(Path.home())
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def open_in_explorer(path, select=False):
    import subprocess
    try:
        if sys.platform.startswith("win"):
            if select:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                os.startfile(path)  # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R" if select else "", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path) if select else path])
    except Exception:
        pass


# ----------------------------------------------------------------------------
# 程序状态（共享列表、接收目录、配对码），保存在 %APPDATA%\FileBridge\config.json
# ----------------------------------------------------------------------------
class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.cfg_path = config_dir() / "config.json"
        self.shared = {}  # id -> 绝对路径
        self.pin = ""
        self.recv_dir = str(Path.home() / "Downloads" / "FileBridge")
        self.events = queue.Queue()
        self._load()

    def _load(self):
        try:
            data = json.loads(self.cfg_path.read_text("utf-8"))
        except Exception:
            data = {}
        self.pin = data.get("pin") or f"{secrets.randbelow(1_000_000):06d}"
        self.recv_dir = data.get("recv_dir") or self.recv_dir
        for p in data.get("shared", []):
            if os.path.isfile(p):
                self.shared[file_id(p)] = os.path.abspath(p)
        self.save()

    def save(self):
        with self.lock:
            data = {"pin": self.pin, "recv_dir": self.recv_dir, "shared": list(self.shared.values())}
        try:
            self.cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
        except Exception:
            pass

    def new_pin(self):
        self.pin = f"{secrets.randbelow(1_000_000):06d}"
        self.save()

    def add(self, paths):
        n = 0
        with self.lock:
            for p in paths:
                if os.path.isfile(p):
                    self.shared[file_id(p)] = os.path.abspath(p)
                    n += 1
        self.save()
        return n

    def remove(self, ids):
        with self.lock:
            for i in ids:
                self.shared.pop(i, None)
        self.save()

    def clear(self):
        with self.lock:
            self.shared.clear()
        self.save()

    def get_path(self, fid):
        with self.lock:
            p = self.shared.get(fid)
        return p if p and os.path.isfile(p) else None

    def list_files(self):
        with self.lock:
            items = list(self.shared.items())
        out = []
        for fid, p in items:
            try:
                st = os.stat(p)
            except OSError:
                continue
            out.append({"id": fid, "name": os.path.basename(p), "size": st.st_size, "mtime": int(st.st_mtime)})
        out.sort(key=lambda x: x["name"].lower())
        return out

    def emit(self, kind, msg, extra=None):
        self.events.put((kind, msg, extra))


# ----------------------------------------------------------------------------
# HTTP 服务
# ----------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{VERSION}"
    protocol_version = "HTTP/1.1"
    _save_lock = threading.Lock()

    def log_message(self, *args):
        pass

    @property
    def state(self):
        return self.server.state

    # ---- 响应辅助 ----
    def _send_bytes(self, body, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, obj, code=200):
        self._send_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", code)

    def _error(self, code, msg):
        self.close_connection = True
        try:
            self._send_json({"ok": False, "error": msg}, code)
        except Exception:
            pass

    def _authorized(self, qs):
        pin = self.headers.get("X-Pin") or (qs.get("pin") or [""])[0]
        return secrets.compare_digest(pin.strip().encode(), self.state.pin.encode())

    # ---- GET ----
    def do_GET(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path in ("/", "/index.html"):
            return self._send_bytes(INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
        if u.path == "/api/info":
            return self._send_json({"app": APP_NAME, "version": VERSION, "name": socket.gethostname()})
        if u.path == "/api/files":
            if not self._authorized(qs):
                return self._error(401, "配对码错误")
            return self._send_json({"ok": True, "files": self.state.list_files()})
        if u.path == "/download":
            if not self._authorized(qs):
                return self._error(401, "配对码错误")
            return self._download((qs.get("id") or [""])[0])
        return self._error(404, "not found")

    def _download(self, fid):
        path = self.state.get_path(fid)
        if not path:
            return self._error(404, "文件不存在或已被移出共享列表")
        name = os.path.basename(path)
        size = os.path.getsize(path)
        ascii_name = name.encode("ascii", "ignore").decode().replace('"', "").strip()
        if not ascii_name or ascii_name.startswith("."):
            ascii_name = "download" + os.path.splitext(name)[1].encode("ascii", "ignore").decode()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}")
        self.end_headers()
        peer = self.client_address[0]
        self.state.emit("info", f"手机 {peer} 正在下载：{name}（{human(size)}）")
        try:
            with open(path, "rb") as f:
                while True:
                    buf = f.read(CHUNK)
                    if not buf:
                        break
                    self.wfile.write(buf)
            self.state.emit("info", f"已发送给手机：{name}")
        except (ConnectionError, OSError):
            self.close_connection = True
            self.state.emit("info", f"下载中断：{name}")

    # ---- POST /upload ：请求体即文件内容，文件名放在 X-Filename（URL 编码）----
    def do_POST(self):
        u = urlparse(self.path)
        qs = parse_qs(u.query)
        if u.path != "/upload":
            return self._error(404, "not found")
        if not self._authorized(qs):
            return self._error(401, "配对码错误")

        raw_name = self.headers.get("X-Filename") or (qs.get("name") or [""])[0]
        name = safe_name(unquote_plus(raw_name))
        recv = Path(self.state.recv_dir)
        try:
            recv.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return self._error(500, f"无法创建接收文件夹：{e}")

        tmp = recv / f".{secrets.token_hex(6)}.part"
        total = 0
        try:
            with open(tmp, "wb") as f:
                if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
                    total = self._read_chunked(f)
                else:
                    remaining = int(self.headers.get("Content-Length") or 0)
                    while remaining > 0:
                        buf = self.rfile.read(min(CHUNK, remaining))
                        if not buf:
                            raise ConnectionError("连接中断")
                        f.write(buf)
                        remaining -= len(buf)
                        total += len(buf)
            with Handler._save_lock:
                final = unique_path(recv, name)
                os.replace(tmp, final)
        except Exception as e:
            try:
                tmp.unlink()
            except OSError:
                pass
            self.state.emit("error", f"接收失败：{name}（{e}）")
            return self._error(500, str(e))

        self.state.emit("recv", f"收到手机文件：{final.name}（{human(total)}）", str(final))
        self._send_json({"ok": True, "name": final.name, "size": total})

    def _read_chunked(self, f):
        total = 0
        while True:
            line = self.rfile.readline(65537)
            if not line:
                raise ConnectionError("连接中断")
            size = int(line.split(b";")[0].strip() or b"0", 16)
            if size == 0:
                while True:  # 读掉 trailer
                    tail = self.rfile.readline(65537)
                    if tail in (b"\r\n", b"\n", b""):
                        return total
            remaining = size
            while remaining > 0:
                buf = self.rfile.read(min(CHUNK, remaining))
                if not buf:
                    raise ConnectionError("连接中断")
                f.write(buf)
                remaining -= len(buf)
                total += len(buf)
            self.rfile.readline()  # 块末尾的 CRLF


def start_server(state):
    last_err = None
    for port in range(HTTP_PORT, HTTP_PORT + 20):
        try:
            srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
            break
        except OSError as e:
            last_err = e
    else:
        raise RuntimeError(f"没有可用端口：{last_err}")
    srv.daemon_threads = True
    srv.state = state
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def start_discovery(state, http_port):
    def loop():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("", DISCOVERY_PORT))
        except OSError as e:
            state.emit("error", f"自动发现不可用（UDP {DISCOVERY_PORT} 被占用：{e}），手机可手动输入地址")
            return
        reply = f"FILEBRIDGE|{http_port}|{socket.gethostname()}".encode("utf-8")
        while True:
            try:
                data, addr = s.recvfrom(1024)
                if data.strip().startswith(b"FILEBRIDGE_DISCOVER"):
                    s.sendto(reply, addr)
            except OSError:
                time.sleep(0.5)

    threading.Thread(target=loop, daemon=True).start()


# ----------------------------------------------------------------------------
# 图形界面（tkinter）
# ----------------------------------------------------------------------------
def run_gui(state, server, port):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    root = tk.Tk()
    root.title(f"{APP_NAME} 电脑端 v{VERSION} —— 手机电脑互传文件")
    root.geometry("800x660")
    root.minsize(660, 540)
    ui_font = ("Microsoft YaHei UI", 10)
    big_font = ("Microsoft YaHei UI", 15, "bold")
    root.option_add("*Font", ui_font)
    style = ttk.Style()
    style.configure(".", font=ui_font)

    # ---- 连接信息 ----
    info = ttk.LabelFrame(root, text=" 手机连接信息 ", padding=10)
    info.pack(fill="x", padx=12, pady=(12, 6))
    addr_var, pin_var = tk.StringVar(), tk.StringVar()

    def refresh_info():
        addr_var.set("    ".join(f"{ip}:{port}" for ip in local_ips()))
        pin_var.set(state.pin)

    def change_pin():
        if messagebox.askyesno("更换配对码", "更换后，手机端需要重新输入新的配对码，确定吗？"):
            state.new_pin()
            refresh_info()

    ttk.Label(info, text="电脑地址：").grid(row=0, column=0, sticky="w")
    tk.Label(info, textvariable=addr_var, font=big_font, fg="#1565c0").grid(row=0, column=1, sticky="w")
    ttk.Button(info, text="刷新地址", command=refresh_info).grid(row=0, column=2, padx=4)
    ttk.Label(info, text="配对码：").grid(row=1, column=0, sticky="w")
    tk.Label(info, textvariable=pin_var, font=big_font, fg="#c62828").grid(row=1, column=1, sticky="w")
    ttk.Button(info, text="更换配对码", command=change_pin).grid(row=1, column=2, padx=4)
    tip = ("① 手机和电脑连接同一个 Wi-Fi（或电脑连手机热点）\n"
           "② 打开手机 FileBridge App → 点“自动查找电脑” → 输入上面的配对码 → 连接\n"
           "③ 没装 App 也可以：用手机浏览器打开  http://电脑地址")
    ttk.Label(info, text=tip, foreground="#555").grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))
    info.columnconfigure(1, weight=1)

    # ---- 发送给手机 ----
    share = ttk.LabelFrame(root, text=" 发送给手机的文件 ", padding=8)
    share.pack(fill="both", expand=True, padx=12, pady=6)
    lb_wrap = ttk.Frame(share)
    lb_wrap.pack(fill="both", expand=True)
    share_lb = tk.Listbox(lb_wrap, selectmode="extended", activestyle="none", height=8)
    sb = ttk.Scrollbar(lb_wrap, command=share_lb.yview)
    share_lb.config(yscrollcommand=sb.set)
    share_lb.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    share_ids = []

    def refresh_share():
        share_lb.delete(0, "end")
        share_ids.clear()
        files = state.list_files()
        for f in files:
            share_ids.append(f["id"])
            share_lb.insert("end", f"  {f['name']}      （{human(f['size'])}）")
        share.config(text=f" 发送给手机的文件（{len(files)} 个，手机 App 里点一下即可下载） ")

    def add_files():
        paths = filedialog.askopenfilenames(title="选择要发送给手机的文件")
        if paths:
            n = state.add(paths)
            refresh_share()
            status_var.set(f"已添加 {n} 个文件，手机端点“刷新”即可看到")

    def add_folder():
        d = filedialog.askdirectory(title="选择文件夹（会添加其中所有文件）")
        if d:
            paths = [os.path.join(r, fn) for r, _, fs in os.walk(d) for fn in fs]
            n = state.add(paths)
            refresh_share()
            status_var.set(f"已添加 {n} 个文件")

    def remove_sel():
        ids = [share_ids[i] for i in share_lb.curselection()]
        if ids:
            state.remove(ids)
            refresh_share()

    def clear_all():
        if share_ids and messagebox.askyesno("清空", "从共享列表中移除全部文件？（不会删除电脑上的原文件）"):
            state.clear()
            refresh_share()

    bar = ttk.Frame(share)
    bar.pack(fill="x", pady=(6, 0))
    ttk.Button(bar, text="＋ 添加文件…", command=add_files).pack(side="left")
    ttk.Button(bar, text="＋ 添加文件夹…", command=add_folder).pack(side="left", padx=6)
    ttk.Button(bar, text="移除选中", command=remove_sel).pack(side="left")
    ttk.Button(bar, text="清空列表", command=clear_all).pack(side="left", padx=6)

    # ---- 从手机接收 ----
    recv = ttk.LabelFrame(root, text=" 从手机接收的文件 ", padding=8)
    recv.pack(fill="both", expand=True, padx=12, pady=6)
    dir_var = tk.StringVar(value=state.recv_dir)
    top = ttk.Frame(recv)
    top.pack(fill="x")
    ttk.Label(top, text="保存到：").pack(side="left")
    ttk.Label(top, textvariable=dir_var, foreground="#2e7d32").pack(side="left", fill="x", expand=True)

    def open_dir():
        Path(state.recv_dir).mkdir(parents=True, exist_ok=True)
        open_in_explorer(state.recv_dir)

    def change_dir():
        d = filedialog.askdirectory(title="选择接收文件夹", initialdir=state.recv_dir)
        if d:
            state.recv_dir = d
            state.save()
            dir_var.set(d)

    ttk.Button(top, text="打开文件夹", command=open_dir).pack(side="right")
    ttk.Button(top, text="更改…", command=change_dir).pack(side="right", padx=6)
    recv_lb = tk.Listbox(recv, activestyle="none", height=6)
    recv_lb.pack(fill="both", expand=True, pady=(6, 0))
    recv_paths = []

    def on_recv_dclick(_e):
        sel = recv_lb.curselection()
        if sel and sel[0] < len(recv_paths):
            open_in_explorer(recv_paths[sel[0]], select=True)

    recv_lb.bind("<Double-Button-1>", on_recv_dclick)
    ttk.Label(recv, text="提示：双击记录可在文件夹中定位该文件", foreground="#777").pack(anchor="w")

    # ---- 状态栏 ----
    status_var = tk.StringVar(value=f"服务已启动，端口 {port}，等待手机连接…")
    ttk.Label(root, textvariable=status_var, relief="sunken", anchor="w", padding=(8, 3)).pack(fill="x", side="bottom")

    def poll():
        try:
            while True:
                kind, msg, extra = state.events.get_nowait()
                if kind == "recv":
                    recv_paths.insert(0, extra)
                    recv_lb.insert(0, f"  {time.strftime('%H:%M:%S')}   {msg}")
                status_var.set(msg)
        except queue.Empty:
            pass
        root.after(200, poll)

    def on_close():
        try:
            threading.Thread(target=server.shutdown, daemon=True).start()
        finally:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    refresh_info()
    refresh_share()
    poll()
    root.mainloop()


def main():
    state = State()
    server, port = start_server(state)
    start_discovery(state, port)
    if "--nogui" in sys.argv:
        print(f"{APP_NAME} 已启动：" + "  ".join(f"http://{ip}:{port}" for ip in local_ips()))
        print(f"配对码：{state.pin}    接收文件夹：{state.recv_dir}")
        try:
            while True:
                kind, msg, _ = state.events.get()
                print(msg)
        except KeyboardInterrupt:
            pass
        return
    run_gui(state, server, port)


# ----------------------------------------------------------------------------
# 手机浏览器网页（没装 App 时备用）
# ----------------------------------------------------------------------------
INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>FileBridge 手机电脑互传</title>
<style>
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;background:#f3f5f9;color:#222}
header{background:#1565c0;color:#fff;padding:14px 16px;font-size:18px;font-weight:600}
.card{background:#fff;margin:12px;border-radius:12px;padding:14px;box-shadow:0 1px 4px rgba(0,0,0,.08)}
h3{margin:0 0 10px;font-size:16px}
button,.btn{background:#1565c0;color:#fff;border:0;border-radius:8px;padding:10px 14px;font-size:15px}
input[type=text]{font-size:16px;padding:9px;border:1px solid #ccc;border-radius:8px;width:9em}
.item{display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid #eee}
.item:last-child{border:0}.name{word-break:break-all;margin-right:8px}.size{color:#888;font-size:13px}
a.dl{background:#2e7d32;color:#fff;text-decoration:none;border-radius:8px;padding:8px 12px;white-space:nowrap}
progress{width:100%;height:14px}#msg{color:#555;font-size:14px;margin-top:8px;white-space:pre-line}
</style></head><body>
<header>FileBridge · 手机电脑互传</header>
<div class="card" id="pinCard" style="display:none">
  <h3>请输入电脑端显示的配对码</h3>
  <input type="text" id="pin" inputmode="numeric" maxlength="6"> <button onclick="savePin()">确定</button>
</div>
<div class="card">
  <h3>📤 发送手机文件到电脑</h3>
  <input type="file" id="file" multiple><br><br>
  <button onclick="upload()">开始发送</button>
  <progress id="prog" value="0" max="100" style="display:none"></progress>
  <div id="msg"></div>
</div>
<div class="card">
  <h3>📥 电脑共享的文件 <button style="float:right;padding:6px 10px" onclick="load()">刷新</button></h3>
  <div id="list">加载中…</div>
</div>
<script>
let pin = localStorage.getItem('fb_pin') || '';
function q(p){return p + (p.indexOf('?')<0?'?':'&') + 'pin=' + encodeURIComponent(pin);}
function human(n){const u=['B','KB','MB','GB'];let i=0;while(n>=1024&&i<3){n/=1024;i++;}return (i?n.toFixed(1):n)+' '+u[i];}
function askPin(){document.getElementById('pinCard').style.display='block';}
function savePin(){pin=document.getElementById('pin').value.trim();localStorage.setItem('fb_pin',pin);document.getElementById('pinCard').style.display='none';load();}
async function load(){
  const box=document.getElementById('list');
  try{
    const r=await fetch(q('/api/files'));
    if(r.status==401){askPin();box.textContent='需要配对码';return;}
    const d=await r.json();box.innerHTML='';
    if(!d.files.length){box.textContent='电脑端还没有添加共享文件';return;}
    for(const f of d.files){
      const row=document.createElement('div');row.className='item';
      const left=document.createElement('div');
      const n=document.createElement('div');n.className='name';n.textContent=f.name;
      const s=document.createElement('div');s.className='size';s.textContent=human(f.size);
      left.appendChild(n);left.appendChild(s);
      const a=document.createElement('a');a.className='dl';a.textContent='下载';
      a.href=q('/download?id='+encodeURIComponent(f.id));a.setAttribute('download',f.name);
      row.appendChild(left);row.appendChild(a);box.appendChild(row);
    }
  }catch(e){box.textContent='连接失败：'+e;}
}
function sendOne(file){
  return new Promise((res,rej)=>{
    const x=new XMLHttpRequest();x.open('POST','/upload');
    x.setRequestHeader('X-Pin',pin);x.setRequestHeader('X-Filename',encodeURIComponent(file.name));
    x.upload.onprogress=e=>{if(e.lengthComputable)document.getElementById('prog').value=e.loaded*100/e.total;};
    x.onload=()=>x.status==200?res():rej(x.status==401?'配对码错误':'HTTP '+x.status);
    x.onerror=()=>rej('网络错误');x.send(file);
  });
}
async function upload(){
  const files=document.getElementById('file').files,msg=document.getElementById('msg'),p=document.getElementById('prog');
  if(!files.length){msg.textContent='请先选择文件';return;}
  if(!pin){askPin();return;}
  p.style.display='block';let ok=0;
  for(let i=0;i<files.length;i++){
    msg.textContent='正在发送 ('+(i+1)+'/'+files.length+')：'+files[i].name;p.value=0;
    try{await sendOne(files[i]);ok++;}catch(e){msg.textContent+='\n失败：'+e;if(e=='配对码错误'){askPin();break;}}
  }
  msg.textContent+='\n完成：成功 '+ok+' / '+files.length+' 个';
}
if(!pin)askPin();load();
</script></body></html>
"""

if __name__ == "__main__":
    main()
