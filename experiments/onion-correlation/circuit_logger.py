#!/usr/bin/env python3
"""Log the events of the Tor control port to a file (standard library only).

It runs INSIDE a container (client or onion service). It authenticates with the cookie
(SAFECOOKIE, COOKIE or NULL), subscribes to the circuit / stream / connection / hidden-service
events and writes every line received from Tor, with the host timestamp, to the output file:

    <unix time>\t<raw line from the control port>

Stop it with SIGTERM or SIGINT: it takes a last snapshot of the circuits and exits.
"""
import argparse
import hashlib
import hmac
import re
import secrets
import signal
import socket
import sys
import time

EVENTS = "CIRC CIRC_MINOR STREAM ORCONN HS_DESC"
SERVER_KEY = b"Tor safe cookie authentication server-to-controller hash"
CLIENT_KEY = b"Tor safe cookie authentication controller-to-server hash"
stop = False


def on_signal(signum, frame):
    global stop
    stop = True


class Control:
    def __init__(self, host, port):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.buf = b""

    def send(self, command):
        self.sock.sendall(command.encode() + b"\r\n")

    def readline(self, timeout=1.0):
        """One line from Tor, or None if nothing arrives within the timeout."""
        self.sock.settimeout(timeout)
        while b"\n" not in self.buf:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                return None
            if not chunk:
                raise ConnectionError("control port closed")
            self.buf += chunk
        line, self.buf = self.buf.split(b"\n", 1)
        return line.rstrip(b"\r").decode("utf-8", "replace")

    def reply(self, timeout=15):
        """Read one complete reply (handles the 250+ data blocks). Returns its lines."""
        deadline = time.time() + timeout
        lines, in_data = [], False
        while time.time() < deadline:
            line = self.readline(1.0)
            if line is None:
                continue
            lines.append(line)
            if in_data:
                if line == ".":
                    in_data = False
                continue
            if len(line) >= 4 and line[3] == "+":
                in_data = True
            elif len(line) >= 4 and line[3] == " ":
                return lines
        raise TimeoutError("no reply from the control port")


def check_ok(lines, what):
    if not lines or not lines[-1].startswith("250"):
        raise RuntimeError(f"{what} failed: {lines}")


def authenticate(ctl):
    ctl.send("PROTOCOLINFO 1")
    info = ctl.reply()
    text = "\n".join(info)
    methods = re.search(r"METHODS=([A-Z,]+)", text)
    methods = methods.group(1).split(",") if methods else []
    cookie_file = re.search(r'COOKIEFILE="((?:[^"\\]|\\.)*)"', text)
    cookie = None
    if cookie_file and ("SAFECOOKIE" in methods or "COOKIE" in methods):
        with open(cookie_file.group(1).replace('\\"', '"').replace("\\\\", "\\"), "rb") as f:
            cookie = f.read()

    if "SAFECOOKIE" in methods and cookie:
        client_nonce = secrets.token_bytes(32)
        ctl.send(f"AUTHCHALLENGE SAFECOOKIE {client_nonce.hex()}")
        challenge = ctl.reply()
        check_ok(challenge, "AUTHCHALLENGE")
        server_hash = re.search(r"SERVERHASH=([0-9A-Fa-f]+)", challenge[0]).group(1)
        server_nonce = bytes.fromhex(re.search(r"SERVERNONCE=([0-9A-Fa-f]+)", challenge[0]).group(1))
        material = cookie + client_nonce + server_nonce
        expected = hmac.new(SERVER_KEY, material, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, server_hash.lower()):
            raise RuntimeError("the server hash of the control port is wrong")
        client_hash = hmac.new(CLIENT_KEY, material, hashlib.sha256).hexdigest()
        ctl.send(f"AUTHENTICATE {client_hash}")
    elif "COOKIE" in methods and cookie:
        ctl.send(f"AUTHENTICATE {cookie.hex()}")
    elif "NULL" in methods:
        ctl.send("AUTHENTICATE")
    else:
        raise RuntimeError(f"no usable authentication method: {methods}")
    check_ok(ctl.reply(), "AUTHENTICATE")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9051)
    args = ap.parse_args()
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    out = open(args.out, "w", buffering=1)

    def log(line):
        out.write(f"{time.time():.6f}\t{line}\n")
        out.flush()

    ctl = None
    for attempt in range(10):
        try:
            ctl = Control(args.host, args.port)
            break
        except OSError as exc:
            log(f"# connection attempt {attempt + 1} failed: {exc}")
            time.sleep(2)
    if ctl is None:
        log("# ERROR could not connect to the control port")
        return 1

    try:
        authenticate(ctl)
        log("# authenticated")
        ctl.send(f"SETEVENTS {EVENTS}")
        check_ok(ctl.reply(), "SETEVENTS")
        for key in ("version", "circuit-status", "entry-guards"):
            ctl.send(f"GETINFO {key}")
        log(f"# ready (events: {EVENTS})")
        while not stop:
            line = ctl.readline(1.0)
            if line is not None:
                log(line)
        log("# stopping: final snapshot")
        ctl.send("GETINFO circuit-status")
        end = time.time() + 2.0
        while time.time() < end:
            line = ctl.readline(0.5)
            if line is not None:
                log(line)
        log("# stopped")
    except Exception as exc:   # keep what was logged and say why we stopped
        log(f"# ERROR {type(exc).__name__}: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
