---
name: actor-character-photos
description: 多季全场景豆瓣「演员—角色」剧照、官方海报（中文/海外自动适配）与壁纸、以及本地正片批量字幕对齐扫帧工具链：支持条目检索核验、跨季资产复用、按演员列表过滤抓取、风控浏览器 JSON 桥接、CDN 原图高速直连下载、去重分页联系表、无损 PNG 拼图与 RMSE=0 校验。触发词：演员-人物照片、演员剧照下载、豆瓣剧照分类、跨季复用、台词人物对应、人物照片拼接、正片补帧、批量扫帧、中文海报下载、海外海报、豆瓣壁纸、横版海报、竖版海报、查看大图、character stills、douban actor photos、douban posters。
---

# 演员-人物照片与海报/壁纸处理技能（v4 多季全场景高性能版）

从豆瓣条目与本地正片高效构建**「演员—角色」剧照库**与**官方海报/壁纸库**，服务影视解说、拉片与台词-人物对应。  
核心原则：**条目先核验、多季先复用、按人降维抓、风控零重试切换、CDN 优先直下、拼图不缩放、零 PIL 依赖、零多余轮次**。

> **脚本绝对路径**：`~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor_photos.py`  
> 以下简写为 `TOOL`。**不要花轮次去读脚本源码探参**，全部 13 个子命令、参数与退出码已内联在下文。

---

## 1. 退出码速查（严格遵守 Fail-Fast）

| 退出码 | 含义 | 必须动作 |
|---:|---|---|
| `0` | 成功（或 `extract-frame` 无本地视频静默跳过） | 继续下一步 |
| `1` | 参数/业务/校验错误 | 检查 JSON `error` 字段修复参数 |
| `2` | 沙箱断网 / DNS 不可达（`<1s` Fail-Fast） | **立即**以 `BypassSandbox: true` 重跑单条网络命令 |
| `3` | HTTP 404 条目不存在（0 重试 Fail-Fast） | **0 重试**，立即跑 `search` 核实真实 `subject-id` |
| `4` | `sec.douban.com/b` 登录/IP 风控或连续 5 次 403 熔断 | **0 重试**，立即切「浏览器导出 JSON → `--from-browser-json`」或 Track C 本地补帧 |

---

## 2. v4 多季全场景并行工作流

### Phase 0：前置核验与跨季复用（必做起点）

#### 0.1 核验真实 `subject-id`（严禁猜测或盲信外部搜索 ID）
若用户未提供明确豆瓣 URL，**先跑 `search` 核验剧名、年份与季数**：
```bash
python3 TOOL search --query "权力的游戏 第三季" --year 2013 --limit 8 --json
```

#### 0.2 跨季资产复用与缺口计算（多季续作必跑）
优先从最近一季向更早季依次传入 `--from-season`（前者覆盖后者），一键复用已有角色目录与通用设定/地图/家族徽章壁纸，默认写入 `01_`..`04_` 顺序前缀，并输出精确缺口清单（`reused_full` / `reused_shortfall` / `missing_targets`）：
```bash
python3 TOOL reuse-season \
  --from-season "<S2剧照目录>" \
  --from-season "<S1剧照目录>" \
  --to-dir "<OUT>" \
  --character-doc "<人物关系表.md>" \
  --copy-universal-wallpapers \
  --posters-from "<前季海报壁纸目录>" \
  --posters-to "<POSTERS_OUT>" \
  --json
```
- **macOS 中文路径**：沙箱默认 `C` locale 下 `ls` 会把中文显示为 `????`，查看中文目录始终加 `LC_ALL=en_US.UTF-8`。

---

### Track A：演员—角色剧照（精准降维 + 抗风控桥接）

