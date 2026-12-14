# 错误处理手册（v4 · 含 2026-12-06 至 2026-12-14 五场实战复盘）

本手册汇总《疾风劲草》《第二个信号》《洛基 第一季》《权力的游戏 第二季》《权力的游戏 第三季》五场真实生产任务中踩过的坑与已固化到 `v1.6.0` 的可复用恢复模式。

---

## 1. 沙箱无网触发无效退避与后台竞态

**现象**：无网沙箱内执行 `fetch` 时，`movie.douban.com` 报 `NameResolutionError`，旧版脚本仍无差别重试 6 次并 `sleep` 24 秒，导致超 10 秒转后台，随后 `kill` 报 `task is not running (status: DONE)`。

**处理（v2+ 已固化）**：
- `DoubanClient` 对 `socket.gaierror` / `NameResolutionError` / `ConnectionRefusedError` 等确定性环境阻断**零重试、立即退出码 `2`**；
- Agent 见到退出码 `2` 直接以 `BypassSandbox: true` 重跑单条抓取命令，不串联无关本地步骤。

## 2. 豆瓣反爬：工作量证明挑战与限流

**现象**：直接请求返回“载入中 ...”，HTML 内含 `form#sec`、`tok/cha/sol/red` 和 `difficulty = 4`。

**处理**：
- 求解 `sha512(cha + nonce)` 前 `difficulty` 位为 `0` 后，**POST 到 `https://sec.douban.com/c`**（不要 POST 到 `movie.douban.com/c`，否则 404）；
- 自动将通过挑战后的 Cookie 缓存到 `.douban_session.json`（有效期 6 小时），支持跨命令通过 `--cookie-cache` 共享给 `posters-scan`，避免重复解 PoW；
- 详情页并发使用全局令牌桶节流，遇 403/429/挑战页自动动态退避加长间隔；静态图片域名 `img*.doubanio.com` 使用独立线程池并发下载。

## 3. 条目 404 与“按人物查看” 403

- **条目 404**：新条目或错误 ID 勿盲目换 ID 猜测，先跑 `search` 验证真实条目，或用已登录浏览器核实。
- **按人物筛选 API 403**：`/j/movie/j_still_album_appeared_celebrities` 要求登录；但列表页 URL 参数 `appeared_personage_ids=<celebrity_id>` 可直接按人物过滤（见 §9 模式 2）。

## 4. 演职员信息与重复上传图

- 主条目页 `#celebrities` 常只列 6 人，优先请求 `/subject/<id>/celebrities` 全量页。
- 豆瓣存在不同 `photo_id` 对应字节完全相同的重复图（如《第二个信号》金惠秀目录有 3 组同 SHA-256 重复图）；`_抓取清单.csv` 标注 `duplicate_of`，`sheets` 默认自动折叠重复图。

## 5. 多模态上下文膨胀与代理断连

**现象**：主对话累计读入多张高清联系表 + 多张十几 MB 原分辨率拼图 PNG 后，后续简单工具轮延迟飙升至 110–170 秒/轮，甚至触发缓存归零冷重算。

**处理**：
- 联系表默认 260px / JPEG 75 且按 **24 张/页** 自动分页；
- 按 **每子代理 ≤6–8 张联系表** 拆分给轻量视觉子代理（`flash`）并行筛选产出 `keep.json`，隔离主会话上下文；
- `prune` 内置 `verify` 与 RMSE 像素校验，并生成单张低体积 `_人物拼图/_总览预览.jpg`，禁止再把多张原分辨率 PNG 全量读入主对话。

## 6. 拼图、多演员清单与手工补图兼容

- **联系表无标签**：`-label %f` 必须放在输入图片之前；macOS 需选用支持中文的字体（如 `Hiragino-Sans-GB-W3`）防止中文标签变 `???`。
- **拼图无损与左上角偏移**：使用 `montage -background white -gravity NorthWest -tile 2x -geometry +12+12`，不传 `WxH` 或 `-thumbnail`；`verify` 自动按 `+12+12` 裁剪首图跑 `magick compare -metric RMSE` 断言 `0 (0)`。
- **多演员同框清单覆盖**：`kept_map` 为多值列表（`; ` 分隔），避免同一同框照在多个演员目录保留时互相覆盖 `保留位置`。
- **手工补图 / 正片抽帧**：`verify` 兼容 WebP/PNG/JPEG 魔数；补图或删图后用 `compose --actor <目录> --reconcile-manifest` 局部重拼并同步清单，或用 `extract-frames-batch` / `extract-frame --recompose` 从本地正片 `ffmpeg` 无损抽帧（未找到视频则静默跳过，退出码 `0`）。

## 7. 破坏性操作与如实汇报

- `prune` 强制先整目录备份并核对文件数；默认禁止对已有“保留”列的清单二次执行（增量合并需显式传 `--incremental`）；自动反推 `subject-id` 更新 `README.md`。
- 豆瓣标注 ≠ 视听核验；缺常规清晰正脸时必须显式告警，不凑数、不隐瞒水印/字幕。

---

## 8. 2026-12-11《洛基 第一季》实战复盘经验（v1.5.0 已固化）

