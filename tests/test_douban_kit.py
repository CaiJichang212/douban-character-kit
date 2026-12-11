#!/usr/bin/env python3
"""douban-character-kit v3 离线单元测试套件。"""
import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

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

import douban_client as dc  # noqa: E402
import posters_pipeline as pp  # noqa: E402
import stills_pipeline as sp  # noqa: E402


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
                # 稍微改变颜色使 SHA-256 不同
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

            # 非 JPEG (如 WebP 或 HTML) 必须被拒绝退出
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


if __name__ == "__main__":
    unittest.main()
