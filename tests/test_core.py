import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import vidora_core as core  # noqa: E402
from vidora_core import (  # noqa: E402
    Config, DownloadManager, Options, Selection, Job,
    QUEUED, RUNNING, FINISHED, FAILED, CANCELLED,
)

DEFAULT_SELECTOR = (
    "bestvideo[height<=1080][vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
    "bestvideo[height<=1080][vcodec^=avc1]+bestaudio/best[height<=1080]"
)


def opts(sel=None, **kw):
    cfg = Config(output_dir="/tmp/out", embed_metadata=False)
    for k, v in kw.items():
        setattr(cfg, k, v)
    return Options.from_config(sel or cfg.selection(), cfg)


class Arguments(unittest.TestCase):
    def test_default_selector_matches_the_spec_exactly(self):
        self.assertEqual(core.format_selector(Selection()), DEFAULT_SELECTOR)

    def test_unrestricted_selector_is_short(self):
        sel = Selection(video_quality="Best", video_codec="Any", audio_quality="Best")
        self.assertEqual(core.format_selector(sel), "bestvideo+bestaudio/best")

    def test_video_args(self):
        a = core.build_args(opts(), "https://youtu.be/x")
        joined = " ".join(a)
        self.assertIn("--merge-output-format mkv", joined)
        self.assertIn("--newline --no-quiet --progress --progress-template", joined)
        self.assertIn("--print after_move:FINAL|%(filepath)s --no-simulate", joined)
        self.assertIn("-P /tmp/out", joined)
        self.assertEqual(a[-2:], ["--", "https://youtu.be/x"])
        self.assertNotIn("--embed-metadata", joined)

    def test_audio_only_default_is_aac_192k(self):
        joined = " ".join(core.build_args(opts(Selection(mode="Audio only")), "u"))
        self.assertIn("-x --audio-format aac --audio-quality 192K", joined)
        self.assertNotIn("--merge-output-format", joined)

    def test_every_audio_choice_has_extraction_args(self):
        for label in core.AUDIO_QUALITIES:
            joined = " ".join(core.build_args(opts(Selection(mode="Audio only", audio_quality=label)), "u"))
            self.assertIn("--audio-format", joined, label)

    def test_every_pick_builds_a_command(self):
        for q in core.VIDEO_QUALITIES:
            for c in core.VIDEO_CODECS:
                for k in core.CONTAINERS:
                    sel = Selection(video_quality=q, video_codec=c, container=k)
                    self.assertTrue(core.build_args(opts(sel), "u"))

    def test_playlist_flag(self):
        self.assertIn("--no-playlist", core.build_args(opts(), "u"))
        self.assertIn("--yes-playlist", core.build_args(opts(playlist="Whole playlist"), "u"))

    def test_extra_args_come_last_before_the_url(self):
        a = core.build_args(opts(extra_args="--limit-rate 2M --add-header 'X-Test: a b'"), "u")
        self.assertEqual(a[-6:], ["--limit-rate", "2M", "--add-header", "X-Test: a b", "--", "u"])

    def test_ffmpeg_location_only_when_not_plain_ffmpeg(self):
        self.assertNotIn("--ffmpeg-location", core.build_args(opts(), "u"))
        self.assertIn("--ffmpeg-location", core.build_args(opts(ffmpeg_path="/opt/ffmpeg/bin"), "u"))

    def test_webm_never_gets_embed_thumbnail(self):
        o = opts(embed_thumbnail=True)
        self.assertIn("--embed-thumbnail", core.build_args(o, "u"))
        o.sel = Selection(container="WebM")
        self.assertNotIn("--embed-thumbnail", core.build_args(o, "u"))
        self.assertTrue(any("thumbnail" in w for w in core.compat_warnings(o)))
        o.sel = Selection(mode="Audio only", container="WebM")
        self.assertIn("--embed-thumbnail", core.build_args(o, "u"))

    def test_container_warnings(self):
        o = opts()
        self.assertEqual(core.compat_warnings(o), [])
        o.sel = Selection(container="WebM")
        self.assertEqual(len(core.compat_warnings(o)), 1)
        o.sel = Selection(container="WebM", video_codec="VP9", audio_quality="Opus 160 kbps")
        self.assertEqual(core.compat_warnings(o), [])
        o.sel = Selection(container="MP4", video_codec="VP9")
        self.assertEqual(len(core.compat_warnings(o)), 1)

    def test_quoting_and_splitting(self):
        self.assertEqual(core.shell_quote("abc-1.2"), "abc-1.2")
        self.assertEqual(core.shell_quote("a b"), "'a b'")
        self.assertEqual(core.shell_quote(""), "''")
        self.assertEqual(core.split_args("a 'b c' \"d e\" \"\""), ["a", "b c", "d e", ""])
        self.assertEqual(core.split_args(r"--x C:\Users\me"), ["--x", r"C:\Users\me"])
        self.assertEqual(core.split_args("   "), [])

    def test_split_urls(self):
        self.assertEqual(core.split_urls("   "), [])
        self.assertEqual(core.split_urls("https://a.b/1 https://c.d/2"), ["https://a.b/1", "https://c.d/2"])
        self.assertEqual(core.split_urls("ytsearch:cats and dogs"), ["ytsearch:cats and dogs"])


