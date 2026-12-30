import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

DATA = tempfile.mkdtemp(prefix="tuya-test-")
os.environ["TUYA_DATA_DIR"] = DATA
os.environ["TUYA_HEATING_FILE"] = os.path.join(DATA, "temp.json")

from panel import config, devices, history, modules, monitoring, rules, storage  # noqa: E402
from panel.http_api import Handler, Server  # noqa: E402
from tests.fake_device import FakeDevice  # noqa: E402


def tearDownModule():
    shutil.rmtree(DATA, ignore_errors=True)


class PanelCase(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(DATA, ignore_errors=True)
        os.makedirs(DATA)
        self.forget_memory()

    def forget_memory(self):
        """Symuluje restart usługi."""
        for store in (history._cache, history._buffer, history._buffer_bytes, history._last_flush, history._energy,
                      devices._cache, devices._last_good, devices._online, monitoring._state, monitoring._hist,
                      rules._conditions, rules._fired_at, rules._pending):
            store.clear()
        del monitoring._hist_buffer[:]
        monitoring._next_cycle = 0.0

    def add_device(self, dev_id="dev1", **extra):
        dev = {"id": dev_id, "name": dev_id, "ip": "127.0.0.1", "key": "k" * 16, "version": "3.3", "dp": "1"}
        dev.update(extra)
        storage.save_devices([dev])
        return dev


def state(power, on=True):
    return {"online": True, "on": on, "dps": {"1": on, "19": power * 10},
            "energy": {"power_w": power, "voltage_v": 230.0, "current_a": 0.4}}


class EnergyTest(PanelCase):
    def run_days(self, start, days, power=100.0, step=60):
        with mock.patch.object(history.time, "time") as now:
            for ts in range(int(start), int(start + days * 86400) + 1, step):
                now.return_value = ts
                history.record("dev1", state(power))
            return history.energy_kwh("dev1", power)

    def test_counter_keeps_growing_past_retention(self):
        self.assertAlmostEqual(self.run_days(1700000000, 10), 24.0, places=2)
        self.assertLessEqual(len(history._cache["dev1"]), 7 * 1440 + 1)

    def test_counter_survives_restart_and_crash(self):
        self.run_days(1700000000, 1)
        history.flush()
        os.remove(config.ENERGY_FILE)  # licznik niezapisany: odtwarza go historia
        self.forget_memory()
        with mock.patch.object(history.time, "time", return_value=1700000000 + 86400):
            self.assertAlmostEqual(history.energy_kwh("dev1"), 2.4, places=2)
            history._save_counters(["dev1"])
            self.forget_memory()
            self.assertAlmostEqual(history.energy_kwh("dev1"), 2.4, places=2)

    def test_reset(self):
        self.run_days(1700000000, 1)
        with mock.patch.object(history.time, "time", return_value=1700086400):
            history.reset_energy("dev1")
            self.assertEqual(history.energy_kwh("dev1"), 0.0)
        self.forget_memory()
        self.assertAlmostEqual(self.run_days(1700086460, 1), 2.4, places=1)

    def test_migration_from_old_offset_file(self):
        self.run_days(1700000000, 2)
        history.flush()
        os.remove(config.ENERGY_FILE)
        storage.write_json(config.OFFSETS_FILE, {"dev1": {"offset_wh": 99999, "reset_at": 1700086400}})
        self.forget_memory()
        with mock.patch.object(history.time, "time", return_value=1700000000 + 2 * 86400):
            self.assertAlmostEqual(history.energy_kwh("dev1"), 2.4, places=2)

    def test_stale_state_is_not_recorded(self):
        history.record("dev1", dict(state(100.0), stale=True))
        self.assertEqual(history.get("dev1"), [])

    def test_samples_are_written_to_daily_files(self):
        self.run_days(time.time() - 7200, 1 / 24.0)
        history.flush()
        before = history.get("dev1")
        self.forget_memory()
        self.assertEqual(history.get("dev1"), before)
        self.assertEqual(history.get("dev"), [])

    def test_payload(self):
        self.run_days(time.time() - 7200, 1 / 12.0)
        data = history.payload("dev1", "1")
        self.assertAlmostEqual(data["energy_range"]["kwh"], 0.1, places=2)
        self.assertAlmostEqual(sum(v for _, v in data["energy_hourly"]), 0.2, places=2)
        self.assertAlmostEqual(sum(v for _, v in data["hourly"]), 7200, delta=65)
        self.assertEqual(len(data["energy_range"]["buckets"]), 24)
        json.dumps(data, allow_nan=False)


class DeviceConfigTest(PanelCase):
    def test_edit_keeps_monitoring_flags(self):
        self.add_device(monitor_ip=False, monitor_data=False, monitor_enabled=False)
        modules.save({"type": "tuya", "name": "nowa", "config": {
            "id": "dev1", "name": "nowa", "ip": "127.0.0.1", "key": "k" * 16, "version": "3.3"}})
        storage.save_devices(storage.parse_import('[{"id":"dev1","key":"abc","ip":"1.2.3.4"}]'))
        dev = storage.load_devices()[0]
        self.assertEqual(dev["ip"], "1.2.3.4")
        self.assertEqual([dev[k] for k in storage.MONITOR_FLAGS], [False] * 3)

    def test_new_device_is_monitored(self):
        self.add_device()
        self.assertTrue(storage.load_devices()[0]["monitor_enabled"])

    def test_new_module_is_not_assigned_to_screen(self):
        modules.load_screens()
        self.add_device()
        modules.load()
        self.assertEqual(modules.load_screens()[0]["modules"], [])

    def test_deleted_module_stays_deleted(self):
        self.add_device()
        self.assertTrue(modules.delete("tuya:dev1"))
        self.assertNotIn("tuya:dev1", [m["id"] for m in modules.load()])
        modules.save({"type": "tuya", "config": self.add_device()})
        self.assertIn("tuya:dev1", [m["id"] for m in modules.load()])

    def test_screens_get_unique_slugs(self):
        for name in ("Łazienka", "łazienka", "Kontrola"):
            modules.save_screen({"name": name})
        self.assertEqual([s["slug"] for s in modules.load_screens()],
                         ["kontrola", "lazienka", "lazienka-2", "kontrola-2"])

    def test_offline_device_is_not_queried_on_every_refresh(self):
        self.add_device()
        with mock.patch.object(devices, "_client", side_effect=OSError("brak")) as client, \
                mock.patch.object(devices.time, "sleep"):
            dev = storage.load_devices()[0]
            for _ in range(5):
                self.assertFalse(devices.query(dev)["online"])
        self.assertEqual(client.call_count, 2)


class MonitoringTest(PanelCase):
    def test_compact_removes_expired_entries(self):
        now = int(time.time())
        with open(config.MONITOR_HIST_FILE, "w") as f:
            f.write(monitoring._encode("a", "ip", now - 30 * 86400, 1, 5))
            f.write("uszkodzona linia\n")
            f.write(monitoring._encode("a", "ip", now - 60, 1, 5.0))
        monitoring.load_history()
        monitoring.record("a", "ip", False)
        monitoring.compact()
        with open(config.MONITOR_HIST_FILE) as f:
            self.assertEqual(len(f.readlines()), 2)
        monitoring.flush()
        self.forget_memory()
        monitoring.load_history()
        avail, latency = monitoring.statistics("a", "ip")
        self.assertEqual((avail["checks"], avail["pct"], latency["avg_ms"]), (2, 50, 5.0))

    def test_failure_needs_retry_and_stays_visible(self):
        storage.write_json(config.MONITORS_FILE, [storage.normalize_monitor({"id": "m", "ip": "10.0.0.1"})])
        clock = [1000000.0]

        def check():
            monitoring.check_step()
            return monitoring.ip_state("mon:m")["ip_state"]
        with mock.patch.object(monitoring.time, "time", side_effect=lambda: clock[0]), \
                mock.patch.object(monitoring, "ping_probe", return_value=(False, 1, "x")) as probe:
            self.assertEqual(check(), "retry")
            clock[0] += 31
            self.assertEqual(check(), "fail")
            clock[0] += 300
            self.assertEqual(check(), "fail")
            self.assertEqual(len(monitoring.problems()), 1)
            probe.return_value = (True, 1.0, "")
            clock[0] += 31
            self.assertEqual(check(), "ok")

    def test_address_cannot_be_a_ping_option(self):
        with self.assertRaises(ValueError):
            storage.normalize_monitor({"ip": "-f"})


class RulesTest(PanelCase):
    def fire(self, trigger, states):
        """Zwraca numery odczytów, przy których reguła zadziałała."""
        self.add_device()
        rules.save({"id": "r", "name": "r", "trigger": dict(trigger, type="state", module_id="tuya:dev1"),
                    "actions": [{"module_id": "tuya:dev1", "action": "on"}]})
        fired = []
        for i, st in enumerate(states):
            with mock.patch.object(modules, "states", return_value={"tuya:dev1": st}), \
                    mock.patch.object(rules, "run_operations", side_effect=lambda *a: fired.append(i)):
                rules.step()
        return fired

    def test_no_action_on_start_or_when_device_goes_offline(self):
        off, on = {"online": True, "on": False}, {"online": True, "on": True}
        offline = {"online": False, "on": None}
        self.assertEqual(self.fire({"field": "on", "op": "falsy"}, [off, on, offline, on, off, offline, off]), [4])

    def test_offline_itself_can_trigger(self):
        self.assertEqual(self.fire({"field": "online", "op": "eq", "value": "false"},
                                   [{"online": True}, {"online": False}, {"online": False}]), [1])

    def test_ip_recheck_does_not_retrigger(self):
        states = [{"ip_state": s} for s in ("ok", "retry", "fail", "retry", "fail", "ok", "fail")]
        self.assertEqual(self.fire({"field": "ip_state", "op": "eq", "value": "fail"}, states), [2, 6])

    def test_time_rule_fires_once_per_minute(self):
        self.add_device()
        rules.save({"name": "t", "trigger": {"type": "time", "at": time.strftime("%H:%M")},
                    "actions": [{"module_id": "tuya:dev1", "action": "on"}]})
        now = time.time()
        with mock.patch.object(rules, "run_operations") as run, \
                mock.patch.object(rules.time, "time", return_value=now), \
                mock.patch.object(rules.modules, "states") as read:
            rules.step()
            rules.step()
        self.assertEqual(run.call_count, 1)
        self.assertFalse(read.called)

    def test_delayed_action(self):
        self.add_device()
        rules.save({"id": "r", "name": "r", "trigger": {"type": "time", "at": "00:00"}, "delay_seconds": 10,
                    "actions": [{"module_id": "tuya:dev1", "action": "on"}]})
        with mock.patch.object(rules, "run_operations") as run:
            rules._trigger_rule(rules.load()[0], [], time.time() - 5)
            rules.step()
            self.assertFalse(run.called)
            rules._pending["r"] = (time.time() - 1, rules._pending["r"][1])
            rules.step()
            self.assertEqual(run.call_count, 1)


class ApiTest(PanelCase):
    def setUp(self):
        PanelCase.setUp(self)
        self.server = Server(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, method, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            res = urllib.request.urlopen(req, timeout=20)
        except urllib.error.HTTPError as e:
            res = e
        with res:
            raw = res.read()
            self.headers = res.headers
        return res.getcode(), json.loads(raw.decode("utf-8")) if path.startswith("/api/") else raw

    def test_control_and_reset(self):
        fake = FakeDevice()
        try:
            self.call("POST", "/api/devices", fake.config())
            code, data = self.call("POST", "/api/devices/dev1/toggle")
            self.assertEqual((code, data["result"]["on"], fake.dps["1"]), (200, False, False))
            tile = [m for m in self.call("GET", "/api/modules")[1]["modules"] if m["id"] == "tuya:dev1"][0]
            self.assertEqual((tile["state"]["on"], tile["state"]["power_w"]), (False, 100.0))
            self.assertEqual(self.call("POST", "/api/devices/dev1/reset-energy")[1]["energy_kwh"], 0.0)
            self.assertEqual(len(self.call("GET", "/api/devices/dev1/history?hours=1")[1]["samples"]) > 0, True)
        finally:
            fake.close()

    def test_every_read_endpoint(self):
        self.call("POST", "/api/monitors", {"id": "m", "ip": "10.0.0.1", "method": "tcp", "port": 80})
        for path in ("health", "devices", "status", "settings", "heating", "monitor", "monitors", "problems",
                     "modules", "actions", "screens"):
            code, data = self.call("GET", "/api/" + path)
            self.assertEqual((code, data["ok"]), (200, True), path)

    def test_errors(self):
        self.assertEqual(self.call("GET", "/api/nic")[0], 404)
        self.assertEqual(self.call("POST", "/api/devices", {"id": "x"})[0], 400)
        self.assertEqual(self.call("DELETE", "/api/devices/x")[0], 404)
        self.assertEqual(self.call("DELETE", "/api/screens/screen-control")[0], 400)
        self.assertEqual(self.call("GET", "/api/photos/..%2Fdevices.json")[0], 404)

    def test_foreign_page_is_rejected(self):
        self.assertEqual(self.call("POST", "/api/settings", {"theme": "light"}, {"Origin": "http://zla.example"})[0], 403)
        self.assertEqual(self.call("POST", "/api/settings", {"theme": "light"}, {"Origin": self.base})[0], 200)
        self.assertIsNone(self.headers.get("Access-Control-Allow-Origin"))

    def test_settings_validation(self):
        self.assertEqual(self.call("POST", "/api/settings", {"sample_seconds": 1})[0], 400)
        self.assertEqual(self.call("POST", "/api/settings", {"sample_seconds": 30})[1]["settings"]["sample_seconds"], 30)

    def test_pages_and_assets(self):
        page = self.call("GET", "/kontrola")[1].decode("utf-8")
        self.assertIn("<!DOCTYPE html>", page)
        for asset in ("/app.css", "/js/common.js"):
            self.assertIn(asset, page)
            self.assertEqual(self.call("GET", asset)[0], 200)


if __name__ == "__main__":
    unittest.main()
