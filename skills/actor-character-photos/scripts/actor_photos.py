#!/usr/bin/env python3
"""豆瓣「演员-人物照片与海报/壁纸」高性能流水线 v4（douban-character-kit）。

子命令（13 个）：
  search                检索豆瓣条目并按年份过滤，核实真实 subject-id
  reuse-season          跨季复用前季角色剧照、无损拼图与通用壁纸，计算精确缺口
  inspect               轻量探测豆瓣条目（默认仅演员 Cast + 剧照总数 + role-map 兜底）
  fetch                 解豆瓣挑战，按演员/影人直抓或浏览器 JSON 桥接并发下载并生成分页联系表
  sheets                生成低体积去重分页联系表（支持自动/显式纳入 _非角色/）
  prune                 备份 → 删除冗余 → 01_..04_ 前缀规范 → 无损拼图 → 清单与 RMSE=0 校验
  compose               单角色/全量局部无损重拼（支持 --reconcile-manifest 同步清单）
  extract-frame         从本地正片用 ffmpeg 无损抽帧补入角色目录（支持 --sweep 扫帧）
  extract-frames-batch  多集字幕对齐 + 25fps/语音互相关校准 + 批量避字幕扫帧与联系表
  verify                校验目录数量、图片魔数、SHA-256 与拼图 RMSE=0（兼容 keep.json 顺序）
  posters-scan          扫描海报/壁纸页（支持 auto 地区自适应、--exclude-ids 与浏览器 JSON）
  posters-download      CDN l/public 多线程直连下载、JPEG/长边校验与 _海报壁纸清单.csv 维护
  posters-archive       校验「查看大图」下载的原图 JPEG（魔数/方向/分辨率）并规范归档
"""
import argparse
import os
import sys

_SELF_DIR = os.path.dirname(os.path.abspath(__file__))
if _SELF_DIR not in sys.path:
    sys.path.insert(0, _SELF_DIR)

from douban_client import (  # noqa: E402
    EXIT_ERROR,
    EXIT_GATE_BLOCKED,
    EXIT_NETWORK_BLOCKED,
    EXIT_NOT_FOUND,
    EXIT_OK,
    DoubanClient,
    DoubanGateBlockedError,
    DoubanNotFoundError,
    NetworkBlockedError,
    emit_json,
    log,
)
from posters_pipeline import (  # noqa: E402
    cmd_posters_archive,
    cmd_posters_download,
    cmd_posters_scan,
)
from stills_pipeline import (  # noqa: E402
    cmd_compose,
    cmd_extract_frame,
    cmd_fetch,
    cmd_inspect,
    cmd_prune,
    cmd_reuse_season,
    cmd_sheets,
    cmd_verify,
)
from video_frames import cmd_extract_frames_batch  # noqa: E402


def cmd_search(args):
    client = DoubanClient(
        delay=args.delay,
        retries=args.retries,
        cookie_path=args.cookie_cache,
        cookie_file=args.cookie_file,
    )
    items = client.search_subjects(args.query, year=args.year, limit=args.limit)
    payload = {
        "ok": True,
        "query": args.query,
        "year": args.year or "",
        "count": len(items),
        "items": items,
    }
    if args.json:
        emit_json(payload)
    else:
        if not items:
            log(f"[search] 未找到匹配条目：{args.query}")
        for it in items:
            yr = it.get("year") or "----"
            sub = f" ({it['sub_title']})" if it.get("sub_title") else ""
            print(f"{it['subject_id']}\t{yr}\t{it['title']}{sub}\t{it['url']}")
    return EXIT_OK


