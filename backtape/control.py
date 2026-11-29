"""Klient gniazda sterującego usługi (używany przez GUI i z linii poleceń)."""
import json
import socket
import sys

from .config import CONTROL_SOCKET


def request(cmd, timeout=3, **kw):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(CONTROL_SOCKET))
        s.sendall((json.dumps({"cmd": cmd, **kw}) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.decode() or "null")
    finally:
        s.close()


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    try:
        print(json.dumps(request(cmd, timeout=70 if cmd == "save" else 3), indent=2, ensure_ascii=False))
    except OSError:
        print("The Backtape recorder is not running. Start it from the app, or run: backtape daemon &")
        sys.exit(1)


if __name__ == "__main__":
    main()
