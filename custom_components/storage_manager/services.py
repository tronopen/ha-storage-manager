"""Servicios de Storage Manager."""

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
    """Misma normalización que la API: minúsculas, sin acentos, sin espacios dobles."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", text.lower()).strip()


def _coordinator(hass: HomeAssistant) -> StorageManagerCoordinator:
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if coordinator is not None:
            return coordinator
    raise HomeAssistantError("Storage Manager no está configurado")


async def _resolve_item(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    name: str,
) -> int:
    """Busca el artículo por nombre y exige una coincidencia exacta normalizada."""
    query = _norm(name)
    async with session.get(
        f"{coordinator._url}/api/items?q={query}&include_inactive=false",  # noqa: SLF001
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        if response.status != 200:
            raise HomeAssistantError(f"Error buscando '{name}': HTTP {response.status}")
        items = await response.json()

    exact = [item for item in items if item["normalized"] == query]
    if len(exact) == 1:
        return exact[0]["id"]
    if len(items) == 1:
        return items[0]["id"]
    if not items:
        raise HomeAssistantError(
            f"No existe ningún artículo que coincida con '{name}'. Créalo primero en Storage Manager."
        )
    candidatos = ", ".join(item["name"] for item in items[:5])
    raise HomeAssistantError(
        f"'{name}' es ambiguo. Candidatos: {candidatos}. Usa el nombre exacto."
    )


async def _resolve_box(session, coordinator, code: str) -> int:
    """Resuelve el código de caja consultando la API, no la caché del coordinador.

    Así funciona incluso justo después de crear una caja, sin esperar al
    siguiente refresco periódico.
    """
    target = code.upper().strip()
    async with session.get(
        f"{coordinator._url}/api/boxes",  # noqa: SLF001
        params={"include_inactive": "true"},
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        if response.status != 200:
            raise HomeAssistantError(f"No se pudo leer las cajas: HTTP {response.status}")
        boxes = await response.json()

    for box in boxes:
        if box["code"].upper() == target:
            return box["id"]
    raise HomeAssistantError(
        f"No hay ninguna caja con código '{code}'. Créala antes con storage_manager.create_box."
    )


async def _post_movement(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    payload: dict,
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
                        "No hay suficientes unidades en esa caja "
                        f"(disponibles: {detail.get('available_quantity', '?')})"
                    )
                raise HomeAssistantError(
                    f"{detail.get('message', 'Conflicto')} "
                    f"(disponible: {detail.get('available_quantity', '?')})"
                )
            raise HomeAssistantError(str(detail))
        if response.status not in (200, 201):
            raise HomeAssistantError(
                f"Movimiento rechazado: HTTP {response.status} {body}"
            )
        return body


async def _search_items(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    name: str,
) -> list[dict]:
    async with session.get(
        f"{coordinator._url}/api/items",  # noqa: SLF001
        params={"q": name, "include_inactive": "false"},
        headers=coordinator._headers,  # noqa: SLF001
        timeout=TIMEOUT,
    ) as response:
        if response.status != 200:
            raise HomeAssistantError(f"Error buscando '{name}': HTTP {response.status}")
        return await response.json()


async def _ensure_category(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    category: str,
) -> int:
    """Devuelve el id de la categoría, creándola si no existe."""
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
            raise HomeAssistantError("No se pudo crear la categoría")
        return (await response.json())["id"]


async def _ensure_item(
    session: aiohttp.ClientSession,
    coordinator: StorageManagerCoordinator,
    name: str,
    category: str,
    unit: str,
) -> tuple[dict, bool]:
    """Devuelve (item, creado). Si no existe un artículo equivalente, lo crea."""
    wanted = _norm(name)
    items = await _search_items(session, coordinator, name)
    exact = [i for i in items if i["normalized"] == wanted]
    if exact:
        return exact[0], False

    category_id = await _ensure_category(session, coordinator, category)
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
            # Otra petición lo creó entre la búsqueda y el alta.
            items = await _search_items(session, coordinator, name)
            exact = [i for i in items if i["normalized"] == wanted]
            if exact:
                return exact[0], False
        raise HomeAssistantError(
            f"No se pudo crear el artículo '{name}': HTTP {response.status} {body}"
        )


def _find_speech(query: str, results: list[dict]) -> str:
    """Frase corta lista para TTS/Alexa con el resultado más relevante."""
    if not results:
        return f"No encuentro ningún artículo parecido a '{query}'."
    top = next((r for r in results if r["total_quantity"] > 0), results[0])
    name, unit, total = top["name"], top["unit"], top["total_quantity"]
    boxes = top["boxes"]
    if total == 0 or not boxes:
        return f"'{name}' está registrado, pero no está en ninguna caja."
    if len(boxes) == 1:
        box = boxes[0]
        return f"Tienes {box['quantity']} {unit} de {name} en la caja {box['code']}."
    partes = [f"{b['quantity']} {unit} en {b['code']}" for b in boxes]
    return f"Tienes {total} {unit} de {name} repartidas: " + ", ".join(partes) + "."


async def async_setup_services(hass: HomeAssistant) -> None:
    """Registra los servicios una sola vez por instancia."""

    async def handle_add_item(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(session, coordinator, call.data["item_name"])
        box_id = await _resolve_box(session, coordinator, call.data["box_code"])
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
        )
        await coordinator.async_refresh()

    async def handle_remove_item(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(session, coordinator, call.data["item_name"])
        box_id = await _resolve_box(session, coordinator, call.data["box_code"])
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
        )
        await coordinator.async_refresh()

    async def handle_transfer(call: ServiceCall) -> None:
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        item_id = await _resolve_item(session, coordinator, call.data["item_name"])
        from_box = await _resolve_box(session, coordinator, call.data["box_code"])
        to_box = await _resolve_box(session, coordinator, call.data["to_box_code"])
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
        )
        await coordinator.async_refresh()

    async def handle_assign_tag(call: ServiceCall) -> None:
        """Asigna (o borra) el tag NFC de una caja ya existente."""
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        box_id = await _resolve_box(session, coordinator, call.data["box_code"])
        tag = call.data.get("tag_id") or None

        async with session.patch(
            f"{coordinator._url}/api/boxes/{box_id}",  # noqa: SLF001
            json={"nfc_tag": tag},
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            if response.status == 409:
                raise HomeAssistantError(
                    "Ese tag ya está asignado a otra caja"
                )
            if response.status != 200:
                raise HomeAssistantError(
                    f"No se pudo asignar el tag: HTTP {response.status}"
                )
        await coordinator.async_refresh()

    async def handle_create_category(call: ServiceCall) -> dict:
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
                raise HomeAssistantError(f"La categoría '{call.data['name']}' ya existe")
            if response.status != 201:
                raise HomeAssistantError(f"No se pudo crear la categoría: HTTP {response.status}")
        return {"id": body["id"], "name": body["name"]}

    async def handle_create_box(call: ServiceCall) -> dict:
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
                raise HomeAssistantError("Ese tag NFC ya está asignado a otra caja")
            if response.status != 201:
                raise HomeAssistantError(f"No se pudo crear la caja: HTTP {response.status}")
        await coordinator.async_refresh()
        return {"code": body["code"], "id": body["id"], "token": body["token"]}

    async def handle_create_item(call: ServiceCall) -> dict:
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
                    raise HomeAssistantError("No se pudo crear la categoría")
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
                    f"Ya existe un artículo equivalente: {body.get('detail')}"
                )
            if response.status != 201:
                raise HomeAssistantError(f"No se pudo crear el artículo: HTTP {response.status}")
        await coordinator.async_refresh()
        return {"id": body["id"], "name": body["name"], "normalized": body["normalized"]}

    async def handle_get_box(call: ServiceCall) -> dict:
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        box_id = await _resolve_box(session, coordinator, call.data["box_code"])
        async with session.get(
            f"{coordinator._url}/api/boxes/{box_id}/contents",  # noqa: SLF001
            headers=coordinator._headers,  # noqa: SLF001
            timeout=TIMEOUT,
        ) as response:
            if response.status != 200:
                raise HomeAssistantError(
                    f"No se pudo leer la caja: HTTP {response.status}"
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

    async def handle_quick_add(call: ServiceCall) -> dict:
        """Añade unidades a una caja; crea el artículo (y la categoría) si no existen."""
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        box_code = call.data["box_code"].upper().strip()
        item, created = await _ensure_item(
            session,
            coordinator,
            call.data["item_name"],
            call.data["category"],
            call.data["unit"],
        )
        box_id = await _resolve_box(session, coordinator, box_code)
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
        speech = f"Añadidas {qty} {unit} de {name} a la caja {box_code}."
        if created:
            speech += f" He creado el artículo {name}."
        if after is not None:
            speech += f" Ahora hay {after} {unit} en la caja."
        return {
            "box_code": box_code,
            "item_name": name,
            "created_item": created,
            "quantity": qty,
            "box_quantity": after,
            "speech": speech,
        }

    async def handle_find_item(call: ServiceCall) -> dict:
        """Busca un artículo y devuelve en qué cajas está, con una frase lista para voz."""
        coordinator = _coordinator(hass)
        session = coordinator._session  # noqa: SLF001
        items = await _search_items(session, coordinator, call.data["name"])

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
            "speech": _find_speech(call.data["name"], results),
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
        SERVICE_FIND_ITEM,
        SERVICE_QUICK_ADD,
    ):
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)
