---
name: actor-character-photos
description: 从豆瓣剧照页按“演员-角色”分类高速下载剧照，自动分页生成去重联系表、视觉筛选每人最多 4 张高辨识度代表图并合成原分辨率无损 PNG 大图；同时支持扫描并下载中文版横版/竖版官方海报（点击“查看大图”下载原图 JPG 并校验归档）。触发词：演员-人物照片、演员剧照下载、豆瓣剧照分类、台词人物对应、人物照片拼接、正片补帧、中文海报下载、横版海报、竖版海报、查看大图、character stills、douban actor photos、douban posters。
---

# 演员-人物照片与中文海报处理技能（v3 高性能版）

从豆瓣条目建立**「演员—角色」剧照库**与**中文官方横版/竖版海报库**，服务影视解说与台词-人物对应。  
核心原则：**分类依据可追溯、身份不猜、筛选重常规锚点、拼图不缩放、海报重官方真实性、海选与下载解耦、零多余轮次**。

> **脚本绝对路径**：`~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor_photos.py`  
> 以下简写为 `TOOL`。**不要花轮次去读脚本源码探参**，全部子命令与参数已内联在下文。

---

## 1. 适用范围

- **剧照库**：已有豆瓣 `subject-id`（纯数字），需按 `<演员名字>-<人物名字>` 建立剧中形象剧照库，每人保留 ≤4 张代表图并合成原分辨率无损 PNG 拼图（缺常规正脸时可选 `extract-frame` 从本地正片 `ffmpeg` 补帧）。
- **中文海报**：需要下载豆瓣条目下的**横版 / 竖版中文官方海报**，并通过详情页点击 **「查看大图」** 获取原始 `.jpg` 文件归档到 `<海报目录>`（如 `0背景资料/海报`）。

---

## 2. v3 双轨并行工作流（剧照轨 + 海报轨）

若用户同时要求抓取剧照与下载海报，**第一轮立即并行启动** `fetch` 与 `posters-scan`（二者可共享同一份 `.douban_session.json`，或 `fetch` 结束后 `posters-scan` 通过 `--cookie-cache` 复用，无需重复解 PoW）。

### 轨道 A：演员—角色剧照（4 步完成）

#### 步骤 A1：确认条目与范围
1. 确认豆瓣 `subject-id`、输出目录 `<OUT>`、是否指定目标演员（未指定则全量抓取，默认 `--cast-only` 仅解析「演员 Cast」区块）。
2. 若用户已提供剧照页 URL 或截图，直接进入步骤 A2；仅不确定新条目是否游客可见时才先跑 1 次 `inspect --subject-id <id> --json`。
3. **macOS 中文路径查看提示**：沙箱默认 `C` locale 下 `ls` 会把中文显示为 `????`，查看工作区中文目录时始终加 `LC_ALL=en_US.UTF-8`。

#### 步骤 A2：并发抓取 + 自动分页去重联系表
```bash
python3 TOOL fetch \
  --subject-id <id> \
  --out "<OUT>" \
  --cast-only \
  --only-labeled \
  --detail-workers 4 \
  --with-sheets \
  --max-per-sheet 24 \
  --json
```
- **v3 关键增强**：
  - `--cast-only`（默认开启）：仅从演职员页「演员 Cast」区块解析角色，且禁止空角色覆盖已有角色，彻底杜绝“主演兼任制片人被误归入 `_非角色`”。
  - `--detail-workers 4`：详情页受控并发 + 全局令牌桶节流（遇 403/429 自动降速退避），900 张大剧耗时从 ~9 分钟压至 ~2–3 分钟。
  - `--max-per-sheet 24`：先按 SHA-256 去重再按 24 张/页自动分页（`<演员>.jpg` 或 `<演员>_p1.jpg`、`_p2.jpg`），防止热门主角 100+ 张缩略图挤成超长糊图。
  - **可选控量**：超大剧集可加 `--per-actor-cap 30`（每角色抓满 30 张即止）或 `--max-pages 0`（不限页全量扫描）。
  - **Fail-Fast 退出码 `2`**：沙箱断网在 1 秒内以退出码 `2` 失败，直接以 `BypassSandbox: true` 重跑单条命令即可。

#### 步骤 A3：分组并行视觉筛选（严禁主会话读大图）
1. 将 `<OUT>/_联系表/*.jpg` 按 **每批 ≤6–8 张联系表** 拆分给多个轻量视觉子代理（`research` / `flash`）并行审看，**避免单子代理超载或把大图留在主上下文**。
2. 对超 2 页的热门主角（如 `_p1`~`_p9`），优先审看前 2 页（按豆瓣热度排序最靠前）；配角单页表可合并到一个子代理。
3. 严格按 [筛选细则](references/selection-rubric.md) 写出 `<OUT>/keep.json`（常规清晰正脸放首位、拒绝路透/发布会/拼接图、缺锚点标记 `⚠️ 缺常规清晰锚点`）。

