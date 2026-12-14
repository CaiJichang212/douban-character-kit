#!/usr/bin/env python3
"""豆瓣海报与壁纸高速扫描、CDN 直下与本地校验归档流水线（douban-character-kit v4）。"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from bs4 import BeautifulSoup

from douban_client import (
    COOKIE_FILE,
    EXIT_ERROR,
    EXIT_GATE_BLOCKED,
    EXIT_NETWORK_BLOCKED,
    EXIT_NOT_FOUND,
    EXIT_OK,
    POSTERS_URL,
    WALLPAPERS_URL,
    DoubanClient,
    DoubanGateBlockedError,
    DoubanNotFoundError,
    NetworkBlockedError,
    detect_image_format,
    download_image_standalone,
    emit_json,
    file_image_format,
    file_sha256,
    get_image_dimensions,
    log,
    parse_subject_title,
    parse_total_count,
    pick_montage_font,
    safe_name,
    tool,
)

CN_REGION_RE = re.compile(r"中国大陆|中国台湾|中国香港|中文|台湾|香港")
FOREIGN_REGION_RE = re.compile(
    r"美国|日本|韩国|英国|法国|德国|西班牙|意大利|巴西|俄罗斯|印度|泰国|加拿大|澳大利亚"
)
RISK_RE = re.compile(
    r"(汉化|饭制|自制|同人|蓝光|铁盒|BluFans|粉丝制作|非官方)",
    re.IGNORECASE,
)

DEFAULT_CDN_HOSTS = (
    "img1.doubanio.com",
    "img2.doubanio.com",
    "img3.doubanio.com",
    "img9.doubanio.com",
)
DOUBAN_REFERER = "https://movie.douban.com/"
CDN_HOST_RE = re.compile(r"https?://(img\d+\.doubanio\.com)/", re.IGNORECASE)

DOWNLOAD_MANIFEST_FIELDS = [
    "filename",
    "source",
    "photo_id",
    "category",
    "orientation",
    "width",
    "height",
    "size_kb",
    "description",
]


def _safe_image_dims(path):
    """通过 douban_client.get_image_dimensions 获取图片像素尺寸，异常或无效时返回 None。"""
    try:
        sz = get_image_dimensions(path)
    except Exception:  # noqa: BLE001
        return None
    if not sz or len(sz) != 2:
        return None
    try:
        w, h = int(sz[0]), int(sz[1])
    except (TypeError, ValueError):
        return None
    return (w, h) if (w > 0 and h > 0) else None


def extract_cdn_host(url):
    m = CDN_HOST_RE.search(str(url or ""))
    return m.group(1).lower() if m else ""


def _norm_pid(val):
    s = str(val or "").strip()
    if s.lower().startswith("p") and s[1:].isdigit():
        return s[1:]
    return s


def parse_dims_str(text):
    m = re.search(r"(\d{2,5})\s*[xX×]\s*(\d{2,5})", str(text or ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def classify_orientation(w, h):
    if not w or not h:
        return "unknown"
    ratio = w / h
    if ratio >= 1.15:
        return "horizontal"
    if (h / w) >= 1.15:
        return "vertical"
    return "square"


def _orient_to_cn(orient, w=0, h=0):
    val = str(orient or "").strip().lower()
    if val in ("horizontal", "横版", "横", "landscape", "h"):
        return "横版"
    if val in ("vertical", "竖版", "竖", "portrait", "v"):
        return "竖版"
    if val in ("square", "方形", "方", "s"):
        return "方形"
    if w and h:
        if w > h:
            return "横版"
        if h > w:
            return "竖版"
        return "方形"
    return "未知"


def extract_risk_flags(text):
    if not text:
        return []
    seen = []
    for m in RISK_RE.finditer(text):
        val = m.group(1)
        if val not in seen:
            seen.append(val)
    return seen


def load_exclude_ids(raw):
    """解析 --exclude-ids（逗号分隔 ID 或 JSON/CSV/TXT 文件路径），返回标准化 photo_id 集合。"""
    if not raw:
        return set()
    entries = raw if isinstance(raw, (list, tuple, set)) else [raw]
    result = set()

    def _collect_from_obj(obj):
        if isinstance(obj, (str, int)):
            pid = _norm_pid(obj)
            if pid:
                result.add(pid)
        elif isinstance(obj, list):
            for el in obj:
                _collect_from_obj(el)
        elif isinstance(obj, dict):
            pid_val = obj.get("photo_id") or obj.get("pid") or obj.get("id")
            if pid_val and not isinstance(pid_val, (list, dict)):
                pid = _norm_pid(pid_val)
                if pid:
                    result.add(pid)
            for key in ("candidates", "archived", "posters", "wallpapers",
                        "photo_ids", "exclude_ids", "items"):
                if key in obj:
                    _collect_from_obj(obj[key])

    for entry in entries:
        s = str(entry or "").strip()
        if not s:
            continue
        if os.path.isfile(s):
            ext = os.path.splitext(s)[1].lower()
            try:
                if ext == ".json":
                    with open(s, encoding="utf-8") as f:
                        _collect_from_obj(json.load(f))
                elif ext == ".csv":
                    with open(s, encoding="utf-8-sig", newline="") as f:
                        reader = csv.DictReader(f)
                        for row in reader:
                            pid_val = row.get("photo_id") or row.get("pid") or row.get("id")
                            if pid_val:
                                pid = _norm_pid(pid_val)
                                if pid:
                                    result.add(pid)
                            else:
                                for v in row.values():
                                    m = re.search(r"(?:^|[^0-9])p?(\d{6,})(?:[^0-9]|$)", str(v or ""))
                                    if m:
                                        result.add(m.group(1))
                else:
                    with open(s, encoding="utf-8-sig") as f:
                        for line in f:
                            line = line.split("#", 1)[0].strip()
                            if not line:
                                continue
                            for tok in re.split(r"[,，;\s]+", line):
                                pid = _norm_pid(tok)
                                if pid:
                                    result.add(pid)
            except Exception as exc:  # noqa: BLE001
                log(f"[warn] 读取 exclude-ids 文件失败（{s}）：{exc}")
        else:
            for tok in re.split(r"[,，;\s]+", s):
                pid = _norm_pid(tok)
                if pid:
                    result.add(pid)
    return result


def parse_poster_list_page(html, page_num):
    soup = BeautifulSoup(html, "html.parser")
    items = soup.select("ul.poster-col3 li") or soup.select(".article ul li")
    parsed = []
    for li in items:
        a = li.select_one("a[href*='/photos/photo/']")
        if not a:
            continue
        href = a.get("href") or ""
        m = re.search(r"/photos/photo/(\d+)", href)
        pid = li.get("data-id") or (m.group(1) if m else None)
        if not pid:
            continue
        img = li.select_one("img")
        thumb = img.get("src") if img else ""
        prop_el = li.select_one(".prop")
        name_el = li.select_one(".name")
        prop_text = prop_el.get_text(" ", strip=True) if prop_el else ""
        label_text = name_el.get_text(" ", strip=True) if name_el else ""
        if not label_text:
            full_text = re.sub(r"\s+", " ", li.get_text(" ", strip=True)).strip()
            label_text = full_text.replace(prop_text, "").strip() if prop_text else full_text
        dims = parse_dims_str(prop_text)
        orient = classify_orientation(*dims) if dims else "unknown"
        parsed.append({
            "photo_id": str(pid),
            "page": href if href.startswith("http") else f"https://movie.douban.com{href}",
            "thumb": thumb,
            "cdn_host": extract_cdn_host(thumb),
            "prop_dims": f"{dims[0]}x{dims[1]}" if dims else "",
            "width": dims[0] if dims else None,
            "height": dims[1] if dims else None,
            "orientation": orient,
            "label": re.sub(r"\s+", " ", label_text).strip(),
            "page_num": page_num,
        })
    return parsed


def assign_candidate_tier(item):
    label = item.get("label") or ""
    if CN_REGION_RE.search(label):
        return 1
    if item.get("page_num", 99) <= 2:
        is_official_untagged = ("正式海报" in label) and (not FOREIGN_REGION_RE.search(label))
        is_horizontal = item.get("orientation") == "horizontal"
        if is_official_untagged or is_horizontal:
            return 2
    return 0


def _sort_items_by(items, sortby="like"):
    mode = (sortby or "like").lower()
    if mode == "size":
        return sorted(
            items,
            key=lambda x: (-((x.get("width") or 0) * (x.get("height") or 0)), x.get("rank", 0)),
        )
    return sorted(items, key=lambda x: x.get("rank", 0))


def select_poster_candidates(all_items, region_mode="auto", top=72, sortby="like", media_kind="R"):
    """按 region_mode / top / sortby 筛选候选，返回 (candidates, effective_mode)。

    - media_kind == 'W'（壁纸）：无中文地区分级，直接按 sortby 保留前 top 张。
    - region_mode == 'cn'：严格保留 tier 1/2（与 v3 原行为一致）。
    - region_mode == 'auto'：若存在 tier1（中文标签）则保留 tier 1/2；若 tier1==0（如欧美/HBO 剧），
      自动降级为按 sortby 保留前 top 张，避免误丢 99% 海报。
    - region_mode in ('all', 'en')：直接按 sortby 保留前 top 张。
    """
    top_n = int(top) if top is not None else 72
    if media_kind == "W":
        ordered = _sort_items_by(all_items, sortby=sortby)
        chosen = ordered[:top_n] if top_n > 0 else ordered
        return chosen, "wallpaper_top"

    for it in all_items:
        if "tier" not in it:
            it["tier"] = assign_candidate_tier(it)

    mode = (region_mode or "auto").lower()
    tier1_count = sum(1 for it in all_items if it.get("tier") == 1)

    if mode == "cn":
        return [it for it in all_items if it.get("tier") in (1, 2)], "cn"

    if mode == "auto":
        if tier1_count > 0:
            return [it for it in all_items if it.get("tier") in (1, 2)], "auto_cn"
        ordered = _sort_items_by(all_items, sortby=sortby)
        chosen = ordered[:top_n] if top_n > 0 else ordered
        return chosen, "auto_fallback_top"

    if mode in ("all", "en"):
        ordered = _sort_items_by(all_items, sortby=sortby)
        chosen = ordered[:top_n] if top_n > 0 else ordered
        return chosen, mode

    # 未知模式保守回退为 auto
    if tier1_count > 0:
        return [it for it in all_items if it.get("tier") in (1, 2)], "auto_cn"
    ordered = _sort_items_by(all_items, sortby=sortby)
    chosen = ordered[:top_n] if top_n > 0 else ordered
    return chosen, "auto_fallback_top"


def parse_poster_detail_meta(html):
    soup = BeautifulSoup(html, "html.parser")
    aside_el = soup.select_one("#content .aside") or soup.select_one(".aside")
    aside_text = aside_el.get_text("\n", strip=True) if aside_el else ""
    full_dims = ""
    m = re.search(r"大图尺寸[：:]\s*(\d+\s*[xX×]\s*\d+)", aside_text)
    if m:
        sz = parse_dims_str(m.group(1))
        if sz:
            full_dims = f"{sz[0]}x{sz[1]}"
    pic_type = ""
    m_type = re.search(r"图片类型[：:]\s*(.+)", aside_text)
    if m_type:
        pic_type = m_type.group(1).strip()

    extra_parts = []
    for sel in (".photo_descri", ".photo-descri", ".descri", ".edtext", "#link-report", ".comment-item"):
        for el in soup.select(sel):
            t = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
            if t:
                extra_parts.append(t)
    desc_text = " | ".join(extra_parts)
    risk_flags = extract_risk_flags(f"{pic_type} {desc_text}")
    return {
        "full_dims": full_dims,
        "pic_type": pic_type,
        "detail_snippet": desc_text[:300],
        "risk_flags": risk_flags,
    }


def _short_label_for_sheet(item):
    pid = item["photo_id"]
    dims = item.get("full_dims") or item.get("prop_dims") or "?x?"
    label = re.sub(r"\s*\d+\s*回应\s*$", "", item.get("label") or "").strip()
    label = label[:16]
    flags = item.get("risk_flags") or []
    flag_str = f" [!{'/'.join(flags[:2])}]" if flags else ""
    if item.get("media_kind") == "W":
        tier_tag = "WP"
    elif item.get("tier") == 1:
        tier_tag = "CN"
    elif item.get("tier") == 2:
        tier_tag = "P1-2"
    else:
        rank = item.get("rank")
        tier_tag = f"#{rank}" if rank else "TOP"
    return f"p{pid} [{tier_tag}]\n{dims} {label}{flag_str}".strip()


def _build_poster_sheet_group(
    items,
    out_dir,
    prefix,
    thumb=280,
    tile=4,
    quality=78,
    max_per_sheet=24,
    always_page_suffix=False,
):
    if not items:
        return []
    tool("montage")
    font = pick_montage_font()
    per_page = max_per_sheet if (max_per_sheet and max_per_sheet > 0) else len(items)
    chunks = [items[i:i + per_page] for i in range(0, len(items), per_page)]
    total_pages = len(chunks)
    sheets = []

    for page_idx, chunk in enumerate(chunks, 1):
        suffix = f"_p{page_idx}" if (always_page_suffix or total_pages > 1) else ""
        out_path = os.path.join(out_dir, f"{prefix}{suffix}.jpg")
        cmd = [
            "montage", "-font", font, "-pointsize", "13",
            "-fill", "white", "-background", "#1a1a1a",
        ]
        valid_count = 0
        for it in chunk:
            tp = it.get("thumb_path")
            if not tp or not os.path.isfile(tp):
                continue
            cmd.extend(["-label", _short_label_for_sheet(it), tp])
            valid_count += 1
        if not valid_count:
            continue
        cmd.extend([
            "-thumbnail", f"{thumb}x{thumb}>",
            "-geometry", f"{thumb}x{thumb}+8+8",
            "-tile", f"{tile}x",
            "-quality", str(quality),
            out_path,
        ])
        subprocess.run(cmd, check=True)
        sz_kb = round(os.path.getsize(out_path) / 1024, 1)
        sheets.append({
            "group": prefix,
            "sheet": out_path,
            "page": page_idx,
            "total_pages": total_pages,
            "shown": valid_count,
            "size_kb": sz_kb,
        })
        log(f"[poster-sheet] {out_path} ({valid_count} 张, {sz_kb}KB)")
    return sheets


def _build_list_url(media_kind, sid, start, sortby):
    if media_kind == "W":
        return WALLPAPERS_URL.format(sid=sid, start=start, sortby=sortby)
    if "{sortby}" in POSTERS_URL:
        return POSTERS_URL.format(sid=sid, start=start, sortby=sortby)
    url = POSTERS_URL.format(sid=sid, start=start)
    if sortby and sortby != "like":
        url = re.sub(r"sortby=[^&]+", f"sortby={sortby}", url)
    return url


def _normalize_single_browser_item(raw, idx, default_media_kind="R"):
    if isinstance(raw, (str, int)):
        pid = _norm_pid(raw)
        if not pid:
            return None
        return {
            "photo_id": pid,
            "page": f"https://movie.douban.com/photos/photo/{pid}/",
            "thumb": f"https://img1.doubanio.com/view/photo/m/public/p{pid}.jpg",
            "cdn_host": "img1.doubanio.com",
            "prop_dims": "",
            "width": None,
            "height": None,
            "orientation": "unknown",
            "label": "",
            "page_num": (idx // 30) + 1,
            "rank": idx + 1,
            "media_kind": default_media_kind,
        }
    if not isinstance(raw, dict):
        return None

    page_url = str(raw.get("page") or raw.get("detail_url") or raw.get("href") or "").strip()
    thumb = str(
        raw.get("thumb") or raw.get("thumb_url") or raw.get("img")
        or raw.get("src") or raw.get("url") or ""
    ).strip()

    pid = _norm_pid(raw.get("photo_id") or raw.get("pid") or raw.get("id") or "")
    if not pid:
        for cand_str in (page_url, thumb):
            m = re.search(r"/photos/photo/(\d+)", cand_str) or re.search(r"/p(\d+)\.", cand_str)
            if m:
                pid = m.group(1)
                break
    if not pid:
        return None

    if not page_url:
        page_url = f"https://movie.douban.com/photos/photo/{pid}/"
    elif not page_url.startswith("http"):
        page_url = f"https://movie.douban.com{page_url}"

    cdn_host = str(raw.get("cdn_host") or "").strip().lower()
    if not cdn_host:
        cdn_host = extract_cdn_host(thumb) or extract_cdn_host(raw.get("large_url") or "")
    if not thumb:
        host = cdn_host or DEFAULT_CDN_HOSTS[0]
        thumb = f"https://{host}/view/photo/m/public/p{pid}.jpg"

    w = raw.get("width")
    h = raw.get("height")
    dims = None
    if isinstance(w, (int, float)) and isinstance(h, (int, float)) and w > 0 and h > 0:
        dims = (int(w), int(h))
    else:
        for k in ("full_dims", "prop_dims", "dims", "size"):
            if raw.get(k):
                dims = parse_dims_str(raw.get(k))
                if dims:
                    break

    orient = str(raw.get("orientation") or raw.get("orient") or "").strip().lower()
    if orient in ("横版", "landscape", "h"):
        orient = "horizontal"
    elif orient in ("竖版", "portrait", "v"):
        orient = "vertical"
    elif orient in ("方形", "s"):
        orient = "square"
    if orient not in ("horizontal", "vertical", "square"):
        orient = classify_orientation(*dims) if dims else "unknown"

    kind_raw = str(raw.get("media_kind") or raw.get("media_type") or raw.get("kind") or raw.get("type") or "").strip().lower()
    if kind_raw in ("w", "wallpaper", "wallpapers", "壁纸"):
        media_kind = "W"
    elif kind_raw in ("r", "poster", "posters", "海报"):
        media_kind = "R"
    else:
        media_kind = default_media_kind

    label = re.sub(
        r"\s+",
        " ",
        str(raw.get("label") or raw.get("name") or raw.get("title") or raw.get("desc") or ""),
    ).strip()

    item = {
        "photo_id": pid,
        "page": page_url,
        "thumb": thumb,
        "cdn_host": cdn_host or extract_cdn_host(thumb),
        "prop_dims": f"{dims[0]}x{dims[1]}" if dims else "",
        "width": dims[0] if dims else None,
        "height": dims[1] if dims else None,
        "orientation": orient,
        "label": label,
        "page_num": int(raw.get("page_num") or ((idx // 30) + 1)),
        "rank": int(raw.get("rank") or (idx + 1)),
        "media_kind": media_kind,
    }
    if raw.get("full_dims"):
        item["full_dims"] = str(raw["full_dims"])
    if raw.get("risk_flags"):
        item["risk_flags"] = list(raw["risk_flags"])
    if raw.get("thumb_path") and os.path.isfile(str(raw["thumb_path"])):
        item["thumb_path"] = str(raw["thumb_path"])
    if media_kind == "R":
        item["tier"] = assign_candidate_tier(item)
    return item


def normalize_browser_media_items(data, media_type="R"):
    """解析浏览器导出的海报/壁纸 JSON（支持列表或 {"posters": [...], "wallpapers": [...]}）。

    返回 (posters_list, wallpapers_list, meta_dict)。
    """
    mt = (media_type or "R").upper()
    meta = {"subject_id": "", "subject_title": ""}
    posters = []
    wallpapers = []

    if isinstance(data, dict):
        meta["subject_id"] = str(data.get("subject_id") or "")
        meta["subject_title"] = str(data.get("subject_title") or data.get("title") or "")
        raw_posters = data.get("posters")
        raw_wallpapers = data.get("wallpapers")
        if raw_posters is None and raw_wallpapers is None:
            fallback_list = data.get("items") or data.get("candidates") or []
            if mt == "W":
                raw_wallpapers = fallback_list
            else:
                raw_posters = fallback_list

        seen_p = set()
        for idx, raw in enumerate(raw_posters or []):
            it = _normalize_single_browser_item(raw, idx, default_media_kind="R")
            if it and it["photo_id"] not in seen_p:
                seen_p.add(it["photo_id"])
                it["rank"] = len(posters) + 1
                posters.append(it)

        seen_w = set()
        for idx, raw in enumerate(raw_wallpapers or []):
            it = _normalize_single_browser_item(raw, idx, default_media_kind="W")
            if it and it["photo_id"] not in seen_w:
                seen_w.add(it["photo_id"])
                it["rank"] = len(wallpapers) + 1
                wallpapers.append(it)
    elif isinstance(data, list):
        default_kind = "W" if mt == "W" else "R"
        seen_p = set()
        seen_w = set()
        for idx, raw in enumerate(data):
            it = _normalize_single_browser_item(raw, idx, default_media_kind=default_kind)
            if not it:
                continue
            if it["media_kind"] == "W":
                if it["photo_id"] not in seen_w:
                    seen_w.add(it["photo_id"])
                    it["rank"] = len(wallpapers) + 1
                    wallpapers.append(it)
            else:
                if it["photo_id"] not in seen_p:
                    seen_p.add(it["photo_id"])
                    it["rank"] = len(posters) + 1
                    posters.append(it)

    return posters, wallpapers, meta


def _download_thumbs_concurrent(candidates, thumbs_dir, cookies_snap=None, img_workers=6):
    os.makedirs(thumbs_dir, exist_ok=True)
    with ThreadPoolExecutor(max_workers=max(1, img_workers)) as img_pool:
        img_futs = {}
        for it in candidates:
            existing_tp = it.get("thumb_path")
            if existing_tp and os.path.isfile(existing_tp) and os.path.getsize(existing_tp) > 0:
                if it["orientation"] == "unknown":
                    sz = _safe_image_dims(existing_tp)
                    if sz:
                        it["orientation"] = classify_orientation(*sz)
                        if not it.get("prop_dims"):
                            it["prop_dims"] = f"{sz[0]}x{sz[1]}"
                        if not it.get("width"):
                            it["width"], it["height"] = sz
                continue
            if not it.get("thumb"):
                continue
            tp = os.path.join(thumbs_dir, f"p{it['photo_id']}.jpg")
            if os.path.isfile(tp) and os.path.getsize(tp) > 0:
                it["thumb_path"] = tp
                if it["orientation"] == "unknown":
                    sz = _safe_image_dims(tp)
                    if sz:
                        it["orientation"] = classify_orientation(*sz)
                        if not it.get("prop_dims"):
                            it["prop_dims"] = f"{sz[0]}x{sz[1]}"
                        if not it.get("width"):
                            it["width"], it["height"] = sz
                continue
            referer = it.get("page") or DOUBAN_REFERER
            fut = img_pool.submit(download_image_standalone, it["thumb"], referer, tp, cookies_snap)
            img_futs[fut] = (it, tp)

        for fut in as_completed(img_futs):
            it, tp = img_futs[fut]
            ok, err = fut.result()
            if ok:
                it["thumb_path"] = tp
                if it["orientation"] == "unknown":
                    sz = _safe_image_dims(tp)
                    if sz:
                        it["orientation"] = classify_orientation(*sz)
                        if not it.get("prop_dims"):
                            it["prop_dims"] = f"{sz[0]}x{sz[1]}"
                        if not it.get("width"):
                            it["width"], it["height"] = sz
            else:
                log(f"[poster-thumb] p{it['photo_id']} 下载失败：{err}")


def _finalize_posters_group(
    all_items,
    out_dir,
    sid,
    subject_title,
    reported_total,
    excluded_count,
    args,
    client=None,
    cookies_snap=None,
):
    cand_dir = os.path.join(out_dir, "_海报候选")
    thumbs_dir = os.path.join(cand_dir, "thumbs")
    os.makedirs(thumbs_dir, exist_ok=True)

    region_mode = (getattr(args, "region_mode", None) or "auto").lower()
    sortby = (getattr(args, "sortby", None) or "like").lower()
    top_n = getattr(args, "top", 72)
    if top_n is None:
        top_n = 72

    candidates, effective_mode = select_poster_candidates(
        all_items,
        region_mode=region_mode,
        top=top_n,
        sortby=sortby,
        media_kind="R",
    )
    tier1 = [it for it in candidates if it.get("tier") == 1][:30]
    detail_workers = max(1, getattr(args, "detail_workers", 4) or 1)
    img_workers = max(1, getattr(args, "img_workers", 6) or 6)

    if tier1 and client is not None:
        def _fetch_poster_detail(it):
            resp = client.get(it["page"], paced=True)
            return it, parse_poster_detail_meta(resp.text)

        with ThreadPoolExecutor(max_workers=detail_workers) as pool:
            futs = [pool.submit(_fetch_poster_detail, it) for it in tier1]
            for fut in as_completed(futs):
                try:
                    it, meta = fut.result()
                except NetworkBlockedError as exc:
                    log(f"[env] {exc}")
                    sys.exit(EXIT_NETWORK_BLOCKED)
                except DoubanNotFoundError as exc:
                    log(f"[404] {exc}")
                    sys.exit(EXIT_NOT_FOUND)
                except DoubanGateBlockedError as exc:
                    log(f"[gate] {exc}")
                    sys.exit(EXIT_GATE_BLOCKED)
                except Exception as exc:  # noqa: BLE001
                    log(f"[poster-detail] 异常：{exc}")
                    continue
                it["full_dims"] = meta["full_dims"]
                if meta["full_dims"]:
                    sz = parse_dims_str(meta["full_dims"])
                    if sz:
                        it["width"], it["height"] = sz
                        it["orientation"] = classify_orientation(*sz)
                it["pic_type"] = meta["pic_type"]
                it["detail_snippet"] = meta["detail_snippet"]
                it["risk_flags"] = meta["risk_flags"]

    _download_thumbs_concurrent(candidates, thumbs_dir, cookies_snap=cookies_snap, img_workers=img_workers)

    def _sort_key(x):
        t = x.get("tier", 0)
        tier_order = t if t in (1, 2) else 9
        return (tier_order, x.get("rank", 0))

    horiz = sorted([it for it in candidates if it["orientation"] == "horizontal"], key=_sort_key)
    vert = sorted([it for it in candidates if it["orientation"] == "vertical"], key=_sort_key)
    square = sorted([it for it in candidates if it["orientation"] in ("square", "unknown")], key=_sort_key)

    thumb_px = getattr(args, "thumb", 280) or 280
    tile_n = getattr(args, "tile", 4) or 4
    quality_n = getattr(args, "quality", 78) or 78
    max_per_sheet = getattr(args, "max_per_sheet", 24)
    if max_per_sheet is None:
        max_per_sheet = 24

    sheets = []
    sheets.extend(_build_poster_sheet_group(
        horiz, cand_dir, "横版候选",
        thumb=thumb_px, tile=tile_n, quality=quality_n,
        max_per_sheet=max_per_sheet,
    ))
    sheets.extend(_build_poster_sheet_group(
        vert, cand_dir, "竖版候选",
        thumb=thumb_px, tile=tile_n, quality=quality_n,
        max_per_sheet=max_per_sheet,
    ))
    if square:
        sheets.extend(_build_poster_sheet_group(
            square, cand_dir, "方形及其他候选",
            thumb=thumb_px, tile=tile_n, quality=quality_n,
            max_per_sheet=max_per_sheet,
        ))

    scan_json_path = os.path.join(cand_dir, "posters_candidates.json")
    payload = {
        "subject_id": sid,
        "subject_title": subject_title,
        "media_type": "R",
        "region_mode": region_mode,
        "effective_region_mode": effective_mode,
        "sortby": sortby,
        "top": top_n,
        "reported_total": reported_total,
        "scanned_total": len(all_items),
        "excluded_count": excluded_count,
        "tier1_count": len(tier1),
        "candidate_count": len(candidates),
        "horizontal_count": len(horiz),
        "vertical_count": len(vert),
        "square_count": len(square),
        "sheets": sheets,
        "candidates": candidates,
        "all_items_count": len(all_items),
    }
    with open(scan_json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    return {
        "subject_id": sid,
        "subject_title": subject_title,
        "out_dir": out_dir,
        "scan_json": scan_json_path,
        "region_mode": region_mode,
        "effective_region_mode": effective_mode,
        "sortby": sortby,
        "reported_total": reported_total,
        "scanned_total": len(all_items),
        "excluded_count": excluded_count,
        "tier1_count": len(tier1),
        "candidate_count": len(candidates),
        "horizontal_count": len(horiz),
        "vertical_count": len(vert),
        "square_count": len(square),
        "sheets": sheets,
        "tier1_preview": [
            {
                "photo_id": it["photo_id"],
                "orientation": it["orientation"],
                "dims": it.get("full_dims") or it.get("prop_dims"),
                "label": it.get("label"),
                "risk_flags": it.get("risk_flags", []),
            }
            for it in tier1
        ],
    }


def _finalize_wallpapers_group(
    all_items,
    out_dir,
    sid,
    subject_title,
    reported_total,
    excluded_count,
    args,
    cookies_snap=None,
):
    cand_dir = os.path.join(out_dir, "_壁纸候选")
    thumbs_dir = os.path.join(cand_dir, "thumbs")
    os.makedirs(thumbs_dir, exist_ok=True)

    sortby = (getattr(args, "sortby", None) or "like").lower()
    top_n = getattr(args, "top", 72)
    if top_n is None:
        top_n = 72
    img_workers = max(1, getattr(args, "img_workers", 6) or 6)

    for it in all_items:
        it["media_kind"] = "W"

    candidates, _ = select_poster_candidates(
        all_items,
        region_mode="all",
        top=top_n,
        sortby=sortby,
        media_kind="W",
    )
    _download_thumbs_concurrent(candidates, thumbs_dir, cookies_snap=cookies_snap, img_workers=img_workers)

    thumb_px = getattr(args, "thumb", 280) or 280
    tile_n = getattr(args, "tile", 4) or 4
    quality_n = getattr(args, "quality", 78) or 78
    max_per_sheet = getattr(args, "max_per_sheet", 24)
    if max_per_sheet is None:
        max_per_sheet = 24

    sheets = _build_poster_sheet_group(
        candidates,
        cand_dir,
        "壁纸候选",
        thumb=thumb_px,
        tile=tile_n,
        quality=quality_n,
        max_per_sheet=max_per_sheet,
        always_page_suffix=True,
    )

    scan_json_path = os.path.join(cand_dir, "wallpapers_candidates.json")
    payload = {
        "subject_id": sid,
        "subject_title": subject_title,
        "media_type": "W",
        "sortby": sortby,
        "top": top_n,
        "reported_total": reported_total,
        "scanned_total": len(all_items),
        "excluded_count": excluded_count,
        "candidate_count": len(candidates),
        "sheets": sheets,
        "candidates": candidates,
        "all_items_count": len(all_items),
    }
    with open(scan_json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    return {
        "subject_id": sid,
        "subject_title": subject_title,
        "out_dir": out_dir,
        "scan_json": scan_json_path,
        "sortby": sortby,
        "reported_total": reported_total,
        "scanned_total": len(all_items),
        "excluded_count": excluded_count,
        "candidate_count": len(candidates),
        "sheets": sheets,
    }


def _scan_douban_list(client, sid, media_kind, sortby, page_cap, exclude_ids):
    all_items = []
    seen_ids = set()
    reported_total = None
    subject_title = ""
    excluded_count = 0
    tag = "wallpapers-list" if media_kind == "W" else "posters-list"

    try:
        for page_num, start in enumerate(range(0, 30 * page_cap, 30), 1):
            url = _build_list_url(media_kind, sid, start, sortby)
            r = client.get(url)
            if page_num == 1:
                reported_total = parse_total_count(r.text)
                subject_title = parse_subject_title(r.text)
            page_items = parse_poster_list_page(r.text, page_num)
            added = 0
            for it in page_items:
                pid = it["photo_id"]
                if pid in seen_ids:
                    continue
                seen_ids.add(pid)
                if pid in exclude_ids:
                    excluded_count += 1
                    continue
                it["media_kind"] = media_kind
                it["rank"] = len(all_items) + 1
                if media_kind == "R":
                    it["tier"] = assign_candidate_tier(it)
                all_items.append(it)
                added += 1
            log(f"[{tag}] page={page_num} start={start} +{added} total={len(all_items)}")
            if len(page_items) < 30:
                break
            client.sleep_jitter()
    except NetworkBlockedError as exc:
        log(f"[env] {exc}")
        sys.exit(EXIT_NETWORK_BLOCKED)
    except DoubanNotFoundError as exc:
        log(f"[404] {exc}")
        sys.exit(EXIT_NOT_FOUND)
    except DoubanGateBlockedError as exc:
        log(f"[gate] {exc}")
        sys.exit(EXIT_GATE_BLOCKED)

    return all_items, reported_total, subject_title, excluded_count


def cmd_posters_scan(args):
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    media_type = (getattr(args, "media_type", None) or "R").upper()
    if media_type not in ("R", "W", "RW"):
        sys.exit(f"--media-type 必须是 R、W 或 RW（收到：{media_type}）")

    sortby = (getattr(args, "sortby", None) or "like").lower()
    if sortby not in ("like", "time", "size"):
        sys.exit(f"--sortby 必须是 like、time 或 size（收到：{sortby}）")

    region_mode = (getattr(args, "region_mode", None) or "auto").lower()
    if region_mode not in ("auto", "cn", "all", "en"):
        sys.exit(f"--region-mode 必须是 auto、cn、all 或 en（收到：{region_mode}）")

    exclude_ids = load_exclude_ids(getattr(args, "exclude_ids", None))
    from_browser_json = getattr(args, "from_browser_json", None)

    poster_summary = None
    wallpaper_summary = None

    if from_browser_json:
        if not os.path.isfile(from_browser_json):
            sys.exit(f"找不到 --from-browser-json 文件：{from_browser_json}")
        with open(from_browser_json, encoding="utf-8") as f:
            raw_data = json.load(f)
        posters_raw, wallpapers_raw, meta = normalize_browser_media_items(raw_data, media_type=media_type)
        sid = str(getattr(args, "subject_id", None) or meta.get("subject_id") or "")
        subject_title = meta.get("subject_title") or ""

        do_posters = media_type in ("R", "RW") and (bool(posters_raw) or not wallpapers_raw)
        do_wallpapers = (media_type in ("W", "RW")) or (isinstance(raw_data, dict) and bool(wallpapers_raw))

        if do_posters:
            p_filtered = [it for it in posters_raw if it["photo_id"] not in exclude_ids]
            p_excl = len(posters_raw) - len(p_filtered)
            poster_summary = _finalize_posters_group(
                p_filtered,
                out_dir,
                sid,
                subject_title,
                len(posters_raw),
                p_excl,
                args,
                client=None,
                cookies_snap=None,
            )
        if do_wallpapers and (wallpapers_raw or media_type == "W"):
            w_filtered = [it for it in wallpapers_raw if it["photo_id"] not in exclude_ids]
            w_excl = len(wallpapers_raw) - len(w_filtered)
            wallpaper_summary = _finalize_wallpapers_group(
                w_filtered,
                out_dir,
                sid,
                subject_title,
                len(wallpapers_raw),
                w_excl,
                args,
                cookies_snap=None,
            )
    else:
        sid = str(getattr(args, "subject_id", "") or "")
        if not sid.isdigit():
            sys.exit("subject-id 必须是豆瓣数字条目 ID（或使用 --from-browser-json 离线导入）")

        cookie_path = getattr(args, "cookie_cache", None) or os.path.join(out_dir, COOKIE_FILE)
        client = DoubanClient(
            delay=getattr(args, "delay", 0.25),
            retries=getattr(args, "retries", 3),
            cookie_path=cookie_path,
            cookie_file=getattr(args, "cookie_file", None),
        )
        max_pages = getattr(args, "max_pages", 15)
        page_cap = max_pages if (max_pages and max_pages > 0) else 100
        subject_title = ""

        if media_type in ("R", "RW"):
            p_items, p_total, p_title, p_excl = _scan_douban_list(
                client, sid, "R", sortby, page_cap, exclude_ids
            )
            subject_title = p_title or subject_title
            poster_summary = _finalize_posters_group(
                p_items,
                out_dir,
                sid,
                subject_title,
                p_total,
                p_excl,
                args,
                client=client,
                cookies_snap=client.cookies_dict(),
            )

        if media_type in ("W", "RW"):
            w_items, w_total, w_title, w_excl = _scan_douban_list(
                client, sid, "W", sortby, page_cap, exclude_ids
            )
            subject_title = subject_title or w_title
            wallpaper_summary = _finalize_wallpapers_group(
                w_items,
                out_dir,
                sid,
                subject_title,
                w_total,
                w_excl,
                args,
                cookies_snap=client.cookies_dict(),
            )

    if poster_summary and wallpaper_summary:
        result_summary = dict(poster_summary)
        result_summary["media_type"] = "RW"
        result_summary["wallpapers"] = wallpaper_summary
    elif wallpaper_summary:
        result_summary = dict(wallpaper_summary)
        result_summary["media_type"] = "W"
    else:
        result_summary = dict(poster_summary or {
            "subject_id": str(getattr(args, "subject_id", "") or ""),
            "out_dir": out_dir,
            "candidate_count": 0,
            "sheets": [],
        })
        result_summary["media_type"] = media_type

    if getattr(args, "json", False):
        emit_json(result_summary)
    else:
        if poster_summary:
            log(
                f"[posters-scan] {poster_summary.get('subject_title') or poster_summary.get('subject_id')}: "
                f"海报扫描 {poster_summary['scanned_total']} 张，候选 {poster_summary['candidate_count']} 张 "
                f"({poster_summary.get('effective_region_mode')}) -> {os.path.join(out_dir, '_海报候选')}"
            )
        if wallpaper_summary:
            log(
                f"[posters-scan] {wallpaper_summary.get('subject_title') or wallpaper_summary.get('subject_id')}: "
                f"壁纸扫描 {wallpaper_summary['scanned_total']} 张，候选 {wallpaper_summary['candidate_count']} 张 "
                f"-> {os.path.join(out_dir, '_壁纸候选')}"
            )
    return result_summary


def _load_json_arg(raw):
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    s = str(raw).strip()
    if not s:
        return None
    if os.path.isfile(s):
        with open(s, encoding="utf-8") as f:
            return json.load(f)
    return json.loads(s)


def _normalize_selection_items(raw_sel):
    """标准化 posters-download 的 --selection 输入。"""
    entries = []
    if isinstance(raw_sel, list):
        raw_list = raw_sel
    elif isinstance(raw_sel, dict):
        if any(k in raw_sel for k in ("items", "selection", "posters", "wallpapers")):
            raw_list = []
            for k in ("items", "selection"):
                if isinstance(raw_sel.get(k), list):
                    raw_list.extend(raw_sel[k])
            if isinstance(raw_sel.get("posters"), list):
                for el in raw_sel["posters"]:
                    if isinstance(el, dict):
                        raw_list.append({"kind": "海报", **el})
                    else:
                        raw_list.append({"pid": el, "kind": "海报"})
            if isinstance(raw_sel.get("wallpapers"), list):
                for el in raw_sel["wallpapers"]:
                    if isinstance(el, dict):
                        raw_list.append({"kind": "壁纸", **el})
                    else:
                        raw_list.append({"pid": el, "kind": "壁纸"})
        else:
            raw_list = []
            for k, v in raw_sel.items():
                if isinstance(v, dict):
                    raw_list.append({"pid": k, **v})
                else:
                    raw_list.append({"pid": k, "filename": str(v)})
    else:
        raw_list = []

    for item in raw_list:
        if isinstance(item, (str, int)):
            pid = _norm_pid(item)
            if not pid:
                continue
            entries.append({
                "pid": pid,
                "kind": "海报",
                "orient": "",
                "filename": "",
                "reason": "",
                "cdn_host": "",
            })
        elif isinstance(item, dict):
            pid = _norm_pid(item.get("pid") or item.get("photo_id") or item.get("id") or "")
            if not pid:
                continue
            entries.append({
                "pid": pid,
                "kind": str(item.get("kind") or item.get("category") or "海报").strip() or "海报",
                "orient": str(item.get("orient") or item.get("orientation") or "").strip(),
                "filename": str(item.get("filename") or item.get("name") or "").strip(),
                "reason": str(item.get("reason") or item.get("description") or item.get("desc") or "").strip(),
                "cdn_host": (
                    str(item.get("cdn_host") or "").strip().lower()
                    or extract_cdn_host(item.get("thumb") or item.get("url") or "")
                ),
            })
    return entries


def _load_scan_lookup(scan_json_arg):
    scan_map = {}
    subject_id = ""
    if not scan_json_arg:
        return scan_map, subject_id
    raw_paths = scan_json_arg if isinstance(scan_json_arg, (list, tuple)) else [scan_json_arg]
    paths = []
    for rp in raw_paths:
        for part in str(rp or "").split(","):
            p = part.strip()
            if p and os.path.isfile(p):
                paths.append(p)
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:  # noqa: BLE001
            log(f"[warn] 读取 scan-json 失败（{p}）：{exc}")
            continue
        if isinstance(data, dict):
            if not subject_id and data.get("subject_id"):
                subject_id = str(data["subject_id"])
            for key in ("candidates", "posters", "wallpapers"):
                for it in data.get(key) or []:
                    if isinstance(it, dict) and (it.get("photo_id") or it.get("pid")):
                        pid = _norm_pid(it.get("photo_id") or it.get("pid"))
                        scan_map[pid] = it
        elif isinstance(data, list):
            for it in data:
                if isinstance(it, dict) and (it.get("photo_id") or it.get("pid")):
                    pid = _norm_pid(it.get("photo_id") or it.get("pid"))
                    scan_map[pid] = it
    return scan_map, subject_id


def _build_host_candidates(preferred_host):
    hosts = []
    if preferred_host:
        h = preferred_host.strip().lower()
        if h:
            hosts.append(h)
    for h in DEFAULT_CDN_HOSTS:
        if h not in hosts:
            hosts.append(h)
    return hosts


def _upsert_download_manifest(manifest_path, new_rows):
    existing_rows = []
    if os.path.isfile(manifest_path):
        try:
            with open(manifest_path, encoding="utf-8-sig", newline="") as f:
                existing_rows = list(csv.DictReader(f))
        except Exception:  # noqa: BLE001
            existing_rows = []

    by_filename = {}
    order = []
    for row in existing_rows:
        fn = row.get("filename") or ""
        if fn and fn not in by_filename:
            order.append(fn)
        if fn:
            by_filename[fn] = row

    for row in new_rows:
        fn = row["filename"]
        if fn not in by_filename:
            order.append(fn)
        by_filename[fn] = row

    merged = [by_filename[fn] for fn in order]
    with open(manifest_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=DOWNLOAD_MANIFEST_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(merged)
    return merged


def cmd_posters_download(args):
    """高速直连 CDN `view/photo/l/public/p<pid>.jpg` 下载、严格校验并归档海报/壁纸。"""
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    raw_sel = _load_json_arg(args.selection)
    items = _normalize_selection_items(raw_sel)
    if not items:
        sys.exit("请通过 --selection 传入至少 1 条待下载条目")

    scan_map, scan_sid = _load_scan_lookup(getattr(args, "scan_json", None))
    min_long_edge = int(getattr(args, "min_long_edge", 1000) or 0)
    require_raw = bool(getattr(args, "require_raw", False))
    workers = max(1, int(getattr(args, "workers", 6) or 6))
    source_str = getattr(args, "source", None) or (f"豆瓣({scan_sid})" if scan_sid else "豆瓣")
    clean_temp = bool(getattr(args, "clean_temp", False))

    archived = []
    needs_raw_fallback = []

    if require_raw:
        for it in items:
            pid = it["pid"]
            needs_raw_fallback.append({
                "photo_id": pid,
                "pid": pid,
                "kind": it["kind"],
                "orient": it["orient"],
                "filename": it["filename"],
                "reason": it["reason"],
                "failure_reason": "require_raw",
                "detail_url": f"https://movie.douban.com/photos/photo/{pid}/",
            })
    else:
        with tempfile.TemporaryDirectory(prefix="posters_dl_") as tmp_dir:
            def _download_one(idx, it):
                pid = it["pid"]
                meta = scan_map.get(pid, {})
                pref_host = (
                    it.get("cdn_host")
                    or meta.get("cdn_host")
                    or extract_cdn_host(meta.get("thumb") or "")
                )
                hosts = _build_host_candidates(pref_host)
                tmp_path = os.path.join(tmp_dir, f"{idx:04d}_p{pid}.jpg")
                last_err = "CDN 下载失败"

                for host in hosts:
                    url = f"https://{host}/view/photo/l/public/p{pid}.jpg"
                    ok, err = download_image_standalone(url, DOUBAN_REFERER, tmp_path)
                    if not ok:
                        last_err = f"{host}: {err}"
                        continue
                    try:
                        with open(tmp_path, "rb") as f:
                            head = f.read(16)
                    except OSError as exc:
                        last_err = f"读取临时文件失败：{exc}"
                        continue

                    fmt = detect_image_format(head)
                    if fmt != "jpeg":
                        last_err = f"非有效 JPEG（实测 {fmt or '非图片/HTML'}）"
                        try:
                            os.remove(tmp_path)
                        except OSError:
                            pass
                        continue

                    sz = _safe_image_dims(tmp_path)
                    if not sz:
                        last_err = "无法解析图片像素尺寸"
                        try:
                            os.remove(tmp_path)
                        except OSError:
                            pass
                        return idx, it, False, last_err, None

                    w, h = sz
                    if max(w, h) < min_long_edge:
                        last_err = f"分辨率不足（{w}x{h} < {min_long_edge}）"
                        try:
                            os.remove(tmp_path)
                        except OSError:
                            pass
                        return idx, it, False, last_err, None

                    return idx, it, True, "", {
                        "tmp_path": tmp_path,
                        "width": w,
                        "height": h,
                        "cdn_url": url,
                    }

                return idx, it, False, last_err, None

            ordered_results = [None] * len(items)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [pool.submit(_download_one, i, it) for i, it in enumerate(items)]
                for fut in as_completed(futs):
                    idx, it, ok, err, info = fut.result()
                    ordered_results[idx] = (it, ok, err, info)

            for it, ok, err, info in ordered_results:
                pid = it["pid"]
                if not ok:
                    log(f"[posters-download] p{pid} 需回退原图：{err}")
                    needs_raw_fallback.append({
                        "photo_id": pid,
                        "pid": pid,
                        "kind": it["kind"],
                        "orient": it["orient"],
                        "filename": it["filename"],
                        "reason": it["reason"],
                        "failure_reason": err,
                        "detail_url": f"https://movie.douban.com/photos/photo/{pid}/",
                    })
                    continue

                w = info["width"]
                h = info["height"]
                orient_cn = _orient_to_cn(it["orient"], w=w, h=h)
                if it["filename"]:
                    base = safe_name(os.path.basename(it["filename"]))
                    if not base.lower().endswith((".jpg", ".jpeg")):
                        base = f"{base}.jpg"
                    dest_name = base
                else:
                    kind_safe = safe_name(it["kind"] or "海报")
                    dest_name = f"{kind_safe}_{orient_cn}_p{pid}.jpg"

                dest_path = os.path.join(out_dir, dest_name)
                shutil.copy2(info["tmp_path"], dest_path)
                size_kb = round(os.path.getsize(dest_path) / 1024, 1)

                row = {
                    "filename": dest_name,
                    "source": source_str,
                    "photo_id": pid,
                    "category": it["kind"],
                    "orientation": orient_cn,
                    "width": w,
                    "height": h,
                    "size_kb": size_kb,
                    "description": it["reason"],
                }
                archived.append(row)
                log(f"[posters-download] {dest_name} ({w}x{h}, {size_kb}KB)")

    manifest_path = os.path.join(out_dir, "_海报壁纸清单.csv")
    if archived or not os.path.isfile(manifest_path):
        _upsert_download_manifest(manifest_path, archived)

    if clean_temp:
        for temp_name in ("_海报候选", "_壁纸候选"):
            cand_dir = os.path.join(out_dir, temp_name)
            if os.path.isdir(cand_dir):
                shutil.rmtree(cand_dir)
                log(f"[clean] 已清理临时目录 {temp_name}")

    res = {
        "ok": True,
        "out_dir": out_dir,
        "manifest": manifest_path,
        "requested": len(items),
        "downloaded_count": len(archived),
        "fallback_count": len(needs_raw_fallback),
        "archived": archived,
        "needs_raw_fallback": needs_raw_fallback,
    }
    if getattr(args, "json", False):
        emit_json(res)
    else:
        log(
            f"[posters-download] 完成：成功 {len(archived)}/{len(items)} 张，"
            f"需浏览器原图回退 {len(needs_raw_fallback)} 张 -> {manifest_path}"
        )
    return res


def _parse_orient_overrides(raw_list):
    mapping = {}
    for item in (raw_list or []):
        for part in str(item).split(","):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                mapping[k.strip().lstrip("p")] = v.strip().lower()
    return mapping


def _collect_download_paths(raw_list):
    paths = []
    for item in (raw_list or []):
        for part in str(item).split(","):
            p = part.strip()
            if p:
                paths.append(os.path.abspath(p))
    return paths


def _load_names_map(names_json_arg):
    if not names_json_arg:
        return {}
    raw = _load_json_arg(names_json_arg)
    if not isinstance(raw, dict):
        return {}
    return {_norm_pid(k): str(v).strip() for k, v in raw.items() if str(v or "").strip()}


def cmd_posters_archive(args):
    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)
    paths = _collect_download_paths(args.downloads)
    if not paths:
        sys.exit("请通过 --downloads 传入至少 1 个已下载的海报文件路径")

    scan_map = {}
    scan_title = ""
    if args.scan_json and os.path.isfile(args.scan_json):
        with open(args.scan_json, encoding="utf-8") as f:
            scan_data = json.load(f)
        scan_title = scan_data.get("subject_title") or ""
        for it in scan_data.get("candidates", []):
            if it.get("photo_id"):
                scan_map[str(it["photo_id"])] = it

    title = safe_name(args.title or scan_title) if (args.title or scan_title) else ""
    orient_overrides = _parse_orient_overrides(args.orient)
    category = getattr(args, "category", None)
    names_map = _load_names_map(getattr(args, "names_json", None))

    archived = []
    errors = []
    for src in paths:
        if not os.path.isfile(src):
            errors.append(f"文件不存在：{src}")
            continue
        fmt = file_image_format(src)
        if fmt != "jpeg":
            errors.append(f"格式不是有效 JPEG（实测 {fmt or '非图片/HTML'}）：{src}")
            continue
        sz = _safe_image_dims(src)
        if not sz:
            errors.append(f"无法解析图片像素尺寸：{src}")
            continue
        w, h = sz
        if max(w, h) < 400:
            errors.append(f"分辨率过低（{w}x{h}），疑似缩略图而非「查看大图」原图：{src}")
            continue

        m = re.search(r"(?:^|[^0-9])p?(\d{6,})(?:[^0-9]|$)", os.path.basename(src))
        pid = m.group(1) if m else os.path.splitext(os.path.basename(src))[0]
        meta = scan_map.get(str(pid), {})

        orient = orient_overrides.get(str(pid))
        if orient not in ("horizontal", "vertical"):
            if w > h:
                orient = "horizontal"
            elif h > w:
                orient = "vertical"
            else:
                orient = meta.get("orientation") if meta.get("orientation") in ("horizontal", "vertical") else "square"

        expected_dims = meta.get("full_dims") or meta.get("prop_dims") or ""
        dims_match = True
        if expected_dims:
            exp_sz = parse_dims_str(expected_dims)
            if exp_sz and exp_sz != (w, h):
                dims_match = False
                if args.strict_dims:
                    errors.append(f"p{pid} 实测尺寸 {w}x{h} 与豆瓣标注大图尺寸 {expected_dims} 不符")
                    continue

        orient_cn = "横版" if orient == "horizontal" else ("竖版" if orient == "vertical" else "方形")
        prefix = f"{title}_" if title else ""
        if str(pid) in names_map:
            dest_name = safe_name(os.path.basename(names_map[str(pid)]))
            if not dest_name.lower().endswith((".jpg", ".jpeg")):
                dest_name = f"{dest_name}.jpg"
        else:
            cat_label = safe_name(category) if category else "中文海报"
            dest_name = f"{prefix}{orient_cn}{cat_label}_p{pid}.jpg"
        dest_path = os.path.join(out_dir, dest_name)
        shutil.copy2(src, dest_path)

        sha = file_sha256(dest_path)
        size_bytes = os.path.getsize(dest_path)
        archived.append({
            "photo_id": str(pid),
            "orientation": orient,
            "orientation_cn": orient_cn,
            "format": "JPEG",
            "dims": f"{w}x{h}",
            "expected_dims": expected_dims,
            "dims_match": dims_match,
            "size_bytes": size_bytes,
            "sha256": sha,
            "label": meta.get("label", ""),
            "page": meta.get("page", f"https://movie.douban.com/photos/photo/{pid}/"),
            "source": src,
            "dest": dest_path,
        })
        log(f"[poster-archive] {dest_name} ({w}x{h}, {round(size_bytes / 1024, 1)}KB)")

    if errors:
        for e in errors:
            log(f"[error] {e}")
        if args.json:
            emit_json({"ok": False, "archived": archived, "errors": errors})
        sys.exit(EXIT_ERROR)

    manifest_path = os.path.join(out_dir, "_海报清单.csv")
    fields = ["photo_id", "orientation", "orientation_cn", "format", "dims",
              "expected_dims", "dims_match", "size_bytes", "sha256", "label", "page", "dest"]
    with open(manifest_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(archived)

    if args.clean_temp:
        for temp_name in ("_海报候选", "_壁纸候选"):
            cand_dir = os.path.join(out_dir, temp_name)
            if os.path.isdir(cand_dir):
                shutil.rmtree(cand_dir)
                log(f"[clean] 已清理临时目录 {temp_name}")

    res = {
        "ok": True,
        "out_dir": out_dir,
        "manifest": manifest_path,
        "count": len(archived),
        "archived": archived,
    }
    if args.json:
        emit_json(res)
    else:
        print(manifest_path)
    return res
