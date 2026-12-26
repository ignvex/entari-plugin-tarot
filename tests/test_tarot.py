# cspell:words alconna Arcana currsize entari htmlrender letoderea localdata
# cspell:words onebot pytest satori takumi Tarots webp
"""Unit and end-to-end event-bus tests for entari-plugin-tarot."""

from __future__ import annotations

import ast
import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import arclet.letoderea as le
import pytest
import takumi_py
from arclet.entari import MessageCreatedEvent, command
from arclet.entari.config import EntariConfig
from arclet.entari.localdata import local_data
from arclet.entari.plugin import (
    find_plugin,
    get_plugins,
    load_plugin,
    reload_plugin,
    unload_plugin,
)
from arclet.entari.session import EntariProtocol
from arclet.letoderea.utils import set_event_loop
from PIL import Image as PILImage
from PIL import ImageChops
from satori import Api, ChannelType
from satori.client.account import Account, ApiInfo
from satori.model import (
    Channel,
    Event,
    Guild,
    Login,
    LoginStatus,
    Member,
    MessageObject,
    Role,
    User,
)

from entari_plugin_tarot.backdrop import (
    LuckyColor,
    extract_palette,
    pick_lucky_color,
)
from entari_plugin_tarot.cache import (
    clear_thumbnail_cache,
    get_card_thumbnail,
    thumbnail_cache_size,
    thumbnail_resource_uri,
    warmup_deck_thumbnails,
)
from entari_plugin_tarot.daily import (
    get_or_draw_daily,
    read_daily_record,
    reset_daily_record,
)
from entari_plugin_tarot.deck import (
    SPREADS,
    DrawnCard,
    PickValidationError,
    SpreadNotFoundError,
    draw_single,
    draw_spread,
    find_card,
    find_spread,
    load_deck,
    parse_pick_numbers,
    resolve_card_image_path,
)
from entari_plugin_tarot.poster import (
    _resolve_font_specs,
    build_card_info_poster_html,
    build_single_poster_html,
    build_spread_poster_html,
    card_english_title,
    dispose_poster_engine,
    poster_mime,
    render_poster_image,
    resolve_effective_theme,
    single_canvas_width,
    spread_canvas_width,
)
from entari_plugin_tarot.render import (
    clear_image_cache,
    encode_card_bytes,
    image_cache_info,
    load_card_image,
)


class RecordingProtocol(EntariProtocol):
    """Test protocol capturing outbound Satori MESSAGE_CREATE payloads."""

    sent_messages: list[tuple[str, str]]

    def __init__(self, account: Account[RecordingProtocol]) -> None:
        self.sent_messages = []
        super().__init__(account)

    async def call_api(
        self,
        action: str | Api,
        params: dict[str, Any] | None = None,
        multipart: bool = False,
        method: str = "POST",
    ) -> Any:
        # Satori ApiProtocol.call_api annotates `dict` upstream, whereas
        # MESSAGE_CREATE returns `list[dict]` at runtime (see session.py:214).
        action_key = action.value if isinstance(action, Api) else action
        payload = params or {}
        if action_key == Api.MESSAGE_CREATE.value:
            channel_id = str(payload.get("channel_id", ""))
            content = str(payload.get("content", ""))
            self.sent_messages.append((channel_id, content))
            idx = len(self.sent_messages)
            return [{"id": f"out-{idx}", "content": content}]
        return []


@dataclass(slots=True)
class TarotHarness:
    """Real Entari event-bus harness backed by ``RecordingProtocol``."""

    login: Login
    account: Account[RecordingProtocol]
    protocol: RecordingProtocol
    seq: int = 0

    async def close(self) -> None:
        """Close underlying aiohttp ClientSession created by ApiProtocol."""
        await self.protocol.session.close()

    @classmethod
    def create(cls) -> TarotHarness:
        set_event_loop(asyncio.get_running_loop())
        login = Login(
            sn=1,
            status=LoginStatus.ONLINE,
            adapter="satori",
            platform="onebot",
            user=User(id="bot-1", name="TarotBot"),
        )
        account: Account[RecordingProtocol] = Account(
            login,
            ApiInfo(),
            [],
            RecordingProtocol,
        )
        return cls(login=login, account=account, protocol=account.protocol)

    async def send_user_message(
        self,
        content: str,
        *,
        user_id: str = "user-1",
        channel_id: str = "group-1",
        direct: bool = False,
        roles: list[str] | None = None,
    ) -> list[str]:
        """Publish a ``MessageCreatedEvent`` and return newly sent texts."""
        self.seq += 1
        ch_type = ChannelType.DIRECT if direct else ChannelType.TEXT
        channel = Channel(id=channel_id, type=ch_type)
        guild = None if direct else Guild(id="guild-1")
        user = User(id=user_id, name=f"User-{user_id}")
        member = (
            None
            if direct
            else Member(
                user=user,
                roles=[Role(id=r) for r in (roles or ["member"])],
            )
        )
        msg_obj = MessageObject(
            id=f"in-{self.seq}",
            content=content,
            channel=channel,
            guild=guild,
            member=member,
            user=user,
        )
        origin = Event(
            type="message-created",
            timestamp=datetime.now(),
            login=self.login,
            channel=channel,
            guild=guild,
            member=member,
            message=msg_obj,
            user=user,
            sn=self.seq,
        )
        start = len(self.protocol.sent_messages)
        await le.publish(MessageCreatedEvent(self.account, origin))
        new_items = self.protocol.sent_messages[start:]
        return [text for _, text in new_items]


