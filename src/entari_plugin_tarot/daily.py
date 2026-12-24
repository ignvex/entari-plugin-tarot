# cspell:words entari localdata
"""Timezone-aware daily tarot persistence backed by Entari localdata."""

import asyncio
import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from arclet.entari.localdata import local_data

from entari_plugin_tarot.deck import DrawnCard, TarotDeck, draw_single

DEFAULT_TIMEZONE: Final[str] = "Asia/Shanghai"
_DAILY_FILENAME: Final[str] = "daily_tarot.json"
_DAILY_LOCK: Final[asyncio.Lock] = asyncio.Lock()


def resolve_daily_file(store_path: Path | None = None) -> Path:
    """Resolve the ``daily_tarot.json`` path via Entari ``local_data``."""
    if store_path is not None:
        return store_path
    return local_data.get_data_file("tarot", _DAILY_FILENAME)


def resolve_today_str(
    timezone_name: str = DEFAULT_TIMEZONE,
    *,
    now: datetime | None = None,
) -> str:
    """Return ``YYYY-MM-DD`` in the configured IANA timezone.

    Falls back to ``Asia/Shanghai`` if ``timezone_name`` is unrecognized.

    Args:
        timezone_name: IANA timezone identifier such as ``"Asia/Shanghai"``.
        now: Optional reference ``datetime`` for deterministic rollover tests.

    Returns:
        ISO calendar date string ``YYYY-MM-DD``.
    """
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        tz = ZoneInfo(DEFAULT_TIMEZONE)
    if now is None:
        return datetime.now(tz).date().isoformat()
    if now.tzinfo is None:
        return now.replace(tzinfo=tz).date().isoformat()
    return now.astimezone(tz).date().isoformat()


def _write_payload_sync(
    path: Path,
    today: str,
    records: Mapping[str, dict[str, object]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"date": today, "records": dict(records)}
    serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(serialized, encoding="utf-8")
    tmp_path.replace(path)


def _read_or_rollover_sync(
    path: Path,
    today: str,
) -> dict[str, dict[str, object]]:
    if not path.is_file():
        return {}
    try:
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _write_payload_sync(path, today, {})
        return {}
    if not isinstance(loaded, dict) or loaded.get("date") != today:
        _write_payload_sync(path, today, {})
        return {}
    raw_records = loaded.get("records")
    if not isinstance(raw_records, dict):
        _write_payload_sync(path, today, {})
        return {}
    clean: dict[str, dict[str, object]] = {}
    for key, val in raw_records.items():
        if isinstance(key, str) and isinstance(val, dict):
            clean[key] = val
    return clean


def _decode_record(
    deck: TarotDeck,
    entry: Mapping[str, object] | None,
) -> DrawnCard | None:
    if entry is None:
        return None
    card_id = entry.get("card_id")
    is_reversed = entry.get("is_reversed")
    if (
        isinstance(card_id, int)
        and not isinstance(card_id, bool)
        and isinstance(is_reversed, bool)
        and card_id in deck.by_id
    ):
        return DrawnCard(card=deck.by_id[card_id], is_reversed=is_reversed)
    return None


async def read_daily_record(
    deck: TarotDeck,
    *,
    platform: str,
    user_id: str,
    timezone_name: str = DEFAULT_TIMEZONE,
    store_path: Path | None = None,
    now: datetime | None = None,
) -> DrawnCard | None:
    """Read a user's cached daily draw, auto-clearing disk records on new days.

    Args:
        deck: Loaded ``TarotDeck``.
        platform: Satori platform name.
        user_id: Platform-scoped user identifier.
        timezone_name: IANA timezone used to compute today's date string.
        store_path: Optional override path for ``daily_tarot.json``.
        now: Optional reference timestamp for testing cross-day rollover.

    Returns:
        Cached ``DrawnCard`` for today, or ``None`` if not yet drawn today.
    """
    path = resolve_daily_file(store_path)
    today = resolve_today_str(timezone_name, now=now)
    user_key = f"{platform}:{user_id}"
    async with _DAILY_LOCK:
        records = await asyncio.to_thread(_read_or_rollover_sync, path, today)
        return _decode_record(deck, records.get(user_key))


async def get_or_draw_daily(
    deck: TarotDeck,
    *,
    platform: str,
    user_id: str,
    timezone_name: str = DEFAULT_TIMEZONE,
    major_only: bool = False,
    store_path: Path | None = None,
    now: datetime | None = None,
) -> tuple[DrawnCard, str]:
    """Return today's cached daily draw or draw freshly via CSPRNG and persist.

    Automatically clears stale records when the calendar date in
    ``timezone_name`` advances past the date stored in ``daily_tarot.json``.

    Args:
        deck: Loaded ``TarotDeck``.
        platform: Satori platform name.
        user_id: Platform-scoped user identifier.
        timezone_name: IANA timezone used to compute today's date string.
        major_only: Restrict fresh draws to the 22 Major Arcana when ``True``.
        store_path: Optional override path for ``daily_tarot.json``.
        now: Optional reference timestamp for testing cross-day rollover.

    Returns:
        Tuple of ``(drawn_card, today_iso_date)``.
    """
    path = resolve_daily_file(store_path)
    today = resolve_today_str(timezone_name, now=now)
    user_key = f"{platform}:{user_id}"
    async with _DAILY_LOCK:
        records = await asyncio.to_thread(_read_or_rollover_sync, path, today)
        if cached := _decode_record(deck, records.get(user_key)):
            return cached, today
        drawn = draw_single(deck, major_only=major_only)
        records[user_key] = {
            "card_id": drawn.card.card_id,
            "is_reversed": drawn.is_reversed,
        }
        await asyncio.to_thread(_write_payload_sync, path, today, records)
        return drawn, today


async def reset_daily_record(
    *,
    platform: str,
    user_id: str,
    timezone_name: str = DEFAULT_TIMEZONE,
    store_path: Path | None = None,
    now: datetime | None = None,
) -> bool:
    """Remove a user's daily fortune entry from ``daily_tarot.json`` on disk.

    Also performs cross-day cleanup if the stored file belongs to a past date.

    Args:
        platform: Satori platform name.
        user_id: Target user identifier whose record should be removed.
        timezone_name: IANA timezone used to compute today's date string.
        store_path: Optional override path for ``daily_tarot.json``.
        now: Optional reference timestamp for testing cross-day rollover.

    Returns:
        ``True`` if an existing record for today was deleted, else ``False``.
    """
    path = resolve_daily_file(store_path)
    today = resolve_today_str(timezone_name, now=now)
    user_key = f"{platform}:{user_id}"
    async with _DAILY_LOCK:
        records = await asyncio.to_thread(_read_or_rollover_sync, path, today)
        existed = records.pop(user_key, None) is not None
        await asyncio.to_thread(_write_payload_sync, path, today, records)
        return existed
