<div align="center">
  <img src="assets/logo.svg" alt="Douban Character Kit Logo" width="108" />
  <h1>Douban Character Kit</h1>
  <p>
    <strong>High-Performance Multi-Season Douban Stills, Official Posters &amp; Wallpapers, and Local Video Frame Extraction Engine</strong>
  </p>
  <p>
    <em>Built for film narration, shot-by-shot analysis, and multi-season character attribution — Verified Search, Cross-Season Reuse, CDN Direct Download (8.4× Faster), Subtitle/Audio-Aligned Frame Sweeping, and Lossless PNG Collages (RMSE = 0).</em>
  </p>

  <p>
    <a href="./README.md">中文</a> | <strong>English</strong>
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
    <a href="#features">Key Features</a> •
    <a href="#showcase">Showcase</a> •
    <a href="#architecture">Architecture</a> •
    <a href="#benchmarks">Benchmarks</a> •
    <a href="#quick-start">Quick Start</a> •
    <a href="#cli-reference">CLI Reference</a> •
    <a href="#license">License</a>
  </p>
</div>

---

> **One-Liner**: End-to-end multi-season media preparation — start with **Phase 0 verified subject `search` & cross-season `reuse-season`**, then fan out across three tracks: **actor-character stills** (`--by-personage` list filtering / `--from-browser-json` bridge → auto-paged contact sheets → lossless `RMSE = 0` PNG collages), **CN/overseas official posters & `type=W` wallpapers** (`posters-scan` → `posters-download` CDN `l/public` direct download at `0.72s/img`), and **batch subtitle/audio-aligned local video frame sweeping** (`extract-frames-batch`).

<a id="features"></a>
## ✨ Key Features (v1.6.0)

- **🔍 Phase 0 Subject Verification & Cross-Season Reuse**: New `search` subcommand queries Douban's official `subject_suggest` API (with `--year` filtering) to eliminate hallucinated subject IDs and "fake 403 / real 404" traps; `reuse-season` inherits prior-season character folders and universal map/sigil wallpapers, normalizes `01_`..`04_` filename order prefixes, and outputs exact gap lists (`reused_full`, `reused_shortfall`, `missing_targets`).
- **🎭 Personage-Filtered Stills + Role-Map + Anti-Gate Bridge**:
  - `fetch --by-personage` uses Douban's native `appeared_personage_ids` list parameter, slashing 2,500+ detail-page storms down to ~14 list requests (**>99% reduction**). Paired with a **5-consecutive-403 circuit breaker** and 5 granular Fail-Fast exit codes (`0` OK, `1` Error, `2` Sandbox offline, `3` HTTP 404, `4` `sec.douban.com/b` login/IP gate).
  - On exit code `4`, switch with **0 retries** to the compliant `--from-browser-json` bridge (logged-in browser exports list JSON; Python downloads from `img*.doubanio.com` CDN at full speed). `--role-map` parses local Markdown/CSV/JSON character tables so Western TV casts missing `(饰 XXX)` never collapse into `_非角色/`.
- **🧧 Unified Posters & Wallpapers + CDN `l/public` Fast-Path**:
  - `posters-scan --media-type RW --region-mode auto --top 72` scans both posters (`R`) and wallpapers (`W`) in one shared session, automatically expanding to top-liked overseas official key art when CN candidates are empty while flagging fake-CN / fan-sub / doodle / Blu-ray box traps.
  - New `posters-download` fetches `l/public` concurrently from CDN (**`0.72s/img`**, **`8.4×` faster** than browser `Alt+Click`), validating true `JPEG` (`FF D8 FF`) magic bytes and `--min-long-edge 1000`, outputting `needs_raw_fallback` only for items requiring browser `Alt+Click` `raw/public`.
- **🎞️ Batch Subtitle/Audio-Aligned Local Video Frame Sweeping (`extract-frames-batch`)**:
  - Zero third-party Python dependencies (pure stdlib + `ffmpeg`/`ffprobe` + ImageMagick). Auto-pairs multi-episode videos (`S03E05`/`E05`/`第05集`) with `.ass`/`.srt`, parses `.ass` `[Character]` markers, auto-corrects `23.976→25fps` drift and intro/cut offsets (`--audio-align` 300–3400Hz voice envelope cross-correlation), sweeps every `--sweep-step 4`s avoiding hardcoded subtitles (`--avoid-subs`), and builds `_联系表_补帧/` sheets — lifting first-pass hit rates from `3.1%` to **`>90%`**.
