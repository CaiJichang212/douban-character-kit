#!/usr/bin/env python3
"""豆瓣公共网络客户端、演职员解析与图像工具集（douban-character-kit v3）。"""
import csv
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
import threading
import time
import urllib.parse
from pathlib import Path

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError as exc:  # pragma: no cover
    sys.exit(f"缺少依赖：{exc}（需要 requests、beautifulsoup4）")

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NETWORK_BLOCKED = 2
EXIT_NOT_FOUND = 3
EXIT_GATE_BLOCKED = 4

GATE_MARKERS = (
    "sec.douban.com/b",
    "accounts.douban.com",
    "登录跳转页",
    "检测到有异常请求",
)

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
              "image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
SEC_URL = "https://sec.douban.com/c"
SUGGEST_URL = "https://movie.douban.com/j/subject_suggest?q={query}"
PHOTOS_URL = ("https://movie.douban.com/subject/{sid}/photos"
              "?type=S&start={start}&sortby=actor&size=a&subtype={subtype}"
              "&appeared_personage_ids=[]")
PHOTOS_BY_PERSONAGE_URL = ("https://movie.douban.com/subject/{sid}/photos"
                           "?type=S&start={start}&sortby={sortby}&size=a&subtype=a"
                           "&appeared_personage_ids={pid}")
POSTERS_URL = ("https://movie.douban.com/subject/{sid}/photos"
               "?type=R&start={start}&sortby=like&size=a&subtype=a"
               "&appeared_personage_ids=")
WALLPAPERS_URL = ("https://movie.douban.com/subject/{sid}/photos"
                  "?type=W&start={start}&sortby={sortby}&size=a&subtype=a")
CAST_URL = "https://movie.douban.com/subject/{sid}/celebrities"
SUBJECT_URL = "https://movie.douban.com/subject/{sid}/"

IMAGE_EXTS = (".webp", ".png", ".jpg", ".jpeg")
VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".ts", ".avi", ".m4v", ".webm", ".flv")
COOKIE_FILE = ".douban_session.json"
COOKIE_TTL_SECONDS = 6 * 3600


class NetworkBlockedError(RuntimeError):
    """确定性网络/DNS 不可达错误（如无网沙箱），不应重试。"""


class DoubanNotFoundError(RuntimeError):
    """豆瓣页面不存在（HTTP 404 或页面不存在），应立即失败不重试。"""


class DoubanGateBlockedError(RuntimeError):
    """命中豆瓣登录跳转/风控门禁或连续 403 熔断，应立即失败不重试。"""