1. **主演兼任制片人被角色抹空（`_非角色` 误归类）**：`fetch_cast()` 默认 `--cast-only` 仅解析「演员 Cast」区块，并对已有非空 `role` 实行不可被空角色覆写保护，同时以 `celebrity_id` 做主映射键。
2. **外国译名连字符与中间单字母被截断**：升级 `cn_name()` 保留 `-` 与中点连接的 1–3 字母英文缩写（如 `古古·姆巴塔-劳`、`理查德·E·格兰特`、`T·瑞安·莫尼`）。
3. **配音角色与嵌套括号未识别**：`parse_role_text()` 兼容 `(?:饰|配)`，采用括号深度平衡匹配外层并清理 `(uncredited)`。
4. **单表 219 张剧照超高不可读 & 900 张静默截断**：默认 `--max-per-sheet 24` 先去重再自动分页；遇到 `reported_total > len(photos)` 显式输出 `truncated: true` 与 `missing_count`。
5. **浏览器点击“查看大图”左键预览陷阱**：登录后左键仅新标签预览（且弹 `nenya.doubanio.com` 跨域权限窗），必须对「查看大图」执行 `Alt+Click` 触发原生 JPG 下载；未登录立即上报 `BLOCKED / AUTH_REQUIRED`。
6. **海报海选切忌放进浏览器子代理**：浏览器翻 7 页致上下文膨胀 125k tokens、耗时 `23m 27s`；改由免登录 `posters-scan`（5–10s）+ 视觉 1 轮锁 ID。

---

## 9. 2026-12-14《权力的游戏》第二季 & 第三季双季复盘：9 大实战模式（v1.6.0 已固化）

两季合计耗时 `119m 17s`（S2 `54m 09s` / 活跃 `37m 35s`，S3 `65m 08s` / 活跃 `59m 44s`），其中 >70% 活跃耗时来自以下 9 类可根治异常：

### 模式 1：条目 ID 幻觉与「假 403 / 真 404」陷阱
- **现象**：S3 未提供 URL 时，主控通过外部搜索误取了不存在的条目 `10463024`。未登录 Python 请求访问该 404 页面时，豆瓣直接 `302 → https://sec.douban.com/b?r=...` 返回 `HTTP 403`（`<title>豆瓣 - 登录跳转页</title>`），掩盖了底层 404 事实；叠加旧版 `3 × 2 = 6` 次机械重试与人工等待，净浪费 **`12m 08s`**（已登录浏览器仅 `14s` 即确认 404，`57s` 找回真 ID `10590706`）。
- **固化修复**：
  1. 新增 `search` 子命令（调用豆瓣官方 `subject_suggest` 接口并支持 `--year` 过滤），严禁盲信未经验证的外部搜索 ID；
  2. 细分退出码：`EXIT_NOT_FOUND = 3`（HTTP 404 / `"页面不存在"`，**0 重试**立即退出）与 `EXIT_GATE_BLOCKED = 4`（`sec.douban.com/b` 登录跳转页，**0 重试**立即退出）。

### 模式 2：列表级演员过滤（`appeared_personage_ids`）降维 vs N+1 详情页风暴
- **现象**：S2 首轮默认 `max_pages=30` 仅扫 `900/2508` 张漏掉 9 位角色；二轮跑 `--max-pages 0 --actors ...` 却在过滤前把全部 2,508 个详情页 URL 提交进线程池，在 `[226/2508]` 触发豆瓣 IP 级 403 封禁，不仅浪费 `6m 35s` 且直接连累 1 小时后的 S3 任务全线 403。
- **固化修复**：
  1. `fetch --by-personage` 直接请求 `photos?type=S&sortby=like&appeared_personage_ids=<cid>`，将 **2,508 次详情页轰炸压至 ~14 次列表页请求（降幅 >99%）**，并直接推导 `l/public` 大图地址；
  2. `DoubanClient` 增加 **连续 5 次 403 熔断器**（立即熔断并退出码 `4`），支持 `--start-page` 断点续扫。

### 模式 3：`sec.douban.com/b` vs `/c` 区分与合规浏览器 JSON + CDN 桥接
- **现象**：`sec.douban.com/c` 是可解的 SHA-512 PoW 挑战页（含 `name="cha"`），而 `sec.douban.com/b` 是硬登录跳转页（`<title>豆瓣 - 登录跳转页</title>`）；复用 2 条 PoW Cookie 访问 `/b` 仍 100% 403。
- **固化修复**：遇退出码 `4` **零重试**切换合规双层桥接——由已登录浏览器仅导出轻量列表 JSON，Python 通过 `fetch --from-browser-json` / `posters-scan --from-browser-json` 带 `Referer: https://movie.douban.com/` 多线程直连 `img*.doubanio.com` CDN 下载（S3 实测 111 张缩略图 + 5 张联系表仅 `22s`，25 张原图仅 `18s`）。

