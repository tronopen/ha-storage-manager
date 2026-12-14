# Storage Manager — Home Assistant integration

Custom integration for [Storage Manager](https://github.com/tronopen/storage-manager),
a small self-hosted API to keep track of household boxes (what is in each box,
how many units and where it moved). Boxes can be labelled with an NFC tag; the
tag is optional and can be assigned at any time.

This integration is the daily interface: sensors with the current inventory and
services to create boxes/items, add or remove stock, transfer between boxes and
assign or clear a box's NFC tag. No separate mobile app is needed: a
`tag_scanned` automation opens the right box on your phone.

## Requirements

- Home Assistant 2025.1 or newer.
- A running Storage Manager backend. The API can live on another machine or on
  the same host as Home Assistant (Docker Compose included in the backend repo):

  ```bash
  git clone https://github.com/tronopen/storage-manager.git
  cd storage-manager
  cp .env.example .env   # set POSTGRES_PASSWORD (and API_TOKEN if you want one)
  docker compose up -d --build
  ```

## Installation

### Marketplace (recommended)

Marketplace is the add-on store built into Home Assistant since 2026.11
(previously HACS).

1. Open **Settings → Marketplace** and use the menu → **Custom repositories**
   (older releases: HACS → menu → Custom repositories).
2. Add `https://github.com/tronopen/ha-storage-manager` as an **Integration**.
3. Install **Storage Manager** and restart Home Assistant.

### Manual

Copy `custom_components/storage_manager` into your Home Assistant
`/config/custom_components/` directory and restart.

## Configuration

**Settings → Devices & services → Add integration → Storage Manager**.

| Field | Description |
| --- | --- |
| API URL | Base URL of the backend, e.g. `http://localhost:8000` (default) or `http://storage-manager.lan:8000` |
| API token | Optional. Must match `API_TOKEN` in the backend `.env`; sent as `X-API-Key` |
| Web URL | Optional public URL of the web UI, e.g. `https://storage.example.com`. Used to build box links in responses; defaults to the API URL |
| Scan interval | Seconds between refreshes (default 60) |

## Sensors

| Entity | Meaning |
| --- | --- |
| `sensor.storage_manager_cajas` | Active boxes. Attributes: `boxes` (code → description), `tags` (tag id → code) and `contents` (per-box items and totals) |
| `sensor.storage_manager_articulos` | Active items |
| `sensor.storage_manager_movimientos_hoy` | Movements recorded today |
| `sensor.storage_manager_ultimo_movimiento` | Timestamp of the latest movement |
| `sensor.storage_manager_cajas_sin_nfc` | Active boxes without an NFC tag |

## Services

| Service | Fields | Purpose |
| --- | --- | --- |
| `storage_manager.create_box` | `description`, `location`, `capacity_note`, `nfc_tag` | Creates an empty box and returns its code (`CAJ-001`) |
| `storage_manager.create_item` | `name`, `category` (created if missing), `unit`, `description` | Creates an item. `unit` is the unit of measure (`ud`, `m`, `kg`, `l`, `par`), not a quantity |
| `storage_manager.create_category` | `name` | Creates a category |
| `storage_manager.add_item` | `box_code`, `item_name`, `quantity` | Adds stock to a box |
| `storage_manager.remove_item` | `box_code`, `item_name`, `quantity` | Removes stock from a box |
| `storage_manager.transfer` | `box_code`, `item_name`, `quantity`, `to_box_code` | Moves stock between boxes |
| `storage_manager.assign_tag` | `box_code`, `tag_id` | Assigns an NFC tag; omit `tag_id` to clear it |
| `storage_manager.get_box` | `box_code` | Returns the box contents (enable *Return response*) |
| `storage_manager.get_box_by_tag` | `tag_id` | Resolves a box by its NFC tag id and returns `found`, `box`, `items`, `summary`, `speech` and `url` (*Return response*) |
| `storage_manager.find_item` | `name`, `limit` | Finds an item and returns the boxes holding it plus a spoken sentence (*Return response*) |
| `storage_manager.quick_add` | `box_code`, `item_name`, `quantity`, `category`, `unit` | Adds units to a box, creating the item and category if missing; returns a spoken sentence (*Return response*) |

`create_box`, `create_item`, `create_category`, `get_box`, `get_box_by_tag`, `find_item` and `quick_add` return data, so
tick **Return response** in the action UI or use `return_response: true` when
calling them from an automation.

Service responses and errors follow the Home Assistant language: Spanish when
it starts with `es`, otherwise English (also the fallback).

## NFC tags

1. Write the tag with its UID only, **no NDEF URL**. The Home Assistant
   companion app only fires `tag_scanned` for tags without a registered URI.
2. Scan the tag with the app; its id appears under **Settings → Tags**.
3. Assign it with `storage_manager.assign_tag` (or pass `nfc_tag` when creating
   the box).
4. Load `examples/tag_scanned.yaml` and point the notification action at the
   Storage dashboard (`/storage-manager/cajas`).

### Open a box by tag with a notification

`storage_manager.get_box_by_tag` resolves the scanned tag through the API and
returns everything needed for a phone notification (`speech` and `url`). Set
the optional **Web URL** field to your public web address so the link opens
`https://<your-web>/web/boxes/<box_id>`; without it the API URL is used.
The same automation works on Android and iPhone (the companion app accepts
`data.url` on both):

```yaml
alias: "Storage Manager: abrir caja al leer NFC"
triggers:
  - trigger: tag
actions:
  - action: storage_manager.get_box_by_tag
    data:
      tag_id: "{{ trigger.tag_id }}"
    response_variable: box_info
  - choose:
      - conditions:
          - condition: template
            value_template: "{{ box_info.found }}"
        sequence:
          - action: notify.mobile_app_xxx
            data:
              title: "{{ box_info.box.code }} · {{ box_info.box.name }}"
              message: "{{ box_info.speech }}"
              data:
                url: "{{ box_info.url }}"
    default:
      - action: notify.mobile_app_xxx
        data:
          title: "Tag sin asignar"
          message: "{{ box_info.speech }}"
mode: single
```

`examples/dashboard_storage.yaml` contains a minimal Lovelace view: the full
inventory rendered from the sensor attributes, two text helpers and `+1` / `−1`
buttons.

## Notes

- A box works without a tag: you can always address it by its `code`.
- Removing more units than the box holds is rejected; the API returns 409 and
  stock is left untouched.
- Box deletion is a soft delete (`active=false`); the movement history stays.

## License

[GNU General Public License v3.0](LICENSE) — free to use, modify and share.
Derivative works must be distributed under the same license.
