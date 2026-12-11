# Douban Character Kit (`douban-character-kit`) v1.5.0

面向影视解说、拉片与台词-人物对应场景的全局插件，提供从豆瓣演员剧照抓取、去重分页联系表、视觉筛选、无损 PNG 拼图、RMSE 像素校验、可选 `ffmpeg` 本地正片补帧，到**中文版横版/竖版官方海报扫描、浏览器「查看大图」下载 JPG 与本地校验归档**的一站式高性能流水线。

## 包含内容

- **Skill**: `actor-character-photos`
  - `SKILL.md`：v3 双轨并行工作流（剧照轨 + 海报轨）与全量 CLI 参数速查
  - `scripts/actor_photos.py`：统一 CLI 入口（`inspect` / `fetch` / `sheets` / `prune` / `compose` / `extract-frame` / `verify` / `posters-scan` / `posters-archive`）
  - `scripts/douban_client.py`：公共网络客户端（PoW 求解、跨命令 Cookie 复用、Fail-Fast 退出码 2、多线程限流、Cast-only 演职员解析、`cn_name` 连字符与中间字母修复）
  - `scripts/stills_pipeline.py`：剧照抓取、自动分页联系表（24 张/页）、备份/清理/拼图/RMSE 校验与 `ffmpeg` 补帧
  - `scripts/posters_pipeline.py`：免登录海报全页扫描（带 `汉化`/`饭制`/`蓝光` 风险预警与联系表生成）及本地 JPG 魔数/方向/分辨率归档校验
  - `references/selection-rubric.md`：剧照常规锚点配比与中文官方海报筛选细则
  - `references/error-playbook.md`：实战异常处理与性能复盘手册（含《疾风劲草》《第二个信号》《洛基 第一季》实战沉淀）
- **Tests**: `tests/test_douban_kit.py`（离线单元测试套件）

## 依赖

- Python 3 + `requests`、`beautifulsoup4`
- ImageMagick（`montage`、`magick` / `compare`）
- 可选：`ffmpeg`（仅 `extract-frame` 本地正片补帧使用；未找到视频时自动跳过）
