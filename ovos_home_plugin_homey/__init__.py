"""ovos-home-plugin-homey: Homey Pro as one brand of the home.

Homey Pro's devices become part of the one home (ovos-PHAL-plugin-home), with
Homey's zones as rooms. It talks to Homey Pro's local Web API with an API key
(made in the Homey app: Settings → API Keys), in the house – Athom's cloud is
not used. The address and the key go in the form "Connect a brand" on the
control panel's page Home.

Homey's realtime events come over Socket.IO; until that is in, the brand asks
Homey for its devices every few seconds – one small request on the LAN.

Locks, garage doors and alarm systems are never part of the home.
"""
from __future__ import annotations

import asyncio
from typing import Any, Callable, Optional
from urllib.parse import quote, urlparse

from ovos_phal_plugin_home import BrandError, BrandHome, Device, HomeBrand, Result, Room
try:
    from ovos_phal_plugin_home import Person
except ImportError:          # a home older than 0.2.9 knows no people
    Person = None
from ovos_utils.log import LOG

#: Homey device classes that open the house – never part of the home
NEVER_CLASSES = {"lock", "garagedoor", "homealarm"}
#: capabilities that make a device one that opens the house
NEVER_CAPS = {"locked", "garagedoor_closed", "homealarm_state"}
#: Homey class -> kind
KINDS = {"light": "light", "socket": "outlet", "windowcoverings": "blind", "blinds": "blind", "curtain": "blind",
         "sunshade": "blind", "thermostat": "climate", "heater": "climate", "fan": "fan", "airpurifier": "air_purifier",
         "sensor": "sensor", "button": "button", "remote": "button"}
#: measure_* / meter_* capabilities -> the contract's state field
NUMBERS = {"measure_temperature": "temperature", "measure_humidity": "humidity", "measure_luminance": "illuminance",
           "measure_power": "power", "meter_power": "energy", "measure_co2": "co2", "measure_pm25": "pm25",
           "measure_battery": "battery"}
#: alarm_* capabilities -> (state field, capability, events (true, false))
ALARMS = {"alarm_contact": ("open", "contact", ("contact.opened", "contact.closed")),
          "alarm_motion": ("motion", "motion", ("motion.detected", "motion.cleared")),
          "alarm_water": ("leak", "leak", ("leak.detected", "leak.cleared")),
          "alarm_smoke": ("smoke", "smoke", ("smoke.detected", "smoke.cleared"))}
HEATING = {"heat": "heat", "off": "off", "auto": "auto"}
#: Homey's light_temperature 0–1: 0 is the coldest, 1 the warmest
CT_COLD, CT_WARM = 6500, 2000
POLL = 3


def address(text: str) -> str:
    """'192.168.1.100', 'homey.local', a full URL -> Homey's base URL."""
    text = (text or "").strip().rstrip("/")
    if not text:
        return ""
    return text if "://" in text else f"http://{text}"


# ---- Homey's devices -> the contract (pure, tested on their own) ---------------

def value(dev: dict, cap: str) -> Any:
    return ((dev.get("capabilitiesObj") or {}).get(cap) or {}).get("value")


def read_device(dev: dict) -> Optional[tuple[str, dict]]:
    """(kind, capabilities) for one Homey device, or None."""
    caps_h = set(dev.get("capabilities") or [])
    cls = dev.get("virtualClass") or dev.get("class") or ""
    if cls in NEVER_CLASSES or caps_h & NEVER_CAPS:
        return None
    caps: dict[str, dict] = {}
    if "onoff" in caps_h:
        caps["on_off"] = {}
    if "dim" in caps_h and "windowcoverings_set" not in caps_h:
        caps["brightness"] = {}
    if "light_temperature" in caps_h:
        caps["color_temp"] = {"min": CT_WARM, "max": CT_COLD}
    if {"light_hue", "light_saturation"} <= caps_h:
        caps["color"] = {}
    if "windowcoverings_set" in caps_h:
        caps["position"] = {}
    if "target_temperature" in caps_h:
        o = (dev.get("capabilitiesObj") or {}).get("target_temperature") or {}
        caps["target_temperature"] = {"min": o.get("min", 5), "max": o.get("max", 30), "step": o.get("step", 0.5)}
    if "thermostat_mode" in caps_h:
        caps["heating"] = {"modes": ["heat", "off", "auto"]}
    for cap, field in NUMBERS.items():
        if cap in caps_h:
            caps[field] = {}
    for cap, (_, capability, _) in ALARMS.items():
        if cap in caps_h:
            caps[capability] = {}
    if not caps:
        return None
    kind = KINDS.get(cls)
    if kind is None:
        if caps.keys() & {"brightness", "color", "color_temp"}:
            kind = "light"
        elif "position" in caps:
            kind = "blind"
        elif "target_temperature" in caps:
            kind = "climate"
        elif "on_off" in caps:
            kind = "switch"
        else:
            kind = "sensor"
    return kind, caps


