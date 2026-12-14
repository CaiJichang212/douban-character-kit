#!/usr/bin/env python3
"""豆瓣「演员-人物照片」剧照流水线（douban-character-kit v3）。"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import datetime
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
    EXIT_GATE_BLOCKED,
    EXIT_NETWORK_BLOCKED,
    EXIT_NOT_FOUND,
    EXIT_OK,
    IMAGE_EXTS,
    PHOTOS_BY_PERSONAGE_URL,
    PHOTOS_URL,
    VIDEO_EXTS,
    DoubanClient,
    DoubanGateBlockedError,
    DoubanNotFoundError,
    NetworkBlockedError,
    cn_name,
    download_image_standalone,
    emit_json,
    fetch_cast,
    file_image_format,
    file_sha256,
    get_image_dimensions,
    image_dims,
    link_or_copy,
    load_role_map,
    log,
    parse_actor_filter,
    parse_total_count,
    pick_montage_font,
    safe_name,
    safe_rel,
    tool,
)


def _derive_large_photo_url(url):
    """将豆瓣剧照缩略图 URL 直接推导为 l/public 大图 CDN URL。"""
    if not url:
        return ""
    out = re.sub(
        r"/view/photo/(?:m|sqxs|s_ratio_poster|s)/public/",
        "/view/photo/l/public/",
        url,
    )
    if out == url and "/view/photo/m/" in url:
        out = url.replace("/view/photo/m/", "/view/photo/l/")
    return out


def _swap_image_ext_url(url):
    """在 .jpg/.jpeg 与 .webp 之间生成备选 URL（用于豆瓣 CDN 404 回退）。"""
    if not url:
        return None
    if re.search(r"\.jpe?g(\?.*)?$", url, re.IGNORECASE):
        return re.sub(r"\.jpe?g(\?.*)?$", r".webp\1", url, flags=re.IGNORECASE)
    if re.search(r"\.webp(\?.*)?$", url, re.IGNORECASE):
        return re.sub(r"\.webp(\?.*)?$", r".jpg\1", url, flags=re.IGNORECASE)
    return None


def _download_with_ext_fallback(url, referer, out_path, cookies=None):
    """下载图片，若失败则在 .jpg 与 .webp 之间回退重试一次。"""
    ok, err = download_image_standalone(url, referer, out_path, cookies)
    if ok:
        return True, "", url
    alt_url = _swap_image_ext_url(url)
    if alt_url and alt_url != url:
        ok2, err2 = download_image_standalone(alt_url, referer, out_path, cookies)
        if ok2:
            return True, "", alt_url
        return False, f"{err}; fallback({alt_url}): {err2}", url
    return False, err, url


def _format_personage_url(sid, personage_id, start=0, sortby="like"):
    fmt_kwargs = {
        "sid": sid,
        "subject_id": sid,
        "personage_id": personage_id,
        "pid": personage_id,
        "start": start,
        "sortby": sortby,
    }
    try:
        return PHOTOS_BY_PERSONAGE_URL.format(**fmt_kwargs)
    except KeyError:
        return (
            f"https://movie.douban.com/subject/{sid}/photos"
            f"?type=S&start={start}&sortby={sortby}&size=a&subtype=a"
            f"&appeared_personage_ids=[{personage_id}]"
        )


def list_photos(client, sid, subtype="a", max_pages=30, limit=0, start_page=1):
    """翻页采集剧照列表；max_pages<=0 表示不限页（安全上限 200 页）。"""
    photos = {}
    reported_total = None
    page_cap = max_pages if max_pages > 0 else 200
    start_page = max(1, int(start_page or 1))
    start_offset = (start_page - 1) * 30
    for page_idx in range(page_cap):
        page = start_page + page_idx
        start = start_offset + page_idx * 30
        url = PHOTOS_URL.format(sid=sid, start=start, subtype=subtype)
        r = client.get(url)
        if page_idx == 0:
            reported_total = parse_total_count(r.text)
        soup = BeautifulSoup(r.text, "html.parser")
        items = soup.select("li[data-id]")
        found = 0
        for li in items:
            pid = li.get("data-id")
            a = li.select_one("a[href*='/photos/photo/']")
            if not pid or not a:
                continue
            photos[pid] = {
                "photo_id": pid,
                "page": a.get("href"),
                "thumb": (li.select_one("img") or {}).get("src"),
            }
            found += 1
            if limit and len(photos) >= limit:
                break
        log(f"[list] page={page} start={start} +{found} total={len(photos)}")
        if (limit and len(photos) >= limit) or found < 30:
            break
        client.sleep_jitter()
    return photos, reported_total


def list_photos_by_personage(client, subject_id, personage_id, max_pages=3,
                             sortby="like", start_page=1):
    """按豆瓣影人 ID 直接拉取该演员剧照列表，并从缩略图直接推导 l/public CDN URL（跳过详情页）。"""
    photos = {}
    reported_total = None
    page_cap = max_pages if max_pages and max_pages > 0 else 50
    start_page = max(1, int(start_page or 1))
    start_offset = (start_page - 1) * 30
    for page_idx in range(page_cap):
        page = start_page + page_idx
        start = start_offset + page_idx * 30
        url = _format_personage_url(subject_id, personage_id, start=start, sortby=sortby)
        r = client.get(url)
        if page_idx == 0:
            reported_total = parse_total_count(r.text)
        soup = BeautifulSoup(r.text, "html.parser")
        items = soup.select("li[data-id]")
        found = 0
        for li in items:
            pid = li.get("data-id")
            a = li.select_one("a[href*='/photos/photo/']")
            if not pid:
                continue
            thumb = (li.select_one("img") or {}).get("src") or ""
            page_url = a.get("href") if a else f"https://movie.douban.com/photos/photo/{pid}/"
            photos[pid] = {
                "photo_id": pid,
                "page": page_url,
                "thumb": thumb,
                "image_url": _derive_large_photo_url(thumb),
                "personage_id": str(personage_id),
            }
            found += 1
        log(f"[list-personage:{personage_id}] page={page} start={start} +{found} total={len(photos)}")
        if found < 30:
            break
        client.sleep_jitter()
    return photos, reported_total


def parse_detail(html):
    m = re.search(r"APPEARED_CELEBRITIES:\s*(\[[^\]]*\])", html)
    celebs = json.loads(m.group(1)) if m else []
    main = None
    soup = BeautifulSoup(html, "html.parser")
    for img in soup.select("img"):
        src = img.get("src") or ""
        if re.search(r"/view/photo/[lm]/public/", src):
            main = src
            break
    return celebs, main


def infer_subject_id(root):
    for fname in ("_演员角色对照.csv", "_抓取清单.csv", "README.md"):
        p = os.path.join(root, fname)
        if not os.path.isfile(p):
            continue
        try:
            with open(p, encoding="utf-8-sig") as f:
                m = re.search(r"/subject/(\d+)/", f.read(4096))
                if m:
                    return m.group(1)
        except OSError:
            pass
    return None


def write_readme(out_dir, sid, stage, extra=""):
    sid_str = sid or "unknown"
    text = f"""# 演员-人物照片

更新时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}
豆瓣条目：<https://movie.douban.com/subject/{sid_str}/>
来源剧照页：<https://movie.douban.com/subject/{sid_str}/photos?type=S&start=0&sortby=actor&size=a&subtype=a&appeared_personage_ids=[]>

## 目录规则

- `<演员名字>-<人物名字>/`：按每张剧照详情页的豆瓣 `APPEARED_CELEBRITIES` 标注归类，
  角色名取自豆瓣演职员页（可含正片 `ffmpeg` 补帧）。
- `未标注人物/`：豆瓣未标注出演者的剧照，不猜测身份。
- `_非角色/`：演职员页中存在但无角色名的条目。
- `_待核验/`：剧照标注中出现、但演职员页查不到的姓名。
- `_人物拼图/`：每位演员的保留图拼接大图（PNG、原分辨率不缩放）。
- `_抓取清单.csv`：页码、原始地址、SHA-256、尺寸、标注演员、重复标记与保留状态。

## 边界

- 演员归类是豆瓣元数据，未逐张视听核验；素材存在不等于身份、同期或剧情已核实。
- 图片版权归豆瓣及剧方所有，仅供本项目制作参考。

