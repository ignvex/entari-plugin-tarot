# cspell:words Arcana entari lanczos localdata subsampling webp
"""Startup low-resolution WebP thumbnail pre-compression and memory cache."""

import asyncio
import functools
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Final, Literal, TypeAlias

from arclet.entari.localdata import local_data
from PIL import Image as PILImage

from entari_plugin_tarot.deck import (
    TarotCard,
    TarotDeck,
    resolve_card_image_path,
)

CardTier: TypeAlias = Literal["single", "spread"]

TIER_SPECS: Final[dict[CardTier, tuple[tuple[int, int], int]]] = {
    "single": ((336, 672), 90),
    "spread": ((228, 456), 90),
}
_CACHE_DIR_NAME: Final[str] = "thumbs_v5"
_DEFAULT_TIERS: Final[tuple[CardTier, ...]] = ("single", "spread")


@dataclass(frozen=True, slots=True)
class WarmupStats:
    """Summary metrics recorded after pre-warming deck card thumbnails."""

    total_items: int
    memory_hits: int
    disk_hits: int
    generated: int
    elapsed_seconds: float


@dataclass(slots=True)
class _ThumbnailCacheState:
    entries: dict[tuple[Path, CardTier, bool, int], bytes] = field(
        default_factory=dict
    )
    last_stats: WarmupStats | None = None


_state = _ThumbnailCacheState()


def resolve_thumb_cache_dir(cache_dir: Path | None = None) -> Path:
    """Resolve the persistent disk cache directory for low-res thumbnails."""
    if cache_dir is not None:
        return cache_dir
    return local_data.get_cache_dir("tarot") / _CACHE_DIR_NAME


def _thumb_spec(tier: CardTier) -> tuple[tuple[int, int], int]:
    return TIER_SPECS[tier]


def _disk_cache_path(
    cache_dir: Path,
    *,
    card_id: int,
    tier: CardTier,
    is_reversed: bool,
    source_path: Path,
    quality: int,
) -> Path:
    stat = source_path.stat()
    orient = "rev" if is_reversed else "up"
    name = (
        f"{card_id:02d}_{tier}_{orient}"
        f"_{stat.st_mtime_ns}_{stat.st_size}_q{quality}.webp"
    )
    return cache_dir / name


def _encode_thumbnail_bytes(
    source_path: Path,
    *,
    size: tuple[int, int],
    is_reversed: bool,
    quality: int,
) -> bytes:
    with PILImage.open(source_path) as src:
        mode = "RGBA" if src.mode in ("RGBA", "LA", "PA") else "RGB"
        converted = src.convert(mode)
        resized = converted.resize(size, PILImage.Resampling.LANCZOS)
        target = (
            resized.transpose(PILImage.Transpose.ROTATE_180)
            if is_reversed
            else resized
        )
        buf = BytesIO()
        target.save(buf, format="WEBP", quality=quality, method=4)
        return buf.getvalue()


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = f".{path.name}.{os.getpid()}.tmp"
    tmp_path = path.with_name(tmp_name)
    tmp_path.write_bytes(data)
    tmp_path.replace(path)


def _load_or_build_sync(
    source_path: Path,
    *,
    card_id: int,
    tier: CardTier,
    is_reversed: bool,
    cache_dir: Path,
) -> tuple[bytes, Literal["memory", "disk", "generated"]]:
    size, quality = _thumb_spec(tier)
    mem_key = (source_path, tier, is_reversed, quality)
    if cached := _state.entries.get(mem_key):
        return cached, "memory"

    disk_path = _disk_cache_path(
        cache_dir,
        card_id=card_id,
        tier=tier,
        is_reversed=is_reversed,
        source_path=source_path,
        quality=quality,
    )
    if disk_path.is_file():
        data = disk_path.read_bytes()
        if data:
            _state.entries[mem_key] = data
            return data, "disk"

    encoded = _encode_thumbnail_bytes(
        source_path,
        size=size,
        is_reversed=is_reversed,
        quality=quality,
    )
    _write_bytes_atomic(disk_path, encoded)
    _state.entries[mem_key] = encoded
    return encoded, "generated"