def _make_harness_config(
    tmp_path: Path,
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg: dict[str, Any] = {
        "cooldown_seconds": 0.0,
        "pick_timeout_seconds": 5.0,
        "warmup_on_startup": False,
    }
    if extra:
        cfg.update(extra)
    return cfg


@pytest.fixture()
async def entari_harness(tmp_path: Path) -> AsyncIterator[TarotHarness]:
    """Initialize isolated localdata, Entari config, and tarot plugin."""
    old_base = local_data.base_dir
    old_global = local_data.global_path
    local_data.global_path = False
    local_data.base_dir = str(tmp_path / ".entari_store")

    cfg_file = tmp_path / "entari.yml"
    cfg_file.write_text("basic:\n  prefix: ['/']\n", encoding="utf-8")
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    loaded = load_plugin(
        "entari_plugin_tarot",
        config=_make_harness_config(tmp_path),
    )
    assert bool(loaded), "Failed to load entari_plugin_tarot"
    harness = TarotHarness.create()
    try:
        yield harness
    finally:
        await harness.close()
        unload_plugin("entari_plugin_tarot")
        dispose_poster_engine()
        clear_thumbnail_cache()
        local_data.base_dir = old_base
        local_data.global_path = old_global


def test_python_312_syntax_compatibility() -> None:
    """Ensure every source and test module parses under Python 3.12 grammar."""
    repo_root = Path(__file__).resolve().parent.parent
    targets = [
        *sorted((repo_root / "src").rglob("*.py")),
        *sorted((repo_root / "tests").rglob("*.py")),
    ]
    assert len(targets) >= 7
    for py_file in targets:
        source = py_file.read_text(encoding="utf-8")
        ast.parse(source, filename=str(py_file), feature_version=(3, 12))


def test_deck_integrity_and_upright_only_assets() -> None:
    """Verify 78 upright cards exist, Reverse/ is gone, and #21 World fixed."""
    deck = load_deck()
    assert len(deck.cards) == 78
    assert not (deck.assets_dir / "Reverse").exists()
    majors = [c for c in deck.cards if c.is_major]
    minors = [c for c in deck.cards if not c.is_major]
    assert len(majors) == 22
    assert len(minors) == 56

    world = deck.by_id[21]
    assert world.name == "世界"
    assert world.english_name == "The World"
    assert world.image_rel_path == "MajorArcana/21.png"

    hierophant = deck.by_id[5]
    assert hierophant.english_name == "The Hierophant"

    sans_file = deck.assets_dir / "fonts" / "NotoSansSC-Regular.woff2"
    serif_file = deck.assets_dir / "fonts" / "NotoSerifSC-Bold.woff2"
    assert sans_file.is_file()
    assert serif_file.is_file()
    assert sans_file.stat().st_size < 10 * 1024 * 1024
    assert serif_file.stat().st_size < 10 * 1024 * 1024

    for card in deck.cards:
        up_path = resolve_card_image_path(deck, card)
        assert up_path.is_file()
        if card.is_major:
            assert card.english_name is not None
            assert card.detail_upright is not None
            assert "  " not in card.detail_upright
            assert card.detail_reversed is not None
            assert "  " not in card.detail_reversed


async def test_thumbnail_warmup_rotation_and_cache_tiers(
    tmp_path: Path,
) -> None:
    """Verify all 312 low-res thumbnails pre-warm cleanly without mutating."""
    deck = load_deck()
    cache_dir = tmp_path / "thumbs"
    clear_thumbnail_cache()
    assert thumbnail_cache_size() == 0

    cups_ace_path = resolve_card_image_path(deck, deck.by_id[22])
    orig_bytes_before = cups_ace_path.read_bytes()

    cold = await warmup_deck_thumbnails(
        deck,
        max_workers=4,
        cache_dir=cache_dir,
    )
    assert cold.total_items == 312
    assert cold.generated == 312
    assert cold.elapsed_seconds < 20.0
    assert thumbnail_cache_size() == 312
    assert cups_ace_path.read_bytes() == orig_bytes_before

    clear_thumbnail_cache()
    warm_disk = await warmup_deck_thumbnails(
        deck,
        max_workers=4,
        cache_dir=cache_dir,
    )
    assert warm_disk.disk_hits == 312
    assert warm_disk.generated == 0
    assert warm_disk.elapsed_seconds < 2.0

    up_bytes = await get_card_thumbnail(
        deck,
        deck.by_id[22],
        tier="spread",
        is_reversed=False,
        cache_dir=cache_dir,
    )
    rev_bytes = await get_card_thumbnail(
        deck,
        deck.by_id[22],
        tier="spread",
        is_reversed=True,
        cache_dir=cache_dir,
    )
    assert up_bytes[:4] == b"RIFF" and up_bytes[8:12] == b"WEBP"
    assert rev_bytes[:4] == b"RIFF" and rev_bytes[8:12] == b"WEBP"
    with (
        PILImage.open(BytesIO(up_bytes)) as im_up,
        PILImage.open(BytesIO(rev_bytes)) as im_rev,
    ):
        assert im_up.size == (228, 456)
        assert im_rev.size == (228, 456)
        assert im_up.getpixel((20, 20)) != im_rev.getpixel((20, 20))

    uri_up = thumbnail_resource_uri(22, tier="spread", is_reversed=False)
    uri_rev = thumbnail_resource_uri(22, tier="spread", is_reversed=True)
    assert uri_up != uri_rev
    clear_thumbnail_cache()


def test_takumi_css_rotate_180_vs_prerotated() -> None:
    """Empirically verify Takumi CSS rotate(180deg) matches PIL ROTATE_180."""
    deck = load_deck()
    src_path = resolve_card_image_path(deck, deck.by_id[22])
    with PILImage.open(src_path) as im:
        thumb = im.convert("RGB").resize(
            (220, 440), PILImage.Resampling.LANCZOS
        )
        buf_up = BytesIO()
        thumb.save(buf_up, format="PNG")
        buf_rev = BytesIO()
        thumb.transpose(PILImage.Transpose.ROTATE_180).save(
            buf_rev, format="PNG"
        )

    renderer = takumi_py.Renderer(load_default_fonts=True)
    opts = takumi_py.RenderOptions(
        width=220,
        height=440,
        format="png",
        device_pixel_ratio=1.0,
    )
    pre_png = renderer.render_html(
        '<div style="width:220px;height:440px;display:flex;'
        'overflow:hidden;border-radius:10px;">'
        '<img src="tarot://pre" style="width:220px;height:440px;'
        'object-fit:cover;" /></div>',
        images=[
            takumi_py.ImageResource(
                src="tarot://pre", data=buf_rev.getvalue(), cache="none"
            )
        ],
        options=opts,
    )
    css_png = renderer.render_html(
        '<div style="width:220px;height:440px;display:flex;'
        'overflow:hidden;border-radius:10px;">'
        '<img src="tarot://up" style="width:220px;height:440px;'
        'object-fit:cover;transform:rotate(180deg);" /></div>',
        images=[
            takumi_py.ImageResource(
                src="tarot://up", data=buf_up.getvalue(), cache="none"
            )
        ],
        options=opts,
    )
    with (
        PILImage.open(BytesIO(pre_png)) as im_pre,
        PILImage.open(BytesIO(css_png)) as im_css,
    ):
        diff = ImageChops.difference(
            im_pre.convert("RGB"), im_css.convert("RGB")
        )
        assert diff.getbbox() is None


async def test_poster_html_escaping_and_spread_layouts(
    tmp_path: Path,
) -> None:
    """Verify user topic HTML escaping and both spread text layout modes."""
    deck = load_deck()
    spread = find_spread("圣三角")
    draws = tuple(
        DrawnCard(card=deck.by_id[cid], is_reversed=rev, position=pos)
        for (cid, rev), pos in zip(
            [(19, False), (22, True), (50, False)],
            spread.positions,
            strict=True,
        )
    )
    assets: list[tuple[str, bytes]] = []
    for item in draws:
        data = await get_card_thumbnail(
            deck,
            item.card,
            tier="spread",
            is_reversed=item.is_reversed,
            cache_dir=tmp_path,
        )
        assets.append(
            (
                thumbnail_resource_uri(
                    item.card.card_id,
                    tier="spread",
                    is_reversed=item.is_reversed,
                ),
                data,
            )
        )
    srcs = [src for src, _ in assets]
    width = spread_canvas_width(len(draws), spread.key)
    for layout in ("card_column", "reading_list"):
        for theme in ("auto", "mist", "slate"):
            markup = build_spread_poster_html(
                spread,
                draws,
                srcs,
                question="<script>alert(1)</script> & 事业",
                show_major_detail=True,
                text_layout=layout,  # type: ignore[arg-type]
            )
            assert "<script>" not in markup
            assert "&lt;script&gt;" in markup
            webp = await render_poster_image(
                markup,
                assets,
                width=width,
                quality=88,
                theme=theme,  # type: ignore[arg-type]
            )
            assert webp[:3] == b"\xff\xd8\xff"
            assert len(webp) < 400_000
            with PILImage.open(BytesIO(webp)) as rendered_im:
                assert rendered_im.width == width * 2


async def test_adaptive_card_theme_and_spatial_glass_gradients(
    tmp_path: Path,
) -> None:
    """Verify white->mist / black->slate auto theme and directional glass."""
    deck = load_deck()
    white_thumbs = [
        await get_card_thumbnail(
            deck,
            deck.by_id[cid],
            tier="spread",
            is_reversed=False,
            cache_dir=tmp_path,
        )
        for cid in (0, 17, 19, 21, 22, 36)
    ]
    black_thumbs = [
        await get_card_thumbnail(
            deck,
            deck.by_id[cid],
            tier="spread",
            is_reversed=False,
            cache_dir=tmp_path,
        )
        for cid in (50, 67)
    ]
    for wt in white_thumbs:
        assert resolve_effective_theme("auto", (wt,)) == "mist"
    for bt in black_thumbs:
        assert resolve_effective_theme("auto", (bt,)) == "slate"
    assert (
        resolve_effective_theme(
            "auto", (white_thumbs[2], white_thumbs[4], black_thumbs[0])
        )
        == "mist"
    )
    assert (
        resolve_effective_theme(
            "auto", (black_thumbs[0], black_thumbs[1], white_thumbs[0])
        )
        == "slate"
    )

    tri = find_spread("圣三角")
    tri_draws = tuple(
        DrawnCard(card=deck.by_id[cid], is_reversed=rev, position=pos)
        for (cid, rev), pos in zip(
            [(19, False), (22, True), (50, False)],
            tri.positions,
            strict=True,
        )
    )
    tri_assets = [
        (
            thumbnail_resource_uri(
                d.card.card_id, tier="spread", is_reversed=d.is_reversed
            ),
            await get_card_thumbnail(
                deck,
                d.card,
                tier="spread",
                is_reversed=d.is_reversed,
                cache_dir=tmp_path,
            ),
        )
        for d in tri_draws
    ]
    tri_webp = await render_poster_image(
        build_spread_poster_html(
            tri, tri_draws, [s for s, _ in tri_assets], question="事业"
        ),
        tri_assets,
        width=spread_canvas_width(3, tri.key),
        theme="auto",
        backdrop_layout="row",
    )
    with PILImage.open(BytesIO(tri_webp)) as im:
        gray = im.convert("L")
        w, h = gray.size
        left_patch = gray.crop((10, 6, w // 4, 24))
        right_patch = gray.crop((w * 3 // 4, 6, w - 10, 24))
        left_mean = sum(left_patch.tobytes()) / (
            left_patch.width * left_patch.height
        )
        right_mean = sum(right_patch.tobytes()) / (
            right_patch.width * right_patch.height
        )
        assert left_mean > right_mean + 20.0

    hexa = find_spread("六芒星")
    hexa_draws = tuple(
        DrawnCard(card=deck.by_id[cid], is_reversed=rev, position=pos)
        for (cid, rev), pos in zip(
            [
                (1, False),
                (22, True),
                (17, False),
                (50, False),
                (36, True),
                (18, False),
                (21, False),
            ],
            hexa.positions,
            strict=True,
        )
    )
    hexa_assets = [
        (
            thumbnail_resource_uri(
                d.card.card_id, tier="spread", is_reversed=d.is_reversed
            ),
            await get_card_thumbnail(
                deck,
                d.card,
                tier="spread",
                is_reversed=d.is_reversed,
                cache_dir=tmp_path,
            ),
        )
        for d in hexa_draws
    ]
    hexa_webp = await render_poster_image(
        build_spread_poster_html(
            hexa, hexa_draws, [s for s, _ in hexa_assets], question="半年运势"
        ),
        hexa_assets,
        width=spread_canvas_width(7, hexa.key),
        theme="auto",
        backdrop_layout="hexagram",
    )
    with PILImage.open(BytesIO(hexa_webp)) as im:
        gray = im.convert("L")
        w, h = gray.size
        top_patch = gray.crop((w // 4, 6, w * 3 // 4, 24))
        bot_patch = gray.crop((w // 4, h - 28, w * 3 // 4, h - 8))
        top_mean = sum(top_patch.tobytes()) / (
            top_patch.width * top_patch.height
        )
        bot_mean = sum(bot_patch.tobytes()) / (
            bot_patch.width * bot_patch.height
        )
        assert top_mean > bot_mean + 20.0


def test_poster_markup_and_output_formats() -> None:
    """Verify the restored text layout, Minor titles, and output formats."""
    deck = load_deck()
    assert card_english_title(deck.by_id[19]) == "The Sun"
    assert card_english_title(deck.by_id[50]) == "Ace of Swords"
    assert card_english_title(deck.by_id[48]) == "Queen of Pentacles"
    assert card_english_title(deck.by_id[73]) == "Ten of Wands"
    assert poster_mime("jpeg") == ("image/jpeg", "jpg")
    assert poster_mime("png") == ("image/png", "png")

    sun = DrawnCard(card=deck.by_id[19], is_reversed=False)
    markup = build_single_poster_html(
        sun,
        image_src="tarot://thumb/x.webp",
        topic="<b>面试</b>",
    )
    assert '<div class="eyebrow"><span>&lt;b&gt;面试&lt;/b&gt;</span>' in markup
    assert "活力充沛、生机、远景明朗、积极" in markup
    assert 'class="badge serif badge-up"' in markup
    assert "chip" not in markup and "pill" not in markup
    assert "；" not in markup and "无忧无虑。" in markup
    assert "width:168px;height:336px;" in markup
    assert single_canvas_width(sun, show_major_detail=True) > (
        single_canvas_width(sun, show_major_detail=False)
    )

    death_rev = DrawnCard(card=deck.by_id[13], is_reversed=True)
    death_html = build_single_poster_html(
        death_rev,
        image_src="tarot://thumb/y.webp",
        eyebrow="圣三角牌阵 · 结果",
        eyebrow_meta="3/3",
        topic="感情",
        lucky=LuckyColor(name="天青", hex_value="#87b5d1"),
    )
    assert "圣三角牌阵 · 结果 · 3/3｜感情" in death_html
    assert 'class="badge serif badge-rev"' in death_html
    assert "死心的事" in death_html
    assert "background-color:#87b5d1;" in death_html and "天青" in death_html

    minor = DrawnCard(card=deck.by_id[50], is_reversed=False)
    minor_html = build_single_poster_html(minor, image_src="tarot://t.webp")
    assert 'class="eyebrow"' not in minor_html
    assert "Ace of Swords" in minor_html and "风之宝剑 · 主掌" in minor_html

    info_html = build_card_info_poster_html(
        deck.by_id[0], image_src="tarot://i.webp"
    )
    assert "▲ 正位" in info_html and "▼ 逆位" in info_html

    choice = find_spread("二选一")
    draws = tuple(
        DrawnCard(card=deck.by_id[cid], is_reversed=cid % 2 == 0, position=p)
        for cid, p in zip((1, 22, 17, 50, 36), choice.positions, strict=True)
    )
    spread_html = build_spread_poster_html(
        choice,
        draws,
        [f"tarot://s{i}.webp" for i in range(5)],
        show_major_detail=True,
    )
    assert spread_html.count('class="reading-line"') == 5
    assert '<span class="slot-tag serif">求问者现状</span>' in spread_html
    assert '<span class="rev-accent">(逆)</span>' in spread_html


async def test_palette_and_lucky_color(tmp_path: Path) -> None:
    """Verify palette extraction and lucky colour naming."""
    deck = load_deck()
    sun_thumb = await get_card_thumbnail(
        deck,
        deck.by_id[19],
        tier="single",
        is_reversed=False,
        cache_dir=tmp_path,
    )
    palette = extract_palette((sun_thumb,), count=2)
    assert 1 <= len(palette) <= 2
    assert all(0 <= ch <= 255 for rgb in palette for ch in rgb)
    lucky = pick_lucky_color(sun_thumb)
    assert lucky == pick_lucky_color(sun_thumb)
    assert lucky.hex_value.startswith("#") and len(lucky.hex_value) == 7

    flat = BytesIO()
    PILImage.new("RGB", (64, 128), (128, 128, 128)).save(flat, format="PNG")
    assert extract_palette((flat.getvalue(),)) == [(212, 162, 76)]


def test_bundled_poster_font_specs() -> None:
    """Verify the Song, Kai, and Cinzel bundles and the font_path override."""
    specs = _resolve_font_specs(None)
    families = {family: weight for _, family, weight, _ in specs}
    assert families == {
        "Noto Sans SC": 400,
        "Noto Serif SC": 700,
        "Tarot WenKai": 400,
        "Cinzel": 600,
    }
    custom = specs[2][0]
    override = _resolve_font_specs(str(custom))
    assert override == [(custom, "Noto Sans SC", 400, "sans-serif")]


async def test_webp_magic_bytes_180_rotation_and_lru_cache() -> None:
    """Verify RIFF/WEBP magic bytes, 180-deg pixel transpose, and LRU cache."""
    deck = load_deck()
    clear_image_cache()
    assert image_cache_info().currsize == 0

    webp_up, mime_up = encode_card_bytes(
        deck,
        deck.by_id[21],
        is_reversed=False,
        image_format="webp",
        webp_quality=90,
    )
    webp_rev, mime_rev = encode_card_bytes(
        deck,
        deck.by_id[64],
        is_reversed=True,
        image_format="webp",
        webp_quality=90,
    )
    assert mime_up == "image/webp"
    assert mime_rev == "image/webp"
    assert webp_up[:4] == b"RIFF" and webp_up[8:12] == b"WEBP"
    assert webp_rev[:4] == b"RIFF" and webp_rev[8:12] == b"WEBP"

    before_hits = image_cache_info().hits
    cached_bytes, _ = encode_card_bytes(
        deck,
        deck.by_id[64],
        is_reversed=True,
        image_format="webp",
        webp_quality=90,
    )
    assert cached_bytes is webp_rev
    assert image_cache_info().hits == before_hits + 1

    satori_webp = await load_card_image(
        deck,
        deck.by_id[21],
        is_reversed=True,
        image_format="webp",
        webp_quality=85,
    )
    assert satori_webp.src.startswith("data:image/webp;base64,")

    fool = deck.by_id[0]
    raw_disk = resolve_card_image_path(deck, fool).read_bytes()
    orig_up, orig_up_mime = encode_card_bytes(
        deck,
        fool,
        is_reversed=False,
        image_format="original",
    )
    orig_rev, orig_rev_mime = encode_card_bytes(
        deck,
        fool,
        is_reversed=True,
        image_format="original",
    )
    assert orig_up_mime == "image/png"
    assert orig_rev_mime == "image/png"
    assert orig_up == raw_disk
    assert orig_rev.startswith(b"\x89PNG\r\n\x1a\n")

    with (
        PILImage.open(BytesIO(orig_up)) as im_up,
        PILImage.open(BytesIO(orig_rev)) as im_rev,
    ):
        assert im_up.size == im_rev.size
        width, height = im_up.size
        sample_coords = ((15, 25), (width // 3, height // 4), (width - 7, 19))
        for px, py in sample_coords:
            assert im_up.getpixel((px, py)) == im_rev.getpixel(
                (width - 1 - px, height - 1 - py)
            )


async def test_localdata_daily_cache_reset_and_cross_day_rollover(
    tmp_path: Path,
) -> None:
    """Verify daily_tarot.json cache, reset deletion, and timezone rollover."""
    deck = load_deck()
    store = tmp_path / "daily_tarot.json"

    day1_utc = datetime(2026, 12, 24, 15, 30, tzinfo=timezone.utc)
    draw_a1, label1 = await get_or_draw_daily(
        deck,
        platform="onebot",
        user_id="u1",
        timezone_name="Asia/Shanghai",
        store_path=store,
        now=day1_utc,
    )
    draw_a2, _ = await get_or_draw_daily(
        deck,
        platform="onebot",
        user_id="u1",
        timezone_name="Asia/Shanghai",
        store_path=store,
        now=day1_utc,
    )
    assert label1 == "2026-12-24"
    assert draw_a1 == draw_a2

    await get_or_draw_daily(
        deck,
        platform="onebot",
        user_id="u2",
        timezone_name="Asia/Shanghai",
        store_path=store,
        now=day1_utc,
    )
    disk_day1 = json.loads(store.read_text(encoding="utf-8"))
    assert disk_day1["date"] == "2026-12-24"
    assert set(disk_day1["records"].keys()) == {"onebot:u1", "onebot:u2"}

    deleted = await reset_daily_record(
        platform="onebot",
        user_id="u1",
        timezone_name="Asia/Shanghai",
        store_path=store,
        now=day1_utc,
    )
    assert deleted is True
    after_reset = json.loads(store.read_text(encoding="utf-8"))
    assert set(after_reset["records"].keys()) == {"onebot:u2"}

    day2_utc = datetime(2026, 12, 24, 16, 30, tzinfo=timezone.utc)
    stale = await read_daily_record(
        deck,
        platform="onebot",
        user_id="u2",
        timezone_name="Asia/Shanghai",
        store_path=store,
        now=day2_utc,
    )
    assert stale is None
    rolled_disk = json.loads(store.read_text(encoding="utf-8"))
    assert rolled_disk == {"date": "2026-12-25", "records": {}}


def test_card_aliases_spreads_and_pick_validation() -> None:
    """Verify synonym resolution, spread lookup, and pick number validation."""
    deck = load_deck()
    assert find_card(deck, "0") == deck.by_id[0]
    assert find_card(deck, "#21") == deck.by_id[21]
    assert find_card(deck, "The Fool") == deck.by_id[0]
    assert find_card(deck, "圣杯皇后") == deck.by_id[34]
    assert find_card(deck, "圣杯1") == deck.by_id[22]
    assert find_card(deck, "金币ACE") == deck.by_id[36]
    assert find_card(deck, "星星") == deck.by_id[17]
    assert find_card(deck, "节欲") == deck.by_id[14]
    assert find_card(deck, "高塔") == deck.by_id[16]
    assert find_card(deck, "完全不存在的卡牌") is None

    assert find_spread(None).key == "triangle"
    assert find_spread("四元素").key == "elements"
    assert len(SPREADS) == 5
    with pytest.raises(SpreadNotFoundError):
        find_spread("未知牌阵")

    assert parse_pick_numbers("3, 21 78", required_count=3, max_index=78) == (
        3,
        21,
        78,
    )
    with pytest.raises(PickValidationError):
        parse_pick_numbers("1 2", required_count=3, max_index=78)
    with pytest.raises(PickValidationError):
        parse_pick_numbers("1 1 2", required_count=3, max_index=78)
    with pytest.raises(PickValidationError):
        parse_pick_numbers("1 2 79", required_count=3, max_index=78)

    only_majors = [draw_single(deck, major_only=True) for _ in range(25)]
    assert all(d.card.is_major for d in only_majors)

    spread_draws = draw_spread(
        deck,
        find_spread("六芒星"),
        pick_indices=(1, 10, 20, 30, 40, 50, 60),
    )
    assert len(spread_draws) == 7
    assert len({d.card.card_id for d in spread_draws}) == 7


async def test_entari_schema_generation_and_hot_reload(
    entari_harness: TarotHarness,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify EntariConfig.generate_schema and reload_plugin succeed cleanly."""
    assert entari_harness.account is not None
    plg = find_plugin("entari_plugin_tarot")
    assert plg is not None
    schema = plg.config_schema()
    props = schema["properties"]
    assert props["render_mode"]["enum"] == ["poster", "classic"]
    assert set(props["poster_theme"]["enum"]) == {"auto", "mist", "slate"}
    assert set(props["spread_text_layout"]["enum"]) == {
        "card_column",
        "reading_list",
    }
    assert props["image_format"]["enum"] == ["webp", "original"]
    assert props["spread_reveal_mode"]["enum"] == ["combined", "step"]
    assert "natural_filter" in props

    monkeypatch.chdir(tmp_path)
    EntariConfig.instance.generate_schema(get_plugins())
    schema_path = tmp_path / "entari.schema.json"
    assert schema_path.is_file()
    full_schema = json.loads(schema_path.read_text(encoding="utf-8"))
    tarot_entry = full_schema["properties"]["plugins"]["properties"][
        "entari_plugin_tarot"
    ]
    assert tarot_entry["properties"]["render_mode"]["enum"] == [
        "poster",
        "classic",
    ]

    await reload_plugin("entari_plugin_tarot")
    reloaded = find_plugin("entari_plugin_tarot")
    assert reloaded is not None
    replies = await entari_harness.send_user_message("/tarot")
    assert len(replies) == 1
    assert 'src="data:image/jpeg;base64,' in replies[0]


async def test_poster_mode_commands_and_classic_mode(
    tmp_path: Path,
) -> None:
    """Verify default poster JPEG output across commands and classic mode."""
    old_base = local_data.base_dir
    old_global = local_data.global_path
    local_data.global_path = False
    local_data.base_dir = str(tmp_path / ".entari_store")

    cfg_file = tmp_path / "entari_poster.yml"
    cfg_file.write_text("basic:\n  prefix: ['/']\n", encoding="utf-8")
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    load_plugin(
        "entari_plugin_tarot",
        config=_make_harness_config(tmp_path, extra={"render_mode": "poster"}),
    )
    harness = TarotHarness.create()
    try:
        single = await harness.send_user_message("/tarot")
        assert len(single) == 1
        assert single[0].startswith('<img src="data:image/jpeg;base64,')

        daily = await harness.send_user_message("今日塔罗", user_id="u-p1")
        assert len(daily) == 1
        assert daily[0].startswith('<img src="data:image/jpeg;base64,')

        spread = await harness.send_user_message(
            "/tarot spread 四要素 新项目推进"
        )
        assert len(spread) == 1
        assert spread[0].count('src="data:image/jpeg;base64,') == 1

        info = await harness.send_user_message("查塔罗 21")
        assert len(info) == 1
        assert info[0].startswith('<img src="data:image/jpeg;base64,')

        steps = await harness.send_user_message(
            "/tarot spread 时间之流 年度规划 --step"
        )
        assert len(steps) == 3
    finally:
        await harness.close()
        unload_plugin("entari_plugin_tarot")

    load_plugin(
        "entari_plugin_tarot",
        config=_make_harness_config(tmp_path, extra={"render_mode": "classic"}),
    )
    harness_c = TarotHarness.create()
    try:
        bare = await harness_c.send_user_message("/tarot")
        assert len(bare) == 1
        assert "🔮 塔罗单牌指引" in bare[0]
        assert 'src="data:image/' in bare[0] and "image/webp" not in bare[0]

        EntariConfig.instance.basic.prefix = []
        bare_no_cfg_prefix = await harness_c.send_user_message("/tarot")
        assert len(bare_no_cfg_prefix) == 1

        EntariConfig.instance.basic.prefix = ["$"]
        bare_slash = await harness_c.send_user_message("/tarot")
        bare_cn = await harness_c.send_user_message("/塔罗")
        bare_dollar = await harness_c.send_user_message("$tarot")
        unprefixed = await harness_c.send_user_message("tarot")
        assert len(bare_slash) == 1
        assert len(bare_cn) == 1
        assert len(bare_dollar) == 1
        assert unprefixed == []

        EntariConfig.instance.basic.prefix = ["/"]
        topic_msg = await harness_c.send_user_message("/tarot 今天的发布顺利吗")
        assert "🔮 占卜主题：今天的发布顺利吗" in topic_msg[0]

        major_msg = await harness_c.send_user_message("/tarot -m 架构评审")
        assert "详解：" in major_msg[0]

        spread_c = await harness_c.send_user_message(
            "/tarot spread 四要素 新项目推进"
        )
        assert "四要素牌阵｜主题：新项目推进" in spread_c[0]
        assert spread_c[0].count('src="data:image/') == 4
        assert "image/webp" not in spread_c[0]

        exec_res = await command.execute("tarot info 星币皇后")
        assert exec_res is not None
        assert "星币王后" in str(exec_res)
    finally:
        await harness_c.close()
        unload_plugin("entari_plugin_tarot")
        local_data.base_dir = old_base
        local_data.global_path = old_global


async def test_hotwords_regex_and_admin_reset_filters(
    tmp_path: Path,
) -> None:
    """Verify fullmatch, localdata cache, regex_origin(), and @admins()."""
    old_base = local_data.base_dir
    old_global = local_data.global_path
    local_data.global_path = False
    local_data.base_dir = str(tmp_path / ".entari_store")

    cfg_file = tmp_path / "entari_hw.yml"
    cfg_file.write_text("basic:\n  prefix: ['/']\n", encoding="utf-8")
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    load_plugin(
        "entari_plugin_tarot",
        config=_make_harness_config(tmp_path, extra={"render_mode": "classic"}),
    )
    harness = TarotHarness.create()
    try:
        d1 = await harness.send_user_message("今日塔罗", user_id="u-daily")
        d2 = await harness.send_user_message("每日塔罗", user_id="u-daily")
        assert len(d1) == 1
        assert d1 == d2
        assert "✨ 今日塔罗运势" in d1[0]

        daily_file = local_data.get_data_file("tarot", "daily_tarot.json")
        assert daily_file.is_file()
        persisted = json.loads(daily_file.read_text(encoding="utf-8"))
        assert "onebot:u-daily" in persisted["records"]

        lookup = await harness.send_user_message("查塔罗 21")
        assert len(lookup) == 1
        assert "世界 (The World)" in lookup[0]

        blocked = await harness.send_user_message(
            "/tarot reset",
            user_id="u-daily",
            roles=["member"],
        )
        assert blocked == []

        allowed = await harness.send_user_message(
            '/tarot reset <at id="u-daily"/>',
            user_id="u-admin",
            roles=["admin"],
        )
        assert len(allowed) == 1
        assert "已为用户 u-daily 重置今日塔罗运势" in allowed[0]
        after_reset = json.loads(daily_file.read_text(encoding="utf-8"))
        assert "onebot:u-daily" not in after_reset["records"]
    finally:
        await harness.close()
        unload_plugin("entari_plugin_tarot")
        local_data.base_dir = old_base
        local_data.global_path = old_global


async def test_natural_language_to_me_and_startswith_filters(
    tmp_path: Path,
) -> None:
    """Verify FilterPropagator('to_me') and startswith prefix stripping."""
    old_base = local_data.base_dir
    old_global = local_data.global_path
    local_data.global_path = False
    local_data.base_dir = str(tmp_path / ".entari_store")

    cfg_file = tmp_path / "entari_nl.yml"
    cfg_file.write_text("basic:\n  prefix: ['/']\n", encoding="utf-8")
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    load_plugin(
        "entari_plugin_tarot",
        config=_make_harness_config(tmp_path, extra={"render_mode": "classic"}),
    )
    harness = TarotHarness.create()
    try:
        unmentioned = await harness.send_user_message(
            "占卜 明天天气好吗",
            direct=False,
        )
        assert unmentioned == []

        false_prefix = await harness.send_user_message(
            '<at id="bot-1"/> 占卜师你好',
            direct=False,
        )
        assert false_prefix == []

        mentioned = await harness.send_user_message(
            '<at id="bot-1"/> 占卜 明天面试顺利吗',
            direct=False,
        )
        assert len(mentioned) == 1
        assert "🔮 占卜主题：明天面试顺利吗" in mentioned[0]

        direct_draw = await harness.send_user_message(
            "抽塔罗",
            channel_id="dm-1",
            direct=True,
        )
        assert len(direct_draw) == 1
        assert "🔮 塔罗单牌指引" in direct_draw[0]
    finally:
        await harness.close()
        unload_plugin("entari_plugin_tarot")
        local_data.base_dir = old_base
        local_data.global_path = old_global


async def test_interactive_pick_prompt_flow(
    tmp_path: Path,
) -> None:
    """Verify session.prompt waiter filters caller and validates numbers."""
    old_base = local_data.base_dir
    old_global = local_data.global_path
    local_data.global_path = False
    local_data.base_dir = str(tmp_path / ".entari_store")

    cfg_file = tmp_path / "entari_pick.yml"
    cfg_file.write_text("basic:\n  prefix: ['/']\n", encoding="utf-8")
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    load_plugin(
        "entari_plugin_tarot",
        config=_make_harness_config(tmp_path, extra={"render_mode": "classic"}),
    )
    harness = TarotHarness.create()
    try:
        flow_task = asyncio.create_task(
            harness.send_user_message(
                '<at id="bot-1"/> 交互占卜 圣三角 感情走向',
                user_id="picker-1",
                channel_id="group-pick",
            )
        )
        await asyncio.sleep(0.05)
        assert any(
            "已洗匀 78 张塔罗牌" in msg
            for _, msg in harness.protocol.sent_messages
        )

        bystander = await harness.send_user_message(
            "1 2 3",
            user_id="other-user",
            channel_id="group-pick",
        )
        assert bystander == []
        assert not flow_task.done()

        await harness.send_user_message(
            "12 12",
            user_id="picker-1",
            channel_id="group-pick",
        )
        await asyncio.sleep(0.05)
        assert any(
            "需要选择 3 个不重复的牌号" in msg
            for _, msg in harness.protocol.sent_messages
        )

        await harness.send_user_message(
            "7 21 65",
            user_id="picker-1",
            channel_id="group-pick",
        )
        await asyncio.wait_for(flow_task, timeout=3.0)
        assert any(
            "🎴 圣三角牌阵｜主题：感情走向" in msg
            for _, msg in harness.protocol.sent_messages
        )
    finally:
        await harness.close()
        unload_plugin("entari_plugin_tarot")
        local_data.base_dir = old_base
        local_data.global_path = old_global


async def test_interval_cooldown_and_dispose_cache_cleanup(
    tmp_path: Path,
) -> None:
    """Verify @interval throttling and caches clear on plugin unload."""
    old_base = local_data.base_dir
    old_global = local_data.global_path
    local_data.global_path = False
    local_data.base_dir = str(tmp_path / ".entari_store")

    cfg_file = tmp_path / "entari_cd.yml"
    cfg_file.write_text("basic:\n  prefix: ['/']\n", encoding="utf-8")
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    load_plugin(
        "entari_plugin_tarot",
        config=_make_harness_config(
            tmp_path,
            extra={"cooldown_seconds": 30.0, "render_mode": "classic"},
        ),
    )
    render_plg = find_plugin("entari_plugin_tarot.render")
    assert render_plg is not None
    live_cache_info = render_plg.module.image_cache_info
    harness = TarotHarness.create()
    try:
        first = await harness.send_user_message("/tarot", channel_id="ch-a")
        second = await harness.send_user_message("/tarot", channel_id="ch-a")
        other_ch = await harness.send_user_message("/tarot", channel_id="ch-b")
        assert len(first) == 1
        assert "🔮 塔罗单牌指引" in first[0]
        assert second == ["星象凝聚中，请稍候片刻再抽牌~"]
        assert len(other_ch) == 1
        assert "🔮 塔罗单牌指引" in other_ch[0]
        assert live_cache_info().currsize >= 1
    finally:
        await harness.close()
        unload_plugin("entari_plugin_tarot")
        local_data.base_dir = old_base
        local_data.global_path = old_global
    assert live_cache_info().currsize == 0
