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
    EXIT_NETWORK_BLOCKED,
    IMAGE_EXTS,
    PHOTOS_URL,
    VIDEO_EXTS,
    DoubanClient,
    NetworkBlockedError,
    cn_name,
    download_image_standalone,
    emit_json,
    fetch_cast,
    file_image_format,
    file_sha256,
    image_dims,
    image_size_tuple,
    link_or_copy,
    log,
    parse_actor_filter,
    parse_total_count,
    pick_montage_font,
    safe_name,
    safe_rel,
    tool,
)


def list_photos(client, sid, subtype="a", max_pages=30, limit=0):
    """翻页采集剧照列表；max_pages<=0 表示不限页（安全上限 200 页）。"""
    photos = {}
    reported_total = None
    page_cap = max_pages if max_pages > 0 else 200
    for page, start in enumerate(range(0, 30 * page_cap, 30), 1):
        url = PHOTOS_URL.format(sid=sid, start=start, subtype=subtype)
        r = client.get(url)
        if page == 1:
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
                         max_per_sheet=24, max_sheets_per_actor=0):
    """生成低体积去重联系表；超过 max_per_sheet 时自动分页为 `<目录>_p1.jpg`、`_p2.jpg`。"""
    tool("montage")
    out_dir = os.path.abspath(out_dir or os.path.join(root, "_联系表"))
    os.makedirs(out_dir, exist_ok=True)
    dirs = [d for d in actor_dirs(root) if d != "未标注人物"]
    if include_unlabeled and os.path.isdir(os.path.join(root, "未标注人物")):
        dirs.append("未标注人物")

    font = pick_montage_font()
    results = []
    for d in dirs:
        folder = os.path.join(root, d)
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
        single_old = os.path.join(out_dir, f"{d}.jpg")
        if os.path.exists(single_old):
            os.remove(single_old)
        for existing_f in os.listdir(out_dir):
            if existing_f.startswith(f"{d}_p") and existing_f.endswith(".jpg"):
                os.remove(os.path.join(out_dir, existing_f))

        per_page = max_per_sheet if (max_per_sheet and max_per_sheet > 0) else len(files)
        chunks = [files[i:i + per_page] for i in range(0, len(files), per_page)]
        total_pages = len(chunks)
        if max_sheets_per_actor and max_sheets_per_actor > 0:
            chunks = chunks[:max_sheets_per_actor]

        for page_idx, chunk in enumerate(chunks, 1):
            suffix = "" if total_pages == 1 else f"_p{page_idx}"
            out = os.path.join(out_dir, f"{d}{suffix}.jpg")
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
            })
            dup_msg = f"（折叠 {skipped_dups} 张重复图）" if (skipped_dups and page_idx == 1) else ""
            page_msg = f"[{page_idx}/{total_pages}] " if total_pages > 1 else ""
            log(f"[sheet] {out}  {page_msg}{len(chunk)} 张 {sz_kb}KB {dup_msg}")
    return results


def cmd_inspect(args):
    sid = str(args.subject_id)
    if not sid.isdigit():
        sys.exit("subject-id 必须是豆瓣数字条目 ID")
    client = DoubanClient(
        delay=args.delay,
        retries=args.retries,
        cookie_path=args.cookie_cache,
        cookie_file=args.cookie_file,
    )
    try:
        cast, _, _ = fetch_cast(client, sid, cast_only=args.cast_only)
        photos, reported_total = list_photos(client, sid, subtype=args.subtype,
                                             max_pages=1, limit=30)
    except NetworkBlockedError as exc:
        log(f"[env] {exc}")
        sys.exit(EXIT_NETWORK_BLOCKED)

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


