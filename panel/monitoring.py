"""Monitoring IP (ping/TCP) i danych pomiarowych oraz historia dostępności."""
import json
import logging
import re
import socket
import subprocess
import threading
import time
from collections import deque

from . import config, devices, history, storage
from .storage import flag

log = logging.getLogger(__name__)

CHECK_INTERVAL = 300.0
RETRY_DELAY = 30.0
NO_STATE = {"ip_ok": None, "ip_ms": None, "ip_error": None, "ip_state": "pending", "ip_checked_at": None}
DISABLED_STATE = dict(NO_STATE, ip_state="disabled")

_lock = threading.Lock()
_state = {}
_next_cycle = 0.0

_hist_lock = threading.Lock()
_hist = {}      # (klucz, rodzaj) -> deque[(ts, ok, ms)]
_hist_buffer = []


# --- historia dostępności ------------------------------------------------

def _encode(key, kind, ts, ok, ms):
    rec = {"ts": ts, "key": key, "kind": kind, "ok": ok}
    if ms is not None:
        rec["ms"] = ms
    return json.dumps(rec, separators=(",", ":")) + "\n"


def _cutoff():
    return int(time.time()) - config.MONITOR_HIST_DAYS * 86400


def load_history():
    items = []
    try:
        with open(config.MONITOR_HIST_FILE, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    ms = rec.get("ms")
                    items.append((int(rec["ts"]), str(rec["key"]), str(rec.get("kind") or "ip"),
                                  1 if rec.get("ok") else 0, None if ms is None else round(float(ms), 1)))
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    except FileNotFoundError:
        return
    items.sort(key=lambda x: x[0])
    cutoff = _cutoff()
    with _hist_lock:
        _hist.clear()
        for ts, key, kind, ok, ms in items:
            if ts >= cutoff:
                _hist.setdefault((key, kind), deque()).append((ts, ok, ms))


def record(key, kind, ok, ms=None):
    ts = int(time.time())
    entry = (ts, 1 if ok else 0, None if ms is None else round(float(ms), 1))
    cutoff = _cutoff()
    with _hist_lock:
        series = _hist.setdefault((key, kind), deque())
        series.append(entry)
        while series[0][0] < cutoff:
            series.popleft()
        _hist_buffer.append(_encode(key, kind, *entry))


def flush():
    with _hist_lock:
        if not _hist_buffer:
            return
        storage.ensure_dir(config.DATA_DIR)
        with open(config.MONITOR_HIST_FILE, "a", encoding="utf-8") as f:
            f.write("".join(_hist_buffer))
        del _hist_buffer[:]


def compact():
    """Przepisuje plik historii bez wpisów starszych niż retencja."""
    cutoff = _cutoff()
    with _hist_lock:
        rows = []
        for (key, kind), series in list(_hist.items()):
            while series and series[0][0] < cutoff:
                series.popleft()
            if not series:
                del _hist[(key, kind)]
            rows.extend((entry[0], key, kind, entry) for entry in series)
        rows.sort(key=lambda r: r[0])
        text = "".join(_encode(key, kind, *entry) for _, key, kind, entry in rows)
        storage.write_bytes(config.MONITOR_HIST_FILE, text.encode("utf-8"))
        del _hist_buffer[:]


def statistics(key, kind, hours=24, buckets=24):
    """Dostępność i czasy odpowiedzi w równych przedziałach czasu."""
    now = int(time.time())
    start = now - hours * 3600
    step = hours * 3600.0 / buckets
    checks = [0] * buckets
    oks = [0] * buckets
    times = [[] for _ in range(buckets)]
    with _hist_lock:
        entries = [e for e in _hist.get((key, kind), ()) if e[0] >= start]
    for ts, ok, ms in entries:
        idx = storage.clamp(int((ts - start) / step), 0, buckets - 1)
        checks[idx] += 1
        oks[idx] += ok
        if ms is not None:
            times[idx].append(ms)
    all_times = [ms for bucket in times for ms in bucket]
    total = sum(checks)

    def mean(values):
        return round(sum(values) / len(values), 1) if values else None

    avail = {
        "buckets": [int(round(100.0 * o / c)) if c else None for o, c in zip(oks, checks)],
        "pct": int(round(100.0 * sum(oks) / total)) if total else None,
        "checks": total, "ok_count": sum(oks), "counts": checks, "kind": kind,
    }
    latency = {
        "buckets": [mean(b) for b in times],
        "avg_ms": mean(all_times),
        "min_ms": min(all_times) if all_times else None,
        "max_ms": max(all_times) if all_times else None,
        "checks": len(all_times), "counts": [len(b) for b in times], "kind": kind,
    }
    return avail, latency


# --- sprawdzanie IP ------------------------------------------------------

def tcp_probe(ip, port, timeout=2.0):
    t0 = time.time()
    try:
        socket.create_connection((ip, port), timeout).close()
        ok, err = True, ""
    except OSError as e:
        ok, err = False, str(e) or type(e).__name__
    return ok, int(round((time.time() - t0) * 1000.0)), err


def ping_probe(ip, count=1, timeout=2):
    cmd = ["ping", "-c", str(count), "-W", str(timeout)]
    if count > 1:
        cmd += ["-i", "0.2"]
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd + [ip], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as e:
        return False, 0, str(e)
    try:
        out = proc.communicate(timeout=timeout * count + 3.0)[0].decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return False, int((time.time() - t0) * 1000), "timeout"
    if proc.returncode != 0:
        return False, int((time.time() - t0) * 1000), "brak odpowiedzi na ping"
    m = (re.search(r"rtt min/avg/max/mdev\s*=\s*[0-9.]+/([0-9.]+)/", out)
         or re.search(r"time[=<]\s*([0-9.]+)\s*ms", out))
    return True, round(float(m.group(1)) if m else (time.time() - t0) * 1000.0, 1), ""


def _probe(target, attempt):
    if target["method"] == "tcp":
        return tcp_probe(target["ip"], int(target.get("port") or 80))
    return ping_probe(target["ip"], 5 if attempt == 0 else 1)


def _targets():
    out = {}
    for d in storage.load_devices():
        if watches_ip(d) and d.get("ip"):
            out["dev:" + d["id"]] = {"ip": d["ip"], "method": "ping"}
    for m in storage.load_monitors():
        if m.get("ip") and flag(m.get("enabled")):
            out["mon:" + str(m.get("id") or "")] = {
                "ip": m["ip"], "method": m.get("method") or "ping", "port": m.get("port")}
    return out


def _check(key, target, attempt):
    ok, ms, err = _probe(target, attempt)
    with _lock:
        st = _state.get(key)
        if st is None:
            return
        st.update(ip_checked_at=int(time.time()), ip_ms=ms, attempts=attempt + 1, next_at=None)
        if ok:
            st.update(ip_ok=True, ip_error=None, ip_state="ok")
        elif attempt == 0:
            st["next_at"] = time.time() + RETRY_DELAY
            if st["ip_state"] != "fail":
                st.update(ip_ok=None, ip_error="brak odpowiedzi - ponowna próba za 30 s", ip_state="retry")
            return
        else:
            st.update(ip_ok=False, ip_error=err or "brak odpowiedzi", ip_state="fail")
    record(key, "ip", ok, ms if ok else None)


def check_step():
    """Jeden obrót pętli monitoringu: co CHECK_INTERVAL nowy cykl, a w nim jedna ponowna próba."""
    global _next_cycle
    now = time.time()
    targets = _targets()
    with _lock:
        for key in list(_state):
            if key not in targets:
                del _state[key]
        new_cycle = now >= _next_cycle
        if new_cycle:
            _next_cycle = now + CHECK_INTERVAL
        due = []
        for key, target in targets.items():
            st = _state.get(key)
            if st is None:
                st = _state[key] = dict(NO_STATE, attempts=0, next_at=now)
            elif new_cycle:
                # Poprzedni wynik (ip_state) zostaje widoczny, dopóki nie ma nowego.
                st.update(attempts=0, next_at=now)
            if st["next_at"] is not None and st["next_at"] <= now:
                st["next_at"] = None
                due.append((key, target, st["attempts"]))
    devices.for_each(lambda args: _check(*args), due)


# --- stan dla API --------------------------------------------------------

def is_enabled(dev):
    return flag(dev.get("monitor_enabled"))


def watches_ip(dev):
    return is_enabled(dev) and flag(dev.get("monitor_ip"))


def watches_data(dev):
    return is_enabled(dev) and flag(dev.get("monitor_data"))


def ip_state(key, enabled=True):
    if not enabled:
        return dict(DISABLED_STATE)
    with _lock:
        st = _state.get(key) or NO_STATE
        return dict((k, st[k]) for k in NO_STATE)


def sample_state(dev):
    """Świeżość ostatniej próbki: (ok, wiek w sekundach, limit, czas próbki)."""
    limit = max(180.0, storage.sample_seconds() * 3.0)
    ts = history.last_sample_ts(dev["id"])
    age = None if ts is None else round(time.time() - ts, 1)
    return age is not None and age <= limit, age, limit, ts


def _with_statistics(out, key, kind):
    out["avail"], out["latency"] = statistics(key, kind) if kind else (None, None)
    return out


def device_report(dev):
    mon_ip, mon_data = watches_ip(dev), watches_data(dev)
    ok, age, limit, ts = sample_state(dev)
    state = devices.query(dev) if mon_data else {}
    out = {
        "id": dev["id"], "name": dev.get("name") or dev["id"], "ip": dev.get("ip") or "",
        "monitor_enabled": is_enabled(dev), "monitor_ip": mon_ip, "monitor_data": mon_data,
        "online": state.get("online"), "online_error": state.get("error"), "on": state.get("on"),
        "power_w": (state.get("energy") or {}).get("power_w"),
        "sample_ok": ok if mon_data else None,
        "sample_state": ("ok" if ok else "fail") if mon_data else "disabled",
        "last_sample_ts": ts if mon_data else None,
        "sample_age_seconds": age if mon_data else None,
        "max_sample_age_seconds": limit,
        "samples": len(history.get(dev["id"])) if mon_data else 0,
    }
    key = "dev:" + dev["id"]
    out.update(ip_state(key, mon_ip))
    return _with_statistics(out, key, "ip" if mon_ip else ("data" if mon_data else None))


def monitor_state(mon):
    enabled = flag(mon.get("enabled"))
    out = {
        "id": mon.get("id"), "name": mon.get("name") or mon.get("ip"), "ip": mon.get("ip") or "",
        "method": mon.get("method") or "ping", "port": mon.get("port"), "enabled": enabled,
    }
    out.update(ip_state("mon:" + str(mon.get("id") or ""), enabled))
    return out


def monitor_report(mon):
    out = monitor_state(mon)
    return _with_statistics(out, "mon:" + str(mon.get("id") or ""), "ip" if out["enabled"] else None)


def report():
    return {
        "now": int(time.time()), "sample_seconds": storage.sample_seconds(),
        "devices": devices.for_each(device_report, storage.load_devices()),
        "manual": [monitor_report(m) for m in storage.load_monitors()],
    }


def problems():
    out = []

    def add(kind, group, item_id, title, name):
        out.append({"id": "%s:%s" % (kind, item_id), "group": group, "title": title + ": " + name})

    online = devices.online_map()
    for d in storage.load_devices():
        if not is_enabled(d):
            continue
        name = d.get("name") or d["id"]
        offline = online.get(d["id"]) is False
        if offline:
            add("ctrl:offline", "control", d["id"], "Offline", name)
        if watches_ip(d) and ip_state("dev:" + d["id"])["ip_state"] == "fail":
            add("mon:ip", "monitor", d["id"], "Niedostępne IP", name)
        if watches_data(d) and (offline or not sample_state(d)[0]):
            add("mon:data", "monitor", d["id"], "Brak danych/pomiarów", name)
    for m in storage.load_monitors():
        state = monitor_state(m)
        if state["ip_state"] == "fail":
            add("mon:ip", "monitor", m.get("id"), "Niedostępne IP", state["name"])
    return out


def sample_devices():
    """Próbkowanie wszystkich urządzeń z zapisem wyniku monitoringu danych."""
    def one(dev):
        try:
            state = devices.sample(dev)
            if watches_data(dev):
                record("dev:" + dev["id"], "data", state["online"] and not state.get("stale"))
        except Exception:
            log.exception("próbkowanie %s", dev.get("id"))
    devices.for_each(one, storage.load_devices())