#### A1：按演员精准过滤抓取（拒绝 N+1 详情页风暴）
针对 Phase 0 产出的 `missing_targets` / `reused_shortfall`（或指定演员），**必须使用 `--by-personage`**（走 `appeared_personage_ids=<cid>` 列表过滤，将 2,500+ 详情页轰炸压至 ~14 次列表请求，直接推导 `l/public` CDN 大图）；欧美剧务必传 `--role-map` 防止缺 `(饰 XXX)` 坍塌进 `_非角色/`：
```bash
python3 TOOL fetch \
  --subject-id <id> \
  --out "<OUT>" \
  --by-personage \
  --actors "演员A,演员B" \
  --role-map "<人物关系表.md>" \
  --cast-only \
  --only-labeled \
  --with-sheets \
  --max-per-sheet 24 \
  --json
```
- 全量抓取（单季新剧）可省去 `--by-personage --actors`，使用 `--detail-workers 4 --per-actor-cap 30`；分页断点续扫用 `--start-page <N>`。
- 若旧数据仍含 `_非角色/`，用 `sheets --dir "<OUT>" --include-non-role --json` 补出联系表。

#### A2：遇退出码 `4`（`sec.douban.com/b`）零重试切换浏览器 JSON 桥接
1. 已登录浏览器仅读取列表页并导出轻量 JSON（`{cast, stills}`），**不要在浏览器里逐张下载原图**；
2. 交由 Python 并发直连豆瓣图片 CDN（`img*.doubanio.com` 带 `Referer`，无需 Cookie）高速拉取并生成分页联系表：
```bash
python3 TOOL fetch \
  --from-browser-json "<browser_stills.json>" \
  --out "<OUT>" \
  --role-map "<人物关系表.md>" \
  --with-sheets \
  --max-per-sheet 24 \
  --json
```

#### A3：并行视觉筛选 + 无损拼图与清单对账
1. 将 `<OUT>/_联系表/*.jpg` 按 **每子代理 ≤6–8 张联系表** 派发轻量视觉子代理（`flash`），按 [selection-rubric.md](references/selection-rubric.md) 写出 `<OUT>/keep.json`（常规清晰正脸放首位，缺常规正脸标记 `⚠️ 缺常规清晰锚点` 交 Track C）。
2. 一键备份、清理、规范化 `01_`..`04_` 前缀、无损 2×2 PNG 拼图与 `RMSE = 0` 校验：
```bash
python3 TOOL prune \
  --dir "<OUT>" \
  --keep "<OUT>/keep.json" \
  --subject-id <id> \
  --json
```
- 增量合并已有目录时加 `--incremental`；**严禁手动 `rm` 已归档图片**，增删换图后一律执行局部重拼并自动同步 `keep.json` 与 `_抓取清单.csv`：
```bash
python3 TOOL compose --dir "<OUT>" --actor "<演员-角色>" --reconcile-manifest --json
python3 TOOL verify --dir "<OUT>" --json
```
- `verify` 已原生兼容 `keep.json` 顺序，零误报校验历史无前缀跨季复用拼图。

---

### Track B：海报与壁纸统一管线（CDN 直连快路径）

> **铁律**：绝不在浏览器里翻页海选海报，也绝不默认用浏览器 `Alt+Click` 下载全部原图。默认走 `posters-scan`（5–10s）→ 1 轮视觉锁 ID → `posters-download`（CDN `l/public`，`0.72s/张`，较 `Alt+Click` 快 **8.4×**）。

#### B1：统一扫描海报（`R`）与壁纸（`W`）
```bash
python3 TOOL posters-scan \
  --subject-id <id> \
  --out "<POSTERS_OUT>" \
  --media-type RW \
  --region-mode auto \
  --top 72 \
  --exclude-ids "<前季海报壁纸清单.csv>" \
  --cookie-cache "<OUT>/.douban_session.json" \
  --json
```
- `--region-mode auto`：若中文地区 Tier-1 候选为 0（如海外美剧），自动无缝扩展为 `sortby=like` Top-72 官方原版海报，不再误杀 99% 官方海报；
- 若返回退出码 `4`，已登录浏览器导出列表 JSON 后改跑 `posters-scan --from-browser-json "<raw.json>" --out "<POSTERS_OUT>" --media-type RW --json`。

#### B2：1 轮视觉排雷锁定清单
派 1 个轻量视觉子代理只读 `_海报候选/*.jpg` 与 `_壁纸候选/*.jpg`，按 [selection-rubric.md §5–§6](references/selection-rubric.md) 剔除四类“伪中文”陷阱（外语误标、民间汉化/YYeTs、同人涂鸦、硬贴宋体/蓝光盒），输出 `<selection.json>`（含 `pid`, `kind`, `orient`, `filename`）。

