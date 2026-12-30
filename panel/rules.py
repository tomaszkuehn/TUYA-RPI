"""Akcje automatyczne: wyzwalacz (stan modułu albo czas) i sterowanie modułami Tuya."""
import logging
import operator
import re
import threading
import time

from . import config, devices, modules, storage
from .storage import find_by_id, flag, text

log = logging.getLogger(__name__)

COMPARISONS = {"gt": operator.gt, "lt": operator.lt, "ge": operator.ge, "le": operator.le}
OPERATORS = ("eq", "ne", "truthy", "falsy") + tuple(COMPARISONS)
OPERATIONS = ("on", "off", "toggle")
TRANSIENT_IP_STATES = ("pending", "retry")

_lock = threading.Lock()
_conditions = {}  # id reguły -> ostatni znany wynik warunku
_fired_at = {}    # id reguły -> minuta ostatniego uruchomienia czasowego
_pending = {}     # id reguły -> (termin, akcje)


# --- walidacja i zapis ---------------------------------------------------

def parse_value(v):
    if not isinstance(v, str):
        return v
    s = v.strip().lower()
    if s in ("true", "on", "tak", "yes"):
        return True
    if s in ("false", "off", "nie", "no"):
        return False
    try:
        return float(s)
    except ValueError:
        return v.strip()


def _normalize_trigger(raw):
    trig = raw.get("trigger") if isinstance(raw.get("trigger"), dict) else {}

    def field(name, flat_name=None):
        return trig[name] if name in trig else raw.get(flat_name or name)

    kind = (text(field("type", "trigger_type")) or "state").lower()
    if kind == "state":
        module_id = text(field("module_id", "source_module_id"))
        if not module_id:
            raise ValueError("wybierz moduł źródłowy")
        op = (text(field("op")) or "eq").lower()
        if op not in OPERATORS:
            raise ValueError("nieznany operator warunku")
        return {"type": "state", "module_id": module_id, "field": text(field("field")) or "on",
                "op": op, "value": parse_value(field("value"))}
    if kind == "time":
        at = text(field("at"))
        if not re.match(r"^([01][0-9]|2[0-3]):[0-5][0-9]$", at):
            raise ValueError("podaj godzinę w formacie HH:MM")
        days = field("days")
        days = sorted(set(int(d) for d in days if str(d) in tuple("0123456"))) if isinstance(days, list) else []
        return {"type": "time", "at": at, "days": days or list(range(7))}
    raise ValueError("typ wyzwalacza musi być state lub time")


def _normalize_operations(raw):
    items = raw.get("actions") if isinstance(raw.get("actions"), list) else []
    if not items and raw.get("target_module_id"):
        items = [{"module_id": raw.get("target_module_id"), "action": raw.get("action")}]
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        module_id = text(item.get("module_id"))
        action = (text(item.get("action")) or "toggle").lower()
        if not module_id or action not in OPERATIONS:
            raise ValueError("akcja musi mieć module_id oraz action on/off/toggle")
        out.append({"module_id": module_id, "action": action})
    if not out:
        raise ValueError("dodaj co najmniej jedną akcję")
    return out


def normalize(raw):
    name = text(raw.get("name"))[:80]
    if not name:
        raise ValueError("podaj nazwę akcji")
    trigger = _normalize_trigger(raw)
    operations = _normalize_operations(raw)
    mods = modules.load()
    if trigger["type"] == "state" and not find_by_id(mods, trigger["module_id"]):
        raise ValueError("nie ma modułu źródłowego")
    for item in operations:
        target = find_by_id(mods, item["module_id"])
        if not target:
            raise ValueError("nie ma modułu docelowego")
        if target.get("type") != "tuya":
            raise ValueError("akcja może sterować tylko modułem Tuya")
    try:
        delay = int(round(float(raw.get("delay_seconds", 0))))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("opóźnienie delay_seconds musi być liczbą sekund")
    if not 0 <= delay <= 86400:
        raise ValueError("opóźnienie musi być w zakresie 0..86400 s")
    return {
        "id": storage.make_id(raw.get("id"), "act-", "akcji"), "name": name,
        "enabled": flag(raw.get("enabled")), "trigger": trigger, "actions": operations, "delay_seconds": delay,
    }


