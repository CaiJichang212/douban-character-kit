#!/usr/bin/env python3
"""豆瓣「演员-人物照片」高性能流水线 v2（douban-character-kit）。

子命令：
  inspect        轻量探测豆瓣条目（演职员表 + 剧照总数 + 游客可见性）
  fetch          解豆瓣挑战，按演员/已标注过滤抓取，CDN 并发下载，支持断点续传与 --with-sheets
  sheets         生成低体积去重联系表，供人工/视觉子代理筛选
  prune          备份 → 删除冗余 → 无损拼图 → 更新清单与 README → 内置 SHA-256 + RMSE 校验
  compose        单角色/全量局部无损重拼（用于手工补图或正片抽帧后）
  extract-frame  从本地正片用 ffmpeg 无损抽帧补入角色目录（未找到视频则静默跳过）
  verify         校验目录数量、图片魔数、SHA-256 与拼图 RMSE 像素零误差

依赖：requests、beautifulsoup4、ImageMagick（montage/magick 或 identify/compare）；
      extract-frame 可选依赖 ffmpeg。
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from datetime import datetime
import hashlib
import json
import os
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import time

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError as exc:  # pragma: no cover
    sys.exit(f"缺少依赖：{exc}（需要 requests、beautifulsoup4）")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NETWORK_BLOCKED = 2

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
              "image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
SEC_URL = "https://sec.douban.com/c"
PHOTOS_URL = ("https://movie.douban.com/subject/{sid}/photos"
              "?type=S&start={start}&sortby=actor&size=a&subtype={subtype}"
              "&appeared_personage_ids=[]")
CAST_URL = "https://movie.douban.com/subject/{sid}/celebrities"
SUBJECT_URL = "https://movie.douban.com/subject/{sid}/"

IMAGE_EXTS = (".webp", ".png", ".jpg", ".jpeg")
VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".ts", ".avi", ".m4v", ".webm", ".flv")
COOKIE_FILE = ".douban_session.json"
COOKIE_TTL_SECONDS = 6 * 3600


class NetworkBlockedError(RuntimeError):
    """确定性网络/DNS 不可达错误（如无网沙箱），不应重试。"""


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def emit_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def safe_name(text):
    text = re.sub(r'[/\\:*?"<>|\n\r\t]', "_", str(text)).strip().strip(".")
    return text or "未命名"


def safe_rel(path):
    parts = [safe_name(p) for p in str(path).strip("/").split("/") if p]
    return os.path.join(*parts) if parts else ""


def cn_name(raw):
    """从「郭京飞 Jingfei Guo」保留中文姓名。"""
    m = re.match(r"^([\u4e00-\u9fff·・]+)", raw.strip())
    return m.group(1) if m else raw.strip()


def parse_actor_filter(raw):
    if not raw:
        return None
    parts = re.split(r"[,，、;\s]+", raw.strip())
    names = {cn_name(p) for p in parts if p.strip()}
    return names or None


def tool(name, required=True):
    path = shutil.which(name)
    if not path and required:
        sys.exit(f"缺少命令：{name}（ImageMagick / ffmpeg 未安装？）")
    return path


def is_network_blocked_exc(exc):
    """判断异常是否属于确定性 DNS/网络阻断（应 fail-fast）。"""
    cur = exc
    seen = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, (socket.gaierror, ConnectionRefusedError)):
            return True
        name = type(cur).__name__
        msg = str(cur)
        if ("NameResolutionError" in name
                or "NameResolutionError" in msg
                or "nodename nor servname provided" in msg
                or "Failed to resolve" in msg
                or "Network is unreachable" in msg):
            return True
        cur = getattr(cur, "__cause__", None) or getattr(cur, "__context__", None)
        if cur is None and getattr(exc, "args", None):
            for arg in exc.args:
                if isinstance(arg, BaseException) and id(arg) not in seen:
                    cur = arg
                    break
    return False


def detect_image_format(data):
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if len(data) >= 8 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if len(data) >= 3 and data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    return None


def file_image_format(path):
    try:
        with open(path, "rb") as f:
            return detect_image_format(f.read(16))
    except OSError:
        return None


def _webp_dims(data):
    if len(data) < 30 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        w = 1 + int.from_bytes(data[24:27], "little")
        h = 1 + int.from_bytes(data[27:30], "little")
        return w, h
    if chunk == b"VP8 " and len(data) >= 30:
        # Lossy VP8 bitstream: 10-byte frame header starting at offset 20
        if data[23:26] == b"\x9d\x01\x2a":
            w = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            return w, h
    if chunk == b"VP8L" and len(data) >= 25:
        if data[20] == 0x2F:
            bits = struct.unpack("<I", data[21:25])[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            return w, h
    return None


def _png_dims(data):
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        return w, h
    return None


def _jpeg_dims(fh):
    fh.seek(0)
    if fh.read(2) != b"\xff\xd8":
        return None
    while True:
        b = fh.read(1)
        if not b:
            return None
        while b != b"\xff":
            b = fh.read(1)
            if not b:
                return None
        while b == b"\xff":
            b = fh.read(1)
            if not b:
                return None
        marker = b[0]
        if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
            continue
        seg_len_b = fh.read(2)
        if len(seg_len_b) < 2:
            return None
        seg_len = struct.unpack(">H", seg_len_b)[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            sof = fh.read(5)
            if len(sof) < 5:
                return None
            h, w = struct.unpack(">HH", sof[1:5])
            return w, h
        fh.seek(seg_len - 2, os.SEEK_CUR)


def image_size_tuple(path):
    """纯 Python 零子进程读取 WebP/PNG/JPEG 像素尺寸，必要时回退 identify/sips。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(64)
            fmt = detect_image_format(head)
            if fmt == "webp":
                res = _webp_dims(head)
                if res:
                    return res
            elif fmt == "png":
                res = _png_dims(head)
                if res:
                    return res
            elif fmt == "jpeg":
                res = _jpeg_dims(fh)
                if res:
                    return res
    except OSError:
        return None

    for cmd in (["identify", "-format", "%wx%h", path],
                ["magick", "identify", "-format", "%wx%h", path]):
        if not shutil.which(cmd[0]):
            continue
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
            m = re.match(r"^(\d+)x(\d+)$", out)
            if m:
                return int(m.group(1)), int(m.group(2))
        except Exception:  # noqa: BLE001
            pass
    return None


