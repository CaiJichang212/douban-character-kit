# 错误处理手册（v3 · 含 2026-12-06、2026-12-10 与 2026-12-11 实战复盘）

本手册汇总《疾风劲草》《第二个信号》《洛基 第一季》三次实战中真实踩过的坑与可复用修复模式。

## 1. 沙箱无网触发无效退避与后台竞态

**现象**：无网沙箱内执行 `fetch` 时，`movie.douban.com` 报 `NameResolutionError`，旧版脚本仍无差别重试 6 次并 `sleep` 24 秒，导致超 10 秒转后台，随后 `kill` 报 `task is not running (status: DONE)`。

**处理（v2+ 已固化）**：
- `DoubanClient` 对 `socket.gaierror` / `NameResolutionError` / `ConnectionRefusedError` 等确定性环境阻断**零重试、立即退出码 `2`**；
- Agent 见到退出码 `2` 直接以 `BypassSandbox: true` 重跑单条抓取命令，不串联无关本地步骤。

## 2. 豆瓣反爬：工作量证明挑战与限流

**现象**：直接请求返回“载入中 ...”，HTML 内含 `form#sec`、`tok/cha/sol/red` 和 `difficulty = 4`。

**处理**：
- 求解 `sha512(cha + nonce)` 前 `difficulty` 位为 `0` 后，**POST 到 `https://sec.douban.com/c`**（不要 POST 到 `movie.douban.com/c`，否则 404）；
- 自动将通过挑战后的 Cookie 缓存到 `.douban_session.json`（有效期 6 小时），v3 支持跨命令通过 `--cookie-cache` 共享给 `posters-scan`，避免重复解 PoW；
- 详情页并发使用全局令牌桶节流，遇 403/429/挑战页自动动态退避加长间隔；静态图片域名 `img*.doubanio.com` 使用独立线程池并发下载。

## 3. 条目 404 与“按人物查看” 403

- **条目 404**：新条目或低讨论量条目可能游客不可见；勿换 ID 猜测，改用已登录浏览器导出或向用户确认。
- **按人物筛选 API 403**：`/j/movie/j_still_album_appeared_celebrities` 要求登录；默认用详情页 `APPEARED_CELEBRITIES` 配合 `--actors` / `--only-labeled` 过滤，若已有登录 Cookie 也可通过 `--cookie-file` 传入。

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
- **手工补图 / 正片抽帧**：`verify` 兼容 WebP/PNG/JPEG 魔数；补图后用 `compose --actor <目录>` 局部重拼，或用 `extract-frame --recompose` 从本地正片 `ffmpeg` 无损抽帧（未找到视频则静默跳过，退出码 `0`）。

## 7. 破坏性操作与如实汇报

- `prune` 强制先整目录备份并核对文件数；清单已有“保留”列时拒绝二次执行；自动反推 `subject-id` 更新 `README.md`。
- 豆瓣标注 ≠ 视听核验；缺常规清晰正脸时必须显式告警，不凑数、不隐瞒水印/字幕。

---

## 8. 2026-12-11《洛基 第一季》实战复盘新增经验（v1.5.0 已固化）

1. **主演兼任制片人被角色抹空（`_非角色` 误归类）**：
   - **现象**：汤姆·希德勒斯顿在“演员 Cast”标注 `(饰 Loki)`，在后续“执行制片人”区块又出现一次（无角色），旧版 `cast[name] = role` 无条件覆写导致 `Loki` 被抹成 `None`，221 张男主剧照全进 `_非角色/汤姆·希德勒斯顿` 且未生成联系表。
   - **固化修复**：`fetch_cast()` 默认 `--cast-only` 仅解析「演员 Cast」区块，并对已有非空 `role` 实行不可被空角色覆写保护，同时以 `celebrity_id` 做主映射键。
2. **外国译名连字符与中间单字母被截断**：
   - **现象**：`古古·姆巴塔-劳` 被截成 `古古·姆巴塔`，`理查德·E·格兰特` 被截成 `理查德·`，`大卫·A·麦克唐纳` 被截成 `大卫·`；同姓演员极易撞名串图。
   - **固化修复**：升级 `cn_name()` 保留 `-` 与中点连接的 1–3 字母英文缩写，并剥离尾部残留中点。
3. **配音角色与嵌套括号未识别**：
   - **现象**：`配音 Voice (配 Miss Minute)` 未命中 `饰` 被漏掉；`饰 Robot Scanner   (uncredited)` 遇到内层右括号被提前截断。
   - **固化修复**：`parse_role_text()` 兼容 `(?:饰|配)`，采用括号深度平衡匹配外层并清理 `(uncredited)` 与多余空白。
4. **单表 219 张剧照超高不可读 & 900 张静默截断**：
   - **固化修复**：`sheets` / `fetch --with-sheets` 默认 `--max-per-sheet 24` 先去重再自动分页（`_p1.jpg`、`_p2.jpg`）；`fetch` 遇到 `reported_total > len(photos)` 时在日志与 JSON 显式输出 `truncated: true` 与 `missing_count`。
5. **剧照详情页单线程串行耗时 9m 14s**：
   - **固化修复**：`fetch` 新增 `--detail-workers 4`（受控并发 + 全局令牌桶限流 + 动态退避）与可选 `--per-actor-cap`，将 900 页扫描压至 2–3 分钟级。
6. **浏览器点击“查看大图”三重阻断与左键预览陷阱**：
   - **现象**：未登录点“查看大图”弹 `accounts.douban.com`；登录后**左键点击**仅在新标签页打开预览（且额外触发 `nenya.doubanio.com` 跨域权限弹窗），**不会触发文件下载**；必须改用 `Alt+Click` 才触发浏览器原生 JPG 下载。
   - **固化修复**：在 `SKILL.md` 固化流程——先检测“查看大图” `href` 是否含 `doubanio.com`（确认已登录），然后直接 `Alt+Click` 触发下载；未登录立即上报 `BLOCKED / AUTH_REQUIRED`。
7. **海报“海选”切忌放进浏览器子代理**：
   - **现象**：浏览器子代理翻 7 页 + 排查 6 个详情页 + 滚屏截 4 张图，每步带 `1280×800` 截屏与 HUD DOM，导致上下文膨胀至 125k tokens、单轮推理飙到 60 秒并触发 checkpoint 压缩，单轨耗时 **23m 27s**（其中 9m 13s 零新增下载）。
   - **固化修复**：新增免登录高速 `posters-scan`（5–10s 扫完全部海报页 + 自动打 `汉化`/`饭制`/`蓝光` 风险标 + 联系表）与 `posters-archive`（校验真 JPEG 魔数、方向与大图尺寸），浏览器子代理只负责对视觉锁定的 2–4 个精确 ID 点击 `Alt+Click` 下载。
8. **豆瓣海报地区标签四类“伪中文”陷阱**：
   - 标 `中国大陆` 的海报混杂了阿语误标、民间汉化水印图、饭制同人图、BluFans 英文蓝光盒装照片；严禁盲信标签，必须由 `posters-scan` 提取文案风险标 + 视觉联系表 1 轮核验后再下载。