def load():
    return storage.read_json(config.ACTIONS_FILE, [])


def save(raw):
    rule = normalize(raw)
    updated = storage.upsert_in_file(config.ACTIONS_FILE, rule)
    with _lock:
        _conditions.pop(rule["id"], None)
        _pending.pop(rule["id"], None)
    return rule, updated


# --- wykonywanie ---------------------------------------------------------

def compare(actual, op, expected):
    if op == "truthy":
        return bool(actual)
    if op == "falsy":
        return not actual
    if op == "eq":
        return actual == expected
    if op == "ne":
        return actual != expected
    try:
        return COMPARISONS[op](float(actual), float(expected))
    except (KeyError, TypeError, ValueError):
        return False


def evaluate(trigger, state):
    """Wynik warunku albo None, gdy stan źródła jest chwilowo nieznany."""
    field = trigger.get("field")
    value = state.get(field)
    if value is None:
        return None
    if state.get("online") is False and field not in ("online", "problem", "ip_ok", "ip_state", "ip_ms",
                                                      "sample_ok", "method"):
        return None  # urządzenie offline: ostatni odczyt nie jest aktualnym stanem
    if field == "ip_state" and value in TRANSIENT_IP_STATES and trigger.get("value") != value:
        return None
    return compare(value, trigger.get("op") or "eq", trigger.get("value"))


def became_true(rule_id, result):
    """Reguła działa tylko na przejście fałsz -> prawda; pierwszy odczyt jest punktem odniesienia."""
    if result is None:
        return False
    with _lock:
        previous = _conditions.get(rule_id)
        _conditions[rule_id] = result
    return result and previous is False


def run_operations(operations, mods):
    for item in operations:
        target = find_by_id(mods, item.get("module_id"))
        if not target or not target.get("enabled", True):
            log.warning("akcja: brak aktywnego modułu %s", item.get("module_id"))
            continue
        dev = find_by_id(storage.load_devices(), (target.get("config") or {}).get("device_id"))
        try:
            if dev:
                devices.control(dev, item.get("action") or "toggle")
        except Exception as e:
            log.warning("akcja na %s nie powiodła się: %s", item.get("module_id"), e)


def _trigger_rule(rule, mods, now):
    operations = rule.get("actions") or []
    delay = float(rule.get("delay_seconds") or 0)
    if delay > 0:
        with _lock:
            _pending[rule["id"]] = (now + delay, operations)
    else:
        run_operations(operations, mods)


def _time_matches(rule, now):
    trig = rule["trigger"]
    lt = time.localtime(now)
    if time.strftime("%H:%M", lt) != trig.get("at") or lt.tm_wday not in (trig.get("days") or range(7)):
        return False
    minute = time.strftime("%Y-%m-%d %H:%M", lt)
    with _lock:
        if _fired_at.get(rule["id"]) == minute:
            return False
        _fired_at[rule["id"]] = minute
    return True


def step():
    """Jeden obrót pętli akcji."""
    rules = [r for r in load() if r.get("id") and r.get("enabled", True)]
    active = set(r["id"] for r in rules)
    now = time.time()
    with _lock:
        for store in (_conditions, _pending, _fired_at):
            for rule_id in list(store):
                if rule_id not in active:
                    del store[rule_id]
        due = [rule_id for rule_id, (when, _) in _pending.items() if when <= now]
        due = [_pending.pop(rule_id)[1] for rule_id in due]
    if not rules:
        return
    mods = modules.load()
    for operations in due:
        run_operations(operations, mods)

    by_state = [r for r in rules if (r.get("trigger") or {}).get("type") == "state"]
    for rule in rules:
        if (rule.get("trigger") or {}).get("type") == "time" and _time_matches(rule, now):
            _trigger_rule(rule, mods, now)
    wanted = set(r["trigger"].get("module_id") for r in by_state)
    sources = [m for m in mods if m["id"] in wanted and m.get("enabled", True)]
    states = modules.states(sources) if sources else {}
    for rule in by_state:
        state = states.get(rule["trigger"].get("module_id"))
        if state is None:
            with _lock:
                _conditions.pop(rule["id"], None)
        elif became_true(rule["id"], evaluate(rule["trigger"], state)):
            _trigger_rule(rule, mods, now)
