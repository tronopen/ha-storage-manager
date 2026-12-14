"""Storage Manager services."""

from __future__ import annotations

import logging
import re
import unicodedata

import aiohttp
import voluptuous as vol

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .coordinator import StorageManagerCoordinator
from .strings_services import (
    box_speech,
    box_summary,
    item_phrase,
    language_for,
    service_text,
)

_LOGGER = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=15)

SERVICE_ADD_ITEM = "add_item"
SERVICE_REMOVE_ITEM = "remove_item"
SERVICE_TRANSFER = "transfer"
SERVICE_ASSIGN_TAG = "assign_tag"
SERVICE_CREATE_BOX = "create_box"
SERVICE_CREATE_ITEM = "create_item"
SERVICE_CREATE_CATEGORY = "create_category"
SERVICE_GET_BOX = "get_box"
SERVICE_GET_BOX_BY_TAG = "get_box_by_tag"
SERVICE_FIND_ITEM = "find_item"
SERVICE_QUICK_ADD = "quick_add"

BASE_SCHEMA = {
    vol.Required("item_name"): cv.string,
    vol.Required("box_code"): cv.string,
    vol.Optional("quantity", default=1): vol.All(vol.Coerce(int), vol.Range(min=1)),
}

ADD_REMOVE_SCHEMA = vol.Schema(BASE_SCHEMA)
TRANSFER_SCHEMA = vol.Schema({**BASE_SCHEMA, vol.Required("to_box_code"): cv.string})
ASSIGN_TAG_SCHEMA = vol.Schema(
    {
        vol.Required("box_code"): cv.string,
        vol.Optional("tag_id"): cv.string,
    }
)
CREATE_BOX_SCHEMA = vol.Schema(
    {
        vol.Required("description"): cv.string,
        vol.Optional("location"): cv.string,
        vol.Optional("capacity_note"): cv.string,
        vol.Optional("nfc_tag"): cv.string,
    }
)
CREATE_ITEM_SCHEMA = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("category", default="General"): cv.string,
        vol.Optional("unit", default="ud"): cv.string,
        vol.Optional("description"): cv.string,
    }
)
CREATE_CATEGORY_SCHEMA = vol.Schema({vol.Required("name"): cv.string})
GET_BOX_SCHEMA = vol.Schema({vol.Required("box_code"): cv.string})
GET_BOX_BY_TAG_SCHEMA = vol.Schema({vol.Required("tag_id"): cv.string})
FIND_ITEM_SCHEMA = vol.Schema(
    {
        vol.Required("name"): cv.string,
        vol.Optional("limit", default=5): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=20)
        ),
    }
)
QUICK_ADD_SCHEMA = vol.Schema(
    {
        vol.Required("box_code"): cv.string,
        vol.Required("item_name"): cv.string,
        vol.Optional("quantity", default=1): vol.All(
            vol.Coerce(int), vol.Range(min=1)
        ),
        vol.Optional("category", default="General"): cv.string,
        vol.Optional("unit", default="ud"): cv.string,
    }
)


