# Rasd - اختبارات أيقونة التراي ومشغل الفيديو ومتصفح الملفات المضغوطة
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _testhome import HOME as TEST_HOME  # noqa: E402

import archive_browser as ab  # noqa: E402
import tray_icon as ti  # noqa: E402
import video_player as vp  # noqa: E402


class VideoArchiveTrayTests(unittest.TestCase):
    def test_tray_icon_resolves_app_logo(self):
        ico = ti.resolve_app_icon_path()
        self.assertIsNotNone(ico)
        self.assertTrue(Path(ico).is_file())
        self.assertEqual(Path(ico).name.lower(), 'rasd_logo.ico')

    def test_video_extensions_and_time_format(self):
        for ext in ('.mp4', '.mkv', '.avi', '.mov', '.webm', '.wmv'):
            self.assertTrue(vp.is_video_file(f'clip{ext}'))
        self.assertFalse(vp.is_video_file('drawing.dwg'))
        self.assertEqual(vp._fmt_ms(0), '00:00')
        self.assertEqual(vp._fmt_ms(65000), '01:05')
        self.assertEqual(vp._fmt_ms(3661000), '1:01:01')

    def test_zip_archive_list_and_extract(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            zp = td / 'package.zip'
            with zipfile.ZipFile(zp, 'w') as zf:
                zf.writestr('docs/readme.txt', 'hello rasd')
                zf.writestr('drawings/plan.dxf', '0\nEOF\n')

            entries = ab.list_archive_entries(zp)
            names = {e.inner_path: e.is_dir for e in entries}
            self.assertTrue(names.get('docs'))
            self.assertFalse(names.get('docs/readme.txt'))
            self.assertFalse(names.get('drawings/plan.dxf'))

            out_dir = td / 'out_one'
            extracted = ab.extract_archive_entry(zp, 'docs/readme.txt', out_dir)
            self.assertTrue(extracted.is_file())
            self.assertEqual(extracted.read_text(encoding='utf-8'), 'hello rasd')

            out_all = td / 'out_all'
            ab.extract_all_archive(zp, out_all)
            self.assertTrue((out_all / 'drawings' / 'plan.dxf').is_file())

    def test_tar_gz_archive_list_and_extract(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            src = td / 'sample.txt'
            src.write_text('tar content', encoding='utf-8')
            tp = td / 'bundle.tgz'
            with tarfile.open(tp, 'w:gz') as tf:
                tf.add(src, arcname='sub/sample.txt')

            entries = ab.list_archive_entries(tp)
            self.assertTrue(any(e.inner_path == 'sub/sample.txt' and not e.is_dir for e in entries))
            extracted = ab.extract_archive_entry(tp, 'sub/sample.txt', td / 'out_tar')
            self.assertEqual(extracted.read_text(encoding='utf-8'), 'tar content')


class VideoPlayerLifecycleTests(unittest.TestCase):
    def test_create_vlc_media_options(self):
        calls = []

        class _FakeDll:
            def libvlc_media_new_path(self, inst, path_bytes):
                calls.append(('new_path', inst, path_bytes))
                return 12345

            def libvlc_media_add_option(self, media, opt_bytes):
                calls.append(('add_option', media, opt_bytes))

        class _FakeVlc:
            dll = _FakeDll()
            instance = 999

        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / 'sample.mp4'
            mp4.write_bytes(b'\x00')
            m1 = vp._create_vlc_media(_FakeVlc(), mp4, start_time_ms=0)
            self.assertEqual(m1, 12345)
            opts1 = [c[2] for c in calls if c[0] == 'add_option']
            self.assertIn(b':demux=avformat', opts1)
            self.assertNotIn(b':avcodec-hw=none', opts1)
            self.assertFalse(any(o.startswith(b':start-time=') for o in opts1))

            calls.clear()
            m2 = vp._create_vlc_media(_FakeVlc(), mp4, start_time_ms=4250)
            self.assertEqual(m2, 12345)
            opts2 = [c[2] for c in calls if c[0] == 'add_option']
            self.assertIn(b':demux=avformat', opts2)
            self.assertIn(b':start-time=4.250', opts2)

            calls.clear()
            mkv = Path(td) / 'clip.mkv'
            mkv.write_bytes(b'\x00')
            vp._create_vlc_media(_FakeVlc(), mkv, start_time_ms=0)
            opts3 = [c[2] for c in calls if c[0] == 'add_option']
            self.assertNotIn(b':demux=avformat', opts3)

    def test_embedded_and_fullscreen_rebind_waits_for_sized_hwnd_and_clean_stop(self):
        import tkinter as tk
        from unittest.mock import patch

        events = []
        created_players = []

        class _FakeDll:
            def libvlc_media_new_path(self, inst, path_bytes):
                return 100

            def libvlc_media_add_option(self, media, opt_bytes):
                events.append(('opt', opt_bytes))

            def libvlc_media_release(self, media):
                pass

            def libvlc_media_player_new(self, inst):
                mp = len(created_players) + 1
                created_players.append(mp)
                events.append(('new_mp', mp))
                return mp

            def libvlc_media_player_set_media(self, mp, media):
                pass

            def libvlc_media_player_set_hwnd(self, mp, hwnd):
                events.append(('set_hwnd', mp, hwnd.value))

            def libvlc_video_set_mouse_input(self, mp, val):
                events.append(('mouse_input', mp, val))

            def libvlc_video_set_key_input(self, mp, val):
                events.append(('key_input', mp, val))

            def libvlc_audio_set_mute(self, mp, val):
                pass

            def libvlc_media_player_set_rate(self, mp, val):
                pass

            def libvlc_media_player_play(self, mp):
                events.append(('play', mp))
                return 0

            def libvlc_media_player_stop(self, mp):
                events.append(('stop', mp))

            def libvlc_media_player_release(self, mp):
                events.append(('release', mp))

            def libvlc_media_player_is_playing(self, mp):
                return 1

            def libvlc_media_player_get_state(self, mp):
                return 3

            def libvlc_media_player_get_time(self, mp):
                return 2500

            def libvlc_media_player_get_length(self, mp):
                return 10000

            def libvlc_media_player_set_pause(self, mp, val):
                events.append(('pause', mp, val))

        class _FakeVlc:
            dll = _FakeDll()
            instance = 1

        class _Harness(vp.VideoPlayerMixin, tk.Tk):
            def __init__(self):
                super().__init__()
                self.geometry('640x400')
                self.grid_rowconfigure(1, weight=1)
                self.grid_columnconfigure(0, weight=1)
                self.preview_image = tk.Label(self, text='')
                self.preview_image.grid(row=1, column=0, sticky='nsew')
                self.preview_meta = tk.Label(self, text='')
                self.video_preview_active = False

            def hide_excel_preview(self):
                pass

            def hide_word_preview(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / 'CAD 1.mp4'
            mp4.write_bytes(b'\x00')
            app = _Harness()
            try:
                with patch.object(vp, '_get_vlc', return_value=_FakeVlc()):
                    app.show_video_preview(mp4, 'meta')
                    for _ in range(30):
                        app.update()
                        if any(e[0] == 'play' and e[1] == 1 for e in events):
                            break
                        import time
                        time.sleep(0.01)

                    self.assertTrue(any(e == ('play', 1) for e in events))
                    self.assertTrue(any(e == ('mouse_input', 1, 0) for e in events))
                    self.assertTrue(any(e == ('key_input', 1, 0) for e in events))

                    # Open fullscreen and verify mp 1 is stopped BEFORE mp 2 starts, and :start-time=2.500 is used
                    app.open_video_fullscreen()
                    for _ in range(40):
                        app.update()
                        if any(e[0] == 'play' and e[1] == 2 for e in events):
                            break
                        import time
                        time.sleep(0.01)

                    self.assertTrue(any(e == ('play', 2) for e in events), f'events={events}')
                    stop1_idx = events.index(('stop', 1))
                    play2_idx = events.index(('play', 2))
                    self.assertLess(stop1_idx, play2_idx)
                    self.assertIn(('opt', b':start-time=2.500'), events)

                    # Exit fullscreen via Escape binding and verify clean rebind to mp 3
                    fs = app._video_fullscreen_win
                    self.assertIsNotNone(fs)
                    fs.event_generate('<Escape>')
                    for _ in range(40):
                        app.update()
                        if any(e[0] == 'play' and e[1] == 3 for e in events):
                            break
                        import time
                        time.sleep(0.01)
                    self.assertIsNone(app._video_fullscreen_win)
                    self.assertTrue(any(e == ('play', 3) for e in events))

                    # Hide preview cleanly stops mp 3
                    app.hide_video_preview()
                    for _ in range(30):
                        app.update()
                        if ('stop', 3) in events:
                            break
                        import time
                        time.sleep(0.01)
                    self.assertIn(('stop', 3), events)
            finally:
                try:
                    app.destroy()
                except Exception:
                    pass

    def test_transition_toggle_does_not_open_external_and_hide_show_waits_for_stop(self):
        import time
        import tkinter as tk
        from unittest.mock import patch

        events = []
        created_players = []
        stop_gate = {'block': False}

        class _FakeDll:
            def libvlc_media_new_path(self, inst, path_bytes):
                return 100

            def libvlc_media_add_option(self, media, opt_bytes):
                events.append(('opt', opt_bytes))

            def libvlc_media_release(self, media):
                pass

            def libvlc_media_player_new(self, inst):
                mp = len(created_players) + 1
                created_players.append(mp)
                events.append(('new_mp', mp))
                return mp

            def libvlc_media_player_set_media(self, mp, media):
                pass

            def libvlc_media_player_set_hwnd(self, mp, hwnd):
                events.append(('set_hwnd', mp, hwnd.value))

            def libvlc_video_set_mouse_input(self, mp, val):
                pass

            def libvlc_video_set_key_input(self, mp, val):
                pass

            def libvlc_audio_set_mute(self, mp, val):
                events.append(('mute', mp, val))

            def libvlc_media_player_set_rate(self, mp, val):
                pass

            def libvlc_media_player_play(self, mp):
                events.append(('play', mp))
                return 0

            def libvlc_media_player_stop(self, mp):
                if stop_gate['block']:
                    time.sleep(0.08)
                events.append(('stop', mp))

            def libvlc_media_player_release(self, mp):
                events.append(('release', mp))

            def libvlc_media_player_is_playing(self, mp):
                return 0

            def libvlc_media_player_get_state(self, mp):
                return 6  # libvlc_Ended

            def libvlc_media_player_get_time(self, mp):
                return 2000

            def libvlc_media_player_get_length(self, mp):
                return 10000

            def libvlc_media_player_set_pause(self, mp, val):
                events.append(('pause', mp, val))

        class _FakeVlc:
            dll = _FakeDll()
            instance = 1

        class _Harness(vp.VideoPlayerMixin, tk.Tk):
            def __init__(self):
                super().__init__()
                self.geometry('640x400')
                self.grid_rowconfigure(1, weight=1)
                self.grid_columnconfigure(0, weight=1)
                self.preview_image = tk.Label(self, text='')
                self.preview_image.grid(row=1, column=0, sticky='nsew')
                self.preview_meta = tk.Label(self, text='')
                self.video_preview_active = False

            def hide_excel_preview(self):
                pass

            def hide_word_preview(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            mp4_a = Path(td) / 'a.mp4'
            mp4_b = Path(td) / 'b.mp4'
            mp4_a.write_bytes(b'\x00')
            mp4_b.write_bytes(b'\x00')
            app = _Harness()
            try:
                with patch.object(vp, '_get_vlc', return_value=_FakeVlc()), \
                     patch.object(vp.os, 'startfile', side_effect=AssertionError('os.startfile should not be called'), create=True):
                    app.show_video_preview(mp4_a, 'meta')
                    for _ in range(30):
                        app.update()
                        if ('play', 1) in events:
                            break
                        time.sleep(0.01)

                    # Open fullscreen, then toggle play while _vlc_player is None during transition
                    app.open_video_fullscreen()
                    self.assertIsNone(app._vlc_player)
                    app.toggle_video_play()  # Must NOT call os.startfile

                    # Switching to mp4_b closes fullscreen window
                    app.show_video_preview(mp4_b, 'meta2')
                    self.assertIsNone(app._video_fullscreen_win)
                    for _ in range(40):
                        app.update()
                        if ('play', 2) in events:
                            break
                        time.sleep(0.01)

                    # Rapid hide -> show must wait for stop(2) before play(3)
                    stop_gate['block'] = True
                    app.hide_video_preview()
                    app.show_video_preview(mp4_a, 'meta3')
                    for _ in range(40):
                        app.update()
                        if ('play', 3) in events:
                            break
                        time.sleep(0.01)
                    self.assertIn(('stop', 2), events)
                    self.assertIn(('play', 3), events)
                    self.assertLess(events.index(('stop', 2)), events.index(('play', 3)))

                    # Seeking while Ended (state == 6) restarts at target timestamp
                    app.video_seek_var.set(500.0)
                    app._on_video_seek_release()
                    for _ in range(40):
                        app.update()
                        if ('play', 4) in events:
                            break
                        time.sleep(0.01)
                    self.assertIn(('opt', b':start-time=5.000'), events)
            finally:
                try:
                    app.destroy()
                except Exception:
                    pass

    def test_volume_skip_shortcuts_and_audio_resync(self):
        import time
        import tkinter as tk
        from unittest.mock import patch

        events = []

        class _FakeDll:
            def libvlc_media_new_path(self, inst, path_bytes):
                return 100

            def libvlc_media_add_option(self, media, opt_bytes):
                pass

            def libvlc_media_release(self, media):
                pass

            def libvlc_media_player_new(self, inst):
                return 1

            def libvlc_media_player_set_media(self, mp, media):
                pass

            def libvlc_media_player_set_hwnd(self, mp, hwnd):
                pass

            def libvlc_video_set_mouse_input(self, mp, val):
                pass

            def libvlc_video_set_key_input(self, mp, val):
                pass

            def libvlc_audio_set_mute(self, mp, val):
                events.append(('mute', mp, val))

            def libvlc_audio_set_volume(self, mp, val):
                events.append(('vol', mp, val))

            def libvlc_audio_get_volume(self, mp):
                return 100

            def libvlc_audio_get_track_count(self, mp):
                return 2

            def libvlc_audio_get_track(self, mp):
                return 1

            def libvlc_media_player_set_rate(self, mp, val):
                events.append(('rate', mp, val))

            def libvlc_media_player_play(self, mp):
                events.append(('play', mp))
                return 0

            def libvlc_media_player_stop(self, mp):
                events.append(('stop', mp))

            def libvlc_media_player_release(self, mp):
                pass

            def libvlc_media_player_is_playing(self, mp):
                return 1

            def libvlc_media_player_get_state(self, mp):
                return 3

            def libvlc_media_player_get_time(self, mp):
                return 30000

            def libvlc_media_player_get_length(self, mp):
                return 120000

            def libvlc_media_player_set_time(self, mp, ms):
                events.append(('set_time', mp, ms))

            def libvlc_media_player_set_pause(self, mp, val):
                events.append(('pause', mp, val))

        class _FakeVlc:
            dll = _FakeDll()
            instance = 1

        class _Harness(vp.VideoPlayerMixin, tk.Tk):
            def __init__(self):
                super().__init__()
                self.geometry('720x420')
                self.grid_rowconfigure(1, weight=1)
                self.grid_columnconfigure(0, weight=1)
                self.preview_image = tk.Label(self, text='')
                self.preview_image.grid(row=1, column=0, sticky='nsew')
                self.preview_meta = tk.Label(self, text='')
                self.video_preview_active = False

            def hide_excel_preview(self):
                pass

            def hide_word_preview(self):
                pass

        with tempfile.TemporaryDirectory() as td:
            mp4 = Path(td) / 'clip.mp4'
            mp4.write_bytes(b'\x00')
            app = _Harness()
            try:
                with patch.object(vp, '_get_vlc', return_value=_FakeVlc()):
                    app.show_video_preview(mp4, 'meta')
                    for _ in range(30):
                        app.update()
                        if ('play', 1) in events:
                            break
                        time.sleep(0.01)

                    # Audio state is unmuted & volume=100
                    self.assertIn(('mute', 1, 0), events)
                    self.assertIn(('vol', 1, 100), events)

                    # Buttons have takefocus=0
                    for btn in (app.video_play_btn, app.video_back_btn, app.video_fwd_btn,
                                app.video_speed_btn, app.video_mute_btn, app.video_fs_btn, app.video_ext_btn):
                        self.assertEqual(str(btn.cget('takefocus')), '0')

                    # Relative skip -10s / +10s
                    app.seek_video_relative(-10000)
                    self.assertIn(('set_time', 1, 20000), events)
                    app.seek_video_relative(10000)
                    self.assertIn(('set_time', 1, 40000), events)

                    # Volume slider & keyboard volume adjust
                    app.set_video_volume(65)
                    self.assertEqual(app._video_volume, 65)
                    self.assertEqual(app.video_vol_var.get(), 65)
                    self.assertIn(('vol', 1, 65), events)

                    app.adjust_video_volume(-15)
                    self.assertEqual(app._video_volume, 50)
                    self.assertIn(('vol', 1, 50), events)

                    # Mute toggle
                    app.toggle_video_mute()
                    self.assertTrue(app._video_muted)
                    self.assertEqual(app.video_mute_btn.cget('text'), '🔇')
                    self.assertIn(('mute', 1, 1), events)
                    app.toggle_video_mute()
                    self.assertFalse(app._video_muted)
                    self.assertIn(('mute', 1, 0), events)

                    app.hide_video_preview()
                    for _ in range(20):
                        app.update()
                        if ('stop', 1) in events:
                            break
                        time.sleep(0.01)
            finally:
                try:
                    app.destroy()
                except Exception:
                    pass


if __name__ == '__main__':
    unittest.main()
