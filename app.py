#!/usr/bin/env python3
import base64
import copy
import json
import math
import os
import re
import signal
import socket
import socketserver
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer

try:
    from urllib.parse import unquote
except ImportError:
    from urllib import unquote

import tuya_proto
from tuya_proto import TuyaClient, TuyaError, energy_from_dps

VERSION = "0.6.1"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(BASE_DIR, "web")
DATA_DIR = os.environ.get("TUYA_DATA_DIR", os.path.join(BASE_DIR, "data"))
DEVICES_FILE = os.path.join(DATA_DIR, "devices.json")
HISTORY_DIR = os.path.join(DATA_DIR, "history")
OFFSETS_FILE = os.path.join(DATA_DIR, "energy_offsets.json")
MONITORS_FILE = os.path.join(DATA_DIR, "monitors.json")
MODULES_FILE = os.path.join(DATA_DIR, "modules.json")
ACTIONS_FILE = os.path.join(DATA_DIR, "actions.json")
SCREENS_FILE = os.path.join(DATA_DIR, "screens.json")
MONITOR_HIST_FILE = os.path.join(DATA_DIR, "monitor_history.jsonl")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
BACKGROUND_FILE = os.path.join(DATA_DIR, "background.img")
PHOTOS_DIR = os.path.join(DATA_DIR, "photos")
PHOTO_MIMES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
PHOTO_EXT_MIMES = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif"}
HEATING_FILE = os.environ.get("TUYA_HEATING_FILE", "/var/www/html/temp.json")
BG_MIMES = ("image/png", "image/jpeg", "image/webp", "image/gif")
HISTORY_LOCK = threading.Lock()
DATA_LOCK = threading.Lock()
DEVICE_LOCKS = {}
DEVICE_LOCKS_LOCK = threading.Lock()
LAST_ONLINE = {}
LAST_ONLINE_LOCK = threading.Lock()
STATUS_CACHE = {}
LAST_GOOD = {}
STATUS_LOCK = threading.Lock()
STATUS_CACHE_TTL = 4.0
LAST_GOOD_GRACE = 20.0
AUTO_SCAN_INTERVAL = 300.0
AUTO_SCAN_WAIT = 30.0
IP_MONITOR_STATE = {}
IP_MONITOR_LOCK = threading.Lock()
IP_MONITOR_INTERVAL = 300.0
IP_MONITOR_RETRY = 30.0
MONITOR_HIST = []
MONITOR_HIST_BUF = []
MONITOR_HIST_LOCK = threading.Lock()
MONITOR_HIST_DAYS = 7
MODULE_LOCK = threading.Lock()
ACTION_STATE = {}
ACTION_TIME = {}
ACTION_PENDING = {}
ACTION_LOCK = threading.Lock()
MAX_BODY = 1024 * 1024 * 6
try:
    SAMPLE_SECONDS = int(float(os.environ.get("TUYA_SAMPLE_SECONDS", "60")))
except Exception:
    SAMPLE_SECONDS = 60
if SAMPLE_SECONDS < 5:
    SAMPLE_SECONDS = 5
try:
    HISTORY_DAYS = float(os.environ.get("TUYA_HISTORY_DAYS", "7"))
except Exception:
    HISTORY_DAYS = 7.0
if HISTORY_DAYS < 1:
    HISTORY_DAYS = 1.0
try:
    FLUSH_INTERVAL = float(os.environ.get("TUYA_FLUSH_SECONDS", "900"))
except Exception:
    FLUSH_INTERVAL = 900.0
if FLUSH_INTERVAL < 10:
    FLUSH_INTERVAL = 10.0
try:
    FLUSH_BYTES = int(os.environ.get("TUYA_FLUSH_BYTES", "8192"))
except Exception:
    FLUSH_BYTES = 8192
if FLUSH_BYTES < 256:
    FLUSH_BYTES = 256
_HIST_CACHE = {}
_HIST_BUF = {}
_HIST_BYTES = {}
_HIST_LAST_FLUSH = {}


def get_lock(device_id):
    with DEVICE_LOCKS_LOCK:
        if device_id not in DEVICE_LOCKS:
            DEVICE_LOCKS[device_id] = threading.Lock()
        return DEVICE_LOCKS[device_id]


def load_devices():
    if not os.path.exists(DEVICES_FILE):
        return []
    try:
        with open(DEVICES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_devices(devices):
    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR)
    tmp = DEVICES_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(devices, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DEVICES_FILE)


def load_offsets():
    try:
        with open(OFFSETS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_offsets(data):
    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR)
    tmp = OFFSETS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OFFSETS_FILE)


def load_settings():
    default = {"sample_seconds": SAMPLE_SECONDS, "theme": "dark", "accent": "#2dd4bf", "background": "", "title": "TUYA-RPI", "panel_alpha": 100, "clock_type": "digital"}
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return default
    if not isinstance(data, dict):
        return default
    out = dict(default)
    try:
        v = int(float(data.get("sample_seconds", SAMPLE_SECONDS)))
        if v < 5:
            v = 5
        if v > 3600:
            v = 3600
        out["sample_seconds"] = v
    except Exception:
        pass
    theme = data.get("theme")
    if theme in ("dark", "light", "cream"):
        out["theme"] = theme
    accent = data.get("accent")
    if isinstance(accent, str) and re.match(r"^#[0-9a-fA-F]{6}$", accent):
        out["accent"] = accent.lower()
    bg = data.get("background")
    if isinstance(bg, str) and bg in BG_MIMES and os.path.exists(BACKGROUND_FILE):
        out["background"] = bg
    title = data.get("title")
    if isinstance(title, str):
        title = title.strip()[:25].strip()
        if title:
            out["title"] = title
    try:
        pa = int(round(float(data.get("panel_alpha", 100))))
        if pa < 0:
            pa = 0
        if pa > 100:
            pa = 100
        out["panel_alpha"] = pa
    except Exception:
        pass
    clock_type = data.get("clock_type")
    if clock_type in ("digital", "analog"):
        out["clock_type"] = clock_type
    return out


def save_settings(data):
    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SETTINGS_FILE)


def _photo_path(name):
    name = str(name or "").strip()
    if not name or len(name) > 80 or not re.match(r"^[0-9A-Za-z_\-]+\.(?:png|jpg|webp|gif)$", name):
        return None
    return os.path.join(PHOTOS_DIR, name)


def _int_list(value, length=None):
    out = []
    if isinstance(value, list):
        for x in value:
            try:
                out.append(int(x))
            except Exception:
                out.append(0)
    if length is not None:
        if len(out) > length:
            out = out[-length:]
        elif len(out) < length:
            out = [0] * (length - len(out)) + out
    return out


def heating_snapshot():
    res = {
        "online": False,
        "age_seconds": None,
        "temp_c": None,
        "heat_on_c": None,
        "heat_off_c": None,
        "temp_shift_c": 0.0,
        "diff_shift_c": 0.0,
        "heating": False,
        "raw_heating": False,
        "manual_run": 0,
        "manual_pause": 0,
        "manual_stop": 0,
        "booster": 0,
        "temp_arr": [],
        "heat_arr": [],
        "now": int(time.time()),
    }
    try:
        mtime = os.path.getmtime(HEATING_FILE)
        with open(HEATING_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return res
    if not isinstance(data, dict):
        return res
    age = max(0.0, time.time() - mtime)
    temp_arr = _int_list(data.get("TEMP_ARR"), 1440)
    heat_arr = _int_list(data.get("HEAT_ARR"), 1440)
    res["temp_arr"] = temp_arr
    res["heat_arr"] = heat_arr
    res["age_seconds"] = int(round(age))
    res["online"] = age <= 60.0

    def cdeg(key):
        try:
            return float(data.get(key)) / 100.0
        except Exception:
            return None

    def idef(key):
        try:
            return int(data.get(key) or 0)
        except Exception:
            return 0

    res["temp_c"] = cdeg("LAST_AVG")
    res["heat_on_c"] = cdeg("HEAT_ON")
    res["heat_off_c"] = cdeg("HEAT_OFF")
    ts = cdeg("TEMP_SHIFT")
    ds = cdeg("DIFF_SHIFT")
    res["temp_shift_c"] = ts if ts is not None else 0.0
    res["diff_shift_c"] = ds if ds is not None else 0.0
    res["manual_run"] = idef("MANUAL_RUN")
    res["manual_pause"] = idef("MANUAL_PAUSE")
    res["manual_stop"] = idef("MANUAL_STOP")
    res["booster"] = idef("BOOSTER")
    heat_now = bool(heat_arr and heat_arr[-1])
    res["raw_heating"] = heat_now
    res["heating"] = bool(heat_now and not res["manual_stop"] and not res["manual_pause"])
    return res


def current_sample_seconds():
    return load_settings()["sample_seconds"]


def get_offset_info(dev_id):
    rec = load_offsets().get(dev_id)
    offset = 0.0
    reset_at = 0
    if isinstance(rec, dict):
        try:
            offset = float(rec.get("offset_wh") or 0)
        except Exception:
            offset = 0.0
        try:
            reset_at = int(rec.get("reset_at") or 0)
        except Exception:
            reset_at = 0
    return offset, reset_at


def get_offset(dev_id):
    return get_offset_info(dev_id)[0]


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v)


def _sample_power(s):
    if isinstance(s, list) and len(s) >= 6:
        return _num(s[2])
    return None


