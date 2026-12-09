# Onion service correlation: client Guard vs service Guard (10 KB page experiment)

Previous version (20-byte page, run_01-run_05): `old_20byte/`.

## 1. Question and attacker model

Can a passive observer who sees the Guard of the client and the Guard of the onion service link the two sides of the same request by timing alone? The observer sees only timestamp, size and direction of encrypted packets on port 9001. We measure only the correlation step: with one client and one service there is nothing to choose among.

## 2. Setup

- Docker network: 3 directory authorities, 5 relays, 3 exits, client, onion service (same host, same clock).
- Service: Python `http.server` on 127.0.0.1:80, 10 000 random bytes (`page.bin`), access log in `/tmp/webroot/server_access.log`.
- Workload: `traffic_generator.py`, 5 runs x 100 requests (run_06-run_10), pause uniform 2-5 s, 30 s timeout, unique ID per request (`?id=run_06_001`).
- Capture: `tcpdump` on port 9001 of all 11 nodes, cut to first request -5 s / last request +5 s. Circuit/stream events of client and service from the Tor control port (`circuit_logger.py`).
- Automation: `run_onion.py` (discovery of containers, capture, collection, trimming, Guard detection, checks, `run_info.json`).
- Guards (node with most bytes to the endpoint): client Guard `relay-sgufrlnh` (1.44-1.52 MB with the client), service Guard `da-iikweosm` (1.45-1.65 MB with the service), in all 5 runs. No other node exchanges more than 60 kB with the client or 45 kB with the service.
- A first test run with only the 5 `relay` containers captured missed the service Guard because it is a directory authority; this is why all 11 nodes are captured.

## 3. Method (`onion_analysis_10kb.ipynb`)

Bursts (gap <= 0.1 s, same direction, >= 1000 B, start time only) on the link Guard-endpoint; one-to-one greedy pairing within +-0.05 s; request covered if a paired client burst starts in [t_start-0.05, t_end+0.05]; controls: cross-run (aligned on the first request, mean over the other 4 runs) and time-shift (10-50 s).

## 4. Results

### 4.1 Per run (main setting)

| Run | Requests | Client bursts | Paired | Paired % (cross-run) | Covered | Covered % (cross-run) | Time-shift paired / covered |
|---|---:|---:|---:|---:|---:|---:|---:|
| run_06 | 100 | 130 | 114 | 87.7 (1.9) | 100 | 100.0 (2.0) | 2.3 / 2.6 |
| run_07 | 100 | 147 | 125 | 85.0 (2.0) | 100 | 100.0 (3.0) | 1.8 / 2.4 |
| run_08 | 100 | 145 | 128 | 88.3 (2.9) | 94 | 94.0 (3.8) | 1.5 / 2.2 |
| run_09 | 100 | 200 | 156 | 78.0 (3.5) | 97 | 97.0 (5.8) | 2.7 / 3.2 |
| run_10 | 100 | 173 | 151 | 87.3 (2.6) | 100 | 100.0 (3.0) | 2.7 / 3.4 |
| All | 500 | 795 | 674 | 84.8 (2.6) | 491 | 98.2 (3.5) | 2.2 / 2.8 |

(Pooled cross-run control and time-shift values are means of the five runs, except the pooled requests control 3.5%.)

### 4.2 Variants (pooled)

| Variant | Paired % | Covered % | Control (covered) % |
|---|---:|---:|---:|
| Guard-endpoint link (main) | 84.8 | 98.2 | 3.5 |
| link, frames < 100 B removed | 86.8 | 100.0 | 3.1 |
| all Guard traffic | 90.8 | 100.0 | 7.0 |
| all Guard traffic, frames < 100 B removed | 89.2 | 100.0 | 6.8 |

All Guard traffic includes packets with other relays and, if present, direct Guard-Guard packets that appear in both captures, so its control is higher. In a short test run the two Guards exchanged about 173 kB directly (neighbours on the circuit); this was not checked on the five runs.

