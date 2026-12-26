# cspell:words Arcana astral entari htmlrender launart satori takumi webp
"""2x Retina Apple-Music aura & editorial Serif/Sans Tarot card renderer."""

import asyncio
import base64
import html
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any, Final, Literal, TypeAlias

from creart import it
from launart import Launart
from PIL import Image as PILImage

from entari_plugin_tarot.backdrop import (
    DEFAULT_ACCENT,
    BackdropLayout,
    LuckyColor,
    PosterTheme,
    ResolvedPosterTheme,
    build_aura_background_sync,
    extract_palette,
    resolve_effective_theme,
)
from entari_plugin_tarot.cache import (
    CardTier,
    get_card_thumbnail,
    thumbnail_resource_uri,
)
from entari_plugin_tarot.deck import (
    DEFAULT_ASSETS_DIR,
    DrawnCard,
    SpreadSpec,
    TarotCard,
    TarotDeck,
)
from entari_plugin_tarot.poster_css import AURA_URI, stylesheets_for

SpreadTextLayout: TypeAlias = Literal["reading_list", "card_column"]
PosterFormat: TypeAlias = Literal["png", "jpeg"]
_ResourceItem: TypeAlias = tuple[str, bytes, Literal["auto", "none"]]

_FontSpec: TypeAlias = tuple[Path, str, int, Literal["sans-serif", "serif"]]

_FONTS_DIR: Final[Path] = DEFAULT_ASSETS_DIR / "fonts"
_SANS_FAMILY: Final[str] = "Noto Sans SC"
_BUNDLED_FONTS: Final[tuple[_FontSpec, ...]] = (
    (_FONTS_DIR / "NotoSansSC-Regular.woff2", _SANS_FAMILY, 400, "sans-serif"),
    (_FONTS_DIR / "NotoSerifSC-Bold.woff2", "Noto Serif SC", 700, "serif"),
    (_FONTS_DIR / "TarotWenKai-Regular.woff2", "Tarot WenKai", 400, "serif"),
    (_FONTS_DIR / "Cinzel-SemiBold.woff2", "Cinzel", 600, "serif"),
)
_DEFAULT_TAKUMI_FONTS: Final[frozenset[str]] = frozenset(
    {"Geist", "Geist Mono"}
)
_HTMLRENDER_SERVICE_ID: Final[str] = "htmlrender.runtime"
_DATA_URI_MIME: Final[str] = "image/webp"
_RETINA_DPR: Final[float] = 2.0
_SRC_ATTR_PATTERN: Final[re.Pattern[str]] = re.compile(
    r'(?:src="((?:tarot://thumb/)[^"]+)"|url\(((?:tarot://thumb/)[^)]+)\))'
)
_SPARK_PATH: Final[str] = (
    "M12 0C12.9 8 16 11.1 24 12C16 12.9 12.9 16 12 24"
    "C11.1 16 8 12.9 0 12C8 11.1 11.1 8 12 0Z"
)
_CLAUSE_SPLIT: Final[re.Pattern[str]] = re.compile(r"[；;]")
_CJK_GAP: Final[re.Pattern[str]] = re.compile(
    r"(?<=[\u4e00-\u9fff，。、])\s+(?=[\u4e00-\u9fff])"
)
_MINOR_RANKS: Final[dict[str, str]] = {
    "ACE": "Ace",
    "2": "Two",
    "3": "Three",
    "4": "Four",
    "5": "Five",
    "6": "Six",
    "7": "Seven",
    "8": "Eight",
    "9": "Nine",
    "10": "Ten",
    "侍从": "Page",
    "骑士": "Knight",
    "王后": "Queen",
    "国王": "King",
}
INFO_CANVAS_WIDTH: Final[int] = 500


@dataclass(frozen=True, slots=True)
class _Suit:
    prefix: str
    element: str
    english: str
    domain: str


