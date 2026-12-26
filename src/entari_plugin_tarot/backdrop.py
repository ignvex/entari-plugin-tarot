# cspell:words Arcana redmean webp
"""Apple-Music style spatial backdrops and card palettes."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from io import BytesIO
from typing import Final, Literal, TypeAlias

from PIL import Image as PILImage
from PIL import ImageEnhance, ImageFilter, ImageStat

PosterTheme: TypeAlias = Literal["auto", "mist", "slate"]
ResolvedPosterTheme: TypeAlias = Literal["mist", "slate"]
BackdropLayout: TypeAlias = Literal["single", "row", "choice_v", "hexagram"]
RGB: TypeAlias = tuple[int, int, int]

DEFAULT_ACCENT: Final[RGB] = (212, 162, 76)
_HUE_BUCKETS: Final[int] = 12


@dataclass(frozen=True, slots=True)
class LuckyColor:
    """Traditional Chinese colour name matched to a card's vivid palette."""

    name: str
    hex_value: str


_LUCKY_PALETTE: Final[tuple[tuple[str, RGB], ...]] = (
    ("月白", (214, 236, 240)),
    ("天青", (135, 181, 209)),
    ("群青", (76, 108, 179)),
    ("黛蓝", (66, 80, 102)),
    ("青碧", (72, 192, 163)),
    ("竹青", (120, 146, 98)),
    ("松花", (188, 230, 114)),
    ("鹅黄", (255, 241, 67)),
    ("藤黄", (255, 182, 30)),
    ("琥珀", (202, 105, 36)),
    ("珊瑚", (255, 127, 80)),
    ("海棠", (219, 90, 107)),
    ("胭脂", (157, 41, 51)),
    ("丁香", (204, 164, 227)),
    ("绛紫", (140, 67, 86)),
)


def infer_backdrop_layout(card_count: int) -> BackdropLayout:
    """Infer the spatial backdrop layout from the number of drawn cards."""
    if card_count <= 1:
        return "single"
    if card_count == 7:
        return "hexagram"
    if card_count == 5:
        return "choice_v"
    return "row"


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


def _vivid_pixels(raw: bytes) -> Iterator[tuple[RGB, int, int]]:
    """Yield ``(rgb, hue, saturation)`` for saturated mid-tone pixels."""
    small = _extract_scene_crop(raw).resize(
        (24, 48), PILImage.Resampling.BILINEAR
    )
    rgb_raw = small.tobytes()
    hsv_raw = small.convert("HSV").tobytes()
    for idx in range(0, len(rgb_raw), 3):
        hue, sat, val = hsv_raw[idx : idx + 3]
        if sat >= 80 and 60 <= val <= 248:
            r, g, b = rgb_raw[idx : idx + 3]
            yield (r, g, b), hue, sat


def extract_palette(
    card_thumbs: Sequence[bytes],
    *,
    count: int = 2,
) -> list[RGB]:
    """Return up to ``count`` dominant vivid colours, heaviest first.

    Saturated mid-tone pixels are grouped into 12 hue buckets weighted by
    saturation; each returned colour is the weighted mean of one bucket.
    Returns ``[DEFAULT_ACCENT]`` when the artwork is almost monochrome.
    """
    weights = [0] * _HUE_BUCKETS
    sums = [[0, 0, 0] for _ in range(_HUE_BUCKETS)]
    for raw in card_thumbs:
        for (r, g, b), hue, sat in _vivid_pixels(raw):
            bucket = hue * _HUE_BUCKETS // 256
            weights[bucket] += sat
            acc = sums[bucket]
            acc[0] += r * sat
            acc[1] += g * sat
            acc[2] += b * sat
    ranked = sorted(range(_HUE_BUCKETS), key=weights.__getitem__, reverse=True)
    palette = [
        _bucket_mean(sums[idx], weights[idx])
        for idx in ranked[:count]
        if weights[idx] > 0
    ]
    return palette or [DEFAULT_ACCENT]


def _bucket_mean(acc: Sequence[int], weight: int) -> RGB:
    r, g, b = (round(channel / weight) for channel in acc)
    return r, g, b


def extract_accent_rgb(card_thumbs: Sequence[bytes]) -> RGB:
    """Return the single most dominant vivid colour of the cards."""
    return extract_palette(card_thumbs, count=1)[0]


def _redmean_distance(a: RGB, b: RGB) -> float:
    r_mean = (a[0] + b[0]) / 2
    dr, dg, db = a[0] - b[0], a[1] - b[1], a[2] - b[2]
    return (
        (2 + r_mean / 256) * dr * dr
        + 4 * dg * dg
        + (2 + (255 - r_mean) / 256) * db * db
    )


