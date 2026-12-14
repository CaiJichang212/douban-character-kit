<div align="center">
  <img src="assets/logo.svg" alt="Douban Character Kit Logo" width="108" />
  <h1>Douban Character Kit</h1>
  <p>
    <strong>面向影视解说、拉片与多季剧集的高性能豆瓣剧照、官方海报/壁纸 &amp; 本地正片扫帧三轨引擎</strong>
  </p>
  <p>
    <em>High-Performance Multi-Season Douban Stills, Official Posters &amp; Wallpapers (CN/Overseas), and Subtitle-Aligned Local Video Frame Toolkit — Verified Search, Cross-Season Reuse, CDN Direct Download (8.4× Faster), and Lossless PNG Collages (RMSE = 0).</em>
  </p>

  <p>
    <strong>中文</strong> | <a href="./README_EN.md">English</a>
  </p>

  <p>
    <a href="https://github.com/CaiJichang212/douban-character-kit/releases"><img src="https://img.shields.io/badge/Version-v1.6.0-blue?style=flat-square" alt="Version v1.6.0" /></a>
    <a href="https://github.com/CaiJichang212/douban-character-kit/stargazers"><img src="https://img.shields.io/github/stars/CaiJichang212/douban-character-kit?style=flat-square&logo=github" alt="GitHub Stars" /></a>
    <a href="https://github.com/CaiJichang212/douban-character-kit/network/members"><img src="https://img.shields.io/github/forks/CaiJichang212/douban-character-kit?style=flat-square&logo=git" alt="GitHub Forks" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-Non--Commercial-orange?style=flat-square" alt="Non-Commercial License" /></a>
    <img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.9+" />
    <img src="https://img.shields.io/badge/Collage-Lossless%20PNG%20(RMSE%3D0)-007808?style=flat-square" alt="Lossless PNG RMSE=0" />
    <img src="https://img.shields.io/badge/Pipeline-Stills%20%2B%20Posters%2FWP%20%2B%20Frames-8A2BE2?style=flat-square" alt="Multi-Season Pipeline" />
  </p>

  <p>
    <a href="#features">核心特性</a> •
    <a href="#showcase">效果展示</a> •
    <a href="#architecture">v4 工作流</a> •
    <a href="#benchmarks">实战效能</a> •
    <a href="#quick-start">快速开始</a> •
    <a href="#cli-reference">CLI 工具链</a> •
    <a href="#license">开源协议</a> •
    <a href="#推荐">推荐</a>
  </p>
</div>

---

> **一句话定位**：覆盖多季影视资料筹备全链路——从 **Phase 0 条目检索核验（`search`）与跨季资产复用（`reuse-season`）** 出发，三轨并行完成 **「演员—角色」高辨识度剧照库（`--by-personage` 降维抓取 / 浏览器 JSON 桥接 → 去重分页联系表 → 无损 PNG 拼图与 `RMSE = 0` 校验）**、**中文/海外官方海报与 `type=W` 壁纸（`posters-scan` 统一扫描 → `posters-download` CDN `l/public` 满速直连）**，以及 **本地多集正片字幕/音频自动对齐密集扫帧（`extract-frames-batch`）**。

<a id="features"></a>
## ✨ 核心特性（v1.6.0 全新升级）

- **🔍 Phase 0 条目核验 & 跨季资产复用**：新增 `search`（调用豆瓣 `subject_suggest` 按剧名与年份精准核实 `subject-id`，彻底杜绝条目 ID 幻觉与“假 403 / 真 404”陷阱）与 `reuse-season`（按优先级复用前季角色目录与通用地图/徽章壁纸，自动规范 `01_`..`04_` 前缀并输出精确缺口名单）。
- **🎭 按演员降维抓取 + 欧美剧角色映射 + 抗风控桥接**：
  - `fetch --by-personage` 直接使用豆瓣列表原生 `appeared_personage_ids` 参数，将 2,500+ 详情页风暴压至 ~14 次列表页请求（降幅 **>99%**）；内置 **连续 5 次 403 熔断器** 与 5 级 Fail-Fast 退出码（`0` OK、`1` Error、`2` 沙箱断网、`3` 404、`4` `sec.douban.com/b` 登录/IP 风控）。
  - 遇退出码 `4` 零重试切换合规 **浏览器 JSON 桥接（`--from-browser-json`）**，由 Python 并发直连豆瓣 CDN 下载；新增 `--role-map`（自动解析 `人物关系表.md` / CSV / JSON），根治欧美剧缺 `(饰 XXX)` 导致主演坍塌进 `_非角色/` 的顽疾。