def _norm(text: str) -> str:
    """Use the same normalization as the API: lowercase, no accents, single spaces."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower()).strip()


def _coordinator(hass: HomeAssistant) -> StorageManagerCoordinator:
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is not None:
            return coordinator
    raise HomeAssistantError(service_text(language_for(hass), "not_configured"))


async def _resolve_item(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    name: str,
    lang: str,
) -> int:
    """Look up an item by name and require one normalized exact match."""
    query = _norm(name)
    async with session.get(
        f"{coordinator._url}/api/items?q={query}&include_inactive=false",  # noqa: SLF001
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        if response.status != 200:
            raise HomeAssistantError(
                service_text(lang, "search_error", name=name, status=response.status)
            )
        items = await response.json()

    exact = [item for item in items if item["normalized"] == query]
    if len(exact) == 1:
        return exact[0]["id"]
    if len(items) == 1:
        return items[0]["id"]
    if not items:
        raise HomeAssistantError(service_text(lang, "item_not_found", name=name))
    candidates = ", ".join(item["name"] for item in items[:5])
    raise HomeAssistantError(
        service_text(lang, "item_ambiguous", name=name, candidates=candidates)
    )


async def _resolve_box(
    session,
    coordinator: StorageManagerCoordinator,
    code: str,
    lang: str,
) -> int:
    """Resolve a box code through the API instead of the coordinator cache.

    This works right after creating a box, without waiting for the next
    periodic refresh.
    """
    target = code.upper().strip()
    async with session.get(
        f"{coordinator._url}/api/boxes",  # noqa: SLF001
        params={"include_inactive": "true"},
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        if response.status != 200:
            raise HomeAssistantError(
                service_text(lang, "boxes_read_error", status=response.status)
            )
        boxes = await response.json()

    for box in boxes:
        if box["code"].upper() == target:
            return box["id"]
    raise HomeAssistantError(service_text(lang, "box_not_found", code=code))


async def _post_movement(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    payload: dict,
    lang: str,
) -> dict:
    async with session.post(
        f"{coordinator._url}/api/movements",  # noqa: SLF001
        json=payload,
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        body = await response.json()
        if response.status == 409:
            detail = body.get("detail")
            if isinstance(detail, dict):
                if detail.get("message") == "Insufficient stock in source box.":
                    raise HomeAssistantError(
                        service_text(
                            lang,
                            "insufficient_stock",
                            available=detail.get("available_quantity", "?"),
                        )
                    )
                raise HomeAssistantError(
                    service_text(
                        lang,
                        "movement_conflict",
                        message=detail.get(
                            "message", service_text(lang, "conflict_default")
                        ),
                        available=detail.get("available_quantity", "?"),
                    )
                )
            raise HomeAssistantError(str(detail))
        if response.status not in (200, 201):
            raise HomeAssistantError(
                service_text(
                    lang,
                    "movement_rejected",
                    status=response.status,
                    body=body,
                )
            )
        return body


async def _search_items(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    name: str,
    lang: str,
) -> list[dict]:
    async with session.get(
        f"{coordinator._url}/api/items",  # noqa: SLF001
        params={"q": name, "include_inactive": "false"},
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        if response.status != 200:
            raise HomeAssistantError(
                service_text(lang, "search_error", name=name, status=response.status)
            )
        return await response.json()


async def _ensure_category(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    category: str,
    lang: str,
) -> int:
    """Return the category id, creating the category if it does not exist."""
    wanted = _norm(category)
    async with session.get(
        f"{coordinator._url}/api/categories",  # noqa: SLF001
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        categories = await response.json()
    match = next((c for c in categories if _norm(c["name"]) == wanted), None)
    if match:
        return match["id"]
    async with session.post(
        f"{coordinator._url}/api/categories",  # noqa: SLF001
        json={"name": category},
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        if response.status != 201:
            raise HomeAssistantError(
                service_text(lang, "category_create_failed")
            )
        return (await response.json())["id"]


async def _ensure_item(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    name: str,
    category: str,
    unit: str,
    lang: str,
) -> tuple[dict, bool]:
    """Return (item, created). Create an equivalent item if it does not exist."""
    wanted = _norm(name)
    items = await _search_items(session, coordinator, name, lang)
    exact = [i for i in items if i["normalized"] == wanted]
    if exact:
        return exact[0], False

    category_id = await _ensure_category(session, coordinator, category, lang)
    async with session.post(
        f"{coordinator._url}/api/items",  # noqa: SLF001
        json={"name": name, "category_id": category_id, "unit": unit},
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        body = await response.json()
        if response.status == 201:
            return body, True
        if response.status == 409:
            # Another request created it between the search and the insert.
            items = await _search_items(session, coordinator, name, lang)
            exact = [i for i in items if i["normalized"] == wanted]
            if exact:
                return exact[0], False
        raise HomeAssistantError(
            service_text(
                lang,
                "item_create_failed",
                name=name,
                status=response.status,
                body=body,
            )
        )


def _find_speech(query: str, results: list[dict], lang: str) -> str:
    """Short TTS/Alexa-ready sentence with the most relevant result."""
    if not results:
        return service_text(lang, "speech_find_none", query=query)
    top = next((r for r in results if r["total_quantity"] > 0), results[0])
    name, unit, total = top["name"], top["unit"], top["total_quantity"]
    boxes = top["boxes"]
    if total == 0 or not boxes:
        return service_text(lang, "speech_find_registered", name=name)
    if len(boxes) == 1:
        box = boxes[0]
        return service_text(
            lang,
            "speech_find_one_box",
            phrase=item_phrase(lang, box["quantity"], unit, name),
            code=box["code"],
        )
    parts = [
        service_text(
            lang,
            "speech_find_many_parts",
            phrase=item_phrase(lang, b["quantity"], unit, name),
            code=b["code"],
        )
        for b in boxes
    ]
    return service_text(
        lang,
        "speech_find_many_boxes",
        phrase=item_phrase(lang, total, unit, name),
        parts=", ".join(parts),
    )


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register the services once per Home Assistant instance."""

    async def handle_add_item(call: ServiceCall) -> None:
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(
            session, coordinator, call.data["item_name"], lang
        )
        box_id = await _resolve_box(session, coordinator, call.data["box_code"], lang)
        await _post_movement(
            session,
            coordinator,
            {
                "item_id": item_id,
                "movement_type": "ADD",
                "quantity": call.data["quantity"],
                "destination_box_id": box_id,
                "source": "HA",
            },
            lang,
        )
        await coordinator.async_refresh()

    async def handle_remove_item(call: ServiceCall) -> None:
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(
            session, coordinator, call.data["item_name"], lang
        )
        box_id = await _resolve_box(session, coordinator, call.data["box_code"], lang)
        await _post_movement(
            session,
            coordinator,
            {
                "item_id": item_id,
                "movement_type": "REMOVE",
                "quantity": call.data["quantity"],
                "source_box_id": box_id,
                "source": "HA",
            },
            lang,
        )
        await coordinator.async_refresh()

    async def handle_transfer(call: ServiceCall) -> None:
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(
            session, coordinator, call.data["item_name"], lang
        )
        from_box = await _resolve_box(
            session, coordinator, call.data["box_code"], lang
        )
        to_box = await _resolve_box(
            session, coordinator, call.data["to_box_code"], lang
        )
        await _post_movement(
            session,
            coordinator,
            {
                "item_id": item_id,
                "movement_type": "TRANSFER",
                "quantity": call.data["quantity"],
                "source_box_id": from_box,
                "destination_box_id": to_box,
                "source": "HA",
            },
            lang,
        )
        await coordinator.async_refresh()

    async def handle_assign_tag(call: ServiceCall) -> None:
        """Assign (or clear) the NFC tag of an existing box."""
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        box_id = await _resolve_box(session, coordinator, call.data["box_code"], lang)
        tag = call.data.get("tag_id") or None

        async with session.patch(
            f"{coordinator._url}/api/boxes/{box_id}",  # noqa: SLF001
            json={"nfc_tag": tag},
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            if response.status == 409:
                raise HomeAssistantError(
                    service_text(lang, "tag_already_assigned")
                )
            if response.status != 200:
                raise HomeAssistantError(
                    service_text(lang, "tag_assign_failed", status=response.status)
                )
        await coordinator.async_refresh()

    async def handle_create_category(call: ServiceCall) -> dict:
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        async with session.post(
            f"{coordinator._url}/api/categories",  # noqa: SLF001
            json={"name": call.data["name"]},
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            body = await response.json()
            if response.status == 409:
                raise HomeAssistantError(
                    service_text(lang, "category_exists", name=call.data["name"])
                )
            if response.status != 201:
                raise HomeAssistantError(
                    service_text(
                        lang, "category_create_failed_http", status=response.status
                    )
                )
        return {"id": body["id"], "name": body["name"]}

    async def handle_create_box(call: ServiceCall) -> dict:
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        payload = {
            key: call.data[key]
            for key in ("description", "location", "capacity_note", "nfc_tag")
            if call.data.get(key)
        }
        async with session.post(
            f"{coordinator._url}/api/boxes",  # noqa: SLF001
            json=payload,
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            body = await response.json()
            if response.status == 409:
                raise HomeAssistantError(
                    service_text(lang, "tag_nfc_already_assigned")
                )
            if response.status != 201:
                raise HomeAssistantError(
                    service_text(lang, "box_create_failed", status=response.status)
                )
        await coordinator.async_refresh()
        return {"code": body["code"], "id": body["id"], "token": body["token"]}

    async def handle_create_item(call: ServiceCall) -> dict:
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        category = call.data["category"]

        async with session.get(
            f"{coordinator._url}/api/categories",  # noqa: SLF001
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            categories = await response.json()
        match = next(
            (c for c in categories if c["name"].lower() == category.lower()), None
        )
        if match:
            category_id = match["id"]
        else:
            async with session.post(
                f"{coordinator._url}/api/categories",  # noqa: SLF001
                json={"name": category},
                headers=coordinator._headers,  # noqa: SLF001
                timeout=TIMEOUT,
            ) as response:
                if response.status != 201:
                    raise HomeAssistantError(
                        service_text(lang, "category_create_failed")
                    )
                category_id = (await response.json())["id"]

        payload = {
            "name": call.data["name"],
            "category_id": category_id,
            "unit": call.data["unit"],
        }
        if call.data.get("description"):
            payload["description"] = call.data["description"]

        async with session.post(
            f"{coordinator._url}/api/items",  # noqa: SLF001
            json=payload,
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            body = await response.json()
            if response.status == 409:
                raise HomeAssistantError(
                    service_text(
                        lang, "item_exists", detail=body.get("detail")
                    )
                )
            if response.status != 201:
                raise HomeAssistantError(
                    service_text(
                        lang, "item_create_http_failed", status=response.status
                    )
                )
        await coordinator.async_refresh()
        return {"id": body["id"], "name": body["name"], "normalized": body["normalized"]}

    async def handle_get_box(call: ServiceCall) -> dict:
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        box_id = await _resolve_box(session, coordinator, call.data["box_code"], lang)
        async with session.get(
            f"{coordinator._url}/api/boxes/{box_id}/contents",  # noqa: SLF001
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            if response.status != 200:
                raise HomeAssistantError(
                    service_text(lang, "box_read_failed", status=response.status)
                )
            body = await response.json()
        return {
            "code": body["box"]["code"],
            "description": body["box"].get("description"),
            "total_units": body["total_units"],
            "items": [
                {"name": row["name"], "quantity": row["quantity"], "unit": row["unit"]}
                for row in body["items"]
            ],
        }

    async def handle_get_box_by_tag(call: ServiceCall) -> dict:
        """Resolve a box from its NFC tag id and return its contents."""
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        tag_id = call.data["tag_id"]
        try:
            async with session.get(
                f"{coordinator._url}/api/boxes/by-nfc-tag/{tag_id}",  # noqa: SLF001
                headers=coordinator._headers,  # noqa: SLF001
                timeout=TIMEOUT,
            ) as response:
                if response.status == 404:
                    return {
                        "found": False,
                        "tag_id": tag_id,
                        "box": None,
                        "items": [],
                        "summary": "",
                        "speech": service_text(
                            lang, "tag_box_not_found", tag_id=tag_id
                        ),
                        "url": "",
                    }
                if response.status != 200:
                    raise HomeAssistantError(
                        service_text(
                            lang, "tag_box_read_failed", status=response.status
                        )
                    )
                body = await response.json()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise HomeAssistantError(
                service_text(lang, "tag_box_read_error", error=err)
            ) from err

        raw_box = body["box"]
        box_data = {
            "id": raw_box["id"],
            "code": raw_box["code"],
            "name": raw_box.get("name")
            or raw_box.get("description")
            or raw_box["code"],
            "location": raw_box.get("location"),
        }
        items = [
            {
                "name": row["name"],
                "quantity": row["quantity"],
                "unit": row["unit"],
            }
            for row in body.get("items", [])
        ]
        base_url = coordinator._web_url or coordinator._url  # noqa: SLF001
        return {
            "found": True,
            "tag_id": tag_id,
            "box": box_data,
            "items": items,
            "summary": box_summary(lang, box_data, items),
            "speech": box_speech(lang, box_data, items),
            "url": f"{base_url}/web/boxes/{box_data['id']}",
        }

    async def handle_quick_add(call: ServiceCall) -> dict:
        """Add units to a box; create the item (and category) if missing."""
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        box_code = call.data["box_code"].upper().strip()
        item, created = await _ensure_item(
            session,
            coordinator,
            call.data["item_name"],
            call.data["category"],
            call.data["unit"],
            lang,
        )
        box_id = await _resolve_box(session, coordinator, box_code, lang)
        movement = await _post_movement(
            session,
            coordinator,
            {
                "item_id": item["id"],
                "movement_type": "ADD",
                "quantity": call.data["quantity"],
                "destination_box_id": box_id,
                "source": "HA",
            },
            lang,
        )
        await coordinator.async_refresh()

        qty = call.data["quantity"]
        unit = call.data["unit"]
        name = item["name"]
        after = next(
            (
                b["quantity"]
                for b in movement.get("affected_boxes", [])
                if b["code"] == box_code
            ),
            None,
        )
        speech = service_text(
            lang,
            "speech_quick_add",
            phrase=item_phrase(lang, qty, unit, name),
            box_code=box_code,
        )
        if created:
            speech += service_text(lang, "speech_quick_add_created", name=name)
        if after is not None:
            speech += service_text(
                lang,
                "speech_quick_add_total",
                phrase=item_phrase(lang, after, unit, name),
            )
        return {
            "box_code": box_code,
            "item_name": name,
            "created_item": created,
            "quantity": qty,
            "box_quantity": after,
            "speech": speech,
        }

    async def handle_find_item(call: ServiceCall) -> dict:
        """Search an item and return which boxes hold it plus a spoken sentence."""
        lang = language_for(hass)
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        items = await _search_items(session, coordinator, call.data["name"], lang)

        results = []
        for item in items[: call.data["limit"]]:
            async with session.get(
                f"{coordinator._url}/api/items/{item['id']}",  # noqa: SLF001
                headers=coordinator._headers,  # noqa: SLF001
                timeout=TIMEOUT,
            ) as response:
                if response.status != 200:
                    continue
                detail = await response.json()
            results.append(
                {
                    "id": detail["id"],
                    "name": detail["name"],
                    "unit": detail["unit"],
                    "total_quantity": detail["total_quantity"],
                    "boxes": [
                        {
                            "code": b["code"],
                            "description": b.get("description"),
                            "quantity": b["quantity"],
                        }
                        for b in detail["boxes"]
                        if b["quantity"] > 0
                    ],
                }
            )
        return {
            "found": bool(results),
            "speech": _find_speech(call.data["name"], results, lang),
            "results": results,
        }

    hass.services.async_register(
        DOMAIN, SERVICE_ADD_ITEM, handle_add_item, schema=ADD_REMOVE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_REMOVE_ITEM, handle_remove_item, schema=ADD_REMOVE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_TRANSFER, handle_transfer, schema=TRANSFER_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, SERVICE_ASSIGN_TAG, handle_assign_tag, schema=ASSIGN_TAG_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CREATE_BOX,
        handle_create_box,
        schema=CREATE_BOX_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CREATE_ITEM,
        handle_create_item,
        schema=CREATE_ITEM_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CREATE_CATEGORY,
        handle_create_category,
        schema=CREATE_CATEGORY_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_BOX,
        handle_get_box,
        schema=GET_BOX_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_BOX_BY_TAG,
        handle_get_box_by_tag,
        schema=GET_BOX_BY_TAG_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_FIND_ITEM,
        handle_find_item,
        schema=FIND_ITEM_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_QUICK_ADD,
        handle_quick_add,
        schema=QUICK_ADD_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


async def async_unload_services(hass: HomeAssistant) -> None:
    for service in (
        SERVICE_ADD_ITEM,
        SERVICE_REMOVE_ITEM,
        SERVICE_TRANSFER,
        SERVICE_ASSIGN_TAG,
        SERVICE_CREATE_BOX,
        SERVICE_CREATE_ITEM,
        SERVICE_CREATE_CATEGORY,
        SERVICE_GET_BOX,
        SERVICE_GET_BOX_BY_TAG,
        SERVICE_FIND_ITEM,
        SERVICE_QUICK_ADD,
    ):
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)
