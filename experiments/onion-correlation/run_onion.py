#!/usr/bin/env python3
"""
run_onion.py - runs the whole onion-correlation experiment automatically.

For every run it:
  1. starts tcpdump (port 9001) inside ALL relay containers (not only the two Guards,
     like Daniel's clearnet experiment),
  2. starts a Tor control-port logger (circuits, streams) in the client and service containers,
  3. runs traffic_generator.py (100 requests of a 10 000-byte page, unique ID per request),
  4. stops everything, copies the files out, cuts the pcaps to the request window (+-5 s),
  5. finds the client Guard and the service Guard (relay with most bytes towards the client / service),
  6. checks the run and writes run_info.json.

Usage (from experiments/onion-correlation/, with the Docker network already up):
    python3 run_onion.py --check            # only checks that everything is ready
    python3 run_onion.py                    # 5 runs x 100 requests -> results_10kb/run_06 ... run_10
    python3 run_onion.py --runs 1 --requests 10 --start-run 99     # quick test

Only the Python standard library is needed here (the generator needs requests[socks] and pandas).
Needs on the host: docker, tshark (apt install tshark). Needs inside the containers: tcpdump, python3.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOW = 5.0           # seconds kept around the first/last request (same as Daniel)
PAGE_BYTES = 10000


def sh(cmd, check=True, timeout=None, **kw):
    """Run a command (list), return stdout text."""
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)
    if check and r.returncode != 0:
        raise RuntimeError(f"command failed ({r.returncode}): {' '.join(cmd)}\n{r.stderr.strip()}")
    return r.stdout


def dexec(container, script, check=True, timeout=None):
    return sh(["docker", "exec", container, "sh", "-c", script], check=check, timeout=timeout)


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------------------------------------------------------------- discovery
def container_ip(name):
    out = sh(["docker", "inspect", "-f",
              "{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}", name]).split()
    if not out:
        raise RuntimeError(f"no IP for {name}")
    return out[0]


def discover(args):
    names = sh(["docker", "ps", "--format", "{{.Names}}", "--filter", f"name={args.prefix}"]).split()
    hs = args.hs or next((n for n in names if "-hs-" in n or n.endswith("-hs")), None)
    client = args.client or next((n for n in names if "client" in n), None)
    if not hs:
        raise SystemExit("Service container not found: pass --hs <container name>")
    if not client:
        raise SystemExit("Client container not found: pass --client <container name>")
    # every other Tor container is a node of the network: relays, exits AND directory authorities (da)
    relays = sorted(n for n in names if n not in (client, hs))
    if not relays:
        raise SystemExit(f"No Tor node containers found (docker ps --filter name={args.prefix}). Is the network up?")
    return relays, client, hs


def find_onion(hs, override):
    if override:
        return override.rstrip("/") + "/"
    # 1) HiddenServiceDir from torrc, 2) any file called "hostname" that contains an .onion address
    script = ("for d in $(grep -rh '^HiddenServiceDir' /etc/tor* /usr/local/etc/tor* 2>/dev/null | awk '{print $2}'); "
              "do cat $d/hostname 2>/dev/null; done; "
              "for f in $(find / -name hostname -not -path '/proc/*' -not -path '/sys/*' 2>/dev/null); "
              "do grep -h '\\.onion$' $f 2>/dev/null; done")
    out = (dexec(hs, script, check=False).split() or [""])[0].strip()
    if not out.endswith(".onion"):
        raise SystemExit("Could not read the onion address; pass --onion http://xxxx.onion/")
    return f"http://{out}/"


def ensure_page(hs, webroot):
    out = dexec(hs, f"mkdir -p {webroot}; "
                    f"[ \"$(wc -c < {webroot}/page.bin 2>/dev/null)\" = {PAGE_BYTES} ] || "
                    f"head -c {PAGE_BYTES} /dev/urandom > {webroot}/page.bin; wc -c < {webroot}/page.bin").strip()
    if out != str(PAGE_BYTES):
        raise SystemExit(f"page.bin has {out} bytes, expected {PAGE_BYTES}")


def have_server(hs, webroot):
    """True if something answers HTTP on port 80 inside the service container."""
    out = dexec(hs, "python3 -c \"import urllib.request as u;"
                    "print(len(u.urlopen('http://127.0.0.1/page.bin',timeout=5).read()))\"",
                check=False).strip()
    return out == str(PAGE_BYTES)


def check_env(args, relays, client, hs):
    ok = True
    def need(cond, msg):
        nonlocal ok
        print(("  OK   " if cond else "  FAIL ") + msg)
        ok &= bool(cond)
    print("Checking the environment:")
    need(shutil.which("docker"), "docker on the host")
    need(shutil.which("tshark"), "tshark on the host (sudo apt install tshark)")
    for c in relays:
        need(dexec(c, "command -v tcpdump", check=False).strip(), f"tcpdump in {c}")
    for c in (client, hs):
        need(dexec(c, "command -v python3", check=False).strip(), f"python3 in {c} (circuit logger)")
    try:
        import requests, pandas  # noqa
        need(True, "python modules requests and pandas")
        import socks  # noqa
    except ImportError as e:
        need(False, f"python module missing: {e.name} (pip install 'requests[socks]' pandas)")
    import socket
    s = socket.socket()
    s.settimeout(3)
    need(s.connect_ex(("127.0.0.1", 9050)) == 0, "Tor SOCKS port 9050 reachable on the host")
    s.close()
    print(f"  relays: {len(relays)}  client: {client}  service: {hs}")
    return ok


# ---------------------------------------------------------------- capture helpers
def start_tcpdump(c, run):
    pcap, pid = f"/tmp/cap_{run}.pcap", f"/tmp/cap_{run}.pid"
    dexec(c, f"rm -f {pcap} {pid}; nohup sh -c 'echo $$ > {pid}; exec tcpdump -i any -nn -s 0 -U "
             f"-w {pcap} \"tcp port 9001\" 2> /tmp/cap_{run}.log' >/dev/null 2>&1 &")


def stop_tcpdump(c, run):
    dexec(c, f"kill -INT $(cat /tmp/cap_{run}.pid) 2>/dev/null; sleep 1", check=False)


def start_logger(c, run):
    sh(["docker", "cp", str(HERE / "circuit_logger.py"), f"{c}:/tmp/circuit_logger.py"])
    dexec(c, f"rm -f /tmp/circ_{run}.log; nohup python3 /tmp/circuit_logger.py --out /tmp/circ_{run}.log "
             f">/tmp/circ_{run}.err 2>&1 &")


def stop_logger(c):
    dexec(c, "pkill -TERM -f circuit_logger.py; sleep 1", check=False)


# ---------------------------------------------------------------- analysis of pcaps
def trim(src, dst, t0, t1):
    sh(["tshark", "-r", str(src), "-Y", f"frame.time_epoch >= {t0} && frame.time_epoch <= {t1}",
        "-w", str(dst)])


def bytes_with(pcap, ip):
    """Total frame bytes exchanged with `ip` in the pcap."""
    out = sh(["tshark", "-r", str(pcap), "-Y", f"ip.addr == {ip} && tcp.port == 9001",
              "-T", "fields", "-e", "frame.len"])
    return sum(int(x) for x in out.split() if x.isdigit())


def pick_guard(pcaps, ip):
    tot = {r: bytes_with(p, ip) for r, p in pcaps.items()}
    best = max(tot, key=tot.get)
    return best, tot


# ---------------------------------------------------------------- one run
def one_run(args, run, relays, client, hs, ips, onion):
    rdir = args.out / run
    if rdir.exists():
        raise SystemExit(f"{rdir} already exists - choose another --start-run or remove it")
    (rdir / "relays").mkdir(parents=True)
    log(f"=== {run}: start capture on {len(relays)} relays")
    for r in relays:
        start_tcpdump(r, run)
    start_logger(client, run)
    start_logger(hs, run)
    time.sleep(3)                                   # let tcpdump / the loggers come up

    log(f"{run}: sending {args.requests} requests")
    env = dict(os.environ, RUN_ID=run, NUM_REQUESTS=str(args.requests), ONION_URL=onion,
               RESULTS_DIR=str(args.out), TOR_SOCKS_PROXY=args.socks)
    g = subprocess.run([sys.executable, str(HERE / "traffic_generator.py")], env=env,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    (rdir / "generator.log").write_text(g.stdout)
    time.sleep(3)

    log(f"{run}: stop capture and collect files")
    stop_logger(client)
    stop_logger(hs)
    for r in relays:
        stop_tcpdump(r, run)
    for r in relays:
        sh(["docker", "cp", f"{r}:/tmp/cap_{run}.pcap", str(rdir / "relays" / f"{r}.full.pcap")])
        sh(["docker", "cp", f"{r}:/tmp/cap_{run}.log", str(rdir / "relays" / f"{r}.tcpdump.txt")], check=False)
    for c, tag in ((client, "client"), (hs, "service")):
        sh(["docker", "cp", f"{c}:/tmp/circ_{run}.log", str(rdir / f"circuits_{tag}.log")], check=False)
    sh(["docker", "cp", f"{hs}:{args.webroot}/server_access.log", str(rdir / "server_access.log")], check=False)

    import csv
    rows = list(csv.DictReader(open(rdir / "client_requests_log.csv")))
    ts0 = min(float(x["timestamp_start"]) for x in rows)
    ts1 = max(float(x["timestamp_end"]) for x in rows)
    w0, w1 = ts0 - WINDOW, ts1 + WINDOW
    log(f"{run}: cut pcaps to the request window +-{WINDOW:.0f} s")
    pcaps = {}
    for r in relays:
        full = rdir / "relays" / f"{r}.full.pcap"
        cut = rdir / "relays" / f"{r}.pcap"
        trim(full, cut, w0, w1)
        pcaps[r] = cut
        if not args.keep_full:
            full.unlink()

    cg, cg_tot = pick_guard(pcaps, ips[client])
    sg, sg_tot = pick_guard(pcaps, ips[hs])
    # convenience copies with the names used by the old analysis
    shutil.copy(pcaps[cg], rdir / "guard_client_capture.pcap")
    shutil.copy(pcaps[sg], rdir / "guard_service_capture.pcap")

    ok_req = sum(1 for x in rows if x["success"] == "True")
    ids = 0
    try:
        ids = len(set(re.findall(rf"id={run}_\d+", (rdir / "server_access.log").read_text())))
    except OSError:
        pass
    problems = []
    if ok_req < args.requests:
        problems.append(f"only {ok_req}/{args.requests} requests succeeded")
    if ids != args.requests:
        problems.append(f"server log has {ids} request IDs, expected {args.requests}")
    if cg == sg:
        problems.append("client Guard and service Guard are the same relay")
    if (rdir / "circuits_client.log").exists() is False:
        problems.append("no client circuit log")

    info = {
        "run_id": run, "requests": args.requests, "successful_requests": ok_req,
        "page_bytes": PAGE_BYTES, "onion_url": onion,
        "capture_window": [w0, w1], "window_margin_s": WINDOW,
        "first_request_start": ts0, "last_request_end": ts1,
        "client_container": client, "service_container": hs,
        "client_ip": ips[client], "service_ip": ips[hs],
        "relays": {r: ips[r] for r in relays},
        "client_guard": cg, "service_guard": sg,
        "bytes_with_client": cg_tot, "bytes_with_service": sg_tot,
        "server_log_ids": ids, "problems": problems,
    }
    (rdir / "run_info.json").write_text(json.dumps(info, indent=2))
    log(f"{run}: client Guard {cg} | service Guard {sg} | ok {ok_req}/{args.requests} | "
        f"{'PROBLEMS: ' + '; '.join(problems) if problems else 'all checks passed'}")
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--requests", type=int, default=100)
    ap.add_argument("--start-run", type=int, default=6, help="number of the first run (run_06)")
    ap.add_argument("--out", type=Path, default=HERE / "results_10kb")
    ap.add_argument("--prefix", default="testing-tor-", help="common prefix of the container names")
    ap.add_argument("--client", help="client container name (default: first container with 'client')")
    ap.add_argument("--hs", help="onion service container name")
    ap.add_argument("--onion", help="onion URL (default: read from the service container)")
    ap.add_argument("--webroot", default="/tmp/webroot")
    ap.add_argument("--socks", default="socks5h://127.0.0.1:9050")
    ap.add_argument("--keep-full", action="store_true", help="keep the untrimmed pcaps")
    ap.add_argument("--check", action="store_true", help="only check the environment")
    args = ap.parse_args()
    args.out = args.out.resolve()

    relays, client, hs = discover(args)
    if not check_env(args, relays, client, hs):
        raise SystemExit("Fix the FAIL lines above and run again.")
    onion = find_onion(hs, args.onion)
    ensure_page(hs, args.webroot)
    if not have_server(hs, args.webroot):
        raise SystemExit(f"Nothing serves {args.webroot}/page.bin on port 80 in {hs}. Start the web server first "
                         f"(docker exec -d {hs} python3 -m http.server 80 --directory {args.webroot}, with logging "
                         f"to {args.webroot}/server_access.log as in your diary).")
    print(f"  onion: {onion}\n  page.bin: {PAGE_BYTES} bytes, served OK")
    if args.check:
        print("Everything is ready.")
        return
    ips = {n: container_ip(n) for n in relays + [client, hs]}
    infos = []
    for k in range(args.runs):
        infos.append(one_run(args, f"run_{args.start_run + k:02d}", relays, client, hs, ips, onion))
    (args.out / "summary.json").write_text(json.dumps(infos, indent=2))
    log(f"Done. Results in {args.out}. Next: open onion_analysis_10kb.ipynb")


if __name__ == "__main__":
    main()