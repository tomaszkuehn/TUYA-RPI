"""Ścieżki i parametry ze zmiennych środowiskowych."""
import os


def _env_number(name, default, minimum, cast=float):
    try:
        value = cast(float(os.environ.get(name, default)))
    except (ValueError, OverflowError):
        value = cast(default)
    return max(cast(minimum), value)


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(BASE_DIR, "web")
DATA_DIR = os.environ.get("TUYA_DATA_DIR", os.path.join(BASE_DIR, "data"))

DEVICES_FILE = os.path.join(DATA_DIR, "devices.json")
MONITORS_FILE = os.path.join(DATA_DIR, "monitors.json")
MODULES_FILE = os.path.join(DATA_DIR, "modules.json")
ACTIONS_FILE = os.path.join(DATA_DIR, "actions.json")
SCREENS_FILE = os.path.join(DATA_DIR, "screens.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
OFFSETS_FILE = os.path.join(DATA_DIR, "energy_offsets.json")  # format do 0.6.x, tylko do migracji
ENERGY_FILE = os.path.join(DATA_DIR, "energy.json")
MONITOR_HIST_FILE = os.path.join(DATA_DIR, "monitor_history.jsonl")
HISTORY_DIR = os.path.join(DATA_DIR, "history")
BACKGROUND_FILE = os.path.join(DATA_DIR, "background.img")
PHOTOS_DIR = os.path.join(DATA_DIR, "photos")
HEATING_FILE = os.environ.get("TUYA_HEATING_FILE", "/var/www/html/temp.json")

HOST = os.environ.get("TUYA_PANEL_HOST", "0.0.0.0")
PORT = _env_number("TUYA_PANEL_PORT", 8090, 0, int)
SAMPLE_SECONDS = _env_number("TUYA_SAMPLE_SECONDS", 60, 5, int)
HISTORY_DAYS = _env_number("TUYA_HISTORY_DAYS", 7, 1)
FLUSH_INTERVAL = _env_number("TUYA_FLUSH_SECONDS", 900, 10)
FLUSH_BYTES = _env_number("TUYA_FLUSH_BYTES", 8192, 256, int)
MONITOR_HIST_DAYS = 7
