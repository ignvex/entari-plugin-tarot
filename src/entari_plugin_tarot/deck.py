# cspell:words Arcana Tarots Hierophantor blake
"""Immutable tarot deck models, dual-JSON loader, and pure drawing functions."""

from __future__ import annotations

import functools
import hashlib
import json
import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

DEFAULT_ASSETS_DIR: Final[Path] = Path(__file__).resolve().parent / "assets"
_MAJOR_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(?P<cn>[^()]+)\((?P<en>[^()]+)\)$"
)
_MULTI_SPACE_PATTERN: Final[re.Pattern[str]] = re.compile(r"\s{2,}")
_PICK_SPLIT_PATTERN: Final[re.Pattern[str]] = re.compile(r"[\s,，、;；]+")
_KEY_STRIP_PREFIX: Final[re.Pattern[str]] = re.compile(
    r"^(?:#|no\.?|第)\s*", re.IGNORECASE
)
_KEY_STRIP_SUFFIX: Final[re.Pattern[str]] = re.compile(r"\s*(?:号牌|号|牌)$")

_MANUAL_ALIASES: Final[Mapping[str, tuple[str, ...]]] = {
    "愚者": ("愚人",),
    "女祭司": ("女教皇", "祭司"),
    "皇后": ("女皇",),
    "教皇": ("祭司长",),
    "隐士": ("隐者",),
    "命运之轮": ("命运轮",),
    "倒吊人": ("吊人", "悬吊者"),
    "节制": ("节欲",),
    "塔": ("高塔",),
    "星辰": ("星星", "星"),
}
_SUIT_SYNONYMS: Final[Mapping[str, tuple[str, ...]]] = {
    "星币": ("金币", "钱币", "五角星"),
    "圣杯": (),
    "宝剑": (),
    "权杖": (),
}


class TarotError(Exception):
    """Base error for tarot deck and spread operations."""


class TarotDataError(TarotError):
    """Raised when tarot JSON metadata or card images are invalid or missing."""


class SpreadNotFoundError(TarotError):
    """Raised when a requested tarot spread name does not match any spec."""


class PickValidationError(TarotError):
    """Raised when user-supplied card pick numbers are out of bounds."""


@dataclass(frozen=True, slots=True)
class TarotCard:
    """Single tarot card metadata merged from primary and major-detail JSONs.

    Attributes:
        card_id: Zero-based card identifier in ``0..77`` (``0..21`` are Major).
        name: Canonical Chinese card title.
        english_name: English Major Arcana title when available, else ``None``.
        is_major: Whether the card belongs to the 22 Major Arcana.
        upright_meaning: Concise upright keywords.
        reversed_meaning: Concise reversed keywords.
        detail_upright: Extended Major Arcana upright reading, if available.
        detail_reversed: Extended Major Arcana reversed reading, if available.
        image_rel_path: Relative image path under ``assets_dir``.
    """

    card_id: int
    name: str
    english_name: str | None
    is_major: bool
    upright_meaning: str
    reversed_meaning: str
    detail_upright: str | None
    detail_reversed: str | None
    image_rel_path: str


@dataclass(frozen=True, slots=True)
class SpreadPosition:
    """Single slot definition inside a tarot spread.

    Attributes:
        index: One-based slot index in reveal order.
        title: Short slot label such as ``"过去"`` or ``"现在"``.
        meaning: Explanation of what this slot represents in the reading.
    """

    index: int
    title: str
    meaning: str


@dataclass(frozen=True, slots=True)
class SpreadSpec:
    """Built-in multi-card tarot spread specification.

    Attributes:
        key: Stable ASCII identifier.
        name: Display Chinese name of the spread.
        aliases: Accepted lookup aliases for user input.
        summary: One-line description of suitable divination questions.
        positions: Ordered slot definitions; length determines draw count.
    """

    key: str
    name: str
    aliases: tuple[str, ...]
    summary: str
    positions: tuple[SpreadPosition, ...]


@dataclass(frozen=True, slots=True)
class DrawnCard:
    """Resolved card draw outcome paired with orientation and optional slot.

    Attributes:
        card: The drawn ``TarotCard`` entity.
        is_reversed: ``True`` for reversed (逆位), ``False`` for upright (正位).
        position: Associated ``SpreadPosition`` in multi-card spreads.
    """

    card: TarotCard
    is_reversed: bool
    position: SpreadPosition | None = None

    @property
    def orientation_label(self) -> str:
        """Return localized orientation text (``'逆位'`` or ``'正位'``)."""
        return "逆位" if self.is_reversed else "正位"


