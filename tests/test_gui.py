"""GUI tests. They need Tk and a display; under Xvfb they run headless:
    xvfb-run -a python3 -m unittest discover -s tests -p "test_gui.py"
"""
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import tkinter as tk
    HAVE_TK = True
except ImportError:  # pragma: no cover
    HAVE_TK = False

import vidora_core as core  # noqa: E402

if HAVE_TK:
    import vidora  # noqa: E402

FAKE = r"""#!/bin/sh
for last; do :; done
case "$last" in
  *fail*)    echo "ERROR: Video unavailable" >&2; exit 1;;
  *hang*)    echo "PROG|100|1000|NA|50.0|9|Hanging video"; sleep 60;;
  *unknown*) echo "PROG|100|NA|NA|50.0|NA|Unknown size"; sleep 60;;
esac
echo "[info] abc: Downloading 2 format(s): 137+140"
echo "[download] Destination: /tmp/x.f137.mp4"
echo "PROG|500|1000|NA|250.0|2|Short Title"
sleep 0.35
echo "[download] Destination: /tmp/x.f140.m4a"
echo "PROG|1000|1000|NA|250.0|0|Short Title"
sleep 0.35
echo "FINAL|/tmp/x.mkv"
"""


def have_display():
    if not HAVE_TK:
        return False
    try:
        r = tk.Tk()
        r.destroy()
        return True
    except tk.TclError:
        return False


