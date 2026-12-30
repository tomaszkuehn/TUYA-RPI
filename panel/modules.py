"""Moduły (funkcje umieszczane na ekranach) i ekrany."""
import json
import os
import re
import time
import uuid

from . import config, devices, monitoring, storage
from .storage import LOCK, find_by_id, flag, text

SINGLETONS = {"clock": "Zegar", "heating": "Ogrzewanie", "monstatus": "Status monitoringu"}
MODULE_TYPES = ("tuya", "devmon", "ipmon", "clock", "heating", "monstatus", "photo", "camera")
WEEKDAYS = ("Poniedziałek", "Wtorek", "Środa", "Czwartek", "Piątek", "Sobota", "Niedziela")
CONTROL_SCREEN = "screen-control"
HEATING_MAX_AGE = 60.0


# --- dokument modules.json -----------------------------------------------

def _read_doc():
    raw = storage.read_json(config.MODULES_FILE, {})
    if not raw:
        raw = {"modules": storage.read_json(config.MODULES_FILE, [])}  # najstarszy format: sama lista
    mods, hidden = raw.get("modules"), raw.get("hidden")
    return {"modules": mods if isinstance(mods, list) else [], "hidden": hidden if isinstance(hidden, list) else []}


def _source_exists(module, devs, monitors):
    cfg = module.get("config") or {}
    if module.get("type") in ("tuya", "devmon"):
        return find_by_id(devs, cfg.get("device_id")) is not None
    if module.get("type") == "ipmon":
        return find_by_id(monitors, cfg.get("monitor_id")) is not None
    return True


def _expected_modules(devs, monitors):
    """Moduły tworzone automatycznie dla urządzeń, monitorów i funkcji wbudowanych."""
    for d in devs:
        name = d.get("name") or d["id"]
        yield "tuya:" + d["id"], "tuya", name, {"device_id": d["id"]}, True
        if monitoring.is_enabled(d):
            yield "devmon:" + d["id"], "devmon", name + " - monitoring", {"device_id": d["id"]}, True
    for m in monitors:
        yield ("ipmon:" + str(m["id"]), "ipmon", m.get("name") or m.get("ip"),
               {"monitor_id": str(m["id"])}, flag(m.get("enabled")))
    for typ in ("clock", "heating", "monstatus"):
        yield typ, typ, SINGLETONS[typ], {}, True


def _sync_doc():
    """Dopasowuje moduły do aktualnych urządzeń i monitorów. Wywoływać z LOCK."""
    doc = _read_doc()
    devs, monitors = storage.load_devices(), storage.load_monitors()
    mods = [m for m in doc["modules"]
            if isinstance(m, dict) and m.get("id") and _source_exists(m, devs, monitors)]
    known = set(m["id"] for m in mods) | set(doc["hidden"])
    for mid, typ, name, cfg, enabled in _expected_modules(devs, monitors):
        if mid not in known:
            mods.append({"id": mid, "type": typ, "name": name, "config": cfg, "enabled": enabled})
    if mods != doc["modules"] or not os.path.exists(config.MODULES_FILE):
        doc["modules"] = mods
        storage.write_json(config.MODULES_FILE, doc)
    return doc


def load():
    with LOCK:
        return _sync_doc()["modules"]


def _public(module, devs, monitors):
    out = {
        "id": module["id"], "type": module.get("type"), "name": module.get("name") or module["id"],
        "enabled": bool(module.get("enabled", True)), "config": dict(module.get("config") or {}),
    }
    if out["type"] in ("tuya", "devmon"):
        out["device"] = find_by_id(devs, out["config"].get("device_id"))
    elif out["type"] == "ipmon":
        out["monitor"] = find_by_id(monitors, out["config"].get("monitor_id"))
    return out


def list_public(include_state=True):
    mods = load()
    devs, monitors = storage.load_devices(), storage.load_monitors()
    out = [_public(m, devs, monitors) for m in mods]
    if include_state:
        current = states(mods)
        for item in out:
            item["state"] = current[item["id"]]
    return out


# --- stan modułów --------------------------------------------------------

