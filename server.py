#!/usr/bin/env python3
"""Agent Pad server: a relay between coding-agent hooks (Claude Code, TRAE) and a web page on an iPad.

Python standard library only. One process, many threads. A hook call blocks here
until a button is pressed on the iPad (or a timeout / disconnect happens).

Configuration (environment variables, all optional):
  AGENTPAD_HOST             listen address, default 0.0.0.0 (LAN)
  AGENTPAD_PORT             port, default 8765
  AGENTPAD_ALLOW_NETS       extra allowed client networks, comma-separated CIDRs. By default only
                            loopback / private / link-local sources are served, everything else gets 403
                            (e.g. add 100.64.0.0/10 for Tailscale)
  AGENTPAD_TOKEN            access token; if unset, read <DATA_DIR>/token, or generate one
  AGENTPAD_DATA_DIR         data directory (token, log), default ~/.agentpad
  AGENTPAD_PERM_TIMEOUT     max seconds to wait for a permission answer, default 120
  AGENTPAD_TIMEOUT_ACTION   on timeout: "terminal" (fall back to the terminal dialog, default) or "deny"
  AGENTPAD_STOP_WAIT        seconds to wait for "Continue" after Stop, default 30; 0 disables it
  AGENTPAD_CONTINUE_REASON  text fed to Claude on "Continue", default "Please continue."

Note: code comments below are partly in Chinese (the author's first language); English is welcome in PRs.
"""
import hmac
import ipaddress
import json
import os
import secrets
import select
import socket
import socketserver
import sys
import threading
import time
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


DATA_DIR = os.path.expanduser(os.environ.get("AGENTPAD_DATA_DIR", "~/.agentpad"))
HOST = os.environ.get("AGENTPAD_HOST", "0.0.0.0")
PORT = env_int("AGENTPAD_PORT", 8765)
PERM_TIMEOUT = env_int("AGENTPAD_PERM_TIMEOUT", 120)
STOP_WAIT = env_int("AGENTPAD_STOP_WAIT", 30)
TIMEOUT_ACTION = os.environ.get("AGENTPAD_TIMEOUT_ACTION", "terminal")
if TIMEOUT_ACTION not in ("terminal", "deny"):
    TIMEOUT_ACTION = "terminal"
CONTINUE_REASON = os.environ.get("AGENTPAD_CONTINUE_REASON", "Please continue.")
# 这些工具的"批准"会绕过它们自己的交互(例如提问选项),一律交还终端处理。
SKIP_TOOLS = {"AskUserQuestion"}
MAX_BODY = 1024 * 1024
SESSION_TTL = 6 * 3600


def parse_nets(spec):
    nets = []
    for part in (spec or "").split(","):
        part = part.strip()
        if part:
            try:
                nets.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                sys.stderr.write("Ignoring invalid AGENTPAD_ALLOW_NETS entry: %r\n" % part)
    return nets


# 只服务局域网:默认拒绝一切非私有/回环/链路本地来源。额外放行的网段(如 Tailscale 的
# 100.64.0.0/10)用 AGENTPAD_ALLOW_NETS="100.64.0.0/10,..." 显式开启。
EXTRA_NETS = parse_nets(os.environ.get("AGENTPAD_ALLOW_NETS", ""))


def client_allowed(ip, extra_nets=None):
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped is not None:
        a = a.ipv4_mapped
    if a.is_loopback or a.is_link_local or (a.is_private and not a.is_global):
        # is_private 对 100.64.0.0/10 等共享地址空间为 False,故不会被误放行
        return True
    return any(a in n for n in (EXTRA_NETS if extra_nets is None else extra_nets) if n.version == a.version)

LOCK = threading.Lock()
SESSIONS = {}   # session_id -> dict
PENDING = {}    # request id -> Pending
LOG_LOCK = threading.Lock()


def now():
    return time.time()


def clip(s, n):
    s = "" if s is None else str(s)
    return s if len(s) <= n else s[:n] + "…(已截断)"


def log(msg):
    line = "%s %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with LOG_LOCK:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(os.path.join(DATA_DIR, "agentpad.log"), "a", encoding="utf-8") as f:
                f.write(line)
    except OSError:
        pass
    sys.stderr.write(line)


def load_token():
    t = os.environ.get("AGENTPAD_TOKEN")
    if t:
        return t
    path = os.path.join(DATA_DIR, "token")
    try:
        with open(path, encoding="utf-8") as f:
            t = f.read().strip()
        if t:
            return t
    except OSError:
        pass
    os.makedirs(DATA_DIR, exist_ok=True)
    t = secrets.token_urlsafe(16)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(t + "\n")
    return t