- **🖼️ Lossless PNG Collages & Backward-Compatible `RMSE = 0` QA**:
  - `prune` / `reuse-season` apply `01_`..`04_` prefixes so lexicographical order always equals anchor order; `verify` also reads `keep.json` order for legacy unprefixed folders (`59/59` `RMSE = 0` with zero file edits); `compose --reconcile-manifest` syncs manual edits back to `keep.json` and `_抓取清单.csv`. Zero `PIL` dependency throughout.

---

<a id="showcase"></a>
## 🖼️ Showcase

<div align="center">
  <img src="assets/showcase.png" alt="Auto-Paged Contact Sheet to Lossless 2x2 PNG Collage Comparison" width="100%" />
</div>

---

<a id="architecture"></a>
## 🏗️ v4 Multi-Season Architecture

```mermaid
flowchart LR
    P0["Phase 0: search + reuse-season\nSubject Check + Reuse + Gap Diff"] --> TA["Track A: Stills\nfetch --by-personage / --from-browser-json\n+ --role-map + Paged Sheets"]
    P0 --> TB["Track B: Posters & Wallpapers\nposters-scan (R+W, region-mode auto)\n+ posters-download (CDN 0.72s/img)"]
    TA --> TC["Track C: Local Video Frames\nextract-frames-batch\nFPS/Audio Align + Dense Sweep"]
    TA --> M["Visual Filter -> prune / compose / verify\n01_..04_ Order + RMSE = 0"]
    TC --> M
    TB --> D["Official Posters & Wallpapers + CSV"]
```

---

<a id="benchmarks"></a>
## ⚡ Benchmarks (*Game of Thrones* S2 & S3 Production Post-Mortems)

Measured across five real-world runs including *Game of Thrones* Season 2 (`6558062`, `54m 09s` wall / `37m 35s` active) and Season 3 (`10590706`, `65m 08s` wall / `59m 44s` active) (see [`references/error-playbook.md`](./skills/actor-character-photos/references/error-playbook.md)):

| Scenario | Legacy / v1.5.0 Production Bottleneck (S2 & S3) | `douban-character-kit` v1.6.0 |
| :--- | :--- | :--- |
| **End-to-End Season Active Time** | S2 active **`37m 35s`** (`54m 09s` wall); S3 active **`59m 44s`** (`65m 08s` wall) | **S2: `10–13 min` (-68% to -73%)**; **S3: `9–12 min` CLI (-80% to -85%) / `14–18 min` browser-JSON** |
| **Large Series Stills & 403 Ban** | S2 hit IP 403 at `[226/2508]` detail pages; S3 serial browser scan took `26m 54s` | `fetch --by-personage` (**2,508 → ~14 requests, >99% drop**) + 403 circuit breaker + `--from-browser-json` |
| **Poster / Wallpaper Downloads** | S2 browser `Alt+Click` 32 files took `193s` (**`6.03s/img`**); CN filter dropped 99% US posters | `posters-scan --media-type RW --region-mode auto` + `posters-download` CDN (**`0.72s/img`**, **`8.4×` faster**) |
| **Local Video Frame Extraction** | S2 naive timestamp sampling missed **31/32 (`3.1%` hit)**; S3 `25fps` drifted `-415.9s` (`9m 57s` scripting) | `extract-frames-batch --fps-scale auto --audio-align --sweep-step 4 --avoid-subs` → **`>90%` hit in 1–2 min** |
| **Subject ID & 404/403 Handling** | S3 wrong ID `10463024` (404 disguised as `sec.douban.com/b` 403) wasted **`12m 08s`** | `search` verification + exit `3` (404) / `4` (gate) **0-retry Fail-Fast (`< 10s`)** |
| **Cross-Season Reuse & `verify`** | `11/15` (S2) & `14/42` (S3) reused collages false-failed `RMSE`; `PIL` import errors | `reuse-season` + `01_..04_` prefix + `keep.json`-aware `verify` (**`59/59` pass**) + zero `PIL` |

