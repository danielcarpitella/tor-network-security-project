# Onion Service Correlation

End-to-end timing correlation on an onion-service connection in a private Tor network. The experiment tests whether a passive observer who sees only the **Guard of the client** and the **Guard of the onion service** can link the two sides of the same request by timing alone.

Part of the Network Security project (private Tor network in Docker). Author: Elena Pozzebon. The other parts are the clearnet correlation (Daniel) and the topology comparison (Sebastiano).

## Summary of results

Five runs of 100 requests for a 10 000-byte page (run_06 to run_10), link between each Guard and its endpoint, pairing window ±50 ms.

| | Observed | Control (other run) |
|---|---:|---:|
| Client Guard bursts paired with a service Guard burst | 84.8% (674 of 795) | 2.6% |
| Requests covered by at least one pair | 98.2% (491 of 500) | 3.5% |

- The result is stable: 94 to 100 of 100 requests covered in every run.
- Removing small frames (TCP acknowledgements) changes it very little; using all Guard traffic raises both the result and the control (7.0%).
- It depends on timing precision: with ±20 ms the coverage falls to 82%.
- The first runs, with a 20-byte page, gave 85.8% of requests covered and 54.8% of bursts paired, with large differences between runs. The page size explains most of that instability (`old_20byte/`).
- The results come from one host, one clock and a single client and service. They show that a correlation exists. They do not estimate the success of an attack on the real Tor network.

Full tables, the sensitivity analysis and limits are in `ONION_CORRELATION_REPORT.md`. A one-page version is in `ONION_CORRELATION_MINIMAL.md`.

## Repository layout

| File | Purpose |
|---|---|
| `run_onion.py` | Runs the whole experiment: capture, workload, collection, trimming, Guard detection, checks. |
| `traffic_generator.py` | Client workload; started by `run_onion.py`. |
| `circuit_logger.py` | Logs circuit, stream and connection events from the Tor control port; started by `run_onion.py`. |
| `onion_analysis_10kb.ipynb` | Analysis notebook (pairing, controls, variants, sensitivity, circuit-log summary). |
| `EXPERIMENT_10KB.md` | Step-by-step procedure. |
| `ONION_CORRELATION_REPORT.md` | Full report. |
| `ONION_CORRELATION_MINIMAL.md` | Short summary. |
| `results_10kb/` | Data and output of the five runs. |
| `PageSmall/` | First experiment (20-byte page) and its analysis, kept as a page-size comparison. |

## Requirements

- Ubuntu 22.04 host with Docker; the private Tor network already running (containers `testing-tor-*`).
- `tcpdump` and `python3` inside the containers (checked by the script).
- On the host: `tshark`, Python 3, and the packages `requests[socks]`, `pandas`, `jupyter`, `matplotlib`.
- Tor SOCKS port 9050 of the client reachable on the host.

```bash
sudo apt update && sudo apt install -y tshark python3-pip
pip install 'requests[socks]' pandas jupyter matplotlib
```

## Running the experiment

1. Start the web server on the service container. It must write its log to `/tmp/webroot/server_access.log`.
   ```bash
   docker exec -d <service container> sh -c 'cd /tmp/webroot && exec python3 -m http.server 80 --bind 0.0.0.0 > /tmp/webroot/server_access.log 2>&1'
   ```
2. Check the environment.
   ```bash
   python3 run_onion.py --check --onion http://<address>.onion/
   ```
   The onion address is the content of `hostname` in the hidden service directory of the service container (`/var/lib/tor/.tor/hs/hostname`). It changes if the containers are recreated.
3. Run (about 35 minutes for five runs).
   ```bash
   python3 run_onion.py --keep-full --onion http://<address>.onion/
   ```
   Options: `--runs`, `--requests`, `--start-run`, `--out`, `--client`, `--hs`, `--socks`, `--keep-full`.
4. Open `onion_analysis_10kb.ipynb` and run all cells. The CSV files are written in `results_10kb/`.

`EXPERIMENT_10KB.md` describes each step and the troubleshooting.

## Output of each run (`results_10kb/run_XX/`)

| File | Content |
|---|---|
| `client_requests_log.csv` | Start, end, status and unique ID of every request. |
| `server_access.log` | Server log with the same request IDs. |
| `relays/<container>.pcap` | Capture of every Tor node (11), cut to the request window ±5 s. |
| `guard_client_capture.pcap`, `guard_service_capture.pcap` | Copies of the captures of the two Guards. |
| `circuits_client.log`, `circuits_service.log` | Tor control-port events. |
| `run_info.json` | Window, IP addresses, detected Guards, bytes per node, checks and problems. |

## Method

1. **Bursts:** packets on the link between a Guard and its endpoint are grouped into bursts (same direction, gap of at most 0.1 s). Bursts below 1000 bytes are discarded and only the start time is kept.
2. **Pairing:** each client burst is paired with the closest unused service burst that starts within ±0.05 s (one-to-one).
3. **Coverage:** a request is covered if at least one pair has its client burst in `[start − 0.05 s, end + 0.05 s]`.
4. **Controls:** the service trace of another run aligned on the first request (mean over the other runs), and the same run shifted by 10 to 50 s.
5. **Variants:** removal of frames below 100 bytes, and all Guard traffic instead of the endpoint link only.

The Guards are detected automatically as the node with the most bytes exchanged with the client and with the service. In all five runs the client Guard is `relay-sgufrlnh` and the service Guard is the directory authority `da-iikweosm`.

The request log is used only to check the result. It is not an input of the correlation.

## Limitations

- One host and one clock: no real network delay and no traffic of other users.
- One client and one service, so there is no choice among many flows.
- Window, gap and size threshold were chosen by hand; the percentages are timing statistics, not precision or recall.
- The Guards were the same in all runs, and the service Guard is a directory authority.
- 9 requests are not covered (6 in run_08, 3 in run_09). All have a 4142-byte maximum burst at the service Guard. The cause is not explained.
- Extra client bursts in run_09 are consistent with circuit activity in its log, but they were not matched burst by burst, and only that log was read.

## Relation to the clearnet experiment

The two experiments use the same page size, unique request IDs, capture of all nodes, window and method. The clearnet main analysis gives 81.8% of Guard bursts paired and 500 of 500 requests covered; this experiment gives 84.8% and 491 of 500. See the group report for the comparison.

## Reproducibility notes

- The generator keeps the onion address as a default; `run_onion.py` passes the correct one.
- `run_onion.py` refuses to overwrite an existing run folder.
- Full (untrimmed) captures are kept with `--keep-full` and can be large; check the size before committing.
