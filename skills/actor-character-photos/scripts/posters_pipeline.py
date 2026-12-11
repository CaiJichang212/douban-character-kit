#!/usr/bin/env python3
"""豆瓣中文版横版/竖版海报高速扫描与本地校验归档流水线（douban-character-kit v3）。"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import json
import os
import re
import shutil
import subprocess
import sys

from bs4 import BeautifulSoup

from douban_client import (
    COOKIE_FILE,
    EXIT_ERROR,
    EXIT_NETWORK_BLOCKED,
    POSTERS_URL,
    DoubanClient,
    NetworkBlockedError,
    download_image_standalone,
    emit_json,
    file_image_format,
    file_sha256,
    image_size_tuple,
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


def extract_risk_flags(text):
    if not text:
        return []
    seen = []
    for m in RISK_RE.finditer(text):
        val = m.group(1)
        if val not in seen:
            seen.append(val)
    return seen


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
    # 豆瓣页面描述有时直接出现在 .photo-wp 或 #content 内段落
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
    tier_tag = "CN" if item.get("tier") == 1 else "P1-2"
    return f"p{pid} [{tier_tag}]\n{dims} {label}{flag_str}".strip()


def _build_poster_sheet_group(items, out_dir, prefix, thumb=280, tile=4, quality=78, max_per_sheet=24):
    if not items:
        return []
    tool("montage")
    font = pick_montage_font()
    per_page = max_per_sheet if (max_per_sheet and max_per_sheet > 0) else len(items)
    chunks = [items[i:i + per_page] for i in range(0, len(items), per_page)]
    total_pages = len(chunks)
    sheets = []

    for page_idx, chunk in enumerate(chunks, 1):
        suffix = "" if total_pages == 1 else f"_p{page_idx}"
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


def cmd_posters_scan(args):
    sid = str(args.subject_id)
    if not sid.isdigit():
        sys.exit("subject-id 必须是豆瓣数字条目 ID")

    out_dir = os.path.abspath(args.out)
    cand_dir = os.path.join(out_dir, "_海报候选")
    thumbs_dir = os.path.join(cand_dir, "thumbs")
    os.makedirs(thumbs_dir, exist_ok=True)

    cookie_path = args.cookie_cache or os.path.join(out_dir, COOKIE_FILE)
    client = DoubanClient(
        delay=args.delay,
        retries=args.retries,
        cookie_path=cookie_path,
        cookie_file=args.cookie_file,
    )

    all_items = []
    seen_ids = set()
    reported_total = None
    subject_title = ""
    page_cap = args.max_pages if args.max_pages > 0 else 100

    try:
        for page_num, start in enumerate(range(0, 30 * page_cap, 30), 1):
            url = POSTERS_URL.format(sid=sid, start=start)
            r = client.get(url)
            if page_num == 1:
                reported_total = parse_total_count(r.text)
                subject_title = parse_subject_title(r.text)
            page_items = parse_poster_list_page(r.text, page_num)
            added = 0
            for it in page_items:
                if it["photo_id"] in seen_ids:
                    continue
                seen_ids.add(it["photo_id"])
                it["rank"] = len(all_items) + 1
                it["tier"] = assign_candidate_tier(it)
                all_items.append(it)
                added += 1
            log(f"[posters-list] page={page_num} start={start} +{added} total={len(all_items)}")
            if len(page_items) < 30:
                break
            client.sleep_jitter()
    except NetworkBlockedError as exc:
        log(f"[env] {exc}")
        sys.exit(EXIT_NETWORK_BLOCKED)

    candidates = [it for it in all_items if it["tier"] in (1, 2)]
    tier1 = [it for it in candidates if it["tier"] == 1][:30]
    detail_workers = max(1, getattr(args, "detail_workers", 4) or 1)
    img_workers = max(1, getattr(args, "img_workers", 6) or 6)

    if tier1:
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

    cookies_snap = client.cookies_dict()
    with ThreadPoolExecutor(max_workers=img_workers) as img_pool:
        img_futs = {}
        for it in candidates:
            if not it.get("thumb"):
                continue
            tp = os.path.join(thumbs_dir, f"p{it['photo_id']}.jpg")
            if os.path.isfile(tp) and os.path.getsize(tp) > 0:
                it["thumb_path"] = tp
                continue
            fut = img_pool.submit(download_image_standalone, it["thumb"], it["page"], tp, cookies_snap)
            img_futs[fut] = (it, tp)

        for fut in as_completed(img_futs):
            it, tp = img_futs[fut]
            ok, err = fut.result()
            if ok:
                it["thumb_path"] = tp
                if it["orientation"] == "unknown":
                    sz = image_size_tuple(tp)
                    if sz:
                        it["orientation"] = classify_orientation(*sz)
                        if not it["prop_dims"]:
                            it["prop_dims"] = f"{sz[0]}x{sz[1]}"
            else:
                log(f"[poster-thumb] p{it['photo_id']} 下载失败：{err}")

    horiz = sorted([it for it in candidates if it["orientation"] == "horizontal"],
                   key=lambda x: (x["tier"], x["rank"]))
    vert = sorted([it for it in candidates if it["orientation"] == "vertical"],
                  key=lambda x: (x["tier"], x["rank"]))
    square = sorted([it for it in candidates if it["orientation"] in ("square", "unknown")],
                    key=lambda x: (x["tier"], x["rank"]))

    sheets = []
    sheets.extend(_build_poster_sheet_group(
        horiz, cand_dir, "横版候选",
        thumb=args.thumb, tile=args.tile, quality=args.quality,
        max_per_sheet=args.max_per_sheet,
    ))
    sheets.extend(_build_poster_sheet_group(
        vert, cand_dir, "竖版候选",
        thumb=args.thumb, tile=args.tile, quality=args.quality,
        max_per_sheet=args.max_per_sheet,
    ))
    if square:
        sheets.extend(_build_poster_sheet_group(
            square, cand_dir, "方形及其他候选",
            thumb=args.thumb, tile=args.tile, quality=args.quality,
            max_per_sheet=args.max_per_sheet,
        ))

    scan_json_path = os.path.join(cand_dir, "posters_candidates.json")
    payload = {
        "subject_id": sid,
        "subject_title": subject_title,
        "reported_total": reported_total,
        "scanned_total": len(all_items),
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

    result_summary = {
        "subject_id": sid,
        "subject_title": subject_title,
        "out_dir": out_dir,
        "scan_json": scan_json_path,
        "reported_total": reported_total,
        "scanned_total": len(all_items),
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
    if args.json:
        emit_json(result_summary)
    else:
        log(f"[posters-scan] {subject_title or sid}: 扫描 {len(all_items)} 张，候选 {len(candidates)} 张 -> {cand_dir}")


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
        sz = image_size_tuple(src)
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
        dest_name = f"{prefix}{orient_cn}中文海报_p{pid}.jpg"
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
        cand_dir = os.path.join(out_dir, "_海报候选")
        if os.path.isdir(cand_dir):
            shutil.rmtree(cand_dir)
            log("[clean] 已清理临时目录 _海报候选")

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
