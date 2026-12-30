"""Historia pomiarów urządzeń i trwały licznik energii.

Próbka: [ts, on, moc W, napięcie V, prąd A, surowy licznik urządzenia Wh].
Licznik energii rośnie przyrostowo z każdą próbką, dzięki czemu nie zależy od
retencji historii. Na kartę SD trafia razem ze zrzutem bufora próbek.
"""
import json
import logging
import math
import os
import threading
import time

from . import config, storage

log = logging.getLogger(__name__)

LOCK = threading.RLock()
MAX_POINTS = 600
LOAD_THRESHOLD_W = 1.0

_cache = {}
_buffer = {}
_buffer_bytes = {}
_last_flush = {}
_energy = {}


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def is_sample(s):
    return isinstance(s, list) and len(s) >= 6 and number(s[0]) is not None


def encode(sample):
    return json.dumps(sample, separators=(",", ":")) + "\n"


# --- pliki dzienne -------------------------------------------------------

def _safe_id(dev_id):
    return "".join(c if (c.isalnum() or c in "-_") else "_" for c in dev_id)


def _file_path(dev_id, ts):
    day = time.strftime("%Y%m%d", time.localtime(ts))
    return os.path.join(config.HISTORY_DIR, "%s-%s.jsonl" % (_safe_id(dev_id), day))


def _list_files():
    try:
        return sorted(os.listdir(config.HISTORY_DIR))
    except OSError:
        return []


def _append_samples(dev_id, samples):
    groups = {}
    for s in samples:
        groups.setdefault(_file_path(dev_id, s[0]), []).append(encode(s))
    storage.ensure_dir(config.HISTORY_DIR)
    for path, lines in groups.items():
        with open(path, "a", encoding="utf-8") as f:
            f.write("".join(lines))
            f.flush()
            os.fsync(f.fileno())


