"""Localized messages for Storage Manager services (es/en).

The Home Assistant UI (config flow, options, service labels) is translated
through ``translations/*.json``. Service runtime messages (spoken responses
and errors) live here so they can be selected from ``hass.config.language``
without depending on hassfest-only translation loading.

Supported languages: anything starting with ``es`` -> Spanish; everything else
falls back to English. Missing keys/languages also fall back to English.
"""

from __future__ import annotations

MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "not_configured": "Storage Manager is not configured",
        "search_error": "Error searching for '{name}': HTTP {status}",
        "item_not_found": (
            "No item matching '{name}' exists. "
            "Create it first in Storage Manager."
        ),
        "item_ambiguous": (
            "'{name}' is ambiguous. Candidates: {candidates}. "
            "Use the exact name."
        ),
        "boxes_read_error": "Could not read boxes: HTTP {status}",
        "box_not_found": (
            "There is no box with code '{code}'. "
            "Create it first with storage_manager.create_box."
        ),
        "insufficient_stock": (
            "Not enough units in that box (available: {available})"
        ),
        "conflict_default": "Conflict",
        "movement_conflict": "{message} (available: {available})",
        "movement_rejected": "Movement rejected: HTTP {status} {body}",
        "category_create_failed": "Could not create the category",
        "item_create_failed": (
            "Could not create item '{name}': HTTP {status} {body}"
        ),
        "speech_find_none": "I can't find any item similar to '{query}'.",
        "speech_find_registered": (
            "'{name}' is registered, but it is not in any box."
        ),
        "speech_find_one_box": "You have {phrase} in box {code}.",
        "speech_find_many_boxes": (
            "You have {phrase} distributed: {parts}."
        ),
        "speech_find_many_parts": "{phrase} in {code}",
        "tag_already_assigned": "That tag is already assigned to another box",
        "tag_assign_failed": "Could not assign the tag: HTTP {status}",
        "category_exists": "Category '{name}' already exists",
        "category_create_failed_http": (
            "Could not create the category: HTTP {status}"
        ),
        "tag_nfc_already_assigned": (
            "That NFC tag is already assigned to another box"
        ),
        "box_create_failed": "Could not create the box: HTTP {status}",
        "item_exists": "An equivalent item already exists: {detail}",
        "item_create_http_failed": (
            "Could not create the item: HTTP {status}"
        ),
        "box_read_failed": "Could not read the box: HTTP {status}",
        "speech_quick_add": "Added {phrase} to box {box_code}.",
        "speech_quick_add_created": " I created the item {name}.",
        "speech_quick_add_total": " Now there are {phrase} in the box.",
    },
    "es": {
        "not_configured": "Storage Manager no está configurado",
        "search_error": "Error buscando '{name}': HTTP {status}",
        "item_not_found": (
            "No existe ningún artículo que coincida con '{name}'. "
            "Créalo primero en Storage Manager."
        ),
        "item_ambiguous": (
            "'{name}' es ambiguo. Candidatos: {candidates}. "
            "Usa el nombre exacto."
        ),
        "boxes_read_error": "No se pudo leer las cajas: HTTP {status}",
        "box_not_found": (
            "No hay ninguna caja con código '{code}'. "
            "Créala antes con storage_manager.create_box."
        ),
        "insufficient_stock": (
            "No hay suficientes unidades en esa caja "
            "(disponibles: {available})"
        ),
        "conflict_default": "Conflicto",
        "movement_conflict": "{message} (disponible: {available})",
        "movement_rejected": "Movimiento rechazado: HTTP {status} {body}",
        "category_create_failed": "No se pudo crear la categoría",
        "item_create_failed": (
            "No se pudo crear el artículo '{name}': HTTP {status} {body}"
        ),
        "speech_find_none": "No encuentro ningún artículo parecido a '{query}'.",
        "speech_find_registered": (
            "'{name}' está registrado, pero no está en ninguna caja."
        ),
        "speech_find_one_box": "Tienes {phrase} en la caja {code}.",
        "speech_find_many_boxes": (
            "Tienes {phrase} repartido así: {parts}."
        ),
        "speech_find_many_parts": "{phrase} en {code}",
        "tag_already_assigned": "Ese tag ya está asignado a otra caja",
        "tag_assign_failed": "No se pudo asignar el tag: HTTP {status}",
        "category_exists": "La categoría '{name}' ya existe",
        "category_create_failed_http": (
            "No se pudo crear la categoría: HTTP {status}"
        ),
        "tag_nfc_already_assigned": (
            "Ese tag NFC ya está asignado a otra caja"
        ),
        "box_create_failed": "No se pudo crear la caja: HTTP {status}",
        "item_exists": "Ya existe un artículo equivalente: {detail}",
        "item_create_http_failed": (
            "No se pudo crear el artículo: HTTP {status}"
        ),
        "box_read_failed": "No se pudo leer la caja: HTTP {status}",
        "speech_quick_add": "He añadido {phrase} a la caja {box_code}.",
        "speech_quick_add_created": " He creado el artículo {name}.",
        "speech_quick_add_total": " Ahora hay {phrase} en la caja.",
    },
}


def normalize_language(language: str | None) -> str:
    """Return a supported service language code ('es' or 'en')."""
    if language and language.lower().startswith("es"):
        return "es"
    return "en"


def language_for(hass) -> str:
    """Resolve the service language from the Home Assistant configuration."""
    config = getattr(hass, "config", None)
    return normalize_language(getattr(config, "language", None))


def service_text(lang: str | None, key: str, **values) -> str:
    """Return a localized service message, falling back to English."""
    language = normalize_language(lang)
    template = MESSAGES.get(language, {}).get(key)
    if template is None:
        template = MESSAGES["en"][key]
    return template.format(**values)


# Generic units that should not be spoken out loud ("3 ud de pilas" -> "3 pilas").
_GENERIC_UNITS = {"", "ud", "uds", "unidad", "unidades", "unit", "units"}


def item_phrase(lang: str | None, quantity: int, unit: str | None, name: str) -> str:
    """Build a spoken noun phrase: '3 baterías recargables' / '3 rechargeable batteries'."""
    language = normalize_language(lang)
    unit_text = (unit or "").strip()
    if unit_text.lower() in _GENERIC_UNITS:
        return f"{quantity} {name}"
    joiner = "de" if language == "es" else "of"
    return f"{quantity} {unit_text} {joiner} {name}"