_SUITS: Final[tuple[_Suit, ...]] = (
    _Suit("权杖", "火之权杖", "Wands", "主掌行动力、热忱、创造与意志推进"),
    _Suit("圣杯", "水之圣杯", "Cups", "主掌情感流动、直觉、共鸣与人际连结"),
    _Suit("宝剑", "风之宝剑", "Swords", "主掌理性锋芒、决断、思辨与破局沟通"),
    _Suit(
        "星币", "土之星币", "Pentacles", "主掌现实根基、物质积累、耐心与兑现"
    ),
)


@dataclass(slots=True)
class _PosterEngineState:
    fallback_renderer: Any = None
    registered_font_paths: set[Path] = field(default_factory=set)
    warmed: bool = False


@dataclass(frozen=True, slots=True)
class _RenderBundle:
    stylesheets: list[str]
    resources: list[_ResourceItem]


_engine_state = _PosterEngineState()


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _clamp_quality(quality: int) -> int:
    return max(1, min(100, quality))


def _resolve_font_specs(custom_font_path: str | None) -> list[_FontSpec]:
    """Return fonts to register; a valid ``font_path`` replaces all bundles.

    The custom font is registered as ``Noto Sans SC``, the last CJK fallback
    of every stylesheet stack, so it takes over all text.
    """
    if custom_font_path and custom_font_path.strip():
        candidate = Path(custom_font_path).expanduser().resolve()
        if candidate.is_file():
            return [(candidate, _SANS_FAMILY, 400, "sans-serif")]
    return [spec for spec in _BUNDLED_FONTS if spec[0].is_file()]


def _pick_font_stack(registered_families: Sequence[str]) -> list[str]:
    custom = [
        name
        for name in registered_families
        if name not in _DEFAULT_TAKUMI_FONTS
    ]
    if _SANS_FAMILY in custom:
        return [_SANS_FAMILY, *custom, "sans-serif"]
    if custom:
        return [*custom, "sans-serif"]
    return [_SANS_FAMILY, "sans-serif"]


def _find_suit(card: TarotCard) -> _Suit | None:
    if card.is_major:
        return None
    return next((s for s in _SUITS if card.name.startswith(s.prefix)), None)


def card_english_title(card: TarotCard) -> str:
    """Return the English title, deriving ``Ace of Swords`` style for Minors."""
    if card.english_name:
        return card.english_name
    suit = _find_suit(card)
    if suit is None:
        return ""
    rank = card.name.removeprefix(suit.prefix)
    return f"{_MINOR_RANKS.get(rank, rank)} of {suit.english}"


def _minor_suit_cue(card: TarotCard, *, is_reversed: bool) -> str:
    orient_note = (
        "逆位之时能量易内敛、迟滞或失衡，宜审慎收敛、避免盲目逞强。"
        if is_reversed
        else "正位之时牌面能量顺畅显现，宜顺势而为、把握当下契机。"
    )
    if suit := _find_suit(card):
        return f"{suit.element} · {suit.domain}。{orient_note}"
    return orient_note


def _as_sentence(text: str) -> str:
    """Join ``；``-separated reading clauses into one flowing sentence."""
    tidy = _CJK_GAP.sub("", text)
    clauses = [c.strip() for c in _CLAUSE_SPLIT.split(tidy) if c.strip()]
    joined = "，".join(clauses).rstrip("，。、 ")
    return f"{joined}。" if joined else ""


def _drawn_keywords(drawn: DrawnCard) -> str:
    card = drawn.card
    return card.reversed_meaning if drawn.is_reversed else card.upright_meaning


def _drawn_detail(drawn: DrawnCard, *, show_major_detail: bool) -> str | None:
    card = drawn.card
    if not (show_major_detail and card.is_major):
        return None
    return card.detail_reversed if drawn.is_reversed else card.detail_upright


def _accent_cls(is_reversed: bool) -> str:
    return "rev-accent" if is_reversed else "up-accent"


def _spark_html(size: int) -> str:
    return (
        f'<span class="spark" style="width:{size}px;height:{size}px;">'
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'width="{size}" height="{size}">'
        f'<path d="{_SPARK_PATH}" fill="currentColor"/></svg></span>'
    )


def _hairline_html() -> str:
    return (
        f'<div class="hairline">{_spark_html(9)}'
        '<div class="hairline-bar"></div></div>'
    )