class Parsing(unittest.TestCase):
    def test_progress_with_missing_values_and_pipes_in_title(self):
        kind, p = core.parse_line("PROG|1000|NA|2000|500.5|3|Some | Title")
        self.assertEqual(kind, "progress")
        self.assertEqual((p.downloaded, p.total, p.speed, p.eta, p.title), (1000.0, 2000.0, 500.5, 3, "Some | Title"))
        _, p = core.parse_line("PROG|0|NA|NA|NA|NA|NA")
        self.assertEqual((p.downloaded, p.total, p.speed, p.eta, p.title), (0.0, None, None, None, None))

    def test_final_path_and_phases(self):
        self.assertEqual(core.parse_line("FINAL|/tmp/a b.mkv"), ("final", "/tmp/a b.mkv"))
        self.assertEqual(core.parse_line('[Merger] Merging formats into "x.mkv"')[2], "Merging")
        self.assertIsNone(core.parse_line("hello")[2])

    def test_ansi_and_control_characters_are_stripped(self):
        self.assertEqual(core.clean_line("\x1b[0;31mERROR:\x1b[0m boom\x07"), "ERROR: boom")

    def test_log_hints(self):
        self.assertEqual(core.log_hint("[info] dQw4w9WgXcQ: Downloading 2 format(s): 137+140"), ("formats", 2))
        self.assertIsNone(core.log_hint("[info] abc: Downloading subtitles: en"))
        self.assertEqual(core.log_hint("[download] Downloading item 3 of 10"), ("item", 3, 10))
        self.assertEqual(core.log_hint("[download] Downloading video 2 of 5"), ("item", 2, 5))
        self.assertEqual(core.log_hint("[download] Destination: /tmp/x.f137.mp4"), ("stream",))
        self.assertIsNone(core.log_hint("[download] Destination: /tmp/x.en.vtt"))
        self.assertIsNone(core.log_hint("[download] Destination: /tmp/x.WEBP"))

    def test_formatting(self):
        self.assertEqual(core.human_bytes(512), "512 B")
        self.assertEqual(core.human_bytes(1536), "1.5 KiB")
        self.assertEqual(core.human_eta(75), "01:15")
        self.assertEqual(core.human_eta(3725), "1:02:05")
        self.assertEqual(core.truncate("hello world", 6), "hello…")


class ConfigFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"VIDORA_CONFIG_DIR": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_defaults_match_the_spec(self):
        c = Config()
        self.assertEqual((c.container, c.video_quality, c.video_codec, c.audio_quality), ("MKV", "1080p", "H.264", "AAC 192 kbps"))
        self.assertTrue(c.warn_missing_deno)

    def test_missing_file_gives_defaults_without_a_message(self):
        cfg, warning = Config.load()
        self.assertIsNone(warning)
        self.assertEqual(cfg.container, "MKV")

    def test_round_trip(self):
        c = Config(container="MP4", max_concurrent=4, extra_args="--limit-rate 1M", theme="Dark")
        c.save()
        loaded, warning = Config.load()
        self.assertIsNone(warning)
        self.assertEqual((loaded.container, loaded.max_concurrent, loaded.extra_args, loaded.theme), ("MP4", 4, "--limit-rate 1M", "Dark"))

    def test_bad_values_are_replaced_not_trusted(self):
        with open(Config.path(), "w") as fh:
            fh.write('{"container": "AVI", "max_concurrent": 99, "embed_metadata": "yes", "ytdlp_path": "  ", "theme": 5, "mystery": 1}')
        cfg, warning = Config.load()
        self.assertIsNone(warning)
        self.assertEqual(cfg.container, "MKV")
        self.assertEqual(cfg.max_concurrent, core.MAX_CONCURRENT_LIMIT)
        self.assertIs(cfg.embed_metadata, True)
        self.assertEqual(cfg.ytdlp_path, "yt-dlp")
        self.assertEqual(cfg.theme, "Light")

    def test_tray_setting_is_off_by_default_and_survives_an_old_config_file(self):
        self.assertIs(Config().close_to_tray, False)
        with open(Config.path(), "w") as fh:  # a file written before the tray existed
            fh.write('{"video_quality": "720p"}')
        cfg, warning = Config.load()
        self.assertIsNone(warning)
        self.assertIs(cfg.close_to_tray, False)
        with open(Config.path(), "w") as fh:
            fh.write('{"close_to_tray": "yes"}')
        self.assertIs(Config.load()[0].close_to_tray, False)
        Config(close_to_tray=True).save()
        self.assertIs(Config.load()[0].close_to_tray, True)

    def test_partial_file_keeps_defaults_for_the_rest(self):
        with open(Config.path(), "w") as fh:
            fh.write('{"video_quality": "720p"}')
        cfg, _ = Config.load()
        self.assertEqual((cfg.video_quality, cfg.video_codec), ("720p", "H.264"))

    def test_broken_json_is_moved_aside_and_reported(self):
        with open(Config.path(), "w") as fh:
            fh.write("{ nope")
        cfg, warning = Config.load()
        self.assertIn("not valid", warning)
        self.assertTrue(os.path.exists(Config.path() + ".bad"))
        self.assertEqual(cfg.container, "MKV")

    def test_a_list_instead_of_an_object_is_rejected(self):
        with open(Config.path(), "w") as fh:
            fh.write("[1, 2]")
        _, warning = Config.load()
        self.assertIsNotNone(warning)


