# cspell:words Arcana entari satori subsampling webp
"""Card image encoding, Takumi poster rendering, and MessageChain builders."""

import asyncio
import functools
from collections.abc import Sequence
from io import BytesIO
from pathlib import Path
from typing import Final, Literal, TypeAlias

from arclet.entari import Element, Image, MessageChain
from arclet.entari.logger import log
from PIL import Image as PILImage

from entari_plugin_tarot.backdrop import pick_lucky_color
from entari_plugin_tarot.deck import (
    DrawnCard,
    SpreadSpec,
    TarotCard,
    TarotDeck,
    resolve_card_image_path,
)
from entari_plugin_tarot.poster import (
    INFO_CANVAS_WIDTH,
    BackdropLayout,
    PosterFormat,
    PosterTheme,
    SpreadTextLayout,
    build_card_info_poster_html,
    build_poster_assets,
    build_single_poster_html,
    build_spread_poster_html,
    poster_mime,
    render_poster_image,
    single_canvas_width,
    spread_canvas_width,
)

ImageFormat: TypeAlias = Literal["webp", "original"]
RenderMode: TypeAlias = Literal["poster", "classic"]

_PNG_MAGIC: Final[bytes] = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC: Final[bytes] = b"\xff\xd8\xff"
_MIME_EXTENSION: Final[dict[str, str]] = {
    "image/webp": "webp",
    "image/png": "png",
    "image/jpeg": "jpg",
}


def _clamp_quality(quality: int) -> int:
    return max(1, min(100, quality))


def _detect_original_format(raw_bytes: bytes) -> tuple[str, str]:
    if raw_bytes.startswith(_PNG_MAGIC):
        return "PNG", "image/png"
    if raw_bytes.startswith(_JPEG_MAGIC):
        return "JPEG", "image/jpeg"
    if (
        len(raw_bytes) >= 12
        and raw_bytes[:4] == b"RIFF"
        and raw_bytes[8:12] == b"WEBP"
    ):
        return "WEBP", "image/webp"
    with PILImage.open(BytesIO(raw_bytes)) as img:
        fmt = (img.format or "PNG").upper()
    mime = "image/jpeg" if fmt == "JPEG" else f"image/{fmt.lower()}"
    return fmt, mime


@functools.lru_cache(maxsize=156)
def _encode_card_bytes_cached(
    image_path: Path,
    is_reversed: bool,
    image_format: ImageFormat,
    webp_quality: int,
) -> tuple[bytes, str]:
    raw_bytes = image_path.read_bytes()
    orig_fmt, orig_mime = _detect_original_format(raw_bytes)
    if image_format == "original" and not is_reversed:
        return raw_bytes, orig_mime

    with PILImage.open(BytesIO(raw_bytes)) as src_img:
        target = (
            src_img.transpose(PILImage.Transpose.ROTATE_180)
            if is_reversed
            else src_img
        )
        buf = BytesIO()
        if image_format == "webp":
            target.save(buf, format="WEBP", quality=webp_quality, method=4)
            return buf.getvalue(), "image/webp"
        if orig_fmt == "PNG":
            target.save(buf, format="PNG")
            return buf.getvalue(), "image/png"
        if orig_fmt == "JPEG":
            rgb = (
                target if target.mode in ("RGB", "L") else target.convert("RGB")
            )
            rgb.save(buf, format="JPEG", quality=95, subsampling=0)
            return buf.getvalue(), "image/jpeg"
        target.save(buf, format="WEBP", quality=webp_quality, method=4)
        return buf.getvalue(), "image/webp"


def clear_image_cache() -> None:
    """Clear the 156-slot encoded card byte LRU cache on reload or dispose."""
    _encode_card_bytes_cached.cache_clear()


def image_cache_info() -> functools._CacheInfo:
    """Return ``CacheInfo`` statistics for the encoded card byte LRU cache."""
    return _encode_card_bytes_cached.cache_info()