def _title_block_html(card: TarotCard, badge: str = "") -> str:
    english = card_english_title(card)
    en_html = f'<div class="card-en">{_esc(english)}</div>' if english else ""
    return (
        '<div class="title-block">'
        '<div class="title-line">'
        f'<span class="card-title serif">{_esc(card.name)}</span>'
        f"{badge}</div>"
        f"{en_html}</div>"
    )


def _art_html(image_src: str, *, width: int, height: int) -> str:
    return (
        f'<div class="art glow" style="width:{width}px;height:{height}px;">'
        f'<img src="{_esc(image_src)}" /></div>'
    )


def _eyebrow_html(
    eyebrow: str | None,
    eyebrow_meta: str | None,
    topic: str | None,
    lucky: LuckyColor | None,
) -> str:
    head = " · ".join(
        part.strip()
        for part in (eyebrow, eyebrow_meta)
        if part and part.strip()
    )
    question = topic.strip() if topic else ""
    text = f"{head}｜{question}" if (head and question) else head or question
    lucky_html = (
        '<span class="eyebrow-sep">·</span><span>幸运色</span>'
        f'<span class="lucky-dot" style="background-color:{lucky.hex_value};">'
        f"</span><span>{_esc(lucky.name)}</span>"
        if lucky
        else ""
    )
    if not (text or lucky_html):
        return ""
    return f'<div class="eyebrow"><span>{_esc(text)}</span>{lucky_html}</div>'


def single_canvas_width(drawn: DrawnCard, *, show_major_detail: bool) -> int:
    """Return balanced logical width (rendered at 2x DPR) for single cards."""
    has_detail = bool(_drawn_detail(drawn, show_major_detail=show_major_detail))
    return 500 if has_detail else 468


def build_single_poster_html(
    drawn: DrawnCard,
    *,
    image_src: str,
    eyebrow: str | None = None,
    eyebrow_meta: str | None = None,
    topic: str | None = None,
    show_major_detail: bool = True,
    lucky: LuckyColor | None = None,
) -> str:
    """Build the single, daily, or step card HTML rendered at 2x DPR.

    ``eyebrow``, ``eyebrow_meta`` and ``topic`` merge into one quiet line
    above the title (``label · meta｜question``); ``lucky`` appends the daily
    lucky colour to that line. The artwork stays the dominant element.
    """
    card = drawn.card
    detail = _drawn_detail(drawn, show_major_detail=show_major_detail)
    body = (
        _as_sentence(detail)
        if detail
        else _minor_suit_cue(card, is_reversed=drawn.is_reversed)
    )
    badge_cls = "badge-rev" if drawn.is_reversed else "badge-up"
    badge = (
        f'<span class="badge serif {badge_cls}">'
        f"{_esc(drawn.orientation_label)}</span>"
    )
    art_w, art_h = (168, 336) if detail else (152, 304)
    return (
        '<div class="root-single">'
        f"{_art_html(image_src, width=art_w, height=art_h)}"
        '<div class="glass">'
        f"{_eyebrow_html(eyebrow, eyebrow_meta, topic, lucky)}"
        f"{_title_block_html(card, badge)}"
        f"{_hairline_html()}"
        f'<div class="kw-single serif">{_esc(_drawn_keywords(drawn))}</div>'
        f'<div class="detail-single">{_esc(body)}</div>'
        "</div></div>"
    )


def _info_block_html(
    *,
    is_reversed: bool,
    keywords: str,
    detail: str | None,
) -> str:
    label = "▼ 逆位" if is_reversed else "▲ 正位"
    text = _esc(keywords)
    if detail:
        text = f"{text}｜{_esc(_as_sentence(detail))}"
    return (
        '<div class="info-block">'
        f'<span class="info-orient serif {_accent_cls(is_reversed)}">'
        f"{label}</span> {text}</div>"
    )


