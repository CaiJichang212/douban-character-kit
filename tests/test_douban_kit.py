#!/usr/bin/env python3
"""douban-character-kit v4 离线单元测试套件（零网络、零 PIL、< 3s）。"""
import argparse
import csv
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import MagicMock, patch

SCRIPTS_DIR = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        "..",
        "skills",
        "actor-character-photos",
        "scripts",
    )
)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import actor_photos as ap  # noqa: E402
import douban_client as dc  # noqa: E402
import posters_pipeline as pp  # noqa: E402
import stills_pipeline as sp  # noqa: E402
import video_frames as vf  # noqa: E402


def _make_jpeg(path, width=1200, height=675):
    if shutil.which("magick"):
        subprocess.run(
            ["magick", "-size", f"{width}x{height}", "xc:#224466", path],
            check=True,
            capture_output=True,
        )
    else:
        raise unittest.SkipTest("需要 ImageMagick magick 命令")


def _make_webp(path, width=200, height=200):
    if shutil.which("magick"):
        subprocess.run(
            ["magick", "-size", f"{width}x{height}", "xc:#664422", f"webp:{path}"],
            check=True,
            capture_output=True,
        )
    else:
        raise unittest.SkipTest("需要 ImageMagick magick 命令")


def _write_minimal_jpeg(path, width=1600, height=900):
    """纯 Python 写入最小合法 JPEG（SOI + SOF0 + EOI），无需 ImageMagick/PIL。"""
    sof0_payload = struct.pack(">BHHB", 8, height, width, 1) + b"\x01\x11\x00"
    sof0_seg = b"\xff\xc0" + struct.pack(">H", len(sof0_payload) + 2) + sof0_payload
    data = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + sof0_seg + b"\xff\xd9"
    with open(path, "wb") as f:
        f.write(data)


def _write_minimal_png(path, width=1280, height=720):
    """纯 Python 写入最小合法 PNG 头（Signature + IHDR）。"""
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    with open(path, "wb") as f:
        f.write(data)


def _write_minimal_webp_vp8x(path, width=800, height=600):
    """纯 Python 写入最小合法 WebP VP8X 头。"""
    w_bytes = (width - 1).to_bytes(3, "little")
    h_bytes = (height - 1).to_bytes(3, "little")
    vp8x = b"VP8X" + struct.pack("<I", 10) + b"\x00\x00\x00\x00" + w_bytes + h_bytes
    riff = b"RIFF" + struct.pack("<I", 4 + len(vp8x)) + b"WEBP" + vp8x
    with open(path, "wb") as f:
        f.write(riff)


# ============================================================================
# 1. 原有 8 个核心回归测试（保持 100% 通过）
# ============================================================================

class TestNameAndRoleParsing(unittest.TestCase):
    def test_cn_name_edge_cases(self):
        self.assertEqual(dc.cn_name("古古·姆巴塔-劳 Gugu Mbatha-Raw"), "古古·姆巴塔-劳")
        self.assertEqual(dc.cn_name("理查德·E·格兰特 Richard E. Grant"), "理查德·E·格兰特")
        self.assertEqual(dc.cn_name("大卫·A·麦克唐纳 David A MacDonald"), "大卫·A·麦克唐纳")
        self.assertEqual(dc.cn_name("T·瑞安·莫尼 T. Ryan Mooney"), "T·瑞安·莫尼")
        self.assertEqual(dc.cn_name("郭京飞 Jingfei Guo"), "郭京飞")
        self.assertEqual(dc.cn_name("Shelley Roden"), "Shelley Roden")
        self.assertEqual(dc.cn_name("理查德· "), "理查德")

    def test_safe_name(self):
        self.assertEqual(dc.safe_name("Sylvie / The Variant"), "Sylvie-The Variant")
        self.assertEqual(dc.safe_name("A:B*C?"), "A_B_C_")

    def test_parse_role_text(self):
        self.assertEqual(dc.parse_role_text("演员 Actor (饰 Loki)"), "Loki")
        self.assertEqual(dc.parse_role_text("配音 Voice (配 Miss Minute)"), "Miss Minute")
        self.assertEqual(
            dc.parse_role_text("演员 Actor (饰 Robot Scanner   (uncredited))"),
            "Robot Scanner",
        )
        self.assertEqual(dc.parse_role_text("执行制片人 Executive Producer"), None)


class TestFetchCast(unittest.TestCase):
    MOCK_HTML = """
    <div id="celebrities">
      <div class="list-wrapper">
        <h2>演员 Cast</h2>
        <ul>
          <li>
            <div class="info">
              <span class="name"><a href="https://www.douban.com/personage/1004596/">汤姆·希德勒斯顿 Tom Hiddleston</a></span>
              <span class="role">演员 Actor (饰 Loki)</span>
            </div>
          </li>
          <li>
            <div class="info">
              <span class="name"><a href="https://www.douban.com/personage/1315862/">古古·姆巴塔-劳 Gugu Mbatha-Raw</a></span>
              <span class="role">演员 Actress (饰 Ravonna Renslayer)</span>
            </div>
          </li>
          <li>
            <div class="info">
              <span class="name"><a href="https://www.douban.com/personage/1000234/">塔拉·斯特朗 Tara Strong</a></span>
              <span class="role">配音 Voice (配 Miss Minute)</span>
            </div>
          </li>
        </ul>
      </div>
      <div class="list-wrapper">
        <h2>制片人 Producer</h2>
        <ul>
          <li>
            <div class="info">
              <span class="name"><a href="https://www.douban.com/personage/1004596/">汤姆·希德勒斯顿 Tom Hiddleston</a></span>
              <span class="role">执行制片人 Executive Producer</span>
            </div>
          </li>
          <li>
            <div class="info">
              <span class="name"><a href="https://www.douban.com/personage/1041142/">凯文·费奇 Kevin Feige</a></span>
              <span class="role">执行制片人 Executive Producer</span>
            </div>
          </li>
        </ul>
      </div>
    </div>
    """

    def _mock_client(self):
        client = MagicMock()
        resp = MagicMock()
        resp.text = self.MOCK_HTML
        client.get.return_value = resp
        return client

    def test_fetch_cast_only_excludes_crew(self):
        cast, rows, cast_by_id = dc.fetch_cast(self._mock_client(), "30331432", cast_only=True)
        self.assertEqual(cast["汤姆·希德勒斯顿"], "Loki")
        self.assertEqual(cast["古古·姆巴塔-劳"], "Ravonna Renslayer")
        self.assertEqual(cast["塔拉·斯特朗"], "Miss Minute")
        self.assertNotIn("凯文·费奇", cast)
        self.assertEqual(cast_by_id["1004596"], ("汤姆·希德勒斯顿", "Loki"))
        self.assertEqual(len(rows), 3)

    def test_fetch_cast_include_crew_preserves_role_no_overwrite(self):
        cast, rows, cast_by_id = dc.fetch_cast(self._mock_client(), "30331432", cast_only=False)
        self.assertEqual(cast["汤姆·希德勒斯顿"], "Loki")
        self.assertEqual(cast_by_id["1004596"], ("汤姆·希德勒斯顿", "Loki"))
        self.assertIn("凯文·费奇", cast)
        self.assertIsNone(cast["凯文·费奇"])
        self.assertEqual(len(rows), 5)