def encode_card_bytes(
    deck: TarotDeck,
    card: TarotCard,
    *,
    is_reversed: bool,
    image_format: ImageFormat = "original",
    webp_quality: int = 90,
) -> tuple[bytes, str]:
    """Encode a card image synchronously with 180-deg rotation and caching."""
    path = resolve_card_image_path(deck, card)
    return _encode_card_bytes_cached(
        path,
        is_reversed,
        image_format,
        _clamp_quality(webp_quality),
    )


def _build_satori_image_sync(
    deck: TarotDeck,
    card: TarotCard,
    *,
    is_reversed: bool,
    image_format: ImageFormat,
    webp_quality: int,
) -> Image:
    encoded, mime = encode_card_bytes(
        deck,
        card,
        is_reversed=is_reversed,
        image_format=image_format,
        webp_quality=webp_quality,
    )
    ext = _MIME_EXTENSION.get(mime, "webp")
    orientation = "逆位" if is_reversed else "正位"
    return Image.of(
        raw=encoded,
        mime=mime,
        name=f"{card.name}_{orientation}.{ext}",
    )


async def load_card_image(
    deck: TarotDeck,
    card: TarotCard,
    *,
    is_reversed: bool,
    image_format: ImageFormat = "original",
    webp_quality: int = 90,
) -> Image:
    """Load, optionally rotate, and encode a card ``Image`` off the loop."""
    return await asyncio.to_thread(
        _build_satori_image_sync,
        deck,
        card,
        is_reversed=is_reversed,
        image_format=image_format,
        webp_quality=webp_quality,
    )


def format_card_title(card: TarotCard) -> str:
    """Format a card's Chinese title with optional English Major Arcana name."""
    if card.english_name:
        return f"{card.name} ({card.english_name})"
    return card.name


def format_drawn_meaning(
    drawn: DrawnCard,
    *,
    show_major_detail: bool,
) -> str:
    """Format concise keywords and optional extended Major Arcana reading."""
    keywords = (
        drawn.card.reversed_meaning
        if drawn.is_reversed
        else drawn.card.upright_meaning
    )
    lines = [f"牌意：{keywords}"]
    if show_major_detail and drawn.card.is_major:
        detail = (
            drawn.card.detail_reversed
            if drawn.is_reversed
            else drawn.card.detail_upright
        )
        if detail:
            lines.append(f"详解：{detail}")
    return "\n".join(lines)


def _poster_image(raw: bytes, image_format: PosterFormat, stem: str) -> Image:
    mime, ext = poster_mime(image_format)
    return Image.of(raw=raw, mime=mime, name=f"{stem}.{ext}")


async def _try_render_single_poster(
    deck: TarotDeck,
    drawn: DrawnCard,
    *,
    eyebrow: str | None = None,
    eyebrow_meta: str | None = None,
    topic: str | None = None,
    with_lucky: bool = False,
    show_major_detail: bool,
    poster_theme: PosterTheme,
    poster_quality: int,
    poster_format: PosterFormat,
    font_path: str | None,
    image_name: str,
) -> MessageChain | None:
    try:
        assets = await build_poster_assets(deck, (drawn,), tier="single")
        lucky = (
            await asyncio.to_thread(pick_lucky_color, assets[0][1])
            if with_lucky
            else None
        )
        markup = build_single_poster_html(
            drawn,
            image_src=assets[0][0],
            eyebrow=eyebrow,
            eyebrow_meta=eyebrow_meta,
            topic=topic,
            show_major_detail=show_major_detail,
            lucky=lucky,
        )
        width = single_canvas_width(drawn, show_major_detail=show_major_detail)
        raw = await render_poster_image(
            markup,
            assets,
            width=width,
            image_format=poster_format,
            quality=poster_quality,
            theme=poster_theme,
            backdrop_layout="single",
            font_path=font_path,
        )
        return MessageChain([_poster_image(raw, poster_format, image_name)])
    except Exception as err:
        log.warning(
            f"[Tarot] Poster render failed, falling back to classic: {err}"
        )
        return None


