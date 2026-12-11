<div align="center">
  <img src="assets/logo.svg" alt="Douban Character Kit Logo" width="108" />
  <h1>Douban Character Kit</h1>
  <p>
    <strong>面向影视解说、拉片与台词-人物对应的高性能豆瓣剧照 &amp; 中文官方海报双轨工具套件</strong>
  </p>
  <p>
    <em>High-Performance Douban Actor-Character Stills &amp; Chinese Official Poster Toolkit for Antigravity — Cast-Only Parsing, Auto-Paged Contact Sheets, Lossless PNG Collages (RMSE = 0), and Decoupled Poster Archiving.</em>
  </p>

  <p>
    <strong>中文</strong> | <a href="./README_EN.md">English</a>
  </p>

  <p>
    <a href="https://github.com/CaiJichang212/douban-character-kit/releases"><img src="https://img.shields.io/badge/Version-v1.5.0-blue?style=flat-square" alt="Version v1.5.0" /></a>
    <a href="https://github.com/CaiJichang212/douban-character-kit/stargazers"><img src="https://img.shields.io/github/stars/CaiJichang212/douban-character-kit?style=flat-square&logo=github" alt="GitHub Stars" /></a>
    <a href="https://github.com/CaiJichang212/douban-character-kit/network/members"><img src="https://img.shields.io/github/forks/CaiJichang212/douban-character-kit?style=flat-square&logo=git" alt="GitHub Forks" /></a>
    <a href="./LICENSE"><img src="https://img.shields.io/badge/License-Non--Commercial-orange?style=flat-square" alt="Non-Commercial License" /></a>
    <img src="https://img.shields.io/badge/Python-3.9%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.9+" />
    <img src="https://img.shields.io/badge/Collage-Lossless%20PNG%20(RMSE%3D0)-007808?style=flat-square" alt="Lossless PNG RMSE=0" />
    <img src="https://img.shields.io/badge/Pipeline-Stills%20%2B%20CN%20Posters-8A2BE2?style=flat-square" alt="Dual-Track Pipeline" />
  </p>

  <p>
    <a href="#-核心特性">核心特性</a> •
    <a href="#-效果展示">效果展示</a> •
    <a href="#-双轨并行架构与工作流">双轨工作流</a> •
    <a href="#-实战效能对比">实战效能</a> •
    <a href="#-快速开始">快速开始</a> •
    <a href="#-cli-工具链与目录结构">CLI 工具链</a> •
    <a href="#-开源协议">开源协议</a> •
    <a href="#推荐">推荐</a>
  </p>
</div>

---

> **一句话定位**：只需提供一个豆瓣条目 `subject-id`，即可在 Antigravity 或命令行中双轨并行完成**「演员—角色」高辨识度剧照库构建（并发抓取 → 去重分页联系表 → 多子代理视觉筛选 → 原分辨率无损 PNG 拼图与 RMSE 像素零误差校验 → 可选 `ffmpeg` 正片补帧）**与**中文官方横版/竖版高清海报扫描、排雷筛选、原图 JPG 下载与本地强校验归档**。

## ✨ 核心特性

- **🎭 Cast-Only 精准演职员与译名解析**：默认 `--cast-only` 仅解析「演员 Cast」区块并对已有非空角色实行防覆写保护，彻底根治“主演兼任制片人被抹空归入 `_非角色`”的经典顽疾；兼容配音 `(配 ...)`、嵌套括号 `(uncredited)`，完整保留外国译名连字符与中间缩写字母（如 `古古·姆巴塔-劳`、`理查德·E·格兰特`、`T·瑞安·莫尼`）。
- **⚡ 受控并发抓取 + 自动 PoW 求解与跨命令共享**：内置 SHA-512 工作量证明挑战自动求解（`sec.douban.com/c`）与 6 小时 Cookie 缓存（`.douban_session.json`），支持 `fetch` 与 `posters-scan` 跨命令复用；详情页受控并发（`--detail-workers 4`）+ 全局令牌桶动态退避 + 独立 CDN 下载线程池；沙箱无网环境 1 秒内 **Fail-Fast（退出码 `2`）**，杜绝无效重试。
- **🗂️ SHA-256 自动去重 + 24 张/页分页联系表**：按字节哈希自动折叠豆瓣重复上传图，超出 24 张自动拆分为 `_p1.jpg`、`_p2.jpg`，彻底解决热门主角 100–200+ 张剧照挤成超长糊图的问题；天然适配**每批 ≤6–8 张联系表**的轻量视觉子代理并行分片筛选，严控主会话上下文不膨胀。
- **🖼️ 原分辨率无损 PNG 拼图 + 自动化 RMSE 像素校验**：`prune` 一键完成**整目录备份与文件数核对 → 冗余清理 → `montage -gravity NorthWest -tile 2x -geometry +12+12` 无缩放贴图 → 清单与 README 更新 → SHA-256 与 `magick compare -metric RMSE = 0 (0)` 像素零误差断言 → 低体积 `_总览预览.jpg` 生成**。
- **🎞️ 可选 `ffmpeg` 本地正片无损补帧**：当某角色缺少常规清晰正脸（自动触发 `⚠️ 缺常规清晰锚点` 告警）时，可调用 `extract-frame --recompose` 从本地正片精准抽帧补入并自动重拼；未找到本地视频时静默跳过（退出码 `0`）。
- **🧧 中文官方横/竖版海报双阶引擎（海选与下载解耦）**：
  - `posters-scan` 5–10 秒免登录全页扫描海报（`type=R`），按宽高比（`≥ 1.15`）自动分层，并发拉取详情页真实 `大图尺寸` 并自动标记 `[!汉化/饭制/蓝光]` 风险标，精准排雷**外语误标 / 民间汉化 / 同人饭制 / 蓝光实体盒**四类“伪中文”陷阱。
  - 浏览器子代理无需翻页海选，直达视觉锁定的精确 `photo_id`，通过 `Alt+Click` 触发豆瓣「查看大图」原生 JPG 下载；随后由 `posters-archive` 强校验真 `JPEG` 魔数、方向与实测分辨率并规范归档。

