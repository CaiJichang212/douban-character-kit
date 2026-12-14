#!/usr/bin/env python3
"""本地视频字幕解析、时间轴校准、角色窗口检索与批量抽帧管线（纯标准库 + ffmpeg/ffprobe/montage）。"""
from __future__ import annotations

import concurrent.futures
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

EXIT_OK = 0
EXIT_ERROR = 1

VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".ts", ".avi", ".m4v", ".webm", ".flv")
SUB_EXTS = (".ass", ".srt", ".ssa")


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _emit_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _safe_name(text: str) -> str:
    s = re.sub(r"\s*[/\\]\s*", "-", str(text))
    s = re.sub(r'[:*?"<>|\n\r\t]', "_", s)
    s = re.sub(r"\s+", " ", s).strip().strip(".")
    return s or "未命名"


def _pick_montage_font() -> str:
    try:
        from douban_client import pick_montage_font
        return pick_montage_font()
    except Exception:  # noqa: BLE001
        for path in (
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
            "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
            "/Library/Fonts/Arial Unicode.ttf",
        ):
            if os.path.isfile(path):
                return path
        return "Helvetica"


def _decode_subtitle_bytes(raw: bytes) -> str:
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "utf-16", "gb18030"):
        try:
            text = raw.decode(enc)
            # 防止 UTF-16 无 BOM 被误解码为大量 NUL 字符
            if enc != "utf-16" and "\x00" in text[:200]:
                continue
            return text
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _parse_srt_ts(h: str, m: str, s: str, ms: str) -> float:
    frac = int(ms) / (10 ** len(ms)) if ms else 0.0
    return int(h) * 3600.0 + int(m) * 60.0 + int(s) + frac


def _parse_ass_ts(ts: str) -> float | None:
    m = re.match(r"^\s*(\d+):(\d{1,2}):(\d{1,2})[.,](\d{1,3})\s*$", ts)
    if not m:
        return None
    h, mi, s, frac_s = m.groups()
    frac = int(frac_s) / (10 ** len(frac_s))
    return int(h) * 3600.0 + int(mi) * 60.0 + int(s) + frac


