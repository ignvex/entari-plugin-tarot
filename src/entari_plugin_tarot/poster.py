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
from PIL import ImageEnhance, ImageFilter, ImageStat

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

SpreadTextLayout: TypeAlias = Literal["reading_list", "card_column"]
PosterTheme: TypeAlias = Literal["auto", "mist", "slate"]
ResolvedPosterTheme: TypeAlias = Literal["mist", "slate"]
BackdropLayout: TypeAlias = Literal["single", "row", "choice_v", "hexagram"]

_FONTS_DIR: Final[Path] = DEFAULT_ASSETS_DIR / "fonts"
_SANS_FONT_PATH: Final[Path] = _FONTS_DIR / "NotoSansSC-Regular.woff2"
_SERIF_FONT_PATH: Final[Path] = _FONTS_DIR / "NotoSerifSC-Bold.woff2"
_SANS_FAMILY: Final[str] = "Noto Sans SC"
_SERIF_FAMILY: Final[str] = "Noto Serif SC"
_DEFAULT_TAKUMI_FONTS: Final[frozenset[str]] = frozenset(
    {"Geist", "Geist Mono"}
)
_HTMLRENDER_SERVICE_ID: Final[str] = "htmlrender.runtime"
_DATA_URI_MIME: Final[str] = "image/webp"
_AURA_URI: Final[str] = "tarot://thumb/aura/bg.webp"
_RETINA_DPR: Final[float] = 2.0
_SRC_ATTR_PATTERN: Final[re.Pattern[str]] = re.compile(
    r'(?:src="((?:tarot://thumb/)[^"]+)"|url\(((?:tarot://thumb/)[^)]+)\))'
)

_SUIT_CUES: Final[tuple[tuple[str, str], ...]] = (
    ("权杖", "火之权杖 · 主掌行动力、热忱、创造与意志推进"),
    ("圣杯", "水之圣杯 · 主掌情感流动、直觉、共鸣与人际连结"),
    ("宝剑", "风之宝剑 · 主掌理性锋芒、决断、思辨与破局沟通"),
    ("星币", "土之星币 · 主掌现实根基、物质积累、耐心与兑现"),
)