### 4.3 Sensitivity (covered % / control %, pooled)

| Min burst (B) | +-0.02 s | +-0.05 s | +-0.1 s |
|---:|---|---|---|
| 500 | 100.0 / 4.4 | 100.0 / 6.6 | 100.0 / 10.2 |
| 1000 | 82.0 / 1.2 | 98.2 / 3.5 | 100.0 / 6.1 |
| 2000 | 78.6 / 1.2 | 95.6 / 3.4 | 100.0 / 6.0 |
| 5000 | 61.4 / 0.5 | 61.4 / 1.6 | 61.4 / 3.4 |

The result depends on timing precision (0.02 s) but not on burst sizes between 500 and 1000 B. With 5000 B only 61.4% of requests have a burst, so the response arrives at the service Guard in bursts below 5000 B.

### 4.4 Requests not covered

9 requests: run_08 #30, 35, 38, 64, 77, 100 and run_09 #19, 26, 30. All have 4142 B as largest service burst in the window, so the size filter is not the cause. All are covered with +-0.1 s. Cause not explained (identical size suggests a fixed packet pattern; not checked on packets).

### 4.5 Circuit log of run_09

101 streams (100 requests + 1) on two rendezvous circuits (34 on the first, 66 on the second). At about 55 s after the start, several `CONFLUX_UNLINKED` circuits are launched and fail/close in a few hundred ms; at about 83 s a GENERAL circuit is built; at about 117 s more circuits are launched, the first rendezvous circuit is destroyed and a new one is built. Consistent with the extra client bursts in run_09 (200 vs 130-173), not matched burst by burst. Other runs not read.

### 4.6 Comparison with the first runs (20-byte page, run_01-run_05)

| | 20 B page | 10 KB page |
|---|---:|---:|
| Client bursts paired | 54.8% (control 2.4%) | 84.8% (2.6%) |
| Requests covered | 85.8% (3.1%) | 98.2% (3.5%) |
| Requests covered per run | 82-90% | 94-100% |
| Bursts paired per run | 29-93% | 78-88% |

With the small page 71 of 500 requests had no burst >= 1000 B at the service Guard. The first runs captured only two relays chosen in advance.

## 5. Findings

1. Guard-to-Guard timing correlation works: 98.2% of requests covered vs 3.5% by chance; 84.8% of bursts paired vs 2.6%.
2. The result is stable across runs (94-100% covered) and robust to ACK removal.
3. It depends on the timing window (82% at 0.02 s).
4. The previous low and unstable result was mostly due to the 20-byte page.

## 6. Limits

One host and clock (no real latency, no other users); one client and one service; hand-chosen thresholds; same Guards in all runs and the service Guard is a directory authority; small network where nodes can appear in several positions; percentages are timing statistics, not precision/recall.

## 7. Open checks

- Cause of the 9 uncovered requests (same 4142 B burst).
- Circuit logs of runs 6, 7, 8 and 10 were not read; run_09 only partly matched to bursts.
- Direct Guard-Guard link on the five runs (`tshark -r relays/<guard>.pcap -q -z conv,tcp`).
- Why the pairing is higher than in the clearnet "all Guard traffic" variant (90.8% vs 48.8%).

## 8. How to reproduce

`EXPERIMENT_10KB.md`: install `tshark`, `pip install 'requests[socks]' pandas jupyter`; start the web server on the service container logging to `/tmp/webroot/server_access.log`; `python3 run_onion.py --check`; `python3 run_onion.py --keep-full --onion http://<your address>.onion/` (the address is in `/var/lib/tor/.tor/hs/hostname` of the service container and changes if the containers are recreated); run `onion_analysis_10kb.ipynb`.

## 9. Notes for the group report

Use `onion_section.tex`. Check that Daniel's clearnet numbers it quotes (48.8% paired, 500/500 covered, control 4.1%) are still current.