def _clean_sub_text(text: str) -> str:
    s = re.sub(r"\{[^}]*\}", "", text)
    s = re.sub(r"<[^>]+>", "", s)
    s = re.sub(r"\\[Nnh]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def parse_subtitle_file(path: str | Path) -> list[dict]:
    """解析 `.srt` / `.ass` / `.ssa` 字幕文件，自动识别 utf-8-sig / utf-8 / utf-16 / gb18030。

    返回：`[{"start": float, "end": float, "style": str, "name": str, "text": str}]`。
    """
    fp = Path(path)
    raw = fp.read_bytes()
    content = _decode_subtitle_bytes(raw)
    suffix = fp.suffix.lower()
    cues: list[dict] = []

    is_ass = suffix in (".ass", ".ssa") or ("[Events]" in content and "Dialogue:" in content)
    if is_ass:
        fields = [
            "layer", "start", "end", "style", "name",
            "marginl", "marginr", "marginv", "effect", "text",
        ]
        in_events = False
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line or line.startswith(";"):
                continue
            if line.startswith("[") and line.endswith("]"):
                in_events = line.lower() == "[events]"
                continue
            if not in_events:
                continue
            if line.lower().startswith("format:"):
                fmt_part = line.split(":", 1)[1]
                parsed_fields = [f.strip().lower() for f in fmt_part.split(",") if f.strip()]
                if parsed_fields:
                    fields = parsed_fields
                continue
            if line.lower().startswith("dialogue:"):
                body = line.split(":", 1)[1].lstrip()
                parts = body.split(",", len(fields) - 1)
                if len(parts) < len(fields):
                    continue
                row = dict(zip(fields, parts))
                start = _parse_ass_ts(row.get("start", ""))
                end = _parse_ass_ts(row.get("end", ""))
                if start is None or end is None:
                    continue
                text = _clean_sub_text(row.get("text", ""))
                cues.append({
                    "start": round(start, 3),
                    "end": round(max(end, start), 3),
                    "style": row.get("style", "").strip(),
                    "name": row.get("name", "").strip(),
                    "text": text,
                })
    else:
        ts_re = re.compile(
            r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
        )
        blocks = re.split(r"\r?\n\s*\r?\n", content.strip())
        for block in blocks:
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines:
                continue
            ts_idx = None
            ts_match = None
            for idx, ln in enumerate(lines[:3]):
                m = ts_re.search(ln)
                if m:
                    ts_idx = idx
                    ts_match = m
                    break
            if ts_match is None or ts_idx is None:
                continue
            start = _parse_srt_ts(*ts_match.groups()[:4])
            end = _parse_srt_ts(*ts_match.groups()[4:8])
            text = _clean_sub_text(" ".join(lines[ts_idx + 1:]))
            cues.append({
                "start": round(start, 3),
                "end": round(max(end, start), 3),
                "style": "",
                "name": "",
                "text": text,
            })

    cues.sort(key=lambda c: (c["start"], c["end"]))
    return cues


def extract_episode_key(filename: str) -> str | None:
    """从文件名提取规范集数键 `E01`..`E99`（兼容 S03E05 / E05 / EP05 / 第05集 / 3x05）。"""
    name = Path(str(filename or "")).name
    if not name:
        return None
    patterns = (
        r"[Ss]\d{1,2}[._\-\s]*[Ee](\d{1,3})",
        r"(?:^|[^A-Za-z0-9])[Ee][Pp]?[._\-\s]?(\d{1,3})(?:[^0-9]|$)",
        r"第\s*(\d{1,3})\s*[集话話回]",
        r"(?:^|[^0-9])\d{1,2}[xX](\d{1,3})(?:[^0-9]|$)",
    )
    for pat in patterns:
        m = re.search(pat, name)
        if m:
            num = int(m.group(1))
            if 1 <= num <= 999:
                return f"E{num:02d}"
    return None


def _iter_media_files(root: Path, exts: tuple[str, ...]) -> list[Path]:
    if not root.is_dir():
        return []
    found: list[Path] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if any(part.startswith(".") for part in p.relative_to(root).parts):
            continue
        if p.suffix.lower() in exts:
            found.append(p)
    return found


def match_episodes(
    video_dir: str | Path,
    sub_dir: str | Path | None = None,
) -> dict[str, dict]:
    """按集数键匹配本地视频与字幕文件：`{"E01": {"video": Path, "subtitle": Path | None}}`。"""
    v_root = Path(video_dir)
    s_root = Path(sub_dir) if sub_dir is not None else v_root

    videos: dict[str, Path] = {}
    for vp in _iter_media_files(v_root, VIDEO_EXTS):
        ep = extract_episode_key(vp.name)
        if ep and ep not in videos:
            videos[ep] = vp

    sub_priority = {".ass": 0, ".ssa": 1, ".srt": 2}
    subs: dict[str, Path] = {}
    for sp in _iter_media_files(s_root, SUB_EXTS):
        ep = extract_episode_key(sp.name)
        if not ep:
            continue
        prev = subs.get(ep)
        if prev is None or sub_priority.get(sp.suffix.lower(), 9) < sub_priority.get(prev.suffix.lower(), 9):
            subs[ep] = sp

    matched: dict[str, dict] = {}
    for ep in sorted(videos.keys()):
        matched[ep] = {
            "video": videos[ep],
            "subtitle": subs.get(ep),
        }
    return matched


def compute_fps_scale(video_fps: float, sub_fps: float = 23.976) -> float:
    """当视频为 25fps PAL 加速源（如 B 站压制版）而字幕为 23.976fps 时返回 `sub_fps / video_fps`，否则返回 `1.0`。"""
    if not video_fps or video_fps <= 0:
        return 1.0
    if abs(video_fps - 25.0) < 0.2:
        return sub_fps / video_fps
    return 1.0


def find_character_windows(
    cues: list[dict],
    keywords: list[str],
    window_sec: float = 60.0,
    max_windows: int = 3,
) -> list[dict]:
    """基于字幕线索检索目标角色的高概率出场时间窗。

    优先匹配 `.ass` 的 `style`/`name`（含 `Character` 或角色/演员关键词），其次匹配对白/提及聚类。
    返回：`[{"start": float, "end": float, "score": int, "source": str}]`。
    """
    kws = [k.strip().lower() for k in (keywords or []) if str(k).strip()]
    if not cues or not kws or max_windows <= 0:
        return []

    hits: list[dict] = []
    for cue in cues:
        start = float(cue.get("start", 0.0))
        end = float(cue.get("end", start))
        mid = (start + end) / 2.0
        style_l = str(cue.get("style") or "").lower()
        name_l = str(cue.get("name") or "").lower()
        text_l = str(cue.get("text") or "").lower()

        name_hit = any(k in name_l for k in kws)
        style_kw_hit = any(k in style_l for k in kws)
        text_hit = any(k in text_l for k in kws)
        char_style = "character" in style_l

        if name_hit or style_kw_hit or (char_style and text_hit):
            hits.append({
                "mid": mid,
                "start": start,
                "end": end,
                "weight": 10 if (name_hit or style_kw_hit) else 8,
                "source": "ass_character",
            })
        elif text_hit:
            hits.append({
                "mid": mid,
                "start": start,
                "end": end,
                "weight": 3,
                "source": "dialogue_mention",
            })

    if not hits:
        return []

    half = max(1.0, float(window_sec) / 2.0)
    candidates: list[dict] = []
    for h in hits:
        w_start = max(0.0, h["mid"] - half)
        w_end = w_start + float(window_sec)
        score = 0
        has_ass = False
        for other in hits:
            if w_start <= other["mid"] <= w_end:
                score += other["weight"]
                if other["source"] == "ass_character":
                    has_ass = True
        candidates.append({
            "start": round(w_start, 2),
            "end": round(w_end, 2),
            "score": int(score),
            "source": "ass_character" if has_ass else "dialogue_mention",
        })

    # 优先 `.ass` 角色注释/说话人命中，其次按得分降序、时间升序
    candidates.sort(
        key=lambda c: (1 if c["source"] == "ass_character" else 0, c["score"], -c["start"]),
        reverse=True,
    )

    picked: list[dict] = []
    overlap_limit = float(window_sec) * 0.25
    for cand in candidates:
        overlapped = False
        for p in picked:
            ov = min(cand["end"], p["end"]) - max(cand["start"], p["start"])
            if ov > overlap_limit:
                overlapped = True
                break
        if not overlapped:
            picked.append(cand)
            if len(picked) >= max_windows:
                break
    return picked


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda x: (x[0], x[1]))
    merged: list[tuple[float, float]] = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _shift_to_gap(
    t: float,
    step: float,
    sub_intervals: list[tuple[float, float]],
    lo: float,
    hi: float,
) -> float:
    # 若当前时间点本身不在字幕区间内，直接保留
    in_sub = any(s <= t <= e for s, e in sub_intervals)
    if not in_sub:
        return t

    win_lo = max(lo, t - step / 2.0)
    win_hi = min(hi, t + step / 2.0)
    if win_hi <= win_lo:
        return t

    # 计算 [win_lo, win_hi] 内的无字幕空隙
    gaps: list[tuple[float, float]] = []
    cursor = win_lo
    for s, e in sub_intervals:
        if e <= win_lo:
            continue
        if s >= win_hi:
            break
        if s > cursor:
            gaps.append((cursor, min(s, win_hi)))
        cursor = max(cursor, e)
    if cursor < win_hi:
        gaps.append((cursor, win_hi))

    if not gaps:
        return t

    # 选择中点距 t 最近的无字幕空隙中点
    best_mid = min(((gs + ge) / 2.0 for gs, ge in gaps), key=lambda m: abs(m - t))
    return best_mid