def integrate_power_wh(raw, bucket_start, end_ts, clip_start=None, bucket_sec=3600.0):
    if clip_start is None:
        clip_start = bucket_start
    lo = max(bucket_start, clip_start)
    max_gap = max(120.0, current_sample_seconds() * 3.0)
    if bucket_sec <= 0:
        bucket_sec = 3600.0
    segs = []
    for i in range(len(raw) - 1):
        s0 = raw[i]
        s1 = raw[i + 1]
        if not (isinstance(s0, list) and isinstance(s1, list) and len(s0) >= 6 and len(s1) >= 6):
            continue
        p0 = _num(s0[2])
        p1 = _num(s1[2])
        if p0 is None or p1 is None:
            continue
        t0 = s0[0]
        t1 = min(s1[0], t0 + max_gap)
        if t1 > t0:
            segs.append((t0, t1, (p0 + p1) / 2.0))
    if raw:
        last = raw[-1]
        if isinstance(last, list) and len(last) >= 6:
            p = _num(last[2])
            if p is not None:
                t0 = last[0]
                t1 = min(end_ts, t0 + max_gap)
                if t1 > t0:
                    segs.append((t0, t1, p))
    out = {}
    for t0, t1, pavg in segs:
        a = max(t0, lo)
        b = min(t1, end_ts)
        if b <= a:
            continue
        cur = a
        while cur < b:
            hb = int((cur - bucket_start) // bucket_sec)
            seg_end = min(b, bucket_start + (hb + 1) * bucket_sec)
            out[hb] = out.get(hb, 0.0) + pavg * (seg_end - cur) / 3600.0
            cur = seg_end
    return out


def total_energy_wh(raw, end_ts):
    return sum(integrate_power_wh(raw, 0, end_ts).values())


def _safe_id(dev_id):
    return "".join(c if (c.isalnum() or c in "-_") else "_" for c in dev_id)


def history_file_path(dev_id, ts):
    day = time.strftime("%Y%m%d", time.localtime(ts))
    return os.path.join(HISTORY_DIR, "%s-%s.jsonl" % (_safe_id(dev_id), day))


def _append_lines(path, lines):
    if not os.path.isdir(HISTORY_DIR):
        os.makedirs(HISTORY_DIR)
    with open(path, "a", encoding="utf-8") as f:
        f.write("".join(lines))
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass


def _read_jsonl_files(dev_id):
    safe = _safe_id(dev_id)
    samples = []
    if not os.path.isdir(HISTORY_DIR):
        return samples
    try:
        names = sorted(os.listdir(HISTORY_DIR))
    except Exception:
        return samples
    prefix = safe + "-"
    for fn in names:
        if not (fn.startswith(prefix) and fn.endswith(".jsonl")):
            continue
        try:
            with open(os.path.join(HISTORY_DIR, fn), "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        s = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(s, list) and len(s) >= 6:
                        samples.append(s)
        except Exception:
            pass
    samples.sort(key=lambda s: s[0])
    return samples


def _get_history_locked(dev_id):
    if dev_id not in _HIST_CACHE:
        samples = _read_jsonl_files(dev_id)
        cutoff = int(time.time()) - int(HISTORY_DAYS * 86400)
        if samples and samples[0][0] < cutoff:
            samples = [s for s in samples if s[0] >= cutoff]
        _HIST_CACHE[dev_id] = samples
    return _HIST_CACHE[dev_id]


def get_history(dev_id):
    with HISTORY_LOCK:
        return list(_get_history_locked(dev_id))


def _flush_locked(dev_id):
    buf = _HIST_BUF.get(dev_id) or []
    _HIST_LAST_FLUSH[dev_id] = time.time()
    _HIST_BYTES[dev_id] = 0
    if not buf:
        return
    _HIST_BUF[dev_id] = []
    groups = {}
    for s in buf:
        p = history_file_path(dev_id, s[0])
        groups.setdefault(p, []).append(json.dumps(s, separators=(",", ":")))
    for p in groups:
        try:
            _append_lines(p, [line + "\n" for line in groups[p]])
        except Exception:
            pass


def flush_all():
    with HISTORY_LOCK:
        for dev_id in list(_HIST_BUF.keys()):
            _flush_locked(dev_id)


def _cleanup_old_files_locked():
    if not os.path.isdir(HISTORY_DIR):
        return
    limit_ts = time.time() - HISTORY_DAYS * 86400 - 86400
    limit_day = time.strftime("%Y%m%d", time.localtime(limit_ts))
    try:
        names = os.listdir(HISTORY_DIR)
    except Exception:
        return
    for fn in names:
        if fn.endswith(".jsonl") and len(fn) > 14:
            day = fn[-14:-6]
            if day.isdigit() and day < limit_day:
                try:
                    os.remove(os.path.join(HISTORY_DIR, fn))
                except Exception:
                    pass


def migrate_legacy_history(devices=None):
    if not os.path.isdir(HISTORY_DIR):
        return
    try:
        names = os.listdir(HISTORY_DIR)
    except Exception:
        return
    id_map = {}
    for d in (devices or []):
        try:
            id_map[_safe_id(d["id"])] = d["id"]
        except Exception:
            pass
    for fn in names:
        if not fn.endswith(".json"):
            continue
        path = os.path.join(HISTORY_DIR, fn)
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            samples = data.get("samples") if isinstance(data, dict) else None
            if not isinstance(samples, list):
                continue
            base = fn[:-5]
            dev_id = id_map.get(base, base)
            groups = {}
            for s in samples:
                if not (isinstance(s, list) and len(s) >= 6 and isinstance(s[0], (int, float))):
                    continue
                s = list(s[:6])
                p = history_file_path(dev_id, s[0])
                groups.setdefault(p, []).append(json.dumps(s, separators=(",", ":")) + "\n")
            for p in groups:
                _append_lines(p, groups[p])
            os.remove(path)
        except Exception:
            pass


def raw_energy_wh(dps):
    if not isinstance(dps, dict):
        return None
    if any(k in dps for k in ("21", "22", "23")):
        v = dps.get("20")
    else:
        v = dps.get("17")
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(round(v))


def record_sample(dev_id, st):
    dps = st.get("dps")
    if not st.get("online") or not isinstance(dps, dict):
        return
    en = st.get("energy") or {}
    ts = int(time.time())
    sample = [ts, 1 if st.get("on") else 0,
              en.get("power_w"), en.get("voltage_v"), en.get("current_a"),
              raw_energy_wh(dps)]
    with HISTORY_LOCK:
        samples = _get_history_locked(dev_id)
        if samples and isinstance(samples[-1], list) and samples[-1][0] == ts:
            samples[-1] = sample
            buf = _HIST_BUF.get(dev_id) or []
            if buf and isinstance(buf[-1], list) and buf[-1][0] == ts:
                buf[-1] = sample
            else:
                buf.append(sample)
        else:
            samples.append(sample)
            _HIST_BUF.setdefault(dev_id, []).append(sample)
        cutoff = ts - int(HISTORY_DAYS * 86400)
        if samples and samples[0][0] < cutoff:
            drop = 0
            while drop < len(samples) and samples[drop][0] < cutoff:
                drop += 1
            del samples[:drop]
        line_len = len(json.dumps(sample, separators=(",", ":"))) + 1
        _HIST_BYTES[dev_id] = _HIST_BYTES.get(dev_id, 0) + line_len
        now = time.time()
        last = _HIST_LAST_FLUSH.get(dev_id, 0.0)
        if (now - last >= FLUSH_INTERVAL) or (_HIST_BYTES.get(dev_id, 0) >= FLUSH_BYTES):
            _flush_locked(dev_id)


def history_payload(dev_id, hours):
    now = int(time.time())
    try:
        hours = float(hours)
    except Exception:
        hours = 24.0
    hours = max(1.0, min(24.0 * HISTORY_DAYS, hours))
    start = now - int(hours * 3600)
    raw = get_history(dev_id)
    offset, reset_at = get_offset_info(dev_id)
    filtered = [s for s in raw if isinstance(s, list) and len(s) >= 6 and s[0] >= start]

    def kwh_of(s):
        wh = s[5]
        if isinstance(wh, bool) or not isinstance(wh, (int, float)):
            return None
        return round(max(0.0, (wh - offset) / 1000.0), 3)

    hstart = (now // 3600 - 23) * 3600
    e_buckets = integrate_power_wh(raw, hstart, now)
    energy_hourly = []
    for i in range(24):
        hs = hstart + i * 3600
        kwh = round(e_buckets.get(i, 0.0) / 1000.0, 4)
        energy_hourly.append([hs, kwh])

    range_n = 24
    range_sec = float(now - start) if now > start else float(hours) * 3600.0
    range_bucket_sec = range_sec / float(range_n)
    e_range = integrate_power_wh(raw, start, now, clip_start=start, bucket_sec=range_bucket_sec)
    energy_range_buckets = []
    for i in range(range_n):
        ts = int(start + i * range_bucket_sec)
        kwh = round(e_range.get(i, 0.0) / 1000.0, 4)
        energy_range_buckets.append([ts, kwh])
    energy_range = {
        "kwh": round(sum(e_range.values()) / 1000.0, 4),
        "buckets": energy_range_buckets,
        "bucket_seconds": round(range_bucket_sec, 1),
        "hours": hours,
        "start": start,
        "now": now,
    }

    buckets = [[hstart + i * 3600, 0.0] for i in range(24)]
    load_secs = [0.0] * 24
    max_gap = max(120.0, current_sample_seconds() * 3.0)

    def mark_load(t0, t1):
        t1 = min(t1, t0 + max_gap)
        a = max(t0, hstart)
        b = min(t1, now)
        if b <= a:
            return
        cur = a
        while cur < b:
            idx = int((cur - hstart) // 3600)
            if idx < 0:
                idx = 0
            if idx > 23:
                break
            seg_end = min(b, hstart + (idx + 1) * 3600)
            load_secs[idx] += seg_end - cur
            cur = seg_end

    for i in range(len(raw) - 1):
        s0 = raw[i]
        s1 = raw[i + 1]
        if not (isinstance(s0, list) and isinstance(s1, list) and len(s0) >= 6 and len(s1) >= 6):
            continue
        p0 = _num(s0[2])
        p1 = _num(s1[2])
        if p0 is not None and p1 is not None and max(p0, p1) > 1.0:
            mark_load(s0[0], s1[0])
    if raw:
        llast = raw[-1]
        if isinstance(llast, list) and len(llast) >= 6:
            pl = _num(llast[2])
            if pl is not None and pl > 1.0:
                mark_load(llast[0], now)
    load_hourly = [[buckets[i][0], int(min(3600, round(load_secs[i])))] for i in range(24)]

    for i in range(len(raw) - 1):
        s0 = raw[i]
        s1 = raw[i + 1]
        if not (isinstance(s0, list) and isinstance(s1, list) and len(s0) >= 6 and len(s1) >= 6):
            continue
        if not s0[1]:
            continue
        t0 = s0[0]
        t1 = min(s1[0], now)
        if t1 <= t0 or t1 <= hstart:
            continue
        a = max(t0, hstart)
        while a < t1:
            idx = int((a - hstart) // 3600)
            if idx < 0:
                idx = 0
            if idx > 23:
                break
            b = min(t1, hstart + (idx + 1) * 3600)
            buckets[idx][1] += (b - a)
            a = b
    if raw and isinstance(raw[-1], list) and len(raw[-1]) >= 6 and raw[-1][1]:
        a = max(raw[-1][0], hstart)
        t1 = now
        while a < t1:
            idx = int((a - hstart) // 3600)
            if idx < 0:
                idx = 0
            if idx > 23:
                break
            b = min(t1, hstart + (idx + 1) * 3600)
            buckets[idx][1] += (b - a)
            a = b
    hourly = [[b[0], int(min(3600, round(b[1])))] for b in buckets]

    def avg(chunk, idx):
        vals = [c[idx] for c in chunk if isinstance(c[idx], (int, float)) and not isinstance(c[idx], bool)]
        return round(sum(vals) / float(len(vals)), 3) if vals else None

    points = []
    max_points = 600
    if len(filtered) <= max_points:
        for s in filtered:
            points.append([s[0], s[1], s[2], s[3], s[4], None])
    else:
        step = int(math.ceil(len(filtered) / float(max_points)))
        for i in range(0, len(filtered), step):
            chunk = filtered[i:i + step]
            a_on = avg(chunk, 1)
            points.append([chunk[len(chunk) // 2][0], 1 if (a_on is not None and a_on >= 0.5) else 0,
                           avg(chunk, 2), avg(chunk, 3), avg(chunk, 4), None])
    last_raw = None
    for s in reversed(raw):
        if isinstance(s, list) and len(s) >= 6 and isinstance(s[5], (int, float)) and not isinstance(s[5], bool):
            last_raw = s[5]
            break
    return {
        "ok": True, "id": dev_id, "now": now, "start": start, "hours": hours,
        "samples": points, "hourly": hourly, "energy_hourly": energy_hourly, "energy_range": energy_range,
        "load_hourly": load_hourly, "hourly_start": hstart,
        "energy": {"offset_wh": offset, "raw_wh": last_raw, "reset_at": reset_at},
        "sample_seconds": current_sample_seconds(),
    }


def recorder_loop():
    last_run = 0.0
    while True:
        interval = float(current_sample_seconds())
        now = time.time()
        if last_run <= 0.0 or now - last_run >= interval:
            last_run = now
            try:
                for dev in load_devices():
                    try:
                        st = query_device(dev, use_cache=False)
                        if st.get("online"):
                            record_sample(dev["id"], st)
                        mon_ip, mon_data = dev_monitor_flags(dev)
                        if dev_monitor_enabled(dev) and mon_data:
                            ok_data = bool(st.get("online") and isinstance(st.get("energy"), dict))
                            record_monitor_result("dev:" + dev["id"], "data", ok_data)
                    except Exception:
                        pass
            except Exception:
                pass
            continue
        wait = last_run + interval - time.time()
        if wait > 2.0:
            wait = 2.0
        if wait < 0.2:
            wait = 0.2
        time.sleep(wait)


def auto_discover_loop():
    last_scan = 0.0
    while True:
        time.sleep(AUTO_SCAN_WAIT)
        try:
            devices = load_devices()
            if not devices:
                continue
            now = time.time()
            if now - last_scan < AUTO_SCAN_INTERVAL:
                continue
            offline = []
            with LAST_ONLINE_LOCK:
                for d in devices:
                    if LAST_ONLINE.get(d["id"]) is False:
                        offline.append(d["id"])
            if not offline:
                continue
            last_scan = now
            found = tuya_proto.discover(seconds=4, sweep=True)
            by_id = {}
            for r in found:
                gw = r.get("gw_id")
                if gw and r.get("ip"):
                    by_id[gw] = r
            if not by_id:
                continue
            changed = []
            with DATA_LOCK:
                devs = load_devices()
                for d in devs:
                    if d["id"] not in offline:
                        continue
                    r = by_id.get(d["id"])
                    if not r:
                        continue
                    if r["ip"] and r["ip"] != d.get("ip"):
                        old_ip = d.get("ip")
                        d["ip"] = r["ip"]
                        ver = r.get("version")
                        if ver in ("3.4", "3.5"):
                            d["version"] = ver
                        d["ip_notice"] = True
                        changed.append(d["id"])
                        print("Auto-aktualizacja IP %s: %s -> %s" % (d["id"], old_ip, r["ip"]))
                if changed:
                    save_devices(devs)
                    with LAST_ONLINE_LOCK:
                        for cid in changed:
                            LAST_ONLINE.pop(cid, None)
        except Exception:
            pass


def flusher_loop():
    last_clean = 0.0
    while True:
        time.sleep(30)
        now = time.time()
        try:
            flush_monitor_history()
        except Exception:
            pass
        try:
            with HISTORY_LOCK:
                for dev_id in list(_HIST_BUF.keys()):
                    if _HIST_BUF.get(dev_id) and now - _HIST_LAST_FLUSH.get(dev_id, 0.0) >= FLUSH_INTERVAL:
                        _flush_locked(dev_id)
                if now - last_clean >= 600:
                    last_clean = now
                    _cleanup_old_files_locked()
        except Exception:
            pass


def normalize_device(raw):
    if not isinstance(raw, dict):
        raise ValueError("urządzenie musi być obiektem JSON")
    d = {}
    def _flag(v):
        if v is None:
            return True
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() not in ("0", "false", "no", "off", "")
        return bool(v)
    d["monitor_ip"] = _flag(raw.get("monitor_ip"))
    d["monitor_data"] = _flag(raw.get("monitor_data"))
    d["monitor_enabled"] = _flag(raw.get("monitor_enabled"))
    d["id"] = str(raw.get("device_id") or raw.get("id") or raw.get("gwId") or "").strip()
    d["key"] = str(raw.get("key") or raw.get("local_key") or "").strip()
    d["ip"] = str(raw.get("ip") or raw.get("address") or "").strip()
    version = str(raw.get("version") or "3.3").strip()
    try:
        version = "%.1f" % float(version)
    except Exception:
        version = "3.3"
    if version not in ("3.3", "3.4", "3.5"):
        raise ValueError("wersja protokołu musi być 3.3, 3.4 lub 3.5 (jest %s)" % version)
    d["version"] = version
    d["dp"] = str(raw.get("dp") or "1").strip() or "1"
    d["name"] = str(raw.get("name") or "").strip() or d["id"][:10]
    if not d["id"]:
        raise ValueError("brak device id")
    if not d["key"]:
        raise ValueError("brak local key")
    if not d["ip"]:
        raise ValueError("brak adresu ip")
    return d


def parse_import(text):
    data = json.loads(text)
    if isinstance(data, dict):
        if isinstance(data.get("devices"), list):
            data = data["devices"]
        elif data.get("id") or data.get("gwId") or data.get("device_id"):
            data = [data]
        elif "result" in data and isinstance(data["result"], list):
            data = data["result"]
        else:
            data = []
    if not isinstance(data, list):
        raise ValueError("zły format JSON (oczekuje listy urządzeń)")
    out = []
    for item in data:
        if not isinstance(item, dict):
            continue
        if not (item.get("key") or item.get("local_key")):
            continue
        out.append(normalize_device(item))
    if not out:
        raise ValueError("nie znaleziono urządzeń z kluczem (key / local_key)")
    return out


def query_device(dev, use_cache=True):
    now = time.time()
    with STATUS_LOCK:
        ent = STATUS_CACHE.get(dev["id"])
        if use_cache and ent and (now - ent[0]) <= STATUS_CACHE_TTL:
            cached = ent[1]
            if cached.get("ip") == dev.get("ip") and cached.get("name") == dev.get("name"):
                return copy.deepcopy(cached)
    base = {
        "id": dev["id"], "name": dev["name"], "ip": dev["ip"],
        "version": dev["version"], "dp": dev["dp"],
        "online": False, "on": None, "dps": None, "energy": None, "error": None,
        "ip_notice": bool(dev.get("ip_notice")),
    }
    try:
        version = float(dev["version"])
    except Exception:
        version = 3.3
    last_err = "błąd połączenia"
    ok = False
    with get_lock(dev["id"]):
        for attempt in range(2):
            try:
                st = TuyaClient(dev["id"], dev["ip"], dev["key"], version).status()
                dps = st.get("dps") if isinstance(st, dict) else None
                if not isinstance(dps, dict):
                    raise TuyaError("brak dps w odpowiedzi urządzenia")
                base["online"] = True
                base["on"] = bool(dps.get(dev["dp"]))
                base["dps"] = dps
                en = energy_from_dps(dps)
                offset = get_offset(dev["id"])
                hist_raw = get_history(dev["id"])
                total_wh = total_energy_wh(hist_raw, time.time())
                en["energy_kwh"] = round(max(0.0, (total_wh - offset) / 1000.0), 4)
                base["energy"] = en
                ok = True
                break
            except Exception as e:
                last_err = e
                if attempt == 0:
                    time.sleep(0.3)
    if ok:
        base["error"] = None
        with STATUS_LOCK:
            ts = time.time()
            STATUS_CACHE[dev["id"]] = (ts, copy.deepcopy(base))
            LAST_GOOD[dev["id"]] = (ts, copy.deepcopy(base))
    else:
        base["error"] = str(last_err)
        with STATUS_LOCK:
            lg = LAST_GOOD.get(dev["id"])
        if lg and (time.time() - lg[0]) <= LAST_GOOD_GRACE:
            lg_state = lg[1]
            if lg_state.get("ip") == dev.get("ip") and lg_state.get("name") == dev.get("name"):
                base = copy.deepcopy(lg_state)
                base["stale"] = True
                base["ip_notice"] = bool(dev.get("ip_notice"))
                base["error"] = None
    with LAST_ONLINE_LOCK:
        LAST_ONLINE[dev["id"]] = bool(base["online"])
    return base


def status_all(devices):
    if not devices:
        return []
    if len(devices) == 1:
        return [query_device(devices[0])]
    workers = min(8, len(devices))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(query_device, devices))


def load_monitors():
    if not os.path.exists(MONITORS_FILE):
        return []
    try:
        with open(MONITORS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_monitors(monitors):
    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR)
    tmp = MONITORS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(monitors, f, ensure_ascii=False, indent=1)
    os.replace(tmp, MONITORS_FILE)


def normalize_monitor(raw):
    if not isinstance(raw, dict):
        raise ValueError("monitor musi być obiektem JSON")
    name = str(raw.get("name") or "").strip()
    ip = str(raw.get("ip") or "").strip()
    if not ip:
        raise ValueError("brak adresu ip / hosta")
    if len(ip) > 253 or not re.match(r"^[0-9A-Za-z_.:\-]+$", ip):
        raise ValueError("nieprawidłowy adres ip / host")
    method = str(raw.get("method") or "ping").strip().lower()
    if method not in ("ping", "tcp"):
        raise ValueError("metoda monitorowania musi być ping lub tcp")
    port = None
    if method == "tcp":
        try:
            port = int(raw.get("port") or 80)
        except Exception:
            raise ValueError("nieprawidłowy port")
        if port < 1 or port > 65535:
            raise ValueError("port musi być w zakresie 1..65535")
    mid = str(raw.get("id") or "").strip() or ("mon-" + uuid.uuid4().hex[:10])
    if len(mid) > 64 or not re.match(r"^[0-9A-Za-z_.\-]+$", mid):
        raise ValueError("nieprawidłowy identyfikator monitora")
    def _flag(v):
        if v is None:
            return True
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() not in ("0", "false", "no", "off", "")
        return bool(v)
    return {
        "id": mid,
        "name": name or ip,
        "ip": ip,
        "method": method,
        "port": port,
        "enabled": _flag(raw.get("enabled")),
    }


def _bool_flag(v, default=True):
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(v)


def tcp_probe(ip, port=6668, timeout=2.0):
    t0 = time.time()
    ok = False
    err = ""
    try:
        sock = socket.create_connection((ip, port), timeout)
        sock.close()
        ok = True
    except Exception as e:
        err = str(e) or type(e).__name__
    return ok, int(round((time.time() - t0) * 1000.0)), err


def ping_probe(ip, timeout=2.0, count=1):
    t0 = time.time()
    ok = False
    err = ""
    ms = None
    try:
        wait_sec = str(int(max(1, round(timeout))))
        cmd = ["ping", "-c", str(int(count)), "-W", wait_sec, ip]
        if count > 1:
            cmd = ["ping", "-c", str(int(count)), "-i", "0.2", "-W", wait_sec, ip]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            out, _ = proc.communicate(timeout=timeout * count + 3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            out = b""
            err = "timeout"
        text = out.decode("utf-8", "replace")
        if proc.returncode == 0:
            ok = True
            m = re.search(r"rtt min/avg/max/mdev\s*=\s*[0-9.]+/([0-9.]+)/", text)
            if m:
                ms = float(m.group(1))
            else:
                m = re.search(r"time[=<]\s*([0-9.]+)\s*ms", text)
                if m:
                    ms = float(m.group(1))
        elif not err:
            err = "brak odpowiedzi na ping"
    except Exception as e:
        err = str(e) or type(e).__name__
    if ms is None:
        ms = (time.time() - t0) * 1000.0
    return ok, round(ms, 1) if count > 1 else int(round(ms)), err


def load_monitor_history():
    cutoff = int(time.time()) - MONITOR_HIST_DAYS * 86400
    items = []
    try:
        if os.path.exists(MONITOR_HIST_FILE):
            with open(MONITOR_HIST_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    ts = rec.get("ts")
                    if not isinstance(ts, (int, float)) or int(ts) < cutoff:
                        continue
                    ms = rec.get("ms")
                    try:
                        ms = round(float(ms), 1) if ms is not None else None
                    except Exception:
                        ms = None
                    items.append({"ts": int(ts), "key": str(rec.get("key") or ""), "kind": str(rec.get("kind") or "ip"), "ok": 1 if rec.get("ok") else 0, "ms": ms})
    except Exception:
        items = []
    with MONITOR_HIST_LOCK:
        del MONITOR_HIST[:]
        MONITOR_HIST.extend(items)


def record_monitor_result(key, kind, ok, ms=None):
    if not key or not kind:
        return
    now = int(time.time())
    rec = {"ts": now, "key": key, "kind": kind, "ok": 1 if ok else 0}
    if ms is not None:
        try:
            rec["ms"] = round(float(ms), 1)
        except Exception:
            pass
    line = json.dumps(rec, separators=(",", ":"))

    cutoff = now - MONITOR_HIST_DAYS * 86400
    with MONITOR_HIST_LOCK:
        MONITOR_HIST.append(rec)
        MONITOR_HIST_BUF.append(line)
        if len(MONITOR_HIST) > 30000:
            MONITOR_HIST[:] = [x for x in MONITOR_HIST if x.get("ts", 0) >= cutoff]


def flush_monitor_history():
    with MONITOR_HIST_LOCK:
        if not MONITOR_HIST_BUF:
            return
        lines = list(MONITOR_HIST_BUF)
        del MONITOR_HIST_BUF[:]
    try:
        if not os.path.isdir(DATA_DIR):
            os.makedirs(DATA_DIR)
        with open(MONITOR_HIST_FILE, "a", encoding="utf-8") as f:
            for ln in lines:
                f.write(ln + "\n")
    except Exception:
        pass


def availability_buckets(key, kind, hours=24, buckets=24):
    now = int(time.time())
    start = now - hours * 3600
    step = (hours * 3600.0) / float(buckets)
    totals = [0] * buckets
    oks = [0] * buckets
    with MONITOR_HIST_LOCK:
        items = list(MONITOR_HIST)
    for x in items:
        if x.get("key") != key or x.get("kind") != kind:
            continue
        ts = x.get("ts", 0)
        if ts < start or ts > now + step:
            continue
        idx = int((ts - start) / step)
        if idx < 0:
            idx = 0
        if idx >= buckets:
            idx = buckets - 1
        totals[idx] += 1
        if x.get("ok"):
            oks[idx] += 1
    out = []
    tot = 0
    okc = 0
    for i in range(buckets):
        if totals[i] <= 0:
            out.append(None)
        else:
            out.append(int(round(100.0 * oks[i] / totals[i])))
        tot += totals[i]
        okc += oks[i]
    return {
        "buckets": out,
        "pct": int(round(100.0 * okc / tot)) if tot else None,
        "checks": tot,
        "ok_count": okc,
        "counts": totals,
        "kind": kind,
    }


def latency_buckets(key, kind, hours=24, buckets=24):
    now = int(time.time())
    start = now - hours * 3600
    step = (hours * 3600.0) / float(buckets)
    sums = [0.0] * buckets
    counts = [0] * buckets
    with MONITOR_HIST_LOCK:
        items = list(MONITOR_HIST)
    for x in items:
        if x.get("key") != key or x.get("kind") != kind:
            continue
        ms = x.get("ms")
        if ms is None:
            continue
        ts = x.get("ts", 0)
        if ts < start or ts > now + step:
            continue
        idx = int((ts - start) / step)
        if idx < 0:
            idx = 0
        if idx >= buckets:
            idx = buckets - 1
        sums[idx] += float(ms)
        counts[idx] += 1
    out = []
    total_sum = 0.0
    total_cnt = 0
    min_ms = None
    max_ms = None
    for i in range(buckets):
        if counts[i] <= 0:
            out.append(None)
        else:
            out.append(round(sums[i] / counts[i], 1))
        total_sum += sums[i]
        total_cnt += counts[i]
    for x in items:
        if x.get("key") != key or x.get("kind") != kind:
            continue
        ms = x.get("ms")
        if ms is None:
            continue
        ts = x.get("ts", 0)
        if ts < start or ts > now + step:
            continue
        ms = float(ms)
        if min_ms is None or ms < min_ms:
            min_ms = ms
        if max_ms is None or ms > max_ms:
            max_ms = ms
    return {
        "buckets": out,
        "avg_ms": round(total_sum / total_cnt, 1) if total_cnt else None,
        "min_ms": round(min_ms, 1) if min_ms is not None else None,
        "max_ms": round(max_ms, 1) if max_ms is not None else None,
        "checks": total_cnt,
        "counts": counts,
        "kind": kind,
    }


def ip_state_for(key):
    with IP_MONITOR_LOCK:
        st = IP_MONITOR_STATE.get(key)
        if not st:
            return {"ip_ok": None, "ip_ms": None, "ip_error": None, "ip_state": "pending", "ip_checked_at": None}
        return {
            "ip_ok": st.get("ok"),
            "ip_ms": st.get("ms"),
            "ip_error": st.get("error"),
            "ip_state": st.get("state") or "pending",
            "ip_checked_at": st.get("checked_at") or None,
        }


def dev_monitor_flags(dev):
    return _bool_flag(dev.get("monitor_ip")), _bool_flag(dev.get("monitor_data"))


def dev_monitor_enabled(dev):
    return _bool_flag(dev.get("monitor_enabled"))


def monitor_one(dev, sample_seconds):
    ip = dev.get("ip") or ""
    mon_enabled = dev_monitor_enabled(dev)
    mon_ip, mon_data = dev_monitor_flags(dev)
    if not mon_enabled:
        mon_ip = False
        mon_data = False
    if mon_ip:
        ipst = ip_state_for("dev:" + dev["id"])
    else:
        ipst = {"ip_ok": None, "ip_ms": None, "ip_error": None, "ip_state": "disabled", "ip_checked_at": None}
    if mon_data:
        st = query_device(dev)
        hist = get_history(dev["id"])
        last_ts = hist[-1][0] if hist else None
        age = round(time.time() - last_ts, 1) if last_ts else None
        max_age = max(180.0, float(sample_seconds) * 3.0)
        sample_ok = bool(last_ts is not None and age is not None and age <= max_age)
        en = st.get("energy") if isinstance(st.get("energy"), dict) else {}
    else:
        st = {"online": None, "error": None, "on": None, "energy": None}
        hist = []
        last_ts = None
        age = None
        max_age = max(180.0, float(sample_seconds) * 3.0)
        sample_ok = None
        en = {}
    if not ip and mon_ip:
        ipst = {"ip_ok": False, "ip_ms": 0, "ip_error": "brak adresu IP", "ip_state": "fail", "ip_checked_at": None}
    out = {
        "id": dev["id"],
        "name": dev.get("name") or dev["id"],
        "ip": ip,
        "monitor_enabled": mon_enabled,
        "monitor_ip": mon_ip,
        "monitor_data": mon_data,
        "ip_ok": ipst.get("ip_ok"),
        "ip_ms": ipst.get("ip_ms"),
        "ip_error": ipst.get("ip_error"),
        "ip_state": ipst.get("ip_state"),
        "ip_checked_at": ipst.get("ip_checked_at"),
        "online": bool(st.get("online")) if mon_data else None,
        "online_error": st.get("error"),
        "on": st.get("on"),
        "power_w": en.get("power_w"),
        "sample_ok": sample_ok,
        "sample_state": ("disabled" if not mon_data else ("ok" if sample_ok else "fail")),
        "last_sample_ts": int(last_ts) if last_ts else None,
        "sample_age_seconds": age,
        "max_sample_age_seconds": max_age,
        "samples": len(hist),
    }
    return out


def monitor_manual_one(mon):
    ip = mon.get("ip") or ""
    method = mon.get("method") or "ping"
    port = mon.get("port")
    enabled = _bool_flag(mon.get("enabled"))
    if enabled:
        ipst = ip_state_for("mon:" + str(mon.get("id") or ""))
    else:
        ipst = {"ip_ok": None, "ip_ms": None, "ip_error": None, "ip_state": "disabled", "ip_checked_at": None}
    if not ip and enabled:
        ipst = {"ip_ok": False, "ip_ms": 0, "ip_error": "brak adresu IP", "ip_state": "fail", "ip_checked_at": None}
    return {
        "id": mon.get("id"),
        "name": mon.get("name") or ip,
        "ip": ip,
        "method": method,
        "port": port,
        "enabled": enabled,
        "ip_ok": ipst.get("ip_ok"),
        "ip_ms": ipst.get("ip_ms"),
        "ip_error": ipst.get("ip_error"),
        "ip_state": ipst.get("ip_state"),
        "ip_checked_at": ipst.get("ip_checked_at"),
    }


def monitor_all(devices):
    manual = load_monitors()
    ss = current_sample_seconds()
    tuya_res = []
    manual_res = []
    workers = min(8, max(1, len(devices) + len(manual)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        f_tuya = [ex.submit(monitor_one, d, ss) for d in devices]
        f_man = [ex.submit(monitor_manual_one, m) for m in manual]
        for f in f_tuya:
            tuya_res.append(f.result())
        for f in f_man:
            manual_res.append(f.result())
    for d, res in zip(devices, tuya_res):
        mon_ip, mon_data = dev_monitor_flags(d)
        enabled = dev_monitor_enabled(d)
        kind = "ip" if mon_ip else ("data" if mon_data else None)
        res["avail"] = availability_buckets("dev:" + d["id"], kind) if (enabled and kind) else None
        res["latency"] = latency_buckets("dev:" + d["id"], kind) if (enabled and kind) else None
    for m, res in zip(manual, manual_res):
        enabled = _bool_flag(m.get("enabled"))
        res["avail"] = availability_buckets("mon:" + str(m.get("id") or ""), "ip") if enabled else None
        res["latency"] = latency_buckets("mon:" + str(m.get("id") or ""), "ip") if enabled else None
    return tuya_res, manual_res


def ip_monitor_targets():
    out = []
    try:
        for d in load_devices():
            if not dev_monitor_enabled(d):
                continue
            mon_ip, _ = dev_monitor_flags(d)
            if mon_ip and d.get("ip"):
                out.append({"key": "dev:" + d["id"], "ip": d["ip"], "method": "ping", "port": None})
    except Exception:
        pass
    try:
        for m in load_monitors():
            if m.get("ip") and _bool_flag(m.get("enabled")):
                out.append({"key": "mon:" + str(m.get("id") or ""), "ip": m["ip"], "method": m.get("method") or "ping", "port": m.get("port")})
    except Exception:
        pass
    return out


def ip_probe_target(t, attempt=0):
    if t.get("method") == "tcp":
        return tcp_probe(t["ip"], int(t.get("port") or 80), 2.0)
    if attempt == 0:
        return ping_probe(t["ip"], 2.0, 5)
    return ping_probe(t["ip"], 2.0, 1)


def ip_monitor_loop():
    next_cycle = 0.0
    while True:
        try:
            now = time.time()
            targets = {}
            for t in ip_monitor_targets():
                targets[t["key"]] = t
            with IP_MONITOR_LOCK:
                for k in list(IP_MONITOR_STATE.keys()):
                    if k not in targets:
                        del IP_MONITOR_STATE[k]
                for k in targets:
                    if k not in IP_MONITOR_STATE:
                        IP_MONITOR_STATE[k] = {
                            "ok": None, "ms": None, "error": None, "checked_at": 0,
                            "state": "pending", "next_at": now, "attempts": 0,
                        }
            if now >= next_cycle:
                next_cycle = now + IP_MONITOR_INTERVAL
                with IP_MONITOR_LOCK:
                    for k in targets:
                        st = IP_MONITOR_STATE[k]
                        st["attempts"] = 0
                        st["next_at"] = now
                        st["state"] = "pending"
            due = []
            with IP_MONITOR_LOCK:
                for k, t in targets.items():
                    st = IP_MONITOR_STATE.get(k)
                    if not st:
                        continue
                    if st.get("next_at") is not None and st["next_at"] <= now and st.get("attempts", 0) < 2 and st.get("state") in ("pending", "retry"):
                        st["next_at"] = None
                        due.append((k, t, st.get("attempts", 0)))
            for k, t, attempt in due:
                ok, ms, err = ip_probe_target(t, attempt)
                with IP_MONITOR_LOCK:
                    st = IP_MONITOR_STATE.get(k)
                    if not st:
                        continue
                    st["checked_at"] = int(time.time())
                    st["ms"] = ms
                    st["attempts"] = attempt + 1
                    if ok:
                        st["ok"] = True
                        st["error"] = None
                        st["state"] = "ok"
                        st["next_at"] = None
                        record_monitor_result(k, "ip", True, ms)
                    elif attempt == 0:
                        st["ok"] = None
                        st["error"] = "brak odpowiedzi - ponowna próba za 30 s"
                        st["state"] = "retry"
                        st["next_at"] = time.time() + IP_MONITOR_RETRY
                    else:
                        st["ok"] = False
                        st["error"] = err or "brak odpowiedzi"
                        st["state"] = "fail"
                        st["next_at"] = None
                        record_monitor_result(k, "ip", False)
        except Exception:
            pass
        time.sleep(2.0)


def problems_snapshot():
    probs = []
    devices = load_devices()
    manual = load_monitors()
    with LAST_ONLINE_LOCK:
        last = dict(LAST_ONLINE)
    ss = current_sample_seconds()
    now = time.time()
    max_age = max(180.0, float(ss) * 3.0)
    for d in devices:
        did = d["id"]
        name = d.get("name") or did
        if not dev_monitor_enabled(d):
            continue
        mon_ip, mon_data = dev_monitor_flags(d)
        if last.get(did) is False:
            probs.append({"id": "ctrl:offline:" + did, "group": "control", "title": "Offline: " + name})
        if mon_ip:
            with IP_MONITOR_LOCK:
                st = IP_MONITOR_STATE.get("dev:" + did)
            if st and st.get("state") == "fail":
                probs.append({"id": "mon:ip:" + did, "group": "monitor", "title": "Niedostępne IP: " + name})
        if mon_data:
            hist = get_history(did)
            last_ts = hist[-1][0] if hist else None
            fresh = bool(last_ts is not None and (now - last_ts) <= max_age)
            if not fresh or last.get(did) is False:
                probs.append({"id": "mon:data:" + did, "group": "monitor", "title": "Brak danych/pomiarów: " + name})
    for m in manual:
        if not _bool_flag(m.get("enabled")):
            continue
        mid = str(m.get("id") or "")
        with IP_MONITOR_LOCK:
            st = IP_MONITOR_STATE.get("mon:" + mid)
        if st and st.get("state") == "fail":
            probs.append({"id": "mon:ip:" + mid, "group": "monitor", "title": "Niedostępne IP: " + (m.get("name") or m.get("ip") or mid)})
    return probs


def control_device(dev, action, value):
    version = float(dev["version"])
    dp = dev["dp"]
    if action == "toggle":
        with get_lock(dev["id"]):
            client = TuyaClient(dev["id"], dev["ip"], dev["key"], version)
            st = client.status()
            dps = st.get("dps") if isinstance(st, dict) else None
            if not isinstance(dps, dict):
                raise TuyaError("brak dps w odpowiedzi urządzenia")
            value = not bool(dps.get(dp))
            res = client.set_dp(dp, value)
    else:
        with get_lock(dev["id"]):
            res = TuyaClient(dev["id"], dev["ip"], dev["key"], version).set_dp(dp, value)
    out = {"id": dev["id"], "action": action, "on": value}
    if isinstance(res, dict):
        dps = res.get("dps")
        if isinstance(dps, dict):
            out["dps"] = dps
            if dp in dps:
                out["on"] = bool(dps.get(dp))
    return out


MODULE_TYPES = ("tuya", "devmon", "ipmon", "clock", "heating", "monstatus", "photo", "camera")
RULE_OPS = ("eq", "ne", "gt", "lt", "ge", "le", "truthy", "falsy")
RULE_ACTIONS = ("on", "off", "toggle")


def _read_json_file(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data
    except Exception:
        return default


def _write_json_file(path, data):
    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _read_modules_doc():
    raw = _read_json_file(MODULES_FILE, None)
    if isinstance(raw, dict):
        mods = raw.get("modules")
        hidden = raw.get("hidden")
        return {"modules": mods if isinstance(mods, list) else [], "hidden": hidden if isinstance(hidden, list) else []}
    if isinstance(raw, list):
        return {"modules": raw, "hidden": []}
    return {"modules": [], "hidden": []}


def _write_modules_doc(doc):
    _write_json_file(MODULES_FILE, doc)


def _sync_modules_doc(doc):
    mods = doc.get("modules") or []
    hidden = set(doc.get("hidden") or [])
    changed = False
    by_id = {}
    for m in mods:
        if isinstance(m, dict) and m.get("id"):
            by_id[m["id"]] = m
    devices = load_devices()
    monitors = load_monitors()
    dev_ids = set(d.get("id") for d in devices)
    mon_ids = set(str(m.get("id") or "") for m in monitors)
    kept = []
    for m in mods:
        if not isinstance(m, dict) or not m.get("id"):
            changed = True
            continue
        typ = m.get("type")
        cfg = m.get("config") if isinstance(m.get("config"), dict) else {}
        if typ in ("tuya", "devmon") and cfg.get("device_id") not in dev_ids:
            changed = True
            continue
        if typ == "ipmon" and str(cfg.get("monitor_id") or "") not in mon_ids:
            changed = True
            continue
        kept.append(m)
    mods = kept
    by_id = {}
    for m in mods:
        by_id[m["id"]] = m

    def add(mid, typ, name, cfg, enabled=True):
        if mid in by_id or mid in hidden:
            return False
        item = {"id": mid, "type": typ, "name": name, "config": cfg, "enabled": bool(enabled)}
        mods.append(item)
        by_id[mid] = item
        return True

    for d in devices:
        if add("tuya:" + d["id"], "tuya", d.get("name") or d["id"], {"device_id": d["id"]}):
            changed = True
    for d in devices:
        if dev_monitor_enabled(d):
            if add("devmon:" + d["id"], "devmon", (d.get("name") or d["id"]) + " - monitoring", {"device_id": d["id"]}):
                changed = True
    for m in monitors:
        mid = str(m.get("id") or "")
        if mid and add("ipmon:" + mid, "ipmon", m.get("name") or m.get("ip") or mid, {"monitor_id": mid}, _bool_flag(m.get("enabled"))):
            changed = True
    if add("clock", "clock", "Zegar", {}):
        changed = True
    if add("heating", "heating", "Ogrzewanie", {}):
        changed = True
    if add("monstatus", "monstatus", "Status monitoringu", {}):
        changed = True
    doc["modules"] = mods
    doc["hidden"] = list(hidden)
    return doc, changed


def load_modules():
    with MODULE_LOCK:
        doc = _read_modules_doc()
        doc, changed = _sync_modules_doc(doc)
        if changed or not os.path.exists(MODULES_FILE):
            _write_modules_doc(doc)
        return doc.get("modules") or []


def _save_modules_list(mods, hidden=None):
    doc = {"modules": mods, "hidden": hidden if hidden is not None else []}
    with MODULE_LOCK:
        _write_modules_doc(doc)


def _public_module(m, devices=None, monitors=None):
    out = {
        "id": m.get("id"), "type": m.get("type"), "name": m.get("name") or m.get("id"),
        "enabled": bool(m.get("enabled", True)),
        "config": dict(m.get("config") or {}),
    }
    typ = out["type"]
    cfg = out["config"]
    if devices is None:
        devices = load_devices()
    if monitors is None:
        monitors = load_monitors()
    if typ in ("tuya", "devmon"):
        did = cfg.get("device_id")
        for d in devices:
            if d.get("id") == did:
                out["device"] = d
                break
    elif typ == "ipmon":
        mid = str(cfg.get("monitor_id") or "")
        for mo in monitors:
            if str(mo.get("id") or "") == mid:
                out["monitor"] = mo
                break
    return out


def _module_state_for(m, st_by_dev, ss, now):
    typ = m.get("type")
    cfg = m.get("config") if isinstance(m.get("config"), dict) else {}
    if typ == "tuya":
        did = cfg.get("device_id")
        st = st_by_dev.get(did)
        if not st:
            return {"online": False, "on": None, "power_w": None, "voltage_v": None, "current_a": None, "energy_kwh": None, "problem": True, "error": "brak urządzenia"}
        en = st.get("energy") if isinstance(st.get("energy"), dict) else {}
        return {
            "online": bool(st.get("online")), "on": st.get("on"),
            "power_w": en.get("power_w"), "voltage_v": en.get("voltage_v"),
            "current_a": en.get("current_a"), "energy_kwh": en.get("energy_kwh"),
            "ip_notice": bool(st.get("ip_notice")), "error": st.get("error"),
            "problem": not bool(st.get("online")),
        }
    if typ == "devmon":
        did = cfg.get("device_id")
        dev = None
        for d in load_devices():
            if d.get("id") == did:
                dev = d
                break
        if not dev:
            return {"ip_ok": None, "ip_state": "disabled", "ip_ms": None, "sample_ok": None, "problem": True}
        enabled = dev_monitor_enabled(dev)
        mon_ip, mon_data = dev_monitor_flags(dev)
        if enabled and mon_ip:
            ipst = ip_state_for("dev:" + did)
        else:
            ipst = {"ip_ok": None, "ip_ms": None, "ip_error": None, "ip_state": "disabled", "ip_checked_at": None}
        sample_ok = None
        sample_state = "disabled"
        if enabled and mon_data:
            hist = get_history(did)
            last_ts = hist[-1][0] if hist else None
            max_age = max(180.0, float(ss) * 3.0)
            sample_ok = bool(last_ts is not None and (now - last_ts) <= max_age)
            sample_state = "ok" if sample_ok else "fail"
        st = st_by_dev.get(did) or {}
        ip_bad = bool(enabled and mon_ip and ipst.get("ip_state") == "fail")
        data_bad = bool(enabled and mon_data and not sample_ok)
        return {
            "enabled": enabled,
            "ip_ok": ipst.get("ip_ok"), "ip_state": ipst.get("ip_state"),
            "ip_ms": ipst.get("ip_ms"), "ip_error": ipst.get("ip_error"),
            "ip_checked_at": ipst.get("ip_checked_at"),
            "sample_ok": sample_ok, "sample_state": sample_state,
            "online": st.get("online"), "power_w": (st.get("energy") or {}).get("power_w") if isinstance(st.get("energy"), dict) else None,
            "problem": ip_bad or data_bad,
        }
    if typ == "ipmon":
        mid = str(cfg.get("monitor_id") or "")
        mon = None
        for mo in load_monitors():
            if str(mo.get("id") or "") == mid:
                mon = mo
                break
        if not mon:
            return {"ip_ok": None, "ip_state": "disabled", "problem": True}
        res = monitor_manual_one(mon)
        enabled = bool(res.get("enabled", True))
        bad = bool(enabled and (res.get("ip_state") == "fail" or res.get("ip_ok") is False))
        return {
            "enabled": enabled, "ip_ok": res.get("ip_ok"), "ip_state": res.get("ip_state"),
            "ip_ms": res.get("ip_ms"), "ip_error": res.get("ip_error"),
            "ip_checked_at": res.get("ip_checked_at"), "method": res.get("method"),
            "ip": res.get("ip"), "problem": bad,
        }
    if typ == "clock":
        lt = time.localtime(now)
        days = ["Poniedziałek", "Wtorek", "Środa", "Czwartek", "Piątek", "Sobota", "Niedziela"]
        return {
            "now": int(now), "time": time.strftime("%H:%M", lt), "time_s": time.strftime("%H:%M:%S", lt),
            "date": time.strftime("%d.%m.%Y", lt), "weekday": lt.tm_wday,
            "weekday_name": days[lt.tm_wday], "hour": lt.tm_hour, "minute": lt.tm_min,
            "problem": False,
        }
    if typ == "heating":
        h = heating_snapshot()
        return {
            "online": h.get("online"), "temp_c": h.get("temp_c"), "heating": h.get("heating"),
            "heat_on_c": h.get("heat_on_c"), "heat_off_c": h.get("heat_off_c"),
            "temp_shift_c": h.get("temp_shift_c"), "booster": h.get("booster"),
            "manual_stop": h.get("manual_stop"), "problem": not bool(h.get("online")),
        }
    if typ == "monstatus":
        probs = []
        try:
            probs = [p for p in problems_snapshot() if p.get("group") == "monitor"]
        except Exception:
            probs = []
        bad = len(probs) > 0
        return {
            "ok": not bad, "problems": len(probs),
            "label": ("Uwaga problem" if bad else "Bez zakłóceń"),
            "titles": [p.get("title") for p in probs],
            "problem": bad,
        }
    if typ == "photo":
        p = _photo_path(cfg.get("photo"))
        ok = bool(p and os.path.exists(p))
        return {"ok": ok, "problem": not ok, "photo": cfg.get("photo") or ""}
    if typ == "camera":
        url = str(cfg.get("url") or "").strip()
        ok = bool(url and re.match(r"^https?://", url, re.I))
        return {"ok": ok, "problem": not ok, "url": url}
    return {"problem": False}


def module_states(modules=None):
    if modules is None:
        modules = load_modules()
    now = time.time()
    ss = current_sample_seconds()
    need_dev = any(m.get("type") in ("tuya", "devmon") for m in modules)
    st_by_dev = {}
    if need_dev:
        try:
            devices = load_devices()
            for st in status_all(devices):
                st_by_dev[st.get("id")] = st
        except Exception:
            st_by_dev = {}
    out = {}
    for m in modules:
        mid = m.get("id")
        if not mid:
            continue
        out[mid] = {
            "enabled": bool(m.get("enabled", True)),
            "state": _module_state_for(m, st_by_dev, ss, now),
        }
    return out


def modules_with_state(include_state=True):
    modules = load_modules()
    devices = load_devices()
    monitors = load_monitors()
    states = module_states(modules) if include_state else {}
    out = []
    for m in modules:
        item = _public_module(m, devices, monitors)
        if include_state:
            info = states.get(m.get("id")) or {}
            item["state"] = info.get("state") or {}
        out.append(item)
    return out


def _rule_value(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("true", "on", "tak", "yes"):
            return True
        if s in ("false", "off", "nie", "no"):
            return False
        try:
            return float(s)
        except Exception:
            return v.strip()
    return v


def _rule_compare(actual, op, expected):
    if op == "truthy":
        return bool(actual)
    if op == "falsy":
        return not bool(actual)
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    if op in ("gt", "lt", "ge", "le"):
        try:
            a = float(actual)
            b = float(expected)
        except Exception:
            return False
        if op == "gt":
            return a > b
        if op == "lt":
            return a < b
        if op == "ge":
            return a >= b
        return a <= b
    return False


def normalize_action(raw):
    if not isinstance(raw, dict):
        raise ValueError("akcja musi być obiektem JSON")
    name = str(raw.get("name") or "").strip()
    if not name:
        raise ValueError("podaj nazwę akcji")
    if len(name) > 80:
        name = name[:80]
    trig = raw.get("trigger") if isinstance(raw.get("trigger"), dict) else {}
    ttype = str(trig.get("type") or raw.get("trigger_type") or "state").strip().lower()
    if ttype not in ("state", "time"):
        raise ValueError("typ wyzwalacza musi być state lub time")
    trigger = {"type": ttype}
    if ttype == "state":
        mid = str(trig.get("module_id") or raw.get("source_module_id") or "").strip()
        if not mid:
            raise ValueError("wybierz moduł źródłowy")
        field = str(trig.get("field") or raw.get("field") or "on").strip()
        op = str(trig.get("op") or raw.get("op") or "eq").strip().lower()
        if op not in RULE_OPS:
            raise ValueError("nieznany operator warunku")
        val = _rule_value(trig.get("value") if "value" in trig else raw.get("value"))
        trigger.update({"module_id": mid, "field": field, "op": op, "value": val})
    else:
        at = str(trig.get("at") or raw.get("at") or "").strip()
        if not re.match(r"^([01][0-9]|2[0-3]):[0-5][0-9]$", at):
            raise ValueError("podaj godzinę w formacie HH:MM")
        days_raw = trig.get("days") if "days" in trig else raw.get("days")
        days = []
        if isinstance(days_raw, list) and days_raw:
            for d in days_raw:
                try:
                    di = int(d)
                except Exception:
                    continue
                if 0 <= di <= 6:
                    days.append(di)
            days = sorted(set(days))
        if not days:
            days = [0, 1, 2, 3, 4, 5, 6]
        trigger.update({"at": at, "days": days})
    actions_raw = raw.get("actions")
    if not isinstance(actions_raw, list):
        actions_raw = []
    if not actions_raw and raw.get("target_module_id"):
        actions_raw = [{"module_id": raw.get("target_module_id"), "action": raw.get("action")}]
    actions = []
    for a in actions_raw:
        if not isinstance(a, dict):
            continue
        mid = str(a.get("module_id") or "").strip()
        act = str(a.get("action") or "toggle").strip().lower()
        if not mid or act not in RULE_ACTIONS:
            raise ValueError("akcja musi mieć module_id oraz action on/off/toggle")
        actions.append({"module_id": mid, "action": act})
    if not actions:
        raise ValueError("dodaj co najmniej jedną akcję")
    mods = load_modules()
    by_id = {m.get("id"): m for m in mods}
    src = by_id.get(trigger.get("module_id")) if ttype == "state" else None
    if ttype == "state" and not src:
        raise ValueError("nie ma modułu źródłowego")
    for a in actions:
        tm = by_id.get(a["module_id"])
        if not tm:
            raise ValueError("nie ma modułu docelowego")
        if tm.get("type") != "tuya":
            raise ValueError("akcja może sterować tylko modułem Tuya")
    aid = str(raw.get("id") or "").strip() or ("act-" + uuid.uuid4().hex[:10])
    if len(aid) > 64 or not re.match(r"^[0-9A-Za-z_.\-]+$", aid):
        raise ValueError("nieprawidłowy identyfikator akcji")
    delay_raw = raw.get("delay_seconds", 0)
    try:
        delay_seconds = int(round(float(delay_raw)))
    except Exception:
        raise ValueError("opóźnienie delay_seconds musi być liczba sekund")
    if delay_seconds < 0 or delay_seconds > 86400:
        raise ValueError("opóźnienie musi być w zakresie 0..86400 s")
    return {
        "id": aid, "name": name, "enabled": _bool_flag(raw.get("enabled"), True),
        "trigger": trigger, "actions": actions, "delay_seconds": delay_seconds,
    }


def load_actions():
    data = _read_json_file(ACTIONS_FILE, [])
    return data if isinstance(data, list) else []


def save_actions(actions):
    _write_json_file(ACTIONS_FILE, actions)


def _run_rule_actions(rule, modules, now):
    by_id = {m.get("id"): m for m in modules}
    results = []
    for a in rule.get("actions") or []:
        tm = by_id.get(a.get("module_id"))
        if not tm or tm.get("type") != "tuya" or not tm.get("enabled", True):
            results.append({"ok": False, "error": "brak aktywnego modułu docelowego"})
            continue
        did = (tm.get("config") or {}).get("device_id")
        dev = None
        for d in load_devices():
            if d.get("id") == did:
                dev = d
                break
        if not dev:
            results.append({"ok": False, "error": "brak urządzenia"})
            continue
        try:
            action = a.get("action") or "toggle"
            value = action == "on"
            out = control_device(dev, action, value)
            try:
                st2 = query_device(dev, use_cache=False)
                if st2.get("online"):
                    record_sample(dev["id"], st2)
            except Exception:
                pass
            results.append({"ok": True, "result": out, "ts": int(now)})
        except Exception as e:
            results.append({"ok": False, "error": str(e), "ts": int(now)})
    return results


def _schedule_or_run(rule, modules, now):
    try:
        delay = float(rule.get("delay_seconds") or 0)
    except Exception:
        delay = 0.0
    if delay > 0:
        with ACTION_LOCK:
            ACTION_PENDING[rule.get("id")] = {
                "due": now + delay,
                "actions": list(rule.get("actions") or []),
                "name": rule.get("name") or "",
            }
    else:
        _run_rule_actions(rule, modules, now)


def actions_loop():
    while True:
        try:
            rules = load_actions()
            active = [r for r in rules if r.get("enabled", True)]
            active_by_id = {}
            for r in active:
                if r.get("id"):
                    active_by_id[r["id"]] = r
            modules = load_modules()
            need_state = any((r.get("trigger") or {}).get("type") == "state" for r in active)
            states = module_states(modules) if need_state else {}
            now = time.time()
            due = []
            with ACTION_LOCK:
                for pid in list(ACTION_PENDING.keys()):
                    if pid not in active_by_id:
                        del ACTION_PENDING[pid]
                for pid, p in list(ACTION_PENDING.items()):
                    if p.get("due", 0) <= now:
                        due.append((pid, p))
                        del ACTION_PENDING[pid]
            for pid, p in due:
                _run_rule_actions({"actions": p.get("actions") or []}, modules, now)
            for r in active:
                aid = r.get("id")
                trig = r.get("trigger") or {}
                if trig.get("type") == "time":
                    lt = time.localtime(now)
                    if trig.get("days") and lt.tm_wday not in trig.get("days"):
                        continue
                    if time.strftime("%H:%M", lt) != trig.get("at"):
                        continue
                    key = time.strftime("%Y-%m-%d %H:%M", lt)
                    with ACTION_LOCK:
                        if ACTION_TIME.get(aid) == key:
                            continue
                        ACTION_TIME[aid] = key
                    _schedule_or_run(r, modules, now)
                else:
                    src_id = trig.get("module_id")
                    info = states.get(src_id)
                    if not info or not info.get("enabled", True):
                        with ACTION_LOCK:
                            ACTION_STATE[aid] = False
                        continue
                    st = info.get("state") or {}
                    field = trig.get("field")
                    if field not in st:
                        with ACTION_LOCK:
                            ACTION_STATE[aid] = False
                        continue
                    cond = _rule_compare(st.get(field), trig.get("op") or "eq", trig.get("value"))
                    with ACTION_LOCK:
                        prev = ACTION_STATE.get(aid, False)
                        ACTION_STATE[aid] = bool(cond)
                    if cond and not prev:
                        _schedule_or_run(r, modules, now)
        except Exception:
            pass
        time.sleep(5.0)


def load_screens():
    changed = False
    if not os.path.exists(SCREENS_FILE):
        screens = []
        changed = True
    else:
        data = _read_json_file(SCREENS_FILE, [])
        if isinstance(data, list):
            screens = data
        else:
            screens = []
            changed = True
    control = None
    for s in screens:
        if isinstance(s, dict) and s.get("id") == "screen-control":
            control = s
            break
    if control is None:
        old = None
        for s in screens:
            if not isinstance(s, dict):
                continue
            if s.get("id") == "screen-default" or old is None:
                old = s
        if old is not None:
            old["id"] = "screen-control"
            old["name"] = "Kontrola"
            if not isinstance(old.get("modules"), list):
                old["modules"] = []
            control = old
        else:
            control = {"id": "screen-control", "name": "Kontrola", "modules": []}
            screens.insert(0, control)
        changed = True
    if changed:
        save_screens(screens)
    used = set()
    for s in screens:
        if isinstance(s, dict) and s.get("id") == "screen-control":
            if s.get("slug") != "kontrola":
                s["slug"] = "kontrola"
                changed = True
            used.add("kontrola")
    for s in screens:
        if not isinstance(s, dict) or s.get("id") == "screen-control":
            continue
        base = slugify_screen_name(s.get("name") or s.get("id") or "ekran")
        slug = base
        n = 2
        while slug in used:
            slug = base + "-" + str(n)
            n += 1
        if s.get("slug") != slug:
            s["slug"] = slug
            changed = True
        used.add(slug)
    if changed:
        save_screens(screens)
    return screens


def slugify_screen_name(name):
    table = {
        "ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n", "ó": "o", "ś": "s", "ź": "z", "ż": "z",
        "Ą": "a", "Ć": "c", "Ę": "e", "Ł": "l", "Ń": "n", "Ó": "o", "Ś": "s", "Ź": "z", "Ż": "z",
    }
    s = "".join(table.get(ch, ch) for ch in str(name or ""))
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    if len(s) > 50:
        s = s[:50].strip("-")
    return s or "ekran"


def save_screens(screens):
    _write_json_file(SCREENS_FILE, screens)


def normalize_screen(raw):
    if not isinstance(raw, dict):
        raise ValueError("ekran musi być obiektem JSON")
    name = str(raw.get("name") or "").strip()
    if not name:
        raise ValueError("podaj nazwę ekranu")
    if len(name) > 60:
        name = name[:60]
    mods = raw.get("modules")
    if not isinstance(mods, list):
        mods = []
    known = set(m.get("id") for m in load_modules())
    out_ids = []
    for mid in mods:
        s = str(mid or "").strip()
        if s and s in known and s not in out_ids:
            out_ids.append(s)
    sid = str(raw.get("id") or "").strip() or ("scr-" + uuid.uuid4().hex[:10])
    if len(sid) > 64 or not re.match(r"^[0-9A-Za-z_.\-]+$", sid):
        raise ValueError("nieprawidłowy identyfikator ekranu")
    slug = "kontrola" if sid == "screen-control" else slugify_screen_name(name)
    return {"id": sid, "name": name, "slug": slug, "modules": out_ids}


def save_module_from_post(data):
    typ = str(data.get("type") or "").strip().lower()
    if typ not in MODULE_TYPES:
        raise ValueError("typ modułu musi być tuya, devmon, ipmon, clock, heating, monstatus, photo lub camera")
    cfg = data.get("config") if isinstance(data.get("config"), dict) else {}
    if not cfg:
        for k in ("device_id", "monitor_id", "name", "ip", "key", "local_key", "id", "gwId", "version", "dp",
                  "method", "port", "enabled", "monitor_ip", "monitor_data", "monitor_enabled"):
            if k in data:
                cfg[k] = data.get(k)
    name = str(data.get("name") or "").strip()
    enabled = _bool_flag(data.get("enabled"), True)
    updated = False
    if typ == "tuya":
        raw_dev = dict(cfg)
        if raw_dev.get("device_id") and not raw_dev.get("id"):
            raw_dev["id"] = raw_dev.get("device_id")
        if name and not raw_dev.get("name"):
            raw_dev["name"] = name
        dev = normalize_device(raw_dev)
        with DATA_LOCK:
            devices = load_devices()
            for i, d in enumerate(devices):
                if d.get("id") == dev["id"]:
                    devices[i] = dev
                    updated = True
                    break
            if not updated:
                devices.append(dev)
            save_devices(devices)
        mid = "tuya:" + dev["id"]
        mod_name = name or dev.get("name") or dev["id"]
        mod_cfg = {"device_id": dev["id"]}
    elif typ == "devmon":
        did = str(cfg.get("device_id") or "").strip()
        if not did:
            raise ValueError("wybierz urządzenie Tuya do monitorowania")
        with DATA_LOCK:
            devices = load_devices()
            dev = None
            for d in devices:
                if d.get("id") == did:
                    dev = d
                    break
            if not dev:
                raise ValueError("nie ma takiego urządzenia Tuya")
            if "monitor_ip" in cfg:
                dev["monitor_ip"] = _bool_flag(cfg.get("monitor_ip"))
            if "monitor_data" in cfg:
                dev["monitor_data"] = _bool_flag(cfg.get("monitor_data"))
            if "monitor_enabled" in cfg:
                dev["monitor_enabled"] = _bool_flag(cfg.get("monitor_enabled"))
            save_devices(devices)
        mod_name = name or ((dev.get("name") or did) + " - monitoring")
        req_id = str(data.get("id") or "").strip()
        base_mid = "devmon:" + did
        existing = _read_modules_doc()
        existing_ids = set()
        for em in existing.get("modules") or []:
            if isinstance(em, dict) and em.get("id"):
                existing_ids.add(em["id"])
        for hm in existing.get("hidden") or []:
            existing_ids.add(hm)
        if req_id.startswith("devmon:") and req_id in existing_ids:
            mid = req_id
        elif base_mid in existing_ids:
            mid = base_mid + ":" + uuid.uuid4().hex[:8]
        else:
            mid = base_mid
        mod_cfg = {"device_id": did}
    elif typ == "ipmon":
        raw_mon = dict(cfg)
        if raw_mon.get("monitor_id") and not raw_mon.get("id"):
            raw_mon["id"] = raw_mon.get("monitor_id")
        if name and not raw_mon.get("name"):
            raw_mon["name"] = name
        mon = normalize_monitor(raw_mon)
        with DATA_LOCK:
            monitors = load_monitors()
            for i, m in enumerate(monitors):
                if str(m.get("id") or "") == str(mon.get("id") or ""):
                    monitors[i] = mon
                    updated = True
                    break
            if not updated:
                monitors.append(mon)
            save_monitors(monitors)
        mid = "ipmon:" + str(mon["id"])
        mod_name = name or mon.get("name") or mon.get("ip") or mid
        mod_cfg = {"monitor_id": str(mon["id"])}
    elif typ == "photo":
        req_id = str(data.get("id") or "").strip()
        if req_id.startswith("photo:") and re.match(r"^photo:[0-9A-Za-z_\-]+$", req_id):
            mid = req_id
        else:
            mid = "photo:" + uuid.uuid4().hex[:10]
        photo = str(cfg.get("photo") or "").strip()
        if photo and not _photo_path(photo):
            raise ValueError("nieprawidłowa nazwa pliku zdjęcia")
        fit = str(cfg.get("fit") or "cover").strip().lower()
        if fit not in ("cover", "contain"):
            fit = "cover"
        mod_name = name or "Zdjęcie"
        mod_cfg = {"photo": photo, "fit": fit}
    elif typ == "camera":
        req_id = str(data.get("id") or "").strip()
        if req_id.startswith("camera:") and re.match(r"^camera:[0-9A-Za-z_\-]+$", req_id):
            mid = req_id
        else:
            mid = "camera:" + uuid.uuid4().hex[:10]
        url = str(cfg.get("url") or "").strip()
        if len(url) > 2000:
            raise ValueError("adres kamery jest za długi")
        if url and not re.match(r"^https?://", url, re.I):
            raise ValueError("adres kamery musi zaczynać się od http:// lub https://")
        try:
            refresh = int(float(cfg.get("refresh") or 0))
        except Exception:
            refresh = 0
        if refresh < 0:
            refresh = 0
        if refresh > 3600:
            refresh = 3600
        fit = str(cfg.get("fit") or "cover").strip().lower()
        if fit not in ("cover", "contain"):
            fit = "cover"
        mod_name = name or "Kamera"
        mod_cfg = {"url": url, "refresh": refresh, "fit": fit}
    else:
        mid = typ
        defaults = {"clock": "Zegar", "heating": "Ogrzewanie", "monstatus": "Status monitoringu"}
        mod_name = name or defaults.get(typ, typ)
        mod_cfg = {}
    with MODULE_LOCK:
        doc = _read_modules_doc()
        doc, _ = _sync_modules_doc(doc)
        hidden = [h for h in (doc.get("hidden") or []) if h != mid]
        existing = None
        new_mods = []
        for m in doc.get("modules") or []:
            if m.get("id") == mid:
                existing = m
            else:
                new_mods.append(m)
        if existing is not None:
            updated = True
            if "enabled" not in data:
                enabled = bool(existing.get("enabled", True))
        item = {"id": mid, "type": typ, "name": mod_name, "config": mod_cfg, "enabled": enabled}
        new_mods.append(item)
        doc["modules"] = new_mods
        doc["hidden"] = hidden
        _write_modules_doc(doc)
        m_copy = dict(item)
    devices = load_devices()
    monitors = load_monitors()
    pub = _public_module(m_copy, devices, monitors)
    pub["updated"] = updated
    return pub


def delete_module(mid):
    load_modules()
    with MODULE_LOCK:
        doc = _read_modules_doc()
        mods = doc.get("modules") or []
        found = False
        new_mods = []
        for m in mods:
            if m.get("id") == mid:
                found = True
            else:
                new_mods.append(m)
        if not found:
            return False
        hidden = list(doc.get("hidden") or [])
        if mid not in hidden:
            hidden.append(mid)
        doc["modules"] = new_mods
        doc["hidden"] = hidden
        _write_modules_doc(doc)
        return True


def discover_with_config(seconds, sweep):
    found = tuya_proto.discover(seconds=seconds, sweep=sweep)
    known = {}
    known_by_ip = {}
    for d in load_devices():
        known[d["id"]] = d
        if d.get("ip"):
            known_by_ip[d["ip"]] = d
    for rec in found:
        gw = rec.get("gw_id")
        ex = known.get(gw) if gw else None
        if ex is None and not gw:
            ex = known_by_ip.get(rec.get("ip") or "")
        if ex is not None:
            rec["configured"] = True
            rec["existing_id"] = ex.get("id")
            rec["existing_name"] = ex.get("name") or ""
            rec["existing_ip"] = ex.get("ip") or ""
            rec["ip_changed"] = bool(gw and ex.get("ip") and rec.get("ip") and ex.get("ip") != rec.get("ip"))
        else:
            rec["configured"] = False
    found.sort(key=lambda r: (r.get("gw_id") is None, r["ip"]))
    return found


class Handler(BaseHTTPRequestHandler):
    server_version = "TUYA-RPI/1.0"

    def log_message(self, fmt, *args):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _html(self, path):
        try:
            with open(path, "rb") as f:
                body = f.read()
        except Exception:
            self._json(404, {"ok": False, "error": "brak pliku %s" % os.path.basename(path)})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except Exception:
            length = 0
        if length < 0 or length > MAX_BODY:
            raise ValueError("zbyt duze zadanie")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ValueError("niepoprawny JSON w ciele zadania")
        if not isinstance(data, dict):
            raise ValueError("oczekuje obiektu JSON")
        return data

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        query = {}
        if "?" in self.path:
            for part in self.path.split("?", 1)[1].split("&"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    query[unquote(k)] = unquote(v)
        if path in ("/", "/index.html"):
            self._html(os.path.join(WEB_DIR, "index.html"))
            return
        if path == "/api/health":
            self._json(200, {"ok": True, "version": VERSION, "devices": len(load_devices()), "data_file": DEVICES_FILE})
            return
        if path == "/api/devices":
            self._json(200, {"ok": True, "devices": load_devices()})
            return
        if path == "/api/settings":
            self._json(200, {"ok": True, "settings": load_settings()})
            return
        if path == "/api/background":
            settings = load_settings()
            mime = settings.get("background") or ""
            if mime not in BG_MIMES or not os.path.exists(BACKGROUND_FILE):
                self._json(404, {"ok": False, "error": "brak tła"})
                return
            try:
                with open(BACKGROUND_FILE, "rb") as f:
                    body = f.read()
            except Exception:
                self._json(404, {"ok": False, "error": "brak tła"})
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/api/photos/"):
            name = unquote(path[len("/api/photos/"):])
            full = _photo_path(name)
            if not full or not os.path.exists(full):
                self._json(404, {"ok": False, "error": "brak zdjęcia"})
                return
            mime = PHOTO_EXT_MIMES.get(os.path.splitext(name)[1].lower(), "application/octet-stream")
            try:
                with open(full, "rb") as f:
                    body = f.read()
            except Exception:
                self._json(404, {"ok": False, "error": "brak zdjęcia"})
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self._cors()
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/status":
            devices = load_devices()
            self._json(200, {"ok": True, "devices": status_all(devices)})
            return
        if path == "/api/heating":
            snap = heating_snapshot()
            snap["ok"] = True
            self._json(200, snap)
            return
        if path == "/api/monitor":
            devices = load_devices()
            res, manual = monitor_all(devices)
            self._json(200, {"ok": True, "now": int(time.time()), "sample_seconds": current_sample_seconds(), "devices": res, "manual": manual})
            return
        if path == "/api/monitors":
            self._json(200, {"ok": True, "monitors": load_monitors()})
            return
        if path == "/api/problems":
            self._json(200, {"ok": True, "problems": problems_snapshot()})
            return
        if path == "/api/modules":
            include_state = query.get("state", "1") != "0"
            self._json(200, {"ok": True, "modules": modules_with_state(include_state)})
            return
        if path == "/api/actions":
            self._json(200, {"ok": True, "actions": load_actions()})
            return
        if path == "/api/screens":
            self._json(200, {"ok": True, "screens": load_screens()})
            return
        if path == "/api/discover":
            try:
                seconds = float(query.get("seconds", "5"))
            except Exception:
                seconds = 5.0
            if seconds < 1:
                seconds = 1.0
            if seconds > 30:
                seconds = 30.0
            sweep = query.get("sweep", "1") != "0"
            try:
                found = discover_with_config(seconds, sweep)
            except Exception as e:
                self._json(500, {"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
                return
            self._json(200, {"ok": True, "devices": found})
            return
        if path.startswith("/api/devices/"):
            rest = unquote(path[len("/api/devices/"):].strip("/"))
            parts = rest.split("/")
            if len(parts) == 2 and parts[1] == "history":
                dev_id = parts[0]
                with DATA_LOCK:
                    known = any(d["id"] == dev_id for d in load_devices())
                if not known:
                    self._json(404, {"ok": False, "error": "nie ma takiego urządzenia"})
                    return
                self._json(200, history_payload(dev_id, query.get("hours", "24")))
                return
            dev_id = rest
            with DATA_LOCK:
                for d in load_devices():
                    if d["id"] == dev_id:
                        self._json(200, {"ok": True, "device": d})
                        return
            self._json(404, {"ok": False, "error": "nie ma takiego urządzenia"})
            return
        if not path.startswith("/api/"):
            self._html(os.path.join(WEB_DIR, "index.html"))
            return
        self._json(404, {"ok": False, "error": "nieznany endpoint"})

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        try:
            data = self._read_json()
        except ValueError as e:
            self._json(400, {"ok": False, "error": str(e)})
            return
        if path == "/api/modules":
            try:
                mod = save_module_from_post(data)
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            except Exception as e:
                self._json(500, {"ok": False, "error": "%s: %s" % (type(e).__name__, e)})
                return
            self._json(200, {"ok": True, "module": mod, "updated": bool(mod.get("updated"))})
            return
        if path.startswith("/api/modules/"):
            rest = path[len("/api/modules/"):].split("/")
            if len(rest) == 2 and rest[1] == "enabled":
                mid = unquote(rest[0])
                enabled = _bool_flag(data.get("enabled"))
                load_modules()
                found_mod = False
                target_typ = None
                target_cfg = {}
                with MODULE_LOCK:
                    doc = _read_modules_doc()
                    for m in doc.get("modules") or []:
                        if m.get("id") == mid:
                            m["enabled"] = enabled
                            found_mod = True
                            target_typ = m.get("type")
                            target_cfg = dict(m.get("config") or {})
                            break
                    if found_mod:
                        _write_modules_doc(doc)
                if not found_mod:
                    self._json(404, {"ok": False, "error": "nie ma takiego modułu"})
                    return
                if target_typ == "ipmon":
                    with DATA_LOCK:
                        mons = load_monitors()
                        for mo in mons:
                            if str(mo.get("id") or "") == str(target_cfg.get("monitor_id") or ""):
                                mo["enabled"] = enabled
                                save_monitors(mons)
                                break
                elif target_typ == "devmon":
                    with DATA_LOCK:
                        devs = load_devices()
                        for d in devs:
                            if d.get("id") == target_cfg.get("device_id"):
                                d["monitor_enabled"] = enabled
                                save_devices(devs)
                                break
                self._json(200, {"ok": True, "enabled": enabled})
                return
        if path == "/api/actions":
            try:
                act = normalize_action(data)
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            updated = False
            with MODULE_LOCK:
                actions = load_actions()
                for i, a in enumerate(actions):
                    if a.get("id") == act["id"]:
                        actions[i] = act
                        updated = True
                        break
                if not updated:
                    actions.append(act)
                save_actions(actions)
            self._json(200, {"ok": True, "action": act, "updated": updated})
            return
        if path == "/api/screens":
            try:
                scr = normalize_screen(data)
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            load_screens()
            updated = False
            with MODULE_LOCK:
                screens = load_screens()
                used = set()
                for s in screens:
                    if s.get("id") != scr["id"] and s.get("slug"):
                        used.add(s.get("slug"))
                base = scr.get("slug") or "ekran"
                slug = base
                n = 2
                while slug in used:
                    slug = base + "-" + str(n)
                    n += 1
                scr["slug"] = slug
                for i, s in enumerate(screens):
                    if s.get("id") == scr["id"]:
                        screens[i] = scr
                        updated = True
                        break
                if not updated:
                    screens.append(scr)
                save_screens(screens)
            self._json(200, {"ok": True, "screen": scr, "updated": updated})
            return
        if path == "/api/settings":
            with HISTORY_LOCK:
                cur = load_settings()
                if "sample_seconds" in data:
                    try:
                        v = int(round(float(data.get("sample_seconds"))))
                    except Exception:
                        self._json(400, {"ok": False, "error": "podaj sample_seconds (liczba sekund)"})
                        return
                    if v < 5 or v > 3600:
                        self._json(400, {"ok": False, "error": "sample_seconds musi być w zakresie 5..3600"})
                        return
                    cur["sample_seconds"] = v
                if "theme" in data:
                    if data.get("theme") not in ("dark", "light", "cream"):
                        self._json(400, {"ok": False, "error": "theme musi być dark, light lub cream"})
                        return
                    cur["theme"] = data.get("theme")
                if "accent" in data:
                    accent = data.get("accent")
                    if not isinstance(accent, str) or not re.match(r"^#[0-9a-fA-F]{6}$", accent):
                        self._json(400, {"ok": False, "error": "accent musi być kolorem #rrggbb"})
                        return
                    cur["accent"] = accent.lower()
                if "panel_alpha" in data:
                    try:
                        pa = int(round(float(data.get("panel_alpha"))))
                    except Exception:
                        self._json(400, {"ok": False, "error": "podaj panel_alpha (0..100)"})
                        return
                    if pa < 0 or pa > 100:
                        self._json(400, {"ok": False, "error": "panel_alpha musi być w zakresie 0..100"})
                        return
                    cur["panel_alpha"] = pa
                if "clock_type" in data:
                    if data.get("clock_type") not in ("digital", "analog"):
                        self._json(400, {"ok": False, "error": "clock_type musi być digital lub analog"})
                        return
                    cur["clock_type"] = data.get("clock_type")
                if "title" in data:
                    title = data.get("title")
                    if not isinstance(title, str) or not (1 <= len(title.strip()) <= 25):
                        self._json(400, {"ok": False, "error": "title musi mieć 1..25 znaków"})
                        return
                    cur["title"] = title.strip()
                save_settings(cur)
            self._json(200, {"ok": True, "settings": cur})
            return
        if path == "/api/background":
            raw = data.get("data")
            if not isinstance(raw, str):
                self._json(400, {"ok": False, "error": "brak pola data (data URL obrazka)"})
                return
            m = re.match(r"^data:(image/(?:png|jpeg|webp|gif));base64,(.+)$", raw.strip(), re.S)
            if not m:
                self._json(400, {"ok": False, "error": "obrazek musi być PNG, JPEG, WebP lub GIF (data URL base64)"})
                return
            mime = m.group(1)
            try:
                blob = base64.b64decode(m.group(2))
            except Exception:
                self._json(400, {"ok": False, "error": "niepoprawne base64"})
                return
            if len(blob) < 1 or len(blob) > 3 * 1024 * 1024:
                self._json(400, {"ok": False, "error": "obrazek musi mieć od 1 B do 3 MB"})
                return
            if not os.path.isdir(DATA_DIR):
                os.makedirs(DATA_DIR)
            tmp = BACKGROUND_FILE + ".tmp"
            with open(tmp, "wb") as f:
                f.write(blob)
            os.replace(tmp, BACKGROUND_FILE)
            with HISTORY_LOCK:
                cur = load_settings()
                cur["background"] = mime
                save_settings(cur)
            self._json(200, {"ok": True, "settings": cur})
            return
        if path == "/api/photos":
            raw = data.get("data")
            if not isinstance(raw, str):
                self._json(400, {"ok": False, "error": "brak pola data (data URL zdjęcia)"})
                return
            m = re.match(r"^data:(image/(?:png|jpeg|webp|gif));base64,(.+)$", raw.strip(), re.S)
            if not m:
                self._json(400, {"ok": False, "error": "zdjęcie musi być PNG, JPEG, WebP lub GIF (data URL base64)"})
                return
            mime = m.group(1)
            try:
                blob = base64.b64decode(m.group(2))
            except Exception:
                self._json(400, {"ok": False, "error": "niepoprawne base64"})
                return
            if len(blob) < 1 or len(blob) > 3 * 1024 * 1024:
                self._json(400, {"ok": False, "error": "zdjęcie musi mieć od 1 B do 3 MB"})
                return
            if not os.path.isdir(PHOTOS_DIR):
                os.makedirs(PHOTOS_DIR)
            fname = "ph-" + uuid.uuid4().hex[:12] + PHOTO_MIMES[mime]
            tmp = os.path.join(PHOTOS_DIR, fname + ".tmp")
            with open(tmp, "wb") as f:
                f.write(blob)
            os.replace(tmp, os.path.join(PHOTOS_DIR, fname))
            self._json(200, {"ok": True, "photo": fname, "mime": mime})
            return
        if path == "/api/devices":
            try:
                dev = normalize_device(data)
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            with DATA_LOCK:
                devices = load_devices()
                replaced = False
                for i, d in enumerate(devices):
                    if d["id"] == dev["id"]:
                        devices[i] = dev
                        replaced = True
                        break
                if not replaced:
                    devices.append(dev)
                save_devices(devices)
            self._json(200, {"ok": True, "device": dev, "updated": replaced})
            return
        if path == "/api/monitors":
            try:
                mon = normalize_monitor(data)
            except ValueError as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            with DATA_LOCK:
                monitors = load_monitors()
                replaced = False
                for i, m in enumerate(monitors):
                    if m.get("id") == mon["id"]:
                        monitors[i] = mon
                        replaced = True
                        break
                if not replaced:
                    monitors.append(mon)
                save_monitors(monitors)
            self._json(200, {"ok": True, "monitor": mon, "updated": replaced})
            return
        if path.startswith("/api/monitors/"):
            rest = path[len("/api/monitors/"):].split("/")
            if len(rest) == 2 and rest[1] == "enabled":
                mid = unquote(rest[0])
                enabled = _bool_flag(data.get("enabled"))
                with DATA_LOCK:
                    mons = load_monitors()
                    found_mon = None
                    for m in mons:
                        if m.get("id") == mid:
                            m["enabled"] = enabled
                            found_mon = m
                            break
                    if found_mon is not None:
                        save_monitors(mons)
                if found_mon is None:
                    self._json(404, {"ok": False, "error": "nie ma takiego monitora"})
                    return
                self._json(200, {"ok": True, "enabled": enabled})
                return
        if path == "/api/devices/import":
            text = data.get("text")
            if not isinstance(text, str) or not text.strip():
                self._json(400, {"ok": False, "error": "brak tekstu do importu (pole text)"})
                return
            try:
                imported = parse_import(text)
            except Exception as e:
                self._json(400, {"ok": False, "error": str(e)})
                return
            added = 0
            updated = 0
            with DATA_LOCK:
                devices = load_devices()
                for dev in imported:
                    hit = False
                    for i, d in enumerate(devices):
                        if d["id"] == dev["id"]:
                            devices[i] = dev
                            hit = True
                            updated += 1
                            break
                    if not hit:
                        devices.append(dev)
                        added += 1
                save_devices(devices)
            self._json(200, {"ok": True, "added": added, "updated": updated, "devices": devices})
            return
        if path.startswith("/api/devices/"):
            rest = path[len("/api/devices/"):].split("/")
            if len(rest) == 2:
                dev_id = unquote(rest[0])
                action = rest[1]
                if action in ("on", "off", "toggle"):
                    with DATA_LOCK:
                        dev = None
                        for d in load_devices():
                            if d["id"] == dev_id:
                                dev = d
                                break
                    if not dev:
                        self._json(404, {"ok": False, "error": "nie ma takiego urządzenia"})
                        return
                    try:
                        value = action == "on"
                        out = control_device(dev, action, value)
                        try:
                            st2 = query_device(dev, use_cache=False)
                            if st2.get("online"):
                                record_sample(dev["id"], st2)
                        except Exception:
                            pass
                    except Exception as e:
                        self._json(502, {"ok": False, "error": str(e)})
                        return
                    self._json(200, {"ok": True, "result": out})
                    return
                if action == "ack-ip":
                    with DATA_LOCK:
                        devs = load_devices()
                        found_dev = None
                        for d in devs:
                            if d["id"] == dev_id:
                                d.pop("ip_notice", None)
                                found_dev = d
                                break
                        if found_dev is not None:
                            save_devices(devs)
                    if found_dev is None:
                        self._json(404, {"ok": False, "error": "nie ma takiego urządzenia"})
                        return
                    self._json(200, {"ok": True})
                    return
                if action == "monitor-enabled":
                    enabled = _bool_flag(data.get("enabled"))
                    with DATA_LOCK:
                        devs = load_devices()
                        found_dev = None
                        for d in devs:
                            if d["id"] == dev_id:
                                d["monitor_enabled"] = enabled
                                found_dev = d
                                break
                        if found_dev is not None:
                            save_devices(devs)
                    if found_dev is None:
                        self._json(404, {"ok": False, "error": "nie ma takiego urządzenia"})
                        return
                    self._json(200, {"ok": True, "monitor_enabled": enabled})
                    return
                if action == "reset-energy":
                    with DATA_LOCK:
                        dev = None
                        for d in load_devices():
                            if d["id"] == dev_id:
                                dev = d
                                break
                    if not dev:
                        self._json(404, {"ok": False, "error": "nie ma takiego urządzenia"})
                        return
                    raw_wh = None
                    try:
                        st = query_device(dev, use_cache=False)
                        if st.get("online"):
                            record_sample(dev_id, st)
                    except Exception:
                        pass
                    hist_raw = get_history(dev_id)
                    raw_wh = round(total_energy_wh(hist_raw, time.time()), 3)
                    with HISTORY_LOCK:
                        offsets = load_offsets()
                        offsets[dev_id] = {"offset_wh": raw_wh, "reset_at": int(time.time())}
                        save_offsets(offsets)
                    self._json(200, {"ok": True, "offset_wh": raw_wh, "energy_kwh": 0.0})
                    return
        self._json(404, {"ok": False, "error": "nieznany endpoint"})

    def do_DELETE(self):
        path = self.path.split("?")[0].rstrip("/")
        if path == "/api/background":
            try:
                if os.path.exists(BACKGROUND_FILE):
                    os.remove(BACKGROUND_FILE)
            except Exception:
                pass
            with HISTORY_LOCK:
                cur = load_settings()
                cur["background"] = ""
                save_settings(cur)
            self._json(200, {"ok": True, "settings": cur})
            return
        if path.startswith("/api/modules/"):
            mid = unquote(path[len("/api/modules/"):])
            if not delete_module(mid):
                self._json(404, {"ok": False, "error": "nie ma takiego modułu"})
                return
            self._json(200, {"ok": True, "removed": mid})
            return
        if path.startswith("/api/actions/"):
            aid = unquote(path[len("/api/actions/"):])
            with MODULE_LOCK:
                actions = load_actions()
                new_actions = [a for a in actions if a.get("id") != aid]
                if len(new_actions) == len(actions):
                    self._json(404, {"ok": False, "error": "nie ma takiej akcji"})
                    return
                save_actions(new_actions)
            self._json(200, {"ok": True, "removed": aid})
            return
        if path.startswith("/api/screens/"):
            sid = unquote(path[len("/api/screens/"):])
            if sid == "screen-control":
                self._json(400, {"ok": False, "error": "nie można usunąć ekranu Kontroli"})
                return
            load_screens()
            with MODULE_LOCK:
                screens = load_screens()
                new_screens = [s for s in screens if s.get("id") != sid]
                if len(new_screens) == len(screens):
                    self._json(404, {"ok": False, "error": "nie ma takiego ekranu"})
                    return
                save_screens(new_screens)
            self._json(200, {"ok": True, "removed": sid})
            return
        if path.startswith("/api/monitors/"):
            mid = unquote(path[len("/api/monitors/"):])
            with DATA_LOCK:
                monitors = load_monitors()
                new = [m for m in monitors if m.get("id") != mid]
                if len(new) == len(monitors):
                    self._json(404, {"ok": False, "error": "nie ma takiego monitora"})
                    return
                save_monitors(new)
            self._json(200, {"ok": True})
            return
        if path.startswith("/api/devices/"):
            dev_id = unquote(path[len("/api/devices/"):])
            with DATA_LOCK:
                devices = load_devices()
                new_devices = [d for d in devices if d["id"] != dev_id]
                if len(new_devices) == len(devices):
                    self._json(404, {"ok": False, "error": "nie ma takiego urządzenia"})
                    return
                save_devices(new_devices)
            self._json(200, {"ok": True, "removed": dev_id})
            return
        self._json(404, {"ok": False, "error": "nieznany endpoint"})


class ThreadedHTTPServer(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    host = os.environ.get("TUYA_PANEL_HOST", "0.0.0.0")
    port = int(os.environ.get("TUYA_PANEL_PORT", "8090"))
    try:
        migrate_legacy_history(load_devices())
    except Exception:
        pass
    try:
        load_monitor_history()
    except Exception:
        pass
    print("TUYA-RPI %s na http://%s:%d (dane: %s)" % (VERSION, host, port, DEVICES_FILE))
    def _stop(signum, frame):
        try:
            flush_all()
            flush_monitor_history()
        except Exception:
            pass
        os._exit(0)
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _stop)
        except Exception:
            pass
    tr = threading.Thread(target=recorder_loop)
    tr.daemon = True
    tr.start()
    tf = threading.Thread(target=flusher_loop)
    tf.daemon = True
    tf.start()
    ta = threading.Thread(target=auto_discover_loop)
    ta.daemon = True
    ta.start()
    tm = threading.Thread(target=ip_monitor_loop)
    tm.daemon = True
    tm.start()
    tx = threading.Thread(target=actions_loop)
    tx.daemon = True
    tx.start()
    ThreadedHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