_LAYOUT_CSS: Final[str] = """
* {
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}
body {
  font-family: "Noto Sans SC", sans-serif;
  font-weight: 400;
}
.root-single {
  width: 100%;
  padding: 10px;
  background-image: url(tarot://thumb/aura/bg.webp);
  background-size: cover;
  background-position: center;
  display: flex;
  flex-direction: row;
  align-items: stretch;
  gap: 12px;
}
.root-spread {
  width: 100%;
  padding: 0;
  background-image: url(tarot://thumb/aura/bg.webp);
  background-size: cover;
  background-position: center;
  display: flex;
  flex-direction: column;
  gap: 0;
}
.stage-wrap {
  width: 100%;
  padding: 6px 4px;
  display: flex;
  flex-direction: column;
  align-items: center;
}
.art-single-lg {
  width: 144px;
  height: 288px;
  flex-shrink: 0;
  border-radius: 8px;
  overflow: hidden;
  align-self: center;
  display: flex;
  box-shadow: 0 5px 16px rgba(14, 26, 40, 0.20);
}
.art-single-lg img {
  width: 144px;
  height: 288px;
  object-fit: cover;
}
.art-single-sm {
  width: 126px;
  height: 252px;
  flex-shrink: 0;
  border-radius: 8px;
  overflow: hidden;
  align-self: center;
  display: flex;
  box-shadow: 0 5px 16px rgba(14, 26, 40, 0.20);
}
.art-single-sm img {
  width: 126px;
  height: 252px;
  object-fit: cover;
}
.art-info {
  width: 144px;
  height: 288px;
  flex-shrink: 0;
  border-radius: 8px;
  overflow: hidden;
  align-self: center;
  display: flex;
  box-shadow: 0 5px 16px rgba(14, 26, 40, 0.20);
}
.art-info img {
  width: 144px;
  height: 288px;
  object-fit: cover;
}
.glass-single {
  flex: 1;
  border-radius: 10px;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 8px;
  backdrop-filter: blur(24px) saturate(135%);
}
.eyebrow {
  font-size: 11px;
  letter-spacing: 0.4px;
  line-height: 1.35;
}
.title-block {
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.title-line {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.card-title {
  font-family: "Noto Serif SC", "Noto Sans SC", serif;
  font-size: 25px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: 0.5px;
}
.card-en {
  font-size: 12px;
  letter-spacing: 0.6px;
}
.badge-up, .badge-rev {
  padding: 2px 8px;
  border-radius: 5px;
  font-size: 11px;
  font-family: "Noto Serif SC", "Noto Sans SC", serif;
  font-weight: 700;
}
.hairline {
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 6px;
  margin: 2px 0;
}
.hairline-bar {
  flex: 1;
  height: 1px;
}
.hairline-gem {
  font-size: 8px;
}
.kw-single {
  font-family: "Noto Serif SC", "Noto Sans SC", serif;
  font-size: 14.5px;
  font-weight: 700;
  line-height: 1.5;
}
.detail-single {
  font-size: 12.5px;
  line-height: 1.62;
}
.info-block {
  font-size: 12px;
  line-height: 1.52;
}
.info-orient {
  font-family: "Noto Serif SC", "Noto Sans SC", serif;
  font-weight: 700;
}
.top-strip {
  width: 100%;
  border-radius: 0;
  padding: 7px 10px;
  display: flex;
  flex-direction: row;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  backdrop-filter: blur(20px) saturate(130%);
}
.spread-name {
  font-family: "Noto Serif SC", "Noto Sans SC", serif;
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.4px;
}
.spread-topic {
  font-size: 11px;
}
.row-tight {
  display: flex;
  flex-direction: row;
  justify-content: center;
  align-items: flex-start;
  gap: 4px;
  width: 100%;
}
.bare-card {
  border-radius: 5px;
  overflow: hidden;
  display: flex;
  flex-shrink: 0;
  box-shadow: 0 3px 10px rgba(14, 26, 40, 0.18);
}
.bare-card img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.hex-stage {
  display: flex;
  flex-direction: row;
  justify-content: center;
  align-items: center;
  gap: 12px;
  padding: 2px 0;
  width: 100%;
}
.hex-col-side {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 24px;
}
.hex-col-mid {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 5px;
}
.col-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
}
.col-caption {
  border-radius: 5px;
  padding: 4px 5px;
  width: 100%;
  font-size: 10.5px;
  line-height: 1.38;
  backdrop-filter: blur(18px) saturate(130%);
}
.bottom-glass {
  width: 100%;
  border-radius: 0;
  padding: 8px 10px 9px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  backdrop-filter: blur(22px) saturate(130%);
}
.reading-line {
  font-size: 11.5px;
  line-height: 1.48;
}
.slot-tag, .card-tag {
  font-family: "Noto Serif SC", "Noto Sans SC", serif;
  font-weight: 700;
}
"""

