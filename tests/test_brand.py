"""Homey Pro as a brand: devices and zones as Homey's Web API gives them, through the real manager."""
import copy
import json
import threading
import time

import pytest
from ovos_bus_client.message import Message

from ovos_home_plugin_homey import HomeyBrand, address, build_home, capability_values
from ovos_phal_plugin_home import BrandStorage, HomePlugin


def caps(**values):
    return {k: {"id": k, "value": v} for k, v in values.items()}


ZONES = {"z0": {"id": "z0", "name": "Hjem", "parent": None},
         "z1": {"id": "z1", "name": "Stue", "parent": "z0"},
         "z2": {"id": "z2", "name": "Køkken", "parent": "z0"}}

DEVICES = {
    "d1": {"id": "d1", "name": "Loftlampe", "zone": "z1", "class": "light", "available": True,
           "capabilities": ["onoff", "dim", "light_hue", "light_saturation", "light_temperature", "light_mode"],
           "capabilitiesObj": caps(onoff=True, dim=0.6, light_hue=0.5, light_saturation=1, light_temperature=0.5,
                                   light_mode="temperature")},
    "d2": {"id": "d2", "name": "Kaffemaskine", "zone": "z2", "class": "socket", "available": True,
           "capabilities": ["onoff", "measure_power", "meter_power"],
           "capabilitiesObj": caps(onoff=False, measure_power=0, meter_power=12.4)},
    "d3": {"id": "d3", "name": "Vindue", "zone": "z2", "class": "sensor",
           "capabilities": ["alarm_contact", "measure_battery"],
           "capabilitiesObj": caps(alarm_contact=False, measure_battery=90)},
    "d4": {"id": "d4", "name": "Termostat", "zone": "z1", "class": "thermostat",
           "capabilities": ["target_temperature", "measure_temperature", "thermostat_mode"],
           "capabilitiesObj": {**caps(measure_temperature=21.3, thermostat_mode="heat"),
                               "target_temperature": {"value": 21, "min": 4, "max": 28, "step": 0.5}}},
    "d5": {"id": "d5", "name": "Rullegardin", "zone": "z1", "class": "windowcoverings",
           "capabilities": ["windowcoverings_set", "dim"], "capabilitiesObj": caps(windowcoverings_set=0.3, dim=0.3)},
    "d6": {"id": "d6", "name": "Hoveddør", "zone": "z0", "class": "lock",
           "capabilities": ["locked"], "capabilitiesObj": caps(locked=True)},
    "d7": {"id": "d7", "name": "Lampe i lås", "zone": "z0", "class": "other",
           "capabilities": ["onoff", "locked"], "capabilitiesObj": caps(onoff=True, locked=True)},
}


class FakeHomey:
    def __init__(self, url, key):
        assert (url, key) == ("http://192.168.1.100", "key-123")
        self.devs = copy.deepcopy(DEVICES)
        self.sent = []

    async def devices(self):
        return self.devs

    async def zones(self):
        return ZONES

    async def users(self):
        return {"u1": {"id": "u1", "name": "Mor", "present": True}, "u2": {"id": "u2", "name": "Far", "present": False},
                "u3": {"id": "u3", "name": "Gæst"}}

    async def set(self, did, cap, v, duration_ms=None):
        self.sent.append((did, cap, v, duration_ms))

    async def close(self):
        pass


class Bus:
    def __init__(self):
        self.handlers, self.emitted, self.lock = {}, [], threading.Lock()

    def on(self, t, h):
        self.handlers.setdefault(t, []).append(h)

    def once(self, t, h):
        self.on(t, h)

    def remove(self, t, h):
        pass

    def emit(self, m):
        json.dumps(m.data)
        with self.lock:
            self.emitted.append(m)
        for h in list(self.handlers.get(m.msg_type, [])):
            h(m)

    def last(self, t):
        with self.lock:
            return next((m for m in reversed(self.emitted) if m.msg_type == t), None)


def ask(bus, t, data=None):
    bus.emit(Message(t, data or {}))
    return bus.last(t + ".response").data


def wait(check, seconds=3):
    end = time.time() + seconds
    while not check() and time.time() < end:
        time.sleep(0.02)
    return check()


@pytest.fixture
def home(tmp_path):
    bus = Bus()
    storage = BrandStorage(tmp_path, "homey")
    storage.save({"host": "192.168.1.100", "api_key": "key-123"})
    brand = HomeyBrand({"poll": 0.05}, storage, homey_factory=FakeHomey)
    p = HomePlugin(bus=bus, config={"data_dir": str(tmp_path)}, brands={"homey": brand})
    assert wait(lambda: p.status.get("homey") == "ok")
    yield bus, brand, p
    p.shutdown()