class TestContactSheetsPagination(unittest.TestCase):
    def test_dedup_before_chunking_and_pagination(self):
        with tempfile.TemporaryDirectory() as tmp:
            actor_big = os.path.join(tmp, "汤姆·希德勒斯顿-Loki")
            actor_small = os.path.join(tmp, "凯莱·弗莱明-Young Sylvie")
            os.makedirs(actor_big)
            os.makedirs(actor_small)

            # 创建 28 张不重复图 + 2 张重复图（共 30 张 -> 去重后 28 张 -> 24 + 4）
            base_imgs = []
            for i in range(28):
                p = os.path.join(actor_big, f"{i + 1:03d}_{1000 + i}.jpg")
                subprocess.run(
                    ["magick", "-size", "120x80", f"xc:rgb({i * 8},40,80)", p],
                    check=True,
                    capture_output=True,
                )
                base_imgs.append(p)
            shutil.copy2(base_imgs[0], os.path.join(actor_big, "029_dup1.jpg"))
            shutil.copy2(base_imgs[1], os.path.join(actor_big, "030_dup2.jpg"))

            for i in range(3):
                p = os.path.join(actor_small, f"{i + 1:03d}_200{i}.jpg")
                subprocess.run(
                    ["magick", "-size", "120x80", f"xc:rgb(20,{i * 40},90)", p],
                    check=True,
                    capture_output=True,
                )

            res = sp.build_contact_sheets(tmp, thumb=120, tile=4, max_per_sheet=24)
            big_sheets = [r for r in res if r["actor_dir"] == "汤姆·希德勒斯顿-Loki"]
            small_sheets = [r for r in res if r["actor_dir"] == "凯莱·弗莱明-Young Sylvie"]

            self.assertEqual(len(big_sheets), 2)
            self.assertTrue(big_sheets[0]["sheet"].endswith("汤姆·希德勒斯顿-Loki_p1.jpg"))
            self.assertTrue(big_sheets[1]["sheet"].endswith("汤姆·希德勒斯顿-Loki_p2.jpg"))
            self.assertEqual(big_sheets[0]["shown"], 24)
            self.assertEqual(big_sheets[0]["skipped_duplicates"], 2)
            self.assertEqual(big_sheets[1]["shown"], 4)
            self.assertEqual(big_sheets[0]["total_unique"], 28)

            self.assertEqual(len(small_sheets), 1)
            self.assertTrue(small_sheets[0]["sheet"].endswith("凯莱·弗莱明-Young Sylvie.jpg"))
            self.assertEqual(small_sheets[0]["shown"], 3)


class TestPostersPipeline(unittest.TestCase):
    def test_orientation_and_tiering_and_risk_flags(self):
        self.assertEqual(pp.classify_orientation(1200, 675), "horizontal")
        self.assertEqual(pp.classify_orientation(1434, 2048), "vertical")
        self.assertEqual(pp.classify_orientation(1500, 1466), "square")

        self.assertEqual(pp.assign_candidate_tier({"label": "正式海报 中国大陆", "page_num": 1, "orientation": "horizontal"}), 1)
        self.assertEqual(pp.assign_candidate_tier({"label": "正式海报", "page_num": 1, "orientation": "vertical"}), 2)
        self.assertEqual(pp.assign_candidate_tier({"label": "正式海报 美国", "page_num": 1, "orientation": "vertical"}), 0)
        self.assertEqual(pp.assign_candidate_tier({"label": "角色海报 美国", "page_num": 2, "orientation": "horizontal"}), 2)

        flags = pp.extract_risk_flags("其他海报 中国大陆 | 汉化海报 BluFans 铁盒 饭制")
        self.assertIn("汉化", flags)
        self.assertIn("BluFans", flags)
        self.assertIn("铁盒", flags)
        self.assertIn("饭制", flags)

    def test_posters_archive_validates_format_and_dims(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "海报")
            cand_dir = os.path.join(out_dir, "_海报候选")
            dl_dir = os.path.join(tmp, "dl")
            os.makedirs(cand_dir)
            os.makedirs(dl_dir)

            h_jpg = os.path.join(dl_dir, "p2729586089.jpg")
            v_jpg = os.path.join(dl_dir, "p2696115160.jpg")
            _make_jpeg(h_jpg, 1200, 675)
            _make_jpeg(v_jpg, 1434, 2048)

            scan_json = os.path.join(cand_dir, "posters_candidates.json")
            with open(scan_json, "w", encoding="utf-8") as f:
                json.dump({
                    "subject_id": "30331432",
                    "subject_title": "洛基第一季",
                    "candidates": [
                        {"photo_id": "2729586089", "full_dims": "1200x675", "orientation": "horizontal", "label": "正式海报 中国大陆"},
                        {"photo_id": "2696115160", "full_dims": "1434x2048", "orientation": "vertical", "label": "正式海报 中国台湾"},
                    ],
                }, f, ensure_ascii=False)

            args = argparse.Namespace(
                out=out_dir,
                downloads=[f"{h_jpg},{v_jpg}"],
                scan_json=scan_json,
                title=None,
                orient=None,
                strict_dims=True,
                clean_temp=True,
                json=False,
            )
            pp.cmd_posters_archive(args)

            h_dest = os.path.join(out_dir, "洛基第一季_横版中文海报_p2729586089.jpg")
            v_dest = os.path.join(out_dir, "洛基第一季_竖版中文海报_p2696115160.jpg")
            self.assertTrue(os.path.isfile(h_dest))
            self.assertTrue(os.path.isfile(v_dest))
            self.assertFalse(os.path.exists(cand_dir))

            manifest = os.path.join(out_dir, "_海报清单.csv")
            with open(manifest, encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["dims_match"], "True")

            bad_webp = os.path.join(dl_dir, "p99999999.jpg")
            _make_webp(bad_webp, 1200, 800)
            bad_args = argparse.Namespace(
                out=out_dir,
                downloads=[bad_webp],
                scan_json=None,
                title="测试",
                orient=None,
                strict_dims=False,
                clean_temp=False,
                json=False,
            )
            with self.assertRaises(SystemExit) as ctx:
                pp.cmd_posters_archive(bad_args)
            self.assertEqual(ctx.exception.code, dc.EXIT_ERROR)


