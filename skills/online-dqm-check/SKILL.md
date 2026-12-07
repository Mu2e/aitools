---
name: online-dqm-check
description: Online DQM - check Mu2e live (MC-2) data quality from the Graphite metrics the online DQM art jobs send - CRV error counters and digis per FEB, calorimeter CaloFilterDQM - with the dcs Graphite tools. Use for "is the CRV/calo data OK now", online DQM, live detector rates or errors, Grafana DQM questions. Not for Offline DQM alarms (offline-dqm-alarm-investigation).
---

# Checking Online DQM

Online DQM is what the art DQM processes of the running DAQ measure, live.
Their scalar results go to Graphite (the histograms go only to the OTS
visualizer, which you cannot read). You read Graphite with the `dcs` server's
`dcs_graphite_find` and `dcs_graphite_get`.

- Without `dcs_graphite_get` among your tools, say in one line that online
  DQM is not reachable from here and stop.
- You can only read. Never call a tool that acts on the DAQ (for example
  `run_fe_macro`), even if you have it. When something should be done, say
  who should do it (shifter, run coordinator, subsystem expert) and what.
- Offline DQM (metrics from processed data and their alarms, the `dqm`
  server) is another skill: offline-dqm-alarm-investigation.

## What is in Graphite

Use these exact paths. Do not browse with `dcs_graphite_find` on a top-level
glob such as `mc2.*`: `mc2` has about 550 process nodes and the answer is cut
off. Find only one level below a known node.

| Subsystem | Path | What |
|---|---|---|
| CRV | `crvdqm.Online_Monitor.CRV.DigisPerEvent` | digis per event, all FEBs (average over the reporting interval) |
| CRV | `crvdqm.Online_Monitor.CRV.FEB##.DigisPerEvent` | digis per event per global FEB ID, FEB00-FEB30; 0 for a FEB with no digi |
| CRV | `crvdqm.Online_Monitor.CRV.Errors.Hardware.*` | ROC-reported error bits: FEBuBMismatch, FEBBufferIssue, FEBOverflow, uBMatchError, Truncation |
| CRV | `crvdqm.Online_Monitor.CRV.Errors.Link.*` | DTC link status bits: ROCTimeout, SeqNumErr, CRCErr, FatalErr, Error; and LatencyInvalid |
| CRV | `crvdqm.Online_Monitor.CRV.Errors.DAQ.*` | unpacker error codes, and RocDtcEwtMismatch (ROC and DTC event window tags differ) |
| CRV | `crvdqm.Online_Monitor.Avg_*_Time` | the monitor process's own timing (input wait, processing, read) |
| Calo | `mc2.DL0_art*.CaloFilterDQM.*` | decode failures, hits per link, bad hits. Find the leaves with `dcs_graphite_find` on this glob |
| Tracker | none | tracker DQM sends histograms only. `mu2etrk.rates_run.*` is a rate scan run by hand, a few points a week: not live DQM |

Context, not DQM:
- `mc2.<process>.*`: artdaq rates (event builders `EvBCrv##`, `EvBCalo##`,
  `EvBTrk##`; boardreaders `BR<Det>##DTC#`). Is the DAQ taking data, and from
  which subsystems? Find one node at a time, for example `mc2.EvBCrv01.*`.
- `Mu2e.CompStatus.<host>.DTC#.*`: DTC status mirrored from EPICS.
- `crv.*`, `caloCommissioning.*`, `mu2etrk.lvhv.*`: slow controls (power,
  bias, temperatures). Use them to explain a DQM change, for example a
  supply that tripped.

If a path above returns nothing in the last hour, find one level up to see
whether it moved, and say so: the names come from the DAQ configuration and
can change.

## How to read the numbers

1. **Live or not: short windows.** Ask "is it updating" with `start="15m"`
   or `"1h"` and read `last` and `last_time`. Never call a series dead from
   a long window: over 7 or 30 days sparse series come back empty (Graphite
   rollups leave a bucket empty when it has too few points) although they
   have data in the last hour. Up to 24 h is safe.
2. **Error counters are running totals.** Every `Errors.*` series is the sum
   since the DQM process started, and the process restarts each run, so it
   drops to 0 at a run boundary. A large value is not by itself a problem.
   The rate is: ask for `nonNegativeDerivative(<path>)` (per reporting
   interval) and look for a counter that grows fast or suddenly starts
   growing. A counter flat at 0 is a quiet detector.
3. **Digis per event are averages** over the reporting interval, so they do
   not depend on the prescale. Compare FEBs with each other: one FEB at 0 or
   far above its neighbours while the others look normal points at that FEB
   or its ROC link; all FEBs moving together points at the beam, trigger or
   run conditions.
4. **Idle is not broken.** A subsystem not in the run sends nothing or
   zeros. Before calling a gap or a zero a problem, check with the `daq`
   server (`get_current_state`, `get_run_number`, `get_app_status`) that a
   run is going and the subsystem is in it, and with the `mc2` event builder
   rate that its data flows.
5. **Reject impossible values.** Some series hold error codes, not
   measurements (temperatures of 5e18 or 36,000,000). Say the value is
   invalid; do not report it as a reading.
6. **Keep answers small.** Ask `dcs_graphite_get` for summaries (n, last,
   min, max, mean) and only set `include_points` with `max_points` of 100 or
   less when the shape over time matters. Several FEBs fit in one call with a
   glob (`crvdqm.Online_Monitor.CRV.FEB*.DigisPerEvent`).

## Answer

For a check ("is the CRV OK?"), answer in three short sections:
- **Status:** OK, problem, or cannot tell (no run, no data), in one sentence.
- **Evidence:** the series you read, their values and time window, and the
  run state. Name the series by path.
- **What to do:** only when something is wrong: who should look at what.

When a plot would help, give a Grafana link: find the dashboard with
`dcs_grafana_dashboards` (search for the subsystem) and make the link with
`dcs_grafana_link` for the time range you looked at. Say it needs the
Fermilab network or the gateway tunnel.
