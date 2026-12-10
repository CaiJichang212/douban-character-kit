---
name: actor-character-photos
description: 从豆瓣剧照页按“演员-角色”分类高速下载剧照，人工/视觉筛选每人最多 4 张高辨识度代表图（支持本地正片 ffmpeg 补帧与局部重拼），并拼接为原分辨率无损 PNG 大图，用于把台词与人物对应。触发词：演员-人物照片、演员剧照下载、豆瓣剧照分类、台词人物对应、人物照片拼接、正片补帧、character stills、douban actor photos。
---

# 演员-人物照片处理技能（v2 高性能版）

从豆瓣条目剧照页建立“演员—角色”照片库，服务台词与人物对应。  
核心原则：**分类依据可追溯、身份不猜、筛选重常规锚点、拼图不缩放、破坏前先备份、零多余轮次**。

> **脚本绝对路径**：`~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor_photos.py`  
> 以下简写为 `TOOL`。**不要花轮次去读脚本源码探参**，全部常用子命令与参数已内联在下文。

---

## 1. 适用范围

- 已有豆瓣 `subject-id`（纯数字），需按 `<演员名字>-<人物名字>` 建立剧中形象剧照库；
- 每位演员保留 ≤4 张代表图，并合成原分辨率无损 PNG 拼图供快速对照；
- 豆瓣某主角缺常规清晰正脸时，可选用 `extract-frame` 从本地正片 `ffmpeg` 补帧并 `compose` 重拼（**未找到本地视频则直接跳过，不报错**）。

不适用：海报、壁纸、演员个人写真、发布会/红毯照、路透远景；未标注素材不得凭印象归人。

---

## 2. 高效四步流程（目标 4–5 轮完成，严禁上下文大图污染）

### 步骤 A：确认条目与范围

1. 确认豆瓣 `subject-id`、用户指定的输出目录 `<OUT>`、以及是否指定了目标演员列表（如用户截图圈出的 4 位主演）。
2. **跳过无效试跑**：若用户已提供可见剧照页 URL 或截图，直接进入步骤 B 全量/过滤抓取；仅在不确定新条目是否游客可见时，先跑 `inspect`（1–2 秒只读探测）：
   ```bash
   python3 TOOL inspect --subject-id <id> --json
   ```

### 步骤 B：一步抓取 + 生成低体积去重联系表

```bash
python3 TOOL fetch \
  --subject-id <id> \
  --out "<OUT>" \
  --actors "演员1,演员2,演员3,演员4" \
  --only-labeled \
  --with-sheets \
  --json
```

- **过滤提速**：用户指定演员时必传 `--actors`；只需已标注角色时必传 `--only-labeled`（跳过未标注大图下载，直接省 40%+ 带宽与磁盘写）。
- **并发与续传**：默认 CDN 6 线程并发下载、自动 Cookie 缓存、默认断点续传（中断后直接重跑同一命令即可续抓，无需 `--force`）、自动 SHA-256 折叠重复图。
- **Fail-Fast 退出码**：若沙箱无网导致 DNS 失败，脚本会在 **1 秒内** 以退出码 `2` 快速失败（不重试、不卡后台），此时直接以 `BypassSandbox: true` 重跑单条抓取命令即可。
- **合并省轮次**：`--with-sheets` 会在抓取结束后立刻生成压缩联系表（默认 260px、JPEG 75），无需再开一轮执行 `sheets`。

### 步骤 C：视觉看图筛选（隔离大图上下文）

1. **优先使用视觉子代理隔离上下文**：若联系表 ≥3 张，可调用轻量视觉子代理读取 `<OUT>/_联系表/*.jpg`，按 [筛选细则](references/selection-rubric.md) 返回选图清单与告警，**避免把多张大图永久留在主对话历史中拖慢后续每轮推理**。
2. 保留标准核心（详见 [筛选细则](references/selection-rubric.md)）：
   - **必含常规正脸锚点**：第 1 张优先清晰、非重伤/非遮挡的正脸或 3/4 侧脸近景；
   - **取舍优先级**：`清晰剧中正脸近景（即使底部带小字幕/角落台标） > 清晰剧中全景 > （绝不选用）街头路透/剧组围观抓拍/发布会`；
   - **差异化与上限**：服装/场景/景别有区分，每人 ≤4 张，宁缺毋滥；
   - **缺锚点告警**：若某主角在豆瓣剧照中合格常规正脸 `< 2 张`（如全为重伤血脸），标记 `⚠️ 缺常规清晰锚点`，并在交付时提示可从正片补帧或自动触发 `extract-frame`。