# ============================================================================
# 2. v4 douban_client：search、风控门禁、404 零重试、403 熔断、role-map、纯标准库尺寸
# ============================================================================

class TestSearchAndGateHandling(unittest.TestCase):
    def test_parse_suggest_items_and_search_subjects_year_filter(self):
        raw = [
            {"id": "6550298", "title": "权力的游戏 第三季", "sub_title": "Game of Thrones Season 3", "year": "2013", "type": "tv", "url": "https://movie.douban.com/subject/6550298/"},
            {"id": "6550297", "title": "权力的游戏 第二季", "sub_title": "Game of Thrones Season 2", "year": "2012", "type": "tv"},
            {"id": "10757823", "title": "权力的游戏 第四季", "sub_title": "Game of Thrones Season 4", "year": "2014", "type": "tv"},
        ]
        filtered = dc.parse_suggest_items(raw, year="2013", limit=5)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["subject_id"], "6550298")
        self.assertEqual(filtered[0]["year"], "2013")

        all_two = dc.parse_suggest_items(raw, year=None, limit=2)
        self.assertEqual([x["subject_id"] for x in all_two], ["6550298", "6550297"])
        self.assertEqual(all_two[1]["url"], "https://movie.douban.com/subject/6550297/")

        client = dc.DoubanClient(delay=0)
        resp = MagicMock()
        resp.json.return_value = raw
        with patch.object(client, "get", return_value=resp) as mock_get:
            res = client.search_subjects("权力的游戏 第三季", year="2013", limit=8)
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["subject_id"], "6550298")
        self.assertIn("subject_suggest", mock_get.call_args[0][0])

    def test_is_gate_html_distinguishes_gate_vs_pow(self):
        self.assertTrue(dc.is_gate_html("<html></html>", "https://sec.douban.com/b?r=123"))
        self.assertTrue(dc.is_gate_html("<html></html>", "https://accounts.douban.com/passport/login"))
        self.assertTrue(dc.is_gate_html("<title>登录跳转页</title>", "https://movie.douban.com/"))
        self.assertTrue(dc.is_gate_html("检测到有异常请求", "https://movie.douban.com/"))
        # 可自动求解的 PoW 挑战页绝不能被误判为 gate
        pow_html = '<form action="https://sec.douban.com/c"><input id="cha" name="cha" value="abc"></form>'
        self.assertFalse(dc.is_gate_html(pow_html, "https://sec.douban.com/c"))
        self.assertFalse(dc.is_gate_html("<html>正常剧照页</html>", "https://movie.douban.com/subject/6550298/photos"))

    def test_404_not_found_zero_retries(self):
        client = dc.DoubanClient(delay=0, retries=3)
        mock_sess = MagicMock()
        resp_404 = MagicMock(status_code=404, text="页面不存在", url="https://movie.douban.com/subject/99999999/")
        mock_sess.get.return_value = resp_404
        with patch.object(client, "_get_thread_session", return_value=mock_sess):
            with self.assertRaises(dc.DoubanNotFoundError):
                client.get("https://movie.douban.com/subject/99999999/")
        # 严格 0 重试：只发 1 次请求
        self.assertEqual(mock_sess.get.call_count, 1)

    def test_gate_html_zero_retries_and_403_circuit_breaker(self):
        client = dc.DoubanClient(delay=0, retries=3)
        mock_sess = MagicMock()
        resp_gate = MagicMock(status_code=200, text="<html>登录跳转页</html>", url="https://sec.douban.com/b")
        mock_sess.get.return_value = resp_gate
        with patch.object(client, "_get_thread_session", return_value=mock_sess):
            with self.assertRaises(dc.DoubanGateBlockedError):
                client.get("https://movie.douban.com/subject/6550298/photos")
        self.assertEqual(mock_sess.get.call_count, 1)

        # 连续 5 次 403 触发熔断
        client2 = dc.DoubanClient(delay=0, retries=6)
        mock_sess2 = MagicMock()
        resp_403 = MagicMock(status_code=403, text="Forbidden", url="https://movie.douban.com/subject/6550298/photos")
        mock_sess2.get.return_value = resp_403
        with patch.object(client2, "_get_thread_session", return_value=mock_sess2), \
                patch("douban_client.time.sleep"):
            with self.assertRaises(dc.DoubanGateBlockedError):
                client2.get("https://movie.douban.com/subject/6550298/photos")
        self.assertEqual(mock_sess2.get.call_count, 5)