@dataclass(frozen=True, slots=True)
class TarotDeck:
    """Loaded immutable tarot deck with prebuilt ID and alias indices."""

    assets_dir: Path
    cards: tuple[TarotCard, ...]
    by_id: Mapping[int, TarotCard]
    alias_index: Mapping[str, TarotCard]


SPREADS: Final[tuple[SpreadSpec, ...]] = (
    SpreadSpec(
        key="triangle",
        name="圣三角牌阵",
        aliases=("圣三角", "三角", "triangle"),
        summary="梳理问题成因、当前处境与最终走向的经典三牌阵",
        positions=(
            SpreadPosition(1, "原因", "导致当前局面的根源与背景"),
            SpreadPosition(2, "现状", "当下所处的核心状态与矛盾"),
            SpreadPosition(3, "结果", "顺应当前趋势演进的可能结局"),
        ),
    ),
    SpreadSpec(
        key="timeline",
        name="时间之流牌阵",
        aliases=("时间之流", "时间流", "时间", "timeline"),
        summary="按过去、现在、未来三条时间线审视事件脉络",
        positions=(
            SpreadPosition(1, "过去", "已经发生并持续产生影响的往事"),
            SpreadPosition(2, "现在", "眼前正在经历的局势与心态"),
            SpreadPosition(3, "未来", "接下来即将浮现的发展方向"),
        ),
    ),
    SpreadSpec(
        key="elements",
        name="四要素牌阵",
        aliases=("四要素", "四元素", "elements"),
        summary="从行动、情感、思维、现实四个维度全面剖析问题",
        positions=(
            SpreadPosition(1, "火·行动", "行动力、热情与推进阻碍"),
            SpreadPosition(2, "水·情感", "情绪感受与人际关系流动"),
            SpreadPosition(3, "风·思维", "理性判断、沟通与策略盲区"),
            SpreadPosition(4, "土·现实", "物质条件、资源与落地基础"),
        ),
    ),
    SpreadSpec(
        key="choice",
        name="二选一牌阵",
        aliases=("二选一", "抉择", "选择", "choice"),
        summary="对比两条备选路径各自的发展过程与结局",
        positions=(
            SpreadPosition(1, "求问者现状", "面对抉择时的真实心态与处境"),
            SpreadPosition(2, "方案A过程", "踏上第一条路径后将经历的状况"),
            SpreadPosition(3, "方案A结果", "第一条路径最终导向的局面"),
            SpreadPosition(4, "方案B过程", "踏上第二条路径后将经历的状况"),
            SpreadPosition(5, "方案B结果", "第二条路径最终导向的局面"),
        ),
    ),
    SpreadSpec(
        key="hexagram",
        name="六芒星牌阵",
        aliases=("六芒星", "大卫之星", "hexagram"),
        summary="深度审视复杂议题的内外因素、潜意识期望与指引",
        positions=(
            SpreadPosition(1, "过去成因", "问题形成的远因与既往轨迹"),
            SpreadPosition(2, "当前处境", "眼下面临的客观局势"),
            SpreadPosition(3, "未来趋势", "短期内即将显现的变化"),
            SpreadPosition(4, "应对建议", "破局或改善现状的行动指引"),
            SpreadPosition(5, "环境外因", "周围人事物施加的外部影响"),
            SpreadPosition(6, "内心期望", "潜意识里的真实渴望或担忧"),
            SpreadPosition(7, "最终结果", "综合内外因素后的整体走向"),
        ),
    ),
)


def resolve_assets_dir(custom_dir: str | Path | None = None) -> Path:
    """Resolve tarot asset directory path, falling back to bundled assets.

    Args:
        custom_dir: Optional user-configured directory path. Empty strings or
            ``None`` resolve to the bundled package ``assets`` folder.

    Returns:
        Absolute resolved ``Path`` to the tarot asset root directory.
    """
    if custom_dir is None:
        return DEFAULT_ASSETS_DIR
    if isinstance(custom_dir, str) and not custom_dir.strip():
        return DEFAULT_ASSETS_DIR
    return Path(custom_dir).expanduser().resolve()