async def render_single_draw(
    deck: TarotDeck,
    drawn: DrawnCard,
    *,
    question: str | None = None,
    show_major_detail: bool = True,
    include_image: bool = True,
    image_format: ImageFormat = "original",
    webp_quality: int = 90,
    render_mode: RenderMode = "poster",
    poster_theme: PosterTheme = "auto",
    poster_quality: int = 92,
    poster_format: PosterFormat = "jpeg",
    font_path: str | None = None,
) -> MessageChain:
    """Build a ``MessageChain`` for a single-card tarot reading."""
    topic = question.strip() if question else ""
    if include_image and render_mode == "poster":
        name = f"{drawn.card.name}_{drawn.orientation_label}_poster"
        if poster := await _try_render_single_poster(
            deck,
            drawn,
            topic=topic or None,
            show_major_detail=show_major_detail,
            poster_theme=poster_theme,
            poster_quality=poster_quality,
            poster_format=poster_format,
            font_path=font_path,
            image_name=name,
        ):
            return poster

    header = f"🔮 占卜主题：{topic}\n" if topic else "🔮 塔罗单牌指引\n"
    title = f"【{format_card_title(drawn.card)} · {drawn.orientation_label}】"
    parts: list[str | Element] = [f"{header}{title}\n"]
    if include_image:
        image = await load_card_image(
            deck,
            drawn.card,
            is_reversed=drawn.is_reversed,
            image_format=image_format,
            webp_quality=webp_quality,
        )
        parts.extend((image, "\n"))
    parts.append(
        format_drawn_meaning(drawn, show_major_detail=show_major_detail)
    )
    return MessageChain(parts)


async def render_daily_draw(
    deck: TarotDeck,
    drawn: DrawnCard,
    *,
    day_label: str,
    show_major_detail: bool = True,
    include_image: bool = True,
    image_format: ImageFormat = "original",
    webp_quality: int = 90,
    render_mode: RenderMode = "poster",
    poster_theme: PosterTheme = "auto",
    poster_quality: int = 92,
    poster_format: PosterFormat = "jpeg",
    font_path: str | None = None,
) -> MessageChain:
    """Build a ``MessageChain`` for a user's daily fortune card."""
    if include_image and render_mode == "poster":
        name = f"daily_{day_label}_{drawn.card.card_id}"
        if poster := await _try_render_single_poster(
            deck,
            drawn,
            eyebrow="今日塔罗",
            eyebrow_meta=day_label,
            with_lucky=True,
            show_major_detail=show_major_detail,
            poster_theme=poster_theme,
            poster_quality=poster_quality,
            poster_format=poster_format,
            font_path=font_path,
            image_name=name,
        ):
            return poster

    title = f"【{format_card_title(drawn.card)} · {drawn.orientation_label}】"
    parts: list[str | Element] = [f"✨ 今日塔罗运势（{day_label}）\n{title}\n"]
    if include_image:
        image = await load_card_image(
            deck,
            drawn.card,
            is_reversed=drawn.is_reversed,
            image_format=image_format,
            webp_quality=webp_quality,
        )
        parts.extend((image, "\n"))
    parts.append(
        format_drawn_meaning(drawn, show_major_detail=show_major_detail)
    )
    return MessageChain(parts)


async def _load_spread_images(
    deck: TarotDeck,
    draws: Sequence[DrawnCard],
    *,
    image_format: ImageFormat,
    webp_quality: int,
) -> list[Image]:
    async with asyncio.TaskGroup() as group:
        tasks = [
            group.create_task(
                load_card_image(
                    deck,
                    item.card,
                    is_reversed=item.is_reversed,
                    image_format=image_format,
                    webp_quality=webp_quality,
                )
            )
            for item in draws
        ]
    return [task.result() for task in tasks]


def _format_spread_slot_header(item: DrawnCard, fallback_index: int) -> str:
    title = format_card_title(item.card)
    if item.position is None:
        return f"{fallback_index}. 【{title} · {item.orientation_label}】"
    pos = item.position
    return (
        f"{pos.index}. 「{pos.title}」（{pos.meaning}）\n"
        f"   【{title} · {item.orientation_label}】"
    )