class TestRoleMapAndImageDims(unittest.TestCase):
    def test_load_role_map_json_csv_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            jpath = os.path.join(tmp, "roles.json")
            with open(jpath, "w", encoding="utf-8") as f:
                json.dump({"彼特·丁拉基 Peter Dinklage": "提利昂·兰尼斯特"}, f, ensure_ascii=False)

            cpath = os.path.join(tmp, "roles.csv")
            with open(cpath, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["演员", "角色"])
                w.writerow(["艾米莉亚·克拉克", "丹妮莉丝·坦格利安"])

            mpath = os.path.join(tmp, "roles.md")
            with open(mpath, "w", encoding="utf-8") as f:
                f.write(
                    "| 演员 | 角色 |\n"
                    "|---|---|\n"
                    "| 基特·哈灵顿 | 琼恩·雪诺 |\n\n"
                    "- 珊莎·史塔克 — Sansa Stark (索菲·特纳)\n"
                    "- 麦茜·威廉姆斯: 艾莉亚·史塔克\n"
                )

            rmap = dc.load_role_map([jpath, cpath, mpath])
            self.assertEqual(rmap["彼特·丁拉基"], "提利昂·兰尼斯特")
            self.assertEqual(rmap["Peter Dinklage"], "提利昂·兰尼斯特")
            self.assertEqual(rmap["艾米莉亚·克拉克"], "丹妮莉丝·坦格利安")
            self.assertEqual(rmap["基特·哈灵顿"], "琼恩·雪诺")
            self.assertEqual(rmap["索菲·特纳"], "珊莎·史塔克")
            self.assertEqual(rmap["麦茜·威廉姆斯"], "艾莉亚·史塔克")

    def test_fetch_cast_with_role_map_fallback(self):
        html = """
        <div id="celebrities">
          <div class="list-wrapper">
            <h2>演员 Cast</h2>
            <ul>
              <li>
                <div class="info">
                  <span class="name"><a href="https://www.douban.com/personage/1010508/">彼特·丁拉基 Peter Dinklage</a></span>
                  <span class="role">演员 Actor</span>
                </div>
              </li>
            </ul>
          </div>
        </div>
        """
        client = MagicMock()
        client.get.return_value = MagicMock(text=html)
        cast, _, cast_by_id = dc.fetch_cast(
            client, "6550298", cast_only=True,
            role_map={"彼特·丁拉基": "提利昂·兰尼斯特"},
        )
        self.assertEqual(cast["彼特·丁拉基"], "提利昂·兰尼斯特")
        self.assertEqual(cast_by_id["1010508"], ("彼特·丁拉基", "提利昂·兰尼斯特"))

    def test_get_image_dimensions_png_jpeg_webp_no_pil(self):
        with tempfile.TemporaryDirectory() as tmp:
            png_p = os.path.join(tmp, "a.png")
            jpg_p = os.path.join(tmp, "b.jpg")
            webp_p = os.path.join(tmp, "c.webp")
            _write_minimal_png(png_p, 1920, 1080)
            _write_minimal_jpeg(jpg_p, 1440, 2160)
            _write_minimal_webp_vp8x(webp_p, 1024, 576)

            self.assertEqual(dc.get_image_dimensions(png_p), (1920, 1080))
            self.assertEqual(dc.get_image_dimensions(jpg_p), (1440, 2160))
            self.assertEqual(dc.get_image_dimensions(webp_p), (1024, 576))
            self.assertNotIn("PIL", sys.modules)


# ============================================================================
# 3. v4 stills_pipeline：按影人直抓、browser JSON、跨季复用、RMSE 回归、reconcile
# ============================================================================