def thumbnail_resource_uri(
    card_id: int,
    *,
    tier: CardTier,
    is_reversed: bool,
) -> str:
    """Return a unique in-memory resource URI per card, tier, and orientation.

    Including orientation prevents Takumi's ``cache="auto"`` resource pool
    from reusing an upright decoded bitmap when the same card is drawn reversed.
    """
    orient = "rev" if is_reversed else "up"
    return f"tarot://thumb/{tier}/{card_id:02d}/{orient}.webp"


async def get_card_thumbnail(
    deck: TarotDeck,
    card: TarotCard,
    *,
    tier: CardTier,
    is_reversed: bool,
    cache_dir: Path | None = None,
) -> bytes:
    """Return a pre-compressed low-resolution WebP thumbnail for one card.

    Checks the in-memory dictionary first, then the persistent disk cache under
    ``local_data`` (or ``cache_dir``), and finally compresses from the untouched
    upright original image in a worker thread.

    Args:
        deck: Loaded ``TarotDeck`` providing the asset root path.
        card: Target ``TarotCard`` metadata.
        tier: Target preset (``"single"`` 336x672 or ``"spread"`` 228x456).
        is_reversed: ``True`` to rotate 180 degrees after resizing.
        cache_dir: Optional override directory for persistent WebP thumbnails.

    Returns:
        Encoded WebP thumbnail bytes.
    """
    source_path = resolve_card_image_path(deck, card)
    target_dir = resolve_thumb_cache_dir(cache_dir)
    data, _ = await asyncio.to_thread(
        _load_or_build_sync,
        source_path,
        card_id=card.card_id,
        tier=tier,
        is_reversed=is_reversed,
        cache_dir=target_dir,
    )
    return data


async def warmup_deck_thumbnails(
    deck: TarotDeck,
    *,
    tiers: tuple[CardTier, ...] = _DEFAULT_TIERS,
    max_workers: int = 4,
    cache_dir: Path | None = None,
    stop_event: asyncio.Event | None = None,
) -> WarmupStats:
    """Pre-compress all deck cards (upright and reversed) into cache.

    Reads original artwork strictly read-only and populates both memory and
    disk caches using a bounded thread pool so startup stays responsive.

    Args:
        deck: Loaded ``TarotDeck`` to pre-warm.
        tiers: Thumbnail size presets to generate (default both tiers).
        max_workers: Worker thread count for parallel LANCZOS compression.
        cache_dir: Optional override directory for persistent WebP thumbnails.
        stop_event: Optional cancellation flag checked between scheduled jobs.

    Returns:
        ``WarmupStats`` summarizing hits, newly generated files, and duration.
    """
    started = time.perf_counter()
    target_dir = resolve_thumb_cache_dir(cache_dir)
    jobs: list[tuple[Path, int, CardTier, bool]] = []
    for card in deck.cards:
        src = resolve_card_image_path(deck, card)
        for tier in tiers:
            jobs.append((src, card.card_id, tier, False))
            jobs.append((src, card.card_id, tier, True))

    counts = {"memory": 0, "disk": 0, "generated": 0}
    loop = asyncio.get_running_loop()
    workers = max(1, max_workers)

    with ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix="tarot-thumb",
    ) as pool:
        futures: list[asyncio.Future[tuple[bytes, str]]] = []
        for src, card_id, tier, is_rev in jobs:
            if stop_event is not None and stop_event.is_set():
                break
            fn = functools.partial(
                _load_or_build_sync,
                src,
                card_id=card_id,
                tier=tier,
                is_reversed=is_rev,
                cache_dir=target_dir,
            )
            futures.append(loop.run_in_executor(pool, fn))

        for fut in asyncio.as_completed(futures):
            if stop_event is not None and stop_event.is_set():
                break
            _, source = await fut
            counts[source] += 1

    stats = WarmupStats(
        total_items=len(jobs),
        memory_hits=counts["memory"],
        disk_hits=counts["disk"],
        generated=counts["generated"],
        elapsed_seconds=time.perf_counter() - started,
    )
    _state.last_stats = stats
    return stats


def thumbnail_cache_size() -> int:
    """Return the number of thumbnails currently held in memory."""
    return len(_state.entries)


def last_warmup_stats() -> WarmupStats | None:
    """Return stats from the most recent warmup run, if any."""
    return _state.last_stats


def clear_thumbnail_cache() -> None:
    """Clear the in-memory thumbnail cache while preserving disk artifacts."""
    _state.entries.clear()
    _state.last_stats = None