TOKEN = ""


# ---------------------------------------------------------------- 状态

class Pending(object):
    """一个等待 iPad 决定的请求(权限请求,或 Stop 后的继续窗口)。"""

    def __init__(self, kind, sid, timeout, tool="", detail=""):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind            # "permission" | "stop"
        self.sid = sid
        self.tool = tool
        self.detail = detail
        self.created = now()
        self.deadline = self.created + timeout
        self.event = threading.Event()
        self.done = False
        self.result = None
        self.message = ""           # iPad 上随决定一起输入的文字(拒绝理由 / 继续指令)

    def resolve(self, result):
        """原子地给出结果;已有结果则返回 False。调用方须持有 LOCK。"""
        if self.done:
            return False
        self.done = True
        self.result = result
        self.event.set()
        return True


def get_session(payload):
    """取/建会话并刷新。调用方须持有 LOCK。"""
    sid = payload.get("session_id") or "default"
    t = now()
    for k in [k for k, v in SESSIONS.items() if t - v["updated"] > SESSION_TTL]:
        if not any(p.sid == k and not p.done for p in PENDING.values()):
            del SESSIONS[k]
    s = SESSIONS.get(sid)
    if s is None:
        s = {"sid": sid, "project": "?", "cwd": "", "state": "idle", "updated": t,
             "agent": payload.get("agent") or "Claude Code",
             "last_output": "", "last_prompt": "", "last_tool": "", "note": "", "error": "",
             "queued": [],   # messages queued from the iPad, delivered at the next hook opportunity
             "stopped": False}
        SESSIONS[sid] = s
    if payload.get("agent"):
        s["agent"] = payload["agent"]
    cwd = payload.get("cwd") or s["cwd"]
    if cwd:
        s["cwd"] = cwd
        s["project"] = os.path.basename(cwd.rstrip("/")) or cwd
    s["updated"] = t
    return s


def summarize_tool(name, tool_input):
    ti = tool_input if isinstance(tool_input, dict) else {}
    # Claude Code calls the shell tool "Bash", TRAE calls it "RunCommand"
    if name in ("Bash", "RunCommand") and (ti.get("command") or ti.get("cmd")):
        detail = str(ti.get("command") or ti.get("cmd"))
        if ti.get("description"):
            detail = "%s\n\n# %s" % (detail, ti["description"])
    elif ti.get("file_path"):
        detail = str(ti["file_path"])
    elif ti.get("url"):
        detail = str(ti["url"])
    elif ti.get("pattern"):
        detail = str(ti["pattern"])
    else:
        try:
            detail = json.dumps(ti, ensure_ascii=False)
        except (TypeError, ValueError):
            detail = str(ti)
    return clip(detail, 800)


def peer_closed(sock):
    """hook 进程被杀(例如你在终端按了 Esc)时,连接会被对端关闭。"""
    try:
        r, _, _ = select.select([sock], [], [], 0)
        if r:
            return sock.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True
    return False


def wait_for(p, conn):
    """阻塞到 iPad 决定 / 超时 / hook 断开。返回结果字符串。"""
    while not p.done:
        remaining = p.deadline - now()
        if remaining <= 0:
            break
        if p.event.wait(min(1.0, remaining)):
            break
        if peer_closed(conn):
            with LOCK:
                p.resolve("disconnected")
            break
    with LOCK:
        p.resolve("timeout")   # 若已有结果则无效,以先到者为准
        return p.result


I18N = {
    "en": {
        "idle": "Idle",
        "wait_events": "Waiting for agent events…",
        "needs_approval": "Needs approval: %s",
        "more_queued": "%d more request(s) queued",
        "done": "%s replied — waiting for you",
        "no_text": "(no text output this turn)",
        "working": "%s is working…",
        "last_tool": "Last tool: %s",
        "error": "Error / timeout",
        "timeout_terminal": "No reply to the permission request (%s) within %d s. "
                            "Fell back to the terminal — please answer it there.",
        "timeout_deny": "No reply to the permission request (%s) within %d s. It was denied.",
        "stopped": "Denied from the iPad and interrupted this turn.",
    },
    "zh": {
        "idle": "空闲",
        "wait_events": "等待 Agent 的事件…",
        "needs_approval": "等待批准: %s",
        "more_queued": "还有 %d 个请求排队",
        "done": "%s 已回复,等你输入",
        "no_text": "(本轮没有文字输出)",
        "working": "%s 正在工作…",
        "last_tool": "最近工具: %s",
        "error": "出错 / 超时",
        "timeout_terminal": "权限请求(%s)等待 %d 秒无回复。已回退到终端,请到终端处理。",
        "timeout_deny": "权限请求(%s)等待 %d 秒无回复。已拒绝。",
        "stopped": "已从 iPad 拒绝并中断了这一轮。",
    },
}


