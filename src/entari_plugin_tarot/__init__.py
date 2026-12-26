# cspell:words alconna Arcana entari letoderea localdata satori takumi Tarots
# cspell:words webp
"""Entari tarot divination plugin powered by filter sugar and Takumi."""

import asyncio
import re
from dataclasses import dataclass
from typing import Literal

from arclet.alconna import (
    Alconna,
    Args,
    CommandMeta,
    Option,
    Subcommand,
    store_true,
)
from arclet.entari import (
    Account,
    At,
    BasicConfModel,
    ChannelType,
    MessageChain,
    MessageCreatedEvent,
    Session,
    User,
    collect_disposes,
    command,
    deref,
    listen,
    metadata,
    plugin_config,
)
from arclet.entari.command import CommandResult, Match, Query
from arclet.entari.command.provider import MessageJudges
from arclet.entari.config import model_field
from arclet.entari.event.lifespan import Startup
from arclet.entari.filter import F, admins, interval, semaphore, startswith
from arclet.entari.filter.message import fullmatch, regex_origin, regexmatch
from arclet.entari.filter.parse import FilterPropagator, parse_filter
from arclet.entari.logger import log
from arclet.entari.plugin import PluginRole
from arclet.letoderea import Propagator

from entari_plugin_tarot.cache import (
    clear_thumbnail_cache,
    warmup_deck_thumbnails,
)
from entari_plugin_tarot.daily import (
    DEFAULT_TIMEZONE,
    get_or_draw_daily,
    reset_daily_record,
)
from entari_plugin_tarot.deck import (
    SPREADS,
    PickValidationError,
    SpreadNotFoundError,
    SpreadSpec,
    TarotDeck,
    draw_single,
    draw_spread,
    find_card,
    find_spread,
    load_deck,
    parse_pick_numbers,
)
from entari_plugin_tarot.poster import (
    PosterFormat,
    PosterTheme,
    SpreadTextLayout,
    dispose_poster_engine,
    warmup_poster_engine,
)
from entari_plugin_tarot.render import (
    ImageFormat,
    RenderMode,
    clear_image_cache,
    render_card_info,
    render_daily_draw,
    render_single_draw,
    render_spread_catalog,
    render_spread_combined,
    render_spread_steps,
)


class TarotConfig(BasicConfModel):
    """Plugin configuration model for ``entari-plugin-tarot``."""

    assets_dir: str | None = model_field(
        default=None,
        description="自定义塔罗牌资源目录路径，留空使用内置 78 张韦特牌资源",
    )
    show_major_detail: bool = model_field(
        default=True,
        description="抽到或查询大阿卡纳时是否附带 tarots.json 详尽断语",
    )
    major_only_default: bool = model_field(
        default=False,
        description="默认是否仅从 22 张大阿卡纳中抽牌",
    )
    send_image: bool = model_field(
        default=True,
        description="是否在占卜与图鉴消息中附带塔罗牌卡面图片",
    )
    render_mode: RenderMode = model_field(
        default="poster",
        description="输出模式：poster 合成紧凑签卡，classic 传统图片加文本",
    )
    poster_theme: PosterTheme = model_field(
        default="auto",
        description=(
            "毛玻璃色调：auto 按白色/黑色牌款自适应浅调与深调（默认），"
            "mist 强制珍珠白浅调，slate 强制午夜金深调"
        ),
    )
    spread_text_layout: SpreadTextLayout = model_field(
        default="reading_list",
        description=(
            "多牌牌阵解读排版：reading_list 裸牌加底部紧凑解读（默认），"
            "card_column 3/4牌随牌宽分列"
        ),
    )
    poster_format: PosterFormat = model_field(
        default="jpeg",
        description="签卡输出格式：jpeg（4:4:4 全色度，默认）或 png 无损",
    )
    poster_quality: int = model_field(
        default=92,
        description="签卡 JPEG 质量（1~100），仅 poster_format 为 jpeg 时生效",
    )
    warmup_on_startup: bool = model_field(
        default=True,
        description="启动后后台预压缩 78 张正逆位低分辨率卡面并预热 Takumi",
    )
    font_path: str | None = model_field(
        default=None,
        description="自定义中文字体路径，留空优先复用 htmlrender 或内置字体",
    )
    image_format: ImageFormat = model_field(
        default="original",
        description="classic 模式输出：original 无损原图（默认）或 webp 转码",
    )
    webp_quality: int = model_field(
        default=90,
        description="classic 模式 WebP 质量（1~100）",
    )
    timezone: str = model_field(
        default=DEFAULT_TIMEZONE,
        description="每日塔罗跨天刷新的 IANA 时区名称，默认 Asia/Shanghai",
    )
    spread_reveal_mode: Literal["combined", "step"] = model_field(
        default="combined",
        description="牌阵默认展示模式：combined 单条合并发送，step 逐张揭晓",
    )
    cooldown_seconds: float = model_field(
        default=3.0,
        description="同一频道抽牌冷却时间（秒），设为 0 关闭冷却限流",
    )
    pick_timeout_seconds: float = model_field(
        default=60.0,
        description="交互式手动选牌的输入等待超时时间（秒）",
    )
    natural_filter: str = model_field(
        default="to_me",
        description=(
            "免前缀自然语言占卜的 Entari 过滤器表达式（如 to_me、direct）"
        ),
    )


