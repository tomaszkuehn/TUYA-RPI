"""Pliki konfiguracyjne JSON oraz walidacja urządzeń, monitorów i ustawień."""
import json
import logging
import os
import re
import threading
import uuid

from . import config

log = logging.getLogger(__name__)

# Jedna blokada dla wszystkich sekwencji odczyt-zmiana-zapis plików konfiguracji.
LOCK = threading.RLock()

IMAGE_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}
IMAGE_MIMES = dict((ext, mime) for mime, ext in IMAGE_EXTENSIONS.items())
THEMES = ("dark", "light", "cream")
CLOCK_TYPES = ("digital", "analog")
PROTOCOL_VERSIONS = ("3.3", "3.4", "3.5")
MONITOR_FLAGS = ("monitor_ip", "monitor_data", "monitor_enabled")


# --- pliki ---------------------------------------------------------------

def ensure_dir(path):
    os.makedirs(path, exist_ok=True)


def read_json(path, default):
    """Zwraca zawartość pliku, jeśli jest tego samego typu co default."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        log.warning("nie można odczytać %s: %s", path, e)
        return default
    return data if isinstance(data, type(default)) else default


def write_bytes(path, blob):
    ensure_dir(os.path.dirname(path))
    tmp = "%s.%d.tmp" % (path, threading.get_ident())
    with open(tmp, "wb") as f:
        f.write(blob)
    os.replace(tmp, path)


def write_json(path, data):
    write_bytes(path, json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8"))


# --- listy obiektów z polem id -------------------------------------------

def find_by_id(items, item_id):
    for item in items:
        if isinstance(item, dict) and str(item.get("id") or "") == str(item_id or ""):
            return item
    return None


def upsert(items, item):
    """Podmienia wpis o tym samym id albo dodaje nowy; True = podmieniono."""
    for i, old in enumerate(items):
        if str(old.get("id") or "") == str(item["id"]):
            items[i] = item
            return True
    items.append(item)
    return False


def upsert_in_file(path, item):
    with LOCK:
        items = read_json(path, [])
        updated = upsert(items, item)
        write_json(path, items)
    return updated


def remove_from_file(path, item_id):
    with LOCK:
        items = read_json(path, [])
        left = [x for x in items if str(x.get("id") or "") != item_id]
        if len(left) == len(items):
            return False
        write_json(path, left)
    return True


def patch_in_file(path, item_id, **changes):
    """Zmienia pola wpisu (None usuwa pole). Zwraca wpis albo None."""
    with LOCK:
        items = read_json(path, [])
        item = find_by_id(items, item_id)
        if item is None:
            return None
        for key, value in changes.items():
            if value is None:
                item.pop(key, None)
            else:
                item[key] = value
        write_json(path, items)
    return item


def load_devices():
    return read_json(config.DEVICES_FILE, [])


def load_monitors():
    return read_json(config.MONITORS_FILE, [])


# --- walidacja -----------------------------------------------------------

def flag(value, default=True):
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in ("0", "false", "no", "off", "")
    return bool(value)


def text(value):
    return str(value or "").strip()


def clamp(value, low, high):
    return max(low, min(high, value))


def make_id(raw_id, prefix, what):
    item_id = text(raw_id) or (prefix + uuid.uuid4().hex[:10])
    if len(item_id) > 64 or not re.match(r"^[0-9A-Za-z_.\-]+$", item_id):
        raise ValueError("nieprawidłowy identyfikator " + what)
    return item_id


def normalize_device(raw):
    """Waliduje urządzenie. Flagi monitoringu są w wyniku tylko wtedy, gdy podano je w raw."""
    if not isinstance(raw, dict):
        raise ValueError("urządzenie musi być obiektem JSON")
    dev = {
        "id": text(raw.get("device_id") or raw.get("id") or raw.get("gwId")),
        "key": text(raw.get("key") or raw.get("local_key")),
        "ip": text(raw.get("ip") or raw.get("address")),
        "dp": text(raw.get("dp")) or "1",
    }
    try:
        dev["version"] = "%.1f" % float(text(raw.get("version")) or "3.3")
    except ValueError:
        dev["version"] = "3.3"
    if dev["version"] not in PROTOCOL_VERSIONS:
        raise ValueError("wersja protokołu musi być 3.3, 3.4 lub 3.5 (jest %s)" % dev["version"])
    dev["name"] = text(raw.get("name")) or dev["id"][:10]
    for key, message in (("id", "brak device id"), ("key", "brak local key"), ("ip", "brak adresu ip")):
        if not dev[key]:
            raise ValueError(message)
    for key in MONITOR_FLAGS:
        if raw.get(key) is not None:
            dev[key] = flag(raw[key])
    return dev


def save_devices(new_devices):
    """Dodaje lub aktualizuje urządzenia. Niepodane flagi monitoringu zostają bez zmian."""
    added = updated = 0
    with LOCK:
        devices = load_devices()
        for dev in new_devices:
            old = find_by_id(devices, dev["id"]) or {}
            for key in MONITOR_FLAGS:
                dev.setdefault(key, flag(old.get(key)))
            if upsert(devices, dev):
                updated += 1
            else:
                added += 1
        write_json(config.DEVICES_FILE, devices)
    return added, updated, devices


def parse_import(raw_text):
    data = json.loads(raw_text)
    if isinstance(data, dict):
        if isinstance(data.get("devices"), list):
            data = data["devices"]
        elif data.get("id") or data.get("gwId") or data.get("device_id"):
            data = [data]
        else:
            data = data["result"] if isinstance(data.get("result"), list) else []
    if not isinstance(data, list):
        raise ValueError("zły format JSON (oczekuje listy urządzeń)")
    out = [normalize_device(item) for item in data
           if isinstance(item, dict) and (item.get("key") or item.get("local_key"))]
    if not out:
        raise ValueError("nie znaleziono urządzeń z kluczem (key / local_key)")
    return out


def normalize_monitor(raw):
    if not isinstance(raw, dict):
        raise ValueError("monitor musi być obiektem JSON")
    ip = text(raw.get("ip"))
    if not ip:
        raise ValueError("brak adresu ip / hosta")
    # Pierwszy znak nie może być "-", bo ping potraktowałby adres jak opcję.
    if len(ip) > 253 or not re.match(r"^[0-9A-Za-z_.:][0-9A-Za-z_.:\-]*$", ip):
        raise ValueError("nieprawidłowy adres ip / host")
    method = (text(raw.get("method")) or "ping").lower()
    if method not in ("ping", "tcp"):
        raise ValueError("metoda monitorowania musi być ping lub tcp")
    port = None
    if method == "tcp":
        try:
            port = int(raw.get("port") or 80)
        except (TypeError, ValueError):
            raise ValueError("nieprawidłowy port")
        if not 1 <= port <= 65535:
            raise ValueError("port musi być w zakresie 1..65535")
    return {
        "id": make_id(raw.get("id"), "mon-", "monitora"),
        "name": text(raw.get("name")) or ip,
        "ip": ip, "method": method, "port": port,
        "enabled": flag(raw.get("enabled")),
    }


# --- ustawienia ----------------------------------------------------------

def _int_setting(name, low, high):
    def check(value):
        try:
            number = int(round(float(value)))
        except (TypeError, ValueError, OverflowError):
            raise ValueError("podaj liczbę w polu %s" % name)
        if not low <= number <= high:
            raise ValueError("%s musi być w zakresie %d..%d" % (name, low, high))
        return number
    return check


def _choice_setting(name, choices):
    def check(value):
        if value not in choices:
            raise ValueError("%s musi być jednym z: %s" % (name, ", ".join(choices)))
        return value
    return check


def _check_accent(value):
    if not isinstance(value, str) or not re.match(r"^#[0-9a-fA-F]{6}$", value):
        raise ValueError("accent musi być kolorem #rrggbb")
    return value.lower()


def _check_title(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 25:
        raise ValueError("title musi mieć 1..25 znaków")
    return value.strip()


SETTINGS = {
    "sample_seconds": (config.SAMPLE_SECONDS, _int_setting("sample_seconds", 5, 3600)),
    "theme": ("dark", _choice_setting("theme", THEMES)),
    "accent": ("#2dd4bf", _check_accent),
    "title": ("TUYA-RPI", _check_title),
    "panel_alpha": (100, _int_setting("panel_alpha", 0, 100)),
    "clock_type": ("digital", _choice_setting("clock_type", CLOCK_TYPES)),
}


def load_settings():
    data = read_json(config.SETTINGS_FILE, {})
    out = {}
    for key, (default, check) in SETTINGS.items():
        try:
            out[key] = check(data[key])
        except (KeyError, ValueError):
            out[key] = default
    background = data.get("background")
    has_background = background in IMAGE_EXTENSIONS and os.path.exists(config.BACKGROUND_FILE)
    out["background"] = background if has_background else ""
    return out


def update_settings(changes):
    with LOCK:
        settings = load_settings()
        for key, (_, check) in SETTINGS.items():
            if key in changes:
                settings[key] = check(changes[key])
        if "background" in changes:
            settings["background"] = changes["background"]
        write_json(config.SETTINGS_FILE, settings)
    return settings


def sample_seconds():
    return load_settings()["sample_seconds"]


def max_sample_gap():
    """Najdłuższa przerwa między próbkami, którą jeszcze uznajemy za ciągły pomiar."""
    return max(120.0, sample_seconds() * 3.0)


def photo_path(name):
    name = text(name)
    if len(name) > 80 or not re.match(r"^[0-9A-Za-z_\-]+\.(?:png|jpg|webp|gif)$", name):
        return None
    return os.path.join(config.PHOTOS_DIR, name)