def _spread_backdrop_layout(
    spread: SpreadSpec,
    card_count: int,
) -> BackdropLayout:
    if spread.key == "choice" and card_count == 5:
        return "choice_v"
    if card_count == 7:
        return "hexagram"
    return "row"


async def render_spread_combined(
    deck: TarotDeck,
    spread: SpreadSpec,
    draws: Sequence[DrawnCard],
    *,
    question: str | None = None,
    show_major_detail: bool = False,
    include_image: bool = True,
    image_format: ImageFormat = "original",
    webp_quality: int = 90,
    render_mode: RenderMode = "poster",
    poster_theme: PosterTheme = "auto",
    spread_text_layout: SpreadTextLayout = "reading_list",
    poster_quality: int = 92,
    poster_format: PosterFormat = "jpeg",
    font_path: str | None = None,
) -> MessageChain:
    """Build a single consolidated ``MessageChain`` for a multi-card spread."""
    topic = question.strip() if question else ""
    if include_image and render_mode == "poster":
        try:
            assets = await build_poster_assets(deck, draws, tier="spread")
            markup = build_spread_poster_html(
                spread,
                draws,
                [src for src, _ in assets],
                question=topic or None,
                show_major_detail=show_major_detail,
                text_layout=spread_text_layout,
            )
            width = spread_canvas_width(len(draws), spread.key)
            layout = _spread_backdrop_layout(spread, len(draws))
            raw = await render_poster_image(
                markup,
                assets,
                width=width,
                image_format=poster_format,
                quality=poster_quality,
                theme=poster_theme,
                backdrop_layout=layout,
                font_path=font_path,
            )
            return MessageChain(
                [_poster_image(raw, poster_format, f"{spread.key}_spread")]
            )
        except Exception as err:
            log.warning(
                f"[Tarot] Spread poster failed, falling back to classic: {err}"
            )

    header = f"🎴 {spread.name}"
    if topic:
        header = f"{header}｜主题：{topic}"
    parts: list[str | Element] = [f"{header}\n"]
    images = (
        await _load_spread_images(
            deck,
            draws,
            image_format=image_format,
            webp_quality=webp_quality,
        )
        if include_image
        else []
    )
    for idx, item in enumerate(draws, start=1):
        if idx > 1:
            parts.append("\n\n")
        parts.append(f"{_format_spread_slot_header(item, idx)}\n")
        if include_image:
            parts.extend((images[idx - 1], "\n"))
        parts.append(
            format_drawn_meaning(item, show_major_detail=show_major_detail)
        )
    return MessageChain(parts)


async def render_spread_steps(
    deck: TarotDeck,
    spread: SpreadSpec,
    draws: Sequence[DrawnCard],
    *,
    question: str | None = None,
    show_major_detail: bool = True,
    include_image: bool = True,
    image_format: ImageFormat = "original",
    webp_quality: int = 90,
    render_mode: RenderMode = "poster",
    poster_theme: PosterTheme = "auto",
    poster_quality: int = 92,
    poster_format: PosterFormat = "jpeg",
    font_path: str | None = None,
) -> list[MessageChain]:
    """Build per-card ``MessageChain`` steps for sequential spread reveal."""
    topic = question.strip() if question else ""
    total = len(draws)
    if include_image and render_mode == "poster":
        messages: list[MessageChain] = []
        for idx, item in enumerate(draws, start=1):
            pos = item.position
            slot_label = pos.title if pos else f"第 {idx} 张"
            poster = await _try_render_single_poster(
                deck,
                item,
                eyebrow=f"{spread.name} · {slot_label}",
                eyebrow_meta=f"{idx} / {total}",
                topic=topic or None,
                show_major_detail=show_major_detail,
                poster_theme=poster_theme,
                poster_quality=poster_quality,
                poster_format=poster_format,
                font_path=font_path,
                image_name=f"{spread.key}_step_{idx}",
            )
            if poster is not None:
                messages.append(poster)
                continue
            messages.append(
                await render_single_draw(
                    deck,
                    item,
                    question=(
                        f"{spread.name} [{idx}/{total}] · {slot_label}"
                        + (f"｜{topic}" if topic else "")
                    ),
                    show_major_detail=show_major_detail,
                    include_image=True,
                    image_format=image_format,
                    webp_quality=webp_quality,
                    render_mode="classic",
                )
            )
        return messages

    prefix = f"🎴 {spread.name}"
    if topic:
        prefix = f"{prefix}（{topic}）"
    images = (
        await _load_spread_images(
            deck,
            draws,
            image_format=image_format,
            webp_quality=webp_quality,
        )
        if include_image
        else []
    )
    messages = []
    for idx, item in enumerate(draws, start=1):
        step_parts: list[str | Element] = [
            f"{prefix} [{idx}/{total}]\n"
            f"{_format_spread_slot_header(item, idx)}\n"
        ]
        if include_image:
            step_parts.extend((images[idx - 1], "\n"))
        step_parts.append(
            format_drawn_meaning(item, show_major_detail=show_major_detail)
        )
        messages.append(MessageChain(step_parts))
    return messages


