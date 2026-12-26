# entari-plugin-tarot

基于 Arclet Entari 与 Takumi 实现的 78 张韦特塔罗占卜插件。

## 功能清单

- **日常占卜**：单牌随机占卜、每日塔罗运势（按时区跨天刷新、`localdata` 持久化、卡面主色匹配中国传统幸运色）、管理员重置当日记录
- **经典牌阵**：圣三角（3 张）、时间之流（3 张）、四要素（4 张）、二选一（5 张）、六芒星（7 张），支持交互式选牌与逐张揭晓
- **塔罗图鉴**：内置 B 站「幻星集」2233 塔罗 78 张无损原图（支持 `assets_dir` 自定义牌库），支持按 0~77 编号、中英文牌名及常见别名检索正逆位释义
- **海报渲染**：复用 `entari-plugin-htmlrender`（Takumi 无浏览器引擎，未启用时自动回退内置渲染器）、珍珠白 / 午夜金自适应毛玻璃海报、内置宋 / 楷 / Cinzel 字体、启动后台预压缩缩略图缓存、保留 `classic` 传统图文模式

## 1. 快速安装/更新

环境要求：Python `>=3.12`。

```bash
# 安装
uv add git+https://github.com/ignvex/entari-plugin-tarot.git

# 更新
uv sync -P entari-plugin-tarot
```

使用 `pip` 安装或更新

```bash
pip install -U git+https://github.com/ignvex/entari-plugin-tarot.git
```

## 2. 插件配置

在 `entari.yml` 中启用插件（推荐同时启用 `htmlrender` 共享 Takumi 渲染服务）：

```yaml
plugins:
  htmlrender:
    provider: takumi
    startup: probe
  entari_plugin_tarot: {}
```

补充参数

```yaml
plugins:
  entari_plugin_tarot:
    render_mode: poster              # 输出模式：poster（毛玻璃签卡，默认）或 classic（传统图文）
    poster_theme: auto               # 海报色调：auto（按黑白牌款自适应，默认）、mist（珍珠白）或 slate（午夜金）
    spread_text_layout: reading_list # 牌阵排版：reading_list（底部解读列表，默认）或 card_column（3/4 牌分列）
    poster_format: jpeg              # 海报格式：jpeg（4:4:4 全色度，默认）或 png（无损）
    poster_quality: 92               # JPEG 质量（1~100），仅 poster_format 为 jpeg 时生效
    warmup_on_startup: true          # 启动后后台预压缩低分辨率缩略图并预热 Takumi
    font_path: null                  # 自定义中文字体路径，留空使用内置字体
    assets_dir: null                 # 自定义牌库资源目录，留空使用内置 78 张韦特牌
    show_major_detail: true          # 大阿卡纳是否附带详尽断语
    major_only_default: false        # 默认是否仅从 22 张大阿卡纳抽牌
    send_image: true                 # 是否附带塔罗卡面或海报图片
    image_format: original           # classic 模式图片格式：original（无损原图，默认）或 webp
    webp_quality: 90                 # classic 模式 WebP 质量（1~100）
    timezone: "Asia/Shanghai"        # 每日塔罗跨天刷新的 IANA 时区
    spread_reveal_mode: combined     # 牌阵揭晓方式：combined（单图合并，默认）或 step（逐张发送）
    cooldown_seconds: 3.0            # 同频道抽牌冷却时间（秒），设为 0 关闭
    pick_timeout_seconds: 60.0       # 交互式选牌等待超时时间（秒）
    natural_filter: "to_me"          # 免前缀自然语言触发的 Entari 过滤器表达式
```

## 3. 便捷指令

```text
/tarot                                      # 单张随机抽牌（别名 /塔罗）
/tarot <问题> [-m] [-d]                     # 带主题单牌占卜（-m 仅大阿卡纳，-d 强制展示详解）
/tarot daily [-m]                           # 今日个人运势，或直发「今日塔罗 / 每日塔罗 / 塔罗运势」
/tarot spread [牌阵] [问题] [-p] [-s] [-m]  # 多牌牌阵占卜（-p 交互选牌，-s 逐张揭晓，默认圣三角）
/tarot spreads                              # 列出内置牌阵与牌位，或直发「牌阵列表 / 塔罗牌阵」
/tarot info <牌名或0~77>                    # 查询指定牌正逆位释义与卡面，或直发「查塔罗 <牌名>」
/tarot reset [@成员或ID]                    # 重置成员今日塔罗记录（仅管理员 / 超级用户）
@bot 占卜 [问题]                            # 免指令前缀单牌占卜（范围由 natural_filter 控制）
@bot 交互占卜 [牌阵] [问题]                 # 免指令前缀交互选牌牌阵占卜
```