_THEME_SLATE_CSS: Final[str] = """
body { background-color: #161e29; color: #f3f7fb; }
.art-single-lg, .art-single-sm, .art-info, .bare-card {
  border: 1px solid rgba(255, 255, 255, 0.24);
}
.glass-single, .col-caption {
  background-color: rgba(12, 17, 26, 0.30);
  border: 1px solid rgba(255, 255, 255, 0.18);
}
.top-strip {
  background-color: rgba(14, 20, 30, 0.22);
  border-bottom: 1px solid rgba(255, 255, 255, 0.15);
}
.bottom-glass {
  background-color: rgba(10, 14, 22, 0.32);
  border-top: 1px solid rgba(255, 255, 255, 0.14);
}
.eyebrow, .card-en, .spread-topic { color: rgba(232, 241, 250, 0.80); }
.card-title, .spread-name, .card-tag { color: #ffffff; }
.hairline-bar { background-color: rgba(255, 255, 255, 0.18); }
.hairline-gem { color: #f5ce85; }
.kw-single { color: #f9e3b4; }
.detail-single, .info-block, .reading-line, .col-caption {
  color: rgba(240, 245, 250, 0.92);
}
.slot-tag, .up-accent { color: #f5ce85; }
.rev-accent { color: #8ad4f7; }
.badge-up {
  color: #f7d48e;
  background-color: rgba(245, 206, 133, 0.18);
  border: 1px solid rgba(245, 206, 133, 0.44);
}
.badge-rev {
  color: #8ed6f8;
  background-color: rgba(138, 212, 247, 0.18);
  border: 1px solid rgba(138, 212, 247, 0.44);
}
"""

_THEME_MIST_CSS: Final[str] = """
body { background-color: #e4ecf3; color: #122130; }
.art-single-lg, .art-single-sm, .art-info, .bare-card {
  border: 1px solid rgba(36, 60, 84, 0.22);
}
.glass-single, .col-caption {
  background-color: rgba(255, 255, 255, 0.28);
  border: 1px solid rgba(255, 255, 255, 0.48);
}
.top-strip {
  background-color: rgba(255, 255, 255, 0.22);
  border-bottom: 1px solid rgba(255, 255, 255, 0.42);
}
.bottom-glass {
  background-image: linear-gradient(
    180deg,
    rgba(255, 255, 255, 0.13),
    rgba(22, 36, 52, 0.10)
  );
  border-top: 1px solid rgba(255, 255, 255, 0.36);
}
.eyebrow, .card-en, .spread-topic { color: #243a4f; }
.card-title, .spread-name, .card-tag { color: #0c1926; }
.hairline-bar { background-color: rgba(28, 52, 76, 0.18); }
.hairline-gem { color: #8a590c; }
.kw-single { color: #5c3a04; }
.detail-single, .info-block, .reading-line, .col-caption { color: #152638; }
.slot-tag, .up-accent { color: #734906; }
.rev-accent { color: #0d527a; }
.badge-up {
  color: #704606;
  background-color: rgba(196, 140, 44, 0.18);
  border: 1px solid rgba(164, 112, 24, 0.42);
}
.badge-rev {
  color: #0e537c;
  background-color: rgba(32, 124, 180, 0.16);
  border: 1px solid rgba(32, 124, 180, 0.38);
}
"""


@dataclass(slots=True)
class _PosterEngineState:
    fallback_renderer: Any = None
    registered_font_paths: set[Path] = field(default_factory=set)
    warmed: bool = False


_engine_state = _PosterEngineState()


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _clamp_quality(quality: int) -> int:
    return max(1, min(100, quality))


def _stylesheets_for(theme: ResolvedPosterTheme) -> list[str]:
    theme_css = _THEME_MIST_CSS if theme == "mist" else _THEME_SLATE_CSS
    return [_LAYOUT_CSS, theme_css]


def _infer_backdrop_layout(card_count: int) -> BackdropLayout:
    if card_count <= 1:
        return "single"
    if card_count == 7:
        return "hexagram"
    if card_count == 5:
        return "choice_v"
    return "row"


def _resolve_font_specs(
    custom_font_path: str | None,
) -> list[tuple[Path, str, int, Literal["sans-serif", "serif"]]]:
    if custom_font_path and custom_font_path.strip():
        candidate = Path(custom_font_path).expanduser().resolve()
        if candidate.is_file():
            return [(candidate, _SANS_FAMILY, 400, "sans-serif")]
    specs: list[tuple[Path, str, int, Literal["sans-serif", "serif"]]] = []
    if _SANS_FONT_PATH.is_file():
        specs.append((_SANS_FONT_PATH, _SANS_FAMILY, 400, "sans-serif"))
    if _SERIF_FONT_PATH.is_file():
        specs.append((_SERIF_FONT_PATH, _SERIF_FAMILY, 700, "serif"))
    return specs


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