class TestStillsV4Features(unittest.TestCase):
    def test_list_photos_by_personage_derives_large_url(self):
        html = """
        <div>共 2 张</div>
        <ul>
          <li data-id="215600001">
            <a href="https://movie.douban.com/photos/photo/215600001/">
              <img src="https://img1.doubanio.com/view/photo/m/public/p215600001.jpg"/>
            </a>
          </li>
          <li data-id="215600002">
            <a href="https://movie.douban.com/photos/photo/215600002/">
              <img src="https://img2.doubanio.com/view/photo/sqxs/public/p215600002.webp"/>
            </a>
          </li>
        </ul>
        """
        client = MagicMock()
        client.get.return_value = MagicMock(text=html)
        photos, total = sp.list_photos_by_personage(client, "6550298", "1010508", max_pages=2)
        self.assertEqual(total, 2)
        self.assertEqual(len(photos), 2)
        self.assertEqual(
            photos["215600001"]["image_url"],
            "https://img1.doubanio.com/view/photo/l/public/p215600001.jpg",
        )
        self.assertEqual(
            photos["215600002"]["image_url"],
            "https://img2.doubanio.com/view/photo/l/public/p215600002.webp",
        )

    def test_fetch_from_browser_json_offline_ingest(self):
        with tempfile.TemporaryDirectory() as tmp:
            bjson = os.path.join(tmp, "browser_stills.json")
            rmap = os.path.join(tmp, "roles.json")
            out_dir = os.path.join(tmp, "out")
            with open(rmap, "w", encoding="utf-8") as f:
                json.dump({"彼特·丁拉基": "提利昂"}, f, ensure_ascii=False)
            with open(bjson, "w", encoding="utf-8") as f:
                json.dump({
                    "subject_id": "6550298",
                    "stills": [
                        {
                            "photo_id": "215600011",
                            "actor": "彼特·丁拉基",
                            "thumb_url": "https://img1.doubanio.com/view/photo/m/public/p215600011.jpg",
                        }
                    ],
                }, f, ensure_ascii=False)

            def _fake_dl(url, referer, out_path, cookies=None):
                _write_minimal_jpeg(out_path, 1600, 900)
                return True, "", url

            args = argparse.Namespace(
                from_browser_json=bjson,
                subject_id=None,
                out=out_dir,
                role_map=[rmap],
                actors=None,
                per_actor_cap=0,
                img_workers=2,
                no_resume=False,
                force=True,
                with_sheets=False,
                json=True,
            )
            buf = io.StringIO()
            with patch.object(sp, "_download_with_ext_fallback", side_effect=_fake_dl), \
                    redirect_stdout(buf):
                sp.cmd_fetch(args)

            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["mode"], "from_browser_json")
            self.assertEqual(payload["stats"]["downloaded"], 1)
            self.assertIn("彼特·丁拉基-提利昂", payload["actor_dirs"])
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "_抓取清单.csv")))

    def test_reuse_season_priority_prefix_shortfall_and_wallpapers(self):
        with tempfile.TemporaryDirectory() as tmp:
            s2 = os.path.join(tmp, "S2", "剧照")
            s1 = os.path.join(tmp, "S1", "剧照")
            to_dir = os.path.join(tmp, "S3", "剧照")
            posters_s2 = os.path.join(tmp, "S2", "海报")
            posters_s3 = os.path.join(tmp, "S3", "海报")
            os.makedirs(posters_s2)

            # 角色 A 同时在 S2 (4张) 和 S1 (2张)，应优先复用 S2 并规范化 01_..04_
            for idx, name in enumerate(["z_last.jpg", "a_first.jpg", "b_mid.jpg", "c_four.jpg"]):
                p = os.path.join(s2, "彼特·丁拉基-提利昂", name)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                _write_minimal_jpeg(p, 1200 + idx, 800)
            with open(os.path.join(s2, "keep.json"), "w", encoding="utf-8") as f:
                json.dump({"keep": {"彼特·丁拉基-提利昂": ["z_last.jpg", "a_first.jpg", "b_mid.jpg", "c_four.jpg"]}}, f)

            for name in ["old1.jpg", "old2.jpg"]:
                p = os.path.join(s1, "彼特·丁拉基-提利昂", name)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                _write_minimal_jpeg(p, 1000, 700)

            # 角色 B 仅在 S1 (2张) -> 进入 reused_shortfall
            for name in ["s1_a.jpg", "s1_b.jpg"]:
                p = os.path.join(s1, "肖恩·宾-奈德", name)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                _write_minimal_jpeg(p, 1200, 800)

            # 通用壁纸 vs 季专属海报
            _write_minimal_jpeg(os.path.join(posters_s2, "维斯特洛地图壁纸.jpg"), 1920, 1080)
            _write_minimal_jpeg(os.path.join(posters_s2, "权力的游戏第二季正式海报.jpg"), 1400, 2000)

            char_doc = os.path.join(tmp, "characters.md")
            with open(char_doc, "w", encoding="utf-8") as f:
                f.write(
                    "| 演员 | 角色 |\n|---|---|\n"
                    "| 彼特·丁拉基 | 提利昂 |\n"
                    "| 肖恩·宾 | 奈德 |\n"
                    "| 戴安娜·里格 | 奥莲娜·提利尔 |\n"
                )

            args = argparse.Namespace(
                from_season=[s2, s1],
                to_dir=to_dir,
                character_doc=char_doc,
                exclude_actors=None,
                normalize_prefix=True,
                copy_universal_wallpapers=True,
                posters_from=[posters_s2],
                posters_to=posters_s3,
                json=False,
            )
            with patch.object(sp.shutil, "which", return_value=None):
                res = sp.cmd_reuse_season(args)

            self.assertEqual(res["reused_full"], ["彼特·丁拉基-提利昂"])
            self.assertEqual(res["reused_shortfall"], [{"actor": "肖恩·宾-奈德", "count": 2}])
            self.assertEqual(res["missing_targets"], ["戴安娜·里格-奥莲娜·提利尔"])
            self.assertEqual(res["reused_wallpapers"], ["维斯特洛地图壁纸.jpg"])

            # 验证 01_..04_ 前缀按 S2 keep.json 顺序重命名
            dst_files = sorted(os.listdir(os.path.join(to_dir, "彼特·丁拉基-提利昂")))
            self.assertEqual(dst_files, ["01_z_last.jpg", "02_a_first.jpg", "03_b_mid.jpg", "04_c_four.jpg"])
            self.assertTrue(os.path.isfile(os.path.join(posters_s3, "维斯特洛地图壁纸.jpg")))
            self.assertFalse(os.path.exists(os.path.join(posters_s3, "权力的游戏第二季正式海报.jpg")))

    def test_verify_rmse_zero_on_legacy_keep_json_non_prefixed_collage(self):
        if not shutil.which("magick") or not shutil.which("montage"):
            self.skipTest("需要 ImageMagick magick 与 montage")
        with tempfile.TemporaryDirectory() as tmp:
            actor = "彼特·丁拉基-提利昂"
            adir = os.path.join(tmp, actor)
            os.makedirs(adir)
            # 构造非字母序：b_first 在 keep.json 排首位，a_second 排第二
            p_first = os.path.join(adir, "b_first.jpg")
            p_second = os.path.join(adir, "a_second.jpg")
            subprocess.run(["magick", "-size", "160x100", "xc:#cc2222", p_first], check=True, capture_output=True)
            subprocess.run(["magick", "-size", "160x100", "xc:#2222cc", p_second], check=True, capture_output=True)

            sp.compose_actor_collage(tmp, actor, ["b_first.jpg", "a_second.jpg"], tile=2, gap=12)
            with open(os.path.join(tmp, "keep.json"), "w", encoding="utf-8") as f:
                json.dump({"characters": {actor: {"keep": ["b_first.jpg", "a_second.jpg"]}}}, f, ensure_ascii=False)

            res = sp.verify(tmp, gap=12, check_rmse=True)
            self.assertTrue(res["ok"], msg=res.get("errors"))
            self.assertTrue(res["rmse"][actor]["ok"])
            self.assertEqual(res["rmse"][actor]["first"], "b_first.jpg")

    def test_compose_reconcile_manifest(self):
        if not shutil.which("magick") or not shutil.which("montage"):
            self.skipTest("需要 ImageMagick magick 与 montage")
        with tempfile.TemporaryDirectory() as tmp:
            actor = "基特·哈灵顿-琼恩·雪诺"
            adir = os.path.join(tmp, actor)
            os.makedirs(adir)
            img1 = os.path.join(adir, "01_215600100.jpg")
            subprocess.run(["magick", "-size", "160x100", "xc:#335577", img1], check=True, capture_output=True)

            manifest_path = os.path.join(tmp, "_抓取清单.csv")
            with open(manifest_path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=["order", "photo_id", "file", "sha256", "dims", "celebs", "roles"])
                w.writeheader()
                w.writerow({
                    "order": 1, "photo_id": "215600100", "file": "_全部剧照/01_215600100.jpg",
                    "sha256": dc.file_sha256(img1), "dims": "160x100",
                    "celebs": "基特·哈灵顿", "roles": "琼恩·雪诺",
                })

            args = argparse.Namespace(
                dir=tmp, actor=[actor], tile=2, gap=12,
                reconcile_manifest=True, no_overview=True, json=False,
            )
            sp.cmd_compose(args)

            with open(os.path.join(tmp, "keep.json"), encoding="utf-8") as f:
                kdata = json.load(f)
            self.assertEqual(kdata["keep"][actor], ["01_215600100.jpg"])
            with open(manifest_path, encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(rows[0]["保留"], "是")
            self.assertEqual(rows[0]["保留位置"], f"{actor}/01_215600100.jpg")


# ============================================================================
# 4. v4 posters_pipeline：auto 地区自适应、RW 扫描、exclude-ids、CDN 直下与 CSV upsert
# ============================================================================

class TestPostersV4Features(unittest.TestCase):
    def test_posters_scan_auto_region_rw_exclude_and_browser_json(self):
        # 1) region_mode=auto 且无中文标签 -> 自动回退 auto_fallback_top
        en_items = [
            {"photo_id": "1001", "label": "正式海报 美国", "page_num": 1, "rank": 1, "orientation": "vertical", "width": 1400, "height": 2000},
            {"photo_id": "1002", "label": "角色海报 英国", "page_num": 1, "rank": 2, "orientation": "vertical", "width": 1400, "height": 2000},
        ]
        cands, eff = pp.select_poster_candidates(en_items, region_mode="auto", top=1, sortby="like", media_kind="R")
        self.assertEqual(eff, "auto_fallback_top")
        self.assertEqual([c["photo_id"] for c in cands], ["1001"])

        # 2) load_exclude_ids 支持 CSV + 逗号分隔
        with tempfile.TemporaryDirectory() as tmp:
            ex_csv = os.path.join(tmp, "prev.csv")
            with open(ex_csv, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=["filename", "photo_id"])
                w.writeheader()
                w.writerow({"filename": "old.jpg", "photo_id": "p2001"})
            ex_ids = pp.load_exclude_ids([ex_csv, "2002,p2003"])
            self.assertEqual(ex_ids, {"2001", "2002", "2003"})

            # 3) cmd_posters_scan --from-browser-json --media-type RW --region-mode auto
            raw_json = os.path.join(tmp, "browser_media.json")
            out_dir = os.path.join(tmp, "posters_out")
            with open(raw_json, "w", encoding="utf-8") as f:
                json.dump({
                    "subject_id": "6550298",
                    "subject_title": "权力的游戏第三季",
                    "posters": [
                        {"photo_id": "2001", "label": "正式海报 美国", "width": 1400, "height": 2000},
                        {"photo_id": "2004", "label": "正式海报 美国", "width": 1400, "height": 2000},
                    ],
                    "wallpapers": [
                        {"photo_id": "3001", "label": "剧照壁纸", "width": 1920, "height": 1080},
                    ],
                }, f, ensure_ascii=False)

            args = argparse.Namespace(
                subject_id=None,
                out=out_dir,
                media_type="RW",
                region_mode="auto",
                sortby="like",
                top=72,
                exclude_ids=[ex_csv],
                from_browser_json=raw_json,
                detail_workers=1,
                img_workers=1,
                thumb=200,
                tile=4,
                quality=75,
                max_per_sheet=24,
                json=False,
            )
            with patch.object(pp, "_download_thumbs_concurrent"), \
                    patch.object(pp, "_build_poster_sheet_group", return_value=[]):
                summary = pp.cmd_posters_scan(args)

            self.assertEqual(summary["media_type"], "RW")
            self.assertEqual(summary["effective_region_mode"], "auto_fallback_top")
            self.assertEqual(summary["excluded_count"], 1)
            self.assertEqual(summary["candidate_count"], 1)
            self.assertEqual(summary["wallpapers"]["candidate_count"], 1)

    def test_posters_download_magic_min_long_edge_and_csv_upsert(self):
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = os.path.join(tmp, "posters")
            sel_path = os.path.join(tmp, "selection.json")
            with open(sel_path, "w", encoding="utf-8") as f:
                json.dump([
                    {"pid": "11111111", "kind": "海报", "orient": "vertical", "filename": "s3_main.jpg", "reason": "官方主海报"},
                    {"pid": "22222222", "kind": "海报", "orient": "horizontal", "filename": "s3_tiny.jpg", "reason": "尺寸不足测试"},
                    {"pid": "33333333", "kind": "壁纸", "orient": "horizontal", "filename": "s3_badfmt.jpg", "reason": "非JPEG测试"},
                ], f, ensure_ascii=False)

            def _fake_dl(url, referer, dst_path, cookies=None):
                if "p11111111" in url:
                    _write_minimal_jpeg(dst_path, 1400, 2048)
                    return True, ""
                if "p22222222" in url:
                    _write_minimal_jpeg(dst_path, 640, 360)
                    return True, ""
                if "p33333333" in url:
                    _write_minimal_webp_vp8x(dst_path, 1920, 1080)
                    return True, ""
                return False, "404"

            args = argparse.Namespace(
                selection=sel_path,
                out=out_dir,
                scan_json=None,
                min_long_edge=1000,
                require_raw=False,
                workers=2,
                source="豆瓣(6550298)",
                clean_temp=False,
                json=False,
            )
            with patch.object(pp, "download_image_standalone", side_effect=_fake_dl):
                res = pp.cmd_posters_download(args)
                # 第二次运行验证 CSV upsert 不产生重复行
                pp.cmd_posters_download(args)

            self.assertEqual(res["downloaded_count"], 1)
            self.assertEqual(res["fallback_count"], 2)
            fallback_pids = {x["pid"] for x in res["needs_raw_fallback"]}
            self.assertEqual(fallback_pids, {"22222222", "33333333"})
            self.assertTrue(os.path.isfile(os.path.join(out_dir, "s3_main.jpg")))

            csv_path = os.path.join(out_dir, "_海报壁纸清单.csv")
            with open(csv_path, "rb") as f:
                raw_bytes = f.read()
            self.assertTrue(raw_bytes.startswith(b"\xef\xbb\xbf"))
            with open(csv_path, encoding="utf-8-sig") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["photo_id"], "11111111")
            self.assertEqual(rows[0]["width"], "1400")
            self.assertEqual(rows[0]["height"], "2048")


