// Custom Stitch-themed HTML5 video player backed by `rasd-media://` HTTP Range
// streaming (206 Partial Content, served by the Rust protocol handler).
// Streamable: `.mp4 .webm .mov .m4v`. Other containers (`.mkv .avi .wmv .flv .ts`)
// are handed to the OS default player with an honest message.
//
// Keyboard (when the player is focused; root carries `data-keyscope`):
//   Space play/pause · J/L or buttons -10s/+10s · ←/→ ±5s · ↑/↓ volume ±5%
//   M mute · R rate cycle (1x → 1.25x → 1.5x → 2x → 0.5x) · F / F11 fullscreen
//   Esc exit fullscreen · double-click video toggles fullscreen.

import { useCallback, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { Icon } from '../../components/Icon';
import { bridge } from '../../lib/bridge';
import { formatBytes } from '../../lib/format';
import { pick } from '../../lib/i18n';
import { extOf, posterUrl, videoStreamUrl } from '../../lib/media';
import type { Lang, VideoInfo } from '../../lib/types';

export interface VideoPlayerProps {
  path: string;
  lang: Lang;
  compact?: boolean;
}

const RATES = [1, 1.25, 1.5, 2, 0.5] as const;
const HIDE_HINT_MS = 3200;

function errText(e: unknown): string {
  return e instanceof Error ? e.message : typeof e === 'string' ? e : String(e);
}

function formatTime(sec: number): string {
  if (!Number.isFinite(sec) || sec < 0) return '0:00';
  const total = Math.floor(sec);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const p = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${p(m)}:${p(s)}` : `${m}:${p(s)}`;
}

function streamableByExt(ext: string): boolean {
  return ['mp4', 'webm', 'mov', 'm4v'].includes(ext.toLowerCase());
}

export function VideoPlayer({ path, lang, compact = false }: VideoPlayerProps) {
  const [info, setInfo] = useState<VideoInfo | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [posterFile, setPosterFile] = useState<string | null>(null);
  const [playing, setPlaying] = useState(false);
  const [current, setCurrent] = useState(0);
  const [duration, setDuration] = useState(0);
  const [buffered, setBuffered] = useState(0);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [rate, setRate] = useState(1);
  const [pseudoFs, setPseudoFs] = useState(false);
  const [nativeFs, setNativeFs] = useState(false);
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [hint, setHint] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);

  const rootRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const hintTimer = useRef<number | undefined>(undefined);

  const flashHint = useCallback((text: string) => {
    setHint(text);
    if (hintTimer.current !== undefined) window.clearTimeout(hintTimer.current);
    hintTimer.current = window.setTimeout(() => setHint(null), HIDE_HINT_MS);
  }, []);

  useEffect(
    () => () => {
      if (hintTimer.current !== undefined) window.clearTimeout(hintTimer.current);
    },
    [],
  );

  // Load video metadata via Rust (allowed-root check + MIME + streamability).
  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    setInfo(null);
    setPosterFile(null);
    setPlaying(false);
    setCurrent(0);
    setDuration(0);
    setBuffered(0);
    setMediaError(null);
    setPseudoFs(false);
    setNativeFs(false);
    bridge.preview
      .videoInfo(path)
      .then((res) => {
        if (!alive) return;
        setInfo(res);
        setLoading(false);
        // Extract poster for both streamable videos and non-streamable fallback containers (MKV/AVI/WMV).
        bridge.preview
          .extractPoster(path)
          .then((file) => {
            if (alive && file) setPosterFile(file);
          })
          .catch(() => undefined);
      })
      .catch((e) => {
        if (!alive) return;
        setError(errText(e));
        setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [path, retryTick]);

  // Autofocus the player so its keyboard shortcuts work immediately.
  useEffect(() => {
    if (!loading && info?.streamable) {
      const t = window.setTimeout(() => rootRef.current?.focus(), 30);
      return () => window.clearTimeout(t);
    }
  }, [loading, info?.streamable, path]);

  // Track native fullscreen changes.
  useEffect(() => {
    const onChange = () => {
      const fsEl = document.fullscreenElement;
      setNativeFs(Boolean(fsEl && fsEl === rootRef.current));
    };
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);

  // Pause + drop active Range stream when the source changes or on unmount.
  useEffect(
    () => () => {
      const v = videoRef.current;
      if (v) {
        try {
          v.pause();
          v.removeAttribute('src');
          v.load();
        } catch {
          // ignore
        }
      }
    },
    [path],
  );

  const togglePlay = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused || v.ended) {
      void v.play().catch((e) => {
        setMediaError(errText(e));
        flashHint(pick(lang, 'تعذّر بدء التشغيل — انقر على الفيديو أولًا', 'Playback failed — click the video first'));
      });
    } else {
      v.pause();
    }
  }, [lang, flashHint]);

  const seekTo = useCallback(
    (t: number) => {
      const v = videoRef.current;
      if (!v) return;
      const dur = Number.isFinite(v.duration) ? v.duration : duration;
      const next = Math.min(Math.max(0, t), dur > 0 ? dur : Math.max(0, t));
      try {
        v.currentTime = next;
        setCurrent(next);
      } catch {
        // ignore seek before metadata
      }
    },
    [duration],
  );

  const seekBy = useCallback(
    (delta: number) => {
      const v = videoRef.current;
      if (!v) return;
      seekTo((Number.isFinite(v.currentTime) ? v.currentTime : current) + delta);
      flashHint(delta > 0 ? `+${delta}s` : `${delta}s`);
    },
    [seekTo, current, flashHint],
  );

  const changeVolumeBy = useCallback(
    (delta: number) => {
      setVolume((prev) => {
        const next = Math.min(1, Math.max(0, Math.round((prev + delta) * 100) / 100));
        const v = videoRef.current;
        if (v) {
          v.volume = next;
          if (next > 0 && v.muted) {
            v.muted = false;
            setMuted(false);
          }
        }
        flashHint(`${Math.round(next * 100)}%`);
        return next;
      });
    },
    [flashHint],
  );

  const toggleMute = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    const next = !v.muted;
    v.muted = next;
    setMuted(next);
    flashHint(next ? pick(lang, 'كتم الصوت', 'Muted') : pick(lang, 'إلغاء الكتم', 'Unmuted'));
  }, [lang, flashHint]);

  const cycleRate = useCallback(() => {
    setRate((prev) => {
      const idx = RATES.indexOf(prev as (typeof RATES)[number]);
      const next = RATES[(idx + 1) % RATES.length];
      if (videoRef.current) videoRef.current.playbackRate = next;
      flashHint(`${next}x`);
      return next;
    });
  }, [flashHint]);

  const isFs = pseudoFs || nativeFs;

  const enterFullscreen = useCallback(() => {
    const el = rootRef.current;
    if (!el) return;
    if (isFs) {
      if (document.fullscreenElement) {
        void document.exitFullscreen().catch(() => undefined);
      }
      if (pseudoFs) setPseudoFs(false);
      return;
    }
    const req = el.requestFullscreen ? el.requestFullscreen.bind(el) : null;
    if (req) {
      req().then(
        () => setNativeFs(true),
        () => setPseudoFs(true),
      );
    } else {
      setPseudoFs(true);
    }
  }, [isFs, pseudoFs]);

  const exitFullscreen = useCallback(() => {
    if (document.fullscreenElement) {
      void document.exitFullscreen().catch(() => undefined);
    }
    if (pseudoFs) setPseudoFs(false);
  }, [pseudoFs]);

  const onKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const key = e.key;
    const code = e.code;
    const handled = (fn: () => void) => {
      e.preventDefault();
      e.stopPropagation();
      fn();
    };
    if (code === 'Space' || key === ' ') handled(togglePlay);
    else if (key === 'j' || key === 'J') handled(() => seekBy(-10));
    else if (key === 'l' || key === 'L') handled(() => seekBy(10));
    else if (key === 'ArrowLeft') handled(() => seekBy(-5));
    else if (key === 'ArrowRight') handled(() => seekBy(5));
    else if (key === 'ArrowUp') handled(() => changeVolumeBy(0.05));
    else if (key === 'ArrowDown') handled(() => changeVolumeBy(-0.05));
    else if (key === 'm' || key === 'M') handled(toggleMute);
    else if (key === 'r' || key === 'R') handled(cycleRate);
    else if (key === 'f' || key === 'F' || code === 'F11') handled(enterFullscreen);
    else if (key === 'Escape') {
      if (isFs) handled(exitFullscreen);
    }
  };

  const openExternal = () => {
    void bridge.platform.openExternal(path).catch((e) => {
      setError(errText(e));
    });
  };

  const shellFs = pseudoFs
    ? 'fixed inset-0 z-[100] !rounded-none !border-0 bg-black'
    : nativeFs
      ? '!rounded-none !border-0 bg-black w-full h-full'
      : '';
  const frameH = pseudoFs || nativeFs ? 'flex-1 min-h-0 h-auto max-h-none' : compact ? 'max-h-[320px]' : 'max-h-[62vh]';

  // ------------------------------------------------------------------ states

  if (loading) {
    return (
      <div className="flex items-center justify-center gap-gutter-sm py-gutter-lg bg-surface-container-low font-body text-body-md text-on-surface-variant rounded-sm border border-outline">
        <span className="w-4 h-4 rounded-full border-2 border-secondary border-t-transparent animate-spin" />
        {pick(lang, 'جارٍ فحص ملف الفيديو…', 'Inspecting video file…')}
      </div>
    );
  }

  if (error || !info) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-lg text-center bg-surface-container-low rounded-sm border border-outline">
        <Icon name="movie" className="text-4xl text-error" />
        <span className="font-body text-body-md text-error break-words max-w-md" dir="auto">
          {error ?? pick(lang, 'تعذّر تحميل الفيديو.', 'Could not load the video.')}
        </span>
        <button
          type="button"
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
          onClick={() => setRetryTick((t) => t + 1)}
        >
          <Icon name="refresh" className="text-label-lg text-secondary" />
          {pick(lang, 'إعادة المحاولة', 'Retry')}
        </button>
      </div>
    );
  }

  const posterSrc = posterFile ? posterUrl(posterFile) : null;

  // Non-streamable containers → external player only.
  if (!info.streamable || !streamableByExt(extOf(info.path))) {
    return (
      <div className="flex flex-col rounded-sm border border-outline bg-surface overflow-hidden">
        {posterSrc ? (
          <div className="relative bg-black flex items-center justify-center max-h-[240px] overflow-hidden">
            <img src={posterSrc} alt={info.fileName} className="w-full h-full object-contain opacity-80" draggable={false} />
            <span className="absolute inline-flex items-center justify-center w-12 h-12 rounded-full bg-black/60 border border-secondary text-secondary">
              <Icon name="movie" className="text-2xl" />
            </span>
          </div>
        ) : (
          <div className="py-gutter-lg flex items-center justify-center bg-surface-container-low">
            <Icon name="movie" className="text-5xl text-secondary" />
          </div>
        )}
        <div className="p-gutter-md flex flex-col gap-gutter-sm">
          <div className="flex items-center gap-gutter-sm">
            <Icon name="info" className="text-label-lg text-warning" />
            <span className="font-label text-label-md text-on-surface">
              {pick(
                lang,
                `صيغة .${info.ext.toUpperCase()} لا تُبث داخل التطبيق (تُدعم البث المباشر: MP4 / WebM / MOV / M4V).`,
                `.${info.ext.toUpperCase()} cannot be streamed in-app (streamable: MP4 / WebM / MOV / M4V).`,
              )}
            </span>
          </div>
          <span className="font-mono text-mono-sm text-on-surface-variant" dir="ltr">
            {info.fileName} · {formatBytes(info.size)} · {info.mime}
          </span>
          <button
            type="button"
            className="self-start inline-flex items-center gap-gutter-sm px-gutter-lg py-gutter-sm rounded bg-primary text-on-primary hover:bg-primary-container hover:text-on-primary-container font-label text-label-lg transition-colors"
            onClick={openExternal}
          >
            <Icon name="open_in_new" className="text-title-md" />
            <span>{pick(lang, 'فتح في المشغل الخارجي', 'Open in External Player')}</span>
          </button>
        </div>
      </div>
    );
  }

  const src = videoStreamUrl(info.path);
  if (!src) {
    return (
      <div className="flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg py-gutter-lg text-center bg-surface-container-low rounded-sm border border-outline">
        <Icon name="desktop_windows" className="text-4xl text-secondary" />
        <span className="font-body text-body-md text-on-surface-variant">
          {pick(
            lang,
            'بث الفيديو يتطلب تطبيق راصد المكتبي.',
            'Video streaming requires the Rasd desktop runtime.',
          )}
        </span>
        <button
          type="button"
          className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-outline text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
          onClick={openExternal}
        >
          <Icon name="open_in_new" className="text-label-lg text-secondary" />
          {pick(lang, 'فتح في المشغل الخارجي', 'Open in External Player')}
        </button>
      </div>
    );
  }

  const progressPct = duration > 0 ? Math.min(100, (current / duration) * 100) : 0;
  const bufferedPct = duration > 0 ? Math.min(100, (buffered / duration) * 100) : 0;

  const ctrlBtn =
    'inline-flex items-center justify-center w-8 h-8 rounded-sm text-on-surface hover:bg-surface-container-high hover:text-secondary transition-colors disabled:opacity-40 disabled:cursor-not-allowed shrink-0';

  return (
    <div
      ref={rootRef}
      data-keyscope="video"
      tabIndex={0}
      onKeyDown={onKeyDown}
      aria-label={pick(lang, 'مشغل الفيديو', 'Video player')}
      className={`relative flex flex-col rounded-sm border border-outline bg-black overflow-hidden focus:outline-none ${shellFs}`}
    >
      {/* Video surface */}
      <div
        className={`relative bg-black flex items-center justify-center overflow-hidden ${frameH}`}
        style={{ minHeight: compact ? 180 : 240 }}
        onDoubleClick={enterFullscreen}
      >
        <video
          ref={videoRef}
          key={src}
          src={src}
          poster={posterSrc ?? undefined}
          preload="metadata"
          playsInline
          className="w-full h-full max-h-full object-contain bg-black"
          onClick={(e) => {
            e.stopPropagation();
            rootRef.current?.focus();
            togglePlay();
          }}
          onPlay={() => {
            setPlaying(true);
            setMediaError(null);
          }}
          onPause={() => setPlaying(false)}
          onEnded={() => setPlaying(false)}
          onTimeUpdate={(e) => setCurrent(e.currentTarget.currentTime)}
          onDurationChange={(e) => {
            const d = e.currentTarget.duration;
            setDuration(Number.isFinite(d) ? d : 0);
          }}
          onLoadedMetadata={(e) => {
            const v = e.currentTarget;
            const d = v.duration;
            setDuration(Number.isFinite(d) ? d : 0);
            v.volume = volume;
            v.muted = muted;
            v.playbackRate = rate;
          }}
          onProgress={(e) => {
            const v = e.currentTarget;
            if (v.buffered.length > 0) setBuffered(v.buffered.end(v.buffered.length - 1));
          }}
          onError={() => {
            const v = videoRef.current;
            const code = v?.error?.code ?? 0;
            setMediaError(
              code === 4
                ? pick(lang, 'صيغة الفيديو غير مدعومة في WebView2 — افتحه في المشغل الخارجي.', 'Unsupported video format in WebView2 — open it in the external player.')
                : pick(lang, 'تعذّر بث الفيديو عبر rasd-media.', 'Could not stream the video via rasd-media.'),
            );
          }}
        />

        {!playing && !mediaError ? (
          <button
            type="button"
            aria-label={pick(lang, 'تشغيل', 'Play')}
            className="absolute inline-flex items-center justify-center w-14 h-14 rounded-full bg-black/60 border border-secondary text-secondary hover:bg-secondary hover:text-on-secondary transition-colors"
            onClick={(e) => {
              e.stopPropagation();
              rootRef.current?.focus();
              togglePlay();
            }}
          >
            <Icon name="play_arrow" filled className="text-[36px]" />
          </button>
        ) : null}

        {mediaError ? (
          <div className="absolute inset-0 bg-black/85 flex flex-col items-center justify-center gap-gutter-sm px-gutter-lg text-center">
            <Icon name="error" className="text-3xl text-error" />
            <span className="font-body text-body-md text-on-surface">{mediaError}</span>
            <button
              type="button"
              className="inline-flex items-center gap-gutter-xs px-gutter-md py-1 rounded bg-surface-container border border-secondary text-on-surface hover:bg-surface-container-high font-label text-label-md transition-colors"
              onClick={(e) => {
                e.stopPropagation();
                openExternal();
              }}
            >
              <Icon name="open_in_new" className="text-label-lg text-secondary" />
              {pick(lang, 'فتح في المشغل الخارجي', 'Open in External Player')}
            </button>
          </div>
        ) : null}

        {hint ? (
          <span className="absolute top-2 inset-x-0 mx-auto w-fit px-2 py-0.5 rounded-sm bg-black/75 border border-outline text-on-surface font-mono text-mono-sm pointer-events-none">
            {hint}
          </span>
        ) : null}
      </div>

      {/* Control bar */}
      <div className="flex flex-col gap-0.5 px-gutter-sm py-1 bg-surface-container border-t border-outline shrink-0">
        {/* Scrubber */}
        <div className="relative h-4 flex items-center">
          <div className="absolute inset-x-0 h-1.5 rounded-full bg-surface-container-highest overflow-hidden pointer-events-none">
            <div className="absolute inset-y-0 start-0 bg-secondary/40" style={{ width: `${bufferedPct}%` }} />
            <div className="absolute inset-y-0 start-0 bg-primary" style={{ width: `${progressPct}%` }} />
          </div>
          <input
            type="range"
            min={0}
            max={duration > 0 ? duration : 0}
            step={0.1}
            value={Math.min(current, duration || 0)}
            onChange={(e) => seekTo(Number(e.target.value))}
            aria-label={pick(lang, 'شريط التقدم', 'Seek')}
            className="relative w-full h-4 appearance-none bg-transparent cursor-pointer [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:w-3 [&::-webkit-slider-thumb]:h-3 [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:bg-primary [&::-webkit-slider-thumb]:border [&::-webkit-slider-thumb]:border-surface [&::-webkit-slider-runnable-track]:bg-transparent"
            dir="ltr"
          />
        </div>

        <div className="flex flex-wrap items-center justify-between gap-gutter-xs">
          <div className="flex items-center gap-0.5">
            <button
              type="button"
              className={ctrlBtn}
              title={pick(lang, 'تشغيل / إيقاف (Space)', 'Play / Pause (Space)')}
              aria-label={playing ? pick(lang, 'إيقاف مؤقت', 'Pause') : pick(lang, 'تشغيل', 'Play')}
              onClick={togglePlay}
            >
              <Icon name={playing ? 'pause' : 'play_arrow'} filled className="text-title-md" />
            </button>
            <button
              type="button"
              className={`${ctrlBtn} w-auto px-1 gap-0.5 font-mono text-[11px]`}
              title={pick(lang, 'رجوع 10 ثوانٍ (J)', 'Back 10s (J)')}
              onClick={() => seekBy(-10)}
            >
              <Icon name="replay_10" className="text-title-md" />
            </button>
            <button
              type="button"
              className={`${ctrlBtn} w-auto px-1 gap-0.5 font-mono text-[11px]`}
              title={pick(lang, 'تقدّم 10 ثوانٍ (L)', 'Forward 10s (L)')}
              onClick={() => seekBy(10)}
            >
              <Icon name="forward_10" className="text-title-md" />
            </button>
            <span className="font-mono text-mono-sm text-on-surface tnum px-1" dir="ltr">
              {formatTime(current)} / {formatTime(duration)}
            </span>
          </div>

          <div className="flex items-center gap-0.5">
            <button
              type="button"
              className={ctrlBtn}
              title={muted ? pick(lang, 'إلغاء الكتم (M)', 'Unmute (M)') : pick(lang, 'كتم الصوت (M)', 'Mute (M)')}
              aria-label={muted ? pick(lang, 'إلغاء الكتم', 'Unmute') : pick(lang, 'كتم الصوت', 'Mute')}
              aria-pressed={muted}
              onClick={toggleMute}
            >
              <Icon
                name={muted || volume === 0 ? 'volume_off' : volume < 0.5 ? 'volume_down' : 'volume_up'}
                className="text-title-md"
              />
            </button>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={muted ? 0 : volume}
              onChange={(e) => {
                const next = Number(e.target.value);
                setVolume(next);
                setMuted(next === 0);
                const v = videoRef.current;
                if (v) {
                  v.volume = next;
                  v.muted = next === 0;
                }
              }}
              aria-label={pick(lang, 'مستوى الصوت', 'Volume')}
              className="w-16 h-4 appearance-none bg-transparent cursor-pointer [&::-webkit-slider-thumb]:appearance-none [&::-webkit-slider-thumb]:w-2.5 [&::-webkit-slider-thumb]:h-2.5 [&::-webkit-slider-thumb]:rounded-full [&::-webkit-slider-thumb]:bg-secondary [&::-webkit-slider-runnable-track]:h-1 [&::-webkit-slider-runnable-track]:rounded-full [&::-webkit-slider-runnable-track]:bg-surface-container-highest"
              dir="ltr"
            />
            <button
              type="button"
              className={`${ctrlBtn} w-auto px-1.5 font-mono text-mono-sm`}
              title={pick(lang, 'سرعة التشغيل (R)', 'Playback speed (R)')}
              onClick={cycleRate}
            >
              {rate}x
            </button>
            <button
              type="button"
              className={ctrlBtn}
              title={isFs ? pick(lang, 'إنهاء ملء الشاشة (Esc)', 'Exit fullscreen (Esc)') : pick(lang, 'ملء الشاشة (F / F11)', 'Fullscreen (F / F11)')}
              aria-label={pick(lang, 'ملء الشاشة', 'Fullscreen')}
              onClick={enterFullscreen}
            >
              <Icon name={isFs ? 'fullscreen_exit' : 'fullscreen'} className="text-title-md" />
            </button>
            <button
              type="button"
              className={ctrlBtn}
              title={pick(lang, 'فتح في المشغل الخارجي', 'Open in external player')}
              aria-label={pick(lang, 'فتح في المشغل الخارجي', 'Open in external player')}
              onClick={openExternal}
            >
              <Icon name="open_in_new" className="text-title-md" />
            </button>
          </div>
        </div>
        <div className="flex items-center justify-between gap-gutter-sm font-mono text-[10px] text-on-surface-variant">
          <span className="truncate" dir="ltr">
            {info.fileName} · {info.mime} · {formatBytes(info.size)}
          </span>
          <span className="hidden sm:inline shrink-0" dir="ltr">
            SPACE · ←/→ 5s · J/L 10s · ↑/↓ VOL · M · R · F
          </span>
        </div>
      </div>
    </div>
  );
}
