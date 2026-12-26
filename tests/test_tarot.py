# cspell:words alconna Arcana currsize entari letoderea localdata onebot
# cspell:words pytest satori Tarots webp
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

from entari_plugin_tarot.daily import (
    get_or_draw_daily,
    read_daily_record,
    reset_daily_record,
)
from entari_plugin_tarot.deck import (
    SPREADS,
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


@pytest.fixture()
async def entari_harness(tmp_path: Path) -> AsyncIterator[TarotHarness]:
    """Initialize isolated localdata, Entari config, and tarot plugin."""
    old_base = local_data.base_dir
    old_global = local_data.global_path
    local_data.global_path = False
    local_data.base_dir = str(tmp_path / ".entari_store")

    cfg_file = tmp_path / "entari.yml"
    cfg_file.write_text(
        "basic:\n  prefix: ['/']\n",
        encoding="utf-8",
    )
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    loaded = load_plugin(
        "entari_plugin_tarot",
        config={"cooldown_seconds": 0.0, "pick_timeout_seconds": 5.0},
    )
    assert bool(loaded), "Failed to load entari_plugin_tarot"
    harness = TarotHarness.create()
    try:
        yield harness
    finally:
        await harness.close()
        unload_plugin("entari_plugin_tarot")
        local_data.base_dir = old_base
        local_data.global_path = old_global


def test_python_312_syntax_compatibility() -> None:
    """Ensure every source and test module parses under Python 3.12 grammar."""
    repo_root = Path(__file__).resolve().parent.parent
    targets = [
        *sorted((repo_root / "src").rglob("*.py")),
        *sorted((repo_root / "tests").rglob("*.py")),
    ]
    assert len(targets) >= 5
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

    for card in deck.cards:
        up_path = resolve_card_image_path(deck, card)
        assert up_path.is_file()
        if card.is_major:
            assert card.english_name is not None
            assert card.detail_upright is not None
            assert "  " not in card.detail_upright
            assert card.detail_reversed is not None
            assert "  " not in card.detail_reversed


async def test_webp_magic_bytes_180_rotation_and_lru_cache() -> None:
    """Verify RIFF/WEBP magic bytes, 180-deg pixel transpose, and LRU cache."""
    deck = load_deck()
    clear_image_cache()
    assert image_cache_info().currsize == 0

    # 1. WebP real-time encoding (upright & reversed) + RIFF....WEBP magic bytes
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

    # Second identical call hits the 156-slot LRU cache directly.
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

    # Satori Image element receives explicit data:image/webp;base64 header.
    satori_webp = await load_card_image(
        deck,
        deck.by_id[21],
        is_reversed=True,
        image_format="webp",
        webp_quality=85,
    )
    assert satori_webp.src.startswith("data:image/webp;base64,")

    # 2. Original format upright is 100% raw disk bytes; reversed rotates 180°.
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

    minor_rev, minor_rev_mime = encode_card_bytes(
        deck,
        deck.by_id[65],
        is_reversed=True,
        image_format="original",
    )
    assert minor_rev_mime == "image/jpeg"
    assert minor_rev.startswith(b"\xff\xd8\xff")


async def test_localdata_daily_cache_reset_and_cross_day_rollover(
    tmp_path: Path,
) -> None:
    """Verify daily_tarot.json cache, reset deletion, and timezone rollover."""
    deck = load_deck()
    store = tmp_path / "daily_tarot.json"

    # 2026-12-24 23:30 Asia/Shanghai (15:30 UTC)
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

    # Reset deletes only target user u1 on disk and leaves u2 intact.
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

    # Advance 1 hour -> 2026-12-25 00:30 Asia/Shanghai (16:30 UTC on Dec 24).
    # Reading across midnight must wipe yesterday's records and update date.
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
    assert props["image_format"]["enum"] == ["webp", "original"]
    assert props["spread_reveal_mode"]["enum"] == ["combined", "step"]
    assert "natural_filter" in props

    # Entari writes `{stem}.schema.json` relative to cwd (file.py:573).
    monkeypatch.chdir(tmp_path)
    EntariConfig.instance.generate_schema(get_plugins())
    schema_path = tmp_path / "entari.schema.json"
    assert schema_path.is_file()
    full_schema = json.loads(schema_path.read_text(encoding="utf-8"))
    tarot_entry = full_schema["properties"]["plugins"]["properties"][
        "entari_plugin_tarot"
    ]
    assert tarot_entry["properties"]["image_format"]["enum"] == [
        "webp",
        "original",
    ]

    # Exercise ::auto_reload hot-reload path without leaking or crashing.
    await reload_plugin("entari_plugin_tarot")
    reloaded = find_plugin("entari_plugin_tarot")
    assert reloaded is not None
    replies = await entari_harness.send_user_message("/tarot")
    assert len(replies) == 1
    assert "🔮 塔罗单牌指引" in replies[0]


async def test_alconna_commands_and_as_execute(
    entari_harness: TarotHarness,
) -> None:
    """Verify bare /tarot across prefixes, WebP output, and subcommands."""
    bare = await entari_harness.send_user_message("/tarot")
    assert len(bare) == 1
    assert "🔮 塔罗单牌指引" in bare[0]
    assert 'src="data:image/webp;base64,' in bare[0]

    EntariConfig.instance.basic.prefix = []
    bare_no_cfg_prefix = await entari_harness.send_user_message("/tarot")
    assert len(bare_no_cfg_prefix) == 1
    assert "🔮 塔罗单牌指引" in bare_no_cfg_prefix[0]

    EntariConfig.instance.basic.prefix = ["$"]
    bare_slash_with_dollar = await entari_harness.send_user_message("/tarot")
    bare_cn_slash = await entari_harness.send_user_message("/塔罗")
    bare_dollar = await entari_harness.send_user_message("$tarot")
    unprefixed_in_group = await entari_harness.send_user_message("tarot")
    assert len(bare_slash_with_dollar) == 1
    assert len(bare_cn_slash) == 1
    assert len(bare_dollar) == 1
    assert unprefixed_in_group == []

    EntariConfig.instance.basic.prefix = ["/"]
    replies = await entari_harness.send_user_message("/tarot 今天的发布顺利吗")
    assert len(replies) == 1
    assert "🔮 占卜主题：今天的发布顺利吗" in replies[0]

    major_replies = await entari_harness.send_user_message("/tarot -m 架构评审")
    assert len(major_replies) == 1
    assert "详解：" in major_replies[0]

    catalog_replies = await entari_harness.send_user_message("/tarot spreads")
    assert len(catalog_replies) == 1
    assert "圣三角牌阵" in catalog_replies[0]
    assert "六芒星牌阵" in catalog_replies[0]

    spread_replies = await entari_harness.send_user_message(
        "/tarot spread 四要素 新项目推进"
    )
    assert len(spread_replies) == 1
    assert "四要素牌阵｜主题：新项目推进" in spread_replies[0]
    assert spread_replies[0].count('src="data:image/webp;base64,') == 4

    step_replies = await entari_harness.send_user_message(
        "/tarot spread 时间之流 年度规划 --step"
    )
    assert len(step_replies) == 3
    assert "[1/3]" in step_replies[0]
    assert "[3/3]" in step_replies[2]

    exec_res = await command.execute("tarot info 星币皇后")
    assert exec_res is not None
    assert "星币王后" in str(exec_res)


async def test_hotwords_regex_and_admin_reset_filters(
    entari_harness: TarotHarness,
) -> None:
    """Verify fullmatch, localdata cache, regex_origin(), and @admins()."""
    d1 = await entari_harness.send_user_message("今日塔罗", user_id="u-daily")
    d2 = await entari_harness.send_user_message("每日塔罗", user_id="u-daily")
    assert len(d1) == 1
    assert d1 == d2
    assert "✨ 今日塔罗运势" in d1[0]

    daily_file = local_data.get_data_file("tarot", "daily_tarot.json")
    assert daily_file.is_file()
    persisted = json.loads(daily_file.read_text(encoding="utf-8"))
    assert "onebot:u-daily" in persisted["records"]

    lookup = await entari_harness.send_user_message("查塔罗 21")
    assert len(lookup) == 1
    assert "世界 (The World)" in lookup[0]

    blocked = await entari_harness.send_user_message(
        "/tarot reset",
        user_id="u-daily",
        roles=["member"],
    )
    assert blocked == []

    allowed = await entari_harness.send_user_message(
        '/tarot reset <at id="u-daily"/>',
        user_id="u-admin",
        roles=["admin"],
    )
    assert len(allowed) == 1
    assert "已为用户 u-daily 重置今日塔罗运势" in allowed[0]
    after_reset = json.loads(daily_file.read_text(encoding="utf-8"))
    assert "onebot:u-daily" not in after_reset["records"]


async def test_natural_language_to_me_and_startswith_filters(
    entari_harness: TarotHarness,
) -> None:
    """Verify FilterPropagator('to_me') and startswith prefix stripping."""
    unmentioned = await entari_harness.send_user_message(
        "占卜 明天天气好吗",
        direct=False,
    )
    assert unmentioned == []

    false_prefix = await entari_harness.send_user_message(
        '<at id="bot-1"/> 占卜师你好',
        direct=False,
    )
    assert false_prefix == []

    mentioned = await entari_harness.send_user_message(
        '<at id="bot-1"/> 占卜 明天面试顺利吗',
        direct=False,
    )
    assert len(mentioned) == 1
    assert "🔮 占卜主题：明天面试顺利吗" in mentioned[0]

    direct_draw = await entari_harness.send_user_message(
        "抽塔罗",
        channel_id="dm-1",
        direct=True,
    )
    assert len(direct_draw) == 1
    assert "🔮 塔罗单牌指引" in direct_draw[0]


async def test_interactive_pick_prompt_flow(
    entari_harness: TarotHarness,
) -> None:
    """Verify session.prompt waiter filters caller and validates numbers."""
    flow_task = asyncio.create_task(
        entari_harness.send_user_message(
            '<at id="bot-1"/> 交互占卜 圣三角 感情走向',
            user_id="picker-1",
            channel_id="group-pick",
        )
    )
    await asyncio.sleep(0.05)
    assert any(
        "已洗匀 78 张塔罗牌" in msg
        for _, msg in entari_harness.protocol.sent_messages
    )

    bystander = await entari_harness.send_user_message(
        "1 2 3",
        user_id="other-user",
        channel_id="group-pick",
    )
    assert bystander == []
    assert not flow_task.done()

    await entari_harness.send_user_message(
        "12 12",
        user_id="picker-1",
        channel_id="group-pick",
    )
    await asyncio.sleep(0.05)
    assert any(
        "需要选择 3 个不重复的牌号" in msg
        for _, msg in entari_harness.protocol.sent_messages
    )

    await entari_harness.send_user_message(
        "7 21 65",
        user_id="picker-1",
        channel_id="group-pick",
    )
    await asyncio.wait_for(flow_task, timeout=3.0)
    assert any(
        "🎴 圣三角牌阵｜主题：感情走向" in msg
        for _, msg in entari_harness.protocol.sent_messages
    )


async def test_interval_cooldown_and_dispose_cache_cleanup(
    tmp_path: Path,
) -> None:
    """Verify @interval throttling and LRU cache cleanup on plugin unload."""
    cfg_file = tmp_path / "entari_cd.yml"
    cfg_file.write_text("basic:\n  prefix: ['/']\n", encoding="utf-8")
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    load_plugin("entari_plugin_tarot", config={"cooldown_seconds": 30.0})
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
    assert live_cache_info().currsize == 0
