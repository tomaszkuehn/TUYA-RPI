"""Odczyt, sterowanie i wyszukiwanie urządzeń Tuya."""
import copy
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import tuya_proto
from tuya_proto import TuyaClient, TuyaError, energy_from_dps

from . import config, history, storage

log = logging.getLogger(__name__)

STATUS_CACHE_TTL = 4.0
FAILURE_CACHE_TTL = 15.0  # nie czekaj na timeout urządzenia offline przy każdym odświeżeniu
LAST_GOOD_GRACE = 20.0
MAX_WORKERS = 8

_lock = threading.Lock()
_device_locks = {}
_cache = {}      # id -> (ważne do, stan)
_last_good = {}  # id -> (ważne do, ostatni udany odczyt)
_online = {}


def _device_lock(dev_id):
    with _lock:
        return _device_locks.setdefault(dev_id, threading.Lock())


def _client(dev):
    return TuyaClient(dev["id"], dev["ip"], dev["key"], float(dev["version"]))


def _read_dps(client):
    state = client.status()
    dps = state.get("dps") if isinstance(state, dict) else None
    if not isinstance(dps, dict):
        raise TuyaError("brak dps w odpowiedzi urządzenia")
    return dps


def online_map():
    """Ostatnio znana dostępność urządzeń: {id: bool}."""
    with _lock:
        return dict(_online)


def forget(dev_id):
    """Usuwa zapamiętany stan, żeby następny odczyt był świeży."""
    with _lock:
        _cache.pop(dev_id, None)
        _last_good.pop(dev_id, None)


def _valid_state(store, dev):
    with _lock:
        expires, state = store.get(dev["id"], (0.0, None))
    if state and time.time() <= expires and all(state[k] == dev[k] for k in ("ip", "name", "version", "dp")):
        state = copy.deepcopy(state)
        state["ip_notice"] = bool(dev.get("ip_notice"))
        return state
    return None


def query(dev, use_cache=True):
    if use_cache:
        cached = _valid_state(_cache, dev)
        if cached:
            return cached
    state = {
        "id": dev["id"], "name": dev["name"], "ip": dev["ip"], "version": dev["version"], "dp": dev["dp"],
        "online": False, "on": None, "dps": None, "energy": None, "error": None,
        "ip_notice": bool(dev.get("ip_notice")),
    }
    dps = None
    with _device_lock(dev["id"]):
        for attempt in range(2):
            try:
                dps = _read_dps(_client(dev))
                break
            except Exception as e:  # protokół: dowolny błąd sieci lub dekodowania = brak odczytu
                state["error"] = str(e) or type(e).__name__
                if attempt == 0:
                    time.sleep(0.3)
    if dps is None:
        fallback = _valid_state(_last_good, dev)
        if fallback:
            state = dict(fallback, stale=True)
    else:
        energy = energy_from_dps(dps)
        energy["energy_kwh"] = history.energy_kwh(dev["id"], energy["power_w"])
        state.update(online=True, on=bool(dps.get(dev["dp"])), dps=dps, energy=energy, error=None)
        with _lock:
            _last_good[dev["id"]] = (time.time() + LAST_GOOD_GRACE, copy.deepcopy(state))
    ttl = STATUS_CACHE_TTL if dps is not None else FAILURE_CACHE_TTL
    with _lock:
        _cache[dev["id"]] = (time.time() + ttl, copy.deepcopy(state))
        _online[dev["id"]] = state["online"]
    return state


def for_each(func, items):
    """Wykonuje func równolegle dla wszystkich elementów, z zachowaniem kolejności wyników."""
    items = list(items)
    if len(items) < 2:
        return [func(x) for x in items]
    with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(items))) as pool:
        return list(pool.map(func, items))


def query_all(devices):
    return for_each(query, devices)


def sample(dev):
    """Świeży odczyt z zapisem do historii."""
    state = query(dev, use_cache=False)
    history.record(dev["id"], state)
    return state


def control(dev, action):
    """Wykonuje on/off/toggle i zapisuje próbkę z nowym stanem."""
    dp = dev["dp"]
    with _device_lock(dev["id"]):
        client = _client(dev)
        value = action == "on"
        if action == "toggle":
            value = not bool(_read_dps(client).get(dp))
        response = client.set_dp(dp, value)
    forget(dev["id"])  # stan sprzed przełączenia jest nieaktualny
    out = {"id": dev["id"], "action": action, "on": value}
    dps = response.get("dps") if isinstance(response, dict) else None
    if isinstance(dps, dict):
        out["dps"] = dps
        if dp in dps:
            out["on"] = bool(dps[dp])
    try:
        sample(dev)
    except Exception:
        log.exception("odczyt po przełączeniu %s", dev["id"])
    return out


def discover(seconds, sweep):
    """Skan sieci z rozpoznaniem urządzeń, które są już w konfiguracji."""
    found = tuya_proto.discover(seconds=seconds, sweep=sweep)
    devices = storage.load_devices()
    by_ip = dict((d["ip"], d) for d in devices if d.get("ip"))
    for rec in found:
        gw = rec["gw_id"]
        known = storage.find_by_id(devices, gw) if gw else by_ip.get(rec["ip"])
        rec["configured"] = known is not None
        if known:
            rec.update(existing_id=known["id"], existing_name=known.get("name") or "",
                       existing_ip=known.get("ip") or "",
                       ip_changed=bool(gw and known.get("ip") and known["ip"] != rec["ip"]))
    found.sort(key=lambda r: (r["gw_id"] is None, r["ip"]))
    return found


def rediscover_offline():
    """Szuka w sieci urządzeń offline i aktualizuje ich IP. Zwraca True, jeśli skanowano."""
    online = online_map()
    offline = set(d["id"] for d in storage.load_devices() if online.get(d["id"]) is False)
    if not offline:
        return False
    found = dict((r["gw_id"], r) for r in tuya_proto.discover(seconds=4, sweep=True) if r["gw_id"] in offline)
    with storage.LOCK:
        devices = storage.load_devices()
        changed = []
        for dev in devices:
            rec = found.get(dev["id"])
            if not rec or rec["ip"] == dev.get("ip"):
                continue
            log.warning("auto-aktualizacja IP %s: %s -> %s", dev["id"], dev.get("ip"), rec["ip"])
            dev["ip"] = rec["ip"]
            if rec["version"] in ("3.4", "3.5"):
                dev["version"] = rec["version"]
            dev["ip_notice"] = True
            changed.append(dev["id"])
        if changed:
            storage.write_json(config.DEVICES_FILE, devices)
    with _lock:
        for dev_id in changed:
            _online.pop(dev_id, None)
    return True