def pick_sweep_timestamps(
    start: float,
    end: float,
    step: float = 4.0,
    cues: list[dict] | None = None,
    avoid_subs: bool = False,
    max_points: int = 24,
    duration: float | None = None,
) -> list[float]:
    """在 `[start, end]` 内生成密集扫描抽帧时间点；支持避开字幕区间与片长安全钳制。"""
    if max_points <= 0:
        return []
    lo_bound = 1.0 if (duration is not None and duration > 2.0) else 0.0
    hi_bound = (duration - 1.0) if (duration is not None and duration > 2.0) else max(start, end)

    s = max(lo_bound, float(start))
    e = min(hi_bound, float(end)) if duration is not None else float(end)
    if e < s:
        if duration is not None and duration > 2.0:
            clamped = min(max(float(start), lo_bound), hi_bound)
            return [round(clamped, 2)]
        return []

    eff_step = max(0.25, float(step))
    span = e - s
    if span == 0:
        raw_pts = [s]
    else:
        n_steps = int(math.floor(span / eff_step)) + 1
        if n_steps <= max_points:
            raw_pts = [s + i * eff_step for i in range(n_steps)]
        else:
            stride = span / max(1, max_points - 1)
            raw_pts = [s + i * stride for i in range(max_points)]

    sub_intervals: list[tuple[float, float]] = []
    if avoid_subs and cues:
        pad = eff_step
        sub_intervals = _merge_intervals([
            (float(c["start"]), float(c["end"]))
            for c in cues
            if float(c.get("end", 0.0)) >= s - pad and float(c.get("start", 0.0)) <= e + pad
        ])

    result: list[float] = []
    seen: set[float] = set()
    for pt in raw_pts:
        t = _shift_to_gap(pt, eff_step, sub_intervals, lo_bound, hi_bound) if sub_intervals else pt
        if duration is not None and duration > 2.0:
            t = min(max(t, lo_bound), hi_bound)
        t_round = round(t, 2)
        if t_round not in seen:
            seen.add(t_round)
            result.append(t_round)
        if len(result) >= max_points:
            break
    return result


