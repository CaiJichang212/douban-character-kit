#!/usr/bin/env python3
"""豆瓣「演员-人物照片与中文海报」高性能流水线 v3（douban-character-kit）。

子命令：
  inspect          轻量探测豆瓣条目（默认仅演员 Cast + 剧照总数 + 游客可见性）
  fetch            解豆瓣挑战，按演员/已标注过滤与并发抓取，自动分页联系表
  sheets           生成低体积去重分页联系表，供人工/视觉子代理筛选
  prune            备份 → 删除冗余 → 无损拼图 → 更新清单与 README → 内置 SHA-256 + RMSE 校验
  compose          单角色/全量局部无损重拼（用于手工补图或正片抽帧后）
  extract-frame    从本地正片用 ffmpeg 无损抽帧补入角色目录（未找到视频则静默跳过）
  verify           校验目录数量、图片魔数、SHA-256 与拼图 RMSE 像素零误差
  posters-scan     免登录高速扫描海报页，分层筛选候选并生成带元数据与风险标的联系表
  posters-archive  校验「查看大图」下载的原图 JPEG（魔数/方向/分辨率）并规范归档
"""
import argparse
import os
import sys

_SELF_DIR = os.path.dirname(os.path.abspath(__file__))
if _SELF_DIR not in sys.path:
    sys.path.insert(0, _SELF_DIR)

from posters_pipeline import cmd_posters_archive, cmd_posters_scan  # noqa: E402
from stills_pipeline import (  # noqa: E402
    cmd_compose,
    cmd_extract_frame,
    cmd_fetch,
    cmd_inspect,
    cmd_prune,
    cmd_sheets,
    cmd_verify,
)


def build_parser():
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    ins = sub.add_parser("inspect", help="轻量探测豆瓣条目演职员与剧照总数")
    ins.add_argument("--subject-id", required=True)
    ins.add_argument("--subtype", default="a")
    ins.add_argument("--cast-only", dest="cast_only", action="store_true", default=True,
                     help="仅解析「演员 Cast」区块（默认开启）")
    ins.add_argument("--include-crew", dest="cast_only", action="store_false",
                     help="包含导演/编剧/制片等全部演职员区块")
    ins.add_argument("--delay", type=float, default=0.25)
    ins.add_argument("--retries", type=int, default=3)
    ins.add_argument("--cookie-cache", help="复用共享 PoW Cookie 缓存路径")
    ins.add_argument("--cookie-file", help="可选外部已登录 Cookie 文件（JSON 或 Netscape）")
    ins.add_argument("--json", action="store_true")
    ins.set_defaults(func=cmd_inspect)

    f = sub.add_parser("fetch", help="抓取并分类下载（支持并发详情页、Cast-only、续传与自动分页联系表）")
    f.add_argument("--subject-id", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--subtype", default="a", help="a=全部剧照，o=官方，c=截图，w=幕后")
    f.add_argument("--actors", help="仅下载指定演员（逗号/顿号分隔，如 李帝勋,金惠秀）")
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
    f.add_argument("--json", action="store_true")
    f.set_defaults(func=cmd_fetch)

    s = sub.add_parser("sheets", help="生成低体积去重分页联系表")
    s.add_argument("--dir", required=True)
    s.add_argument("--out")
    s.add_argument("--thumb", type=int, default=260)
    s.add_argument("--tile", type=int, default=4)
    s.add_argument("--quality", type=int, default=75)
    s.add_argument("--max-per-sheet", type=int, default=24, help="单张联系表上限（超过自动分页，0=不分页）")
    s.add_argument("--max-sheets-per-actor", type=int, default=0, help="每位演员最多输出页数（0=全部）")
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

    ps = sub.add_parser("posters-scan", help="免登录扫描豆瓣海报页并生成中文候选联系表")
    ps.add_argument("--subject-id", required=True)
    ps.add_argument("--out", required=True)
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

    pa = sub.add_parser("posters-archive", help="校验「查看大图」下载的海报 JPG 并规范归档")
    pa.add_argument("--out", required=True)
    pa.add_argument("--downloads", action="append", required=True, help="下载文件路径（支持逗号分隔或多次传入）")
    pa.add_argument("--scan-json", help="posters-scan 生成的 posters_candidates.json 路径")
    pa.add_argument("--title", help="剧名/片名（用于输出文件名前缀）")
    pa.add_argument("--orient", action="append", help="方向覆盖（格式 pid=horizontal|vertical）")
    pa.add_argument("--strict-dims", action="store_true", help="实测尺寸与豆瓣标注大图尺寸不一致时报错")
    pa.add_argument("--clean-temp", action="store_true", help="归档后清理 _海报候选 临时目录")
    pa.add_argument("--json", action="store_true")
    pa.set_defaults(func=cmd_posters_archive)

    return p


def main():
    p = build_parser()
    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