def build_card_info_poster_html(
    card: TarotCard,
    *,
    image_src: str,
    show_major_detail: bool = True,
) -> str:
    """Build the encyclopedia card HTML with upright and reversed readings."""
    with_detail = show_major_detail and card.is_major
    upright = _info_block_html(
        is_reversed=False,
        keywords=card.upright_meaning,
        detail=card.detail_upright if with_detail else None,
    )
    reversed_ = _info_block_html(
        is_reversed=True,
        keywords=card.reversed_meaning,
        detail=card.detail_reversed if with_detail else None,
    )
    return (
        '<div class="root-single">'
        f"{_art_html(image_src, width=168, height=336)}"
        '<div class="glass">'
        f"{_title_block_html(card)}"
        f"{_hairline_html()}"
        f"{upright}{reversed_}"
        "</div></div>"
    )


def _bare_card_html(
    image_src: str,
    *,
    width: int,
    height: int,
    top_offset: int = 0,
) -> str:
    style = f"width:{width}px;height:{height}px;"
    if top_offset > 0:
        style = f"{style}margin-top:{top_offset}px;"
    return (
        f'<div class="bare-card glow" style="{style}">'
        f'<img src="{_esc(image_src)}" /></div>'
    )


def _reading_head_html(drawn: DrawnCard) -> str:
    """Return ``牌位 牌名(正)`` inline markup shared by captions and lines."""
    pos = drawn.position
    slot = (
        f'<span class="slot-tag serif">{_esc(pos.title)}</span> '
        if pos is not None
        else ""
    )
    orient = "逆" if drawn.is_reversed else "正"
    return (
        f"{slot}"
        f'<span class="card-tag serif">{_esc(drawn.card.name)}</span>'
        f'<span class="{_accent_cls(drawn.is_reversed)}">({orient})</span>'
    )


def _column_cell_html(
    drawn: DrawnCard,
    *,
    image_src: str,
    width: int,
    height: int,
) -> str:
    return (
        f'<div class="col-cell" style="width:{width}px;">'
        f"{_bare_card_html(image_src, width=width, height=height)}"
        f'<div class="col-caption">{_reading_head_html(drawn)} '
        f"{_esc(_drawn_keywords(drawn))}</div></div>"
    )


def _build_spread_stage_html(
    spread: SpreadSpec,
    draws: Sequence[DrawnCard],
    image_srcs: Sequence[str],
    *,
    text_layout: SpreadTextLayout,
) -> str:
    count = len(draws)
    if spread.key == "choice" and count == 5:
        order = ((2, 0), (1, 22), (0, 44), (3, 22), (4, 0))
        cards = "".join(
            _bare_card_html(
                image_srcs[i],
                width=84,
                height=168,
                top_offset=offset,
            )
            for i, offset in order
        )
        return f'<div class="row-tight">{cards}</div>'

    if count == 7:
        w, h = 88, 176
        left = "".join(
            _bare_card_html(image_srcs[i], width=w, height=h) for i in (5, 1)
        )
        mid = "".join(
            _bare_card_html(image_srcs[i], width=w, height=h) for i in (0, 6, 3)
        )
        right = "".join(
            _bare_card_html(image_srcs[i], width=w, height=h) for i in (4, 2)
        )
        return (
            '<div class="hex-stage">'
            f'<div class="hex-col-side">{left}</div>'
            f'<div class="hex-col-mid">{mid}</div>'
            f'<div class="hex-col-side">{right}</div>'
            "</div>"
        )

    w, h = (114, 228) if count <= 3 else (102, 204)
    if text_layout == "card_column":
        cells = "".join(
            _column_cell_html(
                item,
                image_src=image_srcs[idx],
                width=w,
                height=h,
            )
            for idx, item in enumerate(draws)
        )
        return f'<div class="row-tight">{cells}</div>'

    bare = "".join(
        _bare_card_html(src, width=w, height=h) for src in image_srcs
    )
    return f'<div class="row-tight">{bare}</div>'


