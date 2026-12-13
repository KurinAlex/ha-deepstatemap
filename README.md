# ha-deepstatemap

A Home Assistant custom integration that shows the territorial status of the Russian-Ukrainian war from [DeepStateMap](https://deepstatemap.live/): how much of Ukraine is occupied, liberated, or of unknown status. Its data comes from the DeepStateMap API: `/history/public` (every published version of the map) and `/history/{id}/areas` (the area of each map layer in one version).

## Entities

There is one service device, **DeepStateMap**. For every territorial status it has two sensors: the **area** in km² (`area` device class, so you can switch it to another area unit) and the **share** as a percentage of Ukraine's territory (603,628 km²).

| Status | Map layer | Example entity ID |
| --- | --- | --- |
| Occupied after 24.02.2022 | `occupied_after_24_02_2022` | `sensor.deepstatemap_occupied_after_24_02_2022_area` |
| Occupied before 24.02.2022 (Crimea, parts of Donetsk and Luhansk oblasts) | `occupied_to_24_02_2022` | `sensor.deepstatemap_occupied_before_24_02_2022_area` |
| Total occupied (the two above) | both | `sensor.deepstatemap_total_occupied_area` |
| Liberated | `liberated` | `sensor.deepstatemap_liberated_area` |
| Unknown status (grey zone) | `unspecified` | `sensor.deepstatemap_unknown_status_area` |
| Occupied in other countries (Transnistria, Abkhazia, …) | `other_territories` `#ff5252` | `sensor.deepstatemap_occupied_in_other_countries_area` |
| Ukrainian-held in Russia | `other_territories` `#01579b` | `sensor.deepstatemap_ukrainian_held_in_russia_area` |
| Unknown status in Russia | `other_territories` `#bdbdbd` | `sensor.deepstatemap_unknown_status_in_russia_area` |

Each status also has a share sensor, for example `sensor.deepstatemap_liberated_share`. DeepStateMap reports the share of the layers outside Ukraine relative to Ukraine's area as well.

**Last map update** (`sensor.deepstatemap_last_map_update`, a timestamp) shows when the current version of the map was published. Its attributes hold the version ID and DeepStateMap's description of what changed, in Ukrainian and English.

If DeepStateMap adds a map layer that the integration does not know, two sensors for it are added automatically with a generic name, such as `sensor.deepstatemap_other_territories_123456_area`. When a layer is missing from a version of the map, its sensors show 0.

Entity names are translated into English and Ukrainian.

## Update schedule

DeepStateMap updates the map a few times a day, at irregular times. The integration checks for a new version **every 15 minutes**. The version list is requested with its ETag, so a check that finds nothing new is a small `304 Not Modified` response. The areas are requested only when a new version appears. Entity states are written only when the data changes.

If the newest version has no area data yet, the newest version that does is shown.

To refresh on demand, call the `homeassistant.update_entity` action on any of the sensors.

## Historical data

When the integration is set up, it imports every earlier version of the map, back to April 2022, into the long-term statistics of all area and share sensors. Statistics cards therefore cover the whole war right away.

- The import runs in the background after setup and needs the [recorder](https://www.home-assistant.io/integrations/recorder/) (part of `default_config`). Without the recorder, it is skipped.
- Each version is stored at the hour it was published. When several versions were published in the same hour, the last one is used. The current hour and later are left to the recorder, which records them from the sensors as usual.
- The area data of each version is a separate request, about 1,800 in all. The first import therefore takes a few minutes, with 4 requests at a time. The responses are cached in `.storage/deepstatemap.areas` (about 1 MB). If the import is interrupted, for example by a restart or a network error, it resumes from the cache at the next setup.
- The import waits for the recorder to compile the sensors' statistics for the first time, which happens every 5 minutes. The imported values of `change` then continue seamlessly into what the recorder records.
- The import is done once. After that, a restart or reload only checks the database to confirm the history is in place.
- Disabled sensors are skipped. If you enable one later, reload the integration to backfill it. This reads from the cache and makes no new requests.
- If you have changed a sensor's area unit, the history is imported in that unit.
- Removing the integration deletes the cache.

The area and share sensors have the `total` state class. Their statistics keep the value (`state`) and how much it changed (`change`), but not the mean, minimum or maximum. For example, this card shows the change in occupied territory per week:

```yaml
type: statistics-graph
title: Change in occupied territory
entities:
  - sensor.deepstatemap_total_occupied_area
period: week
days_to_show: 365
stat_types:
  - change
chart_type: bar
```

To plot the value itself, use `stat_types: [state]` with `chart_type: line`.

## Installation

### HACS (custom repository)

1. In HACS, open **⋮ → Custom repositories** and add this repository's URL with the category **Integration**.
2. Install **DeepStateMap** and restart Home Assistant.

### Manual

Copy `custom_components/deepstatemap` into `<config>/custom_components/` and restart Home Assistant.

### Setup

Go to **Settings → Devices & services → Add integration** and search for **DeepStateMap**. No configuration is needed, and only one instance can be added.

Requires Home Assistant 2025.11 or newer.

## Development

```bash
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -r requirements_test.txt
.venv/bin/python -m pytest
```
