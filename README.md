# Douban Character Kit (`douban-character-kit`)

面向影视解说、拉片与台词-人物对应场景的全局插件，提供从豆瓣剧照抓取、去重联系表、视觉筛选、无损 PNG 拼图、RMSE 像素校验到可选 `ffmpeg` 本地正片补帧的完整高性能流水线。

## 包含内容

- **Skill**: `actor-character-photos`
  - `SKILL.md`：高效 4 步工作流与全量 CLI 参数速查
  - `scripts/actor_photos.py`：v2 高性能脚本（`inspect` / `fetch` / `sheets` / `prune` / `compose` / `extract-frame` / `verify`）
  - `references/selection-rubric.md`：常规锚点配比、字幕/路透优先级与无损核验细则
  - `references/error-playbook.md`：实战异常处理与性能复盘手册

## 依赖

- Python 3 + `requests`、`beautifulsoup4`
- ImageMagick（`montage`、`magick` / `compare`）
- 可选：`ffmpeg`（仅 `extract-frame` 本地正片补帧使用；未找到视频时自动跳过）