def _clean_text(value: object, *, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise TarotDataError(f"Invalid tarot string field: {field_name}")
    return _MULTI_SPACE_PATTERN.sub(" ", value).strip()


def _parse_json_object(path: Path) -> dict[str, object]:
    if not path.is_file():
        raise TarotDataError(f"Tarot JSON file not found: {path}")
    loaded: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        raise TarotDataError(f"Expected JSON object in {path}")
    return loaded


def _extract_major_detail(
    raw_major: Mapping[str, object],
) -> dict[int, tuple[str | None, str, str]]:
    details: dict[int, tuple[str | None, str, str]] = {}
    for key, entry in raw_major.items():
        if not key.isdigit() or not isinstance(entry, dict):
            continue
        raw_name = _clean_text(entry.get("name"), field_name=f"tarots[{key}]")
        info = entry.get("info")
        if not isinstance(info, dict):
            raise TarotDataError(f"Missing info block in tarots[{key}]")
        english: str | None = None
        if matched := _MAJOR_NAME_PATTERN.match(raw_name):
            english = matched.group("en").strip()
            if english == "The Hierophantor the Pope":
                english = "The Hierophant"
        up = _clean_text(info.get("description"), field_name="description")
        rev = _clean_text(
            info.get("reverseDescription"), field_name="reverseDescription"
        )
        details[int(key)] = (english, up, rev)
    return details


def _normalize_lookup_key(raw: str) -> str:
    cleaned = _KEY_STRIP_PREFIX.sub("", raw.strip())
    cleaned = _KEY_STRIP_SUFFIX.sub("", cleaned)
    return re.sub(r"[\s·\-_]+", "", cleaned).casefold()


def _iter_card_aliases(card: TarotCard) -> list[str]:
    names = [str(card.card_id), card.name]
    if card.english_name:
        names.append(card.english_name)
        if card.english_name.lower().startswith("the "):
            names.append(card.english_name[4:])
    for alias in _MANUAL_ALIASES.get(card.name, ()):
        names.append(alias)
    expanded = list(names)
    for item in names:
        if item.endswith("王后"):
            expanded.append(item[:-2] + "皇后")
        if item.upper().endswith("ACE"):
            stem = item[:-3]
            expanded.extend((f"{stem}1", f"{stem}一", f"{stem}首"))
    suit_expanded = list(expanded)
    for suit, synonyms in _SUIT_SYNONYMS.items():
        for item in expanded:
            if item.startswith(suit):
                tail = item[len(suit) :]
                suit_expanded.extend(f"{syn}{tail}" for syn in synonyms)
    return suit_expanded


def _build_card(
    key: str,
    entry: object,
    major_details: Mapping[int, tuple[str | None, str, str]],
) -> TarotCard:
    if not key.isdigit() or not isinstance(entry, dict):
        raise TarotDataError(f"Invalid card record for key {key!r}")
    card_id = int(key)
    name = _clean_text(entry.get("name"), field_name=f"newTarots[{key}].name")
    info = entry.get("info")
    if not isinstance(info, dict):
        raise TarotDataError(f"Missing info dict in newTarots[{key}]")
    rel_img = _clean_text(info.get("imgUrl"), field_name=f"imgUrl[{key}]")
    if rel_img.endswith(".ppg"):
        rel_img = f"{rel_img[:-4]}.png"
    english, detail_up, detail_rev = major_details.get(
        card_id, (None, None, None)
    )
    return TarotCard(
        card_id=card_id,
        name=name,
        english_name=english,
        is_major=0 <= card_id <= 21,
        upright_meaning=_clean_text(
            info.get("description"), field_name=f"description[{key}]"
        ),
        reversed_meaning=_clean_text(
            info.get("reverseDescription"),
            field_name=f"reverseDescription[{key}]",
        ),
        detail_upright=detail_up,
        detail_reversed=detail_rev,
        image_rel_path=rel_img,
    )


@functools.cache
def _load_cached_deck(resolved_dir: Path) -> TarotDeck:
    raw_full = _parse_json_object(resolved_dir / "newTarots.json")
    major_path = resolved_dir / "tarots.json"
    major_details = (
        _extract_major_detail(_parse_json_object(major_path))
        if major_path.is_file()
        else {}
    )
    built = [
        _build_card(key, entry, major_details)
        for key, entry in raw_full.items()
    ]
    cards = tuple(sorted(built, key=lambda c: c.card_id))
    if not cards:
        raise TarotDataError(f"No tarot cards loaded from {resolved_dir}")
    by_id = {card.card_id: card for card in cards}
    alias_index: dict[str, TarotCard] = {}
    for card in cards:
        for alias in _iter_card_aliases(card):
            norm = _normalize_lookup_key(alias)
            if norm:
                alias_index.setdefault(norm, card)
    return TarotDeck(
        assets_dir=resolved_dir,
        cards=cards,
        by_id=by_id,
        alias_index=alias_index,
    )


def load_deck(custom_dir: str | Path | None = None) -> TarotDeck:
    """Load and cache the merged 78-card tarot deck from disk.

    Call via ``asyncio.to_thread`` on the first request inside async handlers so
    JSON reading never blocks the event loop; subsequent calls hit the in-memory
    ``functools.cache`` keyed by resolved directory path.

    Args:
        custom_dir: Optional custom directory containing ``newTarots.json`` and
            image subdirectories. Defaults to bundled package ``assets``.

    Returns:
        Immutable ``TarotDeck`` containing all cards and lookup tables.

    Raises:
        TarotDataError: If required JSON files are missing or malformed.
    """
    return _load_cached_deck(resolve_assets_dir(custom_dir))


def resolve_card_image_path(
    deck: TarotDeck,
    card: TarotCard,
    *,
    is_reversed: bool,
) -> Path:
    """Return the absolute image path for a card in upright or reversed state.

    Args:
        deck: Loaded ``TarotDeck`` providing the root ``assets_dir``.
        card: Target ``TarotCard`` metadata.
        is_reversed: ``True`` to select from ``Reverse/``, ``False`` for
            upright artwork.

    Returns:
        Resolved ``Path`` pointing to the card image file on disk.

    Raises:
        TarotDataError: If the target image file does not exist on disk.
    """
    prefix = deck.assets_dir / "Reverse" if is_reversed else deck.assets_dir
    target = prefix / card.image_rel_path
    if not target.is_file():
        raise TarotDataError(f"Card image file missing: {target}")
    return target


def find_card(deck: TarotDeck, query: str) -> TarotCard | None:
    """Look up a card by numeric ID (``0..77``), Chinese/English name, or alias.

    Args:
        deck: Loaded ``TarotDeck`` to query.
        query: User-supplied card identifier or name (prefixes like ``#`` or
            ``第...号牌`` and variants like ``皇后``/``王后`` are normalized).

    Returns:
        Matching ``TarotCard``, or ``None`` if no card matches ``query``.
    """
    norm = _normalize_lookup_key(query)
    if not norm:
        return None
    if exact := deck.alias_index.get(norm):
        return exact
    return next(
        (card for key, card in deck.alias_index.items() if norm in key),
        None,
    )


def find_spread(query: str | None = None) -> SpreadSpec:
    """Resolve a built-in tarot spread by name or alias.

    Args:
        query: Spread name or alias; ``None`` or blank selects ``圣三角牌阵``.

    Returns:
        Matched ``SpreadSpec``.

    Raises:
        SpreadNotFoundError: If ``query`` does not match any built-in spread.
    """
    if query is None or not query.strip():
        return SPREADS[0]
    norm = _normalize_lookup_key(query)
    for spread in SPREADS:
        candidates = (spread.key, spread.name, *spread.aliases)
        if any(_normalize_lookup_key(item) == norm for item in candidates):
            return spread
    available = "、".join(s.name.removesuffix("牌阵") for s in SPREADS)
    raise SpreadNotFoundError(f"未知牌阵「{query}」，可选：{available}")


def _candidate_cards(
    deck: TarotDeck, *, major_only: bool
) -> tuple[TarotCard, ...]:
    if not major_only:
        return deck.cards
    return tuple(card for card in deck.cards if card.is_major)


def draw_single(
    deck: TarotDeck,
    *,
    major_only: bool = False,
    rng: random.Random | None = None,
) -> DrawnCard:
    """Draw a single random tarot card with 50/50 upright/reversed orientation.

    Args:
        deck: Loaded ``TarotDeck``.
        major_only: Restrict pool to the 22 Major Arcana when ``True``.
        rng: Optional ``random.Random`` instance for deterministic testing.

    Returns:
        ``DrawnCard`` without a spread position.
    """
    chooser = rng or random.SystemRandom()
    pool = _candidate_cards(deck, major_only=major_only)
    return DrawnCard(
        card=chooser.choice(pool),
        is_reversed=bool(chooser.getrandbits(1)),
    )


def draw_daily(
    deck: TarotDeck,
    *,
    day: date,
    platform: str,
    user_id: str,
    salt: int = 0,
    major_only: bool = False,
) -> DrawnCard:
    """Draw a deterministic daily card scoped to date, platform, and user.

    Args:
        deck: Loaded ``TarotDeck``.
        day: Calendar date anchoring the fortune.
        platform: Satori platform identifier (for example ``"onebot"``).
        user_id: Platform-scoped user identifier.
        salt: Reset counter salt; incrementing produces a fresh draw that day.
        major_only: Restrict pool to the 22 Major Arcana when ``True``.

    Returns:
        Deterministic ``DrawnCard`` for the given inputs.
    """
    payload = f"{day.isoformat()}|{platform}|{user_id}|{salt}".encode()
    digest = hashlib.blake2b(payload, digest_size=16).digest()
    seeded_rng = random.Random(int.from_bytes(digest, "big"))
    return draw_single(deck, major_only=major_only, rng=seeded_rng)


def parse_pick_numbers(
    raw: str,
    *,
    required_count: int,
    max_index: int,
) -> tuple[int, ...]:
    """Parse and validate 1-based face-down card numbers typed by a user.

    Args:
        raw: Space- or comma-separated integers typed by the user.
        required_count: Exact number of distinct slots required by the spread.
        max_index: Maximum valid 1-based card index (``22`` or ``78``).

    Returns:
        Tuple of validated unique 1-based indices of length ``required_count``.

    Raises:
        PickValidationError: If tokens are non-numeric, duplicated, wrong count,
            or outside ``1..max_index``.
    """
    tokens = [tok for tok in _PICK_SPLIT_PATTERN.split(raw.strip()) if tok]
    if len(tokens) != required_count:
        raise PickValidationError(
            f"需要选择 {required_count} 个不重复的牌号（1~{max_index}），"
            f"当前输入了 {len(tokens)} 个。"
        )
    numbers: list[int] = []
    seen: set[int] = set()
    for token in tokens:
        if not token.isdigit():
            raise PickValidationError(
                f"「{token}」不是有效数字，请输入 1~{max_index} 之间的整数。"
            )
        value = int(token)
        if not (1 <= value <= max_index):
            raise PickValidationError(
                f"牌号 {value} 超出范围，请输入 1~{max_index} 之间的整数。"
            )
        if value in seen:
            raise PickValidationError(f"牌号 {value} 重复了，请选择不同的牌。")
        seen.add(value)
        numbers.append(value)
    return tuple(numbers)


def draw_spread(
    deck: TarotDeck,
    spread: SpreadSpec,
    *,
    pick_indices: Sequence[int] | None = None,
    major_only: bool = False,
    rng: random.Random | None = None,
) -> tuple[DrawnCard, ...]:
    """Draw cards without replacement for every slot in a ``SpreadSpec``.

    Args:
        deck: Loaded ``TarotDeck``.
        spread: Target ``SpreadSpec`` defining slot count and meanings.
        pick_indices: Optional 1-based indices into the freshly shuffled deck
            chosen interactively by the user; matches ``spread.positions``.
        major_only: Restrict pool to the 22 Major Arcana when ``True``.
        rng: Optional ``random.Random`` instance for deterministic testing.

    Returns:
        Ordered tuple of ``DrawnCard`` matching ``spread.positions``.

    Raises:
        PickValidationError: If ``pick_indices`` count, uniqueness, or bounds
            are invalid for the candidate pool.
    """
    chooser = rng or random.SystemRandom()
    pool = list(_candidate_cards(deck, major_only=major_only))
    count = len(spread.positions)
    if pick_indices is None:
        chosen = chooser.sample(pool, count)
    else:
        if len(pick_indices) != count or len(set(pick_indices)) != count:
            raise PickValidationError(f"必须提供 {count} 个不重复的牌号。")
        if any(idx < 1 or idx > len(pool) for idx in pick_indices):
            raise PickValidationError(f"牌号必须在 1~{len(pool)} 之间。")
        chooser.shuffle(pool)
        chosen = [pool[idx - 1] for idx in pick_indices]
    return tuple(
        DrawnCard(
            card=card,
            is_reversed=bool(chooser.getrandbits(1)),
            position=pos,
        )
        for card, pos in zip(chosen, spread.positions, strict=True)
    )
