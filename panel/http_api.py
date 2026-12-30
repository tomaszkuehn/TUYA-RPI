"""Serwer HTTP: tablica tras, API JSON i pliki statyczne."""
import base64
import binascii
import json
import logging
import os
import re
import socketserver
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit

from . import VERSION, config, devices, history, modules, monitoring, rules, storage

log = logging.getLogger(__name__)

MAX_BODY = 6 * 1024 * 1024
MAX_IMAGE = 3 * 1024 * 1024
STATIC_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
                ".js": "application/javascript; charset=utf-8"}
ROUTES = []


class ApiError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code


class Binary(object):
    def __init__(self, path, mime):
        self.path = path
        self.mime = mime


class Request(object):
    def __init__(self, args, query, data):
        self.args = args
        self.query = query
        self.data = data


def route(method, pattern):
    """Rejestruje trasę; * w ścieżce to jeden segment trafiający do req.args."""
    regex = re.compile("^" + pattern.replace("*", "([^/]+)") + "$")

    def register(func):
        ROUTES.append((method, regex, func))
        return func
    return register


def found(item, what):
    if not item:
        raise ApiError(404, "nie ma takiego " + what)
    return item


def device_or_404(dev_id):
    return found(storage.find_by_id(storage.load_devices(), dev_id), "urządzenia")


# --- odczyt --------------------------------------------------------------

@route("GET", "/api/health")
def get_health(req):
    return {"version": VERSION, "devices": len(storage.load_devices()), "data_file": config.DEVICES_FILE}


@route("GET", "/api/devices")
def get_devices(req):
    return {"devices": storage.load_devices()}


@route("GET", "/api/devices/*")
def get_device(req):
    return {"device": device_or_404(req.args[0])}


@route("GET", "/api/devices/*/history")
def get_history(req):
    return history.payload(device_or_404(req.args[0])["id"], req.query.get("hours", "24"))


@route("GET", "/api/status")
def get_status(req):
    return {"devices": devices.query_all(storage.load_devices())}


@route("GET", "/api/settings")
def get_settings(req):
    return {"settings": storage.load_settings()}


@route("GET", "/api/heating")
def get_heating(req):
    return modules.heating_snapshot()


@route("GET", "/api/monitor")
def get_monitor(req):
    return monitoring.report()


@route("GET", "/api/monitors")
def get_monitors(req):
    return {"monitors": storage.load_monitors()}


@route("GET", "/api/problems")
def get_problems(req):
    return {"problems": monitoring.problems()}


@route("GET", "/api/modules")
def get_modules(req):
    return {"modules": modules.list_public(req.query.get("state", "1") != "0")}


@route("GET", "/api/actions")
def get_actions(req):
    return {"actions": rules.load()}


@route("GET", "/api/screens")
def get_screens(req):
    return {"screens": modules.load_screens()}


@route("GET", "/api/discover")
def get_discover(req):
    try:
        seconds = float(req.query.get("seconds", "5"))
    except ValueError:
        seconds = 5.0
    seconds = max(1.0, min(30.0, seconds))
    return {"devices": devices.discover(seconds, req.query.get("sweep", "1") != "0")}


@route("GET", "/api/background")
def get_background(req):
    mime = storage.load_settings()["background"]
    if not mime:
        raise ApiError(404, "brak tła")
    return Binary(config.BACKGROUND_FILE, mime)


@route("GET", "/api/photos/*")
def get_photo(req):
    path = storage.photo_path(req.args[0])
    if not path or not os.path.exists(path):
        raise ApiError(404, "brak zdjęcia")
    return Binary(path, storage.IMAGE_MIMES[os.path.splitext(path)[1]])


# --- urządzenia i monitory -----------------------------------------------

@route("POST", "/api/devices")
def post_device(req):
    dev = storage.normalize_device(req.data)
    updated = storage.save_devices([dev])[1]
    return {"device": dev, "updated": bool(updated)}