def image_dims(path):
    sz = image_size_tuple(path)
    return f"{sz[0]}x{sz[1]}" if sz else ""


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def link_or_copy(src, dst):
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


class DoubanClient:
    def __init__(self, delay=0.25, retries=3, cookie_path=None):
        self.s = requests.Session()
        self.delay = delay
        self.base_delay = delay
        self.retries = retries
        self.cookie_path = cookie_path
        self._load_cookies()

    def _load_cookies(self):
        if not self.cookie_path or not os.path.isfile(self.cookie_path):
            return
        try:
            with open(self.cookie_path, encoding="utf-8") as f:
                data = json.load(f)
            if time.time() - data.get("ts", 0) > COOKIE_TTL_SECONDS:
                return
            for c in data.get("cookies", []):
                self.s.cookies.set(c["name"], c["value"],
                                   domain=c.get("domain", ".douban.com"),
                                   path=c.get("path", "/"))
            log(f"[cookie] 复用本地缓存会话（{len(data.get('cookies', []))} 条）")
        except Exception:  # noqa: BLE001
            pass

    def _save_cookies(self):
        if not self.cookie_path:
            return
        try:
            items = [{"name": c.name, "value": c.value,
                      "domain": c.domain, "path": c.path}
                     for c in self.s.cookies]
            os.makedirs(os.path.dirname(os.path.abspath(self.cookie_path)), exist_ok=True)
            with open(self.cookie_path, "w", encoding="utf-8") as f:
                json.dump({"ts": time.time(), "cookies": items}, f)
        except Exception:  # noqa: BLE001
            pass

    def sleep_jitter(self):
        if self.delay <= 0:
            return
        time.sleep(self.delay + random.uniform(0.03, 0.12))

    def _solve(self, url):
        try:
            r = self.s.get(url, headers=HEADERS, timeout=30)
        except Exception as exc:
            if is_network_blocked_exc(exc):
                raise NetworkBlockedError(
                    f"网络不可达或 DNS 解析失败（{url}）：{exc}"
                ) from exc
            raise

        if 'name="cha"' not in r.text:
            return r
        tok = re.search(r'id="tok" name="tok" value="([^"]+)"', r.text)
        cha = re.search(r'id="cha" name="cha" value="([^"]+)"', r.text)
        red = re.search(r'id="red" name="red" value="([^"]+)"', r.text)
        if not (tok and cha and red):
            raise RuntimeError("豆瓣挑战页解析失败")
        difficulty = 4
        m = re.search(r"difficulty\s*=\s*(\d+)", r.text)
        if m:
            difficulty = int(m.group(1))
        if difficulty > 5:
            raise RuntimeError(f"挑战难度 {difficulty} 过高，停止")
        nonce = 0
        target = "0" * difficulty
        cha_val = cha.group(1)
        while True:
            nonce += 1
            h = hashlib.sha512((cha_val + str(nonce)).encode()).hexdigest()
            if h[:difficulty] == target:
                break
        log(f"[challenge] solved nonce={nonce} difficulty={difficulty}")
        resp = self.s.post(
            SEC_URL,
            data={"tok": tok.group(1), "cha": cha_val,
                  "sol": str(nonce), "red": red.group(1)},
            headers={**HEADERS, "Referer": r.url, "Origin": "https://sec.douban.com",
                     "Content-Type": "application/x-www-form-urlencoded"},
            allow_redirects=True, timeout=30)
        if resp.status_code == 200 and 'name="cha"' not in resp.text:
            self._save_cookies()
        return resp

    def get(self, url, referer=None):
        last = None
        for i in range(self.retries):
            try:
                r = self._solve(url)
                if r.status_code == 200 and 'name="cha"' not in r.text:
                    return r
                last = r.status_code if r.status_code != 200 else "仍返回挑战页"
                if r.status_code in (403, 429) or last == "仍返回挑战页":
                    self.delay = min(max(self.delay * 1.8, 0.7), 2.5)
                log(f"[http] {url} -> {last}，重试 {i + 1}/{self.retries}（当前间隔 {self.delay:.2f}s）")
            except NetworkBlockedError:
                raise
            except Exception as exc:  # noqa: BLE001
                if is_network_blocked_exc(exc):
                    raise NetworkBlockedError(
                        f"网络不可达或 DNS 解析失败（{url}）：{exc}"
                    ) from exc
                last = str(exc)
                log(f"[http] {url} 异常：{exc}")
            time.sleep(1.5 + i * 2)
        raise RuntimeError(f"请求失败：{url}（最后一次：{last}）")