- **🧧 海报 + 壁纸统一引擎 & CDN `l/public` 满速直连**：
  - `posters-scan --media-type RW --region-mode auto --top 72` 一次共享 Session 扫完海报（`R`）与壁纸（`W`），中文候选为 0 时自动扩展海外高赞官方海报，精准排雷外语误标/民间汉化/同人涂鸦/硬贴宋体字/蓝光盒。
  - 新增 `posters-download` 多线程直连 CDN `l/public`（实测 **`0.72s/张`**，较浏览器 `Alt+Click` 提速 **`8.4×`**），强校验真 `JPEG`（`FF D8 FF`）与长边像素（`--min-long-edge 1000`）；仅不达标条目输出 `needs_raw_fallback` 交浏览器 `Alt+Click` 定向补抓。
- **🎞️ 本地多集正片批量字幕/音频对齐扫帧（`extract-frames-batch`）**：
  - 零第三方 Python 依赖（纯标准库 + `ffmpeg`/`ffprobe` + ImageMagick），自动按集号（`S03E05`/`E05`/`第05集`）配对视频与 `.ass`/`.srt`，解析 `.ass` `[Character]` 角色标记，自动校准 `23.976→25fps` 帧率漂移与删减/片头偏移（`--audio-align` 300–3400Hz 语音包络互相关），以 `--sweep-step 4` + `--avoid-subs` 避让硬字幕批量抽帧并生成 `_联系表_补帧/`，一轮命中率从 `3.1%` 跃升至 **`>90%`**。
- **🖼️ 原分辨率无损 PNG 拼图 + 历史兼容 `RMSE = 0` 校验**：
  - `prune` / `reuse-season` 默认加 `01_`..`04_` 前缀使字典序恒等于拼图序；`verify` 同步支持按 `keep.json` 顺序校验无前缀历史拼图（零改动通过 S1/S2/S3 全部 `59/59` `RMSE = 0`）；`compose --reconcile-manifest` 自动对账增删改文件，彻底消除零散手动 `rm` 导致的清单失步与 `PIL` 缺失报错。

---

<a id="showcase"></a>
## 🖼️ 效果展示

<div align="center">
  <img src="assets/showcase.png" alt="去重分页联系表到无损 2×2 人物拼图效果对比" width="100%" />
</div>

---

<a id="architecture"></a>
## 🏗️ v4 多季全场景三轨架构

```mermaid
flowchart LR
    P0["Phase 0: search + reuse-season\n条目核验 + 跨季复用 + 缺口清单"] --> TA["Track A: 剧照轨\nfetch --by-personage / --from-browser-json\n+ --role-map + 分页联系表"]
    P0 --> TB["Track B: 海报/壁纸轨\nposters-scan (R+W, region-mode auto)\n+ posters-download (CDN 0.72s/张)"]
    TA --> TC["Track C: 本地补帧轨\nextract-frames-batch\n字幕/音频对齐 + 密集扫帧"]
    TA --> M["视觉筛选 -> prune / compose / verify\n01_..04_ 规范化 + RMSE = 0"]
    TC --> M
    TB --> D["官方海报 & 壁纸库 + _海报壁纸清单.csv"]
```

---

<a id="benchmarks"></a>
## ⚡ 实战效能对比（《权力的游戏》S2 & S3 双季真实复盘）

基于《疾风劲草》《第二个信号》《洛基 第一季》及《权力的游戏》第二季（`6558062`，总耗时 `54m 09s` / 活跃 `37m 35s`）、第三季（`10590706`，总耗时 `65m 08s` / 活跃 `59m 44s`）五场真实生产任务复盘（详见 [`references/error-playbook.md`](./skills/actor-character-photos/references/error-playbook.md)）：