@route("POST", "/api/devices/import")
def post_import(req):
    raw = req.data.get("text")
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("brak tekstu do importu (pole text)")
    added, updated, all_devices = storage.save_devices(storage.parse_import(raw))
    return {"added": added, "updated": updated, "devices": all_devices}


@route("POST", "/api/devices/*/(on|off|toggle)")
def post_control(req):
    dev = device_or_404(req.args[0])
    try:
        return {"result": devices.control(dev, req.args[1])}
    except Exception as e:
        raise ApiError(502, str(e) or type(e).__name__)


@route("POST", "/api/devices/*/ack-ip")
def post_ack_ip(req):
    found(storage.patch_in_file(config.DEVICES_FILE, req.args[0], ip_notice=None), "urządzenia")
    return {}


@route("POST", "/api/devices/*/monitor-enabled")
def post_device_monitor(req):
    enabled = storage.flag(req.data.get("enabled"))
    found(storage.patch_in_file(config.DEVICES_FILE, req.args[0], monitor_enabled=enabled), "urządzenia")
    return {"monitor_enabled": enabled}


@route("POST", "/api/devices/*/reset-energy")
def post_reset_energy(req):
    dev = device_or_404(req.args[0])
    devices.sample(dev)
    history.reset_energy(dev["id"])
    devices.forget(dev["id"])
    return {"energy_kwh": 0.0}


@route("DELETE", "/api/devices/*")
def delete_device(req):
    found(storage.remove_from_file(config.DEVICES_FILE, req.args[0]), "urządzenia")
    return {"removed": req.args[0]}


@route("POST", "/api/monitors")
def post_monitor(req):
    mon = storage.normalize_monitor(req.data)
    return {"monitor": mon, "updated": storage.upsert_in_file(config.MONITORS_FILE, mon)}


@route("POST", "/api/monitors/*/enabled")
def post_monitor_enabled(req):
    enabled = storage.flag(req.data.get("enabled"))
    found(storage.patch_in_file(config.MONITORS_FILE, req.args[0], enabled=enabled), "monitora")
    return {"enabled": enabled}


@route("DELETE", "/api/monitors/*")
def delete_monitor(req):
    found(storage.remove_from_file(config.MONITORS_FILE, req.args[0]), "monitora")
    return {"removed": req.args[0]}


# --- moduły, akcje, ekrany -----------------------------------------------

@route("POST", "/api/modules")
def post_module(req):
    module = modules.save(req.data)
    return {"module": module, "updated": module["updated"]}


@route("POST", "/api/modules/*/enabled")
def post_module_enabled(req):
    enabled = storage.flag(req.data.get("enabled"))
    found(modules.set_enabled(req.args[0], enabled), "modułu")
    return {"enabled": enabled}


@route("DELETE", "/api/modules/*")
def delete_module(req):
    found(modules.delete(req.args[0]), "modułu")
    return {"removed": req.args[0]}


@route("POST", "/api/actions")
def post_action(req):
    rule, updated = rules.save(req.data)
    return {"action": rule, "updated": updated}


@route("DELETE", "/api/actions/*")
def delete_action(req):
    if not storage.remove_from_file(config.ACTIONS_FILE, req.args[0]):
        raise ApiError(404, "nie ma takiej akcji")
    return {"removed": req.args[0]}


@route("POST", "/api/screens")
def post_screen(req):
    screen, updated = modules.save_screen(req.data)
    return {"screen": screen, "updated": updated}


@route("DELETE", "/api/screens/*")
def delete_screen(req):
    if req.args[0] == modules.CONTROL_SCREEN:
        raise ValueError("nie można usunąć ekranu Kontroli")
    found(storage.remove_from_file(config.SCREENS_FILE, req.args[0]), "ekranu")
    return {"removed": req.args[0]}


# --- ustawienia i obrazki ------------------------------------------------

@route("POST", "/api/settings")
def post_settings(req):
    changes = dict((k, v) for k, v in req.data.items() if k in storage.SETTINGS)
    return {"settings": storage.update_settings(changes)}