def test_connected_on_the_page(tmp_path):
    assert address("192.168.1.100") == "http://192.168.1.100" and address("https://h.local/") == "https://h.local"
    storage = BrandStorage(tmp_path, "homey")
    brand = HomeyBrand({}, storage)
    assert not brand.paired and brand.settings == {"address": "host", "key": "api_key"}
    storage.set("host", "192.168.1.100")
    assert not brand.paired
    storage.set("api_key", "key-123")
    assert brand.paired and brand.hosts == ["192.168.1.100"]


def test_the_devices():
    home = build_home(DEVICES, ZONES)
    d = {x.name: x for x in home.devices}
    # locks, and anything with a lock, are left out
    assert set(d) == {"Loftlampe", "Kaffemaskine", "Vindue", "Termostat", "Rullegardin"}
    lamp = d["Loftlampe"]
    assert lamp.kind == "light" and lamp.room == "z1"
    assert lamp.state == {"on": True, "brightness": 60, "color_temp": 4250, "color": {"h": 180, "s": 100}}
    assert d["Kaffemaskine"].kind == "outlet" and d["Kaffemaskine"].state == {"on": False, "power": 0.0, "energy": 12.4}
    assert d["Vindue"].capabilities == {"battery": {}, "contact": {}} and d["Vindue"].state == {"open": False, "battery": 90}
    t = d["Termostat"]
    assert t.capabilities["target_temperature"] == {"min": 4, "max": 28, "step": 0.5}
    assert t.state == {"target_temperature": 21.0, "heating": "heat", "temperature": 21.3}
    assert d["Rullegardin"].kind == "blind" and d["Rullegardin"].state == {"position": 30}
    assert {r.name for r in home.rooms} == {"Stue", "Køkken"}


def test_capability_values():
    d = {x.name: x for x in build_home(DEVICES, ZONES).devices}
    lamp = d["Loftlampe"]
    assert capability_values(lamp, {"on": True, "brightness": 30}) == [("onoff", True), ("dim", 0.3)]
    assert capability_values(lamp, {"on": False}) == [("onoff", False)]
    assert capability_values(lamp, {"color_temp": 6500}) == [("light_temperature", 0.0)]
    assert capability_values(lamp, {"color": {"h": 90, "s": 50}}) == [("light_hue", 0.25), ("light_saturation", 0.5)]
    assert capability_values(d["Rullegardin"], {"position": 100}) == [("windowcoverings_set", 1.0)]


def test_through_the_manager(home):
    bus, brand, p = home
    got = {d["name"]: d for d in ask(bus, "ovos.home.get")["devices"]}
    assert got["Loftlampe"]["id"] == "homey:d1" and got["Loftlampe"]["room"] == "home:stue"
    r = ask(bus, "ovos.home.set", {"target": {"devices": ["homey:d1"]}, "set": {"brightness": 20}, "transition_ms": 400})
    assert r["ok"] and brand.homey.sent[-2:] == [("d1", "onoff", True, 400), ("d1", "dim", 0.2, 400)]


def test_changes_are_found(home):
    bus, brand, p = home
    ask(bus, "ovos.home.get")
    brand.homey.devs["d3"]["capabilitiesObj"]["alarm_contact"]["value"] = True
    assert wait(lambda: bus.last("ovos.home.event") is not None)
    ev = bus.last("ovos.home.event").data
    assert (ev["type"], ev["device"], ev["room"]) == ("contact.opened", "homey:d3", "home:køkken")
    brand.homey.devs["d1"]["available"] = False
    assert wait(lambda: bus.last("ovos.home.event").data["type"] == "device.unavailable")
    brand.homey.devs["d1"]["capabilitiesObj"]["onoff"]["value"] = False
    assert wait(lambda: ask(bus, "ovos.home.device.get", {"id": "homey:d1"})["device"]["state"]["on"] is False)


def test_homey_s_users_are_people_home_or_away():
    from ovos_home_plugin_homey import people_of
    people = people_of({"u1": {"id": "u1", "name": "Mor", "present": True}, "u2": {"name": "Far", "present": False},
                        "u3": {"name": "Gæst"}})
    assert [(p.name, p.home) for p in people] == [("Mor", True), ("Far", False)]