@unittest.skipUnless(have_display(), "needs Tk and a display (run under xvfb-run)")
class GuiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfgdir = os.path.join(self.tmp.name, "cfg")
        self.env = mock.patch.dict(os.environ, {"VIDORA_CONFIG_DIR": self.cfgdir})
        self.env.start()
        self.fake = os.path.join(self.tmp.name, "yt-dlp")
        with open(self.fake, "w") as fh:
            fh.write(FAKE)
        os.chmod(self.fake, 0o755)
        time.sleep(0.02)
        self.root = tk.Tk()
        self.cfg = core.Config(output_dir=self.tmp.name, ytdlp_path=self.fake)
        self.app = None

    def make(self, persist=False, **cfg_overrides):
        for k, v in cfg_overrides.items():
            setattr(self.cfg, k, v)
        self.app = vidora.VidoraApp(self.root, self.cfg, persist=persist)
        return self.app

    def tearDown(self):
        try:
            if self.app and not self.app._closing:
                self.app.on_close(force=True)  # the same path the window's close button takes
            else:
                self.root.destroy()
        except tk.TclError:
            pass
        self.env.stop()
        self.tmp.cleanup()

    def pump(self, seconds=0.3):
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.01)

    def wait_for(self, cond, timeout=8.0):
        end = time.time() + timeout
        while time.time() < end:
            self.root.update()
            if cond():
                return
            time.sleep(0.02)
        self.fail("timed out waiting for the condition")

    def start(self, url):
        self.app.v_url.set(url)
        self.app.start_download()

    # ------------------------------------------------------------------------------------

    def test_window_starts_with_the_spec_defaults(self):
        a = self.make()
        self.pump()
        self.assertEqual([a.notebook.tab(i, "text") for i in range(4)], ["Download", "Downloads", "Settings", "Help"])
        self.assertEqual((a.v_mode.get(), a.v_vq.get(), a.v_vc.get(), a.v_aq.get(), a.v_container.get()),
                         ("Video + audio", "1080p", "H.264", "AAC 192 kbps", "MKV"))
        self.assertEqual(a.root.title(), "Vidora")

    def test_preview_follows_the_pickers(self):
        a = self.make()
        self.pump(0.2)
        text = lambda: a.preview.get("1.0", "end")  # noqa: E731
        self.assertIn("avc1", text())
        a.v_vq.set("720p")
        a.v_vc.set("VP9")
        self.pump(0.2)
        self.assertIn("height<=720", text())
        self.assertIn("vp09", text())
        a.v_mode.set("Audio only")
        self.pump(0.2)
        self.assertIn("--audio-format aac", text())
        self.assertNotIn("--merge-output-format", text())
        a.v_url.set("https://example.com/watch?v=abc")
        self.pump(0.2)
        self.assertIn("https://example.com/watch?v=abc", text())

    def test_audio_only_disables_the_video_pickers(self):
        a = self.make()
        a.v_mode.set("Audio only")
        self.pump(0.1)
        for cb in (a.cb_vq, a.cb_vc, a.cb_container):
            self.assertEqual(str(cb.cget("state")), "disabled")
        a.v_mode.set("Video + audio")
        self.pump(0.1)
        for cb in (a.cb_vq, a.cb_vc, a.cb_container):
            self.assertEqual(str(cb.cget("state")), "readonly")

    def test_container_warning_is_shown(self):
        a = self.make()
        a.v_container.set("WebM")
        self.pump(0.2)
        self.assertIn("WebM only holds", a.warn_label.cget("text"))

    def test_starting_without_a_link_complains(self):
        a = self.make()
        a.start_download()
        self.assertEqual(a.mgr.jobs, [])
        self.assertEqual(a.status_level, "error")

    def test_a_download_shows_progress_then_finishes(self):
        a = self.make()
        self.start("https://example.com/watch?v=ok")
        self.assertEqual(len(a.rows), 1)
        self.assertEqual(a.notebook.select(), str(a.tab_queue), "jumps to the Downloads tab")
        self.assertEqual(a.v_url.get(), "")
        job = a.mgr.jobs[0]
        self.wait_for(lambda: job.state == core.FINISHED)
        self.pump(0.3)
        row = a.rows[job.id]
        self.assertEqual(row.title.cget("text"), "Short Title")
        self.assertEqual(row.state.cget("text"), "Finished")
        self.assertEqual(float(row.bar.cget("value")), 100.0)
        self.assertIn("Done in", row.stats.cget("text"))
        self.assertEqual(str(row.stop.cget("state")), "disabled")
        self.assertEqual(str(row.retry.cget("state")), "normal")
        self.assertEqual(a.status_level, "ok")
        self.assertIn("Finished: Short Title", a.v_status.get())
        self.assertIn("1 done", a.v_summary.get())
        self.assertEqual(a.notebook.tab(a.tab_queue, "text"), "Downloads")

    def test_stream_label_appears_while_running(self):
        a = self.make()
        self.start("https://example.com/watch?v=ok")
        job = a.mgr.jobs[0]
        seen = set()
        self.wait_for(lambda: seen.add(a.rows[job.id].state.cget("text")) or job.state == core.FINISHED)
        self.assertTrue(any(s.startswith("Downloading ") and "/2" in s for s in seen), seen)

    def test_failure_shows_the_error_and_notifies(self):
        a = self.make()
        self.start("https://example.com/fail")
        job = a.mgr.jobs[0]
        self.wait_for(lambda: job.state == core.FAILED)
        self.pump(0.3)
        row = a.rows[job.id]
        self.assertIn("Video unavailable", row.stats.cget("text"))
        self.assertEqual(a.status_level, "error")
        self.assertEqual(float(row.bar.cget("value")), 0.0)

    def test_stop_retry_and_remove_buttons(self):
        a = self.make()
        self.start("https://example.com/hang")
        job = a.mgr.jobs[0]
        self.wait_for(lambda: job.percent() is not None)
        row = a.rows[job.id]
        self.assertEqual(str(row.stop.cget("state")), "normal")
        self.assertEqual(str(row.retry.cget("state")), "disabled")
        row.stop.invoke()
        self.assertEqual(job.state, core.CANCELLED)
        self.pump(0.1)
        self.assertEqual(row.state.cget("text"), "Cancelled")
        self.assertEqual(str(row.stop.cget("state")), "disabled")
        self.wait_for(lambda: not job.worker_alive)
        row.retry.invoke()
        self.assertIn(job.state, (core.QUEUED, core.RUNNING))
        self.wait_for(lambda: job.state == core.RUNNING)
        row.remove.invoke()
        self.assertEqual(a.mgr.jobs, [])
        self.assertEqual(a.rows, {})
        self.pump(0.1)
        self.assertTrue(a.empty_label.winfo_ismapped())

    def test_unknown_size_uses_the_indeterminate_bar(self):
        a = self.make()
        self.start("https://example.com/unknown")
        job = a.mgr.jobs[0]
        self.wait_for(lambda: job.title == "Unknown size")
        self.pump(0.2)
        self.assertEqual(str(a.rows[job.id].bar.cget("mode")), "indeterminate")

    def test_selecting_a_row_shows_its_details_and_log(self):
        a = self.make()
        self.start("https://example.com/watch?v=ok")
        self.start("https://example.com/fail")
        first, second = a.mgr.jobs
        self.wait_for(lambda: first.state == core.FINISHED and second.state == core.FAILED)
        self.pump(0.3)
        a.select_job(first.id)
        info = a.info.get("1.0", "end")
        self.assertIn("Short Title", info)
        self.assertIn("/tmp/x.mkv", info)
        self.assertIn("Destination", a.log.get("1.0", "end"))
        a.select_job(second.id)
        self.assertIn("Video unavailable", a.info.get("1.0", "end"))
        self.assertNotIn("Destination", a.log.get("1.0", "end"))

    def test_concurrency_setting_limits_running_jobs(self):
        a = self.make(max_concurrent=1)
        for i in range(3):
            self.start(f"https://example.com/hang{i}")
        self.pump(0.5)
        self.assertEqual(a.mgr.running_count(), 1)
        self.assertEqual(a.notebook.tab(a.tab_queue, "text"), "Downloads (3)")

    def test_clear_finished_removes_only_finished_rows(self):
        a = self.make()
        self.start("https://example.com/watch?v=ok")
        self.start("https://example.com/fail")
        self.wait_for(lambda: all(not j.is_active() for j in a.mgr.jobs))
        a.clear_button.invoke()
        self.assertEqual([j.state for j in a.mgr.jobs], [core.FAILED])
        self.assertEqual(len(a.rows), 1)

    def test_pasting_several_links_makes_several_rows(self):
        a = self.make(jump_to_queue=False)
        self.start("https://example.com/watch?v=1 https://example.com/watch?v=2")
        self.assertEqual(len(a.mgr.jobs), 2)
        self.assertEqual(a.notebook.select(), str(a.tab_download))

    def test_paste_button_reads_the_clipboard(self):
        a = self.make()
        self.root.clipboard_clear()
        self.root.clipboard_append("https://example.com/watch?v=clip")
        a.paste_link()
        self.assertEqual(a.v_url.get(), "https://example.com/watch?v=clip")
        self.root.clipboard_clear()
        self.root.clipboard_append("just some words")
        a.v_url.set("")
        a.paste_link()
        self.assertEqual(a.v_url.get(), "")
        self.assertEqual(a.status_level, "warn")

    def test_settings_update_the_config_and_the_download_tab(self):
        a = self.make()
        a.default_vars["video_quality"].set("720p")
        a.default_vars["container"].set("MP4")
        self.pump(0.1)
        self.assertEqual((a.cfg.video_quality, a.cfg.container), ("720p", "MP4"))
        self.assertEqual((a.v_vq.get(), a.v_container.get()), ("720p", "MP4"))
        a.v_embed_thumbnail.set(True)
        a.v_extra.set("--limit-rate 1M")
        self.pump(0.2)
        text = a.preview.get("1.0", "end")
        self.assertIn("--embed-thumbnail", text)
        self.assertIn("--limit-rate", text)
        a.v_conc.set(5)
        self.assertEqual(a.cfg.max_concurrent, 5)
        a.v_conc.set(99)
        self.assertEqual(a.cfg.max_concurrent, 8)

    def test_settings_are_saved_after_a_short_delay_and_on_close(self):
        a = self.make(persist=True)
        a.v_jump.set(False)
        path = core.Config.path()
        self.assertFalse(os.path.exists(path), "not written on the change itself")
        self.pump(0.7)
        self.assertTrue(os.path.exists(path))
        self.assertIs(core.Config.load()[0].jump_to_queue, False)
        a.v_notify.set(False)
        a.on_close(force=True)
        self.assertIs(core.Config.load()[0].notify, False)

    def test_theme_switch_restyles_everything(self):
        a = self.make()
        self.start("https://example.com/watch?v=ok")
        self.wait_for(lambda: a.mgr.jobs[0].state == core.FINISHED)
        light_bg = a.root.cget("bg")
        a.v_theme.set("Dark")
        self.pump(0.2)
        self.assertNotEqual(a.root.cget("bg"), light_bg)
        self.assertEqual(a.root.cget("bg"), a.palette["bg"])
        row = a.rows[a.mgr.jobs[0].id]
        self.assertEqual(row.frame.cget("bg"), a.palette["row_sel"], "the new job is selected")
        self.assertEqual(a.preview.cget("bg"), a.palette["input_bg"])
        a.v_theme.set("Light")
        self.pump(0.2)
        self.assertEqual(a.root.cget("bg"), light_bg)

    def test_help_lists_what_was_found(self):
        a = self.make()
        a.notebook.select(a.tab_help)
        self.pump(0.2)
        text = a.help_text.get("1.0", "end")
        self.assertIn(self.fake, text)
        self.assertIn("Getting started", text)
        self.assertIn("Settings file", text)

    def test_deno_warning_and_its_switch(self):
        with mock.patch.object(core, "resolve_deno", return_value=None), mock.patch.object(core.shutil, "which", return_value="/bin/true"):
            a = self.make(ffmpeg_path="/bin/true")
            self.assertIn("Deno not found", a.v_status.get())
            self.assertIn("✗ Deno", a.chips["Deno"].cget("text"))
            a.v_deno.set(False)
            self.assertIsNone(a.tool_warning())

    def test_a_deno_outside_path_is_given_to_yt_dlp(self):
        deno = os.path.join(self.tmp.name, "dbin", "deno")
        os.makedirs(os.path.dirname(deno))
        with open(deno, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(deno, 0o755)
        with mock.patch.object(core, "resolve_deno", return_value=deno), mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            a = self.make()
            self.assertTrue(a._deno_path_env().startswith(os.path.dirname(deno) + ":"))

    def test_missing_ytdlp_blocks_starting_with_a_clear_message(self):
        a = self.make(ytdlp_path="/definitely/not/here")
        self.assertIn("yt-dlp", a.v_status.get())
        self.start("https://example.com/watch?v=ok")
        self.assertEqual(a.mgr.jobs, [])
        self.assertEqual(a.status_level, "error")

    def test_closing_with_active_downloads_asks_first(self):
        a = self.make()
        self.start("https://example.com/hang")
        job = a.mgr.jobs[0]
        self.wait_for(lambda: job.state == core.RUNNING and job.percent() is not None)
        with mock.patch.object(vidora.messagebox, "askyesno", return_value=False) as ask:
            a.on_close()
            self.assertTrue(ask.called)
        self.assertFalse(a._closing)
        self.assertEqual(job.state, core.RUNNING)
        with mock.patch.object(vidora.messagebox, "askyesno", return_value=True):
            a.on_close()
        self.assertEqual(core.live_workers(), 0)

    def test_a_stop_request_closes_the_window_cleanly(self):
        a = self.make()
        self.start("https://example.com/hang")
        self.wait_for(lambda: a.mgr.jobs[0].percent() is not None)
        a.request_stop()
        self.wait_for(lambda: a._closing, timeout=5)
        self.assertEqual(core.live_workers(), 0)

    def test_keyboard_shortcuts(self):
        a = self.make()
        self.root.update()
        a.root.event_generate("<Control-Key-3>")
        self.pump(0.1)
        self.assertEqual(a.notebook.select(), str(a.tab_settings))
        a.root.event_generate("<Control-l>")
        self.pump(0.1)
        self.assertEqual(a.notebook.select(), str(a.tab_download))

    def test_function_keys_and_ctrl_n_switch_tabs(self):
        a = self.make()
        self.root.update()
        for seq, tab in (("<F3>", a.tab_settings), ("<F2>", a.tab_queue), ("<F1>", a.tab_help)):
            a.root.event_generate(seq)
            self.pump(0.05)
            self.assertEqual(a.notebook.select(), str(tab), seq)
        a.root.event_generate("<Control-n>")
        self.pump(0.05)
        self.assertEqual(a.notebook.select(), str(a.tab_download))

    def test_ctrl_enter_starts_one_download_from_the_link_box_and_from_elsewhere(self):
        a = self.make(jump_to_queue=False)
        self.root.update()
        a.root.focus_force()
        self.pump(0.1)
        a.url_entry.focus_force()
        a.v_url.set("https://example.com/watch?v=one")
        self.pump(0.05)
        a.url_entry.event_generate("<Control-Return>")
        self.pump(0.1)
        self.assertEqual(len(a.mgr.jobs), 1)
        # A second start on the same key press would find an empty box and show this error.
        self.assertNotIn("Paste a link first", a.v_status.get())
        self.assertIn("Queued 1 download", a.v_status.get())
        a.root.focus_set()
        a.v_url.set("https://example.com/watch?v=two")
        a.root.event_generate("<Control-Return>")
        self.pump(0.1)
        self.assertEqual(len(a.mgr.jobs), 2)

    def test_the_close_button_quits_when_the_tray_is_off(self):
        a = self.make()
        self.pump(0.1)
        with mock.patch.object(vidora.vidora_tray.Tray, "available", return_value=True), \
                mock.patch.object(vidora.vidora_tray.Tray, "start", return_value=True) as start:
            a._on_window_close()
        start.assert_not_called()
        self.assertTrue(a._closing)

    def test_the_close_button_goes_to_the_tray_when_switched_on(self):
        a = self.make(close_to_tray=True)
        self.pump(0.1)
        with mock.patch.object(vidora.vidora_tray.Tray, "available", return_value=True), \
                mock.patch.object(vidora.vidora_tray.Tray, "start", return_value=True), \
                mock.patch.object(vidora.vidora_tray.Tray, "stop"):
            a._on_window_close()
            self.assertFalse(a._closing)
            self.assertIsNotNone(a._tray)
            self.assertEqual(self.root.state(), "withdrawn")
            a._tray.events.put(vidora.vidora_tray.OPEN)
            self.wait_for(lambda: a._tray is None)
            self.assertEqual(self.root.state(), "normal")

    def test_the_close_button_just_quits_when_the_tray_libraries_are_missing(self):
        a = self.make(close_to_tray=True)
        self.pump(0.1)
        with mock.patch.object(vidora.vidora_tray.Tray, "available", return_value=False):
            a._on_window_close()
        self.assertTrue(a._closing)

    def test_ctrl_m_without_the_libraries_explains_and_keeps_the_window(self):
        a = self.make()
        self.pump(0.1)
        with mock.patch.object(vidora.vidora_tray.Tray, "available", return_value=False), \
                mock.patch.object(vidora.messagebox, "showinfo") as info:
            self.assertFalse(a.minimize_to_tray())
        info.assert_called_once()
        self.assertIn("pystray", info.call_args[0][1])
        self.assertIsNone(a._tray)
        self.assertEqual(self.root.state(), "normal")

    def test_tray_quit_closes_the_app_and_a_failed_tray_brings_the_window_back(self):
        a = self.make()
        self.pump(0.1)
        with mock.patch.object(vidora.vidora_tray.Tray, "available", return_value=True), \
                mock.patch.object(vidora.vidora_tray.Tray, "start", return_value=True), \
                mock.patch.object(vidora.vidora_tray.Tray, "stop"):
            self.assertTrue(a.minimize_to_tray())
            a._tray.error = "no tray host"
            a._tray.events.put(vidora.vidora_tray.FAILED)
            self.wait_for(lambda: a._tray is None)
            self.assertEqual(self.root.state(), "normal")
            self.assertIn("no tray host", a.v_status.get())
            self.assertTrue(a.minimize_to_tray())
            a._tray.events.put(vidora.vidora_tray.QUIT)
            self.wait_for(lambda: a._closing)

    def test_downloads_keep_running_and_finish_while_in_the_tray(self):
        a = self.make()
        self.pump(0.1)
        with mock.patch.object(vidora.vidora_tray.Tray, "available", return_value=True), \
                mock.patch.object(vidora.vidora_tray.Tray, "start", return_value=True), \
                mock.patch.object(vidora.vidora_tray.Tray, "stop"):
            self.start("https://example.com/watch?v=ok")
            self.assertTrue(a.minimize_to_tray())
            self.wait_for(lambda: all(j.state == core.FINISHED for j in a.mgr.jobs))

    def test_many_downloads_stay_responsive(self):
        a = self.make(max_concurrent=1)
        started = time.perf_counter()
        for i in range(120):
            a.mgr.enqueue(f"https://example.com/hang{i}", a.current_options())
        a._rows_dirty = a._summary_dirty = True
        a._sync_rows()
        build = time.perf_counter() - started
        self.assertEqual(len(a.rows), 120)
        self.assertLess(build, 5.0, f"building 120 rows took {build:.2f}s")
        # A tick with nothing to do must be cheap.
        started = time.perf_counter()
        for _ in range(50):
            a.mgr.drain()
            a._update_summary()
        self.assertLess(time.perf_counter() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