def pick_lucky_color(card_thumb: bytes) -> LuckyColor:
    """Match a card's dominant vivid colour to a traditional colour name."""
    accent = extract_accent_rgb((card_thumb,))
    name, rgb = min(
        _LUCKY_PALETTE,
        key=lambda item: _redmean_distance(item[1], accent),
    )
    return LuckyColor(name=name, hex_value="#{:02x}{:02x}{:02x}".format(*rgb))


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


def _compose_single_scene(crop: PILImage.Image) -> PILImage.Image:
    base = crop.resize((240, 264), PILImage.Resampling.BILINEAR).crop(
        (0, 55, 240, 209)
    )
    left = crop.resize((106, 154), PILImage.Resampling.BILINEAR)
    base.paste(left, (0, 0))
    return base


def _compose_spatial_scene(
    crops: Sequence[PILImage.Image],
    layout: BackdropLayout,
) -> PILImage.Image:
    if layout == "single" or len(crops) == 1:
        return _compose_single_scene(crops[0])
    if layout == "hexagram":
        return _compose_hexagram_scene(crops)
    if layout == "choice_v":
        return _compose_choice_v_scene(crops)
    return _compose_row_scene(crops)


def _fluid_swirl(
    stage: PILImage.Image, layout: BackdropLayout
) -> PILImage.Image:
    """Blend a mirrored copy like Apple Music's drifting artwork layers.

    The mirror axis preserves each layout's spatial reading direction: rows
    keep left/right placement, the hexagram keeps top/bottom depth.
    """
    if layout == "hexagram":
        mirrored = stage.transpose(PILImage.Transpose.FLIP_LEFT_RIGHT)
    elif layout == "single":
        mirrored = stage.transpose(PILImage.Transpose.ROTATE_180)
    else:
        mirrored = stage.transpose(PILImage.Transpose.FLIP_TOP_BOTTOM)
    return PILImage.blend(stage, mirrored, 0.28)


def _apply_vertical_depth(
    img: PILImage.Image,
    *,
    top_scale: float,
    bottom_scale: float,
) -> PILImage.Image:
    w, h = img.size
    denom = max(1, h - 1)
    ramp = (
        top_scale + (bottom_scale - top_scale) * (y / denom) for y in range(h)
    )
    grad_1d = PILImage.new("L", (1, h))
    grad_1d.putdata(
        [max(0, min(255, round(255.0 * s / top_scale))) for s in ramp]
    )
    mask = grad_1d.resize((w, h), PILImage.Resampling.BILINEAR)
    lifted = ImageEnhance.Brightness(img).enhance(top_scale)
    floor_bg = PILImage.new("RGB", (w, h), (18, 28, 40))
    return PILImage.composite(lifted, floor_bg, mask)


def _tone_mist(img: PILImage.Image, kind: BackdropLayout) -> PILImage.Image:
    pearl = PILImage.new("RGB", img.size, (250, 248, 244))
    toned = PILImage.blend(img, pearl, 0.30)
    toned = ImageEnhance.Color(toned).enhance(1.45)
    if kind == "hexagram":
        return _apply_vertical_depth(toned, top_scale=1.04, bottom_scale=0.84)
    if kind != "single":
        return _apply_vertical_depth(toned, top_scale=1.02, bottom_scale=0.94)
    return toned


def _tone_slate(img: PILImage.Image) -> PILImage.Image:
    lut = [max(14, min(118, round(12 + 0.46 * i))) for i in range(256)]
    toned = img.point(lut * 3)
    return ImageEnhance.Color(toned).enhance(1.32)


def build_aura_background_sync(
    card_thumbs: Sequence[bytes],
    *,
    theme: ResolvedPosterTheme = "mist",
    layout: BackdropLayout | None = None,
) -> bytes:
    """Expand drawn card artworks spatially into an Apple-Music blurred WebP.

    Cards are tiled by their real position, saturated, mirrored into a soft
    fluid swirl, and Gaussian-blurred; ``mist`` lifts toward pearl while
    ``slate`` sinks into a deep, still-colourful midnight.
    """
    if not card_thumbs:
        base_color = (236, 238, 242) if theme == "mist" else (20, 26, 38)
        blank = PILImage.new("RGB", (64, 64), base_color)
        buf = BytesIO()
        blank.save(buf, format="WEBP", quality=75)
        return buf.getvalue()

    kind = layout or infer_backdrop_layout(len(card_thumbs))
    crops = [_extract_scene_crop(raw) for raw in card_thumbs]
    stage = _fluid_swirl(_compose_spatial_scene(crops, kind), kind)
    rich = ImageEnhance.Color(stage).enhance(1.85 if kind == "single" else 1.6)
    radius = 40 if kind == "hexagram" else 36
    blurred = rich.filter(ImageFilter.GaussianBlur(radius=radius))
    toned = (
        _tone_mist(blurred, kind) if theme == "mist" else _tone_slate(blurred)
    )

    out = BytesIO()
    toned.save(out, format="WEBP", quality=82, method=4)
    return out.getvalue()