def _read_samples(dev_id):
    prefix = _safe_id(dev_id) + "-"
    samples = []
    for name in _list_files():
        # Po prefiksie musi być dokładnie RRRRMMDD, inaczej to plik innego urządzenia.
        day = name[len(prefix):-6]
        if not (name.startswith(prefix) and name.endswith(".jsonl") and len(day) == 8 and day.isdigit()):
            continue
        with open(os.path.join(config.HISTORY_DIR, name), "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    s = json.loads(line)
                except ValueError:
                    continue
                if is_sample(s):
                    samples.append(s)
    cutoff = time.time() - config.HISTORY_DAYS * 86400
    return sorted((s for s in samples if s[0] >= cutoff), key=lambda s: s[0])


def _samples(dev_id):
    if dev_id not in _cache:
        _cache[dev_id] = _read_samples(dev_id)
    return _cache[dev_id]


def get(dev_id):
    with LOCK:
        return list(_samples(dev_id))


def last_sample_ts(dev_id):
    with LOCK:
        samples = _samples(dev_id)
        return samples[-1][0] if samples else None


def migrate_legacy(devices):
    """Przenosi stare history/<id>.json do plików dziennych."""
    ids = dict((_safe_id(d["id"]), d["id"]) for d in devices)
    for name in _list_files():
        if not name.endswith(".json"):
            continue
        path = os.path.join(config.HISTORY_DIR, name)
        samples = storage.read_json(path, {}).get("samples")
        if not isinstance(samples, list):
            continue
        try:
            _append_samples(ids.get(name[:-5], name[:-5]), [s[:6] for s in samples if is_sample(s)])
            os.remove(path)
        except OSError:
            log.exception("migracja historii %s", name)


# --- energia -------------------------------------------------------------

def _segments(samples, end_ts, max_gap):
    """Odcinki (t0, t1, próbka, następna próbka); ostatnia próbka trwa do end_ts."""
    for i, s in enumerate(samples):
        following = samples[i + 1] if i + 1 < len(samples) else None
        t1 = min(following[0] if following else end_ts, s[0] + max_gap)
        if t1 > s[0]:
            yield s[0], t1, s, following


def _average_power(s, following):
    p0 = number(s[2])
    if following is None:
        return p0
    p1 = number(following[2])
    return None if p0 is None or p1 is None else (p0 + p1) / 2.0


def split_into_buckets(t0, t1, start, end, width):
    """Dzieli odcinek czasu na przedziały: zwraca pary (numer przedziału, sekundy)."""
    cur = max(t0, start)
    stop = min(t1, end)
    while cur < stop:
        idx = int((cur - start) // width)
        edge = min(stop, start + (idx + 1) * width)
        if edge <= cur:  # błąd zaokrąglenia na granicy przedziału
            idx += 1
            edge = min(stop, start + (idx + 1) * width)
        yield idx, edge - cur
        cur = edge


def energy_buckets(samples, start, end, width, count, max_gap):
    """Energia w Wh dla kolejnych przedziałów czasu."""
    out = [0.0] * count
    for t0, t1, s, following in _segments(samples, end, max_gap):
        power = _average_power(s, following)
        if power is None:
            continue
        for idx, secs in split_into_buckets(t0, t1, start, end, width):
            out[min(idx, count - 1)] += power * secs / 3600.0
    return out


def energy_wh(samples, start, end, max_gap):
    if end <= start:
        return 0.0
    return energy_buckets(samples, start, end, end - start, 1, max_gap)[0]


def _load_counter(dev_id):
    saved = storage.read_json(config.ENERGY_FILE, {}).get(dev_id)
    samples = _samples(dev_id)
    if isinstance(saved, dict):
        counter = {"wh": float(saved.get("wh") or 0), "reset_at": int(saved.get("reset_at") or 0),
                   "ts": saved.get("ts"), "power": saved.get("power")}
    else:
        # Pierwsze uruchomienie po 0.6.x: energia od resetu z tego, co zostało w historii.
        old = storage.read_json(config.OFFSETS_FILE, {}).get(dev_id)
        reset_at = int(old.get("reset_at") or 0) if isinstance(old, dict) else 0
        counter = {"wh": 0.0, "reset_at": reset_at, "ts": reset_at or None, "power": None}
    # Dolicza próbki zapisane w historii już po ostatnim zapisie licznika.
    for s in samples:
        if counter["ts"] is None or s[0] > counter["ts"]:
            _advance(counter, s[0], s[2])
    return counter


def _counter(dev_id):
    if dev_id not in _energy:
        _energy[dev_id] = _load_counter(dev_id)
    return _energy[dev_id]


def _increment(counter, ts, power):
    p0, p1 = number(counter["power"]), number(power)
    if counter["ts"] is None or p0 is None or p1 is None:
        return 0.0
    secs = min(ts - counter["ts"], storage.max_sample_gap())
    return max(0.0, (p0 + p1) / 2.0 * secs / 3600.0)


def _advance(counter, ts, power):
    counter["wh"] += _increment(counter, ts, power)
    counter["ts"] = ts
    counter["power"] = power


def _save_counters(dev_ids):
    data = storage.read_json(config.ENERGY_FILE, {})
    for dev_id in dev_ids:
        if dev_id in _energy:
            data[dev_id] = dict(_energy[dev_id], wh=round(_energy[dev_id]["wh"], 4))
    storage.write_json(config.ENERGY_FILE, data)


def energy_kwh(dev_id, power=None):
    """Stan licznika od ostatniego resetu, z doliczeniem czasu od ostatniej próbki."""
    with LOCK:
        counter = _counter(dev_id)
        return round((counter["wh"] + _increment(counter, time.time(), power)) / 1000.0, 4)


def reset_energy(dev_id):
    with LOCK:
        counter = _counter(dev_id)
        now = int(time.time())
        counter.update(wh=0.0, reset_at=now, ts=now)
        _flush(dev_id)
        _save_counters([dev_id])


# --- zapis próbek --------------------------------------------------------

def raw_energy_wh(dps):
    key = "20" if any(k in dps for k in ("21", "22", "23")) else "17"
    value = number(dps.get(key))
    return None if value is None else int(round(value))


def record(dev_id, state):
    """Dopisuje próbkę ze świeżego odczytu (nie z podtrzymanego stanu)."""
    dps = state.get("dps")
    if not state.get("online") or state.get("stale") or not isinstance(dps, dict):
        return
    energy = state.get("energy") or {}
    ts = int(time.time())
    sample = [ts, 1 if state.get("on") else 0, energy.get("power_w"), energy.get("voltage_v"),
              energy.get("current_a"), raw_energy_wh(dps)]
    with LOCK:
        samples = _samples(dev_id)
        counter = _counter(dev_id)
        buf = _buffer.setdefault(dev_id, [])
        while samples and samples[-1][0] > ts:
            samples.pop()  # próbki z przyszłości: zegar systemowy został cofnięty
        if samples and samples[-1][0] == ts:
            samples[-1] = sample
            counter["power"] = sample[2]
            if buf and buf[-1][0] == ts:
                buf[-1] = sample
            else:
                buf.append(sample)
            return
        samples.append(sample)
        buf.append(sample)
        _advance(counter, ts, sample[2])
        cutoff = ts - config.HISTORY_DAYS * 86400
        drop = 0
        while samples[drop][0] < cutoff:
            drop += 1
        del samples[:drop]
        _buffer_bytes[dev_id] = _buffer_bytes.get(dev_id, 0) + len(encode(sample))
        if _buffer_bytes[dev_id] >= config.FLUSH_BYTES or _flush_due(dev_id):
            _flush(dev_id)
            _save_counters([dev_id])


def _flush_due(dev_id):
    return time.time() - _last_flush.get(dev_id, 0.0) >= config.FLUSH_INTERVAL


def _flush(dev_id):
    buf = _buffer.get(dev_id)
    _last_flush[dev_id] = time.time()
    if not buf:
        return
    _append_samples(dev_id, buf)
    _buffer[dev_id] = []
    _buffer_bytes[dev_id] = 0


def flush(only_due=False):
    with LOCK:
        ids = [d for d in _buffer if _buffer[d] and (not only_due or _flush_due(d))]
        for dev_id in ids:
            _flush(dev_id)
        if ids:
            _save_counters(ids)


def cleanup():
    limit = time.strftime("%Y%m%d", time.localtime(time.time() - (config.HISTORY_DAYS + 1) * 86400))
    for name in _list_files():
        day = name[-14:-6]
        if name.endswith(".jsonl") and len(day) == 8 and day.isdigit() and day < limit:
            os.remove(os.path.join(config.HISTORY_DIR, name))


# --- dane do wykresów ----------------------------------------------------

def _average(chunk, idx):
    vals = [v for v in (number(s[idx]) for s in chunk) if v is not None]
    return round(sum(vals) / len(vals), 3) if vals else None


def _points(samples):
    if len(samples) <= MAX_POINTS:
        return [s[:5] + [None] for s in samples]
    step = int(math.ceil(len(samples) / float(MAX_POINTS)))
    out = []
    for i in range(0, len(samples), step):
        chunk = samples[i:i + step]
        on = 1 if (_average(chunk, 1) or 0) >= 0.5 else 0
        out.append([chunk[len(chunk) // 2][0], on] + [_average(chunk, k) for k in (2, 3, 4)] + [None])
    return out


def payload(dev_id, hours):
    now = int(time.time())
    try:
        hours = float(hours)
    except (TypeError, ValueError):
        hours = 24.0
    if math.isnan(hours):
        hours = 24.0
    hours = storage.clamp(hours, 1.0, 24.0 * config.HISTORY_DAYS)
    start = now - int(hours * 3600)
    hour_start = (now // 3600 - 23) * 3600
    max_gap = storage.max_sample_gap()
    samples = get(dev_id)

    on_secs = [0.0] * 24
    for t0, t1, s, _ in _segments(samples, now, float("inf")):
        if s[1]:
            for idx, secs in split_into_buckets(t0, t1, hour_start, now, 3600):
                on_secs[idx] += secs
    load_secs = [0.0] * 24
    for t0, t1, s, following in _segments(samples, now, max_gap):
        p0 = number(s[2])
        p1 = p0 if following is None else number(following[2])
        if p0 is not None and p1 is not None and max(p0, p1) > LOAD_THRESHOLD_W:
            for idx, secs in split_into_buckets(t0, t1, hour_start, now, 3600):
                load_secs[idx] += secs

    def hourly(values):
        return [[hour_start + i * 3600, v] for i, v in enumerate(values)]

    width = (now - start) / 24.0
    range_wh = energy_buckets(samples, start, now, width, 24, max_gap)
    hour_wh = energy_buckets(samples, hour_start, now, 3600, 24, max_gap)
    raw_wh = next((s[5] for s in reversed(samples) if number(s[5]) is not None), None)
    with LOCK:
        counter = dict(_counter(dev_id))
    return {
        "id": dev_id, "now": now, "start": start, "hours": hours,
        "samples": _points([s for s in samples if s[0] >= start]),
        "hourly": hourly([int(round(v)) for v in on_secs]),
        "load_hourly": hourly([int(round(v)) for v in load_secs]),
        "energy_hourly": hourly([round(v / 1000.0, 4) for v in hour_wh]),
        "energy_range": {
            "kwh": round(sum(range_wh) / 1000.0, 4),
            "buckets": [[int(start + i * width), round(v / 1000.0, 4)] for i, v in enumerate(range_wh)],
            "bucket_seconds": round(width, 1), "hours": hours, "start": start, "now": now,
        },
        "hourly_start": hour_start,
        "energy": {"kwh": round(counter["wh"] / 1000.0, 4), "raw_wh": raw_wh, "reset_at": counter["reset_at"]},
        "sample_seconds": storage.sample_seconds(),
    }
