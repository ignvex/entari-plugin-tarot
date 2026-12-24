# cspell:words alconna Arcana entari letoderea onebot pytest satori Tarots
"""Unit and end-to-end event-bus tests for entari-plugin-tarot."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import arclet.letoderea as le
import pytest
from arclet.entari import MessageCreatedEvent, command
from arclet.entari.config import EntariConfig
from arclet.entari.plugin import load_plugin, unload_plugin
from arclet.entari.session import EntariProtocol
from arclet.letoderea.utils import set_event_loop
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

from entari_plugin_tarot.deck import (
    SPREADS,
    PickValidationError,
    SpreadNotFoundError,
    draw_daily,
    draw_single,
    draw_spread,
    find_card,
    find_spread,
    load_deck,
    parse_pick_numbers,
    resolve_card_image_path,
)
from entari_plugin_tarot.render import load_card_image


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
    """Initialize Entari config, command system, and tarot plugin."""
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


def test_deck_integrity_and_dual_json_merge() -> None:
    """Verify all 78 cards, 156 images, Major details, and #21 World fix."""
    deck = load_deck()
    assert len(deck.cards) == 78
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
        up_path = resolve_card_image_path(deck, card, is_reversed=False)
        rev_path = resolve_card_image_path(deck, card, is_reversed=True)
        assert up_path.is_file()
        assert rev_path.is_file()
        if card.is_major:
            assert card.english_name is not None
            assert card.detail_upright is not None
            assert "  " not in card.detail_upright
            assert card.detail_reversed is not None
            assert "  " not in card.detail_reversed


async def test_magic_byte_mime_detection_for_png_and_jfif() -> None:
    """Major Arcana must encode as image/png and Minor Arcana as image/jpeg."""
    deck = load_deck()
    major_img = await load_card_image(deck, deck.by_id[21], is_reversed=False)
    minor_wands4 = await load_card_image(deck, deck.by_id[64], is_reversed=True)
    minor_wands1 = await load_card_image(
        deck, deck.by_id[65], is_reversed=False
    )
    assert major_img.src.startswith("data:image/png;base64,")
    assert minor_wands4.src.startswith("data:image/jpeg;base64,")
    assert minor_wands1.src.startswith("data:image/jpeg;base64,")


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

    day = date(2026, 12, 24)
    first = draw_daily(deck, day=day, platform="onebot", user_id="u1", salt=0)
    second = draw_daily(deck, day=day, platform="onebot", user_id="u1", salt=0)
    assert first == second

    only_majors = [draw_single(deck, major_only=True) for _ in range(25)]
    assert all(d.card.is_major for d in only_majors)

    spread_draws = draw_spread(
        deck,
        find_spread("六芒星"),
        pick_indices=(1, 10, 20, 30, 40, 50, 60),
    )
    assert len(spread_draws) == 7
    assert len({d.card.card_id for d in spread_draws}) == 7


async def test_alconna_commands_and_as_execute(
    entari_harness: TarotHarness,
) -> None:
    """Verify bare /tarot across prefix configs, options, and subcommands."""
    bare = await entari_harness.send_user_message("/tarot")
    assert len(bare) == 1
    assert "🔮 塔罗单牌指引" in bare[0]
    assert "<img " in bare[0]

    # Even when Entari basic.prefix is empty [] or ['$'], `/tarot` and `/塔罗`
    # must draw directly out of the box without extra prefix configuration.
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
    assert "<img " in replies[0]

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
    assert spread_replies[0].count("<img ") == 4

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
    """Verify fullmatch, regexmatch + regex_origin(), deref, and @admins()."""
    d1 = await entari_harness.send_user_message("今日塔罗", user_id="u-daily")
    d2 = await entari_harness.send_user_message("每日塔罗", user_id="u-daily")
    assert len(d1) == 1
    assert d1 == d2
    assert "✨ 今日塔罗运势" in d1[0]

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

    # Unrelated user in the same channel must be ignored by the prompt waiter.
    bystander = await entari_harness.send_user_message(
        "1 2 3",
        user_id="other-user",
        channel_id="group-pick",
    )
    assert bystander == []
    assert not flow_task.done()

    # Invalid count from the caller triggers a retry prompt.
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

    # Valid 3 distinct card indices complete the spread reading.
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


async def test_interval_cooldown_filter(tmp_path: Path) -> None:
    """Verify @interval throttles rapid draws per channel with prompt."""
    cfg_file = tmp_path / "entari_cd.yml"
    cfg_file.write_text("basic:\n  prefix: ['/']\n", encoding="utf-8")
    EntariConfig(cfg_file)
    load_plugin(".commands")
    unload_plugin("entari_plugin_tarot")
    load_plugin("entari_plugin_tarot", config={"cooldown_seconds": 30.0})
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
    finally:
        await harness.close()
        unload_plugin("entari_plugin_tarot")