def tr(lang, key):
    return I18N.get(lang, I18N["en"])[key]


def build_view(lang="en"):
    with LOCK:
        t = now()
        perms = sorted((p for p in PENDING.values() if p.kind == "permission" and not p.done),
                       key=lambda p: p.created)
        req = perms[0] if perms else None
        if req is not None:
            s = SESSIONS.get(req.sid)
        else:
            s = max(SESSIONS.values(), key=lambda v: v["updated"]) if SESSIONS else None
        out = {"server_time": t, "perm_timeout": PERM_TIMEOUT, "request": None,
               "continue_id": None, "pending_count": len(perms),
               "sessions": len(SESSIONS), "sid": "", "queued": 0, "agent": ""}
        if s is None:
            out.update(state="idle", project="", title=tr(lang, "idle"), sub="", text=tr(lang, "wait_events"))
            return out
        state = s["state"]
        agent = s.get("agent") or "Agent"
        out.update(state=state, project=s["project"], session=s["sid"][:8], sub="", updated=s["updated"],
                   sid=s["sid"], queued=len(s["queued"]), agent=agent)
        if req is not None:
            out["request"] = {"id": req.id, "tool": req.tool, "remaining": max(0, int(req.deadline - t))}
            out["title"] = tr(lang, "needs_approval") % req.tool
            out["text"] = req.detail
            out["sub"] = (tr(lang, "more_queued") % (len(perms) - 1)) if len(perms) > 1 else ""
            return out
        stops = [p for p in PENDING.values()
                 if p.kind == "stop" and not p.done and p.sid == s["sid"]]
        if stops:
            out["continue_id"] = stops[0].id
            out["continue_remaining"] = max(0, int(stops[0].deadline - t))
        if state == "done":
            out["title"] = tr(lang, "done") % agent
            out["text"] = s["last_output"] or tr(lang, "no_text")
        elif state == "working":
            out["title"] = tr(lang, "working") % agent
            out["sub"] = (tr(lang, "last_tool") % s["last_tool"]) if s["last_tool"] else ""
            out["text"] = s["last_output"] or s["last_prompt"] or ""
        elif state == "error":
            out["title"] = tr(lang, "error")
            err = s["error"]   # ("timeout", tool, seconds, action)
            out["text"] = tr(lang, "timeout_deny" if err and err[3] == "deny" else "timeout_terminal") % (
                err[1], err[2]) if err else ""
        else:
            out["title"] = tr(lang, "idle")
            out["text"] = tr(lang, "stopped") if s["stopped"] else (s["last_output"] or tr(lang, "wait_events"))
        if s["note"]:
            out["sub"] = (out["sub"] + "  ·  " if out["sub"] else "") + s["note"]
        return out


MAX_MSG = 2000
MAX_QUEUE = 5


def inject_text(msgs):
    return ("The user sent the following message(s) from their iPad (Agent Pad) while you were "
            "working. Treat them as the user's instructions:\n" + "\n".join("- " + m for m in msgs))


def pop_queue(s):
    """取走并清空会话的排队留言。调用方须持有 LOCK。"""
    msgs = s["queued"]
    s["queued"] = []
    return msgs


def post_message(body, ip):
    """iPad 发来一段文字。mode: deny(拒绝并说明) / continue(发送并继续) / queue(排队)。"""
    text = body.get("text")
    mode = body.get("mode")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_MSG or mode not in ("deny", "continue", "queue"):
        return 400, {"ok": False, "error": "bad_request"}
    text = text.strip()
    if mode in ("deny", "continue"):
        pid = body.get("id")
        if not isinstance(pid, str):
            return 400, {"ok": False, "error": "bad_request"}
        return decide(pid, "deny" if mode == "deny" else "continue", ip, text)
    sid = body.get("sid")
    with LOCK:
        s = SESSIONS.get(sid) if isinstance(sid, str) else None
        if s is None:
            log("MESSAGE stale-session ip=%s" % ip)
            return 409, {"ok": False, "error": "stale"}
        if len(s["queued"]) >= MAX_QUEUE:
            return 429, {"ok": False, "error": "queue_full"}
        s["queued"].append(text)
        log("MESSAGE QUEUED sid=%s ip=%s %s" % (sid[:8], ip, clip(text, 120).replace("\n", " ")))
    return 200, {"ok": True, "queued": True}