#### 步骤 A4：一键备份、清理、拼图与像素级校验
```bash
python3 TOOL prune \
  --dir "<OUT>" \
  --keep "<OUT>/keep.json" \
  --subject-id <id> \
  --json
```
- `prune` 已内置备份文件数核对、无损拼图（`-gravity NorthWest -tile 2x -geometry +12+12`）、清单更新、`README.md` 写入、SHA-256 与 `RMSE = 0 (0)` 校验，以及 `_总览预览.jpg` 生成。**严禁再重复跑 `verify` 或把多张原分辨率 PNG 读入主上下文**。

---

### 轨道 B：中文版横版 / 竖版海报下载（海选与下载严格解耦）

> **铁律**：绝不在浏览器子代理里翻多页海选海报或逐张点详情页肉眼排查（极易导致上下文膨胀至 120k+ tokens 并耗时 10 分钟以上）。必须先用 Python 5–8 秒扫完全页、视觉子代理 1 轮锁定精确 `photo_id`，再派浏览器直达目标 ID 执行 `Alt+Click` 下载！

#### 步骤 B1：免登录高速扫描海报页与生成候选联系表
```bash
python3 TOOL posters-scan \
  --subject-id <id> \
  --out "<POSTERS_OUT>" \
  --cookie-cache "<OUT>/.douban_session.json" \
  --json
```
- 5–10 秒内扫完全部海报页（`type=R`），自动按宽高比分出 `horizontal` / `vertical` / `square`，对中文地区候选并发拉取详情页提取真实 `大图尺寸` 并自动打上 `[!汉化/饭制/蓝光]` 风险标，输出：
  - `<POSTERS_OUT>/_海报候选/横版候选.jpg`
  - `<POSTERS_OUT>/_海报候选/竖版候选.jpg`
  - `<POSTERS_OUT>/_海报候选/posters_candidates.json`

#### 步骤 B2：轻量视觉子代理 1 轮锁定精确 `photo_id`
- 派 1 个视觉子代理只读 `_海报候选/横版候选*.jpg` 与 `竖版候选*.jpg`，按 [筛选细则 §5](references/selection-rubric.md) 核验画面**真实中文片名与官方质感**（剔除阿语/英语误标、民间汉化水印、饭制同人、蓝光盒装实拍），返回横版/竖版精确 `photo_id`（通常各 1–2 个，宁缺毋滥）。

#### 步骤 B3：浏览器子代理直达锁定 ID，点击「查看大图」下载 JPG
派发 `browser` 子代理（`Model: "flash"`）时，提示词必须严格遵守以下协议：
1. **禁止翻页海选**：仅访问 Step B2 锁定的精确列表 `https://movie.douban.com/photos/photo/<pid>/`。
2. **先检登录态**：打开第 1 个锁定页后，检查页面是否存在“查看大图”链接且其 `href` 指向 `doubanio.com` 原图签名地址；若未登录或点击弹出 `accounts.douban.com` 登录框，**立即停止并上报 `BLOCKED / AUTH_REQUIRED` 请用户在右侧浏览器登录**（严禁尝试绕过登录或验证码）。
3. **直用 `Alt+Click` 触发下载**：登录后豆瓣「查看大图」左键默认新标签预览、**不会自动下载文件**。直接对该链接执行 `Alt+Click`（`locator.click({ modifiers: ['Alt'] })`）配合 `page.waitForEvent('download')` 触发浏览器原生 JPG 文件下载。
4. 回报每个 `photo_id` 在 `downloads_completed` 中的精确 `savePath`、`mimeType` 与 `totalBytes`。

#### 步骤 B4：本地魔数/方向/分辨率强校验与归档
```bash
python3 TOOL posters-archive \
  --scan-json "<POSTERS_OUT>/_海报候选/posters_candidates.json" \
  --downloads "/path/to/p2729586089.jpg,/path/to/p2696115160.jpg" \
  --out "<POSTERS_OUT>" \
  --clean-temp \
  --json
```
- 自动校验：**必须为真 `JPEG` 魔数**（拦截 `.webp`/HTML 登录页）、实测尺寸 `>= 400px` 且横/竖方向无误、与详情页 `大图尺寸` 一致，按 `<片名>_<横版|竖版>中文海报_p<id>.jpg` 归档并写出 `_海报清单.csv`。

---

## 3. 进阶子命令速查（补帧与局部重拼）

