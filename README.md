# entari-plugin-tarot

基于 **Arclet Entari**（Satori 协议，Python `>=3.12`）的完整 78 张韦特塔罗牌占卜插件：磁盘完整保留 78 张正位无损原图，运行时通过 Pillow 在后台线程执行逆位内存 180° 旋转与 WebP 实时编码缓存，每日运势采用 `secrets.SystemRandom()` 真随机配合 `localdata` 跨天持久化，并深度运用 Entari 过滤器语法糖。

## 功能特性

- **正位无损原图 + 运行时动态旋转与 WebP 缓存**：完整保留 22 张大阿卡纳 PNG 与 56 张小阿卡纳原图字节流，逆位在内存中通过 `Image.Transpose.ROTATE_180` 无损旋转，默认在后台线程实时转码为 WebP（显式标记 `mime="image/webp"`）并配 156 槽位字节级 `lru_cache`（热重载自动清理）。
- **单牌快抽 & 自然语言触发**：支持 `/tarot`、`/塔罗` 无参数直接抽牌，`/tarot <问题>` 带题占卜，或在 `@bot` / 私聊 / 引用回复时直接发送 `占卜 明天面试顺利吗`、`抽塔罗`。
- **真随机每日运势 + `localdata` 当日持久化**：`/tarot daily` 或直发 `今日塔罗` / `每日塔罗` / `塔罗运势`，统一采用 `secrets.SystemRandom()` 真随机抽取并写入 `daily_tarot.json`（`asyncio.Lock` 保护，按配置时区跨天自动清零）；管理员可通过 `/tarot reset [@成员]` 删除当日记录重抽。
- **多牌牌阵与交互式选牌**：内置**圣三角（3 张）**、**时间之流（3 张）**、**四要素（4 张）**、**二选一（5 张）**、**六芒星（7 张）**；支持 `--pick`（或 `@bot 交互占卜 圣三角 感情走向`）手动输入牌号抽牌，以及 `--step` 逐张揭晓。
- **牌意图鉴检索**：`/tarot info <编号或牌名>` 或 `查塔罗 <牌名>`，支持 `0~77` 编号、中英文名及常见同义别名（如 `皇后`/`王后`、`圣杯1`/`圣杯ACE`、`金币`/`星币`、`星星`/`星辰`）。

## 指令速查

| 指令 / 触发词                                             | 说明                                                                           |
| :-------------------------------------------------------- | :----------------------------------------------------------------------------- |
| `/tarot` / `/塔罗`                                        | **直接单张随机抽牌**（内置 `/` 前缀支持，无需在 `entari.yml` 额外配 `prefix`） |
| `/tarot <问题> [-m\|--major] [-d\|--detail]`              | 带占卜主题抽单张牌（`-m` 限定大阿卡纳，`-d` 强制展示详解）                     |
| `/tarot daily [-m\|--major]` /w `今日塔罗`                | 查看今日个人塔罗运势（真随机抽取，`daily_tarot.json` 当日缓存）                |
| `/tarot spread [牌阵名] [问题] [-p\|--pick] [-s\|--step]` | 多牌牌阵占卜（`-p` 手动选牌，`-s` 逐张发送）                                   |
| `/tarot spreads` / `牌阵列表`                             | 列出全部牌阵与各位置含义                                                       |
| `/tarot info <牌名或编号>` / `查塔罗 <牌名>`              | 查询指定塔罗牌正逆位释义与卡面                                                 |
| `/tarot reset [@成员或ID]`                                | 删除成员今日塔罗记录以便重抽（仅管理员 / 超级用户）                            |
| `@bot 占卜 <问题>` / `@bot 交互占卜 [牌阵] [问题]`        | 免指令前缀自然语言触发（范围可由 `natural_filter` 配置）                       |

## 配置示例（`entari.yml`）

```yaml
plugins:
  entari_plugin_tarot:
    show_major_detail: true
    major_only_default: false
    send_image: true
    image_format: webp # webp 实时转码压缩，或 original 保持原格式
    webp_quality: 90 # 1~100
    timezone: "Asia/Shanghai" # 每日塔罗跨天刷新的 IANA 时区
    spread_reveal_mode: combined # combined 或 step
    cooldown_seconds: 3.0
    pick_timeout_seconds: 60.0
    natural_filter: "to_me" # 支持 Entari 过滤器表达式，如 "direct or notice_me"
```