@dataclass(slots=True)
class _WarmupState:
    task: asyncio.Task[None] | None = None
    stop_event: asyncio.Event | None = None


_PLUGIN_README = """
# 韦特塔罗占卜 (entari-plugin-tarot)

支持 78 张韦特塔罗单牌、每日运势、5 套经典牌阵（含交互选牌）与图鉴检索，
默认通过 Takumi / ``entari-plugin-htmlrender`` 渲染牌面与解读合成海报。
"""

metadata(
    name="韦特塔罗占卜",
    role=PluginRole.NORMAL,
    author=[{"name": "ignvex", "email": "ignvex@hotmail.com"}],
    version="0.1.0",
    license="MIT",
    description="单牌、每日运势、多牌牌阵、交互选牌与 Takumi 海报塔罗插件",
    readme=_PLUGIN_README.strip(),
    config=TarotConfig,
)

_conf = plugin_config(TarotConfig)
_warmup_state = _WarmupState()


def _cleanup_runtime() -> None:
    if _warmup_state.stop_event is not None:
        _warmup_state.stop_event.set()
    task = _warmup_state.task
    _warmup_state.task = None
    if task is not None and not task.done():
        task.cancel()
    _warmup_state.stop_event = None
    clear_image_cache()
    clear_thumbnail_cache()
    dispose_poster_engine()


collect_disposes(_cleanup_runtime)
_has_sender = F(lambda sess: sess.event.user is not None)


def _cooldown_guards() -> list[Propagator]:
    if _conf.cooldown_seconds <= 0:
        return []
    return [
        interval(
            _conf.cooldown_seconds,
            limit_prompt="星象凝聚中，请稍候片刻再抽牌~",
        )
    ]


def _spread_guards() -> list[Propagator]:
    # priority=100 runs semaphore.before strictly after Assign/regexmatch (80);
    # otherwise an unmatched filter returning STOP skips semaphore.after.
    return [
        *_cooldown_guards(),
        semaphore(
            1,
            limit_prompt="当前频道有一场牌阵占卜正在进行，请稍候~",
            priority=100,
        ),
    ]


async def _get_deck() -> TarotDeck:
    return await asyncio.to_thread(load_deck, _conf.assets_dir)


async def _run_background_warmup(stop_event: asyncio.Event) -> None:
    try:
        deck = await _get_deck()
        stats = await warmup_deck_thumbnails(deck, stop_event=stop_event)
        if stop_event.is_set():
            return
        await warmup_poster_engine(font_path=_conf.font_path)
        log.info(
            f"[Tarot] Warmup done in {stats.elapsed_seconds:.2f}s "
            f"(gen={stats.generated}, disk={stats.disk_hits}, "
            f"mem={stats.memory_hits})"
        )
    except asyncio.CancelledError:
        raise
    except Exception as err:
        log.warning(f"[Tarot] Background warmup skipped due to error: {err}")