#### B3：CDN `l/public` 多线程直连下载（默认快路径）
```bash
python3 TOOL posters-download \
  --selection "<POSTERS_OUT>/selection.json" \
  --out "<POSTERS_OUT>" \
  --min-long-edge 1000 \
  --json
```
- 自动校验真 `JPEG` 魔数（`FF D8 FF`）与长边像素 `>= 1000px`，直接归档并写入/追加 UTF-8 BOM `_海报壁纸清单.csv`。

#### B4：浏览器 `Alt+Click` 兜底（仅按需触发）
**仅当** `posters-download` 返回非空 `needs_raw_fallback`（单张长边 `< 1000px` 或 CDN 403）或用户显式要求 `--require-raw` 时，才派 `browser` 子代理直达 `https://movie.douban.com/photos/photo/<pid>/`：
1. 先检查「查看大图」`href` 是否指向 `doubanio.com`（未登录立即上报 `BLOCKED / AUTH_REQUIRED`，严禁尝试绕过登录/验证码）；
2. 对「查看大图」执行 `Alt+Click`（`locator.click({ modifiers: ['Alt'] })`）触发原生 JPG 下载；
3. 用 `posters-archive --scan-json ... --downloads ... --out "<POSTERS_OUT>" --category "<分类>" --clean-temp --json` 校验归档。

---

### Track C：本地正片批量字幕对齐扫帧（豆瓣缺图闭环）

豆瓣对配角/新登场角色常存在覆盖盲区，严禁按单时间戳盲抽（反打镜头 + `23.976→25fps` / 片头双偏移会导致 >95% 失手）。统一使用 `extract-frames-batch` 一次收口：

```bash
python3 TOOL extract-frames-batch \
  --video-dir "<视频目录>" \
  --sub-dir "<字幕目录>" \
  --out "<OUT>" \
  --actors-json "<缺口角色与别名.json>" \
  --fps-scale auto \
  --audio-align \
  --sweep-step 4 \
  --max-candidates 24 \
  --avoid-subs \
  --with-sheets \
  --json
```
- 自动按集号正则（`S03E05` / `E05` / `第05集`）配对多集 `.mp4`/`.mkv` 与 `.ass`/`.srt`；优先提取 `.ass` `[Character]` 标记，自动检测 `25fps` vs `23.976fps` 并通过 300–3400Hz 语音频段互相关校准删减/片头偏移，以 4s 步进避让字幕间隙抽帧，并输出 `_联系表_补帧/<角色>.jpg`。
- 视觉子代理按 [selection-rubric.md §7](references/selection-rubric.md) 核验目标演员正脸、剔除反打他人/片尾/字幕遮挡帧后并入角色目录，执行 `compose --reconcile-manifest` 与 `verify`。
- 单角色手工补帧仍可用 `extract-frame --dir "<OUT>" --actor "<角色>" --time "00:08:54" --video-dir "<视频目录>" --sweep --recompose --json`。

---

## 3. Swarm 并行编排铁律

1. **严格解耦 CDN 下载与串行浏览器任务**：Track B 视觉筛选一旦锁定清单，**立即**派发 `posters-download`（18s 完工），严禁让其等待仍在跑的浏览器剧照采集任务。
2. **长任务心跳约定**：主控发起耗时 >60s 的后台命令或非 Swarm `browser` 子代理前，在看板发一条简短进度说明（标明正在等待的外部任务），防止 `monitor` 因盲区触发误报。
3. **零 `PIL` 依赖铁律**：macOS Homebrew Python（如 3.14）默认无 `Pillow`。全链路禁止 `import PIL`，图片尺寸解析使用内置纯标准库（`struct.unpack`），拼接与联系表使用 ImageMagick `montage`。
4. **上下文隔离**：严禁在主会话中批量读取高分辨率原图或完整 PNG 拼图；所有联系表分片由 `flash` 视觉子代理消化，终检仅看 `_人物拼图/_总览预览.jpg`。

---

## 4. 全量 CLI 参数速查（13 个子命令）