---

## 🖼️ 效果展示

<div align="center">
  <img src="assets/showcase.png" alt="去重分页联系表到无损 2×2 人物拼图效果对比" width="100%" />
</div>

---

## 🏗️ 双轨并行架构与工作流

剧照轨与海报轨可在首轮并行启动并共享同一份 PoW Session 缓存（`.douban_session.json`），实现**海选零浏览器消耗、视觉筛选零主上下文污染、交付全链路可追溯**：

```mermaid
flowchart TD
    IN["输入豆瓣 subject-id & 输出目录"] --> A1
    IN --> B1

    subgraph TA ["轨道 A：演员—角色剧照库"]
        A1["A1. inspect / fetch<br/>Cast-only 解析 + 并发抓取 + 24张/页去重联系表"] --> A2["A2. 分组并行视觉筛选<br/>轻量视觉子代理 (≤6-8张/批) 产出 keep.json"]
        A2 --> A3["A3. prune 一键闭环<br/>整目录备份 → 清理 → 无损 PNG 拼图 → RMSE=0 校验"]
        A3 -.->|缺常规正脸锚点| A4["A4. 可选 extract-frame / compose<br/>ffmpeg 正片补帧 & 局部无损重拼"]
    end

    subgraph TB ["轨道 B：中文官方横/竖版海报"]
        B1["B1. posters-scan (5-10s 免登录)<br/>全页扫描 + 宽高分层 + 汉化/饭制/蓝光风险标"] --> B2["B2. 视觉子代理 1 轮排雷<br/>核验真实中文片名与官方质感，锁定 photo_id"]
        B2 --> B3["B3. 浏览器直达锁定 ID<br/>检登录态 → Alt+Click「查看大图」下载原图 JPG"]
        B3 --> B4["B4. posters-archive 强校验归档<br/>真 JPEG 魔数 + 方向/分辨率核验 + _海报清单.csv"]
    end

    A1 -.->|复用 .douban_session.json| B1
    A3 --> OUT["交付：人物无损拼图库 + 中文高清海报库 + 完整校验报告"]
    B4 --> OUT
```

---

## ⚡ 实战效能对比

基于《疾风劲草》《第二个信号》《洛基 第一季》三部影视作品的真实踩坑复盘（详见 [`references/error-playbook.md`](./skills/actor-character-photos/references/error-playbook.md)）：

| 实战场景 | 传统/早期方式痛点 | `douban-character-kit` v1.5.0 方案 |
| :--- | :--- | :--- |
| **900 张大剧详情页抓取** | 单线程串行耗时 **9 分 14 秒** | `--detail-workers 4` 受控并发 + 动态退避，压至 **2–3 分钟** |
| **中文官方海报海选与下载** | 浏览器翻 7 页肉眼排查耗时 **23 分 27 秒**，上下文膨胀至 125k tokens | `posters-scan` **5–10 秒**扫全页 + 视觉 1 轮锁 ID + `Alt+Click` 直下 |
| **热门主角 219 张联系表** | 单张超长图糊成一团，视觉模型无法辨认五官 | SHA-256 去重 + **24 张/页**自动分页（`_p1.jpg` / `_p2.jpg`） |
| **主演兼任制片人解析** | 制片人空角色覆盖演员角色，221 张男主图全掉 `_非角色` | `--cast-only` + 非空角色保护 + `celebrity_id` 主键，**0 误归** |
| **沙箱断网环境执行** | 无差别重试退避 24 秒转后台并引发竞态 | 识别确定性 DNS/网络阻断 **1 秒内 Fail-Fast（退出码 `2`）** |
| **无损拼图与格式验收** | 手工逐张核对，易混入 `.webp` 伪装图或缩放失真 | 内置 `RMSE = 0 (0)` 像素级断言 + 真 `JPEG` 魔数强校验 |