def _build_bottom_readings_html(
    spread: SpreadSpec,
    draws: Sequence[DrawnCard],
    *,
    text_layout: SpreadTextLayout,
    show_major_detail: bool,
) -> str:
    is_2d = (spread.key == "choice" and len(draws) == 5) or len(draws) == 7
    include_kw = is_2d or text_layout == "reading_list"
    lines: list[str] = []
    for item in draws:
        detail = _drawn_detail(item, show_major_detail=show_major_detail)
        if not include_kw and not detail:
            continue
        parts = [_reading_head_html(item)]
        if include_kw:
            parts.append(_esc(_drawn_keywords(item)))
        if detail:
            sep = "｜" if include_kw else ""
            parts.append(f"{sep}{_esc(_as_sentence(detail))}")
        lines.append(f'<div class="reading-line">{" ".join(parts)}</div>')
    if not lines:
        return ""
    return f'<div class="bottom-glass">{"".join(lines)}</div>'


def spread_canvas_width(card_count: int, spread_key: str) -> int:
    """Return flush-edge logical width (rendered at 2x DPR) for spreads."""
    if spread_key == "choice" and card_count == 5:
        return 464
    if card_count == 7:
        return 400
    if card_count <= 3:
        return 374
    return 444


def build_spread_poster_html(
    spread: SpreadSpec,
    draws: Sequence[DrawnCard],
    image_srcs: Sequence[str],
    *,
    question: str | None = None,
    show_major_detail: bool = False,
    text_layout: SpreadTextLayout = "reading_list",
) -> str:
    """Build the flush-edge spread HTML: title strip, card stage, readings."""
    topic = question.strip() if (question and question.strip()) else ""
    topic_html = (
        f'<span class="spread-topic">{_esc(topic)}</span>' if topic else ""
    )
    top_html = (
        '<div class="top-strip">'
        f'<span class="spread-name serif">{_esc(spread.name)}</span>'
        f"{topic_html}</div>"
    )
    stage_html = _build_spread_stage_html(
        spread,
        draws,
        image_srcs,
        text_layout=text_layout,
    )
    bottom_html = _build_bottom_readings_html(
        spread,
        draws,
        text_layout=text_layout,
        show_major_detail=show_major_detail,
    )
    return (
        f'<div class="root-spread">{top_html}'
        f'<div class="stage-wrap">{stage_html}</div>'
        f"{bottom_html}</div>"
    )


async def _find_htmlrender_service() -> Any | None:
    try:
        manager = it(Launart)
        component = manager.get_component(_HTMLRENDER_SERVICE_ID)
    except Exception:
        return None
    stage = component.status.stage
    if stage in {"preparing"}:
        try:
            await asyncio.wait_for(
                component.status.wait_for("prepared"), timeout=5.0
            )
        except (TimeoutError, RuntimeError):
            return None
        stage = component.status.stage
    if stage in {"prepared", "blocking"}:
        return component
    return None


def _get_or_create_fallback_renderer(
    font_specs: Sequence[_FontSpec],
) -> Any:
    import takumi_py

    if _engine_state.fallback_renderer is None:
        fonts = [
            takumi_py.FontResource(
                data=path.read_bytes(),
                name=family,
                weight=weight,
                generic_family=generic,
            )
            for path, family, weight, generic in font_specs
        ]
        _engine_state.fallback_renderer = takumi_py.Renderer(
            load_default_fonts=True,
            fonts=fonts or None,
            cache_max_bytes=96 * 1024 * 1024,
        )
        for path, _, _, _ in font_specs:
            _engine_state.registered_font_paths.add(path)
        return _engine_state.fallback_renderer

    for path, family, weight, generic in font_specs:
        if path not in _engine_state.registered_font_paths:
            _engine_state.fallback_renderer.register_font(
                takumi_py.FontResource(
                    data=path.read_bytes(),
                    name=family,
                    weight=weight,
                    generic_family=generic,
                )
            )
            _engine_state.registered_font_paths.add(path)
    return _engine_state.fallback_renderer


def _prepare_render_bundle(
    images: Sequence[tuple[str, bytes]],
    *,
    theme: PosterTheme,
    backdrop_layout: BackdropLayout | None = None,
) -> _RenderBundle:
    """Resolve theme and accent, then attach the blurred aura resource."""
    card_items = [(src, data) for src, data in images if src != AURA_URI]
    thumbs = [data for _, data in card_items]
    effective: ResolvedPosterTheme = resolve_effective_theme(theme, thumbs)
    palette = extract_palette(thumbs) if thumbs else [DEFAULT_ACCENT]
    aura_bytes = build_aura_background_sync(
        thumbs,
        theme=effective,
        layout=backdrop_layout,
    )
    resources: list[_ResourceItem] = [
        (src, data, "auto") for src, data in card_items
    ]
    resources.append((AURA_URI, aura_bytes, "none"))
    return _RenderBundle(
        stylesheets=stylesheets_for(effective, palette),
        resources=resources,
    )


