# <img src='https://raw.githubusercontent.com/emkay-voice/ovos-home-plugin-homey/main/icon.png' card_color='#00B8E0' width='50' height='50' style='vertical-align:bottom'/> ovos-home-plugin-homey

[Homey Pro](https://homey.app) as one brand of the one home for OpenVoiceOS, [ovos-PHAL-plugin-home](https://github.com/emkay-voice/ovos-PHAL-plugin-home): Homey's lights, sockets, blinds, thermostats and sensors, with Homey's zones as rooms.

Made for [Emkay](https://emkay.ai), and works on any OVOS with the home plugin.

**All in the house.** Homey Pro's own local Web API, with an API key – Athom's cloud is not used.

## Connecting

1. In the Homey app: **Settings → API Keys → New API Key**, with the rights to see and control devices and zones.
2. On the control panel's page **Home**, in the form **Connect a brand**: choose Homey Pro, fill in Homey's address (`192.168.1.100`) and the API key as the key.

The key is then kept in the house, not in `mycroft.conf`.

## Without the control panel

The settings are in `~/.config/mycroft/mycroft.conf`, under `PHAL` → `ovos-PHAL-plugin-home` → `brands` → `homey`:

| Setting | Default | What it does |
|---|---|---|
| `host` | not set | Homey's address |
| `api_key` | not set | The API key from the Homey app |
| `poll` | `3` | Seconds between asking Homey what changed |
| `enabled` | `true` | The brand itself. `false` turns it off |

For example, a Homey Pro:

```json
{
  "PHAL": {
    "ovos-PHAL-plugin-home": {
      "brands": {
        "homey": {
          "host": "192.168.1.100",
          "api_key": "YOUR-API-KEY"
        }
      }
    }
  }
}
```

If `mycroft.conf` already has a `PHAL` part, put this inside it. Restart OpenVoiceOS afterwards.

What is in the file wins over what was filled in on the page.

## What comes along

| Homey | The home |
|---|---|
| zones | rooms, merged with other brands' rooms of the same name |
| `onoff`, `dim` | on/off, brightness |
| `light_hue`, `light_saturation`, `light_temperature` | colour and warmth |
| `windowcoverings_set` | position |
| `target_temperature`, `thermostat_mode` | the temperature to heat to, heat/auto/off |
| `measure_*`, `meter_power` | temperature, humidity, light, power, energy, CO2, PM2.5, battery |
| `alarm_contact`, `alarm_motion`, `alarm_water`, `alarm_smoke` | open/closed, movement, leak, smoke – with events |
| available | when a device goes away and comes back |
| users | the people, home or away (Homey's own presence) – never where. Needs an API key that may read users |

**Never:** locks, garage doors and alarm systems, and any device with a lock in it. Opening the house by voice is left to Homey itself.

## Changes

Homey sends its changes over Socket.IO. Until that is in, the brand asks Homey for its devices every three seconds – one small request on the LAN – so a door that opens is said within a few seconds.

## Tested

Against devices and zones as Homey's Web API gives them, in the tests – not yet against a Homey of our own. Reports from real Homeys are very welcome in the issues.

## Questions and ideas

Ask, share an idea or show what you made in [Smart home](https://github.com/orgs/emkay-voice/discussions/categories/smart-home) in Emkay's discussions – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-home-plugin-homey/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen.

The Homey logo is a trademark of Athom B.V. It is shown only to say what this plugin works with, taken from [Home Assistant's brands](https://github.com/home-assistant/brands); this plugin is not made or endorsed by them.
