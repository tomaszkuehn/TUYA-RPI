#!/usr/bin/env python3
"""TUYA-RPI: uruchomienie serwera HTTP i zadań w tle."""
import logging
import os
import signal
import sys
import threading
import time

from panel import VERSION, config, devices, history, monitoring, rules, storage
from panel.http_api import Handler, Server

log = logging.getLogger("tuya-panel")

SCAN_INTERVAL = 300.0
CLEANUP_INTERVAL = 3600.0
COMPACT_INTERVAL = 86400.0


def run_loop(name, step):
    """Powtarza step(), który zwraca czas przerwy w sekundach. Ten sam błąd loguje raz."""
    def loop():
        last_error = None
        while True:
            pause = 5.0
            try:
                pause = step()
                last_error = None
            except Exception as e:
                if repr(e) != last_error:
                    log.exception("błąd w pętli %s", name)
                last_error = repr(e)
            time.sleep(pause)
    thread = threading.Thread(target=loop, name=name)
    thread.daemon = True
    thread.start()


def every(interval, func):
    """Zwraca funkcję, która wywołuje func nie częściej niż co interval sekund."""
    state = {"last": time.time()}

    def tick():
        if time.time() - state["last"] >= interval:
            state["last"] = time.time()
            func()
    return tick


def make_recorder():
    state = {"last": 0.0}

    def step():
        now = time.time()
        # abs(): po skoku zegara próbkowanie ma ruszyć od razu
        if abs(now - state["last"]) >= storage.sample_seconds():
            state["last"] = now
            monitoring.sample_devices()
        left = state["last"] + storage.sample_seconds() - time.time()
        return storage.clamp(left, 0.2, 2.0)  # krótko, żeby zmiana interwału działała od razu
    return step


def make_flusher():
    cleanup = every(CLEANUP_INTERVAL, history.cleanup)
    compact = every(COMPACT_INTERVAL, monitoring.compact)

    def step():
        monitoring.flush()
        history.flush(only_due=True)
        cleanup()
        compact()
        return 30.0
    return step


def rules_step():
    rules.step()
    return 5.0


def ip_monitor_step():
    monitoring.check_step()
    return 2.0


def discovery_step():
    return SCAN_INTERVAL if devices.rediscover_offline() else 30.0


def prepare_data():
    for task in (lambda: history.migrate_legacy(storage.load_devices()), history.cleanup,
                 monitoring.load_history, monitoring.compact):
        try:
            task()
        except Exception:
            log.exception("przygotowanie danych")


def stop(signum, frame):
    # Zwykły wyjątek w wątku głównym: zapis buforów robi blok finally w main().
    raise SystemExit(0)


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    prepare_data()
    server = Server((config.HOST, config.PORT), Handler)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    run_loop("próbkowanie", make_recorder())
    run_loop("zapis", make_flusher())
    run_loop("wyszukiwanie", discovery_step)
    run_loop("monitoring", ip_monitor_step)
    run_loop("akcje", rules_step)
    log.info("TUYA-RPI %s na http://%s:%d (dane: %s)", VERSION, config.HOST, config.PORT, config.DATA_DIR)
    try:
        server.serve_forever()
    finally:
        history.flush()
        monitoring.flush()
        logging.shutdown()
        os._exit(0)


if __name__ == "__main__":
    main()
