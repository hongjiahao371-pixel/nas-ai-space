"""Offline UPK resource service. Use only the app-private Unix socket."""
import hmac
import http.client
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import struct
import sys

# Run with -I -S. Only this read-only image directory provides code.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent

BRIDGE = Path(agent.SOCKET).parent
KEY = BRIDGE / "client.key"


def client_key(path):
    if not path.exists():
        # Install a complete key atomically. An app restart must not invalidate
        # the service, and a service restart must not invalidate the app.
        tmp = path.with_name(".new-" + secrets.token_hex(12))
        with tmp.open("xb") as f:
            os.fchmod(f.fileno(), 0o400)
            f.write(secrets.token_hex(32).encode("ascii"))
        tmp.replace(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o400):
            raise RuntimeError("Invalid bridge key permissions")
        key = f.read(65)
    if not re.fullmatch(rb"[0-9a-f]{64}", key):
        raise RuntimeError("Invalid bridge key")
    return key


def require_app(conn, headers, key):
    # Peer PIDs are not comparable across isolated PID namespaces. Only the
    # app starts with a read-only copy of this volume and reads the key before
    # dropping privileges. A uid-1000 process alone does not qualify.
    cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _, uid, gid = struct.unpack("3i", cred)
    supplied = headers.get_all("X-Space-Client", [])
    if ((uid, gid) != (1000, 1000) or len(supplied) != 1
            or not hmac.compare_digest(supplied[0].encode("latin-1"), key)):
        raise agent.Rejected(403, "仅允许本应用访问")
    app = agent.inspect("app")
    if not app["State"].get("Running") or not any(
        m.get("Type") == "volume" and m.get("Destination") == str(BRIDGE) and m.get("RW") is False
        for m in app.get("Mounts", ())
    ):
        raise agent.Rejected(403, "应用与代理配置不匹配")
    return app["Config"]["Labels"]["com.docker.compose.project.working_dir"]


class LocalRequest(agent.Request):
    def authenticate(self):
        return require_app(self.connection, self.headers, self.server.key)

    def dispatch(self):
        if self.command == "GET" and self.path == "/health":
            # No details or management actions on the health endpoint.
            agent.engine("GET", "/version")
            return self.reply(200, {"ok": True})
        super().dispatch()


def serve():
    os.umask(0o077)
    if os.geteuid() != 0 or os.getegid() != 1000:
        raise RuntimeError("Unexpected service identity")
    for directory, mode in ((BRIDGE, 0o711), (agent.STATE.parent, 0o700)):
        attrs = directory.lstat()
        if not stat.S_ISDIR(attrs.st_mode) or attrs.st_uid != 0:
            raise RuntimeError("Invalid resource directory")
        directory.chmod(mode)
    key = client_key(KEY)
    path = Path(agent.SOCKET)
    try:
        old = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(old.st_mode) or old.st_uid != 0:
            raise RuntimeError("Unexpected entry at socket path")
        path.unlink()
    with agent.Server(agent.SOCKET, LocalRequest) as server:
        server.key = key
        if path.stat().st_gid != 1000:
            raise RuntimeError("Unexpected socket group")
        path.chmod(0o660)
        server.serve_forever(poll_interval=2)


def check():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(6)
        conn.connect(agent.SOCKET)
        conn.sendall(b"GET /health HTTP/1.0\r\n\r\n")
        response = http.client.HTTPResponse(conn)
        response.begin()
        if response.status != 200:
            raise SystemExit(1)


if __name__ == "__main__":
    if sys.argv[1:] == ["health"]:
        check()
    elif not sys.argv[1:]:
        serve()
    else:
        raise SystemExit(2)