---

## 🚀 快速开始

### 1. 环境准备

确保系统已安装：
- **Python 3.9+**，以及依赖库 `requests`、`beautifulsoup4`
- **ImageMagick**（需包含 `montage`、`magick` / `compare`，macOS 可通过 `brew install imagemagick` 安装）
- **可选：`ffmpeg`**（仅 `extract-frame` 本地正片补帧使用；未找到视频时自动跳过）

### 2. 安装插件

将本仓库克隆至 Antigravity 全局插件目录（推荐，所有工作区生效）或当前项目的 `.agents/plugins/` 目录：

```bash
# 全局安装（推荐）
git clone https://github.com/CaiJichang212/douban-character-kit.git ~/.gemini/config/plugins/douban-character-kit

# 安装 Python 依赖
pip3 install requests beautifulsoup4

# （可选）创建短命令软链接，方便命令行直接调用
mkdir -p ~/.local/bin
ln -sf ~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor-character-photos ~/.local/bin/actor-character-photos
```

### 3. 在 Antigravity 中直接对话启动

打开 Antigravity 对话框，直接用自然语言触发 `actor-character-photos` 技能：

- **剧照库全流程构建**：
  > 「从豆瓣条目 `26826330` 抓取演职员表与剧照，筛选每人最多 4 张代表图并生成无损拼图」
- **中文官方横/竖版海报下载**：
  > 「下载豆瓣条目 `26826330` 的横版和竖版中文官方海报（点击查看大图下载 JPG 原图）」
- **双轨并行一键筹备素材**：
  > 「同步抓取豆瓣条目 `26826330` 的演员-角色剧照拼图和中文官方横/竖版海报，输出到 `0背景资料`」
- **本地正片补帧重拼**：
  > 「用本地正片视频为缺少清晰正脸的角色在 `00:08:54` 补抽一帧并重新拼接无损大图」

### 4. 命令行最小示例（CLI Quick Start）

```bash
TOOL=~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor_photos.py

# 1) 轨道 A：并发抓取已标注演员剧照并生成 24 张/页去重联系表
python3 "$TOOL" fetch --subject-id 26826330 --out "./演员剧照" \
  --cast-only --only-labeled --detail-workers 4 --with-sheets --max-per-sheet 24 --json

# 2) 视觉筛选产出 keep.json 后，一键备份、清理、无损拼图与 RMSE 像素校验
python3 "$TOOL" prune --dir "./演员剧照" --keep "./演员剧照/keep.json" --subject-id 26826330 --json

# 3) 轨道 B：复用 Cookie 免登录 5-10s 扫描海报并生成中文候选联系表
python3 "$TOOL" posters-scan --subject-id 26826330 --out "./海报" \
  --cookie-cache "./演员剧照/.douban_session.json" --json

# 4) 浏览器「查看大图」Alt+Click 下载后，魔数/方向/分辨率强校验并归档
python3 "$TOOL" posters-archive --scan-json "./海报/_海报候选/posters_candidates.json" \
  --downloads "/path/to/p2729586089.jpg,/path/to/p2696115160.jpg" --out "./海报" --clean-temp --json
```

---

## 🛠️ CLI 工具链与目录结构

<details>
<summary><strong>点击展开：全量 9 个 CLI 子命令速览</strong></summary>