| 实战场景 | v1.5.0 / 早期实战瓶颈（S2 & S3 实测） | `douban-character-kit` v1.6.0 方案与收益 |
| :--- | :--- | :--- |
| **端到端单季活跃耗时** | S2 活跃 **`37m 35s`**（总 `54m 09s`）；S3 活跃 **`59m 44s`**（总 `65m 08s`） | **S2 预计 `10–13 min`（-68% ~ -73%）**；**S3 预计 `9–12 min`（CLI，-80% ~ -85%）/ `14–18 min`（浏览器列表）** |
| **大剧剧照抓取 & 403 风控** | S2 全量轰炸 2,508 详情页在 `[226/2508]` 触发 IP 403；S3 浏览器串行扫 480 页耗 `26m 54s` | `fetch --by-personage` 将 **2,508 次压至 ~14 次（>99% 降幅）** + 连续 5 次 403 熔断 + `--from-browser-json` 桥接 |
| **海报/壁纸原图下载** | S2 浏览器 `Alt+Click` 32 张耗 `193s`（**`6.03s/张`**）；CN 过滤误杀 99% 海外海报 | `posters-scan --media-type RW --region-mode auto` + `posters-download` CDN 直连（**`0.72s/张`，提速 `8.4×`**） |
| **本地正片字幕对齐补帧** | S2 单时间戳盲抽 **31/32 失手（命中率 `3.1%`）**；S3 `25fps` 漂移 `-415.9s`，手写脚本耗 `9m 57s` | `extract-frames-batch --fps-scale auto --audio-align --sweep-step 4 --avoid-subs`，一轮命中率 **`>90%`**（**1–2 分钟**收口） |
| **条目 ID 核验 & 404/403 分流** | S3 误取假 ID `10463024`（404 伪装 `sec.douban.com/b` 403），重试+等待净浪费 **`12m 08s`** | `search` 前置核验 + 退出码 `3`（404）/ `4`（风控）**0 重试 Fail-Fast（`< 10s`）** |
| **跨季复用 & `verify` 校验** | S2 复用拼图 `11/15`、S3 `14/42` 误报 `RMSE` 失败；缺 `PIL` 多次返工 | `reuse-season` + `01_..04_` 前缀 + `verify` `keep.json` 兼容（**`59/59` 全绿**）+ 纯标准库零 `PIL` 依赖 |

---

<a id="quick-start"></a>
## 🚀 快速开始

### 1. 环境准备

- **Python 3.9+**，仅需 `requests`、`beautifulsoup4`（**零 `Pillow/PIL` 依赖**）
- **ImageMagick**（含 `montage`、`magick` / `compare`，macOS：`brew install imagemagick`）
- **可选：`ffmpeg` / `ffprobe`**（本地正片 `extract-frames-batch` / `extract-frame` 使用；无本地视频时静默跳过）

### 2. 安装插件

```bash
# 全局安装（推荐，所有 Antigravity 工作区生效）
git clone https://github.com/CaiJichang212/douban-character-kit.git ~/.gemini/config/plugins/douban-character-kit

# 安装 Python 依赖
pip3 install requests beautifulsoup4

# （可选）创建短命令软链接
mkdir -p ~/.local/bin
ln -sf ~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor-character-photos ~/.local/bin/actor-character-photos
```

### 3. 命令行最小示例（v4 多季全场景 CLI Quick Start）

```bash
TOOL=~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor_photos.py

# Phase 0-1) 检索核验真实豆瓣 subject-id（拒绝猜测 ID）
python3 "$TOOL" search --query "权力的游戏 第三季" --year 2013 --json

# Phase 0-2) 跨季复用前季剧照与通用设定/徽章壁纸，自动算出缺口清单
python3 "$TOOL" reuse-season \
  --from-season "./S2/人物-演员-剧照" --from-season "./S1/人物-演员-剧照" \
  --to-dir "./S3/人物-演员-剧照" --character-doc "./S3/人物关系表.md" \
  --copy-universal-wallpapers --posters-from "./S2/海报壁纸" --posters-to "./S3/海报壁纸" --json

# Track A) 按缺口演员列表过滤抓取（>99% 请求降幅）+ 欧美剧角色映射 + 分页联系表
python3 "$TOOL" fetch --subject-id 10590706 --out "./S3/人物-演员-剧照" \
  --by-personage --actors "娜塔莉·伊曼纽尔,黛安娜·里格" \
  --role-map "./S3/人物关系表.md" --cast-only --only-labeled --with-sheets --json

# Track B-1) 统一扫描海报(R)与壁纸(W)，自动适配海外热门官方海报
python3 "$TOOL" posters-scan --subject-id 10590706 --out "./S3/海报壁纸" \
  --media-type RW --region-mode auto --top 72 --json

# Track B-2) 视觉筛选后直连 CDN l/public 满速下载（0.72s/张，强校验 FFD8FF & >=1000px）
python3 "$TOOL" posters-download --selection "./S3/海报壁纸/selection.json" \
  --out "./S3/海报壁纸" --min-long-edge 1000 --json

# Track C) 本地多集正片自动校准帧率/音频偏移、避让字幕密集扫帧补缺
python3 "$TOOL" extract-frames-batch --video-dir "./S3视频" --sub-dir "./S3字幕" \
  --out "./S3/人物-演员-剧照" --actors-json "./missing_actors.json" \
  --fps-scale auto --audio-align --sweep-step 4 --avoid-subs --with-sheets --json

# 终检) 备份清理、无损拼图、清单对账与零误报 RMSE=0 校验
python3 "$TOOL" prune --dir "./S3/人物-演员-剧照" --keep "./S3/人物-演员-剧照/keep.json" --subject-id 10590706 --json
python3 "$TOOL" verify --dir "./S3/人物-演员-剧照" --json
```

