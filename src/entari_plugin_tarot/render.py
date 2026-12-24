# cspell:words Arcana satori entari
"""Async card image loading and Satori MessageChain formatting helpers."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from arclet.entari import Element, Image, MessageChain

from entari_plugin_tarot.deck import (
    DrawnCard,
    SpreadSpec,
    TarotCard,
    TarotDeck,
    resolve_card_image_path,
)


def _read_card_image_sync(
    deck: TarotDeck,
    card: TarotCard,
    *,
    is_reversed: bool,
) -> Image:
    path = resolve_card_image_path(deck, card, is_reversed=is_reversed)
    raw_bytes = path.read_bytes()
    orientation = "逆位" if is_reversed else "正位"
    return Image.of(raw=raw_bytes, name=f"{card.name}_{orientation}")


async def load_card_image(
    deck: TarotDeck,
    card: TarotCard,
    *,
    is_reversed: bool,
) -> Image:
    """Load a card image off the event loop with magic-byte MIME detection.

    Reads the static upright or reversed image file in a worker thread and
    builds a base64 Satori ``Image`` element via ``Image.of(raw=...)`` so both
    PNG Major Arcana and JFIF Minor Arcana files receive accurate MIME headers.

    Args:
        deck: Loaded ``TarotDeck`` providing the asset root path.
        card: Target ``TarotCard`` metadata.
        is_reversed: ``True`` for reversed artwork, ``False`` for upright.

    Returns:
        Satori ``Image`` element ready to append into a ``MessageChain``.
    """
    return await asyncio.to_thread(
        _read_card_image_sync,
        deck,
        card,
        is_reversed=is_reversed,
    )


def format_card_title(card: TarotCard) -> str:
    """Format a card's Chinese title with optional English Major Arcana name.

    Args:
        card: ``TarotCard`` entity to format.

    Returns:
        Display title such as ``"愚者 (The Fool)"`` or ``"圣杯ACE"``.
    """
    if card.english_name:
        return f"{card.name} ({card.english_name})"
    return card.name


def format_drawn_meaning(
    drawn: DrawnCard,
    *,
    show_major_detail: bool,
) -> str:
    """Format concise keywords and optional extended Major Arcana reading.

    Args:
        drawn: Resolved ``DrawnCard`` containing orientation and card data.
        show_major_detail: Append ``tarots.json`` detailed reading when ``True``
            and the card belongs to the Major Arcana.

    Returns:
        Multi-line or single-line reading text without trailing newline.
    """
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


async def render_single_draw(
    deck: TarotDeck,
    drawn: DrawnCard,
    *,
    question: str | None = None,
    show_major_detail: bool = True,
    include_image: bool = True,
) -> MessageChain:
    """Build a ``MessageChain`` for a single-card tarot reading.

    Await inside an Entari command or event handler and send or return the
    resulting ``MessageChain``.

    Args:
        deck: Loaded ``TarotDeck``.
        drawn: Drawn card and orientation.
        question: Optional divination topic stripped of trigger prefixes.
        show_major_detail: Whether to include extended Major Arcana readings.
        include_image: Whether to embed the card artwork ``Image`` element.

    Returns:
        Formatted ``MessageChain`` combining header, artwork, and reading.
    """
    topic = question.strip() if question else ""
    header = f"🔮 占卜主题：{topic}\n" if topic else "🔮 塔罗单牌指引\n"
    title = f"【{format_card_title(drawn.card)} · {drawn.orientation_label}】"
    parts: list[str | Element] = [f"{header}{title}\n"]
    if include_image:
        image = await load_card_image(
            deck, drawn.card, is_reversed=drawn.is_reversed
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
) -> MessageChain:
    """Build a ``MessageChain`` for a user's deterministic daily fortune card.

    Args:
        deck: Loaded ``TarotDeck``.
        drawn: Deterministic ``DrawnCard`` for today.
        day_label: ISO date label displayed in the header.
        show_major_detail: Whether to include extended Major Arcana readings.
        include_image: Whether to embed the card artwork ``Image`` element.

    Returns:
        Formatted ``MessageChain`` for the daily tarot fortune.
    """
    title = f"【{format_card_title(drawn.card)} · {drawn.orientation_label}】"
    parts: list[str | Element] = [f"✨ 今日塔罗运势（{day_label}）\n{title}\n"]
    if include_image:
        image = await load_card_image(
            deck, drawn.card, is_reversed=drawn.is_reversed
        )
        parts.extend((image, "\n"))
    parts.append(
        format_drawn_meaning(drawn, show_major_detail=show_major_detail)
    )
    return MessageChain(parts)


async def _load_spread_images(
    deck: TarotDeck,
    draws: Sequence[DrawnCard],
) -> list[Image]:
    async with asyncio.TaskGroup() as group:
        tasks = [
            group.create_task(
                load_card_image(deck, item.card, is_reversed=item.is_reversed)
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


async def render_spread_combined(
    deck: TarotDeck,
    spread: SpreadSpec,
    draws: Sequence[DrawnCard],
    *,
    question: str | None = None,
    show_major_detail: bool = False,
    include_image: bool = True,
) -> MessageChain:
    """Build a single consolidated ``MessageChain`` for a multi-card spread.

    Loads all card images concurrently via ``asyncio.TaskGroup`` and combines
    slots into one message to avoid flooding public group channels.

    Args:
        deck: Loaded ``TarotDeck``.
        spread: ``SpreadSpec`` describing the spread layout.
        draws: Sequence of ``DrawnCard`` results aligned with ``spread``.
        question: Optional user question or topic.
        show_major_detail: Append extended Major Arcana reading per slot.
        include_image: Whether to embed each slot's card ``Image``.

    Returns:
        Consolidated ``MessageChain`` containing all spread positions.
    """
    topic = question.strip() if question else ""
    header = f"🎴 {spread.name}"
    if topic:
        header = f"{header}｜主题：{topic}"
    parts: list[str | Element] = [f"{header}\n"]
    images = await _load_spread_images(deck, draws) if include_image else []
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
) -> list[MessageChain]:
    """Build per-card ``MessageChain`` steps for sequential spread reveal.

    Args:
        deck: Loaded ``TarotDeck``.
        spread: ``SpreadSpec`` describing the spread layout.
        draws: Sequence of ``DrawnCard`` results aligned with ``spread``.
        question: Optional user question or topic.
        show_major_detail: Whether to append extended Major Arcana readings.
        include_image: Whether to embed each slot's card ``Image``.

    Returns:
        Ordered list of ``MessageChain`` objects, one per drawn position.
    """
    topic = question.strip() if question else ""
    prefix = f"🎴 {spread.name}"
    if topic:
        prefix = f"{prefix}（{topic}）"
    images = await _load_spread_images(deck, draws) if include_image else []
    messages: list[MessageChain] = []
    total = len(draws)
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
) -> MessageChain:
    """Build a ``MessageChain`` displaying encyclopedia details for one card.

    Args:
        deck: Loaded ``TarotDeck``.
        card: Matched ``TarotCard`` entity.
        show_major_detail: Whether to include extended Major Arcana readings.
        include_image: Whether to embed upright card artwork.

    Returns:
        Formatted ``MessageChain`` with upright artwork and both orientations.
    """
    arcana_label = "大阿卡纳" if card.is_major else "小阿卡纳"
    parts: list[str | Element] = [
        f"📖 塔罗图鉴 #{card.card_id}｜{arcana_label}\n"
        f"【{format_card_title(card)}】\n"
    ]
    if include_image:
        parts.extend(
            (await load_card_image(deck, card, is_reversed=False), "\n")
        )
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
    """Format all built-in tarot spreads into a human-readable catalog string.

    Args:
        spreads: Sequence of available ``SpreadSpec`` definitions.

    Returns:
        Multi-line summary of spread names, card counts, aliases, and slots.
    """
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