| 子命令 | 所属轨道 | 核心功能说明 |
| :--- | :--- | :--- |
| `inspect` | 剧照轨 | 轻量探测豆瓣条目演职员表（默认 `--cast-only`）、剧照总数与游客可见性 |
| `fetch` | 剧照轨 | 自动解 PoW、按演员/已标注过滤、详情页与 CDN 并发抓取、断点续传、自动生成去重分页联系表 |
| `sheets` | 剧照轨 | 独立生成低体积去重分页联系表（默认 260px / JPEG 75 / 24 张每页），供人工或视觉子代理筛选 |
| `prune` | 剧照轨 | 整目录备份 → 删除冗余 → 无损 PNG 拼图 → 更新清单与 README → 内置 SHA-256 + RMSE 零误差校验 |
| `compose` | 剧照轨 | 单角色或全量局部无损重拼并执行 RMSE 校验（用于人工补图或调序后） |
| `extract-frame` | 剧照轨 | 从本地正片使用 `ffmpeg` 无损抽帧补入角色目录，支持 `--recompose` 自动重拼（无视频静默跳过） |
| `verify` | 剧照轨 | 独立校验各角色保留数、图片魔数、SHA-256 与拼图首图 `RMSE = 0 (0)` |
| `posters-scan` | 海报轨 | 免登录全页扫描海报（`type=R`），自动分横/竖/方、拉取真实大图尺寸、标注 `汉化/饭制/蓝光` 风险并生成候选联系表 |
| `posters-archive` | 海报轨 | 强校验「查看大图」下载的原图文件（真 `JPEG` 魔数、方向、分辨率 ≥ 400px），规范命名归档并写出 `_海报清单.csv` |

</details>

<details>
<summary><strong>点击展开：仓库目录结构</strong></summary>

```text
douban-character-kit/
├── LICENSE                                         # 非商用开源协议（个人学习/研究免费，商用需授权）
├── plugin.json                                     # Antigravity 插件清单（v1.5.0）
├── assets/
│   ├── logo.svg                                    # 插件矢量图标
│   └── showcase.png                                # 脱敏联系表 → 无损 2×2 人物拼图效果对比图
├── skills/actor-character-photos/
│   ├── SKILL.md                                    # v3 双轨并行工作流 SOP 与全量 CLI 参数速查
│   ├── references/
│   │   ├── selection-rubric.md                     # 剧照常规锚点配比、keep.json 规范与四类“伪中文”海报排雷清单
│   │   └── error-playbook.md                       # 实战异常处理与性能复盘手册（《疾风劲草》《第二个信号》《洛基 第一季》）
│   └── scripts/
│       ├── actor-character-photos                  # 短命令 CLI 启动包装脚本
│       ├── actor_photos.py                         # 统一 CLI 入口（9 个子命令）
│       ├── douban_client.py                        # 公共网络客户端（PoW、Cookie 缓存、Fail-Fast、令牌桶、Cast-only、cn_name）
│       ├── stills_pipeline.py                      # 剧照抓取、去重分页联系表、备份/清理/无损拼图/RMSE 校验与补帧
│       └── posters_pipeline.py                     # 免登录海报全页扫描、风险预警联系表与本地 JPEG 归档校验
└── tests/
    └── test_douban_kit.py                          # 离线单元测试套件（8 项核心用例，无需联网）
```

</details>

---

## 📈 版本演进

| 版本 | 核心里程碑 |
| :--- | :--- |
| **`v1.5.0`** | **v3 双轨模块化架构升级**：拆分为 `douban_client` / `stills_pipeline` / `posters_pipeline` 三大模块；新增中文官方横/竖版海报扫描（`posters-scan`）与校验归档（`posters-archive`）；新增 `--cast-only` 防制片人覆写、`cn_name` 连字符与中间字母修复、配音与嵌套括号解析、`--detail-workers 4` 受控并发、24 张/页去重分页联系表及 8 项离线单元测试。 |
| **`v1.0`** | **剧照高性能流水线奠基**：实现 SHA-512 PoW 自动求解与 Cookie 缓存、无网沙箱 Fail-Fast（退出码 `2`）、SHA-256 去重联系表、`prune` 一键备份/清理/原分辨率无损 PNG 拼图、`magick compare` RMSE 零误差校验及 `ffmpeg` 本地正片补帧。 |

---

## 🤝 参与贡献与本地测试

欢迎提交 Issue 反馈豆瓣页面改版或边缘解析案例，也欢迎通过 Pull Request 贡献新的筛选策略与测试用例。

运行离线单元测试套件（验证译名与角色解析、Cast-only 防覆写、去重分页联系表、海报方向/风险标及归档校验）：

```bash
python3 -m unittest discover -s tests -v
```

> **配对推荐**：本插件可与同系列端到端影视解说插件 [**NarratoAI Film & TV Narration**](https://github.com/CaiJichang212/film-tv-narration) 配合使用——先用 `douban-character-kit` 快速建立演员-角色剧照锚点与中文海报库，再投入影视解说管线显著提升多角色识别与台词归属准确率。

如果这个项目对你的影视解说或拉片工作流有帮助，欢迎点一颗 **Star ⭐** 支持持续迭代！

[![Star History Chart](https://api.star-history.com/svg?repos=CaiJichang212/douban-character-kit&type=Date)](https://star-history.com/#CaiJichang212/douban-character-kit&Date)

---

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
