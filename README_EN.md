<div align="center">
  <img src="assets/logo.svg" alt="Douban Character Kit Logo" width="108" />
  <h1>Douban Character Kit</h1>
  <p>
    <strong>High-Performance Dual-Track Douban Actor-Character Stills &amp; Official Chinese Poster Toolkit</strong>
  </p>
  <p>
    <em>Built for film narration, shot-by-shot analysis, and dialogue-to-character attribution — Cast-Only Parsing, Auto-Paged Contact Sheets, Lossless PNG Collages (RMSE = 0), and Decoupled Poster Archiving.</em>
  </p>

  <p>
    <a href="./README.md">中文</a> | <strong>English</strong>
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
    <a href="#-key-features">Key Features</a> •
    <a href="#-showcase">Showcase</a> •
    <a href="#-dual-track-architecture">Architecture</a> •
    <a href="#-benchmarks">Benchmarks</a> •
    <a href="#-quick-start">Quick Start</a> •
    <a href="#-cli-reference--project-structure">CLI Reference</a> •
    <a href="#-license">License</a>
  </p>
</div>

---

> **One-Liner**: Give it a Douban `subject-id` and run two parallel tracks — building a **high-recognition actor-character stills library** (concurrent fetch → SHA-256 deduplicated & auto-paged contact sheets → parallel visual anchor selection → original-resolution lossless PNG collages verified at `RMSE = 0` → optional `ffmpeg` frame extraction) alongside **official horizontal & vertical Chinese poster scanning, fake-Chinese risk filtering, native JPG downloading, and strict local archiving**.

## ✨ Key Features

- **🎭 Cast-Only Actor & Role Parsing**: Defaults to `--cast-only`, parsing exclusively from the "Cast" section with non-empty role protection so lead actors who also serve as executive producers are never overwritten into `_非角色`. Supports voice roles (`配 ...`), nested `(uncredited)` parentheses, and hyphenated/initialed transliterations (`古古·姆巴塔-劳`, `理查德·E·格兰特`, `T·瑞安·莫尼`).
- **⚡ Controlled Concurrency, Auto PoW Solver & Session Sharing**: Automatically solves Douban's SHA-512 Proof-of-Work challenge (`sec.douban.com/c`) and caches cookies for 6 hours (`.douban_session.json`), shared across `fetch` and `posters-scan`. Uses `--detail-workers 4` with a global token bucket + dynamic backoff, a separate CDN image thread pool, and **1-second Fail-Fast (exit code `2`)** in offline sandboxes.
- **🗂️ SHA-256 Deduplication & 24/Page Auto-Paged Contact Sheets**: Collapses byte-identical duplicate uploads and automatically splits large actor folders into `_p1.jpg`, `_p2.jpg` (24 thumbnails/page), preventing 100–200+ still lead roles from turning into unreadable mega-sheets and keeping parallel vision subagent batches cleanly bounded (`≤ 6–8` sheets per worker).
- **🖼️ Lossless Original-Resolution PNG Collages + Automated `RMSE = 0` Verification**: `prune` executes a single atomic loop — full backup & file-count verification → redundant cleanup → `montage -gravity NorthWest -tile 2x -geometry +12+12` (zero downscaling) → manifest & README update → automated SHA-256 & `magick compare -metric RMSE = 0 (0)` pixel-exact check → compact `_总览预览.jpg` overview.
- **🎞️ Optional `ffmpeg` Local Episode Frame Extraction**: When a character lacks clean neutral close-ups (automatically flagged with `⚠️ 缺常规清晰锚点`), `extract-frame --recompose` extracts a lossless frame from local video and re-composes the collage; exits cleanly (`0`) if no video is present.
- **🧧 Decoupled Official Chinese Poster Engine**:
  - `posters-scan` scans all poster pages (`type=R`) without login in 5–10s, classifies `horizontal` / `vertical` / `square` (aspect ratio `≥ 1.15`), fetches true high-res dimensions, and flags `[!汉化/饭制/蓝光]` risks to eliminate 4 common "fake Chinese" traps (mislabeled foreign posters, fan-translated watermarks, fan-made edits, and Blu-ray box photos).
  - Browser automation never browses pages — it jumps straight to visually locked `photo_id`s and triggers native JPG downloads via `Alt+Click` on "查看大图", followed by `posters-archive` enforcing true `JPEG` magic bytes, orientation, and resolution (`≥ 400px`).

---

## 🖼️ Showcase

<div align="center">
  <img src="assets/showcase.png" alt="Auto-Paged Contact Sheet to Lossless 2x2 PNG Collage Comparison" width="100%" />
