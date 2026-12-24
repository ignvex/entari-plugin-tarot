# entari-plugin-tarot

基于 **Arclet Entari**（Satori 协议）的完整 78 张韦特塔罗牌占卜插件，零额外图形依赖，内置双牌库融合释义、确定性每日运势、5 套经典牌阵（支持交互式手动选牌）与图鉴检索，并深度运用 Entari 过滤器语法糖。

## 功能特性

- **完整 78 张韦特牌库融合**：整合 `newTarots.json`（78 张大小阿卡纳精炼关键词）与 `tarots.json`（22 张大阿卡纳英文名及详尽断语），支持 156 张正逆位卡面基于文件魔数自动匹配 `image/png` 与 `image/jpeg`。
- **单牌快抽 & 自然语言触发**：支持 `tarot [问题]`、`塔罗 [问题]`，或在 `@bot` / 私聊 / 引用回复时直接发送 `占卜 明天面试顺利吗`、`抽塔罗`。
- **每日专属塔罗运势**：`tarot daily` 或直发 `今日塔罗` / `每日塔罗` / `塔罗运势`，同一用户当天结果恒定；管理员可通过 `tarot reset [@成员]` 重置重抽。
- **多牌牌阵与交互式选牌**：内置**圣三角（3 张）**、**时间之流（3 张）**、**四要素（4 张）**、**二选一（5 张）**、**六芒星（7 张）**；支持 `--pick`（或 `@bot 交互占卜 圣三角 感情走向`）手动输入牌号抽牌，以及 `--step` 逐张揭晓。
- **牌意图鉴检索**：`tarot info <编号或牌名>` 或 `查塔罗 <牌名>`，支持 `0~77` 编号、中英文名及常见同义别名（如 `皇后`/`王后`、`圣杯1`/`圣杯ACE`、`金币`/`星币`、`星星`/`星辰`）。

## 指令速查

| 指令 / 触发词 | 说明 |
| :--- | :--- |
| `/tarot` / `/塔罗` | **直接单张随机抽牌**（内置 `/` 前缀支持，无需在 `entari.yml` 额外配 `prefix`） |
| `/tarot <问题> [-m\|--major] [-d\|--detail]` | 带占卜主题抽单张牌（`-m` 限定大阿卡纳，`-d` 强制展示详解） |
| `tarot daily [-m\|--major]` / `今日塔罗` | 查看今日个人固定塔罗运势 |
| `tarot spread [牌阵名] [问题] [-p\|--pick] [-s\|--step]` | 多牌牌阵占卜（`-p` 手动选牌，`-s` 逐张发送） |
| `tarot spreads` / `牌阵列表` | 列出全部内置牌阵与各位置含义 |
| `tarot info <牌名或编号>` / `查塔罗 <牌名>` | 查询指定塔罗牌正逆位释义与卡面 |
| `tarot reset [@成员或ID]` | 重置成员今日塔罗运势（仅管理员 / 超级用户） |
| `@bot 占卜 <问题>` / `@bot 交互占卜 [牌阵] [问题]` | 免指令前缀自然语言触发（范围可由 `natural_filter` 配置） |

## 配置示例（`entari.yml`）

```yaml
plugins:
  entari_plugin_tarot:
    show_major_detail: true
    major_only_default: false
    send_image: true
    spread_reveal_mode: combined  # combined 或 step
    cooldown_seconds: 3.0
    pick_timeout_seconds: 60.0
    natural_filter: "to_me"       # 支持 Entari 过滤器表达式，如 "direct or notice_me"
```