---

<a id="quick-start"></a>
## 🚀 Quick Start

### 1. Prerequisites

- **Python 3.9+** with `requests` and `beautifulsoup4` (**zero `Pillow/PIL` dependency**)
- **ImageMagick** (`montage`, `magick` / `compare` — macOS: `brew install imagemagick`)
- **Optional: `ffmpeg` & `ffprobe`** (for `extract-frames-batch` / `extract-frame`; safely skipped if unavailable)

### 2. Installation

```bash
# Global install (recommended)
git clone https://github.com/CaiJichang212/douban-character-kit.git ~/.gemini/config/plugins/douban-character-kit

# Install Python dependencies
pip3 install requests beautifulsoup4

# (Optional) Create a short CLI symlink
mkdir -p ~/.local/bin
ln -sf ~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor-character-photos ~/.local/bin/actor-character-photos
```

### 3. Minimal CLI Example (v4 Multi-Season Workflow)

```bash
TOOL=~/.gemini/config/plugins/douban-character-kit/skills/actor-character-photos/scripts/actor_photos.py

# Phase 0-1) Verify exact Douban subject-id (never guess)
python3 "$TOOL" search --query "权力的游戏 第三季" --year 2013 --json

# Phase 0-2) Reuse prior-season character folders & universal wallpapers, compute gap list
python3 "$TOOL" reuse-season \
  --from-season "./S2/stills" --from-season "./S1/stills" \
  --to-dir "./S3/stills" --character-doc "./S3/characters.md" \
  --copy-universal-wallpapers --posters-from "./S2/posters" --posters-to "./S3/posters" --json

# Track A) Personage-filtered fetch (>99% fewer requests) + role-map + paged sheets
python3 "$TOOL" fetch --subject-id 10590706 --out "./S3/stills" \
  --by-personage --actors "娜塔莉·伊曼纽尔,黛安娜·里格" \
  --role-map "./S3/characters.md" --cast-only --only-labeled --with-sheets --json

# Track B-1) Unified Poster (R) + Wallpaper (W) scan with auto overseas fallback
python3 "$TOOL" posters-scan --subject-id 10590706 --out "./S3/posters" \
  --media-type RW --region-mode auto --top 72 --json

# Track B-2) Direct CDN l/public download (0.72s/img, FFD8FF & >=1000px verified)
python3 "$TOOL" posters-download --selection "./S3/posters/selection.json" \
  --out "./S3/posters" --min-long-edge 1000 --json

# Track C) Batch multi-episode subtitle/audio-aligned frame sweeping
python3 "$TOOL" extract-frames-batch --video-dir "./S3_videos" --sub-dir "./S3_subs" \
  --out "./S3/stills" --actors-json "./missing_actors.json" \
  --fps-scale auto --audio-align --sweep-step 4 --avoid-subs --with-sheets --json

# Final QA) Atomic prune, lossless 2x2 PNG collages, and RMSE=0 verification
python3 "$TOOL" prune --dir "./S3/stills" --keep "./S3/stills/keep.json" --subject-id 10590706 --json
python3 "$TOOL" verify --dir "./S3/stills" --json
```

---

<a id="cli-reference"></a>
## 🛠️ CLI Reference & Project Structure

<details>
<summary><strong>Expand: All 13 CLI Subcommands</strong></summary>