@listen(Startup)
async def on_tarot_startup() -> None:
    """Kick off background thumbnail pre-compression and Takumi warmup."""
    if not _conf.warmup_on_startup:
        return
    if _warmup_state.task is not None and not _warmup_state.task.done():
        return
    stop_event = asyncio.Event()
    _warmup_state.stop_event = stop_event
    _warmup_state.task = asyncio.create_task(_run_background_warmup(stop_event))


async def _build_daily_fortune(
    platform: str,
    user_id: str,
    *,
    major_only: bool,
) -> MessageChain:
    deck = await _get_deck()
    drawn, day_label = await get_or_draw_daily(
        deck,
        platform=platform,
        user_id=user_id,
        timezone_name=_conf.timezone,
        major_only=major_only or _conf.major_only_default,
    )
    return await render_daily_draw(
        deck,
        drawn,
        day_label=day_label,
        show_major_detail=_conf.show_major_detail,
        include_image=_conf.send_image,
        image_format=_conf.image_format,
        webp_quality=_conf.webp_quality,
        render_mode=_conf.render_mode,
        poster_theme=_conf.poster_theme,
        poster_quality=_conf.poster_quality,
        poster_format=_conf.poster_format,
        font_path=_conf.font_path,
    )


async def _prompt_user_picks(
    session: Session[MessageCreatedEvent],
    spread: SpreadSpec,
    *,
    max_index: int,
) -> tuple[int, ...] | Literal["random", "cancel"] | None:
    count = len(spread.positions)
    slots = " / ".join(f"{p.index}.{p.title}" for p in spread.positions)
    intro = (
        f"🃏 已洗匀 {max_index} 张塔罗牌，即将展开【{spread.name}】\n"
        f"牌位：{slots}\n"
        f"请在 {int(_conf.pick_timeout_seconds)} 秒内发送 {count} 个不重复数字"
        f"（1~{max_index}，空格分隔），或回复「随机」自动抽牌、「取消」中止。"
    )
    caller_uid = session.user.id
    caller_cid = session.channel.id

    async def _pick_waiter(
        content: MessageChain,
        incoming: Session[MessageCreatedEvent],
    ) -> str | None:
        if incoming.user.id != caller_uid:
            return None
        if (
            incoming.channel.type != ChannelType.DIRECT
            and incoming.channel.id != caller_cid
        ):
            return None
        text = content.extract_plain_text().strip()
        return text or None

    prompt_text: str | None = intro
    for _ in range(3):
        reply = await session.prompt(
            _pick_waiter,
            prompt_text,
            timeout=_conf.pick_timeout_seconds,
            timeout_message="⏳ 选牌等待超时，本次占卜已取消。",
        )
        if reply is None:
            return None
        lowered = reply.lower()
        if lowered in {"取消", "cancel", "q"}:
            return "cancel"
        if lowered in {"随机", "random", "auto"}:
            return "random"
        try:
            return parse_pick_numbers(
                reply,
                required_count=count,
                max_index=max_index,
            )
        except PickValidationError as err:
            prompt_text = f"⚠️ {err} 请重新输入，或回复「取消」退出："
    return "cancel"