def _render_with_fallback_sync(
    markup: str,
    images: Sequence[tuple[str, bytes]],
    *,
    width: int,
    theme: PosterTheme,
    backdrop_layout: BackdropLayout | None,
    font_specs: Sequence[_FontSpec],
) -> bytes:
    import takumi_py

    renderer = _get_or_create_fallback_renderer(font_specs)
    bundle = _prepare_render_bundle(
        images,
        theme=theme,
        backdrop_layout=backdrop_layout,
    )
    resources = [
        takumi_py.ImageResource(src=src, data=data, cache=cache_mode)
        for src, data, cache_mode in bundle.resources
    ]
    families = [fam for _, fam, _, _ in font_specs]
    font_stack = [*families, "sans-serif"] if families else ["sans-serif"]
    return renderer.render_html(
        markup,
        stylesheets=bundle.stylesheets,
        images=resources,
        options=takumi_py.RenderOptions(
            width=math.ceil(width * _RETINA_DPR),
            height=None,
            format="png",
            device_pixel_ratio=_RETINA_DPR,
            font_families=font_stack,
            lang="zh-CN",
        ),
    )


def _inline_data_uris(
    text: str,
    resources: Sequence[_ResourceItem],
) -> str:
    lookup = {
        src: (
            f"data:{_DATA_URI_MIME};base64,"
            f"{base64.b64encode(data).decode('ascii')}"
        )
        for src, data, _ in resources
    }

    def _repl(match: re.Match[str]) -> str:
        if attr_uri := match.group(1):
            return f'src="{lookup.get(attr_uri, attr_uri)}"'
        url_uri = match.group(2) or ""
        return f"url({lookup.get(url_uri, url_uri)})"

    return _SRC_ATTR_PATTERN.sub(_repl, text)


def poster_mime(image_format: PosterFormat) -> tuple[str, str]:
    """Return ``(mime type, file extension)`` for a poster output format."""
    if image_format == "jpeg":
        return "image/jpeg", "jpg"
    return "image/png", "png"


def _encode_output_sync(
    png: bytes,
    image_format: PosterFormat,
    quality: int,
) -> bytes:
    """Keep lossless PNG, or re-encode as full-chroma (4:4:4) JPEG.

    Full-chroma subsampling keeps coloured text edges crisp; ``quality``
    only applies to JPEG.
    """
    if image_format == "png":
        return png
    with PILImage.open(BytesIO(png)) as img:
        buf = BytesIO()
        img.convert("RGB").save(
            buf,
            format="JPEG",
            quality=quality,
            subsampling=0,
            optimize=True,
        )
        return buf.getvalue()


async def _ensure_session_fonts(
    session: Any,
    font_specs: Sequence[_FontSpec],
) -> list[str]:
    families = session.registered_font_families
    for path, family, weight, generic in font_specs:
        if family in families:
            continue
        await session.register_font_file(
            path,
            name=family,
            weight=weight,
            generic_family=generic,
        )
        families = session.registered_font_families
    return _pick_font_stack(families)