{extra}
"""
    with open(os.path.join(out_dir, "README.md"), "w", encoding="utf-8") as f:
        f.write(text)


def load_existing_manifest(manifest_path):
    if not os.path.isfile(manifest_path):
        return {}
    try:
        with open(manifest_path, encoding="utf-8-sig") as f:
            return {r["photo_id"]: r for r in csv.DictReader(f) if r.get("photo_id")}
    except Exception:  # noqa: BLE001
        return {}


def load_existing_cast(cast_path):
    if not os.path.isfile(cast_path):
        return {}, [], {}
    try:
        with open(cast_path, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        cast = {}
        cast_by_id = {}
        for r in rows:
            name = r.get("演员")
            role = r.get("角色") or None
            cid = r.get("影人ID") or ""
            if name and (name not in cast or (role and not cast[name])):
                cast[name] = role
            if cid and name and (cid not in cast_by_id or (role and not cast_by_id[cid][1])):
                cast_by_id[cid] = (name, role)
        return cast, rows, cast_by_id
    except Exception:  # noqa: BLE001
        return {}, [], {}


def actor_dirs(root):
    return [d for d in sorted(os.listdir(root))
            if os.path.isdir(os.path.join(root, d)) and not d.startswith("_")]


def list_images_in_dir(d):
    return [f for f in sorted(os.listdir(d))
            if os.path.isfile(os.path.join(d, f)) and f.lower().endswith(IMAGE_EXTS)]


def build_contact_sheets(root, out_dir=None, thumb=260, tile=4, quality=75,
                         include_unlabeled=False, include_duplicates=False,
                         max_per_sheet=24, max_sheets_per_actor=0,
                         include_non_role=False):
    """生成低体积去重联系表；超过 max_per_sheet 时自动分页为 `<目录>_p1.jpg`、`_p2.jpg`。"""
    tool("montage")
    out_dir = os.path.abspath(out_dir or os.path.join(root, "_联系表"))
    os.makedirs(out_dir, exist_ok=True)
    top_dirs = [d for d in actor_dirs(root) if d != "未标注人物"]
    entries = [(d, os.path.join(root, d), d, False) for d in top_dirs]

    non_role_root = os.path.join(root, "_非角色")
    non_role_subdirs = []
    if os.path.isdir(non_role_root):
        non_role_subdirs = [
            d for d in sorted(os.listdir(non_role_root))
            if os.path.isdir(os.path.join(non_role_root, d)) and not d.startswith("_")
        ]
    auto_non_role = bool(non_role_subdirs) and (len(non_role_subdirs) > len(top_dirs))
    if non_role_subdirs and (include_non_role or auto_non_role):
        if auto_non_role and not include_non_role:
            log(f"[sheet] 检测到 _非角色/ ({len(non_role_subdirs)}) 多于顶层角色目录 ({len(top_dirs)})，自动纳入联系表")
        for sub in non_role_subdirs:
            entries.append((
                os.path.join("_非角色", sub),
                os.path.join(non_role_root, sub),
                f"_非角色_{sub}",
                True,
            ))

    if include_unlabeled and os.path.isdir(os.path.join(root, "未标注人物")):
        entries.append(("未标注人物", os.path.join(root, "未标注人物"), "未标注人物", False))

    font = pick_montage_font()
    results = []
    for d, folder, sheet_base, is_non_role in entries:
        raw_files = list_images_in_dir(folder)
        if not raw_files:
            continue
        files = []
        seen_sha = set()
        skipped_dups = 0
        for fname in raw_files:
            full = os.path.join(folder, fname)
            if not include_duplicates:
                sha = file_sha256(full)
                if sha in seen_sha:
                    skipped_dups += 1
                    continue
                seen_sha.add(sha)
            files.append(full)

        if not files:
            continue

        # 清理同名旧联系表（避免从单页切到分页或反之留下陈旧文件）
        single_old = os.path.join(out_dir, f"{sheet_base}.jpg")
        if os.path.exists(single_old):
            os.remove(single_old)
        for existing_f in os.listdir(out_dir):
            if existing_f.startswith(f"{sheet_base}_p") and existing_f.endswith(".jpg"):
                os.remove(os.path.join(out_dir, existing_f))

        per_page = max_per_sheet if (max_per_sheet and max_per_sheet > 0) else len(files)
        chunks = [files[i:i + per_page] for i in range(0, len(files), per_page)]
        total_pages = len(chunks)
        if max_sheets_per_actor and max_sheets_per_actor > 0:
            chunks = chunks[:max_sheets_per_actor]

        for page_idx, chunk in enumerate(chunks, 1):
            suffix = "" if total_pages == 1 else f"_p{page_idx}"
            out = os.path.join(out_dir, f"{sheet_base}{suffix}.jpg")
            cmd = ["montage", "-font", font, "-pointsize", "14",
                   "-fill", "white", "-background", "#1a1a1a", "-label", "%f",
                   *chunk,
                   "-thumbnail", f"{thumb}x{thumb}>",
                   "-geometry", f"{thumb}x{thumb}+6+6",
                   "-tile", f"{tile}x",
                   "-quality", str(quality),
                   out]
            subprocess.run(cmd, check=True)
            sz_kb = round(os.path.getsize(out) / 1024, 1)
            results.append({
                "actor_dir": d,
                "sheet": out,
                "page": page_idx,
                "total_pages": total_pages,
                "total_unique": len(files),
                "shown": len(chunk),
                "skipped_duplicates": skipped_dups if page_idx == 1 else 0,
                "size_kb": sz_kb,
                "is_non_role": is_non_role,
            })
            dup_msg = f"（折叠 {skipped_dups} 张重复图）" if (skipped_dups and page_idx == 1) else ""
            page_msg = f"[{page_idx}/{total_pages}] " if total_pages > 1 else ""
            log(f"[sheet] {out}  {page_msg}{len(chunk)} 张 {sz_kb}KB {dup_msg}")
    return results


def cmd_inspect(args):
    sid = str(args.subject_id)
    if not sid.isdigit():
        sys.exit("subject-id 必须是豆瓣数字条目 ID")
    role_map_paths = getattr(args, "role_map", None)
    role_map = load_role_map(role_map_paths) if role_map_paths else None
    client = DoubanClient(
        delay=args.delay,
        retries=args.retries,
        cookie_path=args.cookie_cache,
        cookie_file=args.cookie_file,
    )
    try:
        cast, _, _ = fetch_cast(client, sid, cast_only=args.cast_only, role_map=role_map)
        photos, reported_total = list_photos(client, sid, subtype=args.subtype,
                                             max_pages=1, limit=30)
    except NetworkBlockedError as exc:
        log(f"[env] {exc}")
        sys.exit(EXIT_NETWORK_BLOCKED)
    except DoubanNotFoundError as exc:
        log(f"[not-found] {exc}")
        sys.exit(EXIT_NOT_FOUND)
    except DoubanGateBlockedError as exc:
        log(f"[gate] {exc}")
        sys.exit(EXIT_GATE_BLOCKED)

    roles = [{"actor": k, "role": v} for k, v in cast.items() if v]
    non_roles = [k for k, v in cast.items() if not v]
    result = {
        "subject_id": sid,
        "subtype": args.subtype,
        "cast_only": args.cast_only,
        "reported_total": reported_total,
        "page1_count": len(photos),
        "cast_total": len(cast),
        "actors_with_roles": roles,
        "non_role_crew": non_roles,
    }
    if args.json:
        emit_json(result)
    else:
        log(f"[inspect] subject={sid} 页面总数={reported_total or '未知'} "
            f"第1页={len(photos)} 演职员={len(cast)}（有角色 {len(roles)} 人）")
        for r in roles:
            print(f"  {r['actor']}-{r['role']}")


def _resolve_celeb_identity(c, cast, cast_by_id):
    cid = str(c.get("id") or "").strip()
    raw_title = c.get("title", "")
    name = cn_name(raw_title)
    if cid and cid in cast_by_id:
        mapped_name, mapped_role = cast_by_id[cid]
        return mapped_name or name, mapped_role, cid
    return name, cast.get(name), cid


def _apply_role_map_to_cast(cast, cast_by_id, role_map):
    if not role_map:
        return
    for actor, role in role_map.items():
        if actor and role:
            cast[actor] = role
    for cid, (name, role) in list(cast_by_id.items()):
        if name in role_map and role_map[name]:
            cast_by_id[cid] = (name, role_map[name])


def _ext_from_url(url, default=".jpg"):
    if not url:
        return default
    m = re.search(r"\.(webp|png|jpe?g)(?:\?.*)?$", url, re.IGNORECASE)
    if not m:
        return default
    ext = m.group(1).lower()
    return ".jpg" if ext == "jpeg" else f".{ext}"


def _cmd_fetch_from_browser_json(args, json_path):
    """离线桥接：从浏览器导出的 JSON 并发下载剧照并路由到对应演员目录。"""
    if not os.path.isfile(json_path):
        sys.exit(f"browser JSON 文件不存在：{json_path}")
    with open(json_path, encoding="utf-8") as f:
        payload = json.load(f)

    sid = str(getattr(args, "subject_id", "") or "")
    json_cast = None
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get("photos") or payload.get("stills") or payload.get("items") or []
        json_cast = payload.get("cast")
        if not sid and payload.get("subject_id"):
            sid = str(payload["subject_id"])
    else:
        sys.exit("browser JSON 必须是 list 或包含 photos/stills 字段的 dict")

    out = os.path.abspath(args.out)
    manifest_path = os.path.join(out, "_抓取清单.csv")
    resume = (not getattr(args, "no_resume", False)) and os.path.isfile(manifest_path)
    if os.path.isdir(out) and os.listdir(out) and not getattr(args, "force", False) and not resume:
        sys.exit(f"输出目录非空且无可续传清单：{out}（确认覆盖请加 --force）")
    os.makedirs(out, exist_ok=True)

    role_map_paths = getattr(args, "role_map", None)
    role_map = load_role_map(role_map_paths) if role_map_paths else {}
    cast = {}
    if isinstance(json_cast, dict):
        for k, v in json_cast.items():
            if k:
                cast[cn_name(k)] = v
    elif isinstance(json_cast, list):
        for row in json_cast:
            if isinstance(row, dict):
                nm = cn_name(row.get("actor") or row.get("name") or "")
                rl = row.get("role") or None
                if nm:
                    cast[nm] = rl
    for k, v in (role_map or {}).items():
        if k and v:
            cast[k] = v

    actor_filter = parse_actor_filter(getattr(args, "actors", None))
    per_actor_cap = max(0, getattr(args, "per_actor_cap", 0) or 0)
    img_workers = max(1, getattr(args, "img_workers", 6) or 6)

    album = os.path.join(out, "_全部剧照")
    os.makedirs(album, exist_ok=True)
    existing = load_existing_manifest(manifest_path) if resume else {}

    records = [None] * len(items)
    seen_sha = {}
    actor_counts = {}
    stats = {
        "total": len(items), "downloaded": 0, "reused": 0,
        "skipped_filter": 0, "skipped_unlabeled": 0,
        "skipped_cap": 0, "duplicates": 0, "failed": 0,
    }

    pending = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        order = idx + 1
        raw_pid = str(item.get("photo_id") or item.get("pid") or item.get("id") or f"item{order:03d}").strip()
        pid = re.sub(r"^p(?=\d+$)", "", raw_pid)
        raw_url = (
            item.get("img_url") or item.get("image_url") or item.get("url")
            or item.get("thumb_url") or item.get("thumb") or ""
        ).strip()
        img_url = _derive_large_photo_url(raw_url)
        page_url = item.get("page") or (f"https://movie.douban.com/photos/photo/{pid}/" if pid.isdigit() else "")

        actor_folder = (item.get("actor_folder") or item.get("folder") or "").strip()
        actor_raw = (item.get("actor") or item.get("name") or item.get("celebs") or "").strip()
        role_raw = (item.get("role") or "").strip()

        if actor_folder:
            folder_target = safe_name(actor_folder)
            actor_name = actor_raw or folder_target.split("-", 1)[0]
            role_name = role_raw or (folder_target.split("-", 1)[1] if "-" in folder_target else "")
        elif actor_raw:
            if "-" in actor_raw and not role_raw:
                folder_target = safe_name(actor_raw)
                actor_name, role_name = actor_raw.split("-", 1)
            else:
                actor_name = cn_name(actor_raw) or actor_raw
                role_name = role_raw or cast.get(actor_name) or ""
                folder_target = f"{safe_name(actor_name)}-{safe_name(role_name)}" if role_name else safe_name(actor_name)
        else:
            folder_target = "未标注人物"
            actor_name = ""
            role_name = ""

        if actor_filter is not None:
            match_key = cn_name(actor_name) if actor_name else ""
            if match_key not in actor_filter and actor_name not in actor_filter and folder_target not in actor_filter:
                records[idx] = {
                    "order": order, "photo_id": pid, "page": page_url,
                    "image_url": img_url, "file": "", "sha256": "", "dims": "",
                    "celebs": actor_name, "roles": role_name, "duplicate_of": "",
                    "note": "非目标演员（已跳过下载）",
                }
                stats["skipped_filter"] += 1
                continue

        if per_actor_cap > 0 and folder_target != "未标注人物":
            if actor_counts.get(folder_target, 0) >= per_actor_cap:
                records[idx] = {
                    "order": order, "photo_id": pid, "page": page_url,
                    "image_url": img_url, "file": "", "sha256": "", "dims": "",
                    "celebs": actor_name, "roles": role_name, "duplicate_of": "",
                    "note": f"已达单角色上限 {per_actor_cap}（跳过下载）",
                }
                stats["skipped_cap"] += 1
                continue
            actor_counts[folder_target] = actor_counts.get(folder_target, 0) + 1

        prev = existing.get(pid)
        if prev and prev.get("file") and os.path.isfile(os.path.join(out, prev["file"])):
            prev["order"] = order
            records[idx] = prev
            if prev.get("sha256"):
                seen_sha.setdefault(prev["sha256"], pid)
            stats["reused"] += 1
            continue

        ext = _ext_from_url(img_url, default=".jpg")
        fname = safe_name(item["filename"]) if item.get("filename") else f"{order:03d}_{safe_name(pid)}{ext}"
        img_path = os.path.join(album, fname)
        pending.append((idx, order, pid, page_url, img_url, fname, img_path, folder_target, actor_name, role_name))

    with ThreadPoolExecutor(max_workers=img_workers) as img_pool:
        fut_map = {}
        for entry in pending:
            idx, order, pid, page_url, img_url, fname, img_path, folder_target, actor_name, role_name = entry
            referer = page_url or (f"https://movie.douban.com/subject/{sid}/photos" if sid else "https://movie.douban.com/")
            fut = img_pool.submit(_download_with_ext_fallback, img_url, referer, img_path, None)
            fut_map[fut] = entry

        for fut in as_completed(fut_map):
            idx, order, pid, page_url, img_url, fname, img_path, folder_target, actor_name, role_name = fut_map[fut]
            ok, err, used_url = fut.result()
            if not ok:
                records[idx] = {
                    "order": order, "photo_id": pid, "page": page_url,
                    "image_url": used_url, "file": "", "sha256": "", "dims": "",
                    "celebs": actor_name, "roles": role_name, "duplicate_of": "",
                    "note": f"图片下载失败（{err}）",
                }
                stats["failed"] += 1
                log(f"[browser-json] {pid} 下载失败：{err}")
                continue

            # 若回退扩展名导致实际格式与文件名扩展名不一致，同步重命名扩展名
            actual_fmt = file_image_format(img_path)
            if actual_fmt:
                want_ext = ".jpg" if actual_fmt == "jpeg" else f".{actual_fmt}"
                cur_base, cur_ext = os.path.splitext(img_path)
                if cur_ext.lower() != want_ext and not (cur_ext.lower() == ".jpeg" and want_ext == ".jpg"):
                    new_path = cur_base + want_ext
                    os.replace(img_path, new_path)
                    img_path = new_path
                    fname = os.path.basename(new_path)

            sha = file_sha256(img_path)
            dims = image_dims(img_path)
            dup_of = ""
            if sha in seen_sha:
                dup_of = seen_sha[sha]
                stats["duplicates"] += 1
            else:
                seen_sha[sha] = pid

            dest_dir = os.path.join(out, folder_target)
            os.makedirs(dest_dir, exist_ok=True)
            link_or_copy(img_path, os.path.join(dest_dir, fname))

            note_parts = ["来源：browser-json"]
            if dup_of:
                note_parts.append(f"重复图（同 {dup_of}）")
            records[idx] = {
                "order": order, "photo_id": pid, "page": page_url,
                "image_url": used_url, "file": os.path.relpath(img_path, out),
                "sha256": sha, "dims": dims,
                "celebs": actor_name, "roles": role_name,
                "duplicate_of": dup_of, "note": "；".join(note_parts),
            }
            stats["downloaded"] += 1
            log(f"[browser-json] [{order:03d}/{len(items)}] {pid} -> {folder_target} {dims}")

    records = [r for r in records if r is not None]
    fields = ["order", "photo_id", "page", "image_url", "file", "sha256",
              "dims", "celebs", "roles", "duplicate_of", "note"]
    with open(manifest_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(records)

    write_readme(out, sid or "browser-json", "fetch")
    log(f"[done] browser-json 写入 {len(records)} 条记录 -> {manifest_path}"
        f"（新下载 {stats['downloaded']}，复用 {stats['reused']}，失败 {stats['failed']}）")

    sheets = []
    if getattr(args, "with_sheets", False):
        sheets = build_contact_sheets(
            out, thumb=getattr(args, "thumb", 260),
            tile=getattr(args, "sheet_tile", 4),
            quality=getattr(args, "quality", 75),
            include_unlabeled=getattr(args, "include_unlabeled", False),
            max_per_sheet=getattr(args, "max_per_sheet", 24),
            max_sheets_per_actor=getattr(args, "max_sheets_per_actor", 0),
            include_non_role=getattr(args, "include_non_role", False),
        )

    if getattr(args, "json", False):
        emit_json({
            "out_dir": out,
            "subject_id": sid,
            "mode": "from_browser_json",
            "source_json": os.path.abspath(json_path),
            "scanned_total": len(items),
            "stats": stats,
            "actor_dirs": actor_dirs(out),
            "sheets": sheets,
            "non_role_included": any(s.get("is_non_role") for s in sheets),
        })
    else:
        print(out)


def cmd_fetch(args):
    from_browser_json = getattr(args, "from_browser_json", None)
    if from_browser_json:
        return _cmd_fetch_from_browser_json(args, from_browser_json)

    sid = str(args.subject_id)
    if not sid.isdigit():
        sys.exit("subject-id 必须是豆瓣数字条目 ID")
    out = os.path.abspath(args.out)
    manifest_path = os.path.join(out, "_抓取清单.csv")
    cast_path = os.path.join(out, "_演员角色对照.csv")

    resume = (not args.no_resume) and os.path.isfile(manifest_path)
    if os.path.isdir(out) and os.listdir(out) and not args.force and not resume:
        sys.exit(f"输出目录非空且无可续传清单：{out}（确认覆盖请加 --force）")
    os.makedirs(out, exist_ok=True)

    role_map_paths = getattr(args, "role_map", None)
    role_map = load_role_map(role_map_paths) if role_map_paths else None
    actor_filter = parse_actor_filter(args.actors)
    start_page = max(1, int(getattr(args, "start_page", 1) or 1))
    cookie_path = args.cookie_cache or os.path.join(out, COOKIE_FILE)
    client = DoubanClient(
        delay=args.delay,
        retries=args.retries,
        cookie_path=cookie_path,
        cookie_file=args.cookie_file,
    )

    try:
        if resume and os.path.isfile(cast_path):
            cast, cast_rows, cast_by_id = load_existing_cast(cast_path)
            if not cast:
                cast, cast_rows, cast_by_id = fetch_cast(
                    client, sid, cast_only=args.cast_only, role_map=role_map
                )
            else:
                _apply_role_map_to_cast(cast, cast_by_id, role_map)
                log(f"[cast] 复用已有演职员表（{len(cast)} 条）")
        else:
            cast, cast_rows, cast_by_id = fetch_cast(
                client, sid, cast_only=args.cast_only, role_map=role_map
            )
            log(f"[cast] {len(cast)} 条演职员记录（cast_only={args.cast_only}）")

        explicit_by_personage = bool(getattr(args, "by_personage", False))
        no_by_personage = bool(getattr(args, "no_by_personage", False))
        matched_personages = []
        if actor_filter is not None:
            for cid, (nm, rl) in cast_by_id.items():
                if nm in actor_filter or cn_name(nm) in actor_filter:
                    matched_personages.append((cid, nm, rl))
        elif explicit_by_personage:
            for cid, (nm, rl) in cast_by_id.items():
                if rl:
                    matched_personages.append((cid, nm, rl))
            if not matched_personages:
                matched_personages = [(cid, nm, rl) for cid, (nm, rl) in cast_by_id.items()]

        use_by_personage = (not no_by_personage) and (
            explicit_by_personage or (actor_filter is not None and bool(matched_personages))
        )

        reported_total = None
        by_personage_photos = {}
        if use_by_personage and matched_personages:
            log(f"[by-personage] 按影人直抓模式：目标 {len(matched_personages)} 位演员（跳过详情页扫描）")
            p_max_pages = args.max_pages if (args.max_pages and args.max_pages > 0) else 3
            sortby = getattr(args, "sortby", "like") or "like"
            for cid, nm, rl in matched_personages:
                p_photos, p_total = list_photos_by_personage(
                    client, sid, cid, max_pages=p_max_pages,
                    sortby=sortby, start_page=start_page,
                )
                if p_total:
                    reported_total = (reported_total or 0) + p_total
                for pid, info in p_photos.items():
                    if pid not in by_personage_photos:
                        entry = dict(info)
                        entry["names"] = [nm]
                        entry["roles"] = [rl]
                        by_personage_photos[pid] = entry
                    else:
                        if nm not in by_personage_photos[pid]["names"]:
                            by_personage_photos[pid]["names"].append(nm)
                            by_personage_photos[pid]["roles"].append(rl)
            photos = by_personage_photos
        else:
            use_by_personage = False
            photos, reported_total = list_photos(
                client, sid, subtype=args.subtype,
                max_pages=args.max_pages, limit=args.limit,
                start_page=start_page,
            )
    except NetworkBlockedError as exc:
        log(f"[env] {exc}")
        sys.exit(EXIT_NETWORK_BLOCKED)
    except DoubanNotFoundError as exc:
        log(f"[not-found] {exc}")
        sys.exit(EXIT_NOT_FOUND)
    except DoubanGateBlockedError as exc:
        log(f"[gate] {exc}")
        sys.exit(EXIT_GATE_BLOCKED)

    truncated = bool((not use_by_personage) and reported_total and len(photos) < reported_total)
    missing_count = max(0, (reported_total or 0) - len(photos)) if truncated else 0
    if truncated and not args.limit:
        log(f"[warn] 页面标注共 {reported_total} 张，受 max_pages={args.max_pages} 限制仅抓前 {len(photos)} 张"
            f"（未扫描 {missing_count} 张；可传 --max-pages 0 全量抓取）")
    else:
        log(f"[total] 待处理 {len(photos)} 张剧照（页面标注总数：{reported_total or '未知'}）")

    existing = load_existing_manifest(manifest_path) if resume else {}
    album = os.path.join(out, "_全部剧照")
    os.makedirs(album, exist_ok=True)

    records = [None] * len(photos)
    seen_sha = {}
    actor_counts = {}
    futures = {}
    per_actor_cap = max(0, getattr(args, "per_actor_cap", 0) or 0)
    detail_workers = max(1, getattr(args, "detail_workers", 4) or 1)

    stats = {"total": len(photos), "downloaded": 0, "reused": 0,
             "skipped_filter": 0, "skipped_unlabeled": 0,
             "skipped_cap": 0, "duplicates": 0, "failed": 0}

    photo_items = list(photos.items())
    pending_details = []
    pending_direct = []

    for idx, (pid, info) in enumerate(photo_items):
        order = idx + 1
        ext = _ext_from_url(info.get("image_url") or info.get("thumb"), default=".webp")
        fname = f"{order:03d}_{pid}{ext if use_by_personage else '.webp'}"
        img_path = os.path.join(album, fname)
        prev = existing.get(pid)
        if prev and prev.get("file"):
            prev_full = os.path.join(out, prev["file"])
            if os.path.isfile(prev_full):
                prev["order"] = order
                records[idx] = prev
                if prev.get("sha256"):
                    seen_sha.setdefault(prev["sha256"], pid)
                for n in [x.strip() for x in (prev.get("celebs") or "").split("、") if x.strip()]:
                    actor_counts[n] = actor_counts.get(n, 0) + 1
                stats["reused"] += 1
                continue
        if use_by_personage:
            pending_direct.append((idx, order, pid, info, fname, img_path))
        else:
            pending_details.append((idx, order, pid, info, fname, img_path))

    def _fetch_detail(item):
        idx, order, pid, info, fname, img_path = item
        detail = client.get(info["page"], paced=True)
        return idx, order, pid, info, fname, img_path, detail.text

    with ThreadPoolExecutor(max_workers=detail_workers) as detail_pool, \
            ThreadPoolExecutor(max_workers=max(1, args.img_workers)) as img_pool:
        if use_by_personage:
            cookies_snapshot = client.cookies_dict()
            for idx, order, pid, info, fname, img_path in pending_direct:
                names = info.get("names") or []
                roles = info.get("roles") or []
                main = info.get("image_url") or _derive_large_photo_url(info.get("thumb") or "")
                if per_actor_cap > 0 and names:
                    relevant = [n for n in names if (actor_filter is None or n in actor_filter)]
                    if relevant and all(actor_counts.get(n, 0) >= per_actor_cap for n in relevant):
                        records[idx] = {
                            "order": order, "photo_id": pid, "page": info["page"],
                            "image_url": main, "file": "", "sha256": "", "dims": "",
                            "celebs": "、".join(names),
                            "roles": "、".join(r or "" for r in roles),
                            "duplicate_of": "",
                            "note": f"已达单角色上限 {per_actor_cap}（跳过下载）",
                        }
                        stats["skipped_cap"] += 1
                        continue
                    for n in relevant:
                        actor_counts[n] = actor_counts.get(n, 0) + 1
                ifut = img_pool.submit(
                    _download_with_ext_fallback, main, info["page"], img_path, cookies_snapshot
                )
                futures[ifut] = (idx, order, pid, info, main, fname, img_path, names, roles, True)
        else:
            detail_futures = {}
            for item in pending_details:
                fut = detail_pool.submit(_fetch_detail, item)
                detail_futures[fut] = item

            for dfut in as_completed(detail_futures):
                idx, order, pid, info, fname, img_path = detail_futures[dfut]
                try:
                    _, _, _, _, _, _, html_text = dfut.result()
                except NetworkBlockedError as exc:
                    log(f"[env] {exc}")
                    sys.exit(EXIT_NETWORK_BLOCKED)
                except DoubanNotFoundError as exc:
                    log(f"[not-found] {exc}")
                    sys.exit(EXIT_NOT_FOUND)
                except DoubanGateBlockedError as exc:
                    log(f"[gate] {exc}")
                    sys.exit(EXIT_GATE_BLOCKED)
                except Exception as exc:  # noqa: BLE001
                    log(f"[detail] {pid} 失败：{exc}")
                    records[idx] = {
                        "order": order, "photo_id": pid, "page": info["page"],
                        "image_url": "", "file": "", "sha256": "", "dims": "",
                        "celebs": "", "roles": "", "duplicate_of": "",
                        "note": "详情页抓取失败",
                    }
                    stats["failed"] += 1
                    continue

                celebs, main = parse_detail(html_text)
                resolved = [_resolve_celeb_identity(c, cast, cast_by_id)
                            for c in celebs if c.get("title")]
                names = [r[0] for r in resolved if r[0]]
                roles = [r[1] for r in resolved if r[0]]
                if not main:
                    main = _derive_large_photo_url(info["thumb"] or "")

                if args.only_labeled and not names:
                    records[idx] = {
                        "order": order, "photo_id": pid, "page": info["page"],
                        "image_url": main, "file": "", "sha256": "", "dims": "",
                        "celebs": "", "roles": "", "duplicate_of": "",
                        "note": "未标注人物（已跳过下载）",
                    }
                    stats["skipped_unlabeled"] += 1
                    log(f"[{order:03d}/{len(photos)}] {pid} 未标注 -> 跳过下载")
                    continue

                if actor_filter is not None:
                    matched = [n for n in names if n in actor_filter]
                    if not matched:
                        records[idx] = {
                            "order": order, "photo_id": pid, "page": info["page"],
                            "image_url": main, "file": "", "sha256": "", "dims": "",
                            "celebs": "、".join(names),
                            "roles": "、".join(r or "" for r in roles),
                            "duplicate_of": "",
                            "note": "非目标演员（已跳过下载）",
                        }
                        stats["skipped_filter"] += 1
                        log(f"[{order:03d}/{len(photos)}] {pid} {'、'.join(names) or '未标注'} -> 过滤跳过")
                        continue

                if per_actor_cap > 0 and names:
                    relevant = [n for n in names if (actor_filter is None or n in actor_filter)]
                    if relevant and all(actor_counts.get(n, 0) >= per_actor_cap for n in relevant):
                        records[idx] = {
                            "order": order, "photo_id": pid, "page": info["page"],
                            "image_url": main, "file": "", "sha256": "", "dims": "",
                            "celebs": "、".join(names),
                            "roles": "、".join(r or "" for r in roles),
                            "duplicate_of": "",
                            "note": f"已达单角色上限 {per_actor_cap}（跳过下载）",
                        }
                        stats["skipped_cap"] += 1
                        continue
                    for n in relevant:
                        actor_counts[n] = actor_counts.get(n, 0) + 1

                cookies_snapshot = client.cookies_dict()
                ifut = img_pool.submit(download_image_standalone, main, info["page"],
                                       img_path, cookies_snapshot)
                futures[ifut] = (idx, order, pid, info, main, fname, img_path, names, roles, False)

        for fut in as_completed(futures):
            idx, order, pid, info, main, fname, img_path, names, roles, is_fallback = futures[fut]
            if is_fallback:
                ok, err, main = fut.result()
            else:
                ok, err = fut.result()
            if not ok:
                records[idx] = {
                    "order": order, "photo_id": pid, "page": info["page"],
                    "image_url": main, "file": "", "sha256": "", "dims": "",
                    "celebs": "、".join(names),
                    "roles": "、".join(r or "" for r in roles),
                    "duplicate_of": "",
                    "note": f"图片下载失败（{err}）",
                }
                stats["failed"] += 1
                log(f"[{order:03d}/{len(photos)}] {pid} 图片失败：{err}")
                continue

            sha = file_sha256(img_path)
            dims = image_dims(img_path)
            dup_of = ""
            if sha in seen_sha:
                dup_of = seen_sha[sha]
                stats["duplicates"] += 1
            else:
                seen_sha[sha] = pid

            targets = []
            for name, role in zip(names, roles):
                if actor_filter is not None and name not in actor_filter:
                    continue
                if role:
                    targets.append(f"{safe_name(name)}-{safe_name(role)}")
                elif name in cast:
                    targets.append(os.path.join("_非角色", safe_name(name)))
                else:
                    targets.append(os.path.join("_待核验", safe_name(name)))
            if not targets:
                targets = ["未标注人物"]

            for t in targets:
                dest_dir = os.path.join(out, t)
                os.makedirs(dest_dir, exist_ok=True)
                link_or_copy(img_path, os.path.join(dest_dir, fname))

            note_parts = []
            if use_by_personage:
                note_parts.append("按影人直抓")
            if not names:
                note_parts.append("豆瓣未标注出演者")
            if dup_of:
                note_parts.append(f"重复图（同 {dup_of}）")
            records[idx] = {
                "order": order, "photo_id": pid, "page": info["page"],
                "image_url": main, "file": os.path.relpath(img_path, out),
                "sha256": sha, "dims": dims,
                "celebs": "、".join(names),
                "roles": "、".join(r or "" for r in roles),
                "duplicate_of": dup_of,
                "note": "；".join(note_parts),
            }
            stats["downloaded"] += 1
            dup_tag = f" [DUP={dup_of}]" if dup_of else ""
            log(f"[{order:03d}/{len(photos)}] {pid} {'、'.join(names) or '未标注'} {dims}{dup_tag}")

    records = [r for r in records if r is not None]
    fields = ["order", "photo_id", "page", "image_url", "file", "sha256",
              "dims", "celebs", "roles", "duplicate_of", "note"]
    with open(manifest_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(records)

    with open(cast_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["演员", "角色", "影人ID", "演职员页原文", "来源"], extrasaction="ignore")
        w.writeheader()
        w.writerows(cast_rows)

    write_readme(out, sid, "fetch")
    log(f"[done] {len(records)} 条记录 -> {manifest_path}（新下载 {stats['downloaded']}，"
        f"续传复用 {stats['reused']}，过滤跳过 {stats['skipped_filter'] + stats['skipped_unlabeled'] + stats['skipped_cap']}，"
        f"重复图 {stats['duplicates']}，失败 {stats['failed']}）")

    sheets = []
    if args.with_sheets:
        sheets = build_contact_sheets(
            out, thumb=args.thumb, tile=args.sheet_tile, quality=args.quality,
            include_unlabeled=args.include_unlabeled,
            max_per_sheet=getattr(args, "max_per_sheet", 24),
            max_sheets_per_actor=getattr(args, "max_sheets_per_actor", 0),
            include_non_role=getattr(args, "include_non_role", False),
        )

    if args.json:
        emit_json({
            "out_dir": out,
            "subject_id": sid,
            "mode": "by_personage" if use_by_personage else "scan",
            "reported_total": reported_total,
            "scanned_total": len(photos),
            "truncated": truncated,
            "missing_count": missing_count,
            "cast_only": args.cast_only,
            "stats": stats,
            "actor_dirs": actor_dirs(out),
            "sheets": sheets,
            "non_role_included": any(s.get("is_non_role") for s in sheets),
        })
    else:
        print(out)


def cmd_sheets(args):
    root = os.path.abspath(args.dir)
    if not os.path.isdir(root):
        sys.exit(f"目录不存在：{root}")
    sheets = build_contact_sheets(
        root, out_dir=args.out, thumb=args.thumb, tile=args.tile,
        quality=args.quality, include_unlabeled=args.include_unlabeled,
        include_duplicates=args.include_duplicates,
        max_per_sheet=args.max_per_sheet,
        max_sheets_per_actor=args.max_sheets_per_actor,
        include_non_role=getattr(args, "include_non_role", False),
    )
    non_role_included = any(s.get("is_non_role") for s in sheets)
    if args.json:
        emit_json({
            "dir": root,
            "sheets": sheets,
            "non_role_included": non_role_included,
        })
    else:
        for s in sheets:
            print(f"{s['sheet']}\t{s['shown']} 张")


def load_keep(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if "keep" in data and isinstance(data["keep"], dict):
        raw_keep = data["keep"]
    elif "characters" in data and isinstance(data["characters"], dict):
        raw_keep = {
            k: v.get("keep", [])
            for k, v in data["characters"].items()
            if isinstance(v, dict) and isinstance(v.get("keep"), list)
        }
    else:
        sys.exit('keep.json 需要顶层 "keep" 字段（目录 -> 文件名列表）')
    keep = {safe_name(k): [safe_name(x) for x in v] for k, v in raw_keep.items()}
    for folder, files in keep.items():
        if len(files) > 4:
            sys.exit(f"{folder} 保留 {len(files)} 张，超过上限 4")
    return data, keep


def _extract_keep_map_from_data(data):
    """兼容顶层 keep 与 S3 characters.<actor>.keep 两种 schema。"""
    if not isinstance(data, dict):
        return {}
    out = {}
    if isinstance(data.get("keep"), dict):
        for k, v in data["keep"].items():
            if isinstance(v, list):
                out[k] = list(v)
    if isinstance(data.get("characters"), dict):
        for k, v in data["characters"].items():
            if isinstance(v, dict) and isinstance(v.get("keep"), list):
                out.setdefault(k, list(v["keep"]))
    return out


def _load_keep_order(root):
    keep_path = os.path.join(root, "keep.json")
    if not os.path.isfile(keep_path):
        return {}
    try:
        with open(keep_path, encoding="utf-8") as f:
            return _extract_keep_map_from_data(json.load(f))
    except Exception:  # noqa: BLE001
        return {}


def _load_actor_keep_order(folder_dir):
    actor_keep_path = os.path.join(folder_dir, "keep.json")
    if not os.path.isfile(actor_keep_path):
        return []
    try:
        with open(actor_keep_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [str(x) for x in data]
        if isinstance(data, dict):
            if isinstance(data.get("keep"), list):
                return [str(x) for x in data["keep"]]
            if isinstance(data.get("files"), list):
                return [str(x) for x in data["files"]]
    except Exception:  # noqa: BLE001
        pass
    return []


def _strip_order_prefix(fname):
    return re.sub(r"^\d{2}_", "", str(fname or ""))


def _resolve_keep_file(listed_name, disk_files):
    if not listed_name:
        return None
    if listed_name in disk_files:
        return listed_name
    stripped = _strip_order_prefix(listed_name)
    for f in disk_files:
        if _strip_order_prefix(f) == stripped:
            return f
    return None


def _update_keep_json(root, updates, source_map=None, collage_dims_map=None):
    """安全更新 <root>/keep.json（同时兼容 classic keep 与 S3 characters schema）。"""
    keep_path = os.path.join(root, "keep.json")
    data = {}
    if os.path.isfile(keep_path):
        try:
            with open(keep_path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
        except Exception:  # noqa: BLE001
            data = {}

    if "characters" in data and isinstance(data["characters"], dict):
        chars = data["characters"]
        for folder, files in updates.items():
            entry = chars.get(folder) if isinstance(chars.get(folder), dict) else {}
            entry["keep"] = list(files)
            entry["count"] = len(files)
            entry["collage"] = f"_人物拼图/{folder}.png"
            if source_map and folder in source_map:
                entry["source"] = source_map[folder]
            if collage_dims_map and folder in collage_dims_map:
                entry["collage_dims"] = collage_dims_map[folder]
            chars[folder] = entry
        if isinstance(data.get("keep"), dict):
            for folder, files in updates.items():
                data["keep"][folder] = list(files)
    else:
        keep_dict = data.get("keep") if isinstance(data.get("keep"), dict) else {}
        for folder, files in updates.items():
            keep_dict[folder] = list(files)
        data["keep"] = keep_dict

    with open(keep_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return keep_path


def _reconcile_manifest_csv(root, actor_files_map):
    """将演员目录中的实际文件同步回 _抓取清单.csv（若清单存在）。"""
    manifest_path = os.path.join(root, "_抓取清单.csv")
    if not os.path.isfile(manifest_path):
        return False
    with open(manifest_path, encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        orig_fields = list(reader.fieldnames or [])

    fields = list(orig_fields)
    for col in ("保留", "保留位置"):
        if col not in fields:
            fields.append(col)

    kept_by_pid = {}
    all_kept_paths = {}
    for folder, files in actor_files_map.items():
        for fname in files:
            rel = f"{folder}/{fname}"
            full = os.path.join(root, folder, fname)
            all_kept_paths[rel] = (folder, fname, full)
            m = re.search(r"(?:^|[_p])(\d{6,})\.[A-Za-z]+$", fname)
            if m:
                kept_by_pid.setdefault(m.group(1), []).append(rel)

    seen_rels = set()
    for r in rows:
        pid = str(r.get("photo_id") or "").strip()
        if pid and pid in kept_by_pid:
            locs = "; ".join(kept_by_pid[pid])
            r["保留"] = "是"
            r["保留位置"] = locs
            r["file"] = locs
            for rel in kept_by_pid[pid]:
                seen_rels.add(rel)
        elif r.get("保留位置"):
            valid_locs = [
                loc.strip() for loc in r["保留位置"].split(";")
                if loc.strip() and os.path.isfile(os.path.join(root, loc.strip()))
            ]
            if valid_locs:
                r["保留"] = "是"
                r["保留位置"] = "; ".join(valid_locs)
                r["file"] = r["保留位置"]
                seen_rels.update(valid_locs)
            else:
                r["保留"] = "否"
                r["保留位置"] = ""
                r["file"] = ""

    next_order = len(rows) + 1
    for rel, (folder, fname, full) in all_kept_paths.items():
        if rel in seen_rels or not os.path.isfile(full):
            continue
        actor_part = folder.split("-", 1)[0]
        role_part = folder.split("-", 1)[1] if "-" in folder else ""
        row = {k: "" for k in fields}
        row.update({
            "order": next_order,
            "photo_id": os.path.splitext(fname)[0],
            "file": rel,
            "sha256": file_sha256(full),
            "dims": image_dims(full),
            "celebs": actor_part,
            "roles": role_part,
            "保留": "是",
            "保留位置": rel,
            "note": "reconcile-manifest 同步",
        })
        rows.append(row)
        next_order += 1

    with open(manifest_path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    log(f"[reconcile] 已同步清单：{manifest_path}（{len(rows)} 条）")
    return True


def compose_actor_collage(root, folder, files, tile=2, gap=12):
    tool("montage")
    comp_dir = os.path.join(root, "_人物拼图")
    os.makedirs(comp_dir, exist_ok=True)
    out = os.path.join(comp_dir, f"{folder}.png")
    cmd = ["montage", "-background", "white", "-gravity", "NorthWest",
           "-tile", f"{tile}x", "-geometry", f"+{gap}+{gap}"]
    cmd += [os.path.join(root, folder, f) for f in files]
    cmd.append(out)
    subprocess.run(cmd, check=True)
    dims = image_dims(out)
    log(f"[composite] {folder}.png {dims}")
    return out, dims


def build_overview_preview(root, max_width=1600, quality=80):
    """将所有演员拼图合成单张低体积总览图，避免主对话读入多张十几 MB 原图。"""
    comp_dir = os.path.join(root, "_人物拼图")
    if not os.path.isdir(comp_dir):
        return None
    pngs = [os.path.join(comp_dir, f) for f in sorted(os.listdir(comp_dir))
            if f.endswith(".png")]
    if not pngs:
        return None
    tool("montage")
    out = os.path.join(comp_dir, "_总览预览.jpg")
    cell = max(480, max_width // 2)
    font = pick_montage_font()
    cmd = ["montage", "-font", font, "-pointsize", "18",
           "-fill", "#222222", "-background", "#f5f5f5", "-label", "%t",
           *pngs,
           "-thumbnail", f"{cell}x{cell}>",
           "-geometry", "+10+10",
           "-tile", "2x",
           "-quality", str(quality),
           out]
    subprocess.run(cmd, check=True)
    log(f"[overview] {out} ({round(os.path.getsize(out) / 1024, 1)}KB)")
    return out


def rmse_check_collage(src_img, collage_png, gap=12):
    """使用 ImageMagick 验证拼图左上角第一张源图是否像素级零误差（RMSE == 0）。"""
    magick = shutil.which("magick")
    compare_bin = None if magick else shutil.which("compare")
    convert_bin = None if magick else shutil.which("convert")
    if not magick and not (compare_bin and convert_bin):
        return None, "未找到 magick/compare 命令，跳过 RMSE 校验"

    sz = get_image_dimensions(src_img)
    if not sz:
        return False, f"无法读取源图尺寸：{src_img}"
    w, h = sz

    tmp_tile = os.path.join(os.path.dirname(collage_png), f".tmp_rmse_{os.getpid()}.png")
    try:
        crop_cmd = ([magick, collage_png, "-crop", f"{w}x{h}+{gap}+{gap}", "+repage", tmp_tile]
                    if magick else
                    [convert_bin, collage_png, "-crop", f"{w}x{h}+{gap}+{gap}", "+repage", tmp_tile])
        subprocess.run(crop_cmd, check=True, capture_output=True)

        cmp_cmd = ([magick, "compare", "-metric", "RMSE", src_img, tmp_tile, "null:"]
                   if magick else
                   [compare_bin, "-metric", "RMSE", src_img, tmp_tile, "null:"])
        proc = subprocess.run(cmp_cmd, capture_output=True, text=True)
        out = (proc.stderr or proc.stdout).strip()
        m = re.match(r"^([0-9.eE+-]+)\s*\(([0-9.eE+-]+)\)", out)
        if m and float(m.group(1)) == 0.0:
            return True, out
        return False, out or f"exit={proc.returncode}"
    finally:
        if os.path.exists(tmp_tile):
            os.remove(tmp_tile)


def verify(root, gap=12, check_rmse=True):
    errors = []
    rmse_results = {}
    manifest_path = os.path.join(root, "_抓取清单.csv")
    rows = []
    if os.path.isfile(manifest_path):
        with open(manifest_path, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))

    kept_sha = {}
    for r in rows:
        if r.get("保留") == "是" and r.get("保留位置"):
            for pos in [x.strip() for x in r["保留位置"].split(";") if x.strip()]:
                kept_sha[pos] = r.get("sha256", "")

    keep_order = _load_keep_order(root)

    dirs = actor_dirs(root)
    total = 0
    for folder in dirs:
        d = os.path.join(root, folder)
        files = list_images_in_dir(d)
        total += len(files)
        if len(files) > 4:
            errors.append(f"{folder}: {len(files)} 张，超过 4")
        for f in files:
            p = os.path.join(d, f)
            if file_image_format(p) is None:
                errors.append(f"{p}: 不是有效图片（仅支持 WebP/PNG/JPEG）")

    for pos, sha in kept_sha.items():
        p = os.path.join(root, pos)
        if not os.path.isfile(p):
            errors.append(f"清单记录缺失：{p}")
            continue
        if sha and file_sha256(p) != sha:
            errors.append(f"SHA-256 不符：{p}")

    comp_dir = os.path.join(root, "_人物拼图")
    if os.path.isdir(comp_dir):
        for f in sorted(os.listdir(comp_dir)):
            if not f.endswith(".png"):
                continue
            p = os.path.join(comp_dir, f)
            if file_image_format(p) != "png":
                errors.append(f"{p}: 不是有效 PNG")
                continue
            if check_rmse:
                folder = f[:-4]
                folder_dir = os.path.join(root, folder)
                if os.path.isdir(folder_dir):
                    disk_files = list_images_in_dir(folder_dir)
                    if not disk_files:
                        continue
                    listed = keep_order.get(folder) or _load_actor_keep_order(folder_dir)
                    first_file = None
                    if listed:
                        for candidate in listed:
                            resolved = _resolve_keep_file(candidate, disk_files)
                            if resolved:
                                first_file = resolved
                                break
                    if not first_file:
                        first_file = disk_files[0]

                    ok, detail = rmse_check_collage(
                        os.path.join(folder_dir, first_file), p, gap=gap
                    )
                    if ok is False:
                        # 兼容旧复用目录/非字母序拼图：检查目录内其余 2-4 张图是否有像素级零误差左上角锚点
                        matched_alt = None
                        matched_detail = None
                        for alt in disk_files:
                            if alt == first_file:
                                continue
                            alt_ok, alt_detail = rmse_check_collage(
                                os.path.join(folder_dir, alt), p, gap=gap
                            )
                            if alt_ok is True:
                                matched_alt = alt
                                matched_detail = alt_detail
                                break
                        if matched_alt is not None:
                            rmse_results[folder] = {
                                "ok": True,
                                "metric": matched_detail,
                                "first": matched_alt,
                                "order_note": "matched_non_alpha_anchor",
                            }
                        else:
                            rmse_results[folder] = {
                                "ok": False,
                                "metric": detail,
                                "first": first_file,
                            }
                            errors.append(f"无损 RMSE 校验失败 {f}（首图 {first_file}）：{detail}")
                    else:
                        rmse_results[folder] = {"ok": ok, "metric": detail, "first": first_file}

    log(f"[verify] 演员目录 {len(dirs)} 个，图片 {total} 张，RMSE 抽检 {len(rmse_results)} 组")
    if errors:
        for e in errors:
            log(f"[error] {e}")
        return {"ok": False, "actor_dirs": len(dirs), "images": total,
                "rmse": rmse_results, "errors": errors}
    log("[verify] OK")
    return {"ok": True, "actor_dirs": len(dirs), "images": total,
            "rmse": rmse_results, "errors": []}


def cmd_prune(args):
    root = os.path.abspath(args.dir)
    if not os.path.isdir(root):
        sys.exit(f"目录不存在：{root}")
    data, keep = load_keep(args.keep)
    incremental = bool(getattr(args, "incremental", False))
    prefix_order = bool(getattr(args, "prefix_order", False))

    manifest_path = os.path.join(root, "_抓取清单.csv")
    if os.path.isfile(manifest_path) and not incremental:
        with open(manifest_path, encoding="utf-8-sig") as f:
            if "保留" in (csv.DictReader(f).fieldnames or []):
                sys.exit("该目录已执行过 prune（清单已含“保留”列），拒绝重复执行（增量更新请加 --incremental）")

    for folder, files in keep.items():
        d = os.path.join(root, folder)
        if not os.path.isdir(d):
            sys.exit(f"keep.json 中的目录不存在：{d}")
        for f in files:
            if not os.path.isfile(os.path.join(d, f)):
                sys.exit(f"keep.json 中的文件不存在：{os.path.join(d, f)}")

    references = data.get("references", [])
    drop = [safe_name(x) for x in data.get("drop", [])]
    drop_album = data.get("drop_album", False)

    backup = None
    if not args.dry_run:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = os.path.abspath(args.backup_dir or f"{root}-筛选前备份-{stamp}")
        if os.path.exists(backup):
            sys.exit(f"备份目录已存在：{backup}")
        shutil.copytree(root, backup)
        src_n = sum(len(fs) for _, _, fs in os.walk(root))
        bak_n = sum(len(fs) for _, _, fs in os.walk(backup))
        if src_n != bak_n:
            sys.exit(f"备份校验失败：src={src_n} bak={bak_n}")
        log(f"[backup] {backup}（{src_n} 个文件）")

    for ref in references:
        src = os.path.join(root, safe_rel(ref["src"]))
        dst = os.path.join(root, safe_rel(ref["dest"]))
        if not os.path.isfile(src):
            log(f"[warn] 参考资料不存在：{src}")
            continue
        if args.dry_run:
            log(f"[dry-run] move {src} -> {dst}")
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        log(f"[ref] {src} -> {dst}")

    for folder in actor_dirs(root):
        if folder not in keep and folder not in drop:
            log(f"[warn] 目录未列入 keep/drop，保持原样：{folder}")

    deleted = 0
    for folder, files in keep.items():
        d = os.path.join(root, folder)
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if os.path.isfile(p) and name not in files:
                if args.dry_run:
                    log(f"[dry-run] delete {p}")
                else:
                    os.remove(p)
                deleted += 1

    for folder in drop:
        p = os.path.join(root, folder)
        if os.path.isdir(p):
            if args.dry_run:
                log(f"[dry-run] rmdir {p}")
            else:
                shutil.rmtree(p)
            log(f"[drop] {folder}")

    if drop_album:
        p = os.path.join(root, "_全部剧照")
        if os.path.isdir(p):
            if args.dry_run:
                log(f"[dry-run] rmdir {p}")
            else:
                shutil.rmtree(p)
            log("[drop] _全部剧照")

    cookie_p = os.path.join(root, COOKIE_FILE)
    if not args.dry_run and os.path.isfile(cookie_p):
        os.remove(cookie_p)

    if args.dry_run:
        log(f"[dry-run] 将删除 {deleted} 个冗余文件；未建拼图、未改清单")
        return

    if prefix_order:
        for folder, files in list(keep.items()):
            d = os.path.join(root, folder)
            renamed = []
            for idx, fname in enumerate(files, 1):
                prefix = f"{idx:02d}_"
                if fname.startswith(prefix):
                    renamed.append(fname)
                    continue
                base = _strip_order_prefix(fname)
                new_name = f"{prefix}{base}"
                src_p = os.path.join(d, fname)
                dst_p = os.path.join(d, new_name)
                if src_p != dst_p:
                    os.replace(src_p, dst_p)
                renamed.append(new_name)
            keep[folder] = renamed

    composites = {}
    collage_dims_map = {}
    for folder, files in keep.items():
        out_png, dims = compose_actor_collage(root, folder, files,
                                              tile=args.tile, gap=args.gap)
        composites[folder] = {"path": out_png, "dims": dims, "count": len(files)}
        collage_dims_map[folder] = dims

    _update_keep_json(root, keep, collage_dims_map=collage_dims_map)

    overview = build_overview_preview(root) if not args.no_overview else None

    if os.path.isfile(manifest_path):
        with open(manifest_path, encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
            orig_fields = list(reader.fieldnames or [])
        fields = list(orig_fields)
        for col in ("保留", "保留位置"):
            if col not in fields:
                fields.append(col)
        kept_map = {}
        for folder, files in keep.items():
            for f in files:
                m = re.search(r"_(\d+)\.[A-Za-z]+$", f)
                if m:
                    kept_map.setdefault(m.group(1), []).append(f"{folder}/{f}")
        for ref in references:
            base = os.path.basename(ref["src"])
            m = re.search(r"_(\d+)\.", base) or re.search(r"(\d{6,})", base)
            if m:
                kept_map.setdefault(m.group(1), []).append(safe_rel(ref["dest"]))
        for r in rows:
            if r["photo_id"] in kept_map:
                locs = "; ".join(kept_map[r["photo_id"]])
                r["保留"] = "是"
                r["保留位置"] = locs
                r["file"] = locs
            elif not incremental:
                r["保留"] = "否"
                r["保留位置"] = ""
                r["file"] = ""
                note = r.get("note", "")
                if "筛选删除" not in note:
                    r["note"] = (note + "；" if note else "") + "筛选删除（原件在筛选前备份）"
        with open(manifest_path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)
        log(f"[manifest] 更新 {manifest_path}")

    sid = args.subject_id or infer_subject_id(root)
    if sid:
        write_readme(root, sid, "prune", extra=f"筛选前备份：`{backup}`\n")

    if args.clean_temp:
        sheets_dir = os.path.join(root, "_联系表")
        if os.path.isdir(sheets_dir):
            shutil.rmtree(sheets_dir)
            log("[clean] 已移除中间目录 _联系表（备份中保留）")

    log(f"[done] 删除 {deleted} 个冗余文件，生成 {len(keep)} 张拼图")
    v_res = verify(root, gap=args.gap, check_rmse=not args.skip_rmse)
    if args.json:
        emit_json({
            "dir": root,
            "backup": backup,
            "deleted": deleted,
            "composites": composites,
            "overview": overview,
            "verify": v_res,
        })
    if not v_res["ok"]:
        sys.exit(EXIT_ERROR)


def cmd_compose(args):
    root = os.path.abspath(args.dir)
    if not os.path.isdir(root):
        sys.exit(f"目录不存在：{root}")
    targets = ([safe_name(a) for a in args.actor]
               if args.actor else [d for d in actor_dirs(root) if d != "未标注人物"])
    if not targets:
        sys.exit("未找到可拼图的演员目录")

    keep_order = _load_keep_order(root)
    reconcile = bool(getattr(args, "reconcile_manifest", False))

    composites = {}
    reconciled_files = {}
    collage_dims_map = {}
    for folder in targets:
        d = os.path.join(root, folder)
        if not os.path.isdir(d):
            sys.exit(f"演员目录不存在：{d}")
        disk_files = list_images_in_dir(d)
        if not disk_files:
            log(f"[warn] 目录为空，跳过：{folder}")
            continue
        if len(disk_files) > 4:
            sys.exit(f"{folder} 有 {len(disk_files)} 张图，超过上限 4，请先删减")
        listed = keep_order.get(folder) or _load_actor_keep_order(d)
        ordered = []
        for cand in listed:
            resolved = _resolve_keep_file(cand, disk_files)
            if resolved and resolved not in ordered:
                ordered.append(resolved)
        ordered += [f for f in disk_files if f not in ordered]
        out_png, dims = compose_actor_collage(root, folder, ordered,
                                              tile=args.tile, gap=args.gap)
        ok, metric = rmse_check_collage(os.path.join(d, ordered[0]), out_png, gap=args.gap)
        composites[folder] = {
            "path": out_png, "dims": dims, "files": ordered,
            "rmse_ok": ok, "rmse_metric": metric,
        }
        reconciled_files[folder] = ordered
        collage_dims_map[folder] = dims
        if ok is False:
            sys.exit(f"无损 RMSE 校验失败：{folder} ({metric})")

    reconciled_manifest = False
    if reconcile and reconciled_files:
        _update_keep_json(root, reconciled_files, collage_dims_map=collage_dims_map)
        reconciled_manifest = _reconcile_manifest_csv(root, reconciled_files)

    overview = build_overview_preview(root) if not args.no_overview else None
    if args.json:
        emit_json({
            "dir": root,
            "composites": composites,
            "overview": overview,
            "reconciled": bool(reconcile),
            "reconciled_manifest_csv": reconciled_manifest,
        })


def find_local_video(video_path=None, search_dirs=None):
    if video_path:
        p = os.path.abspath(video_path)
        return p if os.path.isfile(p) else None
    for base in (search_dirs or []):
        base = os.path.abspath(base)
        if not os.path.isdir(base):
            continue
        candidates = []
        for cur, dirs, files in os.walk(base):
            dirs[:] = [d for d in sorted(dirs)
                       if not d.startswith(".") and "备份" not in d]
            for f in sorted(files):
                if f.lower().endswith(VIDEO_EXTS):
                    candidates.append(os.path.join(cur, f))
        if candidates:
            return candidates[0]
    return None


def _parse_time_to_seconds(t_str):
    """解析 HH:MM:SS(.ms) / MM:SS(.ms) / 秒数字符串为浮点秒。"""
    s = str(t_str).strip()
    if ":" not in s:
        return float(s)
    parts = [float(p) for p in s.split(":")]
    if len(parts) == 2:
        return parts[0] * 60.0 + parts[1]
    if len(parts) == 3:
        return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    raise ValueError(f"无法解析时间格式：{t_str}")


def _format_seconds_hms(sec):
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60.0
    if abs(s - round(s)) < 1e-3:
        return f"{h:02d}:{m:02d}:{int(round(s)):02d}"
    return f"{h:02d}:{m:02d}:{s:05.2f}"


def cmd_extract_frame(args):
    root = os.path.abspath(args.dir)
    actor_folder = safe_name(args.actor)
    actor_dir = os.path.join(root, actor_folder)
    if not os.path.isdir(actor_dir):
        sys.exit(f"演员目录不存在：{actor_dir}")

    search_dirs = args.video_dir or [os.path.dirname(root), os.path.dirname(os.path.dirname(root))]
    video = find_local_video(args.video, search_dirs)
    if not video:
        log("[extract-frame] 未找到本地正片视频，按规则跳过抽帧")
        if args.json:
            emit_json({"status": "skipped", "reason": "no_video_found",
                       "actor": args.actor, "searched": search_dirs})
        return

    ffmpeg_bin = tool("ffmpeg", required=False)
    if not ffmpeg_bin:
        log("[extract-frame] 未安装 ffmpeg，跳过抽帧")
        if args.json:
            emit_json({"status": "skipped", "reason": "ffmpeg_not_found", "video": video})
        return

    sweep_offsets_raw = getattr(args, "sweep_offsets", None)
    if getattr(args, "sweep", False) and not sweep_offsets_raw:
        sweep_step = getattr(args, "sweep_step", None)
        if sweep_step and float(sweep_step) > 0:
            s = float(sweep_step)
            sweep_offsets_raw = f"{-2 * s:g},{-s:g},0,{s:g},{2 * s:g}"
        else:
            sweep_offsets_raw = "-4,-2,0,2,4"

    if sweep_offsets_raw:
        base_sec = _parse_time_to_seconds(args.time)
        offsets = [float(x.strip()) for x in str(sweep_offsets_raw).split(",") if x.strip()]
        sweep_dir = os.path.join(root, "_sweep", actor_folder)
        os.makedirs(sweep_dir, exist_ok=True)
        extracted = []
        for off in offsets:
            target_sec = max(0.0, base_sec + off)
            ts_str = _format_seconds_hms(target_sec)
            off_tag = f"{off:+g}s".replace("+", "p").replace("-", "m")
            fname = f"sweep_{ts_str.replace(':', '-')}_{off_tag}.png"
            out_path = os.path.join(sweep_dir, fname)
            cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                   "-ss", ts_str, "-i", video,
                   "-frames:v", "1", "-c:v", "png", out_path]
            subprocess.run(cmd, check=True)
            if os.path.isfile(out_path) and file_image_format(out_path) == "png":
                extracted.append({
                    "offset": off,
                    "time": ts_str,
                    "path": out_path,
                    "dims": image_dims(out_path),
                })
        sheet_path = None
        if extracted and shutil.which("montage"):
            font = pick_montage_font()
            sheet_path = os.path.join(sweep_dir, f"{actor_folder}_sweep.jpg")
            m_cmd = [
                "montage", "-font", font, "-pointsize", "14",
                "-fill", "white", "-background", "#1a1a1a", "-label", "%f",
                *[e["path"] for e in extracted],
                "-thumbnail", "320x320>", "-geometry", "320x320+6+6",
                "-tile", f"{min(5, len(extracted))}x", "-quality", "80",
                sheet_path,
            ]
            subprocess.run(m_cmd, check=True)
        log(f"[extract-frame:sweep] {video} @ {args.time} offsets={offsets} -> {len(extracted)} 帧")
        if args.json:
            emit_json({
                "status": "ok",
                "mode": "sweep",
                "video": video,
                "base_time": args.time,
                "sweep_dir": sweep_dir,
                "frames": extracted,
                "sheet": sheet_path,
            })
        else:
            print(sheet_path or sweep_dir)
        return

    existing = list_images_in_dir(actor_dir)
    if args.replace:
        rep = os.path.join(actor_dir, safe_name(args.replace))
        if not os.path.isfile(rep):
            sys.exit(f"待替换文件不存在：{rep}")
        os.remove(rep)
        existing = list_images_in_dir(actor_dir)
    if len(existing) >= 4:
        sys.exit(f"{args.actor} 已有 {len(existing)} 张图（上限 4），请传 --replace <旧文件名> 替换")

    ts_slug = re.sub(r"[^0-9A-Za-z_-]", "-", str(args.time).strip())
    out_name = safe_name(args.name) if args.name else f"frame_{ts_slug}.png"
    if not out_name.lower().endswith(".png"):
        out_name += ".png"
    out_path = os.path.join(actor_dir, out_name)

    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
           "-ss", str(args.time), "-i", video,
           "-frames:v", "1", "-c:v", "png", out_path]
    subprocess.run(cmd, check=True)
    if not os.path.isfile(out_path) or file_image_format(out_path) != "png":
        sys.exit(f"抽帧失败，未生成有效 PNG：{out_path}")

    dims = image_dims(out_path)
    log(f"[extract-frame] {video} @ {args.time} -> {out_path} ({dims})")

    recompose_res = None
    if args.recompose:
        disk_files = list_images_in_dir(actor_dir)
        keep_order = _load_keep_order(root)
        listed = keep_order.get(actor_folder) or _load_actor_keep_order(actor_dir)
        ordered = []
        for cand in listed:
            resolved = _resolve_keep_file(cand, disk_files)
            if resolved and resolved not in ordered:
                ordered.append(resolved)
        ordered += [f for f in disk_files if f not in ordered]
        out_png, c_dims = compose_actor_collage(root, actor_folder, ordered,
                                                tile=args.tile, gap=args.gap)
        ok, metric = rmse_check_collage(os.path.join(actor_dir, ordered[0]), out_png, gap=args.gap)
        _update_keep_json(root, {actor_folder: ordered}, collage_dims_map={actor_folder: c_dims})
        recompose_res = {
            "path": out_png, "dims": c_dims, "files": ordered,
            "rmse_ok": ok, "rmse_metric": metric,
        }
        if not args.no_overview:
            build_overview_preview(root)

    if args.json:
        emit_json({
            "status": "ok",
            "video": video,
            "time": args.time,
            "frame": out_path,
            "dims": dims,
            "recomposed": recompose_res,
        })
    else:
        print(out_path)


def _parse_character_doc(doc_path):
    """解析目标季角色列表（支持 Markdown / CSV / JSON），返回目标名列表。"""
    if not doc_path or not os.path.isfile(doc_path):
        return []
    lower = doc_path.lower()
    targets = []
    if lower.endswith(".json"):
        with open(doc_path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            for x in data:
                if isinstance(x, str) and x.strip():
                    targets.append(x.strip())
                elif isinstance(x, dict):
                    val = x.get("folder") or x.get("actor_folder")
                    if not val and x.get("actor") and x.get("role"):
                        val = f"{x['actor']}-{x['role']}"
                    elif not val:
                        val = x.get("actor") or x.get("name") or x.get("character") or ""
                    if val:
                        targets.append(str(val).strip())
        elif isinstance(data, dict):
            for key in ("characters", "keep"):
                if isinstance(data.get(key), dict):
                    targets.extend(data[key].keys())
            for key in ("targets", "actors"):
                if isinstance(data.get(key), list):
                    for x in data[key]:
                        if isinstance(x, str) and x.strip():
                            targets.append(x.strip())
    elif lower.endswith(".csv"):
        with open(doc_path, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                folder = (row.get("目录") or row.get("folder") or "").strip()
                if folder:
                    targets.append(folder)
                    continue
                actor = (row.get("演员") or row.get("actor") or "").strip()
                role = (row.get("角色") or row.get("role") or row.get("character") or "").strip()
                if actor and role:
                    targets.append(f"{actor}-{role}")
                elif actor or role:
                    targets.append(actor or role)
    else:
        with open(doc_path, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or set(s) <= set("|-: "):
                    continue
                if s.startswith("|") and "|" in s[1:]:
                    cols = [c.strip().strip("*`") for c in s.strip("|").split("|")]
                    cols = [c for c in cols if c]
                    if len(cols) >= 2 and cols[0] not in ("演员", "角色", "序号", "#", "名称"):
                        # 尝试保留 "演员-角色" 或双列组合
                        if "-" in cols[0]:
                            targets.append(cols[0])
                        else:
                            targets.append(f"{cols[0]}-{cols[1]}")
                    continue
                m = re.match(r"^(?:[-*+]\s+|\d+\.\s+)?(?:\*\*)?([^\n*`]+?)(?:\*\*)?$", s)
                if m:
                    item = m.group(1).strip()
                    if item:
                        targets.append(item)

    seen = set()
    deduped = []
    for t in targets:
        if t not in seen:
            seen.add(t)
            deduped.append(t)
    return deduped


def _match_target_to_folder(target, available_folders):
    """将目标角色/演员名匹配到历史季目录名。"""
    t_safe = safe_name(target)
    t_low = t_safe.lower()
    if t_safe in available_folders:
        return t_safe
    for f in available_folders:
        if f.lower() == t_low:
            return f
    # 拆分 actor / role 做双向包含匹配
    t_parts = [p.strip().lower() for p in re.split(r"[-—/|（）()]+", target) if p.strip()]
    for f in available_folders:
        f_low = f.lower()
        f_actor = f.split("-", 1)[0].lower()
        f_role = f.split("-", 1)[1].lower() if "-" in f else ""
        if t_low == f_actor or (f_role and t_low == f_role):
            return f
        for p in t_parts:
            if len(p) >= 2 and (p == f_actor or (f_role and p == f_role)):
                return f
    return None


def cmd_reuse_season(args):
    """跨季复用历史季角色剧照、无损拼图、keep.json 与通用世界观壁纸。"""
    from_seasons = [os.path.abspath(p) for p in (getattr(args, "from_season", None) or []) if p]
    if not from_seasons:
        sys.exit("必须至少指定一个 --from-season 源目录")
    for sdir in from_seasons:
        if not os.path.isdir(sdir):
            sys.exit(f"源季目录不存在：{sdir}")

    to_dir = os.path.abspath(args.to_dir)
    os.makedirs(to_dir, exist_ok=True)
    comp_to = os.path.join(to_dir, "_人物拼图")
    os.makedirs(comp_to, exist_ok=True)

    exclude_raw = getattr(args, "exclude_actors", None) or ""
    exclude_tokens = {
        t.strip().lower()
        for t in re.split(r"[,，、;]+", exclude_raw)
        if t.strip()
    }
    exclude_cn = {cn_name(t).lower() for t in exclude_tokens if cn_name(t)}

    def _is_excluded(folder_name):
        fl = folder_name.lower()
        actor_part = folder_name.split("-", 1)[0]
        if fl in exclude_tokens or actor_part.lower() in exclude_tokens:
            return True
        if cn_name(actor_part).lower() in exclude_cn:
            return True
        return False

    normalize_prefix = getattr(args, "normalize_prefix", True)
    char_doc = getattr(args, "character_doc", None)
    targets = _parse_character_doc(char_doc) if char_doc else []

    season_catalog = []
    for sdir in from_seasons:
        folders = [d for d in actor_dirs(sdir) if d != "未标注人物"]
        kmap = _load_keep_order(sdir)
        season_catalog.append((sdir, folders, kmap))

    selected = []  # list of (folder_name, src_season_dir, src_keep_map)
    missing_targets = []
    chosen_names = set()

    if targets:
        for t in targets:
            if _is_excluded(t):
                continue
            found = None
            for sdir, folders, kmap in season_catalog:
                matched = _match_target_to_folder(t, folders)
                if matched:
                    found = (matched, sdir, kmap)
                    break
            if found:
                if found[0] not in chosen_names:
                    chosen_names.add(found[0])
                    selected.append(found)
            else:
                missing_targets.append(t)
    else:
        for sdir, folders, kmap in season_catalog:
            for folder in folders:
                if folder in chosen_names or _is_excluded(folder):
                    continue
                chosen_names.add(folder)
                selected.append((folder, sdir, kmap))

    reused_full = []
    reused_shortfall = []
    keep_updates = {}
    source_map = {}
    collage_dims_map = {}
    has_montage = bool(shutil.which("montage"))

    for folder, sdir, kmap in selected:
        src_folder = os.path.join(sdir, folder)
        disk_files = list_images_in_dir(src_folder)
        if not disk_files:
            continue
        listed = kmap.get(folder) or _load_actor_keep_order(src_folder)
        ordered = []
        for cand in listed:
            resolved = _resolve_keep_file(cand, disk_files)
            if resolved and resolved not in ordered:
                ordered.append(resolved)
        ordered += [f for f in disk_files if f not in ordered]
        ordered = ordered[:4]

        dst_folder = os.path.join(to_dir, folder)
        os.makedirs(dst_folder, exist_ok=True)

        needs_prefix = bool(normalize_prefix) and any(
            not re.match(r"^\d{2}_", f) for f in ordered
        )
        final_files = []
        for idx, fname in enumerate(ordered, 1):
            dst_name = f"{idx:02d}_{_strip_order_prefix(fname)}" if needs_prefix else fname
            shutil.copy2(os.path.join(src_folder, fname), os.path.join(dst_folder, dst_name))
            final_files.append(dst_name)

        src_collage = os.path.join(sdir, "_人物拼图", f"{folder}.png")
        dst_collage = os.path.join(comp_to, f"{folder}.png")
        if needs_prefix and has_montage:
            _, c_dims = compose_actor_collage(to_dir, folder, final_files)
            collage_dims_map[folder] = c_dims
        elif os.path.isfile(src_collage):
            shutil.copy2(src_collage, dst_collage)
            collage_dims_map[folder] = image_dims(dst_collage)
        elif has_montage:
            _, c_dims = compose_actor_collage(to_dir, folder, final_files)
            collage_dims_map[folder] = c_dims

        keep_updates[folder] = final_files
        source_map[folder] = f"复用:{os.path.basename(os.path.dirname(sdir)) or os.path.basename(sdir)}"
        if len(final_files) >= 4:
            reused_full.append(folder)
        else:
            reused_shortfall.append({"actor": folder, "count": len(final_files)})

    if keep_updates:
        _update_keep_json(to_dir, keep_updates, source_map=source_map,
                          collage_dims_map=collage_dims_map)

    reused_wallpapers = []
    if getattr(args, "copy_universal_wallpapers", False) and getattr(args, "posters_from", None):
        posters_from = args.posters_from
        if isinstance(posters_from, str):
            posters_from = [posters_from]
        posters_to = os.path.abspath(
            getattr(args, "posters_to", None) or os.path.join(os.path.dirname(to_dir), "海报")
        )
        os.makedirs(posters_to, exist_ok=True)
        univ_re = re.compile(r"地图|徽章|族语|世界|狼狮")
        season_promo_re = re.compile(
            r"正式海报|角色海报|预告海报|第[一二三四五六七八九十\d]+季|Season\s*\d+|S\d{1,2}\b",
            re.IGNORECASE,
        )
        for pdir in posters_from:
            pdir_abs = os.path.abspath(pdir)
            if not os.path.isdir(pdir_abs):
                continue
            for fname in sorted(os.listdir(pdir_abs)):
                fpath = os.path.join(pdir_abs, fname)
                if not os.path.isfile(fpath) or not fname.lower().endswith(IMAGE_EXTS):
                    continue
                if univ_re.search(fname) and not season_promo_re.search(fname):
                    dst_wp = os.path.join(posters_to, fname)
                    if not os.path.exists(dst_wp):
                        shutil.copy2(fpath, dst_wp)
                    reused_wallpapers.append(fname)

    result = {
        "reused_full": reused_full,
        "reused_shortfall": reused_shortfall,
        "missing_targets": missing_targets,
        "reused_wallpapers": reused_wallpapers,
    }
    log(f"[reuse-season] 满额复用 {len(reused_full)}，缺口 {len(reused_shortfall)}，"
        f"缺失目标 {len(missing_targets)}，通用壁纸 {len(reused_wallpapers)}")
    if getattr(args, "json", False):
        emit_json(result)
    return result


def cmd_verify(args):
    root = os.path.abspath(args.dir)
    res = verify(root, gap=args.gap, check_rmse=not args.skip_rmse)
    if args.json:
        emit_json(res)
    if not res["ok"]:
        sys.exit(EXIT_ERROR)