def _minor_suit_cue(card: TarotCard, *, is_reversed: bool) -> str:
    orient_note = (
        "逆位之时能量易内敛、迟滞或失衡，宜审慎收敛、避免盲目逞强。"
        if is_reversed
        else "正位之时牌面能量顺畅显现，宜顺势而为、把握当下契机。"
    )
    for prefix, cue in _SUIT_CUES:
        if card.name.startswith(prefix):
            return f"{cue}。{orient_note}"
    return orient_note


def _extract_scene_crop(raw: bytes) -> PILImage.Image:
    with PILImage.open(BytesIO(raw)) as im:
        rgb = im.convert("RGB")
        w, h = rgb.size
        box = (int(w * 0.05), int(h * 0.05), int(w * 0.95), int(h * 0.93))
        return rgb.crop(box)


def card_mean_luminance(raw: bytes) -> float:
    """Return 0..255 mean grayscale luminance of a card thumbnail."""
    crop = _extract_scene_crop(raw)
    gray = crop.convert("L").resize((24, 48), PILImage.Resampling.BILINEAR)
    return float(ImageStat.Stat(gray).mean[0])


def resolve_effective_theme(
    theme: PosterTheme,
    card_thumbs: Sequence[bytes],
) -> ResolvedPosterTheme:
    """Resolve ``auto`` into ``mist`` (light) or ``slate`` (dark) by palette.

    Light/silver-cyan cards (Major Arcana, Cups, Pentacles) and balanced mixed
    spreads use ``mist``; dark charcoal-gold cards (Wands, Swords) and spreads
    where strictly more than half of the drawn cards are dark use ``slate``.
    """
    if theme == "mist" or theme == "slate":
        return theme
    if not card_thumbs:
        return "mist"
    dark_count = sum(
        1 for raw in card_thumbs if card_mean_luminance(raw) < 128.0
    )
    return "slate" if dark_count * 2 > len(card_thumbs) else "mist"