async def render_card_info(
    deck: TarotDeck,
    card: TarotCard,
    *,
    show_major_detail: bool = True,
    include_image: bool = True,
    image_format: ImageFormat = "original",
    webp_quality: int = 90,
    render_mode: RenderMode = "poster",
    poster_theme: PosterTheme = "auto",
    poster_quality: int = 92,
    poster_format: PosterFormat = "jpeg",
    font_path: str | None = None,
) -> MessageChain:
    """Build a ``MessageChain`` displaying encyclopedia details for one card."""
    if include_image and render_mode == "poster":
        try:
            upright = DrawnCard(card=card, is_reversed=False)
            assets = await build_poster_assets(deck, (upright,), tier="single")
            markup = build_card_info_poster_html(
                card,
                image_src=assets[0][0],
                show_major_detail=show_major_detail,
            )
            raw = await render_poster_image(
                markup,
                assets,
                width=INFO_CANVAS_WIDTH,
                image_format=poster_format,
                quality=poster_quality,
                theme=poster_theme,
                backdrop_layout="single",
                font_path=font_path,
            )
            return MessageChain(
                [_poster_image(raw, poster_format, f"info_{card.card_id}")]
            )
        except Exception as err:
            log.warning(
                f"[Tarot] Info poster failed, falling back to classic: {err}"
            )

    arcana_label = "大阿卡纳" if card.is_major else "小阿卡纳"
    parts: list[str | Element] = [
        f"📖 塔罗图鉴 #{card.card_id}｜{arcana_label}\n"
        f"【{format_card_title(card)}】\n"
    ]
    if include_image:
        img = await load_card_image(
            deck,
            card,
            is_reversed=False,
            image_format=image_format,
            webp_quality=webp_quality,
        )
        parts.extend((img, "\n"))
    lines = [
        f"▲ 正位：{card.upright_meaning}",
        f"▼ 逆位：{card.reversed_meaning}",
    ]
    if show_major_detail and card.is_major:
        if card.detail_upright:
            lines.append(f"▲ 正位详解：{card.detail_upright}")
        if card.detail_reversed:
            lines.append(f"▼ 逆位详解：{card.detail_reversed}")
    parts.append("\n".join(lines))
    return MessageChain(parts)


def render_spread_catalog(spreads: Sequence[SpreadSpec]) -> str:
    """Format all built-in tarot spreads into a human-readable catalog text."""
    lines = ["🎴 可用塔罗牌阵一览："]
    for spec in spreads:
        slots = " → ".join(pos.title for pos in spec.positions)
        aliases = "/".join(spec.aliases[:2])
        lines.append(
            f"• {spec.name}（{len(spec.positions)} 张，别名：{aliases}）\n"
            f"  牌位：{slots}\n"
            f"  说明：{spec.summary}"
        )
    lines.append(
        "提示：使用 `tarot spread <牌阵名> [问题] --pick` 可开启交互选牌。"
    )
    return "\n".join(lines)