def device_state(dev: dict) -> dict:
    """The contract's state fields from a Homey device's capability values."""
    out: dict[str, Any] = {}
    caps_h = set(dev.get("capabilities") or [])
    v = value(dev, "onoff")
    if isinstance(v, bool):
        out["on"] = v
    v = value(dev, "dim")
    if isinstance(v, (int, float)) and "windowcoverings_set" not in caps_h:
        out["brightness"] = int(round(v * 100))
    v = value(dev, "light_temperature")
    if isinstance(v, (int, float)):
        out["color_temp"] = int(round(CT_COLD - (CT_COLD - CT_WARM) * v))
    h, s = value(dev, "light_hue"), value(dev, "light_saturation")
    if isinstance(h, (int, float)) and isinstance(s, (int, float)):
        out["color"] = {"h": round(h * 360), "s": round(s * 100)}
    v = value(dev, "windowcoverings_set")
    if isinstance(v, (int, float)):
        out["position"] = int(round(v * 100))
    v = value(dev, "target_temperature")
    if isinstance(v, (int, float)):
        out["target_temperature"] = round(float(v), 1)
    v = value(dev, "thermostat_mode")
    if v in HEATING:
        out["heating"] = HEATING[v]
    for cap, field in NUMBERS.items():
        v = value(dev, cap)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[field] = int(round(v)) if field == "battery" else round(float(v), 2)
    for cap, (field, _, _) in ALARMS.items():
        v = value(dev, cap)
        if isinstance(v, bool):
            out[field] = v
    return out


def people_of(users: dict) -> list:
    out = []
    for uid, u in (users or {}).items():
        if isinstance(u, dict) and u.get("name") and isinstance(u.get("present"), bool):
            out.append(Person(str(u.get("id") or uid), u["name"], u["present"]))
    return out


def build_home(devices: dict, zones: dict) -> BrandHome:
    rooms: dict[str, Room] = {}
    out = []
    for did, dev in (devices or {}).items():
        got = read_device(dev)
        if not got:
            continue
        kind, caps = got
        zone = (zones or {}).get(dev.get("zone") or "")
        if zone and zone["id"] not in rooms:
            rooms[zone["id"]] = Room(zone["id"], zone.get("name") or zone["id"])
        out.append(Device(dev.get("id") or did, dev.get("name") or did, kind, caps, device_state(dev),
                          zone["id"] if zone else None, dev.get("available", True) is not False))
    return BrandHome(list(rooms.values()), out)


def capability_values(dev: Device, values: dict) -> list[tuple[str, Any]]:
    """(Homey capability, value) pairs for the contract's absolute values on one device."""
    caps = dev.capabilities
    if values.get("on") is False:
        return [("onoff", False)]
    out: list[tuple[str, Any]] = []
    if values.get("on") and "on_off" in caps:
        out.append(("onoff", True))
    if "brightness" in values and "brightness" in caps:
        out.append(("dim", round(values["brightness"] / 100, 3)))
    if "color" in values and "color" in caps:
        out.append(("light_hue", round(values["color"]["h"] / 360, 3)))
        out.append(("light_saturation", round(values["color"]["s"] / 100, 3)))
    if "color_temp" in values and "color_temp" in caps:
        t = (CT_COLD - values["color_temp"]) / (CT_COLD - CT_WARM)
        out.append(("light_temperature", round(max(0.0, min(1.0, t)), 3)))
    if "position" in values and "position" in caps:
        out.append(("windowcoverings_set", round(values["position"] / 100, 3)))
    if "target_temperature" in values and "target_temperature" in caps:
        out.append(("target_temperature", values["target_temperature"]))
    if "heating" in values and "heating" in caps:
        out.append(("thermostat_mode", values["heating"]))
    return out


# ---- talking to Homey ---------------------------------------------------------

class Homey:
    """Homey Pro's local Web API."""

    def __init__(self, url: str, key: str):
        self.url, self.key = url, key
        self._session = None

    async def _request(self, method: str, path: str, **kw):
        import aiohttp
        if self._session is None:
            self._session = aiohttp.ClientSession()
        async with self._session.request(method, f"{self.url}/api/manager/{path}",
                                         headers={"Authorization": f"Bearer {self.key}"},
                                         timeout=aiohttp.ClientTimeout(total=15), ssl=False, **kw) as r:
            if r.status in (401, 403):
                raise BrandError("refused", "Homey refused the API key")
            if r.status >= 400:
                raise BrandError("brand_error", f"Homey answered {r.status} on {path}")
            return await r.json(content_type=None)

    async def devices(self) -> dict:
        return await self._request("GET", "devices/device/") or {}

    async def zones(self) -> dict:
        return await self._request("GET", "zones/zone/") or {}

    async def users(self) -> dict:
        """Homey's users, with whether each is home (its own presence)."""
        return await self._request("GET", "users/user/") or {}

    async def set(self, device_id: str, capability: str, value: Any, duration_ms: Optional[int] = None) -> None:
        body: dict[str, Any] = {"value": value}
        if duration_ms:
            body["opts"] = {"duration": duration_ms}
        await self._request("PUT", f"devices/device/{quote(device_id)}/capability/{quote(capability)}", json=body)

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None