def fetch_cast(client, sid):
    """返回 {演员名: 角色名或 None}，以及演职员行列表。"""
    cast, rows = {}, []
    for url in (CAST_URL.format(sid=sid), SUBJECT_URL.format(sid=sid)):
        try:
            r = client.get(url)
        except NetworkBlockedError:
            raise
        except RuntimeError:
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        block = soup.select_one("#celebrities") or soup
        found = 0
        for li in block.select("li"):
            name_el = li.select_one(".name")
            role_el = li.select_one(".role")
            if not name_el:
                continue
            raw_name = name_el.get_text(" ", strip=True)
            name = cn_name(raw_name)
            if not name:
                continue
            role = None
            if role_el:
                rt = role_el.get_text(" ", strip=True)
                m = re.search(r"\(饰\s*([^)]+)\)", rt) or re.search(r"饰\s*([^)]+)", rt)
                if m:
                    role = m.group(1).strip()
            cast[name] = role
            rows.append({"演员": name, "角色": role or "",
                         "演职员页原文": f"{raw_name} | "
                                        f"{role_el.get_text(' ', strip=True) if role_el else ''}",
                         "来源": url})
            found += 1
        if found >= 6:
            break
    if not cast:
        raise RuntimeError("演职员页解析失败，无法建立「演员-角色」目录")
    return cast, rows


def parse_total_count(html):
    m = re.search(r"共\s*(\d+)\s*张", html) or re.search(r"(\d+)\s*张", html)
    return int(m.group(1)) if m else None


def list_photos(client, sid, subtype="a", max_pages=30, limit=0):
    """翻页采集剧照列表；设置 limit>0 时满足数量即提前停止翻页。"""
    photos = {}
    reported_total = None
    for page, start in enumerate(range(0, 30 * max_pages, 30), 1):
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


