# Onion experiment with a 10 KB page - automatic procedure

Environment: Ubuntu 22.04 host, Tor private network in Docker (containers `testing-tor-*`), already running.

## What it does
`run_onion.py` repeats 5 runs. In each run it captures port 9001 on **all** relays, logs circuits/streams from the Tor control port in the client and service containers, sends 100 requests for `page.bin` (10 000 bytes, `?id=run_06_001`, ...), copies everything out, cuts the pcaps to the request window +-5 s, finds the client Guard and the service Guard (relay with most bytes to the client / to the service) and writes `run_info.json`. Time: about 6 min per run, about 35 min in total.

## 1. One-time setup on the host
```bash
sudo apt update && sudo apt install -y tshark python3-pip
# answer "No" if asked whether non-root users may capture
pip install 'requests[socks]' pandas jupyter matplotlib
```
Inside the containers `tcpdump` and `python3` are needed (the check below tells you). If missing:
```bash
for c in $(docker ps --format '{{.Names}}' --filter name=testing-tor-); do
  docker exec $c sh -c 'command -v tcpdump python3' >/dev/null || echo "missing in $c"; done
```
(install with `docker exec <container> apt-get install -y tcpdump python3` - or whatever package manager the image uses).

Put in `experiments/onion-correlation/`: `run_onion.py`, `circuit_logger.py`, `traffic_generator.py`, `onion_analysis_10kb.ipynb`.

The web server of the onion service must be running and must write its log to `/tmp/webroot/server_access.log` (as in the first experiment). The script creates `page.bin` itself and checks that it is served.

## 2. Check, then run
```bash
cd experiments/onion-correlation
python3 run_onion.py --check          # lists OK/FAIL, reads the onion address by itself
python3 run_onion.py --runs 1 --requests 10 --start-run 99    # optional quick test, then: rm -r results_10kb/run_99
python3 run_onion.py                  # the real experiment: run_06 ... run_10
```
Useful options: `--client NAME`, `--hs NAME`, `--onion http://xxxx.onion/` (if the automatic detection fails), `--socks`, `--keep-full`. Do not touch the containers while it runs. Every run prints `all checks passed` or the list of problems; if a run has problems, delete its folder and repeat it with `--runs 1 --start-run N`.

## 3. What you get (`results_10kb/run_XX/`)
- `client_requests_log.csv` (with `request_tag`), `generator.log`, `server_access.log`
- `relays/<container>.pcap`: all 11 relays, trimmed to the window
- `guard_client_capture.pcap`, `guard_service_capture.pcap`: copies of the two Guards
- `circuits_client.log`, `circuits_service.log`: CIRC, STREAM, ORCONN, HS_DESC events (explain extra traffic)
- `run_info.json`: window, IPs, Guards, bytes per relay, checks

## 4. Analysis
```bash
jupyter notebook onion_analysis_10kb.ipynb     # Run All
```
It produces `onion_10kb_summary.csv` (per run and pooled), `onion_10kb_uncovered.csv`, `onion_10kb_sensitivity.csv`, `onion_10kb_variants.csv` (main, ACK removal, all Guard traffic, both) and a circuit-log summary per run.

## 5. Comparability with the clearnet experiment
Same: 10 000-byte page, unique request ID, all relays captured, window +-5 s, only the Guard-endpoint link used, circuit events logged, `run_info.json`. Different on purpose: the onion service path (6 hops, rendezvous point), bursts instead of single packets.
