"""时间轴预览的接触印相：格子几何、整套生成、队列取舍与整库跑法。"""
from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from peach import timeline_sheets
from peach.jobs import DiskSpaceDenied
from support.ledger import fresh_ledger
from test_organize import hung_mount


class SheetGeometryTests(unittest.TestCase):
    def test_invalidated_display_geometry_keeps_images_but_requires_rebuilding(self):
        directory = timeline_sheets.sheet_dir(self.root, 5)
        directory.mkdir(parents=True)
        sheet = directory / '000.jpg'
        sheet.write_bytes(b'old frame geometry')
        meta = {'interval': 10, 'frames': 2, 'sheets': 1, 'invalidated_by': 'display-dimensions-1'}
        (directory / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
        self.assertEqual(timeline_sheets.read_meta(self.root, 5), meta)
        self.assertFalse(timeline_sheets.is_current(self.root, 5, 10))
        self.assertEqual(sheet.read_bytes(), b'old frame geometry')

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="timeline-geometry-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))

    def test_sheets_of_one_video_live_under_one_bucket(self):
        """产物按 id 末两位分桶。本机三千部一层平铺就是三千个目录挤在一处。"""
        self.assertEqual(timeline_sheets.sheet_dir(self.root, 1234),
                         self.root / "34" / "1234")
        self.assertEqual(timeline_sheets.sheet_path(self.root, 1234, 7).name, "007.jpg")

    def test_a_video_too_short_to_scan_gets_no_sheet(self):
        """两帧以下没有可扫的东西，一张图也不该出。"""
        self.assertEqual(timeline_sheets.frame_count(15, 10), 1)
        self.assertEqual(timeline_sheets.frame_count(0, 10), 0)
        self.assertEqual(timeline_sheets.frame_count(3600, 10), 360)

    def test_a_missing_sheet_file_sends_the_video_back_through(self):
        """只认 meta 不看图的话，手工清过产物目录之后整批被当成做好的跳过，
        页面上则是一片取不到的图。"""
        directory = timeline_sheets.sheet_dir(self.root, 5)
        directory.mkdir(parents=True)
        (directory / "meta.json").write_text(
            json.dumps({"interval": 10, "frames": 120, "sheets": 2}), encoding="utf-8")
        (directory / "000.jpg").write_bytes(b"x")
        self.assertFalse(timeline_sheets.is_current(self.root, 5, 10))
        (directory / "001.jpg").write_bytes(b"x")
        self.assertTrue(timeline_sheets.is_current(self.root, 5, 10))
        self.assertFalse(timeline_sheets.is_current(self.root, 5, 30))

    def test_a_frame_that_would_not_decode_keeps_its_own_slot(self):
        """抽失败的格子用邻近那一帧补上。少一帧让后面全体前移一格，图还是满的，
        位置整体错开，而错开多少取决于哪几帧解不出来。"""
        for index in (0, 3):
            (self.root / f"s{index:03d}.jpg").write_bytes(bytes([index]))
        self.assertEqual(timeline_sheets._fill_gaps(self.root, 4), 4)
        self.assertEqual((self.root / "s001.jpg").read_bytes(), bytes([0]))
        self.assertEqual((self.root / "s002.jpg").read_bytes(), bytes([3]))

    def test_nothing_decoded_means_no_sheet_at_all(self):
        self.assertEqual(timeline_sheets._fill_gaps(self.root, 3), 0)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="timeline-build-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.stamps: list[float] = []

    def _capture(self, _ffmpeg, _path, timestamp, destination, **_kw):
        self.stamps.append(timestamp)
        destination.write_bytes(b"frame")
        return True

    def _tile(self, _ffmpeg, _pattern, _columns, _rows, destination, **_kw):
        destination.write_bytes(b"sheet")
        return True

    def _build(self, duration, interval, **kwargs):
        with patch.object(timeline_sheets, "capture_with_retry", self._capture), \
             patch.object(timeline_sheets, "tile_frames", self._tile):
            return timeline_sheets.build("ffmpeg", "movie.mp4", duration, self.root,
                                         9, interval, **kwargs)

    def test_the_frame_number_times_the_interval_is_where_it_came_from(self):
        """前端按同一条式子从时间反算格子。采样点只被 `EDGE_MARGIN` 整体推进一点，
        不改这条对应关系的斜率。"""
        meta = self._build(100, 10)
        self.assertEqual(meta["frames"], 10)
        self.assertEqual(meta["interval"], 10)
        self.assertAlmostEqual(self.stamps[0], 1.0)
        self.assertAlmostEqual(self.stamps[3] - self.stamps[2], 10.0)

    def test_a_long_video_is_split_into_full_sheets_plus_a_remainder(self):
        meta = self._build(10 * 1000, 10)
        self.assertEqual(meta["sheets"], 10)
        self.assertEqual(meta["frames"], 990)
        self.assertTrue(timeline_sheets.sheet_path(self.root, 9, 9).is_file())

    def test_stopping_midway_leaves_no_index_behind(self):
        """半路停下不写 meta。留一份「说有 700 帧、实际只有 300 帧」的索引，
        下一趟会把它当成做好的跳过。"""
        calls = {"n": 0}

        def active():
            calls["n"] += 1
            return calls["n"] < 5

        self.assertEqual(self._build(1000, 10, active=active), {})
        self.assertIsNone(timeline_sheets.read_meta(self.root, 9))

    def test_switching_density_does_not_leave_the_old_sheets_behind(self):
        """换档位是整套重做，新的一套通常比旧的少几张。多出来的那几张 `is_current`
        又不看，只覆盖不清理就永远没人删。"""
        self._build(10 * 1000, 10)
        self._build(400, 30)
        self.assertFalse(timeline_sheets.sheet_path(self.root, 9, 1).exists())
        self.assertTrue(timeline_sheets.sheet_path(self.root, 9, 0).is_file())

    def test_a_sheet_that_will_not_tile_produces_nothing(self):
        with patch.object(timeline_sheets, "capture_with_retry", self._capture), \
             patch.object(timeline_sheets, "tile_frames", lambda *a, **k: False):
            self.assertEqual(timeline_sheets.build("ffmpeg", "movie.mp4", 100, self.root,
                                                   9, 10), {})
        self.assertFalse(timeline_sheets.sheet_path(self.root, 9, 0).exists())


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="timeline-queue-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.db = fresh_ledger(self.root)
        rows = [
            (1, "local", r"R:\a.mp4", 3600, "2026-09-01", None),
            (2, "pikpak", r"R:\b.mp4", 3600, "2026-09-02", None),
            (3, "local", r"R:\c.mp4", 3600, None, None),
            (4, "local", r"R:\d.mp4", 5, "2026-09-03", None),
            (5, "local", r"R:\e.mp4", 3600, "2026-09-04", "trash"),
            (6, "local", r"R:\f.mp4", 3600, "2026-09-05", None),
        ]
        connection = sqlite3.connect(self.db)
        with connection:
            connection.executemany(
                "INSERT INTO asset(id,medium,location,path,duration,last_played,disposal) "
                "VALUES(?,'video',?,?,?,?,?)", rows)
        connection.close()

    def test_the_queue_is_local_only_and_starts_with_what_was_played_last(self):
        """这条链随时会被磁盘闸门或用户按停，跑到哪算哪，所以先做的必须是最可能被
        扫到的那些。网盘上的每抽一帧都要回源拉一次，不进队列。"""
        self.assertEqual([row[0] for row in timeline_sheets.pending(self.db, 10)],
                         [6, 1, 3])

    def test_the_queue_can_be_cut_short(self):
        self.assertEqual([row[0] for row in timeline_sheets.pending(self.db, 10, limit=1)],
                         [6])

    def test_the_queue_reads_the_ledger_under_a_path_with_uri_characters(self):
        directory = self.root / "时间轴#%23"
        directory.mkdir()
        database = directory / "ledger.db"
        shutil.copy2(self.db, database)
        self.assertEqual([row[0] for row in timeline_sheets.pending(database, 10)], [6, 1, 3])


class GenerateLibraryTests(unittest.TestCase):
    def test_capacity_denial_during_frames_pauses_without_completing_the_asset(self):
        guard = MagicMock()
        guard.check.side_effect = [None, None, DiskSpaceDenied(
            'errors.storageBudget.cacheWritesStopped', {'reasons': '缓存超限'})]
        def build(*args, active, **kwargs):
            self.assertTrue(active())
            active()
            self.fail('capacity denial must leave the frame loop')
        with patch.object(timeline_sheets, 'build', side_effect=build):
            state = self._run(guard=guard)
        self.assertEqual(state['stopped'], '缓存超限；磁盘空间不足，已停止写入缓存，请清理后重试')
        self.assertEqual((state['done'], state['made'], state['failed']), (0, 0, 0))

    def test_resume_keeps_counters_and_does_not_build_committed_assets(self):
        saved = dict(completed_assets=[1], done=1, made=1, skipped=0, failed=0)
        built = []
        with patch.object(timeline_sheets, 'is_current', side_effect=lambda root, asset_id, interval: asset_id == 1), \
                patch.object(timeline_sheets, 'build', side_effect=lambda ffmpeg, path, duration, root, asset_id, interval, **kwargs:
                             built.append(asset_id) or True):
            state = self._run(resume_state=saved)
        self.assertEqual(built, [2])
        self.assertEqual((state['made'], state['done'], state['total']), (2, 3, 3))

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="timeline-run-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.db = fresh_ledger(self.root)
        self.media = self.root / "media"
        self.media.mkdir()
        connection = sqlite3.connect(self.db)
        with connection:
            for index in (1, 2, 3):
                path = self.media / f"{index}.mp4"
                if index != 3:
                    path.write_bytes(b"movie")
                connection.execute(
                    "INSERT INTO asset(id,medium,location,path,duration,last_played) "
                    "VALUES(?,'video','local',?,3600,?)",
                    (index, str(path), f"2026-09-0{4 - index}"))
        connection.close()
        self.sheets = self.root / "sheets"

    def _run(self, **kwargs):
        with patch.object(timeline_sheets, "resolve_case_insensitive", lambda path: path):
            return timeline_sheets.generate_library(
                self.db, self.sheets, 10, ffmpeg="ffmpeg", **kwargs)

    def test_a_video_that_will_not_open_does_not_take_the_queue_down_with_it(self):
        """源坏了、时长记错、编码器不认，都是它自己的事；队列后面还有几千部。"""
        with patch.object(timeline_sheets, "build", lambda *a, **k: {"frames": 1}):
            state = self._run()
        self.assertEqual((state["total"], state["made"], state["failed"]), (3, 2, 1))
        self.assertEqual(state["stopped"], "")

    def test_a_hung_video_fails_alone_after_the_deadline(self):
        started = time.monotonic()
        with patch.object(timeline_sheets, "build", lambda *a, **k: {"frames": 1}), \
                hung_mount([self.media / '2.mp4'], 'os.stat', 'os.path.isfile'):
            state = self._run()
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual((state["total"], state["made"], state["failed"]), (3, 1, 2))

    def test_a_hung_directory_listing_only_hides_its_image_previews(self):
        started = time.monotonic()
        with patch.object(timeline_sheets, "build", lambda *a, **k: {"frames": 1}), \
                hung_mount([self.media], 'os.scandir'):
            state = self._run()
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual((state["total"], state["made"], state["failed"]), (3, 2, 1))

    def test_a_video_already_done_is_counted_as_skipped(self):
        with patch.object(timeline_sheets, "is_current", lambda *a: True):
            state = self._run()
        self.assertEqual((state["skipped"], state["made"]), (3, 0))

    def test_existing_image_previews_are_skipped_without_extracting_video_frames(self):
        from PIL import Image
        Image.new('RGB', (320, 180), 'red').save(self.media / 'frame.jpg')
        (self.media / '1.vtt').write_text(
            'WEBVTT\n\n00:00.000 --> 01:00:00.000\nframe.jpg\n', encoding='utf-8')
        with patch.object(timeline_sheets, 'build', return_value={'frames': 1}) as build:
            state = self._run()
        self.assertEqual((state['skipped'], state['made'], state['failed']), (1, 1, 1))
        self.assertEqual([call.args[4] for call in build.call_args_list], [2])

    def test_a_full_disk_stops_the_run_and_says_so(self):
        """磁盘触线说明整台机器写不下了，立刻停手并把原因带出去，不能跑成「完成」。"""
        guard = MagicMock()
        guard.check.side_effect = DiskSpaceDenied(
            "errors.jobs.freeSpaceLow", {"path": "C:\\", "free": 3, "minimum": 5})
        state = self._run(guard=guard)
        self.assertEqual(state["stopped"], "C:\\ 仅剩 3 GiB（阈值 5 GiB）")
        self.assertEqual(state["done"], 0)

    def test_pressing_stop_is_recorded_as_the_user_stopping_it(self):
        state = self._run(active=lambda: False)
        self.assertEqual(state["stopped"], timeline_sheets.STOPPED_BY_USER)


class PyAvTimelineAndHoverPreviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="timeline-pyav-"))
        self.addCleanup(lambda: shutil.rmtree(self.root, ignore_errors=True))
        self.video = self.root / "sample.mp4"
        self._make_mp4(self.video, seconds=18)

    @staticmethod
    def _make_mp4(target: Path, seconds: int = 18) -> None:
        import av
        import numpy as np

        with av.open(str(target), mode="w") as container:
            stream = container.add_stream("libx264", rate=2)
            stream.codec_context.width = 640
            stream.codec_context.height = 360
            stream.codec_context.pix_fmt = "yuv420p"
            stream.codec_context.options = {"g": "2", "preset": "ultrafast"}
            for idx in range(seconds * 2):
                arr = np.zeros((360, 640, 3), dtype=np.uint8)
                arr[:, :, 0] = (idx * 7) % 255
                arr[:, :, 1] = 120
                arr[:, :, 2] = 200
                frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)

    def test_pyav_builds_webp_sheet_with_zero_ffmpeg_spawns_and_striped_locks(self):
        from PIL import Image
        from peach import frame_capture

        sheets_root = self.root / "sheets"
        with patch.object(frame_capture, "run_task_process", side_effect=AssertionError("PyAV 快路径不应启动 ffmpeg")):
            meta = timeline_sheets.build("ffmpeg", str(self.video), 18.0, sheets_root, 42, 3)
        self.assertEqual(meta["frames"], 6)
        self.assertEqual(meta["sheets"], 1)
        webp = timeline_sheets.sheet_webp_path(sheets_root, 42, 0)
        self.assertTrue(webp.is_file())
        self.assertEqual(timeline_sheets.existing_sheet_path(sheets_root, 42, 0), webp)
        self.assertTrue(timeline_sheets.is_current(sheets_root, 42, 3))
        with Image.open(webp) as img:
            self.assertEqual(img.format, "WEBP")
            self.assertEqual(img.width, 320 * timeline_sheets.COLUMNS)
        # 不同资产应映射不同条带锁，不再全局串行阻塞。
        self.assertIsNot(timeline_sheets._asset_lock(1), timeline_sheets._asset_lock(2))

    def test_build_hover_preview_produces_480px_muted_mp4(self):
        import av
        from peach import frame_capture

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg unavailable in PATH")
        dest = self.root / "hover" / "42.mp4"
        ok = frame_capture.build_hover_preview(ffmpeg, str(self.video), 18.0, dest)
        self.assertTrue(ok)
        self.assertTrue(dest.is_file())
        with av.open(str(dest)) as container:
            self.assertEqual(len(container.streams.video), 1)
            self.assertEqual(len(container.streams.audio), 0)
            self.assertLessEqual(container.streams.video[0].codec_context.width, frame_capture.HOVER_PREVIEW_WIDTH)

    def test_hover_preview_route_returns_202_nonblocking_then_200_and_304(self):
        from peach.api import create_app
        from peach.config import PeachSettings
        from support.web import route_client

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg unavailable in PATH")
        db = fresh_ledger(self.root)
        conn = sqlite3.connect(db)
        conn.execute(
            "INSERT INTO asset(id,location,path,name,medium,duration,first_seen,last_seen) "
            "VALUES(1,'local',?,'sample.mp4','video',18.0,'2026-09-01','2026-09-01')",
            (str(self.video),),
        )
        conn.commit()
        conn.close()
        app = create_app(PeachSettings(
            db_path=db, configured=True, token="",
            allowed_media_roots=(self.root,),
            candidate_root=self.root / "generated",
        ))
        with route_client(app) as client:
            first = client.get("/hover-preview?id=1")
            self.assertEqual(first.status_code, 202)
            self.assertEqual(first.headers.get("x-peach-hover-preview"), "building")
            # 等待后台 CPU 池完成 480px 静音片段生成。
            deadline = time.monotonic() + 15.0
            ready = None
            while time.monotonic() < deadline:
                resp = client.get("/hover-preview?id=1")
                if resp.status_code == 200:
                    ready = resp
                    break
                time.sleep(0.05)
            self.assertIsNotNone(ready, "后台悬停预览未在超时内就绪")
            self.assertEqual(ready.headers["content-type"], "video/mp4")
            self.assertGreater(len(ready.content), 1024)
            not_mod = client.get("/hover-preview?id=1", headers={"If-None-Match": ready.headers["etag"]})
            self.assertEqual(not_mod.status_code, 304)


if __name__ == "__main__":
    unittest.main()