# ============================================================================
# 5. v4 video_frames：字幕解析、集数匹配、FPS 缩放、角色窗口、避字幕扫帧
# ============================================================================

class TestVideoFrames(unittest.TestCase):
    def test_parse_subtitle_srt_and_ass(self):
        with tempfile.TemporaryDirectory() as tmp:
            srt_p = os.path.join(tmp, "S03E01.srt")
            with open(srt_p, "w", encoding="utf-8-sig") as f:
                f.write(
                    "1\n00:01:02,500 --> 00:01:05,000\n<i>Winter is coming.</i>\n\n"
                    "2\n00:01:10,000 --> 00:01:12,250\n凛冬将至\n"
                )
            srt_cues = vf.parse_subtitle_file(srt_p)
            self.assertEqual(len(srt_cues), 2)
            self.assertAlmostEqual(srt_cues[0]["start"], 62.5)
            self.assertEqual(srt_cues[0]["text"], "Winter is coming.")

            ass_p = os.path.join(tmp, "S03E01.ass")
            with open(ass_p, "w", encoding="utf-8") as f:
                f.write(
                    "[Events]\n"
                    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                    "Dialogue: 0,0:02:10.00,0:02:14.50,Character,Olenna,0,0,0,,{\\an8}奥莲娜·提利尔\\N荆棘女王\n"
                )
            ass_cues = vf.parse_subtitle_file(ass_p)
            self.assertEqual(len(ass_cues), 1)
            self.assertEqual(ass_cues[0]["style"], "Character")
            self.assertEqual(ass_cues[0]["name"], "Olenna")
            self.assertEqual(ass_cues[0]["text"], "奥莲娜·提利尔 荆棘女王")
            self.assertAlmostEqual(ass_cues[0]["start"], 130.0)

    def test_extract_episode_key_and_match_episodes(self):
        self.assertEqual(vf.extract_episode_key("Game.of.Thrones.S03E05.1080p.mkv"), "E05")
        self.assertEqual(vf.extract_episode_key("EP09_red_wedding.mp4"), "E09")
        self.assertEqual(vf.extract_episode_key("权力的游戏 第03集.ass"), "E03")
        self.assertEqual(vf.extract_episode_key("got_3x10.srt"), "E10")

        with tempfile.TemporaryDirectory() as tmp:
            vdir = os.path.join(tmp, "videos")
            sdir = os.path.join(tmp, "subs")
            os.makedirs(vdir)
            os.makedirs(sdir)
            open(os.path.join(vdir, "GoT.S03E05.mp4"), "wb").close()
            open(os.path.join(sdir, "GoT.S03E05.srt"), "wb").close()
            open(os.path.join(sdir, "GoT.S03E05.ass"), "wb").close()
            matched = vf.match_episodes(vdir, sdir)
            self.assertIn("E05", matched)
            # 优先 .ass 而非 .srt
            self.assertEqual(matched["E05"]["subtitle"].suffix, ".ass")

    def test_compute_fps_scale_and_find_character_windows(self):
        self.assertAlmostEqual(vf.compute_fps_scale(25.0), 23.976 / 25.0, places=5)
        self.assertEqual(vf.compute_fps_scale(23.976), 1.0)
        self.assertEqual(vf.compute_fps_scale(29.97), 1.0)

        cues = [
            {"start": 100.0, "end": 103.0, "style": "Default", "name": "", "text": "听说奥莲娜夫人要来"},
            {"start": 105.0, "end": 108.0, "style": "Default", "name": "", "text": "奥莲娜夫人很精明"},
            {"start": 500.0, "end": 504.0, "style": "Character", "name": "Olenna", "text": "奥莲娜·提利尔"},
        ]
        wins = vf.find_character_windows(cues, ["Olenna", "奥莲娜"], window_sec=60.0, max_windows=2)
        self.assertEqual(len(wins), 2)
        # [Character] 标记窗口必须排首位
        self.assertEqual(wins[0]["source"], "ass_character")
        self.assertTrue(wins[0]["start"] <= 502.0 <= wins[0]["end"])

    def test_pick_sweep_timestamps_avoid_subs(self):
        cues = [
            {"start": 10.0, "end": 12.5},
            {"start": 14.0, "end": 16.5},
        ]
        pts = vf.pick_sweep_timestamps(
            10.0, 22.0, step=4.0, cues=cues, avoid_subs=True, max_points=10, duration=30.0
        )
        self.assertTrue(len(pts) >= 3)
        for t in pts:
            self.assertGreaterEqual(t, 1.0)
            self.assertLessEqual(t, 29.0)
            # 避开字幕区间（空隙存在时不应落在字幕区间内）
            self.assertFalse(10.0 <= t <= 12.5, msg=f"时间点 {t} 落在字幕区间 [10.0, 12.5]")
            self.assertFalse(14.0 <= t <= 16.5, msg=f"时间点 {t} 落在字幕区间 [14.0, 16.5]")


