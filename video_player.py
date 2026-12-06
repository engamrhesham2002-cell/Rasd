# Rasd - مشغل الفيديو المدمج في المعاينة الجانبية مع وضع ملء الشاشة (Full Screen)
import ctypes
import hashlib
import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from common import *
from storage import LOG, app_cache_dir

VIDEO_EXTENSIONS = frozenset({
    '.mp4', '.mkv', '.avi', '.mov', '.wmv', '.webm', '.flv',
    '.m4v', '.3gp', '.ts', '.mpg', '.mpeg', '.ogv', '.mts', '.m2ts',
})


def is_video_file(path):
    try:
        return Path(path).suffix.lower() in VIDEO_EXTENSIONS
    except Exception:
        return False


def _fmt_ms(ms):
    sec = max(0, int((ms or 0) // 1000))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f'{h:d}:{m:02d}:{s:02d}' if h > 0 else f'{m:02d}:{s:02d}'


def _find_vlc_dir():
    if os.name != 'nt':
        return None
    candidates = [
        Path(os.environ.get('ProgramFiles', 'C:/Program Files')) / 'VideoLAN' / 'VLC',
        Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'VideoLAN' / 'VLC',
        Path('D:/Program Files/VideoLAN/VLC'),
    ]
    which_vlc = shutil.which('vlc.exe')
    if which_vlc:
        candidates.insert(0, Path(which_vlc).parent)
    for d in candidates:
        if (d / 'libvlc.dll').is_file():
            return d
    return None


class _VlcLib:
    """غلاف خفيف عبر ctypes لمكتبة libvlc.dll الرسمية بدون أي حزم خارجية."""

    def __init__(self):
        self.dll = None
        self.instance = None
        self._load()

    def _load(self):
        vlc_dir = _find_vlc_dir()
        if not vlc_dir:
            return
        try:
            if hasattr(os, 'add_dll_directory'):
                os.add_dll_directory(str(vlc_dir))
            os.environ['PATH'] = str(vlc_dir) + os.pathsep + os.environ.get('PATH', '')
            dll = ctypes.CDLL(str(vlc_dir / 'libvlc.dll'))

            c_vp = ctypes.c_void_p
            c_cp = ctypes.c_char_p
            c_i = ctypes.c_int
            c_i64 = ctypes.c_int64
            c_f = ctypes.c_float

            dll.libvlc_new.argtypes = [c_i, ctypes.POINTER(c_cp)]
            dll.libvlc_new.restype = c_vp
            dll.libvlc_media_new_path.argtypes = [c_vp, c_cp]
            dll.libvlc_media_new_path.restype = c_vp
            dll.libvlc_media_release.argtypes = [c_vp]
            dll.libvlc_media_player_new_from_media.argtypes = [c_vp]
            dll.libvlc_media_player_new_from_media.restype = c_vp
            dll.libvlc_media_player_new.argtypes = [c_vp]
            dll.libvlc_media_player_new.restype = c_vp
            dll.libvlc_media_player_set_media.argtypes = [c_vp, c_vp]
            dll.libvlc_media_player_set_hwnd.argtypes = [c_vp, c_vp]
            dll.libvlc_media_player_play.argtypes = [c_vp]
            dll.libvlc_media_player_play.restype = c_i
            dll.libvlc_media_player_set_pause.argtypes = [c_vp, c_i]
            dll.libvlc_media_player_stop.argtypes = [c_vp]
            dll.libvlc_media_player_is_playing.argtypes = [c_vp]
            dll.libvlc_media_player_is_playing.restype = c_i
            dll.libvlc_media_player_get_length.argtypes = [c_vp]
            dll.libvlc_media_player_get_length.restype = c_i64
            dll.libvlc_media_player_get_time.argtypes = [c_vp]
            dll.libvlc_media_player_get_time.restype = c_i64
            dll.libvlc_media_player_set_time.argtypes = [c_vp, c_i64]
            dll.libvlc_media_player_set_rate.argtypes = [c_vp, c_f]
            dll.libvlc_media_player_set_rate.restype = c_i
            dll.libvlc_audio_set_volume.argtypes = [c_vp, c_i]
            dll.libvlc_audio_set_mute.argtypes = [c_vp, c_i]
            dll.libvlc_audio_get_mute.argtypes = [c_vp]
            dll.libvlc_audio_get_mute.restype = c_i
            dll.libvlc_media_player_release.argtypes = [c_vp]

            args = (c_cp * 5)(
                b'--no-video-title-show',
                b'--quiet',
                b'--no-xlib',
                b'--avcodec-hw=none',
                b'--no-osd',
            )
            inst = dll.libvlc_new(5, args)
            if inst:
                self.dll = dll
                self.instance = inst
        except Exception:
            self.dll = None
            self.instance = None


_VLC_SINGLETON = None


def _get_vlc():
    global _VLC_SINGLETON
    if _VLC_SINGLETON is None:
        _VLC_SINGLETON = _VlcLib()
    return _VLC_SINGLETON if _VLC_SINGLETON.dll and _VLC_SINGLETON.instance else None


def extract_video_poster_cached(video_path):
    """يستخرج إطارًا من منتصف/بداية الفيديو عبر ffmpeg للعرض الفوري كبديل عند غياب VLC."""
    p = Path(video_path)
    ffmpeg = shutil.which('ffmpeg') or shutil.which('ffmpeg.exe')
    if not ffmpeg or not p.is_file():
        return None
    try:
        st = p.stat()
        cdir = app_cache_dir('.preview_cache') / 'video_posters'
        cdir.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha1(f'{p.resolve()}|{st.st_mtime_ns}|{st.st_size}'.encode('utf-8')).hexdigest()
        out_jpg = cdir / f'{key}.jpg'
        if out_jpg.is_file() and out_jpg.stat().st_size > 100:
            with Image.open(out_jpg) as im:
                return im.convert('RGB').copy()
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        for ss in ('00:00:01.500', '00:00:00.100'):
            subprocess.run(
                [ffmpeg, '-y', '-ss', ss, '-i', str(p), '-vframes', '1', '-vf', 'scale=820:-2', '-q:v', '4', str(out_jpg)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8, creationflags=flags, check=False,
            )
            if out_jpg.is_file() and out_jpg.stat().st_size > 100:
                with Image.open(out_jpg) as im:
                    return im.convert('RGB').copy()
    except Exception:
        pass
    return None


def _release_vlc_player_async(vlc, mp):
    """Mute immediately and stop/release a libvlc media_player off the Tk UI thread."""
    if not vlc or not mp:
        return
    try:
        vlc.dll.libvlc_audio_set_mute(mp, 1)
    except Exception:
        pass

    def _worker():
        try:
            vlc.dll.libvlc_media_player_stop(mp)
        except Exception:
            pass
        try:
            vlc.dll.libvlc_media_player_release(mp)
        except Exception:
            pass

    threading.Thread(target=_worker, daemon=True, name='rasd-vlc-stop').start()


class VideoPlayerMixin:
    """مشغل فيديو مدمج داخل منطقة المعاينة الجانبية مع وضع ملء الشاشة الكامل."""

    def _stop_vlc_playback(self):
        job = getattr(self, '_video_poll_job', None)
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
            self._video_poll_job = None
        vlc = _get_vlc()
        mp = getattr(self, '_vlc_player', None)
        self._vlc_player = None
        self._video_paused = False
        if vlc and mp:
            _release_vlc_player_async(vlc, mp)

    def hide_video_preview(self):
        self.video_preview_active = False
        self._stop_vlc_playback()
        fs = getattr(self, '_video_fullscreen_win', None)
        if fs:
            try:
                if fs.winfo_exists():
                    fs.destroy()
            except Exception:
                pass
            self._video_fullscreen_win = None
        frame = getattr(self, 'video_preview_frame', None)
        if frame and frame.winfo_exists():
            frame.grid_remove()
        if (
            not getattr(self, 'excel_preview_active', False)
            and not getattr(self, 'word_visual_active', False)
            and hasattr(self, 'preview_image')
            and self.preview_image.winfo_exists()
        ):
            self.preview_image.grid()

    def ensure_video_preview_widgets(self):
        frame = getattr(self, 'video_preview_frame', None)
        if frame and frame.winfo_exists() and frame.master is self.preview_image.master:
            return frame

        host = self.preview_image.master
        frame = tk.Frame(host, bg=BG_VOID, highlightbackground=BORDER_DIM, highlightthickness=1)
        frame.grid(row=1, column=0, sticky='nsew')
        frame.grid_rowconfigure(1, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        # شريط علوي بعنوان الفيديو وزر ملء الشاشة
        top = tk.Frame(frame, bg=BG_HEADER)
        top.grid(row=0, column=0, sticky='ew')
        self.video_title_lbl = tk.Label(top, text='🎬 فيديو', bg=BG_HEADER, fg=ACCENT_CYAN,
                                        font=(TERM_FONT, 8, 'bold'), anchor='e')
        self.video_title_lbl._rasd_no_translate = True
        self.video_title_lbl.pack(side='right', fill='x', expand=True, padx=8, pady=4)
        self.video_fs_btn = tk.Button(
            top, text=RLM + '⛶ ملء الشاشة', command=self.open_video_fullscreen,
            bg=BG_SELECTED, fg=ACCENT_MATRIX, relief='solid', borderwidth=1,
            font=(TERM_FONT, 8, 'bold'), padx=8, pady=2, cursor='hand2',
        )
        self.video_fs_btn.pack(side='left', padx=6, pady=3)

        # سطح عرض الفيديو
        self.video_surface = tk.Frame(frame, bg='#000000', cursor='hand2')
        self.video_surface.grid(row=1, column=0, sticky='nsew')
        self.video_surface.bind('<Double-Button-1>', lambda _e: self.open_video_fullscreen())
        self.video_surface.bind('<Button-1>', lambda _e: self.video_surface.focus_set())
        self.video_surface.bind('<space>', lambda _e: (self.toggle_video_play(), 'break')[1])
        frame.bind('<space>', lambda _e: (self.toggle_video_play(), 'break')[1])

        # شريط التحكم السفلي (تشغيل/إيقاف + Seek + وقت + صوت + سرعة)
        ctrl = tk.Frame(frame, bg=BG_PANEL, highlightbackground=BORDER_DIM, highlightthickness=1)
        ctrl.grid(row=2, column=0, sticky='ew')

        self._video_seeking = False
        self._video_rate = 1.0
        self._video_muted = False

        self.video_play_btn = tk.Button(
            ctrl, text='⏸', command=self.toggle_video_play, bg=BG_VOID, fg=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(MONO_FONT, 9, 'bold'), width=3, cursor='hand2',
        )
        self.video_play_btn.pack(side='left', padx=(6, 2), pady=4)

        self.video_stop_btn = tk.Button(
            ctrl, text='⏹', command=self.stop_video_preview, bg=BG_VOID, fg=ACCENT_DANGER,
            relief='solid', borderwidth=1, font=(MONO_FONT, 9, 'bold'), width=3, cursor='hand2',
        )
        self.video_stop_btn.pack(side='left', padx=2, pady=4)

        self.video_seek_var = tk.DoubleVar(value=0.0)
        self.video_seek_scale = tk.Scale(
            ctrl, variable=self.video_seek_var, from_=0, to=1000, orient='horizontal',
            showvalue=False, bg=BG_PANEL, fg=ACCENT_CYAN, troughcolor=BG_VOID,
            highlightthickness=0, sliderlength=12, bd=0, cursor='hand2',
        )
        self.video_seek_scale.pack(side='left', fill='x', expand=True, padx=6, pady=2)
        self.video_seek_scale.bind('<ButtonPress-1>', lambda _e: setattr(self, '_video_seeking', True))
        self.video_seek_scale.bind('<ButtonRelease-1>', self._on_video_seek_release)

        self.video_time_lbl = tk.Label(ctrl, text='00:00 / 00:00', bg=BG_PANEL, fg=FG_PRIMARY, font=(MONO_FONT, 8))
        self.video_time_lbl._rasd_no_translate = True
        self.video_time_lbl.pack(side='left', padx=4)

        self.video_speed_btn = tk.Button(
            ctrl, text='1x', command=self.cycle_video_speed, bg=BG_VOID, fg=ACCENT_AMBER,
            relief='solid', borderwidth=1, font=(MONO_FONT, 8, 'bold'), width=4, cursor='hand2',
        )
        self.video_speed_btn._rasd_no_translate = True
        self.video_speed_btn.pack(side='left', padx=2, pady=4)

        self.video_mute_btn = tk.Button(
            ctrl, text='🔊', command=self.toggle_video_mute, bg=BG_VOID, fg=FG_PRIMARY,
            relief='solid', borderwidth=1, font=(TERM_FONT, 8), width=3, cursor='hand2',
        )
        self.video_mute_btn.pack(side='left', padx=(2, 6), pady=4)

        frame.grid_remove()
        self.video_preview_frame = frame
        return frame

    def _on_video_seek_release(self, _e=None):
        self._video_seeking = False
        vlc = _get_vlc()
        mp = getattr(self, '_vlc_player', None)
        if vlc and mp:
            total = vlc.dll.libvlc_media_player_get_length(mp)
            if total > 0:
                pos = max(0.0, min(1.0, float(self.video_seek_var.get()) / 1000.0))
                vlc.dll.libvlc_media_player_set_time(mp, int(total * pos))

    def toggle_video_play(self):
        vlc = _get_vlc()
        mp = getattr(self, '_vlc_player', None)
        if not vlc or not mp:
            p = getattr(self, '_video_current_path', None)
            if p:
                try:
                    os.startfile(str(p))
                except OSError:
                    pass
            return
        playing = bool(vlc.dll.libvlc_media_player_is_playing(mp))
        if playing:
            vlc.dll.libvlc_media_player_set_pause(mp, 1)
            self._video_paused = True
            if hasattr(self, 'video_play_btn') and self.video_play_btn.winfo_exists():
                self.video_play_btn.configure(text='▶')
            if getattr(self, '_fs_play_btn', None) and self._fs_play_btn.winfo_exists():
                self._fs_play_btn.configure(text='▶')
        else:
            if getattr(self, '_video_paused', False):
                vlc.dll.libvlc_media_player_set_pause(mp, 0)
            else:
                vlc.dll.libvlc_media_player_play(mp)
            self._video_paused = False
            if hasattr(self, 'video_play_btn') and self.video_play_btn.winfo_exists():
                self.video_play_btn.configure(text='⏸')
            if getattr(self, '_fs_play_btn', None) and self._fs_play_btn.winfo_exists():
                self._fs_play_btn.configure(text='⏸')

    def stop_video_preview(self):
        vlc = _get_vlc()
        mp = getattr(self, '_vlc_player', None)
        if vlc and mp:
            vlc.dll.libvlc_media_player_stop(mp)
        if hasattr(self, 'video_play_btn') and self.video_play_btn.winfo_exists():
            self.video_play_btn.configure(text='▶')
        if hasattr(self, 'video_seek_var'):
            self.video_seek_var.set(0.0)

    def toggle_video_mute(self):
        self._video_muted = not getattr(self, '_video_muted', False)
        vlc = _get_vlc()
        mp = getattr(self, '_vlc_player', None)
        if vlc and mp:
            vlc.dll.libvlc_audio_set_mute(mp, 1 if self._video_muted else 0)
        icon = '🔇' if self._video_muted else '🔊'
        if hasattr(self, 'video_mute_btn') and self.video_mute_btn.winfo_exists():
            self.video_mute_btn.configure(text=icon)
        if getattr(self, '_fs_mute_btn', None) and self._fs_mute_btn.winfo_exists():
            self._fs_mute_btn.configure(text=icon)

    def cycle_video_speed(self):
        rates = (1.0, 1.25, 1.5, 2.0, 0.5)
        cur = getattr(self, '_video_rate', 1.0)
        nxt = rates[(rates.index(cur) + 1) % len(rates)] if cur in rates else 1.0
        self._video_rate = nxt
        vlc = _get_vlc()
        mp = getattr(self, '_vlc_player', None)
        if vlc and mp:
            vlc.dll.libvlc_media_player_set_rate(mp, float(nxt))
        lbl = f'{nxt:g}x'
        if hasattr(self, 'video_speed_btn') and self.video_speed_btn.winfo_exists():
            self.video_speed_btn.configure(text=lbl)

    def _schedule_video_poll(self):
        job = getattr(self, '_video_poll_job', None)
        if job:
            try:
                self.after_cancel(job)
            except Exception:
                pass
        if not getattr(self, 'video_preview_active', False):
            return
        vlc = _get_vlc()
        mp = getattr(self, '_vlc_player', None)
        if vlc and mp:
            total = int(vlc.dll.libvlc_media_player_get_length(mp) or 0)
            cur = int(vlc.dll.libvlc_media_player_get_time(mp) or 0)
            playing = bool(vlc.dll.libvlc_media_player_is_playing(mp))
            if total > 0 and not getattr(self, '_video_seeking', False):
                val = max(0.0, min(1000.0, (cur / total) * 1000.0))
                self.video_seek_var.set(val)
                if getattr(self, '_fs_seek_var', None) is not None and getattr(self, '_video_fullscreen_win', None):
                    self._fs_seek_var.set(val)
            txt = f'{_fmt_ms(cur)} / {_fmt_ms(total)}'
            if hasattr(self, 'video_time_lbl') and self.video_time_lbl.winfo_exists():
                self.video_time_lbl.configure(text=txt)
            if getattr(self, '_fs_time_lbl', None) and self._fs_time_lbl.winfo_exists():
                self._fs_time_lbl.configure(text=txt)
            btn_sym = '⏸' if playing else '▶'
            if hasattr(self, 'video_play_btn') and self.video_play_btn.winfo_exists():
                self.video_play_btn.configure(text=btn_sym)
            if getattr(self, '_fs_play_btn', None) and self._fs_play_btn.winfo_exists():
                self._fs_play_btn.configure(text=btn_sym)
        self._video_poll_job = self.after(250, self._schedule_video_poll)

    def show_video_preview(self, path, meta):
        p = Path(path)
        self.hide_excel_preview()
        self.hide_word_preview()
        if hasattr(self, '_stop_preview_loading'):
            self._stop_preview_loading()
        if hasattr(self, 'preview_image') and self.preview_image.winfo_exists():
            self.preview_image.grid_remove()

        frame = self.ensure_video_preview_widgets()
        frame.grid()
        self.video_preview_active = True
        self._video_current_path = p
        self.video_title_lbl.configure(text=f'🎬  \u200e{p.name}\u200e')
        self.preview_meta.configure(text=meta + f'\n{RLM}وضع مشغل الفيديو المدمج — انقر مرتين لملء الشاشة')

        vlc = _get_vlc()
        if vlc:
            self.video_surface.update_idletasks()
            for child in self.video_surface.winfo_children():
                child.destroy()
            old_mp = getattr(self, '_vlc_player', None)
            self._vlc_player = None
            self._video_paused = False
            if old_mp:
                _release_vlc_player_async(vlc, old_mp)
            mp = vlc.dll.libvlc_media_player_new(vlc.instance)
            self._vlc_player = mp
            media = vlc.dll.libvlc_media_new_path(vlc.instance, str(p.resolve()).encode('utf-8'))
            if media:
                vlc.dll.libvlc_media_player_set_media(mp, media)
                vlc.dll.libvlc_media_release(media)
            vlc.dll.libvlc_media_player_set_hwnd(mp, ctypes.c_void_p(self.video_surface.winfo_id()))
            vlc.dll.libvlc_audio_set_mute(mp, 1 if getattr(self, '_video_muted', False) else 0)
            vlc.dll.libvlc_media_player_set_rate(mp, float(getattr(self, '_video_rate', 1.0)))
            vlc.dll.libvlc_media_player_play(mp)
            self._schedule_video_poll()
        else:
            # بديل نظيف عند عدم توفر VLC على الجهاز: عرض بوستر + زر فتح في مشغل ويندوز
            for child in self.video_surface.winfo_children():
                child.destroy()
            poster = extract_video_poster_cached(p)
            if poster is not None:
                poster.thumbnail((640, 380), Image.Resampling.BILINEAR)
                self._video_poster_photo = ImageTk.PhotoImage(poster)
                lbl = tk.Label(self.video_surface, image=self._video_poster_photo, bg='#000000')
                lbl.pack(fill='both', expand=True)
                lbl.bind('<Double-Button-1>', lambda _e: os.startfile(str(p)))
            tk.Button(
                self.video_surface, text=RLM + '▶ تشغيل الفيديو في مشغل النظام',
                command=lambda fp=p: os.startfile(str(fp)),
                bg=BG_SELECTED, fg=ACCENT_MATRIX, relief='solid', borderwidth=1,
                font=(TERM_FONT, 10, 'bold'), padx=14, pady=8, cursor='hand2',
            ).place(relx=0.5, rely=0.84, anchor='center')

    def open_video_fullscreen(self):
        p = getattr(self, '_video_current_path', None)
        if not p or not Path(p).is_file():
            return
        vlc = _get_vlc()
        if not vlc or not getattr(self, '_vlc_player', None):
            try:
                os.startfile(str(p))
            except OSError:
                pass
            return

        old_fs = getattr(self, '_video_fullscreen_win', None)
        if old_fs and old_fs.winfo_exists():
            old_fs.focus_force()
            return

        fs = tk.Toplevel(self)
        fs.title(f'Rasd Media Player — {p.name}')
        fs.configure(bg='#000000')
        fs.attributes('-fullscreen', True)
        fs.grid_rowconfigure(0, weight=1)
        fs.grid_columnconfigure(0, weight=1)
        self._video_fullscreen_win = fs

        fs_surface = tk.Frame(fs, bg='#000000')
        fs_surface.grid(row=0, column=0, sticky='nsew')

        bar = tk.Frame(fs, bg=BG_HEADER, highlightbackground=BORDER_DIM, highlightthickness=1)
        bar.grid(row=1, column=0, sticky='ew')

        self._fs_play_btn = tk.Button(
            bar, text='⏸', command=self.toggle_video_play, bg=BG_VOID, fg=ACCENT_MATRIX,
            relief='solid', borderwidth=1, font=(MONO_FONT, 10, 'bold'), width=4, cursor='hand2',
        )
        self._fs_play_btn.pack(side='left', padx=(10, 4), pady=6)

        self._fs_seek_var = tk.DoubleVar(value=self.video_seek_var.get())
        fs_seek = tk.Scale(
            bar, variable=self._fs_seek_var, from_=0, to=1000, orient='horizontal',
            showvalue=False, bg=BG_HEADER, fg=ACCENT_CYAN, troughcolor=BG_VOID,
            highlightthickness=0, sliderlength=14, bd=0, cursor='hand2',
        )
        fs_seek.pack(side='left', fill='x', expand=True, padx=8, pady=4)
        fs_seek.bind('<ButtonPress-1>', lambda _e: setattr(self, '_video_seeking', True))

        def _fs_seek_rel(_e=None):
            self._video_seeking = False
            mp = getattr(self, '_vlc_player', None)
            if vlc and mp:
                total = vlc.dll.libvlc_media_player_get_length(mp)
                if total > 0:
                    pos = max(0.0, min(1.0, float(self._fs_seek_var.get()) / 1000.0))
                    vlc.dll.libvlc_media_player_set_time(mp, int(total * pos))

        fs_seek.bind('<ButtonRelease-1>', _fs_seek_rel)

        self._fs_time_lbl = tk.Label(bar, text=self.video_time_lbl.cget('text'), bg=BG_HEADER, fg=FG_PRIMARY, font=(MONO_FONT, 9))
        self._fs_time_lbl._rasd_no_translate = True
        self._fs_time_lbl.pack(side='left', padx=6)

        self._fs_mute_btn = tk.Button(
            bar, text=('🔇' if getattr(self, '_video_muted', False) else '🔊'),
            command=self.toggle_video_mute, bg=BG_VOID, fg=FG_PRIMARY,
            relief='solid', borderwidth=1, font=(TERM_FONT, 9), width=4, cursor='hand2',
        )
        self._fs_mute_btn.pack(side='left', padx=4, pady=6)

        def _exit_fs(_e=None):
            self._video_fullscreen_win = None
            if hasattr(self, 'video_surface') and self.video_surface.winfo_exists():
                self._rebind_vlc_hwnd(self.video_surface)
            try:
                fs.destroy()
            except tk.TclError:
                pass

        tk.Button(
            bar, text=RLM + '✕ خروج من ملء الشاشة (Esc)', command=_exit_fs,
            bg=BG_SELECTED, fg=ACCENT_DANGER, relief='solid', borderwidth=1,
            font=(TERM_FONT, 9, 'bold'), padx=12, pady=4, cursor='hand2',
        ).pack(side='right', padx=10, pady=6)

        fs.bind('<Escape>', lambda _e: (_exit_fs(), 'break')[1])
        fs.bind('<F11>', lambda _e: (_exit_fs(), 'break')[1])
        fs.bind('<space>', lambda _e: (self.toggle_video_play(), 'break')[1])
        fs_surface.bind('<Double-Button-1>', lambda _e: (_exit_fs(), 'break')[1])
        fs.protocol('WM_DELETE_WINDOW', _exit_fs)

        fs.update_idletasks()
        self._rebind_vlc_hwnd(fs_surface)
        fs.focus_force()

    def _rebind_vlc_hwnd(self, target_widget):
        """Re-attach VLC playback to a new HWND cleanly at the current timestamp (avoids black screen)."""
        vlc = _get_vlc()
        p = getattr(self, '_video_current_path', None)
        if not vlc or not p or not Path(p).is_file():
            return
        try:
            if not target_widget.winfo_exists():
                return
            target_widget.update_idletasks()
            hwnd = target_widget.winfo_id()
        except tk.TclError:
            return

        old_mp = getattr(self, '_vlc_player', None)
        cur_time = 0
        was_playing = True
        if old_mp:
            try:
                cur_time = int(vlc.dll.libvlc_media_player_get_time(old_mp) or 0)
            except Exception:
                cur_time = 0
            try:
                was_playing = bool(vlc.dll.libvlc_media_player_is_playing(old_mp)) and not getattr(self, '_video_paused', False)
            except Exception:
                was_playing = True
            self._vlc_player = None
            _release_vlc_player_async(vlc, old_mp)

        mp = vlc.dll.libvlc_media_player_new(vlc.instance)
        self._vlc_player = mp
        media = vlc.dll.libvlc_media_new_path(vlc.instance, str(Path(p).resolve()).encode('utf-8'))
        if media:
            vlc.dll.libvlc_media_player_set_media(mp, media)
            vlc.dll.libvlc_media_release(media)
        vlc.dll.libvlc_media_player_set_hwnd(mp, ctypes.c_void_p(hwnd))
        vlc.dll.libvlc_audio_set_mute(mp, 1 if getattr(self, '_video_muted', False) else 0)
        vlc.dll.libvlc_media_player_set_rate(mp, float(getattr(self, '_video_rate', 1.0)))
        vlc.dll.libvlc_media_player_play(mp)
        if cur_time > 0:
            try:
                vlc.dll.libvlc_media_player_set_time(mp, cur_time)
            except Exception:
                pass
        if not was_playing:
            self._video_paused = True

            def _pause_after_frame():
                cur_mp = getattr(self, '_vlc_player', None)
                if cur_mp is mp:
                    try:
                        vlc.dll.libvlc_media_player_set_pause(mp, 1)
                    except Exception:
                        pass

            try:
                target_widget.after(140, _pause_after_frame)
            except tk.TclError:
                pass
        else:
            self._video_paused = False