</div>

---

## 🏗️ Dual-Track Architecture

Track A (Stills) and Track B (Posters) launch in parallel on Turn 1 and share `.douban_session.json`, decoupling heavy browsing from browser agents and keeping main conversation context lean:

```mermaid
flowchart TD
    IN["Input: Douban subject-id & Output Dir"] --> A1
    IN --> B1

    subgraph TA ["Track A: Actor-Character Stills"]
        A1["A1. inspect / fetch<br/>Cast-only parsing + Concurrent fetch + 24/page dedup sheets"] --> A2["A2. Parallel Visual Selection<br/>Vision subagents (≤6-8 sheets/batch) output keep.json"]
        A2 --> A3["A3. prune Atomic Loop<br/>Backup → Prune → Lossless 2x2 PNG → RMSE=0 Verify"]
        A3 -.->|Missing neutral close-up| A4["A4. Optional extract-frame / compose<br/>ffmpeg frame extraction & local re-compose"]
    end

    subgraph TB ["Track B: Official Chinese Posters"]
        B1["B1. posters-scan (5-10s, No Login)<br/>Full scan + Aspect tiering + Fake-CN risk flags"] --> B2["B2. 1-Turn Visual Filtering<br/>Verify authentic CN title & official quality, lock photo_id"]
        B2 --> B3["B3. Direct Browser Download<br/>Check login → Alt+Click View Original JPG"]
        B3 --> B4["B4. posters-archive Verification<br/>True JPEG magic + Orientation/Dims + _海报清单.csv"]
    end

    A1 -.->|Share .douban_session.json| B1
    A3 --> OUT["Deliverables: Lossless Character Collages + HD CN Posters + Audit Report"]
    B4 --> OUT
```

---

## ⚡ Benchmarks

Real-world improvements distilled from production runs across *The Wind Blows*, *Signal*, and *Loki Season 1* (see [`references/error-playbook.md`](./skills/actor-character-photos/references/error-playbook.md)):

| Scenario | Legacy / Manual Pain Point | `douban-character-kit` v1.5.0 |
| :--- | :--- | :--- |
| **900-Still Series Detail Fetch** | Serial fetching took **9m 14s** | `--detail-workers 4` + token bucket backoff → **2–3 min** |
| **CN Poster Discovery & Download** | Browser pagination took **23m 27s** & 125k tokens | `posters-scan` in **5–10s** + 1-turn ID lock + `Alt+Click` |
| **219-Still Lead Actor Sheet** | Unreadable mega-sheet | SHA-256 dedup + **24/page** auto-pagination (`_p1`/`_p2`) |
| **Lead Actor Also Credited as Producer** | Empty producer role overwrote cast role (221 misfiled) | `--cast-only` + non-empty protection + `celebrity_id` key (**0 misfiled**) |
| **Offline Sandbox Execution** | 24s futile backoff retries & async race | **< 1s Fail-Fast** with exit code `2` |
| **Lossless & Format QA** | Manual checks missed `.webp` spoofs or scaling | Automated `RMSE = 0 (0)` & true `JPEG` magic verification |

---

## 🚀 Quick Start

### 1. Prerequisites

- **Python 3.9+** with `requests` and `beautifulsoup4`
- **ImageMagick** (`montage`, `magick` / `compare` — on macOS: `brew install imagemagick`)
- **Optional: `ffmpeg`** (only for `extract-frame`; safely skipped if unavailable)

### 2. Installation

Clone into the Antigravity global plugins directory (recommended) or a project's `.agents/plugins/` directory:

```bash
# Global install (recommended)
git clone https://github.com/CaiJichang212/douban-character-kit.git ~/.gemini/config/plugins/douban-character-kit

# Install Python dependencies
pip3 install requests beautifulsoup4

# (Optional) Create a short CLI symlink
mkdir -p ~/.local/bin
ln -sf ~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor-character-photos ~/.local/bin/actor-character-photos
```

### 3. Minimal CLI Example

```bash
TOOL=~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor_photos.py

# 1) Track A: Fetch labeled cast stills & build 24/page dedup contact sheets
python3 "$TOOL" fetch --subject-id 26826330 --out "./stills" \
  --cast-only --only-labeled --detail-workers 4 --with-sheets --max-per-sheet 24 --json

# 2) After visual selection writes keep.json, run atomic backup + prune + lossless collage + RMSE verify
python3 "$TOOL" prune --dir "./stills" --keep "./stills/keep.json" --subject-id 26826330 --json

# 3) Track B: Reuse PoW cookie cache to scan all posters in 5-10s
python3 "$TOOL" posters-scan --subject-id 26826330 --out "./posters" \
  --cookie-cache "./stills/.douban_session.json" --json

# 4) Verify magic bytes, orientation, and resolution & archive downloaded original JPGs
python3 "$TOOL" posters-archive --scan-json "./posters/_海报候选/posters_candidates.json" \
  --downloads "/path/to/p2729586089.jpg,/path/to/p2696115160.jpg" --out "./posters" --clean-temp --json
```

