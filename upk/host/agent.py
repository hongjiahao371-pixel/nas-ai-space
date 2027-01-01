"""UGOS companion. Only the installed app's main process may use the local socket."""
from __future__ import annotations

import http.client
import json
import logging
import os
from pathlib import Path
import re
import socket
import socketserver
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler

# Keep this separate from the standalone Docker project's services and HTTP agent.
IMAGES = {"app": "app", "models": "models", "speech": "app", "indexer": "app", "qdrant": "vectors"}
MIN_MB = {"app": 1024, "models": 2048, "speech": 512, "indexer": 512, "qdrant": 384}
MIB = 1024 * 1024
STATE = Path("/var/lib/nas-ai-space-upk-ops/limits.json")
SOCKET = "/run/nas-ai-space-upk/ops.sock"
WORKDIR = re.compile(r"/volume[0-9]+/@appstore/com\.jvsheng\.nasaispace")


class Rejected(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


class Engine(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect("/run/docker.sock")


def engine(method, endpoint, payload=None):
    # Never forward an HTTP request, arbitrary headers, or a Docker error to the caller.
    conn = Engine("localhost", timeout=25 if endpoint.endswith("/restart?t=15") else 4)
    try:
        body = None if payload is None else json.dumps(payload).encode()
        conn.request(method, "/v1.44" + endpoint, body, {"Content-Type": "application/json"})
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            raise Rejected(502, "容器引擎未完成操作，请检查应用中心的服务状态")
        raw = response.read(2**20)
        return json.loads(raw) if raw else {}
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise Rejected(502, "容器引擎暂不可用") from e
    finally:
        conn.close()


def inspect(service, workdir=None):
    if service not in IMAGES:
        raise Rejected(404, "未知服务")
    name = "nasaispace-" + service + "-1"
    info = engine("GET", "/containers/" + name + "/json")
    cfg = info["Config"]
    labels = cfg.get("Labels") or {}
    root = labels.get("com.docker.compose.project.working_dir", "")
    if not (re.fullmatch("[0-9a-f]{64}", info.get("Id", ""))
            and info.get("Name") == "/" + name
            and labels.get("com.docker.compose.project") == "nasaispace"
            and labels.get("com.docker.compose.service") == service
            and WORKDIR.fullmatch(root) and (workdir is None or root == workdir)
            and cfg.get("Image", "").startswith("nasaispace/" + IMAGES[service] + ":ugos-")):
        raise Rejected(403, "服务与绿联安装记录不一致")
    return info


def authorize(peer):
    # systemd accepts no TCP traffic. SO_PEERCRED supplies the host PID of
    # the one uvicorn process, so another local process with UID 1000 is insufficient.
    cred = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, _ = struct.unpack("3i", cred)
    if uid != 1000 or pid <= 0:
        raise Rejected(403, "仅允许本应用访问")
    app = inspect("app")
    if not app["State"].get("Running") or app["State"].get("Pid") != pid:
        raise Rejected(403, "仅允许本应用访问")
    return app["Config"]["Labels"]["com.docker.compose.project.working_dir"]


def usage(info):
    if not info["State"].get("Running"):
        return 0
    stats = engine("GET", "/containers/" + info["Id"] + "/stats?stream=false&one-shot=true")
    return int(stats["memory_stats"]["usage"])


def snapshot(service, root):
    try:
        info = inspect(service, root)
        conf, state = info["HostConfig"], info["State"]
        return dict(service=service, name=info["Name"][1:], status=state["Status"],
                    started_at=state["StartedAt"], health=state.get("Health", {}).get("Status"),
                    mem_usage_bytes=usage(info), mem_limit_bytes=conf["Memory"],
                    memswap_limit_bytes=conf["MemorySwap"], min_mb=MIN_MB[service],
                    restart_count=info["RestartCount"], oom_killed=state["OOMKilled"])
    except (Rejected, KeyError, TypeError, ValueError):
        return dict(service=service, name=service, status="unavailable")


def limits():
    if not STATE.exists():
        return {}
    try:
        values = json.loads(STATE.read_bytes())
        if not isinstance(values, dict):
            raise ValueError
        for name, row in values.items():
            if (name not in IMAGES or not isinstance(row, dict)
                    or not all(type(row.get(k)) is int for k in ("base", "swap", "mb"))
                    or not MIN_MB[name] <= row["mb"] <= 8192):
                raise ValueError
        return values
    except (OSError, ValueError) as e:
        raise Rejected(503, "无法读取已保存的资源设置") from e


def save(data):
    temp = STATE.with_suffix(".new")
    temp.write_text(json.dumps(data))
    temp.replace(STATE)


def apply(info, memory, swap):
    if memory < info["HostConfig"]["Memory"] and memory < usage(info) + 32 * MIB:
        raise Rejected(409, "当前内存用量过高，请先等待任务结束再降低上限")
    # A container can be recreated between inspection and mutation. Never act on a reused name.
    endpoint = "/containers/" + info["Id"]
    try:
        engine("POST", endpoint + "/update", {"Memory": memory, "MemorySwap": swap})
    except Rejected:
        # A disconnected response is ambiguous. Confirm both effective values
        # on the same Docker ID, never a new instance with a reused name.
        actual = engine("GET", endpoint + "/json")
        cfg = actual.get("HostConfig") or {}
        if (actual.get("Id"), cfg.get("Memory"), cfg.get("MemorySwap")) != (info["Id"], memory, swap):
            raise


def set_limit(service, root, mb):
    if type(mb) is not int or not MIN_MB[service] <= mb <= 8192:
        raise Rejected(422, f"内存上限须为 {MIN_MB[service]}–8192 MB 的整数")
    info = inspect(service, root)
    old = info["HostConfig"]
    data = limits()
    base = data.get(service, {"base": old["Memory"], "swap": old["MemorySwap"]})
    memory = mb * MIB
    if memory == base["base"]:
        swap = base["swap"]
        data.pop(service, None)
    else:
        swap = memory * 2
        data[service] = {**base, "mb": mb}
    apply(info, memory, swap)
    try:
        save(data)
    except OSError as e:
        apply(info, old["Memory"], old["MemorySwap"])
        raise Rejected(503, "设置未能保存，已恢复之前的上限") from e
    return dict(service=service, mem_limit_mb=mb, mem_limit_bytes=memory, memswap_limit_bytes=swap)


def restore():
    # Only reapply a saved limit when UGOS recreated that service at its
    # original defaults. Respect changes made by the operator in Docker.
    for service, row in limits().items():
        try:
            root = inspect("app")["Config"]["Labels"]["com.docker.compose.project.working_dir"]
            info = inspect(service, root)
            cfg = info["HostConfig"]
            if (info["State"].get("Running") and cfg["Memory"] == row["base"]
                    and cfg["MemorySwap"] == row["swap"]):
                apply(info, row["mb"] * MIB, row["mb"] * MIB * 2)
        except Rejected:
            logging.warning("Could not restore %s limit", service)


class Request(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.wfile.flush()

    def authenticate(self):
        return authorize(self.connection)

    def dispatch(self):
        root = self.authenticate()
        if self.command == "GET" and self.path == "/containers":
            with ThreadPoolExecutor(max_workers=5) as pool:
                rows = list(pool.map(lambda name: snapshot(name, root), IMAGES))
            return self.reply(200, {"containers": rows})
        match = re.fullmatch(r"/containers/([a-z]+)/([a-z]+)", self.path)
        if self.command != "POST" or not match or match[1] not in IMAGES or match[2] not in ("memory", "restart"):
            raise Rejected(404, "未知操作")
        name, action = match.groups()
        length = int(self.headers.get("Content-Length", 0))
        if length < 0 or length > 128 or "Transfer-Encoding" in self.headers:
            raise Rejected(400, "请求体不符合要求")
        if action == "memory":
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict) or set(data) != {"mb"}:
                raise Rejected(400, "无效内存设置")
            return self.reply(200, set_limit(name, root, data["mb"]))
        if length:
            raise Rejected(400, "重启不接受额外参数")
        info = inspect(name, root)
        endpoint = "/containers/" + info["Id"] + "/restart?t=15"
        if name == "app":
            self.reply(202, {"service": name, "restarting": True})
            # Allow the API to audit and finish its HTTP response before shutdown.
            time.sleep(2)
            try:
                engine("POST", endpoint)
            except Rejected:
                logging.error("App restart failed")
            return
        engine("POST", endpoint)
        self.reply(200, {"service": name, "restarting": True})

    def do_GET(self):
        try:
            self.dispatch()
        except Rejected as e:
            self.reply(e.status, {"detail": str(e)})
        except (ValueError, TypeError, KeyError):
            self.reply(400, {"detail": "格式无效"})

    do_POST = do_GET


class Server(socketserver.UnixStreamServer):
    # Serialize mutations and the settings file. No remote listening socket.
    next_restore = 0

    def get_request(self):
        conn, address = super().get_request()
        conn.settimeout(5)
        return conn, address

    def service_actions(self):
        if time.monotonic() >= self.next_restore:
            self.next_restore = time.monotonic() + 60
            try:
                restore()
            except Rejected:
                logging.warning("Resource settings unavailable")


if __name__ == "__main__":
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        raise SystemExit("Start with the supplied systemd socket")
    with Server(SOCKET, Request, bind_and_activate=False) as server:
        server.socket.close()
        server.socket = socket.socket(fileno=3)
        if server.socket.family != socket.AF_UNIX or server.socket.getsockname() != SOCKET:
            raise SystemExit("Unexpected socket")
        server.serve_forever(poll_interval=2)