class FindingPrograms(unittest.TestCase):
    def test_a_folder_is_searched_for_the_program_inside_it(self):
        with tempfile.TemporaryDirectory() as d:
            exe = os.path.join(d, "deno")
            with open(exe, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(exe, 0o755)
            self.assertEqual(core.resolve_binary(d, "deno"), exe)
        self.assertIsNone(core.resolve_binary("/definitely/not/here", "deno"))
        self.assertIsNone(core.resolve_binary("   ", "deno"))

    def test_deno_is_found_in_its_default_install_folder(self):
        with tempfile.TemporaryDirectory() as home:
            bin_dir = os.path.join(home, ".deno", "bin")
            os.makedirs(bin_dir)
            exe = os.path.join(bin_dir, "deno")
            with open(exe, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(exe, 0o755)
            with mock.patch.dict(os.environ, {"HOME": home, "PATH": "/usr/bin:/bin"}, clear=False):
                os.environ.pop("DENO_INSTALL", None)
                if core.shutil.which("deno"):
                    self.skipTest("a real deno is on PATH here")
                self.assertEqual(core.resolve_deno(), exe)

    def test_path_is_only_extended_when_needed(self):
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            self.assertIsNone(core.path_with_dir("/usr/bin"))
            self.assertEqual(core.path_with_dir("/opt/x"), "/opt/x:/usr/bin:/bin")


class JobLabels(unittest.TestCase):
    def job(self):
        return Job(id=1, url="https://example.com/v", opts=opts())

    def test_two_streams_are_labelled(self):
        j = self.job()
        j.state, j.phase = RUNNING, "Downloading"
        j.observe("[info] abc: Downloading 2 format(s): 137+140")
        j.observe("[download] Destination: /tmp/x.f137.mp4")
        self.assertEqual(j.status_label(), "Downloading 1/2")
        j.observe("[download] Destination: /tmp/x.f140.m4a")
        self.assertEqual(j.status_label(), "Downloading 2/2")

    def test_sidecars_are_not_streams(self):
        j = self.job()
        j.state, j.phase = RUNNING, "Downloading"
        j.observe("[info] abc: Downloading 2 format(s): 137+140")
        j.observe("[download] Destination: /tmp/x.en.vtt")
        j.observe("[download] Destination: /tmp/x.f137.mp4")
        self.assertEqual(j.status_label(), "Downloading 1/2")

    def test_playlist_position(self):
        j = self.job()
        j.state, j.phase = RUNNING, "Downloading"
        j.observe("[download] Downloading item 3 of 10")
        self.assertEqual(j.status_label(), "[3/10] Downloading")

    def test_title_falls_back_to_file_name_then_url(self):
        j = self.job()
        self.assertEqual(j.display_title(), "https://example.com/v")
        j.output = "/tmp/out/My Video [abc].mkv"
        self.assertEqual(j.display_title(), "My Video [abc]")
        j.title = "Real Title"
        self.assertEqual(j.display_title(), "Real Title")

    def test_percent(self):
        j = self.job()
        self.assertIsNone(j.percent())
        j.total, j.downloaded = 200.0, 50.0
        self.assertEqual(j.percent(), 25.0)
        j.downloaded = 999.0
        self.assertEqual(j.percent(), 100.0)
        j.state = FINISHED
        self.assertEqual(j.percent(), 100.0)


@unittest.skipUnless(os.name == "posix", "uses /bin/sh scripts")
class Workers(unittest.TestCase):
    @staticmethod
    def gone(pid):
        """True when the process no longer exists. A killed process nobody has collected yet
        (a zombie, common in containers without an init) counts as gone."""
        try:
            with open(f"/proc/{pid}/stat") as fh:
                return fh.read().rsplit(")", 1)[1].split()[0] == "Z"
        except FileNotFoundError:
            return True

    @staticmethod
    def read_pid(path):
        with open(path) as fh:
            return int(fh.read().strip())

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def script(self, name, body):
        path = os.path.join(self.dir.name, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)
        time.sleep(0.02)  # let the write settle before the file is executed
        return path

    def wait(self, mgr, predicate, timeout=8.0):
        end = time.monotonic() + timeout
        notices = []
        while time.monotonic() < end:
            _, n = mgr.drain()
            notices += n
            if predicate():
                return notices
            time.sleep(0.02)
        self.fail(f"timed out; jobs={[(j.state, j.status_label()) for j in mgr.jobs]}")

    def test_a_download_runs_and_reports_everything(self):
        prog = self.script(
            "ok",
            "echo '[download] Downloading item 1 of 2'\n"
            "echo '[info] abc: Downloading 2 format(s): 137+140'\n"
            "echo '[download] Destination: /tmp/x.f137.mp4'\n"
            "echo 'PROG|1000|NA|2000|500.5|3|A | B'\n"
            "echo 'FINAL|/tmp/x.mkv'\n"
            "echo 'WARNING: careful' >&2",
        )
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        mgr.schedule(prog, None, 2)
        self.assertEqual(job.state, RUNNING)
        notices = self.wait(mgr, lambda: job.state == FINISHED)
        self.assertEqual(job.title, "A | B")
        self.assertEqual(job.percent(), 100.0)
        self.assertEqual(job.output, "/tmp/x.mkv")
        self.assertEqual(job.item, (1, 2))
        self.assertEqual(job.parts, 2)
        self.assertIn("WARNING: careful", list(job.log))
        self.assertEqual(notices, [("Finished: A | B", "ok")])
        self.assertIsNotNone(job.elapsed)
        self.assertFalse(job.worker_alive)

    def test_failure_keeps_the_error_line(self):
        prog = self.script("fail", "echo 'ERROR: Video unavailable' >&2\nexit 1")
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        mgr.schedule(prog, None, 1)
        notices = self.wait(mgr, lambda: job.state == FAILED)
        self.assertEqual(job.exit_code, 1)
        self.assertIn("Video unavailable", job.error)
        self.assertEqual(notices[0][1], "error")

    def test_missing_program_is_reported_clearly(self):
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        mgr.schedule("/definitely/not/here/yt-dlp", None, 1)
        self.wait(mgr, lambda: job.state == FAILED)
        self.assertIn("not found", job.error)

    def test_cancel_kills_the_child_and_its_children(self):
        pidfile = os.path.join(self.dir.name, "sleeper.pid")
        prog = self.script("slow", f"sleep 30 &\necho $! > {pidfile}\nwait")
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        mgr.schedule(prog, None, 1)
        end = time.monotonic() + 3
        while not os.path.exists(pidfile) and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.1)
        sleeper = self.read_pid(pidfile)
        started = time.monotonic()
        self.assertTrue(mgr.cancel(job.id))
        self.assertEqual(job.state, CANCELLED)
        self.wait(mgr, lambda: not job.worker_alive)
        self.assertLess(time.monotonic() - started, 3.0)
        time.sleep(0.2)
        self.assertTrue(self.gone(sleeper), "the grandchild must be gone too")

    def test_the_child_gets_the_path_it_was_given(self):
        prog = self.script("path", 'echo "FINAL|$PATH"')
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        mgr.schedule(prog, "/custom/dir:/usr/bin:/bin", 1)
        self.wait(mgr, lambda: job.state == FINISHED)
        self.assertTrue(job.output.startswith("/custom/dir:"))

    def test_concurrency_limit_is_respected(self):
        prog = self.script("two", "sleep 0.6\necho 'FINAL|/tmp/x'")
        mgr = DownloadManager()
        jobs = [mgr.enqueue(f"https://example.com/{i}", opts()) for i in range(3)]
        mgr.schedule(prog, None, 2)
        self.assertEqual([j.state for j in jobs], [RUNNING, RUNNING, QUEUED])
        end = time.monotonic() + 8
        while not all(j.state == FINISHED for j in jobs) and time.monotonic() < end:
            mgr.drain()
            mgr.schedule(prog, None, 2)
            self.assertLessEqual(mgr.running_count(), 2)
            time.sleep(0.02)
        self.assertTrue(all(j.state == FINISHED for j in jobs))

    def test_a_retry_waits_until_the_old_worker_is_gone(self):
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        job.worker_alive = True  # the cancelled run is still being killed
        self.assertEqual(mgr.schedule("/bin/true", None, 2), [])
        self.assertEqual(job.state, QUEUED)
        job.worker_alive = False
        self.assertEqual(len(mgr.schedule("/bin/true", None, 2)), 1)
        mgr.shutdown()

    def test_messages_from_an_older_run_are_ignored(self):
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        job.state, job.run = RUNNING, 2
        mgr.events.put(("progress", (job.id, 1), core.Progress(downloaded=99.0, total=100.0)))
        mgr.events.put(("done", (job.id, 1), ("failed", 1)))
        mgr.drain()
        self.assertEqual((job.downloaded, job.state), (0.0, RUNNING))

    def test_removing_a_running_job_still_waits_for_its_worker_on_shutdown(self):
        pidfile = os.path.join(self.dir.name, "removed.pid")
        prog = self.script("removed", f"echo $$ > {pidfile}\nsleep 30")
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        mgr.schedule(prog, None, 1)
        end = time.monotonic() + 3
        while not os.path.exists(pidfile) and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.1)
        pid = self.read_pid(pidfile)
        mgr.remove(job.id)
        self.assertEqual(mgr.jobs, [])
        mgr.shutdown()
        self.assertEqual(core.live_workers(), 0)
        time.sleep(0.2)
        self.assertTrue(self.gone(pid))

    def test_a_crashing_worker_does_not_leave_the_job_running(self):
        mgr = DownloadManager()
        job = mgr.enqueue("https://example.com/v", opts())
        with mock.patch.object(core, "_run", side_effect=RuntimeError("boom")):
            mgr.schedule("/bin/true", None, 1)
            self.wait(mgr, lambda: job.state == FAILED)
        self.assertIn("internal error", job.error)

    def test_cancel_retry_and_clear_rules(self):
        mgr = DownloadManager()
        a = mgr.enqueue("https://example.com/a", opts())
        self.assertTrue(mgr.cancel(a.id))
        self.assertEqual(a.state, CANCELLED)
        self.assertFalse(mgr.cancel(a.id))
        self.assertTrue(mgr.retry(a.id))
        self.assertEqual(a.state, QUEUED)
        self.assertFalse(mgr.retry(a.id), "an active job cannot be retried")
        a.state = FINISHED
        self.assertEqual(mgr.clear_finished(), 1)
        self.assertEqual(mgr.jobs, [])


if __name__ == "__main__":
    unittest.main()