async def _run_spread_flow(
    session: Session[MessageCreatedEvent] | None,
    *,
    spread_query: str | None,
    topic: str | None,
    interactive: bool,
    step_mode: bool,
    major_only: bool,
) -> str | MessageChain | None:
    try:
        spread = find_spread(spread_query)
    except SpreadNotFoundError as err:
        return str(err)
    deck = await _get_deck()
    use_major = major_only or _conf.major_only_default
    max_idx = 22 if use_major else len(deck.cards)
    picks: tuple[int, ...] | None = None
    if interactive:
        if session is None:
            return "当前上下文不支持交互式选牌，请去掉 --pick 重试。"
        choice = await _prompt_user_picks(session, spread, max_index=max_idx)
        if choice is None:
            return None
        if choice == "cancel":
            return "已取消本次牌阵占卜。"
        if choice != "random":
            picks = choice
    draws = draw_spread(
        deck,
        spread,
        pick_indices=picks,
        major_only=use_major,
    )
    use_steps = step_mode or _conf.spread_reveal_mode == "step"
    if use_steps and session is not None:
        steps = await render_spread_steps(
            deck,
            spread,
            draws,
            question=topic,
            show_major_detail=_conf.show_major_detail,
            include_image=_conf.send_image,
            image_format=_conf.image_format,
            webp_quality=_conf.webp_quality,
            render_mode=_conf.render_mode,
            poster_theme=_conf.poster_theme,
            poster_quality=_conf.poster_quality,
            poster_format=_conf.poster_format,
            font_path=_conf.font_path,
        )
        for msg in steps[:-1]:
            await session.send(msg)
        return steps[-1]
    return await render_spread_combined(
        deck,
        spread,
        draws,
        question=topic,
        show_major_detail=_conf.show_major_detail,
        include_image=_conf.send_image,
        image_format=_conf.image_format,
        webp_quality=_conf.webp_quality,
        render_mode=_conf.render_mode,
        poster_theme=_conf.poster_theme,
        spread_text_layout=_conf.spread_text_layout,
        poster_quality=_conf.poster_quality,
        poster_format=_conf.poster_format,
        font_path=_conf.font_path,
    )


tarot_cmd = Alconna(
    ["/", ""],
    "tarot",
    Subcommand(
        "daily",
        Option(
            "--major",
            alias=["-m", "大阿卡纳"],
            action=store_true,
            help_text="仅从 22 张大阿卡纳抽取今日运势",
        ),
        alias=["今日", "运势"],
        help_text="抽取今日专属塔罗运势（当日落盘缓存）",
    ),
    Subcommand(
        "spread",
        Args["spread_name?", str]["topic?", str],
        Option(
            "--pick",
            alias=["-p", "选牌"],
            action=store_true,
            help_text="进入交互式手动输入牌号选牌模式",
        ),
        Option(
            "--step",
            alias=["-s", "逐张"],
            action=store_true,
            help_text="逐张分步揭晓牌阵位置与牌面",
        ),
        Option(
            "--major",
            alias=["-m", "大阿卡纳"],
            action=store_true,
            help_text="仅使用 22 张大阿卡纳排阵",
        ),
        alias=["牌阵"],
        help_text="使用圣三角、时间之流、四要素、二选一或六芒星牌阵占卜",
    ),
    Subcommand(
        "spreads",
        alias=["牌阵列表"],
        help_text="查看所有内置塔罗牌阵与牌位说明",
    ),
    Subcommand(
        "info",
        Args["card_query", str],
        alias=["图鉴", "查牌"],
        help_text="按编号（0~77）或中英文名及别名查询牌意",
    ),
    Subcommand(
        "reset",
        Args["target_user?", str | At],
        alias=["重置"],
        help_text="删除指定成员今日塔罗记录以便重抽（需管理员权限）",
    ),
    Option(
        "--major",
        alias=["-m", "大阿卡纳"],
        action=store_true,
        help_text="仅从 22 张大阿卡纳中抽牌",
    ),
    Option(
        "--detail",
        alias=["-d", "详解"],
        action=store_true,
        help_text="强制展示大阿卡纳详尽断语",
    ),
    Args["question?", str],
    meta=CommandMeta(
        description="韦特塔罗单牌占卜、每日运势、多牌牌阵与图鉴查询",
        usage="/tarot | /tarot [问题] | /tarot daily | /tarot spread [牌阵]",
        example=(
            "/tarot\n/tarot 明天面试顺利吗\n/tarot spread 圣三角 事业 --pick"
        ),
        compact=True,
    ),
)
tarot_cmd.shortcut("塔罗", {"prefix": True, "fuzzy": True})

_SLASH_BYPASS_FILTER = (
    r"channel.type == direct or "
    r"(message exists and regex('^(?:<at[^>]*>\\s*)*/', message))"
)