---

<a id="cli-reference"></a>
## 🛠️ CLI 工具链与目录结构

<details>
<summary><strong>点击展开：全量 13 个 CLI 子命令速览</strong></summary>

| 子命令 | 所属阶段 / 轨道 | 核心功能说明 |
| :--- | :--- | :--- |
| `search` | Phase 0 | 调用豆瓣官方 `subject_suggest` 接口按剧名/年份核实真实 `subject-id`，杜绝 ID 幻觉 |
| `reuse-season` | Phase 0 | 跨季复用前季角色剧照与通用设定/徽章壁纸，自动规范 `01_`..`04_` 前缀并输出缺口清单 |
| `inspect` | Track A | 轻量探测演职员表（默认 `--cast-only`，支持 `--role-map`）、剧照总数与游客可见性 |
| `fetch` | Track A | 支持 `--by-personage` 列表降维抓取、`--from-browser-json` 风控桥接、`--role-map`、403 熔断与分页联系表 |
| `sheets` | Track A | 独立生成 SHA-256 去重分页联系表（24 张/页），新增 `--include-non-role` 兼容欧美剧 `_非角色/` |
| `prune` | Track A | 整目录备份 → 清理冗余 → `01_`..`04_` 顺序前缀 → 无损 2×2 PNG 拼图 → 内置 `RMSE = 0` 校验（支持 `--incremental`） |
| `compose` | Track A | 局部或全量无损重拼，新增 `--reconcile-manifest` 自动同步增删改文件回 `keep.json` 与 `_抓取清单.csv` |
| `verify` | Track A | 校验保留数、魔数、SHA-256 与首图 `RMSE = 0 (0)`，原生兼容历史无前缀 `keep.json` 顺序 |
| `posters-scan` | Track B | 统一扫描海报与壁纸（`--media-type R\|W\|RW`），`--region-mode auto` 自动适配海外高赞官方海报，支持 `--from-browser-json` |
| `posters-download` | Track B | 多线程直连豆瓣 CDN `l/public`（`0.72s/张`），强校验 `FF D8 FF` 与 `--min-long-edge 1000`，不达标自动分流 `needs_raw_fallback` |
| `posters-archive` | Track B | 校验浏览器 `Alt+Click` 下载的原图（真 `JPEG` 魔数、方向、分辨率），支持 `--category` 自定义分类归档 |
| `extract-frames-batch` | Track C | 多集视频与 `.ass`/`.srt` 自动配对、`23.976→25fps` & 语音包络互相关偏移校准、`--avoid-subs` 密集扫帧与补帧联系表 |
| `extract-frame` | Track C | 单角色手工或 `--sweep` 密集抽帧，支持 `--recompose` 自动重拼并同步 `keep.json` |

</details>

<details>
<summary><strong>点击展开：仓库目录结构</strong></summary>

```text
douban-character-kit/
├── LICENSE                                         # 非商用开源协议（个人学习/研究免费，商用需授权）
├── plugin.json                                     # Antigravity 插件清单（v1.6.0）
├── assets/
│   ├── logo.svg                                    # 插件矢量图标
│   └── showcase.png                                # 脱敏联系表 → 无损 2×2 人物拼图效果对比图
├── skills/actor-character-photos/
│   ├── SKILL.md                                    # v4 多季全场景工作流 SOP、退出码表、Swarm 规范与 13 子命令速查
│   ├── references/
│   │   ├── selection-rubric.md                     # 剧照锚点配比、中文/海外海报与壁纸细则、本地补帧反打排雷规范
│   │   └── error-playbook.md                       # 五场实战（含 GoT S2/S3 九大异常模式）复盘与恢复手册
│   └── scripts/
│       ├── actor-character-photos                  # 短命令 CLI 启动包装脚本
│       ├── actor_photos.py                         # 统一 CLI 入口（13 个子命令 + 5 级退出码）
│       ├── douban_client.py                        # 公共客户端（PoW、404/风控/403熔断、search、role-map、纯标准库尺寸解析）
│       ├── stills_pipeline.py                      # by-personage / browser-json 抓取、reuse-season、prune/compose/verify
│       ├── posters_pipeline.py                     # R+W 统一扫描、region-mode auto、CDN posters-download 与归档校验
│       └── video_frames.py                         # 多集视频字幕配对、FPS/语音包络偏移校准与密集扫帧引擎（零 PIL）
└── tests/
    └── test_douban_kit.py                          # 全量离线单元测试套件（零联网，覆盖全链路核心能力）
```

