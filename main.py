# Rasd - ملف التشغيل الرئيسي (يدعم أيضًا عامل التحضير الخلفي --prewarm-cad بدون تجميد الواجهة)
import sys
import threading
from pathlib import Path


def _run_cad_prewarm_cli(file_path, bg_mode='dark'):
    """يُجهّز كاش المعاينة الجانبية + كاش عارض CAD التفاعلي في عملية منفصلة خفيفة ثم يُغلق فورًا لتحرير الذاكرة."""
    p = Path(file_path)
    if not p.is_file():
        return 1
    try:
        from preview_render import PreviewRenderMixin, MAX_DWG_VECTOR_PREVIEW_BYTES
        import cad_engine as ce

        helper = PreviewRenderMixin()
        helper.cad_preview_bg = bg_mode
        ext = p.suffix.lower()
        cached_png = helper._cad_cache_path(p, bg_mode)
        fsize = p.stat().st_size

        # 1) الملفات الضخمة (> الحد التكيفي للرامات والبطارية): معاينة فورية خفيفة فقط في الخلفية
        try:
            import system_profile as sp
            bg_cap = min(MAX_DWG_VECTOR_PREVIEW_BYTES, int(sp.compute_resource_policy().get('prewarm_max_bytes', MAX_DWG_VECTOR_PREVIEW_BYTES)))
        except Exception:
            bg_cap = MAX_DWG_VECTOR_PREVIEW_BYTES
        if ext == '.dwg' and fsize > bg_cap:
            if not (cached_png and cached_png.is_file()):
                thumb = helper._fast_dwg_thumbnail(p)
                if thumb is not None and cached_png:
                    import os
                    from storage import sizefmt
                    framed = helper.frame_image(thumb, f'معاينة فورية للوحة ضخمة ({sizefmt(fsize)})')
                    tmp_png = cached_png.with_name(f'{cached_png.name}.part.{os.getpid()}.png')
                    framed.save(tmp_png, 'PNG')
                    os.replace(tmp_png, cached_png)
            return 0

        # 2) الملفات العادية والمتوسطة (<= 35 ميجا): تجهيز كاش العارض التفاعلي الكامل (Model + Paper Space) + المعاينة الجانبية معًا!
        if ext == '.dwg':
            dxf_path, conv_kind, _err = ce.convert_dwg_to_dxf_cached(p, low_priority=True)
            if not dxf_path:
                return 0
            doc = ce.load_cad_document(dxf_path, source_kind='dwg_dxf', converter_kind=conv_kind, use_cache=True, include_paperspace=True)
            title_tag = f'معاينة CAD هندسية ({conv_kind.upper()} · {{n}} طبقة)'
        elif ext == '.dxf':
            doc = ce.load_cad_document(p, source_kind='dxf', use_cache=True, include_paperspace=True)
            title_tag = 'معاينة CAD هندسية ({n} طبقة)'
        else:
            return 0

        if cached_png and not cached_png.is_file() and doc and doc.layout_order:
            import os
            ldata = doc.layouts[doc.layout_order[0]]
            vis = {k for k, v in ldata.layers.items() if v.get('on', True)} or set(ldata.layers.keys())
            center, zoom = ce.fit_zoom_and_center(ldata.extents, 840, 620)
            raw_im = ce.render_cad_viewport(ldata, 840, 620, center, zoom, visible_layers=vis, bg_mode=bg_mode)
            framed = helper.frame_image(raw_im, title_tag.format(n=len(ldata.layers)))
            tmp_png = cached_png.with_name(f'{cached_png.name}.part.{os.getpid()}.png')
            framed.save(tmp_png, 'PNG')
            os.replace(tmp_png, cached_png)
        return 0
    except Exception:
        return 1


def _run_prepare_cad_geom_cli(file_path):
    """يُجهّز كاش العارض التفاعلي (.dxf + .pkl) في عملية منفصلة (Zero-GIL) حتى لا تتأثر واجهة رصد."""
    p = Path(file_path)
    if not p.is_file():
        return 1
    try:
        import cad_engine as ce
        ext = p.suffix.lower()
        ps_limit = 45 * 1024 * 1024
        if ext == '.dxf':
            inc_ps = p.stat().st_size <= ps_limit
            ce.load_cad_document(p, source_kind='dxf', use_cache=True, include_paperspace=inc_ps)
            return 0
        if ext == '.dwg':
            dxf_path, conv_kind, _err = ce.convert_dwg_to_dxf_cached(p)
            if not dxf_path:
                return 2
            inc_ps = dxf_path.stat().st_size <= ps_limit
            ce.load_cad_document(dxf_path, source_kind='dwg_dxf', converter_kind=conv_kind, use_cache=True, include_paperspace=inc_ps)
            return 0
        return 0
    except Exception:
        return 1


if __name__ == '__main__':
    if len(sys.argv) >= 3 and sys.argv[1] == '--prewarm-cad':
        bg = sys.argv[3] if len(sys.argv) >= 4 else 'dark'
        sys.exit(_run_cad_prewarm_cli(sys.argv[2], bg_mode=bg))
    if len(sys.argv) >= 3 and sys.argv[1] == '--prepare-cad-geom':
        sys.exit(_run_prepare_cad_geom_cli(sys.argv[2]))

    from rasd_app import App
    from update_utils import launch_pending_update_at_start
    from perf import configure as configure_perf
    from storage import APP_DATA_DIR, cleanup_history, cleanup_orphans

    configure_perf(APP_DATA_DIR / 'rasd.log')
    if not launch_pending_update_at_start():
        threading.Thread(target=cleanup_history, daemon=True).start()
        threading.Thread(target=cleanup_orphans, daemon=True).start()
        App().mainloop()