| Subcommand | Phase / Track | Description |
| :--- | :--- | :--- |
| `search` | Phase 0 | Verify Douban `subject-id` via official `subject_suggest` API with `--year` filtering |
| `reuse-season` | Phase 0 | Inherit prior-season character folders & universal wallpapers, apply `01_`..`04_` prefixes, diff missing actors |
| `inspect` | Track A | Probe Cast list (`--cast-only`, `--role-map`), total stills count, and guest visibility |
| `fetch` | Track A | `--by-personage` list filter, `--from-browser-json` bridge, `--role-map`, 403 circuit breaker, paged sheets |
| `sheets` | Track A | Standalone SHA-256 deduplicated & auto-paged contact sheets (24/page) with `--include-non-role` |
| `prune` | Track A | Backup → prune → `01_`..`04_` prefix → lossless 2×2 PNG collage → `RMSE = 0` verify (`--incremental`) |
| `compose` | Track A | Partial or full lossless re-composition with `--reconcile-manifest` to sync `keep.json` & CSV |
| `verify` | Track A | Validate counts, magic bytes, SHA-256, and `RMSE = 0 (0)` (backward-compatible with legacy `keep.json`) |
| `posters-scan` | Track B | Unified `--media-type R\|W\|RW` scan, `--region-mode auto` overseas expansion, `--from-browser-json` bridge |
| `posters-download` | Track B | Concurrent CDN `l/public` download (`0.72s/img`), `FFD8FF` & `--min-long-edge 1000` gate, `needs_raw_fallback` |
| `posters-archive` | Track B | Strict validation (`JPEG` magic, orientation, resolution) & custom `--category` archiving for `Alt+Click` downloads |
| `extract-frames-batch` | Track C | Multi-episode video/sub pairing, `23.976→25fps` & audio cross-correlation alignment, `--avoid-subs` dense sweep |
| `extract-frame` | Track C | Single-actor lossless `ffmpeg` frame extraction with optional `--sweep` and `--recompose` |

</details>

<details>
<summary><strong>Expand: Repository Structure</strong></summary>

```text
douban-character-kit/
├── LICENSE                                         # Non-Commercial Open-Source License (v1.0)
├── plugin.json                                     # Antigravity plugin manifest (v1.6.0)
├── assets/
│   ├── logo.svg                                    # Vector logo
│   └── showcase.png                                # Anonymized contact sheet → 2×2 collage showcase
├── skills/actor-character-photos/
│   ├── SKILL.md                                    # v4 multi-season SOP, exit codes, Swarm rules & 13-command reference
│   ├── references/
│   │   ├── selection-rubric.md                     # Stills anchor rubric, CN/overseas posters & wallpapers, local frame QA
│   │   └── error-playbook.md                       # 5-run production post-mortems (incl. GoT S2/S3 9 patterns)
│   └── scripts/
│       ├── actor-character-photos                  # Short CLI wrapper script
│       ├── actor_photos.py                         # Unified CLI entrypoint (13 subcommands + 5 exit codes)
│       ├── douban_client.py                        # Shared HTTP/PoW/404/Gate/403-breaker/search/role-map/stdlib dims
│       ├── stills_pipeline.py                      # by-personage / browser-json fetch, reuse-season, prune/compose/verify
│       ├── posters_pipeline.py                     # Unified R+W scan, region-mode auto, CDN posters-download & archive
│       └── video_frames.py                         # Multi-episode pairing, FPS/audio alignment & dense sweep (zero PIL)
└── tests/
    └── test_douban_kit.py                          # Comprehensive offline unit test suite (zero network required)
```

</details>

---

## 🤝 Contributing & Testing

Run the offline unit test suite locally:

```bash
python3 -m unittest discover -s tests -v
```

> **Companion Plugin**: Works seamlessly with [**NarratoAI Film & TV Narration**](https://github.com/CaiJichang212/film-tv-narration) — build lossless actor-character reference collages and official poster/wallpaper libraries with `douban-character-kit` first, then feed them into your narration pipeline for accurate multi-character recognition.

If this project helps your film analysis or narration workflow, please consider giving it a **Star ⭐**!

[![Star History Chart](https://api.star-history.com/svg?repos=CaiJichang212/douban-character-kit&type=Date)](https://star-history.com/#CaiJichang212/douban-character-kit&Date)

---

<a id="license"></a>
## 📄 License

This project is released under the [**Douban Character Kit Non-Commercial License (v1.0)**](./LICENSE):

- ✅ **Permitted**: Personal learning, academic research, non-profit film/TV analysis workflows, modification, and non-commercial redistribution (with copyright notice preserved).
- ❌ **Restricted**: Commercial use without prior written authorization (including commercial SaaS/API hosting, paid products/courses, or paid agency pipelines).
- 📩 For commercial licensing inquiries, please open an issue at [GitHub Issues](https://github.com/CaiJichang212/douban-character-kit/issues).