3. 写出 `<OUT>/keep.json`（含 `keep`、`references`、`drop`、`drop_album: true`）。

### 步骤 D：一键备份、清理、拼图与像素级校验

```bash
python3 TOOL prune \
  --dir "<OUT>" \
  --keep "<OUT>/keep.json" \
  --json
```

- **严禁重复调用 `verify`**：`prune` 内部已自动执行备份校验、无损拼图（`-gravity NorthWest -tile 2x -geometry +12+12`）、清单更新（兼容多演员同框多路径）、`README.md` 自动更新（自动反推 `subject-id`）、**SHA-256 校验**以及 **ImageMagick `compare -metric RMSE == 0 (0)` 像素级无损校验**。
- **严禁把多张十几 MB 原分辨率 PNG 拼图全部 `read_file` 进主上下文**：`prune` 会自动生成单张低体积总览图 `<OUT>/_人物拼图/_总览预览.jpg`，如需肉眼终检，**只读这 1 张总览图**即可。

---

## 3. 进阶子命令速查（补帧与局部重拼）

### 本地正片 `ffmpeg` 补帧（无视频自动跳过）

当某主角缺少常规清晰正脸且项目内存在本地正片视频时：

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

- 自动在 `--video` 或 `--video-dir`（默认上级目录）搜索视频；**未找到视频时返回 `status: "skipped"` 并以退出码 `0` 正常结束，不报错、不阻塞主流程**。
- 若目录已有 4 张图，需显式传 `--replace <旧文件名>` 替换其中一张低质图。
- 加 `--recompose` 会自动重拼该角色无损 PNG 大图并做 RMSE 校验。

### 人工补图/调序后局部重拼

```bash
python3 TOOL compose --dir "<OUT>" --actor "赵震雄-李材韩" --json
```

支持混合 `.webp` / `.png` / `.jpg` 原图，自动重新生成无损 PNG 拼图、执行 RMSE 校验并刷新 `_总览预览.jpg`。

---

## 4. 常用 CLI 参数速查

| 子命令 | 常用参数 |
|---|---|
| `inspect` | `--subject-id <id>` `--subtype a\|o\|c\|w` `--json` |
| `fetch` | `--subject-id <id>` `--out <dir>` `--actors "A,B"` `--only-labeled` `--with-sheets` `--limit N` `--delay 0.25` `--img-workers 6` `--no-resume` `--force` `--json` |
| `sheets` | `--dir <dir>` `--thumb 260` `--tile 4` `--quality 75` `--include-unlabeled` `--include-duplicates` `--json` |
| `prune` | `--dir <dir>` `--keep <json>` `--subject-id <id>` `--tile 2` `--gap 12` `--clean-temp` `--no-overview` `--dry-run` `--json` |
| `compose` | `--dir <dir>` `--actor <dir_name>`（可多次） `--tile 2` `--gap 12` `--json` |
| `extract-frame` | `--dir <dir>` `--actor <dir_name>` `--time <ts>` `--video <file>` `--video-dir <dir>` `--name <png>` `--replace <old>` `--recompose` `--json` |
| `verify` | `--dir <dir>` `--gap 12` `--skip-rmse` `--json` |

---

## 5. 错误处理速查（完整复盘见 [error-playbook.md](references/error-playbook.md)）

| 现象 | 处理 |
|---|---|
| 退出码 `2`（`网络不可达/DNS解析失败`） | 沙箱断网触发 Fail-Fast，直接以 `BypassSandbox: true` 重跑单条命令 |
| 返回“载入中...”挑战页 | 自动解 SHA-512 PoW 并 POST 至 `sec.douban.com/c`，Cookie 自动缓存复用 |
| 条目 404 | 新条目可能游客不可见；不要换 ID 猜，请用户确认或浏览器导出 |
| 按人物筛选 API 403 | 该接口要登录；用详情页 `APPEARED_CELEBRITIES` + `--actors` 过滤替代 |
| 重复图刷屏（不同 photo_id 同内容） | `fetch` 自动标 `duplicate_of`，`sheets` 默认按 SHA-256 折叠去重 |
| 手工补入 `.png` 截图后校验 | v2 `verify` 已兼容 WebP/PNG/JPEG 魔数，并可用 `compose` 局部重拼 |
| 重复执行 `prune` | 清单已有“保留”列时拒绝执行，防止二次误删 |

---

## 6. 交付要求

向用户返回：输出目录、备份目录、各演员保留数与拼图尺寸、RMSE 像素无损校验结果（由脚本实测给出，严禁口头宣称）、缺常规锚点告警（如有）、删除统计及未视听核验边界说明。