def decode_image(raw):
    m = re.match(r"^data:(image/(?:png|jpeg|webp|gif));base64,(.+)$", raw.strip(), re.S) \
        if isinstance(raw, str) else None
    if not m:
        raise ValueError("obrazek musi być PNG, JPEG, WebP lub GIF (pole data: data URL base64)")
    try:
        blob = base64.b64decode(m.group(2))
    except (binascii.Error, ValueError):
        raise ValueError("niepoprawne base64")
    if not 1 <= len(blob) <= MAX_IMAGE:
        raise ValueError("obrazek musi mieć od 1 B do 3 MB")
    return m.group(1), blob


@route("POST", "/api/background")
def post_background(req):
    mime, blob = decode_image(req.data.get("data"))
    storage.write_bytes(config.BACKGROUND_FILE, blob)
    return {"settings": storage.update_settings({"background": mime})}


@route("DELETE", "/api/background")
def delete_background(req):
    if os.path.exists(config.BACKGROUND_FILE):
        os.remove(config.BACKGROUND_FILE)
    return {"settings": storage.update_settings({"background": ""})}


@route("POST", "/api/photos")
def post_photo(req):
    mime, blob = decode_image(req.data.get("data"))
    name = "ph-" + uuid.uuid4().hex[:12] + storage.IMAGE_EXTENSIONS[mime]
    storage.write_bytes(storage.photo_path(name), blob)
    return {"photo": name, "mime": mime}


# --- serwer --------------------------------------------------------------

def static_file(path):
    """Plik z katalogu web; pozostałe adresy (np. /kontrola) to ekrany panelu."""
    if re.match(r"^/(?:js/)?[a-z_]+\.(?:js|css)$", path):
        full = os.path.join(config.WEB_DIR, *path.strip("/").split("/"))
        if not os.path.exists(full):
            raise ApiError(404, "brak pliku")
    else:
        full = os.path.join(config.WEB_DIR, "index.html")
    return Binary(full, STATIC_TYPES[os.path.splitext(full)[1]])


class Handler(BaseHTTPRequestHandler):
    server_version = "TUYA-RPI/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, mime, body):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if not 0 <= length <= MAX_BODY:
            raise ApiError(413, "zbyt duże żądanie")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except ValueError:
            raise ValueError("niepoprawny JSON w treści żądania")
        if not isinstance(data, dict):
            raise ValueError("oczekiwano obiektu JSON")
        return data

    def _check_origin(self):
        """Odrzuca zmiany wysyłane przez strony spoza panelu (CSRF)."""
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc.lower() != (self.headers.get("Host") or "").lower():
            raise ApiError(403, "żądanie z obcej strony zostało odrzucone")

    def _dispatch(self, method):
        parts = urlsplit(self.path)
        if method == "GET" and not parts.path.startswith("/api/"):
            return static_file(parts.path)
        if method != "GET":
            self._check_origin()
        path = parts.path.rstrip("/")
        for route_method, regex, func in ROUTES:
            m = regex.match(path) if route_method == method else None
            if m:
                data = self._read_json() if method == "POST" else {}
                return func(Request([unquote(a) for a in m.groups()], dict(parse_qsl(parts.query)), data))
        raise ApiError(404, "nieznany endpoint")

    def _handle(self, method):
        code = 200
        try:
            result = self._dispatch(method)
            if isinstance(result, Binary):
                with open(result.path, "rb") as f:
                    body = f.read()
                self._send(200, result.mime, body)
                return
            payload = dict(result, ok=True)
        except ApiError as e:
            code, payload = e.code, {"ok": False, "error": str(e)}
        except ValueError as e:
            code, payload = 400, {"ok": False, "error": str(e)}
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as e:
            log.exception("%s %s", method, self.path)
            code, payload = 500, {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}
        try:
            self._send(code, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")


class Server(socketserver.ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