def build_parser():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    # 1. search
    sr = sub.add_parser("search", help="检索豆瓣条目并核实真实 subject-id")
    sr.add_argument("--query", required=True, help="剧名/片名检索词")
    sr.add_argument("--year", help="按年份精确过滤（如 2013）")
    sr.add_argument("--limit", type=int, default=8, help="最多返回条数（默认 8）")
    sr.add_argument("--delay", type=float, default=0.25)
    sr.add_argument("--retries", type=int, default=3)
    sr.add_argument("--cookie-cache", help="复用共享 PoW Cookie 缓存路径")
    sr.add_argument("--cookie-file", help="可选外部已登录 Cookie 文件（JSON 或 Netscape）")
    sr.add_argument("--json", action="store_true")
    sr.set_defaults(func=cmd_search)

    # 2. inspect
    ins = sub.add_parser("inspect", help="轻量探测豆瓣条目演职员与剧照总数")
    ins.add_argument("--subject-id", required=True)
    ins.add_argument("--subtype", default="a")
    ins.add_argument("--cast-only", dest="cast_only", action="store_true", default=True,
                     help="仅解析「演员 Cast」区块（默认开启）")
    ins.add_argument("--include-crew", dest="cast_only", action="store_false",
                     help="包含导演/编剧/制片等全部演职员区块")
    ins.add_argument("--role-map", action="append",
                     help="外部演员-角色映射文件（.json/.csv/.md，可多次传入）")
    ins.add_argument("--delay", type=float, default=0.25)
    ins.add_argument("--retries", type=int, default=3)
    ins.add_argument("--cookie-cache", help="复用共享 PoW Cookie 缓存路径")
    ins.add_argument("--cookie-file", help="可选外部已登录 Cookie 文件（JSON 或 Netscape）")
    ins.add_argument("--json", action="store_true")
    ins.set_defaults(func=cmd_inspect)

    # 3. fetch
    f = sub.add_parser("fetch", help="抓取并分类下载（支持按影人直抓、浏览器 JSON 桥接与分页联系表）")
    f.add_argument("--subject-id", help="豆瓣数字条目 ID（使用 --from-browser-json 时可省略）")
    f.add_argument("--out", required=True)
    f.add_argument("--subtype", default="a", help="a=全部剧照，o=官方，c=截图，w=幕后")
    f.add_argument("--actors", help="仅下载指定演员（逗号/顿号分隔，如 李帝勋,金惠秀）")
    f.add_argument("--by-personage", action="store_true",
                     help="按演员影人 ID 直抓剧照列表并推导 l/public 大图，跳过详情页")
    f.add_argument("--no-by-personage", action="store_true",
                     help="禁用按影人直抓，强制走全量列表+详情页模式")
    f.add_argument("--sortby", default="like", choices=["like", "time", "size", "actor"],
                     help="列表排序方式（默认 like）")
    f.add_argument("--start-page", type=int, default=1, help="起始翻页页码（默认 1）")
    f.add_argument("--from-browser-json", help="从已登录浏览器导出的剧照 JSON 离线直连 CDN 下载")
    f.add_argument("--role-map", action="append",
                     help="外部演员-角色映射文件（.json/.csv/.md，可多次传入）")
    f.add_argument("--only-labeled", action="store_true", help="跳过未标注人物的大图下载")
    f.add_argument("--cast-only", dest="cast_only", action="store_true", default=True,
                   help="仅解析「演员 Cast」区块，避免制片人等岗位覆盖角色（默认开启）")
    f.add_argument("--include-crew", dest="cast_only", action="store_false",
                   help="包含全部演职员区块")
    f.add_argument("--delay", type=float, default=0.25, help="详情页基础间隔秒数（遇限流自动退避）")
    f.add_argument("--detail-workers", type=int, default=4, help="详情页受控并发线程数（默认 4）")
    f.add_argument("--img-workers", type=int, default=6, help="CDN 图片并发下载线程数")
    f.add_argument("--per-actor-cap", type=int, default=0, help="每位演员最多抓取张数上限（0=不限）")
    f.add_argument("--retries", type=int, default=3)
    f.add_argument("--max-pages", type=int, default=30, help="列表页上限（0=不限页）")
    f.add_argument("--limit", type=int, default=0, help="仅抓前 N 张（提前停止翻页）")
    f.add_argument("--cookie-cache", help="共享 PoW Cookie 缓存路径（默认 <out>/.douban_session.json）")
    f.add_argument("--cookie-file", help="可选外部已登录 Cookie 文件（JSON 或 Netscape）")
    f.add_argument("--no-resume", action="store_true", help="禁用断点续传")
    f.add_argument("--force", action="store_true")
    f.add_argument("--with-sheets", action="store_true", help="抓取完成后自动生成联系表")
    f.add_argument("--thumb", type=int, default=260)
    f.add_argument("--sheet-tile", type=int, default=4)
    f.add_argument("--quality", type=int, default=75)
    f.add_argument("--max-per-sheet", type=int, default=24, help="单张联系表最多缩略图数（超过自动分页，0=不分页）")
    f.add_argument("--max-sheets-per-actor", type=int, default=0, help="每位演员最多生成几页联系表（0=全部）")
    f.add_argument("--include-unlabeled", action="store_true")
    f.add_argument("--include-non-role", action="store_true", help="联系表显式包含 _非角色/ 目录")
    f.add_argument("--json", action="store_true")
    f.set_defaults(func=cmd_fetch)

    # 4. sheets
    s = sub.add_parser("sheets", help="生成低体积去重分页联系表")
    s.add_argument("--dir", required=True)
    s.add_argument("--out")
    s.add_argument("--thumb", type=int, default=260)
    s.add_argument("--tile", type=int, default=4)
    s.add_argument("--quality", type=int, default=75)
    s.add_argument("--max-per-sheet", type=int, default=24, help="单张联系表上限（超过自动分页，0=不分页）")
    s.add_argument("--max-sheets-per-actor", type=int, default=0, help="每位演员最多输出页数（0=全部）")
    s.add_argument("--include-unlabeled", action="store_true")
    s.add_argument("--include-non-role", action="store_true", help="显式包含 _非角色/ 子目录")
    s.add_argument("--include-duplicates", action="store_true")
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_sheets)

    # 5. prune
    pr = sub.add_parser("prune", help="备份→删除→前缀规范→无损拼图→更新清单/README→内置SHA-256+RMSE校验")
    pr.add_argument("--dir", required=True)
    pr.add_argument("--keep", required=True)
    pr.add_argument("--subject-id")
    pr.add_argument("--backup-dir")
    pr.add_argument("--tile", type=int, default=2)
    pr.add_argument("--gap", type=int, default=12)
    pr.add_argument("--prefix-order", dest="prefix_order", action="store_true", default=True,
                    help="按 keep.json 顺序规范化 01_..04_ 文件名前缀（默认开启）")
    pr.add_argument("--no-prefix-order", dest="prefix_order", action="store_false",
                    help="保持原文件名，不添加 01_..04_ 前缀")
    pr.add_argument("--incremental", action="store_true", help="增量合并模式（允许在已 prune 目录继续更新）")
    pr.add_argument("--dry-run", action="store_true")
    pr.add_argument("--no-overview", action="store_true")
    pr.add_argument("--clean-temp", action="store_true")
    pr.add_argument("--skip-rmse", action="store_true")
    pr.add_argument("--json", action="store_true")
    pr.set_defaults(func=cmd_prune)

    # 6. compose
    co = sub.add_parser("compose", help="局部或全量重拼无损大图并做 RMSE 校验")
    co.add_argument("--dir", required=True)
    co.add_argument("--actor", action="append", help="指定重拼的演员-角色目录名（可多次传入）")
    co.add_argument("--tile", type=int, default=2)
    co.add_argument("--gap", type=int, default=12)
    co.add_argument("--reconcile-manifest", action="store_true",
                    help="重拼后同步更新 keep.json 与 _抓取清单.csv")
    co.add_argument("--no-overview", action="store_true")
    co.add_argument("--json", action="store_true")
    co.set_defaults(func=cmd_compose)

    # 7. extract-frame
    ex = sub.add_parser("extract-frame", help="从本地正片用 ffmpeg 无损抽帧补图（无视频则跳过）")
    ex.add_argument("--dir", required=True)
    ex.add_argument("--actor", required=True, help="目标目录名（如 赵震雄-李材韩）")
    ex.add_argument("--time", required=True, help="抽帧时间点（如 00:08:54 或 534）")
    ex.add_argument("--video", help="显式指定本地视频路径")
    ex.add_argument("--video-dir", action="append", help="搜索视频的目录（可多次传入）")
    ex.add_argument("--name", help="输出 PNG 文件名")
    ex.add_argument("--replace", help="当目录已满 4 张时，指定要替换掉的旧文件名")
    ex.add_argument("--sweep", action="store_true", help="围绕目标时间点多偏移扫帧并输出联系表")
    ex.add_argument("--sweep-offsets", help="自定义扫帧偏移秒数列表（如 -4,-2,0,2,4）")
    ex.add_argument("--sweep-step", type=float, help="扫帧步进秒数（未传 --sweep-offsets 时生效）")
    ex.add_argument("--recompose", action="store_true", help="抽帧后自动重拼该角色大图")
    ex.add_argument("--tile", type=int, default=2)
    ex.add_argument("--gap", type=int, default=12)
    ex.add_argument("--no-overview", action="store_true")
    ex.add_argument("--json", action="store_true")
    ex.set_defaults(func=cmd_extract_frame)

    # 8. extract-frames-batch
    efb = sub.add_parser("extract-frames-batch", help="多集字幕对齐、25fps/语音校准与批量扫帧")
    efb.add_argument("--spec", "--actors-json", dest="spec",
                     help="批量抽帧规格 JSON（支持 targets/characters/actors 列表）")
    efb.add_argument("--actors", help="逗号/顿号分隔的目标角色名列表（未传 --spec 时使用）")
    efb.add_argument("--video-dir", required=True, help="本地正片视频目录")
    efb.add_argument("--sub-dir", help="本地字幕目录（默认同 --video-dir）")
    efb.add_argument("--out", default="_正片抽帧候选", help="候选帧与联系表输出目录")
    efb.add_argument("--fps-scale", default="auto", help="帧率缩放比例（auto|1.0|0.95904）")
    efb.add_argument("--sub-offset", type=float, default=0.0, help="字幕固定时间偏移秒数")
    efb.add_argument("--audio-align", action="store_true", help="启用 300-3400Hz 语音包络互相关自动对齐")
    efb.add_argument("--sweep-step", type=float, default=4.0, help="窗口内扫帧步进秒数（默认 4.0）")
    efb.add_argument("--max-candidates", type=int, default=24, help="每角色最大候选帧数（默认 24）")
    efb.add_argument("--avoid-subs", action="store_true", help="避开字幕活跃区间抽帧")
    efb.add_argument("--with-sheets", action="store_true", help="为每个角色生成 4 列联系表")
    efb.add_argument("--workers", type=int, default=4, help="ffmpeg 并发抽帧线程数（默认 4）")
    efb.add_argument("--json", action="store_true")
    efb.set_defaults(func=cmd_extract_frames_batch)

    # 9. reuse-season
    rs = sub.add_parser("reuse-season", help="跨季复用前季角色剧照、无损拼图与通用壁纸")
    rs.add_argument("--from-season", action="append", required=True,
                    help="前季剧照目录（可多次传入，前者优先级更高）")
    rs.add_argument("--to-dir", required=True, help="当前季目标输出目录")
    rs.add_argument("--character-doc", help="当前季角色清单文档（.md/.csv/.json）")
    rs.add_argument("--exclude-actors", help="不复用的演员或目录名（逗号/顿号分隔）")
    rs.add_argument("--normalize-prefix", dest="normalize_prefix", action="store_true", default=True,
                    help="复用时自动规范化 01_..04_ 顺序前缀（默认开启）")
    rs.add_argument("--no-normalize-prefix", dest="normalize_prefix", action="store_false",
                    help="保持源文件名，不重命名 01_..04_ 前缀")
    rs.add_argument("--posters-from", action="append", help="前季海报/壁纸目录（可多次传入）")
    rs.add_argument("--posters-to", help="通用壁纸复用目标目录")
    rs.add_argument("--copy-universal-wallpapers", action="store_true",
                    help="从 --posters-from 复制通用地图/徽章/世界观壁纸")
    rs.add_argument("--json", action="store_true")
    rs.set_defaults(func=cmd_reuse_season)

    # 10. verify
    v = sub.add_parser("verify", help="校验目录数量、图片格式、SHA-256 与拼图 RMSE 零误差")
    v.add_argument("--dir", required=True)
    v.add_argument("--gap", type=int, default=12)
    v.add_argument("--skip-rmse", action="store_true")
    v.add_argument("--json", action="store_true")
    v.set_defaults(func=cmd_verify)

    # 11. posters-scan
    ps = sub.add_parser("posters-scan", help="免登录扫描豆瓣海报/壁纸页并生成候选联系表")
    ps.add_argument("--subject-id", help="豆瓣数字条目 ID（使用 --from-browser-json 时可省略）")
    ps.add_argument("--out", required=True)
    ps.add_argument("--media-type", default="R", choices=["R", "W", "RW"],
                    help="R=海报，W=壁纸，RW=海报+壁纸（默认 R）")
    ps.add_argument("--region-mode", default="auto", choices=["auto", "cn", "all", "en"],
                    help="地区筛选模式（默认 auto：无中文标签自动扩展 Top-N 官方海报）")
    ps.add_argument("--sortby", default="like", choices=["like", "time", "size"],
                    help="排序方式（默认 like）")
    ps.add_argument("--top", type=int, default=72, help="Top-N 候选上限（默认 72）")
    ps.add_argument("--exclude-ids", action="append",
                    help="需排除的 photo_id 列表或 CSV/JSON/TXT 文件（可多次传入）")
    ps.add_argument("--from-browser-json", help="从已登录浏览器导出的海报/壁纸 JSON 离线构建候选")
    ps.add_argument("--max-pages", type=int, default=15, help="最大扫描页数（0=全部）")
    ps.add_argument("--detail-workers", type=int, default=4)
    ps.add_argument("--img-workers", type=int, default=6)
    ps.add_argument("--delay", type=float, default=0.25)
    ps.add_argument("--retries", type=int, default=3)
    ps.add_argument("--cookie-cache", help="复用共享 PoW Cookie 缓存路径")
    ps.add_argument("--cookie-file", help="可选外部已登录 Cookie 文件")
    ps.add_argument("--thumb", type=int, default=280)
    ps.add_argument("--tile", type=int, default=4)
    ps.add_argument("--quality", type=int, default=78)
    ps.add_argument("--max-per-sheet", type=int, default=24)
    ps.add_argument("--json", action="store_true")
    ps.set_defaults(func=cmd_posters_scan)

    # 12. posters-download
    pd = sub.add_parser("posters-download", help="CDN l/public 多线程直连下载海报/壁纸并维护清单")
    pd.add_argument("--selection", required=True, help="候选清单 JSON 文件路径或内联 JSON")
    pd.add_argument("--out", required=True, help="归档输出目录")
    pd.add_argument("--scan-json", action="append", help="posters-scan 生成的候选 JSON 路径（可多次传入）")
    pd.add_argument("--min-long-edge", type=int, default=1000, help="最小长边像素阈值（默认 1000）")
    pd.add_argument("--require-raw", action="store_true", help="强制全部路由至 needs_raw_fallback 走原图兜底")
    pd.add_argument("--workers", "--img-workers", dest="workers", type=int, default=6,
                    help="CDN 并发下载线程数（默认 6）")
    pd.add_argument("--source", help="写入清单的来源标签（默认 豆瓣(<subject_id>)）")
    pd.add_argument("--clean-temp", action="store_true", help="归档后清理 _海报候选 / _壁纸候选 目录")
    pd.add_argument("--json", action="store_true")
    pd.set_defaults(func=cmd_posters_download)

    # 13. posters-archive
    pa = sub.add_parser("posters-archive", help="校验「查看大图」下载的海报 JPG 并规范归档")
    pa.add_argument("--out", required=True)
    pa.add_argument("--downloads", action="append", required=True, help="下载文件路径（支持逗号分隔或多次传入）")
    pa.add_argument("--scan-json", help="posters-scan 生成的 posters_candidates.json 路径")
    pa.add_argument("--title", help="剧名/片名（用于输出文件名前缀）")
    pa.add_argument("--category", help="归档分类后缀（默认 中文海报，如 官方海报/壁纸）")
    pa.add_argument("--names-json", help="自定义 photo_id -> 文件名 映射 JSON 文件或内联 JSON")
    pa.add_argument("--orient", action="append", help="方向覆盖（格式 pid=horizontal|vertical）")
    pa.add_argument("--strict-dims", action="store_true", help="实测尺寸与豆瓣标注大图尺寸不一致时报错")
    pa.add_argument("--clean-temp", action="store_true", help="归档后清理 _海报候选/_壁纸候选 临时目录")
    pa.add_argument("--json", action="store_true")
    pa.set_defaults(func=cmd_posters_archive)

    return p


def _handle_cli_error(args, exc, exit_code, error_type):
    if getattr(args, "json", False):
        emit_json({
            "ok": False,
            "error_type": error_type,
            "exit_code": exit_code,
            "error": str(exc),
        })
    else:
        log(f"[{error_type}] {exc}")
    sys.exit(exit_code)


def main(argv=None):
    p = build_parser()
    args = p.parse_args(argv)
    try:
        rc = args.func(args)
    except NetworkBlockedError as exc:
        _handle_cli_error(args, exc, EXIT_NETWORK_BLOCKED, "network_blocked")
    except DoubanNotFoundError as exc:
        _handle_cli_error(args, exc, EXIT_NOT_FOUND, "not_found")
    except DoubanGateBlockedError as exc:
        _handle_cli_error(args, exc, EXIT_GATE_BLOCKED, "gate_blocked")
    if isinstance(rc, int) and rc != EXIT_OK:
        sys.exit(rc)


if __name__ == "__main__":
    main()
