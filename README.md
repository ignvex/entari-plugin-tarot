# entari-plugin-tarot

基于 **Arclet Entari**（Satori 协议，Python `>=3.12`）的完整 78 张韦特塔罗牌占卜插件（内置 B 站「幻星集」2233 塔罗原图）：磁盘完整保留 78 张正位无损原图，启动后在后台预压缩 78×2×2 张低分辨率 WebP 缩略图至内存与 `localdata` 缓存，默认复用 `entari-plugin-htmlrender`（**Takumi** Rust 渲染引擎，无需浏览器）合成深星夜蓝黑画册风图文海报，同时保留传统图文模式（`classic`）。

## 功能特性

- **Takumi 无浏览器图文海报（复用公共渲染服务）**：优先复用 `Launart` 中的 `entari-plugin-htmlrender`（`provider: takumi`）共享渲染服务；若宿主未启用 `htmlrender`，自动回退至进程内共享 `takumi_py.Renderer`，在纯 CPU 环境下单张出图仅需约 `25~70 ms`。
- **原图无损保留 + 启动低分辨率预压缩预热**：78 张正位原图字节流保持 100% 不动。启动后后台线程池并行生成两档预旋转 WebP 缩略图（单牌 `288×576`、多牌 `228×456`，共 312 张），首次冷预热约 `3s`，重启命中磁盘缓存约 `25ms`；配合 Takumi `2x` Retina 高清倍率输出锐利文字与卡面。
- **Apple Music 空间全幅扩图模糊 + 自适应浅/深调无圆角贴边毛玻璃**：按卡面在 2D 牌阵中的真实方位将卡面作为整体扩图铺满全画布并高斯模糊（左右明暗与上下层次自然渐变），上下文字采用无圆角贴边通栏 `backdrop-filter` 毛玻璃；默认 `poster_theme: auto` 下白色系牌款（大阿卡纳/圣杯/星币）自动采用浅调柔雾 `mist`，黑色系牌款（权杖/宝剑）自动采用深调流光 `slate`。
- **内置正统思源宋黑双字体（`Noto Serif SC Bold` + `Noto Sans SC Regular`，OFL）**：标题、牌名与牌位采用 **思源宋体 Bold**，解读正文采用 **思源黑体 Regular**，在无系统中文字体的 Linux 服务器上也能开箱渲染极具质感的中文排版；若 `htmlrender` 已注册自定义字体或配置了 `font_path` 则优先使用。
- **双模式多牌排版**：
  - `card_column`（默认）：解读关键词紧跟每张牌的宽度分列对齐（大阿卡纳详解收口在底部）。
  - `reading_list`：牌面下方统一以通栏横排列表从左至右展示全部牌意解读。
- **真随机每日运势 + `localdata` 当日持久化**：`/tarot daily` 或直发 `今日塔罗` / `每日塔罗` / `塔罗运势`，统一采用 `secrets.SystemRandom()` 真随机抽取并写入 `daily_tarot.json`（按配置时区跨天自动清零）。
- **多牌牌阵与交互式选牌**：内置**圣三角（3 张）**、**时间之流（3 张）**、**四要素（4 张）**、**二选一（5 张，分枝对比面板）**、**六芒星（7 张，4+3 布局）**；支持 `--pick` 手动选牌与 `--step` 逐张揭晓。

## 指令速查

| 指令 / 触发词 | 说明 |
| :--- | :--- |
| `/tarot` / `/塔罗` | 直接单张随机抽牌（无问题时不显示多余顶部抬头） |
| `/tarot <问题> [-m\|--major] [-d\|--detail]` | 带占卜主题抽单张牌（`-m` 限定大阿卡纳，`-d` 强制展示详解） |
| `/tarot daily [-m\|--major]` / `今日塔罗` | 查看今日个人塔罗运势（当日落盘缓存） |
| `/tarot spread [牌阵名] [问题] [-p\|--pick] [-s\|--step]` | 多牌牌阵占卜（`-p` 手动选牌，`-s` 逐张发送） |
| `/tarot spreads` / `牌阵列表` | 列出全部内置牌阵与各位置含义 |
| `/tarot info <牌名或编号>` / `查塔罗 <牌名>` | 查询指定塔罗牌正逆位释义与卡面 |
| `/tarot reset [@成员或ID]` | 删除成员今日记录以便重抽（仅管理员 / 超级用户） |
| `@bot 占卜 <问题>` / `@bot 交互占卜 [牌阵] [问题]` | 免指令前缀自然语言触发（范围可由 `natural_filter` 配置） |

## 配置示例（`entari.yml`）

推荐在 Bot 中同时启用共享渲染服务 `entari_plugin_htmlrender`（`provider: takumi`）：

```yaml
plugins:
  htmlrender:
    provider: takumi
    startup: probe

  entari_plugin_tarot:
    render_mode: poster              # poster（紧凑毛玻璃签卡）或 classic（传统图文）
    poster_theme: auto               # auto（按黑白牌款自适应浅/深调，默认）、mist 或 slate
    spread_text_layout: reading_list # reading_list（裸牌+底部紧凑解读，默认）或 card_column
    poster_quality: 88               # 签卡 WebP 压缩质量（1~100）
    warmup_on_startup: true          # 启动后后台预压缩低分辨率卡面并预热 Takumi
    font_path: null                  # 可选：自定义中文字体路径
    show_major_detail: true
    major_only_default: false
    send_image: true
    image_format: webp               # classic 模式：webp 或 original
    webp_quality: 90                 # classic 模式 WebP 质量
    timezone: "Asia/Shanghai"
    spread_reveal_mode: combined     # combined 或 step
    cooldown_seconds: 3.0
    pick_timeout_seconds: 60.0
    natural_filter: "to_me"
```