disp = command.mount(tarot_cmd).as_execute()
for _prop in disp.propagators:
    if isinstance(_prop, MessageJudges):
        _prop.ignore_prefix_checker = parse_filter(_SLASH_BYPASS_FILTER)


@(
    disp.handle(propagators=_cooldown_guards()).if_(
        deref(CommandResult).result.subcommands == {},
        priority=85,
    )
)
async def handle_tarot_single(
    question: Match[str],
    major: Query[bool] = Query("major.value", False),
    detail: Query[bool] = Query("detail.value", False),
) -> MessageChain:
    """Handle root ``/tarot [question?]`` single-card divination."""
    deck = await _get_deck()
    drawn = draw_single(
        deck,
        major_only=major.result or _conf.major_only_default,
    )
    topic = question.result if question.available else None
    return await render_single_draw(
        deck,
        drawn,
        question=topic,
        show_major_detail=detail.result or _conf.show_major_detail,
        include_image=_conf.send_image,
        image_format=_conf.image_format,
        webp_quality=_conf.webp_quality,
        render_mode=_conf.render_mode,
        poster_theme=_conf.poster_theme,
        poster_quality=_conf.poster_quality,
        poster_format=_conf.poster_format,
        font_path=_conf.font_path,
    )


@disp.assign("daily")
async def handle_tarot_daily(
    user_id: str = deref(User).id,
    platform: str = deref(Account).platform,
    major: Query[bool] = Query("daily.major.value", False),
) -> MessageChain:
    """Handle ``/tarot daily`` fortune backed by ``daily_tarot.json``."""
    return await _build_daily_fortune(
        platform,
        user_id,
        major_only=major.result,
    )


@disp.assign("spread", priority=16)
async def handle_tarot_spread(
    spread_name: Match[str],
    topic: Match[str],
    session: Session[MessageCreatedEvent] | None = None,
    pick: Query[bool] = Query("spread.pick.value", False),
    step: Query[bool] = Query("spread.step.value", False),
    major: Query[bool] = Query("spread.major.value", False),
) -> str | MessageChain | None:
    """Handle ``/tarot spread`` multi-card spread divination."""
    return await _run_spread_flow(
        session,
        spread_query=spread_name.result if spread_name.available else None,
        topic=topic.result if topic.available else None,
        interactive=pick.result,
        step_mode=step.result,
        major_only=major.result,
    )


for _guard in _spread_guards():
    handle_tarot_spread.propagate(_guard)


@disp.assign("spreads")
async def handle_tarot_spreads() -> str:
    """Return catalog of all built-in tarot spreads."""
    return render_spread_catalog(SPREADS)


@disp.assign("info")
async def handle_tarot_info(card_query: Match[str]) -> str | MessageChain:
    """Handle ``/tarot info <query>`` encyclopedia lookup."""
    deck = await _get_deck()
    card = find_card(deck, card_query.result)
    if card is None:
        return (
            f"未找到与「{card_query.result}」匹配的塔罗牌"
            "（支持 0~77 编号或牌名）。"
        )
    return await render_card_info(
        deck,
        card,
        show_major_detail=_conf.show_major_detail,
        include_image=_conf.send_image,
        image_format=_conf.image_format,
        webp_quality=_conf.webp_quality,
        render_mode=_conf.render_mode,
        poster_theme=_conf.poster_theme,
        poster_quality=_conf.poster_quality,
        poster_format=_conf.poster_format,
        font_path=_conf.font_path,
    )


@disp.assign("reset")
@admins()
async def handle_tarot_reset(
    message: MessageChain,
    target_user: Match[str | At],
    caller_id: str = deref(User).id,
    platform: str = deref(Account).platform,
) -> str:
    """Delete today's daily tarot record for a member (admins/superusers)."""
    ats = message[At]
    if ats and ats[0].id:
        uid = ats[0].id
    elif target_user.available:
        val = target_user.result
        uid = (
            (val.id or caller_id)
            if isinstance(val, At)
            else val.strip().lstrip("@")
        )
    else:
        uid = caller_id
    await reset_daily_record(
        platform=platform,
        user_id=uid,
        timezone_name=_conf.timezone,
    )
    return f"🔄 已为用户 {uid} 重置今日塔罗运势，可重新抽取。"