def download_image_standalone(url, referer, path, cookies=None):
    """独立线程下载 CDN 图片（img*.doubanio.com 无需串行锁）。"""
    sess = requests.Session()
    if cookies:
        sess.cookies.update(cookies)
    for attempt in range(3):
        try:
            r = sess.get(url, headers={**HEADERS, "Referer": referer}, timeout=45)
            if r.status_code == 200 and detect_image_format(r.content[:16]) is not None:
                with open(path, "wb") as f:
                    f.write(r.content)
                return True, ""
            err = f"HTTP {r.status_code}"
            log(f"[img] {url} -> {err}，重试 {attempt + 1}/3")
        except Exception as exc:  # noqa: BLE001
            if is_network_blocked_exc(exc):
                return False, f"网络不可达：{exc}"
            err = str(exc)
            log(f"[img] {url} 异常：{exc}")
        time.sleep(1.0 + attempt)
    return False, err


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
- `_非角色/`：演职员页中存在但无角色名的条目（如导演）。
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
        return {}, []
    try:
        with open(cast_path, encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        cast = {r["演员"]: (r["角色"] or None) for r in rows if r.get("演员")}
        return cast, rows
    except Exception:  # noqa: BLE001
        return {}, []


def cmd_inspect(args):
    sid = str(args.subject_id)
    if not sid.isdigit():
        sys.exit("subject-id 必须是豆瓣数字条目 ID")
    client = DoubanClient(delay=args.delay, retries=args.retries)
    try:
        cast, cast_rows = fetch_cast(client, sid)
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


def actor_dirs(root):
    return [d for d in sorted(os.listdir(root))
            if os.path.isdir(os.path.join(root, d)) and not d.startswith("_")]


def list_images_in_dir(d):
    return [f for f in sorted(os.listdir(d))
            if os.path.isfile(os.path.join(d, f)) and f.lower().endswith(IMAGE_EXTS)]


def build_contact_sheets(root, out_dir=None, thumb=260, tile=4, quality=75,
                         include_unlabeled=False, include_duplicates=False):
    tool("montage")
    out_dir = os.path.abspath(out_dir or os.path.join(root, "_联系表"))
    os.makedirs(out_dir, exist_ok=True)
    dirs = [d for d in actor_dirs(root) if d != "未标注人物"]
    if include_unlabeled and os.path.isdir(os.path.join(root, "未标注人物")):
        dirs.append("未标注人物")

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

        out = os.path.join(out_dir, f"{d}.jpg")
        cmd = ["montage", "-font", "Helvetica", "-pointsize", "14",
               "-fill", "white", "-background", "#1a1a1a", "-label", "%f",
               *files,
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
            "shown": len(files),
            "skipped_duplicates": skipped_dups,
            "size_kb": sz_kb,
        })
        dup_msg = f"（折叠 {skipped_dups} 张重复图）" if skipped_dups else ""
        log(f"[sheet] {out}  {len(files)} 张 {sz_kb}KB {dup_msg}")
    return results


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
    cookie_path = os.path.join(out, COOKIE_FILE)
    client = DoubanClient(delay=args.delay, retries=args.retries, cookie_path=cookie_path)

    try:
        if resume and os.path.isfile(cast_path):
            cast, cast_rows = load_existing_cast(cast_path)
            log(f"[cast] 复用已有演职员表（{len(cast)} 条）")
        else:
            cast, cast_rows = fetch_cast(client, sid)
            log(f"[cast] {len(cast)} 条演职员记录")

        photos, reported_total = list_photos(
            client, sid, subtype=args.subtype,
            max_pages=args.max_pages, limit=args.limit
        )
    except NetworkBlockedError as exc:
        log(f"[env] {exc}")
        sys.exit(EXIT_NETWORK_BLOCKED)

    log(f"[total] 待处理 {len(photos)} 张剧照（页面标注总数：{reported_total or '未知'}）")
    existing = load_existing_manifest(manifest_path) if resume else {}
    album = os.path.join(out, "_全部剧照")
    os.makedirs(album, exist_ok=True)

    # 先串行（限速友好）拉详情页并提交图片下载任务到 CDN 线程池
    records = [None] * len(photos)
    seen_sha = {}
    futures = {}
    cookies_snapshot = dict(client.s.cookies)

    stats = {"total": len(photos), "downloaded": 0, "reused": 0,
             "skipped_filter": 0, "skipped_unlabeled": 0,
             "duplicates": 0, "failed": 0}

    with ThreadPoolExecutor(max_workers=max(1, args.img_workers)) as pool:
        for idx, (pid, info) in enumerate(photos.items()):
            order = idx + 1
            fname = f"{order:03d}_{pid}.webp"
            img_path = os.path.join(album, fname)

            # 断点续传：已有记录且（文件存在或先前明确过滤跳过）
            prev = existing.get(pid)
            if prev and prev.get("file"):
                prev_full = os.path.join(out, prev["file"])
                if os.path.isfile(prev_full):
                    prev["order"] = order
                    records[idx] = prev
                    if prev.get("sha256"):
                        seen_sha.setdefault(prev["sha256"], pid)
                    stats["reused"] += 1
                    continue

            try:
                detail = client.get(info["page"])
            except NetworkBlockedError as exc:
                log(f"[env] {exc}")
                sys.exit(EXIT_NETWORK_BLOCKED)
            except RuntimeError as exc:
                log(f"[detail] {pid} 失败：{exc}")
                records[idx] = {
                    "order": order, "photo_id": pid, "page": info["page"],
                    "image_url": "", "file": "", "sha256": "", "dims": "",
                    "celebs": "", "roles": "", "duplicate_of": "",
                    "note": "详情页抓取失败",
                }
                stats["failed"] += 1
                continue

            celebs, main = parse_detail(detail.text)
            names = [cn_name(c.get("title", "")) for c in celebs if c.get("title")]
            roles = [cast.get(n) for n in names]
            if not main:
                main = (info["thumb"] or "").replace("/view/photo/m/", "/view/photo/l/")

            # 按 --only-labeled / --actors 过滤，避免下载无用大图
            if args.only_labeled and not names:
                records[idx] = {
                    "order": order, "photo_id": pid, "page": info["page"],
                    "image_url": main, "file": "", "sha256": "", "dims": "",
                    "celebs": "", "roles": "", "duplicate_of": "",
                    "note": "未标注人物（已跳过下载）",
                }
                stats["skipped_unlabeled"] += 1
                log(f"[{order:03d}/{len(photos)}] {pid} 未标注 -> 跳过下载")
                client.sleep_jitter()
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
                    client.sleep_jitter()
                    continue

            fut = pool.submit(download_image_standalone, main, info["page"],
                              img_path, cookies_snapshot)
            futures[fut] = (idx, order, pid, info, main, fname, img_path, names, roles)
            client.sleep_jitter()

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
        w = csv.DictWriter(f, fieldnames=["演员", "角色", "演职员页原文", "来源"])
        w.writeheader()
        w.writerows(cast_rows)

    write_readme(out, sid, "fetch")
    log(f"[done] {len(records)} 条记录 -> {manifest_path}（新下载 {stats['downloaded']}，"
        f"续传复用 {stats['reused']}，过滤跳过 {stats['skipped_filter'] + stats['skipped_unlabeled']}，"
        f"重复图 {stats['duplicates']}，失败 {stats['failed']}）")

    sheets = []
    if args.with_sheets:
        sheets = build_contact_sheets(
            out, thumb=args.thumb, tile=args.sheet_tile, quality=args.quality,
            include_unlabeled=args.include_unlabeled,
        )

    if args.json:
        emit_json({
            "out_dir": out,
            "subject_id": sid,
            "reported_total": reported_total,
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
    cmd = ["montage", "-font", "Helvetica", "-pointsize", "18",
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

    # 同时兼容 -gravity NorthWest (+gap+gap) 与旧版居中拼图：优先查 +gap+gap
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

    # 兼容多演员同框多保留路径（用 "; " 分隔）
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

    # 清理 cookie 缓存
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
        # 优先遵循 keep.json 顺序，新增手工图排在后面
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


def main():
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    ins = sub.add_parser("inspect", help="轻量探测豆瓣条目演职员与剧照总数")
    ins.add_argument("--subject-id", required=True)
    ins.add_argument("--subtype", default="a")
    ins.add_argument("--delay", type=float, default=0.25)
    ins.add_argument("--retries", type=int, default=3)
    ins.add_argument("--json", action="store_true")
    ins.set_defaults(func=cmd_inspect)

    f = sub.add_parser("fetch", help="抓取并分类下载（支持过滤、并发CDN、续传与自动建联系表）")
    f.add_argument("--subject-id", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--subtype", default="a", help="a=全部剧照，o=官方，c=截图，w=幕后")
    f.add_argument("--actors", help="仅下载指定演员（逗号/顿号分隔，如 李帝勋,金惠秀）")
    f.add_argument("--only-labeled", action="store_true", help="跳过未标注人物的大图下载")
    f.add_argument("--delay", type=float, default=0.25, help="详情页基础间隔秒数（遇限流自动退避）")
    f.add_argument("--img-workers", type=int, default=6, help="CDN 图片并发下载线程数")
    f.add_argument("--retries", type=int, default=3)
    f.add_argument("--max-pages", type=int, default=30, help="列表页上限")
    f.add_argument("--limit", type=int, default=0, help="仅抓前 N 张（提前停止翻页）")
    f.add_argument("--no-resume", action="store_true", help="禁用断点续传")
    f.add_argument("--force", action="store_true")
    f.add_argument("--with-sheets", action="store_true", help="抓取完成后自动生成联系表")
    f.add_argument("--thumb", type=int, default=260)
    f.add_argument("--sheet-tile", type=int, default=4)
    f.add_argument("--quality", type=int, default=75)
    f.add_argument("--include-unlabeled", action="store_true")
    f.add_argument("--json", action="store_true")
    f.set_defaults(func=cmd_fetch)

    s = sub.add_parser("sheets", help="生成低体积去重人工筛选联系表")
    s.add_argument("--dir", required=True)
    s.add_argument("--out")
    s.add_argument("--thumb", type=int, default=260)
    s.add_argument("--tile", type=int, default=4)
    s.add_argument("--quality", type=int, default=75)
    s.add_argument("--include-unlabeled", action="store_true")
    s.add_argument("--include-duplicates", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_sheets)

    pr = sub.add_parser("prune", help="备份→删除→无损拼图→更新清单/README→内置SHA-256+RMSE校验")
    pr.add_argument("--dir", required=True)
    pr.add_argument("--keep", required=True)
    pr.add_argument("--subject-id")
    pr.add_argument("--backup-dir")
    pr.add_argument("--tile", type=int, default=2)
    pr.add_argument("--gap", type=int, default=12)
    pr.add_argument("--dry-run", action="store_true")
    pr.add_argument("--no-overview", action="store_true")
    pr.add_argument("--clean-temp", action="store_true")
    pr.add_argument("--skip-rmse", action="store_true")
    pr.add_argument("--json", action="store_true")
    pr.set_defaults(func=cmd_prune)

    co = sub.add_parser("compose", help="局部或全量重拼无损大图并做 RMSE 校验")
    co.add_argument("--dir", required=True)
    co.add_argument("--actor", action="append", help="指定重拼的演员-角色目录名（可多次传入）")
    co.add_argument("--tile", type=int, default=2)
    co.add_argument("--gap", type=int, default=12)
    co.add_argument("--no-overview", action="store_true")
    co.add_argument("--json", action="store_true")
    co.set_defaults(func=cmd_compose)

    ex = sub.add_parser("extract-frame", help="从本地正片用 ffmpeg 无损抽帧补图（无视频则跳过）")
    ex.add_argument("--dir", required=True)
    ex.add_argument("--actor", required=True, help="目标目录名（如 赵震雄-李材韩）")
    ex.add_argument("--time", required=True, help="抽帧时间点（如 00:08:54 或 534）")
    ex.add_argument("--video", help="显式指定本地视频路径")
    ex.add_argument("--video-dir", action="append", help="搜索视频的目录（可多次传入）")
    ex.add_argument("--name", help="输出 PNG 文件名")
    ex.add_argument("--replace", help="当目录已满 4 张时，指定要替换掉的旧文件名")
    ex.add_argument("--recompose", action="store_true", help="抽帧后自动重拼该角色大图")
    ex.add_argument("--tile", type=int, default=2)
    ex.add_argument("--gap", type=int, default=12)
    ex.add_argument("--no-overview", action="store_true")
    ex.add_argument("--json", action="store_true")
    ex.set_defaults(func=cmd_extract_frame)

    v = sub.add_parser("verify", help="校验目录数量、图片格式、SHA-256 与拼图 RMSE 零误差")
    v.add_argument("--dir", required=True)
    v.add_argument("--gap", type=int, default=12)
    v.add_argument("--skip-rmse", action="store_true")
    v.add_argument("--json", action="store_true")
    v.set_defaults(func=cmd_verify)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