class HomeyBrand(HomeBrand):
    name = "homey"
    display_name = "Homey Pro"
    settings = {"address": "host", "key": "api_key"}

    def __init__(self, config: Optional[dict] = None, storage=None,
                 homey_factory: Optional[Callable[[str, str], Any]] = None):
        super().__init__(config, storage)
        self._factory = homey_factory or Homey
        self.homey = None
        self.home = BrandHome()
        self.zones: dict = {}
        self._task: Optional[asyncio.Task] = None

    @property
    def url(self) -> str:
        return address(self.setting("host"))

    @property
    def paired(self) -> bool:
        return bool(self.url and self.setting("api_key"))

    @property
    def hosts(self) -> list[str]:
        return [urlparse(self.url).hostname] if self.paired else []

    async def start(self) -> None:
        if not self.paired:
            return
        self.homey = self._factory(self.url, self.setting("api_key"))
        self.zones = await self.homey.zones()       # fails here if the address or key is wrong
        self._task = asyncio.get_running_loop().create_task(self._watch())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        if self.homey is not None:
            await self.homey.close()
            self.homey = None

    async def _watch(self) -> None:
        known: Optional[set] = None
        while True:
            try:
                await asyncio.sleep(float(self.config.get("poll", POLL)))
                devices = await self.homey.devices()
            except asyncio.CancelledError:
                return
            except Exception as e:  # noqa: BLE001
                LOG.info(f"homey brand: Homey not answering: {e}")
                continue
            ids = set(devices)
            if known is not None and ids != known:
                self.home_changed()
            known = ids
            if Person is not None and self.home.people:
                present = [p.home for p in await self._people()]
                if present != [p.home for p in self.home.people]:
                    self.home_changed()            # someone came home or left
            self.compare(devices)

    # ---- the home -------------------------------------------------------------

    async def get_home(self) -> BrandHome:
        if self.homey is None:
            raise BrandError("unavailable", "not connected to Homey")
        self.zones = await self.homey.zones()
        self.home = build_home(await self.homey.devices(), self.zones)
        if Person is not None:
            self.home.people = await self._people()
        return self.home

    async def _people(self) -> list:
        """Homey's users, home or away – never where. A key without the users' scope gives none."""
        try:
            users = await self.homey.users()
        except Exception as e:  # noqa: BLE001 - people are a nicety
            LOG.info(f"homey brand: no users ({e})")
            return []
        return people_of(users)

    def _device(self, did: str) -> Optional[Device]:
        return next((d for d in self.home.devices if d.id == did), None)

    def compare(self, devices: dict) -> None:
        """What changed since last time, as updates and events."""
        for did, raw in devices.items():
            dev = self._device(did)
            if dev is None:
                continue
            available = raw.get("available", True) is not False
            if available != dev.available:
                dev.available = available
                self.update(did, available=available)
                self.event("device.available" if available else "device.unavailable", did)
            new = device_state(raw)
            before = dict(dev.state)
            changed = {k: v for k, v in new.items() if before.get(k) != v}
            if not changed:
                continue
            dev.state.update(changed)
            self.update(did, changed)
            for _, (field, _, evs) in ALARMS.items():
                if field in changed and field in before:
                    self.event(evs[0] if changed[field] else evs[1], did)
            if "battery" in changed and changed["battery"] <= 10 and before.get("battery", 100) > 10:
                self.event("battery.low", did, {"battery": changed["battery"]})

    async def set(self, changes, transition_ms=None):
        results = []
        for did, values in changes.items():
            dev = self._device(did)
            if dev is None:
                results.append(Result(did, False, "unknown_device"))
                continue
            pairs = capability_values(dev, values)
            if not pairs:
                results.append(Result(did, False, "not_supported"))
                continue
            try:
                for cap, v in pairs:
                    await self.homey.set(did, cap, v, transition_ms if cap in ("dim", "onoff") else None)
                results.append(Result(did))
            except BrandError as e:
                results.append(Result(did, False, e.code))
            except Exception as e:  # noqa: BLE001
                LOG.error(f"homey brand: {did}: {e}")
                results.append(Result(did, False, "unavailable"))
        return results