</details>

---

## 📈 版本演进

| 版本 | 核心里程碑 |
| :--- | :--- |
| **`v1.6.0`** | **v4 多季全场景三轨高性能引擎**：新增 `search` 条目核验、`reuse-season` 跨季复用、`posters-download` CDN 直连快路径（`0.72s/张`，`8.4×` 提速）、`extract-frames-batch`（`video_frames.py`）多集字幕/音频对齐密集扫帧；新增 `fetch --by-personage`（`>99%` 请求降幅）、`--from-browser-json` 桥接、`--role-map`、`posters-scan --media-type RW --region-mode auto`、`compose --reconcile-manifest`、退出码 `3`/`4` 与连续 403 熔断器、历史 `keep.json` 兼容 `verify` 及全链路零 `PIL` 依赖。 |
| **`v1.5.0`** | **v3 双轨模块化架构升级**：拆分为 `douban_client` / `stills_pipeline` / `posters_pipeline`；新增中文官方海报扫描（`posters-scan`）与校验归档（`posters-archive`）、`--cast-only` 防制片人覆写、`cn_name` 译名修复、`--detail-workers 4` 受控并发与 24 张/页去重分页联系表。 |
| **`v1.0`** | **剧照高性能流水线奠基**：实现 SHA-512 PoW 自动求解与 Cookie 缓存、无网沙箱 Fail-Fast（退出码 `2`）、SHA-256 去重联系表、`prune` 无损 PNG 拼图、`RMSE = 0` 校验及单帧 `ffmpeg` 补帧。 |

---

## 🤝 参与贡献与本地测试

欢迎提交 Issue 反馈豆瓣页面改版或边缘解析案例，也欢迎通过 Pull Request 贡献新的筛选策略与测试用例。

运行全量离线单元测试套件（无需联网）：

```bash
python3 -m unittest discover -s tests -v
```

> **配对推荐**：本插件可与同系列端到端影视解说插件 [**NarratoAI Film & TV Narration**](https://github.com/CaiJichang212/film-tv-narration) 配合使用——先用 `douban-character-kit` 快速建立演员-角色剧照锚点与海报/壁纸库，再投入影视解说管线显著提升多角色识别与台词归属准确率。

如果这个项目对你的影视解说或拉片工作流有帮助，欢迎点一颗 **Star ⭐** 支持持续迭代！

[![Star History Chart](https://api.star-history.com/svg?repos=CaiJichang212/douban-character-kit&type=Date)](https://star-history.com/#CaiJichang212/douban-character-kit&Date)

---

<a id="license"></a>
## 📄 开源协议

本项目采用 [**Douban Character Kit Non-Commercial License (v1.0)**](./LICENSE) 开源：

- ✅ **允许**：个人学习、学术研究、非营利影视拉片/解说工作流、自由修改与非商业再分发（需保留版权声明）。
- ❌ **限制**：未经版权方书面授权，禁止将本软件或其衍生作品用于商业用途（包括但不限于商业 SaaS/API 售卖、集成至付费产品/课程或商业代理生产流水线）。
- 📩 如需商业授权，请通过 [GitHub Issues](https://github.com/CaiJichang212/douban-character-kit/issues) 联系作者。

---

# 推荐
## 1. 亲测用了5年的高性价、稳定可靠机场

BigME网络特性
中国移动入口以及搭配AWSHK以其卓越的网络特性，获得广大用户欢迎，高达2000Mbps快速的连接，最具有性价比的传输速度。

https://1s.bigmeok.me/user#/register?code=oSULdqK5

新用户九折！（复制后到平台兑换）：happy90%
使用该优惠券，用户首次九折优惠！

<img width="1137" height="786" alt="image" src="https://github.com/user-attachments/assets/8ff48962-0196-4d98-a6b4-53174697a697" />

## 美国高质量静态住宅 ISP 代理
年底促销，优惠力度很大，部分低至2.8折。

IPIPGO - 全球代理IP服务商，9000W+纯净IP。业务包含：动态/静态IP、SERP API，爬虫，注册立享7×24小时专业技术支持。

注册地址：https://www.ipipgo.com?inviteLink=RHaxbPfk