def _parse_fps_fraction(val: str) -> float:
    if not val or val in ("0/0", "N/A"):
        return 0.0
    if "/" in val:
        num, den = val.split("/", 1)
        try:
            d = float(den)
            return float(num) / d if d > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(val)
    except ValueError:
        return 0.0


def probe_video_meta(video_path: str | Path) -> tuple[float, float]:
    """调用 `ffprobe` 获取 `(duration_sec, fps)`。"""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("缺少命令：ffprobe（请先安装 ffmpeg）")
    cmd = [
        ffprobe, "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=avg_frame_rate,r_frame_rate:format=duration",
        "-of", "json",
        os.fspath(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout or "{}")
    duration = float((data.get("format") or {}).get("duration") or 0.0)
    fps = 0.0
    streams = data.get("streams") or []
    if streams:
        st = streams[0]
        fps = _parse_fps_fraction(st.get("avg_frame_rate", "")) or _parse_fps_fraction(st.get("r_frame_rate", ""))
    return duration, fps


def estimate_audio_offset(
    video_path: str | Path,
    cues: list[dict],
    fps_scale: float = 1.0,
) -> tuple[float, float]:
    """基于 4Hz 语音带通（300–3400Hz）包络与字幕时间掩码的互相关，估计 `offset_sec` 与相关系数。

    约定：`video_time ≈ sub_time * fps_scale + offset_sec`。
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not cues:
        return 0.0, 0.0

    sample_rate = 4000
    env_hz = 4
    bin_samples = sample_rate // env_hz  # 1000 samples = 0.25s
    max_probe_sec = 1800

    cmd = [
        ffmpeg, "-v", "error",
        "-t", str(max_probe_sec),
        "-i", os.fspath(video_path),
        "-vn", "-ac", "1", "-ar", str(sample_rate),
        "-af", "highpass=f=300,lowpass=f=3400",
        "-f", "s16le", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, check=True, timeout=60)
    except Exception as exc:  # noqa: BLE001
        _log(f"[audio-align] ffmpeg 提取语音包络失败：{exc}")
        return 0.0, 0.0

    pcm = proc.stdout
    n_samples = len(pcm) // 2
    n_bins = n_samples // bin_samples
    if n_bins < 40:
        return 0.0, 0.0

    # 计算每个 0.25s 帧的 RMS 语音能量
    audio_env: list[float] = []
    chunk_bytes = bin_samples * 2
    fmt = f"<{bin_samples}h"
    for i in range(n_bins):
        off = i * chunk_bytes
        samples = struct.unpack_from(fmt, pcm, off)
        mean_sq = sum(x * x for x in samples) / bin_samples
        audio_env.append(math.sqrt(mean_sq))

    # 标准化音频包络
    a_mean = sum(audio_env) / n_bins
    a_var = sum((v - a_mean) ** 2 for v in audio_env)
    a_std = math.sqrt(a_var) if a_var > 0 else 0.0
    if a_std == 0.0:
        return 0.0, 0.0
    a_norm = [(v - a_mean) / a_std for v in audio_env]

    # 构造 4Hz 字幕活跃掩码
    sub_mask = [0.0] * n_bins
    for c in cues:
        s_bin = int(round(float(c["start"]) * fps_scale * env_hz))
        e_bin = int(round(float(c["end"]) * fps_scale * env_hz))
        if e_bin < 0 or s_bin >= n_bins:
            continue
        for idx in range(max(0, s_bin), min(n_bins, e_bin + 1)):
            sub_mask[idx] = 1.0

    active_indices = [i for i, v in enumerate(sub_mask) if v > 0.5]
    if len(active_indices) < 10:
        return 0.0, 0.0

    s_mean = len(active_indices) / n_bins
    s_var = len(active_indices) * ((1.0 - s_mean) ** 2) + (n_bins - len(active_indices)) * (s_mean ** 2)
    s_std = math.sqrt(s_var) if s_var > 0 else 0.0
    if s_std == 0.0:
        return 0.0, 0.0

    # 利用 sum(a_norm) == 0 简化互相关：dot(a_norm[i+lag], sub_mask[i] - s_mean) ≈ sum_{i in active} a_norm[i+lag]
    def _corr_at_lag(lag: int) -> float:
        dot = 0.0
        for idx in active_indices:
            j = idx + lag
            if 0 <= j < n_bins:
                dot += a_norm[j]
        return dot / s_std

    max_lag_bins = min(180 * env_hz, n_bins // 3)
    # 粗搜（1s 步长）
    coarse_scores: list[tuple[float, int]] = []
    for lag in range(-max_lag_bins, max_lag_bins + 1, env_hz):
        coarse_scores.append((_corr_at_lag(lag), lag))
    coarse_scores.sort(reverse=True)

    # 细搜（top-3 峰值 ±2s，0.25s 步长）
    best_corr = -1.0
    best_lag = 0
    checked: set[int] = set()
    for _, center in coarse_scores[:3]:
        for lag in range(max(-max_lag_bins, center - 8), min(max_lag_bins, center + 8) + 1):
            if lag in checked:
                continue
            checked.add(lag)
            score = _corr_at_lag(lag)
            if score > best_corr:
                best_corr = score
                best_lag = lag

    offset_sec = round(best_lag / env_hz, 2)
    return offset_sec, round(best_corr, 4)


def _format_ts_tag(sec: float) -> str:
    total = max(0, int(round(sec)))
    mm, ss = divmod(total, 60)
    return f"{mm:02d}m{ss:02d}s"


def _extract_single_frame(video_path: Path, timestamp: float, out_path: Path) -> tuple[bool, str]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False, "缺少 ffmpeg"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg, "-y", "-v", "error",
        "-ss", f"{max(0.0, timestamp):.3f}",
        "-i", os.fspath(video_path),
        "-frames:v", "1",
        os.fspath(out_path),
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60)
        return out_path.is_file(), ""
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def _build_contact_sheet(folder: Path, sheet_path: Path) -> bool:
    montage = shutil.which("montage")
    if not montage:
        return False
    imgs = sorted(
        p for p in folder.iterdir()
        if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
    )
    if not imgs:
        return False
    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    font = _pick_montage_font()
    cmd = [
        montage,
        "-label", "%t",
        "-font", font,
        "-pointsize", "14",
        "-tile", "4x",
        "-geometry", "360x203+6+6",
        "-background", "#181818",
        "-fill", "#f0f0f0",
        *[os.fspath(p) for p in imgs],
        os.fspath(sheet_path),
    ]
    try:
        subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120)
        return sheet_path.is_file()
    except Exception as exc:  # noqa: BLE001
        _log(f"[sheet] 生成联系表失败（{folder.name}）：{exc}")
        return False


def _load_batch_targets(args) -> list[dict]:
    targets: list[dict] = []
    spec_path = getattr(args, "spec", None)
    if spec_path:
        raw = json.loads(Path(spec_path).read_text(encoding="utf-8"))
        items = raw
        if isinstance(raw, dict):
            items = raw.get("targets") or raw.get("characters") or raw.get("actors") or []
        for item in items:
            if isinstance(item, str):
                targets.append({"name": item, "keywords": [item]})
            elif isinstance(item, dict):
                name = str(item.get("name") or item.get("folder") or item.get("actor") or "").strip()
                if not name:
                    continue
                kws = item.get("keywords") or [name]
                if isinstance(kws, str):
                    kws = [k.strip() for k in re.split(r"[,，、;]+", kws) if k.strip()]
                targets.append({
                    "name": name,
                    "keywords": list(kws),
                    "episodes": item.get("episodes"),
                    "timestamps": item.get("timestamps"),
                    "window_sec": float(item.get("window_sec", 60.0)),
                    "max_windows": int(item.get("max_windows", 3)),
                    "max_candidates": item.get("max_candidates"),
                })
    actors_arg = getattr(args, "actors", None)
    if actors_arg and not targets:
        for token in re.split(r"[,，、;]+", str(actors_arg)):
            t = token.strip()
            if t:
                targets.append({"name": t, "keywords": [t], "window_sec": 60.0, "max_windows": 3})
    return targets


def cmd_extract_frames_batch(args) -> int:
    """批量正片抽帧主命令（支持 `--spec` / `--actors`、自动 25fps 校准、语音对齐、字幕避让与 4 列联系表）。"""
    targets = _load_batch_targets(args)
    if not targets:
        _log("[error] 请提供 --spec <json> 或 --actors <名称列表>")
        return EXIT_ERROR

    video_dir = getattr(args, "video_dir", None)
    if not video_dir or not Path(video_dir).is_dir():
        _log(f"[error] 视频目录不存在：{video_dir}")
        return EXIT_ERROR

    sub_dir = getattr(args, "sub_dir", None)
    out_dir = Path(getattr(args, "out", None) or "_正片抽帧候选")
    fps_scale_arg = str(getattr(args, "fps_scale", "auto") or "auto").strip().lower()
    sub_offset = float(getattr(args, "sub_offset", 0.0) or 0.0)
    audio_align = bool(getattr(args, "audio_align", False))
    sweep_step = float(getattr(args, "sweep_step", 4.0) or 4.0)
    max_candidates = int(getattr(args, "max_candidates", 24) or 24)
    avoid_subs = bool(getattr(args, "avoid_subs", False))
    with_sheets = bool(getattr(args, "with_sheets", False))
    workers = max(1, int(getattr(args, "workers", 4) or 4))
    as_json = bool(getattr(args, "json", False))

    episodes = match_episodes(video_dir, sub_dir)
    if not episodes:
        _log(f"[error] 未在 {video_dir} 找到可识别集数的视频文件")
        return EXIT_ERROR

    # 缓存每集的元数据、字幕与对齐参数
    ep_cache: dict[str, dict] = {}

    def _get_ep_info(ep_key: str) -> dict:
        if ep_key in ep_cache:
            return ep_cache[ep_key]
        entry = episodes[ep_key]
        vpath: Path = entry["video"]
        spath: Path | None = entry["subtitle"]
        try:
            dur, fps = probe_video_meta(vpath)
        except Exception as exc:  # noqa: BLE001
            _log(f"[warn] ffprobe 失败（{vpath.name}）：{exc}")
            dur, fps = 0.0, 25.0
        scale = compute_fps_scale(fps) if fps_scale_arg == "auto" else float(fps_scale_arg)
        cues = parse_subtitle_file(spath) if spath and spath.is_file() else []
        a_off, a_corr = (0.0, 0.0)
        if audio_align and cues:
            a_off, a_corr = estimate_audio_offset(vpath, cues, fps_scale=scale)
            _log(f"[align] {ep_key}: fps={fps:.3f} scale={scale:.5f} audio_offset={a_off:+.2f}s corr={a_corr:.3f}")
        # 将字幕时间变换到视频时间轴供避让使用
        total_offset = sub_offset + a_off
        shifted_cues = [
            {
                **c,
                "start": c["start"] * scale + total_offset,
                "end": c["end"] * scale + total_offset,
            }
            for c in cues
        ]
        info = {
            "video": vpath,
            "subtitle": spath,
            "duration": dur,
            "fps": fps,
            "fps_scale": scale,
            "audio_offset": a_off,
            "audio_corr": a_corr,
            "total_offset": total_offset,
            "cues": cues,
            "shifted_cues": shifted_cues,
        }
        ep_cache[ep_key] = info
        return info

    jobs: list[tuple[str, Path, float, Path]] = []
    target_meta: dict[str, dict] = {}

    for tgt in targets:
        name = tgt["name"]
        folder = out_dir / _safe_name(name)
        tgt_max = int(tgt.get("max_candidates") or max_candidates)
        tgt_points: list[tuple[str, Path, float]] = []

        explicit_ts = tgt.get("timestamps")
        if explicit_ts:
            for item in explicit_ts:
                ep = str(item.get("episode") or "").upper()
                if ep not in episodes:
                    continue
                info = _get_ep_info(ep)
                dur = info["duration"] or None
                if "t" in item:
                    t_val = float(item["t"])
                    if dur and dur > 2.0:
                        t_val = min(max(t_val, 1.0), dur - 1.0)
                    tgt_points.append((ep, info["video"], round(t_val, 2)))
                elif "start" in item and "end" in item:
                    pts = pick_sweep_timestamps(
                        float(item["start"]), float(item["end"]),
                        step=sweep_step,
                        cues=info["shifted_cues"],
                        avoid_subs=avoid_subs,
                        max_points=tgt_max,
                        duration=dur,
                    )
                    for pt in pts:
                        tgt_points.append((ep, info["video"], pt))
        else:
            ep_keys = [e.upper() for e in (tgt.get("episodes") or episodes.keys()) if e.upper() in episodes]
            scored_windows: list[tuple[int, int, str, dict]] = []
            for ep in ep_keys:
                info = _get_ep_info(ep)
                wins = find_character_windows(
                    info["cues"],
                    tgt["keywords"],
                    window_sec=tgt.get("window_sec", 60.0),
                    max_windows=tgt.get("max_windows", 3),
                )
                for w in wins:
                    prio = 1 if w["source"] == "ass_character" else 0
                    scored_windows.append((prio, w["score"], ep, w))

            scored_windows.sort(key=lambda x: (x[0], x[1]), reverse=True)
            top_windows = scored_windows[:max(1, int(tgt.get("max_windows", 3)))]
            per_win_cap = max(1, math.ceil(tgt_max / max(1, len(top_windows))))

            for _, _, ep, w in top_windows:
                info = _get_ep_info(ep)
                v_start = w["start"] * info["fps_scale"] + info["total_offset"]
                v_end = w["end"] * info["fps_scale"] + info["total_offset"]
                dur = info["duration"] or None
                pts = pick_sweep_timestamps(
                    v_start, v_end,
                    step=sweep_step,
                    cues=info["shifted_cues"],
                    avoid_subs=avoid_subs,
                    max_points=per_win_cap,
                    duration=dur,
                )
                for pt in pts:
                    tgt_points.append((ep, info["video"], pt))

        tgt_points = tgt_points[:tgt_max]
        target_meta[name] = {
            "folder": str(folder),
            "planned": len(tgt_points),
            "extracted": 0,
            "failed": 0,
            "files": [],
            "sheet": None,
        }
        for idx, (ep, vpath, ts) in enumerate(tgt_points, start=1):
            fname = f"{idx:02d}_{ep}_{_format_ts_tag(ts)}.png"
            jobs.append((name, vpath, ts, folder / fname))

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        fut_map = {
            pool.submit(_extract_single_frame, vpath, ts, out_p): (name, out_p)
            for name, vpath, ts, out_p in jobs
        }
        for fut in concurrent.futures.as_completed(fut_map):
            name, out_p = fut_map[fut]
            ok, err = fut.result()
            if ok:
                target_meta[name]["extracted"] += 1
                target_meta[name]["files"].append(out_p.name)
            else:
                target_meta[name]["failed"] += 1
                _log(f"[extract] 失败 {out_p.name}: {err}")

    for name, meta in target_meta.items():
        meta["files"].sort()
        if with_sheets and meta["extracted"] > 0:
            sheet_p = out_dir / "_联系表" / f"{_safe_name(name)}.jpg"
            if _build_contact_sheet(Path(meta["folder"]), sheet_p):
                meta["sheet"] = str(sheet_p)

    summary = {
        "out_dir": str(out_dir),
        "episodes_matched": sorted(episodes.keys()),
        "targets": target_meta,
        "total_extracted": sum(m["extracted"] for m in target_meta.values()),
        "total_failed": sum(m["failed"] for m in target_meta.values()),
    }
    if as_json:
        _emit_json(summary)
    else:
        _log(
            f"[extract-frames-batch] 完成：共抽取 {summary['total_extracted']} 帧"
            f"（失败 {summary['total_failed']} 帧），输出目录 {out_dir}"
        )
    return EXIT_OK