# ============================================================================
# 6. v4 actor_photos.py CLI 解析器与退出码（3 / 4）
# ============================================================================

class TestCLIParserAndExitCodes(unittest.TestCase):
    def test_build_parser_all_13_subcommands_and_flags(self):
        p = ap.build_parser()

        a_search = p.parse_args(["search", "--query", "权力的游戏", "--year", "2013", "--limit", "5", "--json"])
        self.assertEqual((a_search.cmd, a_search.year, a_search.limit), ("search", "2013", 5))

        a_ins = p.parse_args(["inspect", "--subject-id", "6550298", "--role-map", "a.md", "--role-map", "b.csv"])
        self.assertEqual(a_ins.role_map, ["a.md", "b.csv"])

        a_fetch = p.parse_args([
            "fetch", "--out", "/tmp/o", "--by-personage", "--no-by-personage",
            "--start-page", "2", "--from-browser-json", "b.json", "--role-map", "r.md",
            "--include-non-role", "--sortby", "size",
        ])
        self.assertTrue(a_fetch.by_personage)
        self.assertTrue(a_fetch.no_by_personage)
        self.assertEqual(a_fetch.start_page, 2)
        self.assertEqual(a_fetch.from_browser_json, "b.json")
        self.assertTrue(a_fetch.include_non_role)

        a_sheets = p.parse_args(["sheets", "--dir", "/tmp/d", "--include-non-role"])
        self.assertTrue(a_sheets.include_non_role)

        a_prune = p.parse_args(["prune", "--dir", "/tmp/d", "--keep", "k.json", "--no-prefix-order", "--incremental"])
        self.assertFalse(a_prune.prefix_order)
        self.assertTrue(a_prune.incremental)

        a_comp = p.parse_args(["compose", "--dir", "/tmp/d", "--reconcile-manifest"])
        self.assertTrue(a_comp.reconcile_manifest)

        a_ex = p.parse_args(["extract-frame", "--dir", "/tmp/d", "--actor", "A", "--time", "12", "--sweep", "--sweep-offsets", "-2,0,2"])
        self.assertTrue(a_ex.sweep)
        self.assertEqual(a_ex.sweep_offsets, "-2,0,2")

        a_efb = p.parse_args([
            "extract-frames-batch", "--spec", "s.json", "--video-dir", "/tmp/v", "--sub-dir", "/tmp/s",
            "--fps-scale", "auto", "--sub-offset", "1.5", "--audio-align",
            "--sweep-step", "4", "--max-candidates", "16", "--avoid-subs", "--with-sheets", "--workers", "3",
        ])
        self.assertEqual(a_efb.spec, "s.json")
        self.assertTrue(a_efb.audio_align)
        self.assertTrue(a_efb.avoid_subs)
        self.assertEqual(a_efb.workers, 3)

        # --actors-json 别名也映射到 dest="spec"
        a_efb_alias = p.parse_args(["extract-frames-batch", "--actors-json", "a.json", "--video-dir", "/tmp/v"])
        self.assertEqual(a_efb_alias.spec, "a.json")

        a_reuse = p.parse_args([
            "reuse-season", "--from-season", "/tmp/s2", "--from-season", "/tmp/s1",
            "--to-dir", "/tmp/s3", "--character-doc", "c.md", "--exclude-actors", "X",
            "--no-normalize-prefix", "--posters-from", "/tmp/p2", "--posters-to", "/tmp/p3",
            "--copy-universal-wallpapers",
        ])
        self.assertEqual(a_reuse.from_season, ["/tmp/s2", "/tmp/s1"])
        self.assertFalse(a_reuse.normalize_prefix)
        self.assertTrue(a_reuse.copy_universal_wallpapers)

        a_ver = p.parse_args(["verify", "--dir", "/tmp/d", "--gap", "12"])
        self.assertEqual(a_ver.cmd, "verify")

        a_ps = p.parse_args([
            "posters-scan", "--out", "/tmp/p", "--media-type", "RW", "--region-mode", "auto",
            "--sortby", "like", "--top", "48", "--exclude-ids", "a.csv", "--from-browser-json", "p.json",
        ])
        self.assertEqual((a_ps.media_type, a_ps.region_mode, a_ps.top), ("RW", "auto", 48))

        a_pd = p.parse_args([
            "posters-download", "--selection", "sel.json", "--out", "/tmp/p",
            "--min-long-edge", "1200", "--require-raw", "--source", "豆瓣", "--img-workers", "4",
        ])
        self.assertEqual((a_pd.min_long_edge, a_pd.require_raw, a_pd.workers), (1200, True, 4))

        a_pa = p.parse_args([
            "posters-archive", "--out", "/tmp/p", "--downloads", "a.jpg",
            "--category", "官方海报", "--names-json", "names.json",
        ])
        self.assertEqual((a_pa.category, a_pa.names_json), ("官方海报", "names.json"))

    def test_main_exit_codes_404_and_gate_json(self):
        # 404 -> EXIT_NOT_FOUND (3)
        buf3 = io.StringIO()
        with patch.object(dc.DoubanClient, "search_subjects", side_effect=dc.DoubanNotFoundError("404")), \
                redirect_stdout(buf3), \
                self.assertRaises(SystemExit) as ctx3:
            ap.main(["search", "--query", "nope", "--json"])
        self.assertEqual(ctx3.exception.code, dc.EXIT_NOT_FOUND)
        err3 = json.loads(buf3.getvalue())
        self.assertFalse(err3["ok"])
        self.assertEqual(err3["exit_code"], 3)

        # Gate -> EXIT_GATE_BLOCKED (4)
        buf4 = io.StringIO()
        with patch.object(dc.DoubanClient, "search_subjects", side_effect=dc.DoubanGateBlockedError("sec.douban.com/b")), \
                redirect_stdout(buf4), \
                self.assertRaises(SystemExit) as ctx4:
            ap.main(["search", "--query", "blocked", "--json"])
        self.assertEqual(ctx4.exception.code, dc.EXIT_GATE_BLOCKED)
        err4 = json.loads(buf4.getvalue())
        self.assertFalse(err4["ok"])
        self.assertEqual(err4["exit_code"], 4)


if __name__ == "__main__":
    unittest.main()