def decide(pid, action, ip, message=""):
    """iPad 提交决定。返回 (http_status, body)。"""
    with LOCK:
        p = PENDING.get(pid)
        if p is None or p.done:
            log("DECISION stale id=%s action=%s ip=%s" % (pid, action, ip))
            return 409, {"ok": False, "error": "stale"}
        valid = {"permission": ("approve", "deny", "stop"), "stop": ("continue",)}[p.kind]
        if action not in valid:
            log("DECISION invalid id=%s action=%s kind=%s ip=%s" % (pid, action, p.kind, ip))
            return 400, {"ok": False, "error": "invalid_action"}
        p.message = message
        p.resolve(action)
        log("DECISION %s id=%s kind=%s tool=%s sid=%s ip=%s%s" % (
            action.upper(), pid, p.kind, p.tool or "-", p.sid[:8], ip,
            (" msg=" + clip(message, 120).replace("\n", " ")) if message else ""))
    return 200, {"ok": True}


# ---------------------------------------------------------------- hook 处理

def hook_permission(payload, conn):
    tool = payload.get("tool_name") or "?"
    if tool in SKIP_TOOLS:
        return {"action": "none", "reason": "skipped"}
    detail = summarize_tool(tool, payload.get("tool_input"))
    with LOCK:
        s = get_session(payload)
        p = Pending("permission", s["sid"], PERM_TIMEOUT, tool, detail)
        PENDING[p.id] = p
        s["state"] = "waiting_approval"
        s["error"] = ""
    log("REQUEST id=%s tool=%s sid=%s %s" % (p.id, tool, p.sid[:8], clip(detail, 120).replace("\n", " ")))
    result = wait_for(p, conn)
    with LOCK:
        PENDING.pop(p.id, None)
        s = SESSIONS.get(p.sid)
        others = any(q.sid == p.sid and q.kind == "permission" and not q.done for q in PENDING.values())
        if s is not None and not others:
            if result in ("approve", "deny", "disconnected"):
                s["state"] = "working"
            elif result == "stop":
                s["state"] = "idle"
                s["stopped"] = True
            elif result == "timeout":
                s["state"] = "error"
                s["error"] = ("timeout", tool, PERM_TIMEOUT, TIMEOUT_ACTION)
                s["updated"] = now()
    if result == "timeout":
        log("TIMEOUT id=%s tool=%s -> %s" % (p.id, tool, TIMEOUT_ACTION))
        if TIMEOUT_ACTION == "deny":
            return {"action": "deny", "message": "Permission request timed out (no response from Agent Pad)."}
        return {"action": "none", "reason": "timeout"}
    if result == "disconnected":
        log("DISCONNECT id=%s tool=%s (hook went away)" % (p.id, tool))
        return {"action": "none", "reason": "disconnected"}
    if result == "approve":
        return {"action": "allow"}
    if result == "stop":
        return {"action": "stop", "message": "Denied from Agent Pad (iPad); stop here."}
    if p.message:
        return {"action": "deny", "message": "Denied from Agent Pad (iPad). The user says: " + p.message}
    return {"action": "deny", "message": "Denied from Agent Pad (iPad)."}