def heating_snapshot():
    try:
        age = max(0.0, time.time() - os.path.getmtime(config.HEATING_FILE))
        with open(config.HEATING_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = None
    exists = isinstance(data, dict)
    data = data if exists else {}

    def integer(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0

    def celsius(key, default=None):
        try:
            return float(data.get(key)) / 100.0
        except (TypeError, ValueError):
            return default

    def day_array(key):
        values = data.get(key)
        values = [integer(x) for x in values][-1440:] if isinstance(values, list) else []
        return [0] * (1440 - len(values)) + values

    heat = day_array("HEAT_ARR") if exists else []
    res = {
        "online": exists and age <= HEATING_MAX_AGE,
        "age_seconds": int(round(age)) if exists else None,
        "temp_c": celsius("LAST_AVG"), "heat_on_c": celsius("HEAT_ON"), "heat_off_c": celsius("HEAT_OFF"),
        "temp_shift_c": celsius("TEMP_SHIFT", 0.0), "diff_shift_c": celsius("DIFF_SHIFT", 0.0),
        "manual_run": integer(data.get("MANUAL_RUN")), "manual_pause": integer(data.get("MANUAL_PAUSE")),
        "manual_stop": integer(data.get("MANUAL_STOP")), "booster": integer(data.get("BOOSTER")),
        "raw_heating": bool(heat and heat[-1]),
        "temp_arr": day_array("TEMP_ARR") if exists else [], "heat_arr": heat,
        "now": int(time.time()),
    }
    res["heating"] = res["raw_heating"] and not res["manual_stop"] and not res["manual_pause"]
    return res


def _tuya_state(cfg, devs):
    dev = find_by_id(devs, cfg.get("device_id"))
    st = devices.query(dev) if dev else {"error": "brak urządzenia"}
    energy = st.get("energy") or {}
    out = dict((k, energy.get(k)) for k in ("power_w", "voltage_v", "current_a", "energy_kwh"))
    out.update(online=bool(st.get("online")), on=st.get("on"), error=st.get("error"),
               ip_notice=bool(st.get("ip_notice")), problem=not st.get("online"))
    return out


def _devmon_state(cfg, devs):
    dev = find_by_id(devs, cfg.get("device_id"))
    if not dev:
        return dict(monitoring.DISABLED_STATE, sample_ok=None, problem=True)
    mon_ip, mon_data = monitoring.watches_ip(dev), monitoring.watches_data(dev)
    out = monitoring.ip_state("dev:" + dev["id"], mon_ip)
    sample_ok = monitoring.sample_state(dev)[0] if mon_data else None
    st = devices.query(dev)
    out.update(
        enabled=monitoring.is_enabled(dev), sample_ok=sample_ok,
        sample_state=("ok" if sample_ok else "fail") if mon_data else "disabled",
        online=st["online"], power_w=(st["energy"] or {}).get("power_w"),
        problem=out["ip_state"] == "fail" or sample_ok is False)
    return out


def _ipmon_state(cfg, devs):
    mon = find_by_id(storage.load_monitors(), cfg.get("monitor_id"))
    if not mon:
        return dict(monitoring.DISABLED_STATE, problem=True)
    out = monitoring.monitor_state(mon)
    out["problem"] = out["ip_state"] == "fail"
    return out


def _clock_state(cfg, devs):
    now = time.time()
    lt = time.localtime(now)
    return {
        "now": int(now), "time": time.strftime("%H:%M", lt), "time_s": time.strftime("%H:%M:%S", lt),
        "date": time.strftime("%d.%m.%Y", lt), "weekday": lt.tm_wday, "weekday_name": WEEKDAYS[lt.tm_wday],
        "hour": lt.tm_hour, "minute": lt.tm_min, "problem": False,
    }


def _heating_state(cfg, devs):
    snap = heating_snapshot()
    out = dict((k, snap[k]) for k in ("online", "temp_c", "heating", "heat_on_c", "heat_off_c",
                                      "temp_shift_c", "booster", "manual_stop"))
    out["problem"] = not snap["online"]
    return out


def _monstatus_state(cfg, devs):
    probs = [p for p in monitoring.problems() if p["group"] == "monitor"]
    return {
        "ok": not probs, "problem": bool(probs), "problems": len(probs),
        "label": "Uwaga problem" if probs else "Bez zakłóceń", "titles": [p["title"] for p in probs],
    }


def _photo_state(cfg, devs):
    path = storage.photo_path(cfg.get("photo"))
    ok = bool(path and os.path.exists(path))
    return {"ok": ok, "problem": not ok, "photo": cfg.get("photo") or ""}


def _camera_state(cfg, devs):
    url = text(cfg.get("url"))
    ok = _is_http_url(url)
    return {"ok": ok, "problem": not ok, "url": url}


STATE_READERS = {
    "tuya": _tuya_state, "devmon": _devmon_state, "ipmon": _ipmon_state, "clock": _clock_state,
    "heating": _heating_state, "monstatus": _monstatus_state, "photo": _photo_state, "camera": _camera_state,
}


def states(mods):
    """Stan podanych modułów: {id: stan}. Odpytuje tylko urządzenia tych modułów."""
    devs = storage.load_devices()
    wanted = set((m.get("config") or {}).get("device_id") for m in mods if m.get("type") in ("tuya", "devmon"))
    devices.query_all([d for d in devs if d["id"] in wanted])  # równolegle wypełnia pamięć podręczną
    out = {}
    for m in mods:
        reader = STATE_READERS.get(m.get("type"))
        out[m["id"]] = reader(m.get("config") or {}, devs) if reader else {"problem": False}
    return out


# --- zapis modułów -------------------------------------------------------

def _is_http_url(url):
    return bool(re.match(r"^https?://", url, re.I))


def _own_id(req_id, typ):
    if re.match(r"^%s:[0-9A-Za-z_\-]+$" % typ, req_id):
        return req_id
    return "%s:%s" % (typ, uuid.uuid4().hex[:10])


def _fit(cfg):
    return "contain" if text(cfg.get("fit")).lower() == "contain" else "cover"


# Każda funkcja zwraca (id modułu, nazwa domyślna, konfiguracja modułu, czy zaktualizowano źródło).

def _save_tuya(cfg, name, req_id):
    dev = storage.normalize_device(dict(cfg, name=cfg.get("name") or name))
    updated = storage.save_devices([dev])[1] > 0
    return "tuya:" + dev["id"], dev["name"], {"device_id": dev["id"]}, updated


def _save_devmon(cfg, name, req_id):
    did = text(cfg.get("device_id"))
    if not did:
        raise ValueError("wybierz urządzenie Tuya do monitorowania")
    flags = dict((k, flag(cfg[k])) for k in storage.MONITOR_FLAGS if k in cfg)
    dev = storage.patch_in_file(config.DEVICES_FILE, did, **flags)
    if not dev:
        raise ValueError("nie ma takiego urządzenia Tuya")
    doc = _read_doc()
    used = set(m["id"] for m in doc["modules"] if isinstance(m, dict) and m.get("id")) | set(doc["hidden"])
    mid = "devmon:" + did
    if req_id.startswith("devmon:") and req_id in used:
        mid = req_id
    elif mid in used:
        mid += ":" + uuid.uuid4().hex[:8]
    return mid, (dev.get("name") or did) + " - monitoring", {"device_id": did}, False


def _save_ipmon(cfg, name, req_id):
    mon = storage.normalize_monitor(dict(cfg, id=cfg.get("id") or cfg.get("monitor_id"),
                                         name=cfg.get("name") or name))
    updated = storage.upsert_in_file(config.MONITORS_FILE, mon)
    return "ipmon:" + mon["id"], mon["name"], {"monitor_id": mon["id"]}, updated


def _save_photo(cfg, name, req_id):
    photo = text(cfg.get("photo"))
    if photo and not storage.photo_path(photo):
        raise ValueError("nieprawidłowa nazwa pliku zdjęcia")
    return _own_id(req_id, "photo"), "Zdjęcie", {"photo": photo, "fit": _fit(cfg)}, False


def _save_camera(cfg, name, req_id):
    url = text(cfg.get("url"))
    if len(url) > 2000:
        raise ValueError("adres kamery jest za długi")
    if url and not _is_http_url(url):
        raise ValueError("adres kamery musi zaczynać się od http:// lub https://")
    try:
        refresh = storage.clamp(int(float(cfg.get("refresh") or 0)), 0, 3600)
    except (TypeError, ValueError, OverflowError):
        refresh = 0
    return _own_id(req_id, "camera"), "Kamera", {"url": url, "refresh": refresh, "fit": _fit(cfg)}, False


SAVERS = {"tuya": _save_tuya, "devmon": _save_devmon, "ipmon": _save_ipmon,
          "photo": _save_photo, "camera": _save_camera}


def save(data):
    typ = text(data.get("type")).lower()
    if typ not in MODULE_TYPES:
        raise ValueError("typ modułu musi być jednym z: " + ", ".join(MODULE_TYPES))
    cfg = data.get("config")
    if not isinstance(cfg, dict) or not cfg:
        cfg = dict((k, v) for k, v in data.items() if k not in ("type", "config"))  # pola podane płasko
    name = text(data.get("name"))
    with LOCK:
        if typ in SINGLETONS:
            mid, default_name, mod_cfg, updated = typ, SINGLETONS[typ], {}, False
        else:
            mid, default_name, mod_cfg, updated = SAVERS[typ](cfg, name, text(data.get("id")))
        doc = _sync_doc()
        old = find_by_id(doc["modules"], mid)
        enabled = flag(data.get("enabled"), bool((old or {}).get("enabled", True)))
        item = {"id": mid, "type": typ, "name": name or default_name, "config": mod_cfg, "enabled": enabled}
        updated = storage.upsert(doc["modules"], item) or updated
        doc["hidden"] = [h for h in doc["hidden"] if h != mid]
        storage.write_json(config.MODULES_FILE, doc)
        return dict(_public(item, storage.load_devices(), storage.load_monitors()), updated=updated)


def set_enabled(mid, enabled):
    with LOCK:
        doc = _sync_doc()
        module = find_by_id(doc["modules"], mid)
        if not module:
            return False
        module["enabled"] = enabled
        storage.write_json(config.MODULES_FILE, doc)
        cfg = module.get("config") or {}
        if module["type"] == "ipmon":
            storage.patch_in_file(config.MONITORS_FILE, cfg.get("monitor_id"), enabled=enabled)
        elif module["type"] == "devmon":
            storage.patch_in_file(config.DEVICES_FILE, cfg.get("device_id"), monitor_enabled=enabled)
    return True


def delete(mid):
    """Usuwa moduł i zapamiętuje go jako ukryty, żeby synchronizacja go nie odtworzyła."""
    with LOCK:
        doc = _sync_doc()
        left = [m for m in doc["modules"] if m["id"] != mid]
        if len(left) == len(doc["modules"]):
            return False
        doc["modules"] = left
        doc["hidden"] = doc["hidden"] + [mid]
        storage.write_json(config.MODULES_FILE, doc)
    return True


# --- ekrany --------------------------------------------------------------

_POLISH = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzacelnoszz")


def slugify(name):
    slug = re.sub(r"[^a-z0-9]+", "-", text(name).translate(_POLISH).lower()).strip("-")
    return slug[:50].strip("-") or "ekran"


def _assign_slugs(screens):
    used = set(["kontrola"])
    for s in screens:
        if s["id"] == CONTROL_SCREEN:
            s["slug"] = "kontrola"
            continue
        base = slug = slugify(s.get("name") or s["id"])
        n = 2
        while slug in used:
            slug = "%s-%d" % (base, n)
            n += 1
        s["slug"] = slug
        used.add(slug)


def load_screens():
    with LOCK:
        stored = storage.read_json(config.SCREENS_FILE, [])
        screens = [dict(s) for s in stored if isinstance(s, dict) and s.get("id")]
        if not find_by_id(screens, CONTROL_SCREEN):
            old = find_by_id(screens, "screen-default") or (screens[0] if screens else None)
            if old is None:
                old = {"modules": []}
                screens.append(old)
            old.update(id=CONTROL_SCREEN, name="Kontrola")
        _assign_slugs(screens)
        if screens != stored:
            storage.write_json(config.SCREENS_FILE, screens)
        return screens


def save_screen(raw):
    name = text(raw.get("name"))[:60]
    if not name:
        raise ValueError("podaj nazwę ekranu")
    screen_id = storage.make_id(raw.get("id"), "scr-", "ekranu")
    wanted = raw.get("modules") if isinstance(raw.get("modules"), list) else []
    with LOCK:
        known = set(m["id"] for m in load())
        ids = []
        for mid in map(text, wanted):
            if mid in known and mid not in ids:
                ids.append(mid)
        screens = load_screens()
        screen = {"id": screen_id, "name": name, "modules": ids}
        updated = storage.upsert(screens, screen)
        _assign_slugs(screens)
        storage.write_json(config.SCREENS_FILE, screens)
    return screen, updated