def is_gate_html(text: str, url: str = "") -> bool:
    """判断响应内容或最终 URL 是否命中豆瓣登录/风控门禁。

    注意：对可自动求解的 `sec.douban.com/c` PoW 挑战页（含 `name="cha"`）必须返回 False。
    """
    u = str(url or "")
    t = str(text or "")
    u_lower = u.lower()
    if "sec.douban.com/b" in u_lower or "accounts.douban.com" in u_lower:
        return True
    if 'name="cha"' in t:
        return False
    for marker in GATE_MARKERS:
        if marker in t or marker in u:
            return True
    return False


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def emit_json(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def safe_name(text):
    """清理路径/文件名非法字符，将斜杠转为 `-` 并折叠空白。"""
    s = re.sub(r"\s*[/\\]\s*", "-", str(text))
    s = re.sub(r'[:*?"<>|\n\r\t]', "_", s)
    s = re.sub(r"\s+", " ", s).strip().strip(".")
    return s or "未命名"


def safe_rel(path):
    parts = [safe_name(p) for p in str(path).strip("/").split("/") if p]
    return os.path.join(*parts) if parts else ""


def cn_name(raw):
    """提取演职员中文译名，保留连字符（如古古·姆巴塔-劳）与中间字母缩写（如理查德·E·格兰特、T·瑞安·莫尼）。"""
    s = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not s:
        return ""
    # 匹配：中文字符 / 连续大写缩写字母(如 E/A/T/Jr 等与中点相连) / 连字符组成的中文译名前缀
    # 示例：
    # - 古古·姆巴塔-劳 Gugu Mbatha-Raw -> 古古·姆巴塔-劳
    # - 理查德·E·格兰特 Richard E. Grant -> 理查德·E·格兰特
    # - 大卫·A·麦克唐纳 David A MacDonald -> 大卫·A·麦克唐纳
    # - T·瑞安·莫尼 T. Ryan Mooney -> T·瑞安·莫尼
    # - 郭京飞 Jingfei Guo -> 郭京飞
    m = re.match(
        r"^((?:[A-Za-z]{1,3}[·・])?[\u4e00-\u9fff]+(?:[·・-](?:[\u4e00-\u9fff]+|[A-Za-z]{1,3}))*)",
        s,
    )
    if m and re.search(r"[\u4e00-\u9fff]", m.group(1)):
        return m.group(1).strip("·・- ")
    return s


def parse_actor_filter(raw):
    if not raw:
        return None
    parts = re.split(r"[,，、;\s]+", raw.strip())
    names = {cn_name(p) for p in parts if p.strip()}
    return names or None


def parse_role_text(rt):
    """解析演职员 .role 文本中的角色名，兼容 `饰` / `配` 与嵌套括号、多余空白。"""
    text = re.sub(r"\s+", " ", str(rt or "")).strip()
    if not text:
        return None
    idx = None
    for marker in ("(饰", "(配", "（饰", "（配"):
        pos = text.find(marker)
        if pos != -1:
            idx = pos
            break
    if idx is not None:
        # 使用括号深度平衡提取外层角色片段，避免被 (uncredited) 内层右括号提前截断
        depth = 0
        end = len(text)
        for i in range(idx, len(text)):
            ch = text[i]
            if ch in "(（":
                depth += 1
            elif ch in ")）":
                depth -= 1
                if depth <= 0:
                    end = i
                    break
        inner = text[idx + 1:end].strip()
        role = re.sub(r"^(?:饰|配)\s*", "", inner).strip()
    else:
        m = re.search(r"(?:饰|配)\s*(.+)$", text)
        if not m:
            return None
        role = m.group(1).strip()

    role = re.sub(r"\s*\(uncredited\)*\s*$", "", role, flags=re.IGNORECASE).strip()
    role = re.sub(r"(?:\s*/)?\s*\.\.\.\s*$", "", role).strip()
    role = role.strip(")） /").strip()
    return role or None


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
        if seg_len < 2:
            return None
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            sof = fh.read(5)
            if len(sof) < 5:
                return None
            h, w = struct.unpack(">HH", sof[1:5])
            return w, h
        fh.seek(seg_len - 2, os.SEEK_CUR)


def image_size_tuple(path):
    """纯 Python 零子进程读取 WebP/PNG/JPEG 像素尺寸，必要时回退 identify/magick。"""
    p = os.fspath(path)
    try:
        with open(p, "rb") as fh:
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

    for cmd in (["identify", "-format", "%w %h", p],
                ["magick", "identify", "-format", "%w %h", p]):
        if not shutil.which(cmd[0]):
            continue
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
            m = re.match(r"^(\d+)[\sx]+(\d+)$", out)
            if m:
                return int(m.group(1)), int(m.group(2))
        except Exception:  # noqa: BLE001
            pass
    return None


def get_image_dimensions(path: str | Path) -> tuple[int, int]:
    """纯标准库读取 PNG/JPEG/WebP 尺寸（必要时回退 identify），绝不导入 PIL。"""
    sz = image_size_tuple(path)
    return sz if sz else (0, 0)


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


def load_cookie_file(session, cookie_file):
    """加载 Netscape cookies.txt 或 JSON Cookie 文件。"""
    if not cookie_file or not os.path.isfile(cookie_file):
        return 0
    count = 0
    try:
        with open(cookie_file, encoding="utf-8") as f:
            raw = f.read().strip()
        if raw.startswith("{") or raw.startswith("["):
            data = json.loads(raw)
            items = data.get("cookies", []) if isinstance(data, dict) else data
            for c in items:
                if isinstance(c, dict) and c.get("name"):
                    session.cookies.set(
                        c["name"], c.get("value", ""),
                        domain=c.get("domain", ".douban.com"),
                        path=c.get("path", "/"),
                    )
                    count += 1
        else:
            for line in raw.splitlines():
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 7:
                    session.cookies.set(parts[5], parts[6], domain=parts[0], path=parts[2])
                    count += 1
        if count:
            log(f"[cookie-file] 导入 {count} 条外部 Cookie")
    except Exception as exc:  # noqa: BLE001
        log(f"[warn] 读取 cookie-file 失败：{exc}")
    return count


def parse_suggest_items(
    items: list[dict],
    year: str | None = None,
    limit: int = 8,
) -> list[dict]:
    """规范化豆瓣 `/j/subject_suggest` 返回条目并支持按年份过滤。"""
    target_year = str(year).strip() if year is not None and str(year).strip() else None
    results: list[dict] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        sid = str(item.get("id") or item.get("subject_id") or "").strip()
        if not sid and url:
            m = re.search(r"/subject/(\d+)", url)
            if m:
                sid = m.group(1)
        if not sid:
            continue
        if not url:
            url = SUBJECT_URL.format(sid=sid)
        item_year = str(item.get("year") or "").strip()
        if target_year and item_year != target_year:
            continue
        results.append({
            "subject_id": sid,
            "title": str(item.get("title") or "").strip(),
            "sub_title": str(item.get("sub_title") or "").strip(),
            "year": item_year,
            "type": str(item.get("type") or "").strip(),
            "url": url,
        })
    if limit is not None and limit >= 0:
        return results[:limit]
    return results


def _clean_md_cell(text: str) -> str:
    s = str(text or "").strip()
    s = re.sub(r"[`*]+", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _store_role_entry(mapping: dict[str, str], actor: str, role: str) -> None:
    a = _clean_md_cell(actor)
    r = _clean_md_cell(role)
    if not a or not r:
        return
    # 拆分可能由 `/` 隔开的多个别名（如 "Peter Dinklage / 彼特·丁拉基"）
    candidates = [a]
    if "/" in a:
        candidates.extend(p.strip() for p in a.split("/") if p.strip())
    for cand in candidates:
        if not cand:
            continue
        mapping[cand] = r
        cn = cn_name(cand)
        if cn:
            mapping[cn] = r
            if cand.startswith(cn) and len(cand) > len(cn):
                en_tail = cand[len(cn):].strip(" -/()（）")
                if en_tail:
                    mapping[en_tail] = r


def _decode_text_file(path: str | Path) -> str:
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def load_role_map(paths: list[str] | str) -> dict[str, str]:
    """从 .json / .csv / .md 文件加载 `{actor_key: role_name}` 映射表。"""
    if not paths:
        return {}
    path_list = [paths] if isinstance(paths, (str, Path)) else list(paths)
    mapping: dict[str, str] = {}

    for p in path_list:
        if not p:
            continue
        fp = Path(p)
        if not fp.is_file():
            log(f"[warn] role-map 文件不存在，已跳过：{fp}")
            continue
        suffix = fp.suffix.lower()
        text = _decode_text_file(fp)

        if suffix == ".json":
            try:
                data = json.loads(text)
            except Exception as exc:  # noqa: BLE001
                log(f"[warn] 解析 role-map JSON 失败（{fp}）：{exc}")
                continue
            if isinstance(data, dict):
                # 既支持 {actor: role}，也兼容 {"roles": [...]} / {"actors": [...]}
                if all(isinstance(v, str) for v in data.values()):
                    for k, v in data.items():
                        _store_role_entry(mapping, str(k), v)
                else:
                    for key in ("roles", "actors", "cast", "items"):
                        val = data.get(key)
                        if isinstance(val, list):
                            for item in val:
                                if isinstance(item, dict):
                                    actor = item.get("actor") or item.get("演员") or item.get("name") or ""
                                    role = item.get("role") or item.get("角色") or item.get("character") or ""
                                    _store_role_entry(mapping, str(actor), str(role))
            elif isinstance(data, list):
                for item in data:
                    if isinstance(item, dict):
                        actor = item.get("actor") or item.get("演员") or item.get("name") or ""
                        role = item.get("role") or item.get("角色") or item.get("character") or ""
                        _store_role_entry(mapping, str(actor), str(role))

        elif suffix == ".csv":
            reader = csv.DictReader(text.splitlines())
            if not reader.fieldnames:
                continue
            fields = [f.strip() for f in reader.fieldnames if f is not None]
            actor_col = next(
                (f for f in fields if f.lower() in ("演员", "actor", "演员名", "演职员", "name", "中文名")),
                None,
            )
            role_col = next(
                (f for f in fields if f.lower() in ("角色", "role", "角色名", "character", "饰演角色")),
                None,
            )
            if actor_col is None and role_col is None and len(fields) >= 2:
                actor_col, role_col = fields[0], fields[1]
            if not actor_col or not role_col:
                continue
            for row in reader:
                _store_role_entry(mapping, row.get(actor_col, ""), row.get(role_col, ""))

        elif suffix in (".md", ".markdown", ".txt"):
            lines = text.splitlines()
            table_actor_idx = None
            table_role_idx = None
            for raw_line in lines:
                line = raw_line.strip()
                if not line:
                    table_actor_idx = None
                    table_role_idx = None
                    continue
                if "|" in line:
                    cells = [_clean_md_cell(c) for c in line.strip("|").split("|")]
                    if all(re.fullmatch(r"[:\-\s]*", c) for c in cells):
                        continue
                    lower_cells = [c.lower() for c in cells]
                    has_actor_hdr = any(
                        any(k in lc for k in ("演员", "actor", "演职员"))
                        for lc in lower_cells
                    )
                    has_role_hdr = any(
                        any(k in lc for k in ("角色", "role", "人物", "character"))
                        for lc in lower_cells
                    )
                    if has_actor_hdr and has_role_hdr:
                        table_actor_idx = next(
                            i for i, lc in enumerate(lower_cells)
                            if any(k in lc for k in ("演员", "actor", "演职员"))
                        )
                        table_role_idx = next(
                            i for i, lc in enumerate(lower_cells)
                            if any(k in lc for k in ("角色", "role", "人物", "character"))
                        )
                        continue
                    if (table_actor_idx is not None and table_role_idx is not None
                            and max(table_actor_idx, table_role_idx) < len(cells)):
                        _store_role_entry(mapping, cells[table_actor_idx], cells[table_role_idx])
                        continue
                else:
                    table_actor_idx = None
                    table_role_idx = None

                # Markdown bullet / list line:
                # 1) "角色 — Role (Actor)" / "角色 - Role (Actor)" / "角色（Actor）"
                clean_item = re.sub(r"^\s*(?:[-*+•]|\d+[.)])\s+", "", line).strip()
                if not clean_item or clean_item.startswith("#"):
                    continue
                m_paren = re.match(
                    r"^(.+?)\s*(?:[—–\-]\s*[^()（）]+?)?\s*[（(]([^()（）]+)[)）]\s*$",
                    clean_item,
                )
                if m_paren:
                    role_part = _clean_md_cell(m_paren.group(1))
                    actor_part = _clean_md_cell(m_paren.group(2))
                    # 去掉 role_part 末尾残留的破折号
                    role_part = re.split(r"\s*[—–]\s*", role_part)[0].strip()
                    if actor_part and role_part:
                        _store_role_entry(mapping, actor_part, role_part)
                        continue
                # 2) "演员-角色" / "演员：角色" / "演员: 角色"
                m_pair = re.match(r"^([^:：\-—–]+?)\s*[:：\-—–]\s*(.+)$", clean_item)
                if m_pair:
                    left = _clean_md_cell(m_pair.group(1))
                    right = _clean_md_cell(m_pair.group(2))
                    if left and right:
                        _store_role_entry(mapping, left, right)

    return mapping


def _lookup_role_map(role_map: dict[str, str] | None, name: str, raw_name: str) -> str | None:
    if not role_map:
        return None
    candidates = [name, cn_name(name), raw_name, cn_name(raw_name)]
    if raw_name and name and raw_name.startswith(name) and len(raw_name) > len(name):
        en_tail = raw_name[len(name):].strip(" -/()（）")
        if en_tail:
            candidates.append(en_tail)
    for key in candidates:
        if key and key in role_map and role_map[key]:
            return role_map[key]
    lower_map = {k.lower(): v for k, v in role_map.items() if k and v}
    for key in candidates:
        if key and key.lower() in lower_map:
            return lower_map[key.lower()]
    return None


class DoubanClient:
    """线程安全的豆瓣请求客户端：PoW 求解、Cookie 共享、Fail-Fast 与受控并发限流。"""

    def __init__(self, delay=0.25, retries=3, cookie_path=None, cookie_file=None):
        self.s = requests.Session()
        self.delay = delay
        self.base_delay = delay
        self.retries = retries
        self.cookie_path = cookie_path
        self.cookie_file = cookie_file
        self._lock = threading.RLock()
        self._rate_lock = threading.Lock()
        self._next_req_at = 0.0
        self._local = threading.local()
        self._cookie_snapshot = []
        self._cookie_version = 0
        self._consecutive_403 = 0
        self.max_consecutive_403 = 5
        self._load_cookies()
        if cookie_file:
            load_cookie_file(self.s, cookie_file)
            self._sync_snapshot_locked()

    def _sync_snapshot_locked(self):
        self._cookie_snapshot = [
            {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
            for c in self.s.cookies
        ]
        self._cookie_version += 1

    def _get_thread_session(self):
        sess = getattr(self._local, "session", None)
        ver = getattr(self._local, "cookie_version", -1)
        if sess is None:
            sess = requests.Session()
            self._local.session = sess
        with self._lock:
            target_ver = self._cookie_version
            snap = list(self._cookie_snapshot) if ver != target_ver else None
        if snap is not None:
            for c in snap:
                sess.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
            self._local.cookie_version = target_ver
        return sess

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
            self._sync_snapshot_locked()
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

    def cookies_dict(self):
        with self._lock:
            return {c["name"]: c["value"] for c in self._cookie_snapshot}

    def acquire_rate_slot(self):
        """全局令牌桶节流，确保多线程并发时维持可控最小间隔。"""
        with self._rate_lock:
            now = time.monotonic()
            interval = max(0.0, self.delay) + random.uniform(0.02, 0.08)
            wait = self._next_req_at - now
            if wait > 0:
                self._next_req_at = max(self._next_req_at, now) + interval
            else:
                self._next_req_at = now + interval
        if wait > 0:
            time.sleep(wait)

    def sleep_jitter(self):
        if self.delay <= 0:
            return
        time.sleep(self.delay + random.uniform(0.03, 0.12))

    def _check_response_status(self, r, url):
        """统一检测 404/页面不存在、登录/风控门禁、以及连续 403 熔断。"""
        self._local.resp_checked = True
        status = getattr(r, "status_code", 0)
        text = getattr(r, "text", "") or ""
        final_url = getattr(r, "url", "") or ""

        if status == 404 or "页面不存在" in text:
            raise DoubanNotFoundError(f"豆瓣页面不存在（HTTP {status}）：{url}")
        if is_gate_html(text, final_url):
            raise DoubanGateBlockedError(
                f"命中豆瓣登录/风控门禁（HTTP {status}，url={final_url or url}）"
            )
        if status == 403:
            with self._lock:
                self._consecutive_403 += 1
                c403 = self._consecutive_403
            if c403 >= self.max_consecutive_403:
                raise DoubanGateBlockedError(
                    f"连续 {c403} 次 HTTP 403，触发门禁熔断：{url}"
                )
        elif status == 200 and 'name="cha"' not in text:
            with self._lock:
                self._consecutive_403 = 0

    def _solve_with_session(self, sess, url, headers=None):
        req_headers = {**HEADERS, **(headers or {})}
        try:
            r = sess.get(url, headers=req_headers, timeout=30)
        except Exception as exc:
            if is_network_blocked_exc(exc):
                raise NetworkBlockedError(
                    f"网络不可达或 DNS 解析失败（{url}）：{exc}"
                ) from exc
            raise

        self._check_response_status(r, url)
        if 'name="cha"' not in (getattr(r, "text", "") or ""):
            return r

        # 挑战求解串行化，避免多线程重复解 PoW
        with self._lock:
            # 再次使用最新共享 Cookie 重试一次，若已有兄弟线程解出则直接通过
            for c in self._cookie_snapshot:
                sess.cookies.set(c["name"], c["value"], domain=c["domain"], path=c["path"])
            r_retry = sess.get(url, headers=req_headers, timeout=30)
            self._check_response_status(r_retry, url)
            if 'name="cha"' not in (getattr(r_retry, "text", "") or ""):
                return r_retry

            r = r_retry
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
            resp = sess.post(
                SEC_URL,
                data={"tok": tok.group(1), "cha": cha_val,
                      "sol": str(nonce), "red": red.group(1)},
                headers={**HEADERS, "Referer": r.url, "Origin": "https://sec.douban.com",
                         "Content-Type": "application/x-www-form-urlencoded"},
                allow_redirects=True, timeout=30,
            )
            self._check_response_status(resp, url)
            if resp.status_code == 200 and 'name="cha"' not in resp.text:
                for c in sess.cookies:
                    self.s.cookies.set(c.name, c.value, domain=c.domain, path=c.path)
                self._sync_snapshot_locked()
                self._save_cookies()
            return resp

    def get(self, url, referer=None, paced=False):
        last = None
        extra_headers = {"Referer": referer} if referer else None
        for i in range(self.retries):
            if paced:
                self.acquire_rate_slot()
            sess = self._get_thread_session()
            try:
                self._local.resp_checked = False
                r = self._solve_with_session(sess, url, headers=extra_headers)
                if not getattr(self._local, "resp_checked", False):
                    self._check_response_status(r, url)
                if r.status_code == 200 and 'name="cha"' not in r.text:
                    return r
                last = r.status_code if r.status_code != 200 else "仍返回挑战页"
                if r.status_code in (403, 429) or last == "仍返回挑战页":
                    with self._lock:
                        self.delay = min(max(self.delay * 1.8, 0.7), 2.5)
                log(f"[http] {url} -> {last}，重试 {i + 1}/{self.retries}（当前间隔 {self.delay:.2f}s）")
            except (NetworkBlockedError, DoubanNotFoundError, DoubanGateBlockedError):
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

    def search_subjects(
        self,
        query: str,
        year: str | None = None,
        limit: int = 8,
    ) -> list[dict]:
        """调用豆瓣 subject_suggest 接口搜索条目并按需过滤年份。"""
        q = urllib.parse.quote(str(query or "").strip())
        if not q:
            return []
        url = SUGGEST_URL.format(query=q)
        r = self.get(url, referer="https://movie.douban.com/")
        try:
            data = r.json()
        except Exception:  # noqa: BLE001
            data = json.loads(r.text or "[]")
        if not isinstance(data, list):
            return []
        return parse_suggest_items(data, year=year, limit=limit)


def _extract_celebrity_id(li):
    for a in li.select("a[href]"):
        href = a.get("href") or ""
        m = re.search(r"/(?:celebrity|personage)/(\d+)/", href)
        if m:
            return m.group(1)
    return None


def _is_cast_section(heading_text):
    t = re.sub(r"\s+", " ", heading_text or "").strip()
    return ("演员" in t) or bool(re.search(r"\bCast\b", t, re.IGNORECASE))


def _record_cast_entry(cast, cast_by_id, rows, name, cid, role, raw_name, role_raw, source_url):
    # 非空角色优先保护：绝不用 None/空串覆盖已有合法角色
    if name not in cast or (role and not cast[name]):
        cast[name] = role
    if cid:
        if cid not in cast_by_id or (role and not cast_by_id[cid][1]):
            cast_by_id[cid] = (name, role)
    rows.append({
        "演员": name,
        "角色": role or "",
        "影人ID": cid or "",
        "演职员页原文": f"{raw_name} | {role_raw}",
        "来源": source_url,
    })


def fetch_cast(client, sid, cast_only=True, role_map: dict[str, str] | None = None):
    """解析豆瓣演职员表。

    返回 `(cast, rows, cast_by_id)`:
    - `cast`: `{中文名: 角色名或 None}`
    - `rows`: CSV 明细行
    - `cast_by_id`: `{celebrity_id: (中文名, 角色名或 None)}`
    """
    cast, rows, cast_by_id = {}, [], {}
    for url in (CAST_URL.format(sid=sid), SUBJECT_URL.format(sid=sid)):
        try:
            r = client.get(url)
        except (NetworkBlockedError, DoubanNotFoundError, DoubanGateBlockedError):
            raise
        except RuntimeError:
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        block = soup.select_one("#celebrities") or soup
        wrappers = block.select(".list-wrapper")
        found = 0

        if wrappers:
            for wrap in wrappers:
                h2 = wrap.select_one("h2")
                sec_title = h2.get_text(" ", strip=True) if h2 else ""
                if cast_only and sec_title and not _is_cast_section(sec_title):
                    continue
                for li in wrap.select("li"):
                    name_el = li.select_one(".name")
                    role_el = li.select_one(".role")
                    if not name_el:
                        continue
                    raw_name = name_el.get_text(" ", strip=True)
                    name = cn_name(raw_name)
                    if not name:
                        continue
                    cid = _extract_celebrity_id(li)
                    role_raw = role_el.get_text(" ", strip=True) if role_el else ""
                    role = parse_role_text(role_raw) or _lookup_role_map(role_map, name, raw_name)
                    _record_cast_entry(cast, cast_by_id, rows, name, cid, role, raw_name, role_raw, url)
                    found += 1
        else:
            for li in block.select("li"):
                name_el = li.select_one(".name")
                role_el = li.select_one(".role")
                if not name_el:
                    continue
                raw_name = name_el.get_text(" ", strip=True)
                name = cn_name(raw_name)
                if not name:
                    continue
                cid = _extract_celebrity_id(li)
                role_raw = role_el.get_text(" ", strip=True) if role_el else ""
                role = parse_role_text(role_raw) or _lookup_role_map(role_map, name, raw_name)
                _record_cast_entry(cast, cast_by_id, rows, name, cid, role, raw_name, role_raw, url)
                found += 1

        if found >= 1:
            break
    if not cast:
        raise RuntimeError("演职员页解析失败，无法建立「演员-角色」目录")
    return cast, rows, cast_by_id


def parse_total_count(html):
    m = re.search(r"共\s*(\d+)\s*张", html) or re.search(r"(\d+)\s*张", html)
    return int(m.group(1)) if m else None


def parse_subject_title(html):
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.select_one("#content h1")
    text = h1.get_text(" ", strip=True) if h1 else ""
    if not text and soup.title:
        text = soup.title.get_text(" ", strip=True)
    text = re.sub(r"\s*的(?:剧照|海报|全部图片).*$", "", text).strip()
    m = re.match(r"^([\u4e00-\u9fff0-9A-Za-z·・：:\-\s]+?)(?:\s+[A-Za-z].*)?$", text)
    if m and re.search(r"[\u4e00-\u9fff]", m.group(1)):
        return re.sub(r"\s+", "", m.group(1))
    return re.sub(r"\s+", " ", text).strip()


def download_image_standalone(url, referer, path, cookies=None):
    """独立线程下载 CDN 图片（img*.doubanio.com 无需串行锁）。"""
    sess = requests.Session()
    if cookies:
        sess.cookies.update(cookies)
    err = "未知错误"
    for attempt in range(3):
        try:
            r = sess.get(url, headers={**HEADERS, "Referer": referer}, timeout=45)
            if r.status_code == 200 and detect_image_format(r.content[:16]) is not None:
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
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


def pick_montage_font():
    """选择支持中文的 macOS/Linux ImageMagick 字体，防止联系表标签出现 ???。"""
    candidates = [
        "Hiragino-Sans-GB-W3",
        "Hiragino-Sans-GB-W6",
        "Songti-SC-Regular",
        "STHeiti-Light",
        "STHeiti",
        "PingFang-SC-Regular",
        "Arial-Unicode-MS",
        "Noto-Sans-CJK-SC",
        "WenQuanYi-Zen-Hei",
    ]
    if shutil.which("magick"):
        try:
            out = subprocess.run(["magick", "-list", "font"], capture_output=True, text=True, timeout=5).stdout
            for c in candidates:
                if c in out:
                    return c
        except Exception:  # noqa: BLE001
            pass
    for path in (
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/Library/Fonts/Arial Unicode.ttf",
    ):
        if os.path.isfile(path):
            return path
    return "Helvetica"