### 本地正片 `ffmpeg` 补帧（无视频自动跳过）
```bash
python3 TOOL extract-frame \
  --dir "<OUT>" \
  --actor "赵震雄-李材韩" \
  --time "00:08:54" \
  --video-dir "<项目视频目录>" \
  --name "正片补帧_08m54s.png" \
  --recompose \
  --json
```
- 未找到视频时返回 `status: "skipped"` 并以退出码 `0` 正常结束；目录已有 4 张图时需传 `--replace <旧文件名>`。

### 人工补图/调序后局部重拼
```bash
python3 TOOL compose --dir "<OUT>" --actor "赵震雄-李材韩" --json
```

---

## 4. 全量 CLI 参数速查

| 子命令 | 常用参数 |
|---|---|
| `inspect` | `--subject-id <id>` `--subtype a\|o\|c\|w` `--cast-only` / `--include-crew` `--cookie-cache <p>` `--json` |
| `fetch` | `--subject-id <id>` `--out <dir>` `--actors "A,B"` `--only-labeled` `--cast-only` / `--include-crew` `--detail-workers 4` `--img-workers 6` `--per-actor-cap N` `--max-pages 30\|0` `--limit N` `--with-sheets` `--max-per-sheet 24` `--max-sheets-per-actor N` `--cookie-cache <p>` `--cookie-file <p>` `--no-resume` `--force` `--json` |
| `sheets` | `--dir <dir>` `--thumb 260` `--tile 4` `--quality 75` `--max-per-sheet 24` `--max-sheets-per-actor N` `--include-unlabeled` `--include-duplicates` `--json` |
| `prune` | `--dir <dir>` `--keep <json>` `--subject-id <id>` `--tile 2` `--gap 12` `--clean-temp` `--no-overview` `--dry-run` `--json` |
| `compose` | `--dir <dir>` `--actor <dir_name>`（可多次） `--tile 2` `--gap 12` `--json` |
| `extract-frame` | `--dir <dir>` `--actor <dir_name>` `--time <ts>` `--video <file>` `--video-dir <dir>` `--name <png>` `--replace <old>` `--recompose` `--json` |
| `verify` | `--dir <dir>` `--gap 12` `--skip-rmse` `--json` |
| `posters-scan` | `--subject-id <id>` `--out <dir>` `--max-pages 15\|0` `--detail-workers 4` `--img-workers 6` `--cookie-cache <p>` `--cookie-file <p>` `--thumb 280` `--tile 4` `--max-per-sheet 24` `--json` |
| `posters-archive` | `--out <dir>` `--downloads <p1,p2>`（可多次） `--scan-json <json>` `--title <片名>` `--orient <pid=horizontal\|vertical>` `--strict-dims` `--clean-temp` `--json` |

---

## 5. 错误处理速查（完整复盘见 [error-playbook.md](references/error-playbook.md)）

| 现象 | 处理 |
|---|---|
| 退出码 `2`（`网络不可达/DNS解析失败`） | 沙箱断网触发 Fail-Fast，直接以 `BypassSandbox: true` 重跑单条命令 |
| 返回“载入中...”挑战页 | 自动解 SHA-512 PoW 并 POST 至 `sec.douban.com/c`，Cookie 自动缓存跨命令复用 |
| 主演兼任制片人被归入 `_非角色` | v3 默认 `--cast-only` + 非空角色保护已根治；老数据勿混用 `--include-crew` |
| 译名含 `-` 或中间字母被截断 | v3 `cn_name()` 已支持 `古古·姆巴塔-劳`、`理查德·E·格兰特`、`T·瑞安·莫尼` |
| 热门主角联系表过长糊成一团 | v3 `sheets`/`fetch --with-sheets` 默认 24 张/页自动分页（`_p1.jpg`/`_p2.jpg`） |
| 浏览器点“查看大图”只预览不下载 | 登录后对“查看大图”使用 `Alt+Click` 触发原生 JPG 下载，先检 `href` 再点 |
| 标 `中国大陆` 海报实为阿语/汉化/饭制 | 先跑 `posters-scan` 打风险标，再由视觉子代理核验中文片名与官方质感 |
| macOS 终端中文目录显示 `????` | 命令前加 `LC_ALL=en_US.UTF-8` |

---

## 6. 交付要求

向用户返回：
1. **剧照库**：输出目录、备份目录、各演员保留数与拼图尺寸、RMSE 像素无损校验结果（由脚本实测给出）、缺常规锚点告警（如有）、删除统计及未视听核验边界说明；
2. **海报库**（如执行）：输出目录、横/竖版归档文件路径、实测格式（`JPEG`）与分辨率尺寸、全页排查与排除说明（若缺官方中文横版/竖版须如实告知，严禁凑数）。