---

## 🛠️ CLI Reference & Project Structure

<details>
<summary><strong>Expand: All 9 CLI Subcommands</strong></summary>

| Subcommand | Track | Description |
| :--- | :--- | :--- |
| `inspect` | Stills | Lightweight probe of Cast list (`--cast-only`), total stills count, and guest visibility |
| `fetch` | Stills | PoW solver, actor/labeled filters, concurrent detail & CDN downloads, resume, auto-paged sheets |
| `sheets` | Stills | Standalone SHA-256 deduplicated & auto-paged contact sheets (default 260px, JPEG 75, 24/page) |
| `prune` | Stills | Backup → prune → lossless 2×2 PNG collage → manifest/README update → SHA-256 & `RMSE = 0` verify |
| `compose` | Stills | Partial or full lossless re-composition with RMSE verification after manual additions |
| `extract-frame` | Stills | Lossless `ffmpeg` frame extraction from local video with optional `--recompose` |
| `verify` | Stills | Standalone validation of counts, image magic bytes, SHA-256, and `RMSE = 0 (0)` |
| `posters-scan` | Posters | No-login full poster scan, orientation tiering, real high-res dims, and fake-CN risk flags |
| `posters-archive` | Posters | Strict validation (`JPEG` magic, orientation, `≥ 400px`) and standardized archiving + CSV manifest |

</details>

<details>
<summary><strong>Expand: Repository Structure</strong></summary>

```text
douban-character-kit/
├── LICENSE                                         # Non-Commercial Open-Source License (v1.0)
├── plugin.json                                     # Antigravity plugin manifest (v1.5.0)
├── assets/
│   ├── logo.svg                                    # Vector logo
│   └── showcase.png                                # Anonymized contact sheet → 2×2 collage showcase
├── skills/actor-character-photos/
│   ├── SKILL.md                                    # v3 dual-track SOP & full CLI parameter reference
│   ├── references/
│   │   ├── selection-rubric.md                     # Stills anchor rubric, keep.json schema & fake-CN poster checklist
│   │   └── error-playbook.md                       # Production post-mortems & error handling playbook
│   └── scripts/
│       ├── actor-character-photos                  # Short CLI wrapper script
│       ├── actor_photos.py                         # Unified CLI entrypoint (9 subcommands)
│       ├── douban_client.py                        # Shared HTTP/PoW/Cookie/Fail-Fast/Cast-only/cn_name module
│       ├── stills_pipeline.py                      # Stills fetch, auto-paged sheets, prune/compose/RMSE & ffmpeg
│       └── posters_pipeline.py                     # No-login poster scan, risk-flagged sheets & JPEG archive
└── tests/
    └── test_douban_kit.py                          # Offline unit test suite (8 test cases, zero network required)
```

</details>

---

## 🤝 Contributing & Testing

Run the offline unit test suite locally:

```bash
python3 -m unittest discover -s tests -v
```

> **Companion Plugin**: Works seamlessly with [**NarratoAI Film & TV Narration**](https://github.com/CaiJichang212/film-tv-narration) — build lossless actor-character reference collages and official Chinese posters with `douban-character-kit` first, then feed them into your narration pipeline for accurate multi-character recognition.

If this project helps your film analysis or narration workflow, please consider giving it a **Star ⭐**!

[![Star History Chart](https://api.star-history.com/svg?repos=CaiJichang212/douban-character-kit&type=Date)](https://star-history.com/#CaiJichang212/douban-character-kit&Date)

---

## 📄 License

This project is released under the [**Douban Character Kit Non-Commercial License (v1.0)**](./LICENSE):

- ✅ **Permitted**: Personal learning, academic research, non-profit film/TV analysis workflows, modification, and non-commercial redistribution (with copyright notice preserved).
- ❌ **Restricted**: Commercial use without prior written authorization (including commercial SaaS/API hosting, paid products/courses, or paid agency pipelines).
- 📩 For commercial licensing inquiries, please open an issue at [GitHub Issues](https://github.com/CaiJichang212/douban-character-kit/issues).
