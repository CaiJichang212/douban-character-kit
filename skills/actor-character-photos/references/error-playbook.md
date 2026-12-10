# 错误处理手册（v2 · 含 2026-12-06 与 2026-12-10 实战复盘）

本手册汇总《疾风劲草》与《第二个信号》两次实战中真实踩过的坑与可复用修复模式。

## 1. 沙箱无网触发无效退避与后台竞态

**现象**：无网沙箱内执行 `fetch` 时，`movie.douban.com` 报 `NameResolutionError`，旧版脚本仍无差别重试 6 次并 `sleep` 24 秒，导致超 10 秒转后台，随后 `kill` 报 `task is not running (status: DONE)`。

**处理（v2 已固化）**：
- `DoubanClient` 对 `socket.gaierror` / `NameResolutionError` / `ConnectionRefusedError` 等确定性环境阻断**零重试、立即退出码 `2`**；
- Agent 见到退出码 `2` 直接以 `BypassSandbox: true` 重跑单条抓取命令，不串联无关本地步骤。

## 2. 豆瓣反爬：工作量证明挑战与限流

**现象**：直接请求返回“载入中 ...”，HTML 内含 `form#sec`、`tok/cha/sol/red` 和 `difficulty = 4`。

**处理**：
- 求解 `sha512(cha + nonce)` 前 `difficulty` 位为 `0` 后，**POST 到 `https://sec.douban.com/c`**（不要 POST 到 `movie.douban.com/c`，否则 404）；
- v2 自动将通过挑战后的 Cookie 缓存到 `<out>/.douban_session.json`（有效期 6 小时），避免 `inspect` / 续传重复求解；
- 详情页默认间隔 `0.25s + jitter`，遇 403/429/挑战页自动动态退避加长间隔；静态图片域名 `img*.doubanio.com` 使用独立线程池并发下载。

## 3. 条目 404 与“按人物查看” 403

- **条目 404**：新条目或低讨论量条目可能游客不可见；勿换 ID 猜测，改用已登录浏览器导出或向用户确认。
- **按人物筛选 API 403**：`/j/movie/j_still_album_appeared_celebrities` 要求登录；改用详情页 `APPEARED_CELEBRITIES` 并配合 `--actors` / `--only-labeled` 在下载大图前精准过滤，跳过未标注及非目标演员大图。

## 4. 演职员信息与重复上传图

- 主条目页 `#celebrities` 常只列 6 人，优先请求 `/subject/<id>/celebrities` 全量页，中文姓名前缀归一化，角色取 `(饰 X)`。
- 豆瓣存在不同 `photo_id` 对应字节完全相同的重复图（如《第二个信号》金惠秀目录有 3 组同 SHA-256 重复图）；v2 在 `_抓取清单.csv` 标注 `duplicate_of`，`sheets` 默认自动折叠重复图。

## 5. 多模态上下文膨胀与代理断连

**现象**：长后台抓取后本地代理（如 `127.0.0.1:7890`）空闲连接偶发 `connection reset by peer`；同时主对话累计读入 4 张高清联系表 + 4 张十几 MB 原分辨率拼图 PNG 后，后续简单工具轮延迟飙升至 110–170 秒/轮，甚至触发缓存归零冷重算。

**处理（v2 已固化）**：
- `fetch --with-sheets` 一步合并抓取与联系表，且联系表默认 260px / JPEG 75 减体积；
- 推荐由独立视觉子代理审看联系表产出 `keep.json`，隔离主会话上下文；
- `prune` 内置 `verify` 与 RMSE 像素校验，并生成单张低体积 `_人物拼图/_总览预览.jpg`，禁止再把多张原分辨率 PNG 全量读入主对话。

## 6. 拼图、多演员清单与手工补图兼容

- **联系表无标签**：`-label %f` 必须放在输入图片之前。
- **拼图无损与左上角偏移**：使用 `montage -background white -gravity NorthWest -tile 2x -geometry +12+12`，不传 `WxH` 或 `-thumbnail`；`verify` 自动按 `+12+12` 裁剪首图跑 `magick compare -metric RMSE` 断言 `0 (0)`。
- **多演员同框清单覆盖**：v2 将 `kept_map` 改为多值列表（`; ` 分隔），避免同一同框照在多个演员目录保留时互相覆盖 `保留位置`。
- **手工补图 / 正片抽帧**：v2 `verify` 兼容 WebP/PNG/JPEG 魔数；补图后用 `compose --actor <目录>` 局部重拼，或用 `extract-frame --recompose` 从本地正片 `ffmpeg` 无损抽帧（未找到视频则静默跳过，退出码 `0`）。

## 7. 破坏性操作与如实汇报

- `prune` 强制先整目录备份并核对文件数；清单已有“保留”列时拒绝二次执行；自动反推 `subject-id` 更新 `README.md`。
- 豆瓣标注 ≠ 视听核验；缺常规清晰正脸时必须显式告警，不凑数、不隐瞒水印/字幕。