### 模式 4：欧美剧缺 `(饰 XXX)` 导致 `_非角色/` 坍塌与联系表漏生成
- **现象**：豆瓣欧美剧 `/celebrities` 常省略 `(饰 XXX)`，导致 S2 抓取的 40 位演员中有 **33 位主力主演**全落入 `_非角色/`；旧版 `sheets` 跳过 `_` 开头目录导致漏出全部 33 份联系表。
- **固化修复**：新增 `--role-map <path>`（自动解析 `人物关系表.md`、前季 `_演员角色对照.csv` 或 JSON）在 `fetch`/`inspect` 阶段自动补全角色名；`sheets` 新增 `--include-non-role` 兜底。

### 模式 5：CN 地区过滤误杀 99% 海外海报 & 假中文/伪繁中海报陷阱
- **现象**：旧版 `posters-scan` 硬编码 CN 地区过滤，导致 S2 扫完 323 张海报仅剩 3 张；同时两季中所有标为 `中国大陆` / `China` / `中国台湾` 的海报全为假货（S2 `p1692070606` 带 `YYeTs.com` 水印、`p2895604121` 为阿语/维语改图；S3 `p1884985592` 为粉丝涂鸦、`p1951359364` 为英文棋子海报硬贴宋体繁体字、`p2184472638` 为非本季同人画）。
- **固化修复**：`posters-scan` 新增 `--region-mode auto|cn|all|en`（`auto` 在 CN Tier-1 为 0 时自动扩展 `sortby=like` Top-72 官方原版海报）与 `--media-type R|W|RW` 原生壁纸支持；视觉筛选坚持「宁缺毋滥」。

### 模式 6：海报/壁纸下载双层策略（CDN `l/public` 优先 vs 浏览器 `Alt+Click`）
- **现象**：S2 浏览器 `Alt+Click` 下载 32 张原图耗 `193s`（**`6.03s/张`**）并占用串行浏览器；S3 Python 直连 CDN `l/public` 下载 25 张高分辨率真 JPEG（`1080×1600` 至 `2170×1080`）仅 **`18s`（`0.72s/张`，提速 `8.4×`）**。
- **固化修复**：新增 `posters-download` 默认并发直连 CDN `l/public`，执行 `FF D8 FF` 魔数与 `--min-long-edge 1000` 门禁；仅对 `needs_raw_fallback` 或显式 `--require-raw` 的条目才派浏览器 `Alt+Click` 补抓 `raw/public`。

### 模式 7：本地正片补帧「双偏移陷阱」与反打镜头失手
- **现象**：S2 首轮按单字幕时间戳 ±2s 抽帧，**31/32 帧未命中目标人物（命中率仅 `3.1%`）**；根因在于：(a) 对白时间戳常切至倾听者反打镜头（S3 对齐后仍有 `35.2%` 帧为其他角色/片尾）；(b) 平台重编码视频存在巨大时间差——S2 为 `-80s ~ -150s` 片头/前情偏移，S3 为 `25fps` 删减版 vs `23.976fps` 未删减 `.ass`，累计漂移高达 **`-415.9s`（近 7 分钟）**。
- **固化修复**：新增 `extract-frames-batch`（`video_frames.py`），自动按集号配对视频与 `.ass`/`.srt`，优先解析 `.ass` `[Character]` 标记，支持 `--fps-scale auto`（`23.976/25.0`）与 `--audio-align`（300–3400Hz 语音能量包络互相关，过滤低置信度窗口），以 `--sweep-step 4` 密集扫帧 + `--avoid-subs` 规避硬字幕并自动生成 `_联系表_补帧/`，一轮命中收口率从 `3.1%` 提升至 `>90%`。

### 模式 8：跨季复用 `verify` 瓦片顺序误报与手动删图清单失步
- **现象**：S2 复用 S1 后 `verify` 有 `11/15` 误报 RMSE 失败，S3 复用 S2 后又有 `14/42` 误报失败；根因是旧版 `prune` 按 `keep.json` 顺序拼图但未重命名文件，跨季后 `verify` 回退按字典序比对左上角首图导致必错。另手动 `rm` 替换暗图导致 `_抓取清单.csv` 校验失败。
- **固化修复**：`prune` / `reuse-season` 默认加 `01_`..`04_` 前缀使字典序恒等于拼图序；`verify` 同步升级为优先按 `keep.json` 顺序校验左上角瓦片（零改动兼容 S1/S2 历史拼图，59/59 全绿）；增删图片统一走 `compose --reconcile-manifest` 自动对账清单。

### 模式 9：零 `PIL` 依赖铁律与 `/swarm` 串行阻塞 / `monitor` 盲区
- **现象**：macOS Homebrew Python（如 3.14）未装 `Pillow`，两季中 `stills-fetcher` 与 `frame-extractor` 均因 `ModuleNotFoundError: PIL` 返工；S3 主控等待串行浏览器扫 480 张剧照导致已筛完的 25 张海报空等 `4m 47s`，且 `monitor` 对非 Swarm 的 `browser` 子代理不可见，触发 2 次误报。
- **固化修复**：插件全链路改用纯标准库 `struct.unpack` 解析 PNG/JPEG/WebP 尺寸 + ImageMagick `montage`（彻底零 `PIL` 依赖）；`SKILL.md` v4 强制解耦 CDN 下载与浏览器任务，并在发起长后台任务时向看板发轻量心跳注释。