def _compose_row_scene(crops: Sequence[PILImage.Image]) -> PILImage.Image:
    stage_w, stage_h = 240, 220
    stage = PILImage.new("RGB", (stage_w, stage_h))
    count = len(crops)
    col_w = max(1, (stage_w + count - 1) // count)
    for idx, crop in enumerate(crops):
        patch = crop.resize((col_w + 16, stage_h), PILImage.Resampling.BILINEAR)
        stage.paste(patch, (max(0, idx * col_w - 8), 0))
    return stage


def _compose_choice_v_scene(crops: Sequence[PILImage.Image]) -> PILImage.Image:
    if len(crops) != 5:
        return _compose_row_scene(crops)
    ordered = (crops[2], crops[1], crops[0], crops[3], crops[4])
    shifts = (-18, 0, 20, 0, -18)
    stage = PILImage.new("RGB", (250, 215))
    for idx, (crop, shift) in enumerate(zip(ordered, shifts, strict=True)):
        tall = crop.resize((64, 255), PILImage.Resampling.BILINEAR)
        patch = tall.crop((0, 20 - shift, 64, 235 - shift))
        stage.paste(patch, (max(0, idx * 50 - 7), 0))
    return stage


def _compose_hexagram_scene(crops: Sequence[PILImage.Image]) -> PILImage.Image:
    if len(crops) != 7:
        return _compose_row_scene(crops)
    stage = PILImage.new("RGB", (222, 420))
    rs = PILImage.Resampling.BILINEAR
    stage.paste(crops[5].resize((80, 178), rs), (0, 0))
    stage.paste(crops[1].resize((80, 170), rs), (0, 172))
    stage.paste(crops[4].resize((80, 178), rs), (142, 0))
    stage.paste(crops[2].resize((80, 170), rs), (142, 172))
    stage.paste(crops[0].resize((86, 124), rs), (68, 0))
    stage.paste(crops[6].resize((86, 126), rs), (68, 118))
    stage.paste(crops[3].resize((86, 122), rs), (68, 238))
    bot_mid = crops[3].resize((84, 88), rs)
    bot_left = PILImage.blend(crops[1].resize((84, 88), rs), bot_mid, 0.58)
    bot_right = PILImage.blend(crops[2].resize((84, 88), rs), bot_mid, 0.58)
    stage.paste(bot_left, (0, 332))
    stage.paste(bot_right, (138, 332))
    stage.paste(bot_mid, (69, 332))
    return stage


def _compose_spatial_scene(
    crops: Sequence[PILImage.Image],
    layout: BackdropLayout,
) -> PILImage.Image:
    if layout == "single" or len(crops) == 1:
        base = (
            crops[0]
            .resize((240, 264), PILImage.Resampling.BILINEAR)
            .crop((0, 55, 240, 209))
        )
        left = crops[0].resize((106, 154), PILImage.Resampling.BILINEAR)
        base.paste(left, (0, 0))
        return base
    if layout == "hexagram":
        return _compose_hexagram_scene(crops)
    if layout == "choice_v":
        return _compose_choice_v_scene(crops)
    return _compose_row_scene(crops)


def _apply_vertical_depth(
    img: PILImage.Image,
    *,
    top_scale: float,
    bottom_scale: float,
) -> PILImage.Image:
    w, h = img.size
    grad_1d = PILImage.new("L", (1, h))
    denom = max(1, h - 1)
    grad_1d.putdata(
        [
            max(
                0,
                min(
                    255,
                    round(
                        255.0
                        * (top_scale + (bottom_scale - top_scale) * (y / denom))
                        / top_scale
                    ),
                ),
            )
            for y in range(h)
        ]
    )
    mask = grad_1d.resize((w, h), PILImage.Resampling.BILINEAR)
    lifted = ImageEnhance.Brightness(img).enhance(top_scale)
    floor_bg = PILImage.new("RGB", (w, h), (18, 28, 40))
    return PILImage.composite(lifted, floor_bg, mask)


def build_aura_background_sync(
    card_thumbs: Sequence[bytes],
    *,
    theme: ResolvedPosterTheme = "mist",
    layout: BackdropLayout | None = None,
) -> bytes:
    """Expand drawn card artworks spatially into an Apple-Music blurred WebP."""
    if not card_thumbs:
        base_color = (232, 239, 246) if theme == "mist" else (24, 34, 48)
        blank = PILImage.new("RGB", (64, 64), base_color)
        buf = BytesIO()
        blank.save(buf, format="WEBP", quality=75)
        return buf.getvalue()

    kind = layout or _infer_backdrop_layout(len(card_thumbs))
    crops = [_extract_scene_crop(raw) for raw in card_thumbs]
    stage = _compose_spatial_scene(crops, kind)
    rich_factor = 1.52 if kind == "single" else 1.38
    rich = ImageEnhance.Color(stage).enhance(rich_factor)
    radius = 38 if kind == "hexagram" else 34
    blurred = rich.filter(ImageFilter.GaussianBlur(radius=radius))

    if theme == "mist":
        lut = [max(118, min(246, round(112 + 0.64 * i))) for i in range(256)]
        toned = blurred.point(lut * 3)
        if kind == "hexagram":
            toned = _apply_vertical_depth(
                toned, top_scale=1.03, bottom_scale=0.86
            )
        elif kind != "single":
            toned = _apply_vertical_depth(
                toned, top_scale=1.01, bottom_scale=0.95
            )
    else:
        lut = [max(20, min(110, round(18 + 0.44 * i))) for i in range(256)]
        toned = blurred.point(lut * 3)

    out = BytesIO()
    toned.save(out, format="WEBP", quality=82, method=4)
    return out.getvalue()


def single_canvas_width(drawn: DrawnCard, *, show_major_detail: bool) -> int:
    """Return balanced logical width (rendered at 2x DPR) for single cards."""
    has_detail = (
        show_major_detail
        and drawn.card.is_major
        and bool(
            drawn.card.detail_reversed
            if drawn.is_reversed
            else drawn.card.detail_upright
        )
    )
    return 480 if has_detail else 448


def build_single_poster_html(
    drawn: DrawnCard,
    *,
    image_src: str,
    eyebrow: str | None = None,
    show_major_detail: bool = True,
) -> str:
    """Build poised editorial single/daily card HTML rendered at 2x DPR."""
    card = drawn.card
    badge_cls = "badge-rev" if drawn.is_reversed else "badge-up"
    keywords = (
        card.reversed_meaning if drawn.is_reversed else card.upright_meaning
    )
    detail = (
        (card.detail_reversed if drawn.is_reversed else card.detail_upright)
        if (show_major_detail and card.is_major)
        else None
    )
    art_cls = "art-single-lg" if detail else "art-single-sm"
    eyebrow_html = (
        f'<div class="eyebrow">{_esc(eyebrow.strip())}</div>'
        if (eyebrow and eyebrow.strip())
        else ""
    )
    en_html = (
        f'<div class="card-en">{_esc(card.english_name)}</div>'
        if card.english_name
        else ""
    )
    body_text = detail or _minor_suit_cue(card, is_reversed=drawn.is_reversed)
    return (
        '<div class="root-single">'
        f'<div class="{art_cls}"><img src="{_esc(image_src)}" /></div>'
        '<div class="glass-single">'
        f"{eyebrow_html}"
        '<div class="title-block">'
        '<div class="title-line">'
        f'<span class="card-title">{_esc(card.name)}</span>'
        f'<span class="{badge_cls}">{_esc(drawn.orientation_label)}</span>'
        "</div>"
        f"{en_html}"
        "</div>"
        '<div class="hairline"><span class="hairline-gem">◆</span>'
        '<div class="hairline-bar"></div></div>'
        f'<div class="kw-single">{_esc(keywords)}</div>'
        f'<div class="detail-single">{_esc(body_text)}</div>'
        "</div></div>"
    )


def build_card_info_poster_html(
    card: TarotCard,
    *,
    image_src: str,
    show_major_detail: bool = True,
) -> str:
    """Build poised encyclopedia card HTML without redundant numeric IDs."""
    en_html = (
        f'<div class="card-en">{_esc(card.english_name)}</div>'
        if card.english_name
        else ""
    )
    up_text = _esc(card.upright_meaning)
    rev_text = _esc(card.reversed_meaning)
    if show_major_detail and card.is_major:
        if card.detail_upright:
            up_text = f"{up_text}｜{_esc(card.detail_upright)}"
        if card.detail_reversed:
            rev_text = f"{rev_text}｜{_esc(card.detail_reversed)}"
    return (
        '<div class="root-single">'
        f'<div class="art-info"><img src="{_esc(image_src)}" /></div>'
        '<div class="glass-single">'
        '<div class="title-block">'
        f'<div class="card-title">{_esc(card.name)}</div>'
        f"{en_html}"
        "</div>"
        '<div class="hairline"><span class="hairline-gem">◆</span>'
        '<div class="hairline-bar"></div></div>'
        '<div class="info-block">'
        f'<span class="info-orient up-accent">▲ 正位</span> {up_text}</div>'
        '<div class="info-block">'
        f'<span class="info-orient rev-accent">▼ 逆位</span> {rev_text}</div>'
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
        f'<div class="bare-card" style="{style}">'
        f'<img src="{_esc(image_src)}" /></div>'
    )


def _column_cell_html(
    drawn: DrawnCard,
    *,
    image_src: str,
    width: int,
    height: int,
) -> str:
    card = drawn.card
    pos = drawn.position
    pos_html = (
        f'<span class="slot-tag">{_esc(pos.title)}</span> '
        if pos is not None
        else ""
    )
    orient = "逆" if drawn.is_reversed else "正"
    accent = "rev-accent" if drawn.is_reversed else "up-accent"
    kw = card.reversed_meaning if drawn.is_reversed else card.upright_meaning
    return (
        f'<div class="col-cell" style="width:{width}px;">'
        f"{_bare_card_html(image_src, width=width, height=height)}"
        '<div class="col-caption">'
        f"{pos_html}"
        f'<span class="card-tag">{_esc(card.name)}</span>'
        f'<span class="{accent}">({orient})</span> '
        f"{_esc(kw)}</div></div>"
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
        card = item.card
        detail = (
            (card.detail_reversed if item.is_reversed else card.detail_upright)
            if (show_major_detail and card.is_major)
            else None
        )
        if not include_kw and not detail:
            continue
        orient = "逆" if item.is_reversed else "正"
        accent = "rev-accent" if item.is_reversed else "up-accent"
        kw = card.reversed_meaning if item.is_reversed else card.upright_meaning
        parts: list[str] = []
        if item.position is not None:
            parts.append(
                f'<span class="slot-tag">{_esc(item.position.title)}</span>'
            )
        parts.append(
            f'<span class="card-tag">{_esc(card.name)}</span>'
            f'<span class="{accent}">({orient})</span>'
        )
        if include_kw:
            parts.append(_esc(kw))
        if detail:
            sep = "｜" if include_kw else ""
            parts.append(f"{sep}{_esc(detail)}")
        lines.append(f'<div class="reading-line">{" ".join(parts)}</div>')
    if not lines:
        return ""
    return f'<div class="bottom-glass">{"".join(lines)}</div>'


def spread_canvas_width(card_count: int, spread_key: str) -> int:
    """Return flush-edge logical width (rendered at 2x DPR) for spreads."""
    if spread_key == "choice" and card_count == 5:
        return 444
    if card_count == 7:
        return 392
    if card_count <= 3:
        return 358
    return 428


def build_spread_poster_html(
    spread: SpreadSpec,
    draws: Sequence[DrawnCard],
    image_srcs: Sequence[str],
    *,
    question: str | None = None,
    show_major_detail: bool = False,
    text_layout: SpreadTextLayout = "reading_list",
) -> str:
    """Build flush-edge multi-card HTML without numbers or duplicate labels."""
    topic = question.strip() if (question and question.strip()) else ""
    topic_html = (
        f'<span class="spread-topic">{_esc(topic)}</span>' if topic else ""
    )
    top_html = (
        '<div class="top-strip">'
        f'<span class="spread-name">{_esc(spread.name)}</span>'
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
    font_specs: Sequence[tuple[Path, str, int, Literal["sans-serif", "serif"]]],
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


def _prepare_resources_with_aura(
    images: Sequence[tuple[str, bytes]],
    *,
    theme: PosterTheme,
    backdrop_layout: BackdropLayout | None = None,
) -> tuple[
    ResolvedPosterTheme,
    list[tuple[str, bytes, Literal["auto", "none"]]],
]:
    thumbs = [data for src, data in images if src != _AURA_URI]
    effective = resolve_effective_theme(theme, thumbs)
    aura_bytes = build_aura_background_sync(
        thumbs,
        theme=effective,
        layout=backdrop_layout,
    )
    items: list[tuple[str, bytes, Literal["auto", "none"]]] = [
        (src, data, "auto") for src, data in images if src != _AURA_URI
    ]
    items.append((_AURA_URI, aura_bytes, "none"))
    return effective, items


def _render_with_fallback_sync(
    markup: str,
    images: Sequence[tuple[str, bytes]],
    *,
    width: int,
    quality: int,
    theme: PosterTheme,
    backdrop_layout: BackdropLayout | None,
    font_specs: Sequence[tuple[Path, str, int, Literal["sans-serif", "serif"]]],
) -> bytes:
    import takumi_py

    renderer = _get_or_create_fallback_renderer(font_specs)
    effective, prepared = _prepare_resources_with_aura(
        images,
        theme=theme,
        backdrop_layout=backdrop_layout,
    )
    resources = [
        takumi_py.ImageResource(src=src, data=data, cache=cache_mode)
        for src, data, cache_mode in prepared
    ]
    families = [fam for _, fam, _, _ in font_specs]
    font_stack = [*families, "sans-serif"] if families else ["sans-serif"]
    return renderer.render_html(
        markup,
        stylesheets=_stylesheets_for(effective),
        images=resources,
        options=takumi_py.RenderOptions(
            width=math.ceil(width * _RETINA_DPR),
            height=None,
            format="webp",
            quality=quality,
            device_pixel_ratio=_RETINA_DPR,
            font_families=font_stack,
            lang="zh-CN",
        ),
    )


def _inline_data_uris(
    text: str,
    resources: Sequence[tuple[str, bytes, Literal["auto", "none"]]],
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


def _transcode_to_webp_sync(raw: bytes, quality: int) -> bytes:
    with PILImage.open(BytesIO(raw)) as img:
        buf = BytesIO()
        img.save(buf, format="WEBP", quality=quality, method=4)
        return buf.getvalue()


async def _ensure_session_fonts(
    session: Any,
    font_specs: Sequence[tuple[Path, str, int, Literal["sans-serif", "serif"]]],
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
    quality: int,
    theme: PosterTheme,
    backdrop_layout: BackdropLayout | None,
    font_specs: Sequence[tuple[Path, str, int, Literal["sans-serif", "serif"]]],
) -> bytes:
    from entari_plugin_htmlrender.capabilities.takumi import (
        TAKUMI,
        TakumiImageResource,
    )

    effective, prepared = await asyncio.to_thread(
        _prepare_resources_with_aura,
        images,
        theme=theme,
        backdrop_layout=backdrop_layout,
    )
    sheets = _stylesheets_for(effective)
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
                format="webp",
                quality=quality,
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
    return await asyncio.to_thread(
        _transcode_to_webp_sync, bytes(rendered), quality
    )


async def render_poster_webp(
    markup: str,
    images: Sequence[tuple[str, bytes]],
    *,
    width: int,
    quality: int = 88,
    theme: PosterTheme = "auto",
    backdrop_layout: BackdropLayout | None = None,
    font_path: str | None = None,
) -> bytes:
    """Render 2x Retina spatial card-backdrop frosted HTML card to WebP.

    Prefers the shared ``entari-plugin-htmlrender`` ``TAKUMI`` session when
    loaded on ``Launart`` and falls back to an in-process ``takumi_py``
    renderer otherwise. ``width`` is specified in logical CSS pixels; the
    returned WebP bitmap is rendered at ``2.0`` DPR (``width * 2`` physical
    pixels wide). When ``theme="auto"``, light-palette cards select ``mist``
    and dark charcoal-gold cards select ``slate``.
    """
    q = _clamp_quality(quality)
    font_specs = _resolve_font_specs(font_path)
    if service := await _find_htmlrender_service():
        return await _render_with_htmlrender_service(
            service,
            markup,
            images,
            width=width,
            quality=q,
            theme=theme,
            backdrop_layout=backdrop_layout,
            font_specs=font_specs,
        )
    return await asyncio.to_thread(
        _render_with_fallback_sync,
        markup,
        images,
        width=width,
        quality=q,
        theme=theme,
        backdrop_layout=backdrop_layout,
        font_specs=font_specs,
    )


async def warmup_poster_engine(*, font_path: str | None = None) -> None:
    """Pre-register Sans/Serif CJK fonts and run a warm render on Takumi."""
    if _engine_state.warmed:
        return
    await render_poster_webp(
        '<div class="card-title">塔罗</div><div>星象◆</div>',
        (),
        width=64,
        quality=80,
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