| 子命令 | 常用参数 |
|---|---|
| `search` | `--query <词>` `--year <YYYY>` `--limit 8` `--cookie-cache <p>` `--json` |
| `reuse-season` | `--from-season <dir>`（可多次，先高优） `--to-dir <dir>` `--character-doc <md>` `--exclude-actors "A,B"` `--normalize-prefix` / `--no-normalize-prefix` `--copy-universal-wallpapers` `--posters-from <dir>` `--posters-to <dir>` `--json` |
| `inspect` | `--subject-id <id>` `--subtype a\|o\|c\|w` `--cast-only` / `--include-crew` `--role-map <p>`（可多次） `--cookie-cache <p>` `--json` |
| `fetch` | `--subject-id <id>` `--out <dir>` `--by-personage` / `--no-by-personage` `--actors "A,B"` `--role-map <p>`（可多次） `--from-browser-json <p>` `--only-labeled` `--cast-only` / `--include-crew` `--sortby like\|time\|size\|actor` `--detail-workers 4` `--img-workers 6` `--per-actor-cap N` `--start-page N` `--max-pages 30\|0` `--limit N` `--with-sheets` `--max-per-sheet 24` `--max-sheets-per-actor N` `--include-non-role` `--cookie-cache <p>` `--cookie-file <p>` `--no-resume` `--force` `--json` |
| `sheets` | `--dir <dir>` `--thumb 260` `--tile 4` `--quality 75` `--max-per-sheet 24` `--max-sheets-per-actor N` `--include-unlabeled` `--include-non-role` `--include-duplicates` `--json` |
| `prune` | `--dir <dir>` `--keep <json>` `--subject-id <id>` `--tile 2` `--gap 12` `--prefix-order` / `--no-prefix-order` `--incremental` `--clean-temp` `--no-overview` `--dry-run` `--json` |
| `compose` | `--dir <dir>` `--actor <dir_name>`（可多次） `--tile 2` `--gap 12` `--reconcile-manifest` `--json` |
| `extract-frame` | `--dir <dir>` `--actor <dir_name>` `--time <ts>` `--video <file>` `--video-dir <dir>` `--name <png>` `--replace <old>` `--sweep` `--sweep-offsets "-4,-2,0,2,4"` `--sweep-step 4` `--recompose` `--json` |
| `extract-frames-batch` | `--video-dir <dir>` `--sub-dir <dir>` `--out <dir>` `--spec` / `--actors-json <json>` `--actors "A,B"` `--fps-scale auto\|1.0\|0.95904` `--sub-offset <sec>` `--audio-align` `--sweep-step 4` `--max-candidates 24` `--avoid-subs` `--with-sheets` `--workers 4` `--json` |
| `verify` | `--dir <dir>` `--gap 12` `--skip-rmse` `--json` |
| `posters-scan` | `--subject-id <id>` `--out <dir>` `--media-type R\|W\|RW` `--region-mode auto\|cn\|all\|en` `--sortby like\|time\|size` `--top 72` `--exclude-ids <p>` `--from-browser-json <p>` `--max-pages 15\|0` `--detail-workers 4` `--img-workers 6` `--cookie-cache <p>` `--cookie-file <p>` `--thumb 280` `--tile 4` `--max-per-sheet 24` `--json` |
| `posters-download` | `--selection <json>` `--out <dir>` `--scan-json <json>` `--min-long-edge 1000` `--require-raw` `--workers` / `--img-workers 6` `--source <标签>` `--clean-temp` `--json` |
| `posters-archive` | `--out <dir>` `--downloads <p1,p2>`（可多次） `--scan-json <json>` `--title <片名>` `--category <分类>` `--names-json <json>` `--orient <pid=horizontal\|vertical>` `--strict-dims` `--clean-temp` `--json` |

---

## 5. 交付要求

向用户返回：
1. **剧照库**：输出目录、备份目录、复用/新增角色统计、拼图尺寸与 `verify` `RMSE = 0 (0)` 实测结果、缺常规锚点告警（如有）与本地补帧来源说明；
2. **海报/壁纸库**（如执行）：输出目录、归档路径、下载渠道（CDN `l/public` vs `Alt+Click` 兜底）、实测 `JPEG` 格式与像素尺寸，以及“伪中文/同人/水印”排除说明（若无官方中文版须如实告知，严禁凑数）。
3. 完整踩坑与恢复手册见 [error-playbook.md](references/error-playbook.md)，筛选细则见 [selection-rubric.md](references/selection-rubric.md)。