def hook_event(payload, conn):
    ev = payload.get("hook_event_name") or ""
    stop_p = None
    inject = None
    with LOCK:
        s = get_session(payload)
        sid = s["sid"]
        if ev in ("UserPromptSubmit", "PostToolUse"):
            # 你在终端里动了手 / Claude 已经在干活,继续窗口作废
            for q in PENDING.values():
                if q.kind == "stop" and q.sid == sid:
                    q.resolve("cancel")
        busy = any(q.sid == sid and q.kind == "permission" and not q.done for q in PENDING.values())
        if ev == "UserPromptSubmit":
            s["state"] = "working"
            s["error"] = ""
            s["stopped"] = False
            s["last_prompt"] = clip(payload.get("prompt"), 300)
            s["last_tool"] = ""
        elif ev == "PostToolUse":
            s["last_tool"] = payload.get("tool_name") or ""
            if not busy:
                s["state"] = "working"
                s["error"] = ""
        elif ev == "Notification":
            s["note"] = clip(payload.get("message"), 200)
        elif ev == "Stop":
            s["state"] = "done"
            s["error"] = ""
            s["note"] = ""
            lam = payload.get("last_assistant_message")
            if lam:
                s["last_output"] = clip(lam, 2000)
            if s["queued"]:
                # 有排队留言:不必等继续窗口,直接作为下一条指令送回给 Claude
                msgs = pop_queue(s)
                s["state"] = "working"
                log("MESSAGE DELIVERED via Stop sid=%s n=%d" % (sid[:8], len(msgs)))
                return {"action": "continue", "reason": inject_text(msgs)}
            if STOP_WAIT > 0:
                stop_p = Pending("stop", sid, STOP_WAIT)
                PENDING[stop_p.id] = stop_p
        elif ev == "SessionStart":
            s["state"] = "idle"
        elif ev == "SessionEnd":
            SESSIONS.pop(sid, None)
        if ev in ("UserPromptSubmit", "PostToolUse") and s["queued"] and sid in SESSIONS:
            msgs = pop_queue(s)
            inject = inject_text(msgs)
            log("MESSAGE DELIVERED via %s sid=%s n=%d" % (ev, sid[:8], len(msgs)))
    if inject is not None:
        return {"action": "inject", "text": inject}
    if stop_p is None:
        return {"action": "none"}
    result = wait_for(stop_p, conn)
    with LOCK:
        PENDING.pop(stop_p.id, None)
        s = SESSIONS.get(sid)
        if result == "continue" and s is not None:
            s["state"] = "working"
    if result == "continue":
        reason = inject_text([stop_p.message]) if stop_p.message else CONTINUE_REASON
        return {"action": "continue", "reason": reason}
    return {"action": "none"}


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "AgentPad/1.0"

    def log_message(self, fmt, *args):  # 静音默认访问日志(轮询太吵)
        pass

    def _send(self, status, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def _authed(self, query):
        given = self.headers.get("X-Token") or (query.get("token") or [""])[0]
        return bool(given) and hmac.compare_digest(given.encode("utf-8"), TOKEN.encode("utf-8"))

    def _read_json(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if n < 0 or n > MAX_BODY:
            return None
        raw = self.rfile.read(n) if n else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return obj if isinstance(obj, dict) else None

    def _network_ok(self):
        ip = self.client_address[0]
        if client_allowed(ip):
            return True
        log("REJECT non-LAN client ip=%s %s %s" % (ip, self.command, self.path.split("?")[0]))
        self._send(403, {"error": "forbidden_network"})
        return False

    def do_GET(self):
        if not self._network_ok():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not self._authed(q):
            return self._send(401, {"error": "unauthorized"})
        if u.path in ("/", "/index.html"):
            try:
                with open(os.path.join(HERE, "pad.html"), "rb") as f:
                    return self._send(200, f.read(), "text/html; charset=utf-8")
            except OSError:
                return self._send(500, {"error": "pad.html missing"})
        if u.path == "/api/state":
            lang = (q.get("lang") or ["en"])[0]
            return self._send(200, build_view("zh" if lang.lower().startswith("zh") else "en"))
        return self._send(404, {"error": "not_found"})

    def do_POST(self):
        if not self._network_ok():
            return
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if not self._authed(q):
            return self._send(401, {"error": "unauthorized"})
        body = self._read_json()
        if body is None:
            return self._send(400, {"error": "bad_json"})
        if u.path == "/api/decision":
            pid, action = body.get("id"), body.get("action")
            if not isinstance(pid, str) or not isinstance(action, str):
                return self._send(400, {"error": "bad_request"})
            status, resp = decide(pid, action, self.client_address[0])
            return self._send(status, resp)
        if u.path == "/api/message":
            status, resp = post_message(body, self.client_address[0])
            return self._send(status, resp)
        if u.path == "/hook/permission":
            return self._send(200, hook_permission(body, self.connection))
        if u.path == "/hook/event":
            return self._send(200, hook_event(body, self.connection))
        return self._send(404, {"error": "not_found"})


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32
    allow_reuse_address = True

    def server_bind(self):
        # http.server's default calls socket.getfqdn(), a reverse-DNS lookup that can stall startup
        # for a long time on some networks / CI runners. We don't need the name.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


def main():
    global TOKEN
    TOKEN = load_token()
    httpd = Server((HOST, PORT), Handler)
    host_show = lan_ip() if HOST in ("0.0.0.0", "") else HOST
    print("Agent Pad is running  (permission timeout %ds -> %s; Stop 'continue' window %ds)" % (
        PERM_TIMEOUT, TIMEOUT_ACTION, STOP_WAIT))
    print("Open on your iPad: http://%s:%d/?token=%s" % (host_show, PORT, TOKEN))
    print("Log file: %s" % os.path.join(DATA_DIR, "agentpad.log"))
    if HOST not in ("127.0.0.1", "localhost", "::1"):
        print("NOTE: plain HTTP on a LAN address. Use only on a network you trust; never expose it to the internet.")
    sys.stdout.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
