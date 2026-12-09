# Can the traffic of an onion service be linked from its Guard and the client's Guard?

**Short answer: yes, in this laboratory network.** An observer who sees only the Guard used by the client and the Guard used by the onion service can link the traffic at the two points by timing alone, far above chance.

Notebook: `onion_analysis_10kb.ipynb`. Full details: `ONION_CORRELATION_REPORT.md`. Automatic procedure: `EXPERIMENT_10KB.md`.

## Setup

- Private Tor network in Docker: 3 directory authorities, 5 relays, 3 exits, 1 client, 1 onion service.
- The service serves a 10 000-byte page (same size as the clearnet experiment). Every request has a unique ID (`page.bin?id=run_06_001`) that is also in the server log.
- 5 runs (run_06 to run_10) of 100 requests, one every 2-5 s. All 500 requests succeeded and all 500 IDs are in the server logs.
- `tcpdump` on port 9001 of **all 11 Tor nodes**; each capture is cut to the request window +-5 s. `run_onion.py` does everything automatically.
- Guards (found automatically as the node with most bytes to the client / to the service), same in all 5 runs: client Guard = `relay-sgufrlnh`, service Guard = `da-iikweosm` (a directory authority).
- The request log is used only to check the result, not as input of the attacker.

## Method

1. **Bursts.** Packets of the link Guard-endpoint (client Guard with the client, service Guard with the service) are grouped into bursts (same direction, gap at most 0.1 s). Bursts below 1000 bytes are discarded. Only the start time is used. Packets between the two Guards are not used.
2. **Pairing.** Each client burst is paired with the closest unused service burst starting within +-0.05 s (one-to-one).
3. **Controls.** (a) the service trace of another run, aligned on the first request (mean over the other 4 runs); (b) the service trace of the same run shifted by 10-50 s.
4. **Request coverage.** A request is covered if at least one pair has its client burst in [start-0.05 s, end+0.05 s].

## Result (pooled over the five runs)

| | Real | Control (other run) |
|---|---:|---:|
| Client bursts that find a partner | 84.8% (674 of 795) | 2.6% |
| Requests with at least one pair | 98.2% (491/500) | 3.5% |

Time-shift control: 2.2% of bursts paired, 2.8% of requests covered.

| Run | Client bursts | Bursts paired | Requests covered |
|---|---:|---:|---:|
| run_06 | 130 | 87.7% (1.9%) | 100/100 (2.0%) |
| run_07 | 147 | 85.0% (2.0%) | 100/100 (3.0%) |
| run_08 | 145 | 88.3% (2.9%) | 94/100 (3.8%) |
| run_09 | 200 | 78.0% (3.5%) | 97/100 (5.8%) |
| run_10 | 173 | 87.3% (2.6%) | 100/100 (3.0%) |
| All | 795 | 84.8% (2.6%) | 491/500 (3.5%) |

Variants (pooled): ACKs removed (<100 B) 86.8% paired / 100.0% covered / control 3.1%; all Guard traffic 90.8% / 100.0% / control 7.0%.

## What it means

- About 85% of the client bursts have a partner at the service Guard, against 2.6% by chance (about 33 times more).
- 98.2% of the requests can be recognised at both Guards, against 3.5% by chance.
- So the traffic of a client and of an onion service can be associated when the observer watches both Guards.
- Compared with the first runs (20-byte page: 85.8% covered, 54.8% paired), the 10 KB page gives a higher and much more stable result.

## Limits

- One host and one clock: no real network delay, much easier than the public Tor network.
- One client and one service: the result shows that a correlation exists, not that an attacker could pick the right pair among many.
- Thresholds (0.1 s gap, 1000 bytes, +-0.05 s) were chosen by hand; with +-0.02 s coverage falls to 82%.
- 9 requests (6 in run_08, 3 in run_09) are not covered. All have a 4142-byte maximum burst at the service Guard, so it is not the size filter; the cause is not explained.
- Run_09 has the most client bursts; its circuit log shows circuit activity at about 55 s and 117 s (rendezvous circuit replaced). Consistent with the extra bursts, not matched burst by burst, and only run_09 was read.
- The Guards were the same in all runs, and the service Guard is a directory authority: results with other Guards are unknown.
- The percentages are timing statistics, not precision or recall.

## How to reproduce

See `EXPERIMENT_10KB.md`: `python3 run_onion.py --check`, then `python3 run_onion.py --onion http://<address>.onion/`, then run `onion_analysis_10kb.ipynb`.