@(
    listen(MessageCreatedEvent, priority=18)
    .if_(_has_sender)
    .propagate(fullmatch(("今日塔罗", "每日塔罗", "塔罗运势"), ignorecase=True))
)
async def on_daily_hotword(
    session: Session[MessageCreatedEvent],
    user_id: str = deref(User).id,
    platform: str = deref(Account).platform,
) -> None:
    """Trigger daily tarot fortune via exact hotword match filter sugar."""
    reply = await _build_daily_fortune(platform, user_id, major_only=False)
    await session.send(reply)


@(
    listen(MessageCreatedEvent, priority=18).propagate(
        fullmatch(("牌阵列表", "塔罗牌阵"), ignorecase=True)
    )
)
async def on_spread_catalog_hotword(
    session: Session[MessageCreatedEvent],
) -> None:
    """Trigger tarot spread catalog via exact hotword match filter sugar."""
    await session.send(render_spread_catalog(SPREADS))


@(
    listen(MessageCreatedEvent, priority=18).propagate(
        regexmatch(r"^(?:查塔罗|塔罗牌意|塔罗图鉴)\s*(?P<query>\S+)$")
    )
)
async def on_card_lookup_regex(
    session: Session[MessageCreatedEvent],
    matched: re.Match[str] = regex_origin(),
) -> None:
    """Look up tarot card encyclopedia via regexmatch + regex_origin() sugar."""
    query = matched.group("query")
    deck = await _get_deck()
    card = find_card(deck, query)
    if card is None:
        await session.send(f"未找到与「{query}」匹配的塔罗牌。")
        return
    msg = await render_card_info(
        deck,
        card,
        show_major_detail=_conf.show_major_detail,
        include_image=_conf.send_image,
        image_format=_conf.image_format,
        webp_quality=_conf.webp_quality,
        render_mode=_conf.render_mode,
        poster_theme=_conf.poster_theme,
        poster_quality=_conf.poster_quality,
        poster_format=_conf.poster_format,
        font_path=_conf.font_path,
    )
    await session.send(msg)


@(
    listen(MessageCreatedEvent, priority=18, propagators=_spread_guards())
    .if_(FilterPropagator(_conf.natural_filter))
    .propagate(
        regexmatch(r"^交互占卜(?:\s+(?P<spread>\S+))?(?:\s+(?P<topic>.+))?$")
    )
)
async def on_natural_interactive_spread(
    session: Session[MessageCreatedEvent],
    matched: re.Match[str] = regex_origin(),
) -> None:
    """Trigger interactive card-picking spread via natural-language filter."""
    result = await _run_spread_flow(
        session,
        spread_query=matched.group("spread"),
        topic=matched.group("topic"),
        interactive=True,
        step_mode=False,
        major_only=False,
    )
    if result is not None:
        await session.send(result)


@(
    listen(MessageCreatedEvent, priority=19, propagators=_cooldown_guards())
    .if_(FilterPropagator(_conf.natural_filter))
    .propagate(startswith(r"(?:塔罗占卜|抽塔罗|占卜)(?:[:：\s]+|$)"))
)
async def on_natural_divination(
    session: Session[MessageCreatedEvent],
    message: MessageChain,
) -> None:
    """Trigger single-card divination via natural-language prefix stripping."""
    topic = message.extract_plain_text().strip() or None
    deck = await _get_deck()
    drawn = draw_single(deck, major_only=_conf.major_only_default)
    reply = await render_single_draw(
        deck,
        drawn,
        question=topic,
        show_major_detail=_conf.show_major_detail,
        include_image=_conf.send_image,
        image_format=_conf.image_format,
        webp_quality=_conf.webp_quality,
        render_mode=_conf.render_mode,
        poster_theme=_conf.poster_theme,
        poster_quality=_conf.poster_quality,
        poster_format=_conf.poster_format,
        font_path=_conf.font_path,
    )
    await session.send(reply)


__all__ = [
    "TarotConfig",
    "tarot_cmd",
]