async def _render_with_htmlrender_service(
    service: Any,
    markup: str,
    images: Sequence[tuple[str, bytes]],
    *,
    width: int,
    theme: PosterTheme,
    backdrop_layout: BackdropLayout | None,
    font_specs: Sequence[_FontSpec],
) -> bytes:
    from entari_plugin_htmlrender.capabilities.takumi import (
        TAKUMI,
        TakumiImageResource,
    )

    bundle = await asyncio.to_thread(
        _prepare_render_bundle,
        images,
        theme=theme,
        backdrop_layout=backdrop_layout,
    )
    sheets, prepared = bundle.stylesheets, bundle.resources
    if takumi_cap := service.capabilities.get(TAKUMI):
        async with takumi_cap.lease_session() as session:
            font_stack = await _ensure_session_fonts(session, font_specs)
            res = [
                TakumiImageResource(src=src, data=data, cache=cache_mode)
                for src, data, cache_mode in prepared
            ]
            return await session.render_html(
                markup,
                stylesheets=sheets,
                images=res,
                width=width,
                height=None,
                format="png",
                device_pixel_ratio=_RETINA_DPR,
                font_families=font_stack,
                lang="zh-CN",
            )

    from entari_plugin_htmlrender import RasterOptions

    css_inlined = _inline_data_uris("\n".join(sheets), prepared)
    body_inlined = _inline_data_uris(markup, prepared)
    doc = (
        f"<!doctype html><html><head><style>{css_inlined}</style></head>"
        f"<body>{body_inlined}</body></html>"
    )
    rendered = await service.renderer.rasterize_html(
        doc,
        raster=RasterOptions(
            width=width,
            device_pixel_ratio=_RETINA_DPR,
            format="png",
        ),
    )
    return bytes(rendered)


async def render_poster_image(
    markup: str,
    images: Sequence[tuple[str, bytes]],
    *,
    width: int,
    image_format: PosterFormat = "jpeg",
    quality: int = 92,
    theme: PosterTheme = "auto",
    backdrop_layout: BackdropLayout | None = None,
    font_path: str | None = None,
) -> bytes:
    """Render the 2x Retina frosted poster HTML to PNG or JPEG bytes.

    Prefers the shared ``entari-plugin-htmlrender`` ``TAKUMI`` session when
    loaded on ``Launart`` and falls back to an in-process ``takumi_py``
    renderer otherwise. ``width`` is in logical CSS pixels; the bitmap is
    ``width * 2`` physical pixels wide. ``quality`` (1~100) only affects
    ``jpeg``. When ``theme="auto"``, light-palette cards select ``mist`` and
    dark charcoal-gold cards select ``slate``.
    """
    font_specs = _resolve_font_specs(font_path)
    if service := await _find_htmlrender_service():
        png = await _render_with_htmlrender_service(
            service,
            markup,
            images,
            width=width,
            theme=theme,
            backdrop_layout=backdrop_layout,
            font_specs=font_specs,
        )
    else:
        png = await asyncio.to_thread(
            _render_with_fallback_sync,
            markup,
            images,
            width=width,
            theme=theme,
            backdrop_layout=backdrop_layout,
            font_specs=font_specs,
        )
    return await asyncio.to_thread(
        _encode_output_sync, png, image_format, _clamp_quality(quality)
    )


async def warmup_poster_engine(*, font_path: str | None = None) -> None:
    """Pre-register Sans/Serif CJK fonts and run a warm render on Takumi."""
    if _engine_state.warmed:
        return
    await render_poster_image(
        '<div class="card-title serif">塔罗</div><div>星象◆ · TAROT</div>',
        (),
        width=64,
        font_path=font_path,
    )
    _engine_state.warmed = True


def dispose_poster_engine() -> None:
    """Release the fallback in-process Takumi renderer on plugin dispose."""
    _engine_state.fallback_renderer = None
    _engine_state.registered_font_paths.clear()
    _engine_state.warmed = False


async def build_poster_assets(
    deck: TarotDeck,
    draws: Sequence[DrawnCard],
    *,
    tier: CardTier,
    cache_dir: Path | None = None,
) -> list[tuple[str, bytes]]:
    """Concurrently fetch pre-compressed thumbnail assets for poster markup."""
    async with asyncio.TaskGroup() as group:
        tasks = [
            group.create_task(
                get_card_thumbnail(
                    deck,
                    item.card,
                    tier=tier,
                    is_reversed=item.is_reversed,
                    cache_dir=cache_dir,
                )
            )
            for item in draws
        ]
    return [
        (
            thumbnail_resource_uri(
                item.card.card_id,
                tier=tier,
                is_reversed=item.is_reversed,
            ),
            task.result(),
        )
        for item, task in zip(draws, tasks, strict=True)
    ]