def cmd_fetch(args):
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

    actor_filter = parse_actor_filter(args.actors)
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
                cast, cast_rows, cast_by_id = fetch_cast(client, sid, cast_only=args.cast_only)
            else:
                log(f"[cast] 复用已有演职员表（{len(cast)} 条）")
        else:
            cast, cast_rows, cast_by_id = fetch_cast(client, sid, cast_only=args.cast_only)
            log(f"[cast] {len(cast)} 条演职员记录（cast_only={args.cast_only}）")

        photos, reported_total = list_photos(
            client, sid, subtype=args.subtype,
            max_pages=args.max_pages, limit=args.limit
        )
    except NetworkBlockedError as exc:
        log(f"[env] {exc}")
        sys.exit(EXIT_NETWORK_BLOCKED)

    truncated = bool(reported_total and len(photos) < reported_total)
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

    for idx, (pid, info) in enumerate(photo_items):
        order = idx + 1
        fname = f"{order:03d}_{pid}.webp"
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
        pending_details.append((idx, order, pid, info, fname, img_path))

    def _fetch_detail(item):
        idx, order, pid, info, fname, img_path = item
        detail = client.get(info["page"], paced=True)
        return idx, order, pid, info, fname, img_path, detail.text

    with ThreadPoolExecutor(max_workers=detail_workers) as detail_pool, \
            ThreadPoolExecutor(max_workers=max(1, args.img_workers)) as img_pool:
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
                main = (info["thumb"] or "").replace("/view/photo/m/", "/view/photo/l/")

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
            futures[ifut] = (idx, order, pid, info, main, fname, img_path, names, roles)

        for fut in as_completed(futures):
            idx, order, pid, info, main, fname, img_path, names, roles = futures[fut]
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
        )

    if args.json:
        emit_json({
            "out_dir": out,
            "subject_id": sid,
            "reported_total": reported_total,
            "scanned_total": len(photos),
            "truncated": truncated,
            "missing_count": missing_count,
            "cast_only": args.cast_only,
            "stats": stats,
            "actor_dirs": actor_dirs(out),
            "sheets": sheets,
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
    )
    if args.json:
        emit_json({"dir": root, "sheets": sheets})
    else:
        for s in sheets:
            print(f"{s['sheet']}\t{s['shown']} 张")


def load_keep(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if "keep" not in data:
        sys.exit('keep.json 需要顶层 "keep" 字段（目录 -> 文件名列表）')
    keep = {safe_name(k): [safe_name(x) for x in v] for k, v in data["keep"].items()}
    for folder, files in keep.items():
        if len(files) > 4:
            sys.exit(f"{folder} 保留 {len(files)} 张，超过上限 4")
    return data, keep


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

    sz = image_size_tuple(src_img)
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

    keep_order = {}
    keep_path = os.path.join(root, "keep.json")
    if os.path.isfile(keep_path):
        try:
            with open(keep_path, encoding="utf-8") as f:
                keep_order = json.load(f).get("keep", {})
        except Exception:  # noqa: BLE001
            pass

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
                    ordered = keep_order.get(folder) or list_images_in_dir(folder_dir)
                    first_file = next((x for x in ordered
                                       if os.path.isfile(os.path.join(folder_dir, x))), None)
                    if first_file:
                        ok, detail = rmse_check_collage(
                            os.path.join(folder_dir, first_file), p, gap=gap
                        )
                        rmse_results[folder] = {"ok": ok, "metric": detail, "first": first_file}
                        if ok is False:
                            errors.append(f"无损 RMSE 校验失败 {f}（首图 {first_file}）：{detail}")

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

    manifest_path = os.path.join(root, "_抓取清单.csv")
    if os.path.isfile(manifest_path):
        with open(manifest_path, encoding="utf-8-sig") as f:
            if "保留" in (csv.DictReader(f).fieldnames or []):
                sys.exit("该目录已执行过 prune（清单已含“保留”列），拒绝重复执行")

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

    composites = {}
    for folder, files in keep.items():
        out_png, dims = compose_actor_collage(root, folder, files,
                                              tile=args.tile, gap=args.gap)
        composites[folder] = {"path": out_png, "dims": dims, "count": len(files)}

    overview = build_overview_preview(root) if not args.no_overview else None

    if os.path.isfile(manifest_path):
        with open(manifest_path, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        fields = list(rows[0].keys()) + ["保留", "保留位置"]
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
            else:
                r["保留"] = "否"
                r["保留位置"] = ""
                r["file"] = ""
                note = r.get("note", "")
                if "筛选删除" not in note:
                    r["note"] = (note + "；" if note else "") + "筛选删除（原件在筛选前备份）"
        with open(manifest_path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=fields)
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

    keep_order = {}
    keep_path = os.path.join(root, "keep.json")
    if os.path.isfile(keep_path):
        try:
            with open(keep_path, encoding="utf-8") as f:
                keep_order = json.load(f).get("keep", {})
        except Exception:  # noqa: BLE001
            pass

    composites = {}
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
        ordered = [f for f in keep_order.get(folder, []) if f in disk_files]
        ordered += [f for f in disk_files if f not in ordered]
        out_png, dims = compose_actor_collage(root, folder, ordered,
                                              tile=args.tile, gap=args.gap)
        ok, metric = rmse_check_collage(os.path.join(d, ordered[0]), out_png, gap=args.gap)
        composites[folder] = {
            "path": out_png, "dims": dims, "files": ordered,
            "rmse_ok": ok, "rmse_metric": metric,
        }
        if ok is False:
            sys.exit(f"无损 RMSE 校验失败：{folder} ({metric})")

    overview = build_overview_preview(root) if not args.no_overview else None
    if args.json:
        emit_json({"dir": root, "composites": composites, "overview": overview})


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


def cmd_extract_frame(args):
    root = os.path.abspath(args.dir)
    actor_dir = os.path.join(root, safe_name(args.actor))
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
        files = list_images_in_dir(actor_dir)
        out_png, c_dims = compose_actor_collage(root, safe_name(args.actor), files,
                                                tile=args.tile, gap=args.gap)
        ok, metric = rmse_check_collage(os.path.join(actor_dir, files[0]), out_png, gap=args.gap)
        recompose_res = {"path": out_png, "dims": c_dims, "rmse_ok": ok, "rmse_metric": metric}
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


def cmd_verify(args):
    root = os.path.abspath(args.dir)
    res = verify(root, gap=args.gap, check_rmse=not args.skip_rmse)
    if args.json:
        emit_json(res)
    if not res["ok"]:
        sys.exit(EXIT_ERROR)
