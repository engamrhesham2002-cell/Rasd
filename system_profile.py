# Rasd - مدير الموارد الذكي (قراءة مواصفات الجهاز والرامات وحالة البطارية والشاحن)
import ctypes
import gc
import os
import time


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ('dwLength', ctypes.c_ulong),
        ('dwMemoryLoad', ctypes.c_ulong),
        ('ullTotalPhys', ctypes.c_ulonglong),
        ('ullAvailPhys', ctypes.c_ulonglong),
        ('ullTotalPageFile', ctypes.c_ulonglong),
        ('ullAvailPageFile', ctypes.c_ulonglong),
        ('ullTotalVirtual', ctypes.c_ulonglong),
        ('ullAvailVirtual', ctypes.c_ulonglong),
        ('sullAvailExtendedVirtual', ctypes.c_ulonglong),
    ]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ('ACLineStatus', ctypes.c_byte),
        ('BatteryFlag', ctypes.c_byte),
        ('BatteryLifePercent', ctypes.c_byte),
        ('SystemStatusFlag', ctypes.c_byte),
        ('BatteryLifeTime', ctypes.c_ulong),
        ('BatteryFullLifeTime', ctypes.c_ulong),
    ]


_CACHE = {'ts': 0.0, 'snap': None}
_CPU_PREV = {'idle': None, 'kernel': None, 'user': None, 'pct': 0}


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ('cbSize', ctypes.c_uint),
        ('dwTime', ctypes.c_ulong),
    ]


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ('dwLowDateTime', ctypes.c_ulong),
        ('dwHighDateTime', ctypes.c_ulong),
    ]


def _filetime_to_int(ft):
    return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)


def get_user_input_idle_seconds():
    """يعيد عدد الثواني منذ آخر حركة ماوس أو لوحة مفاتيح على مستوى نظام ويندوز بالكامل."""
    if os.name != 'nt':
        return 999.0
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return 999.0
        now_ms = int(ctypes.windll.kernel32.GetTickCount64()) & 0xFFFFFFFF
        idle_ms = (now_ms - int(lii.dwTime)) & 0xFFFFFFFF
        return max(0.0, idle_ms / 1000.0)
    except Exception:
        return 999.0


def get_system_cpu_load_pct():
    """يقيس نسبة استهلاك المعالج الكلية على ويندوز بأقل تكلفة ممكنة (بدون أي مكتبات خارجية)."""
    if os.name != 'nt':
        return 0
    try:
        idle_ft, kernel_ft, user_ft = _FILETIME(), _FILETIME(), _FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle_ft), ctypes.byref(kernel_ft), ctypes.byref(user_ft)):
            return int(_CPU_PREV.get('pct', 0))
        idle = _filetime_to_int(idle_ft)
        kernel = _filetime_to_int(kernel_ft)
        user = _filetime_to_int(user_ft)
        prev_idle = _CPU_PREV['idle']
        prev_kernel = _CPU_PREV['kernel']
        prev_user = _CPU_PREV['user']
        _CPU_PREV['idle'] = idle
        _CPU_PREV['kernel'] = kernel
        _CPU_PREV['user'] = user
        if prev_idle is None:
            return 0
        d_idle = max(0, idle - prev_idle)
        d_total = max(0, (kernel - prev_kernel) + (user - prev_user))
        if d_total <= 0:
            return int(_CPU_PREV.get('pct', 0))
        pct = max(0, min(100, int(round((1.0 - (d_idle / float(d_total))) * 100.0))))
        _CPU_PREV['pct'] = pct
        return pct
    except Exception:
        return int(_CPU_PREV.get('pct', 0))


def get_system_snapshot(force=False):
    """يعيد لقطة خفيفة لمواصفات الجهاز الحالية: الرامات المتاحة والكلية، الأنوية، المعالج، وحالة البطارية/الشاحن."""
    now = time.monotonic()
    if not force and _CACHE['snap'] is not None and (now - _CACHE['ts']) < 4.0:
        return dict(_CACHE['snap'])

    total_ram_gb = 8.0
    avail_ram_gb = 4.0
    mem_load_pct = 50
    on_battery = False
    battery_pct = 100
    battery_saver = False
    cpu_count = max(1, int(os.cpu_count() or 2))
    cpu_load_pct = get_system_cpu_load_pct()

    if os.name == 'nt':
        try:
            ms = _MEMORYSTATUSEX()
            ms.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                total_ram_gb = round(ms.ullTotalPhys / (1024 ** 3), 2)
                avail_ram_gb = round(ms.ullAvailPhys / (1024 ** 3), 2)
                mem_load_pct = int(ms.dwMemoryLoad)
        except Exception:
            pass
        try:
            ps = _SYSTEM_POWER_STATUS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(ps)):
                # ACLineStatus: 0 = Off-line (Battery), 1 = On-line (AC), 255 = Unknown
                # BatteryFlag: 128 = No system battery (Desktop)
                has_battery = (ps.BatteryFlag != 128 and ps.BatteryFlag != -1)
                if has_battery and ps.ACLineStatus == 0:
                    on_battery = True
                if 0 <= ps.BatteryLifePercent <= 100:
                    battery_pct = int(ps.BatteryLifePercent)
                battery_saver = bool(ps.SystemStatusFlag & 1)
        except Exception:
            pass

    snap = {
        'total_ram_gb': total_ram_gb,
        'avail_ram_gb': avail_ram_gb,
        'mem_load_pct': mem_load_pct,
        'cpu_count': cpu_count,
        'cpu_load_pct': cpu_load_pct,
        'on_battery': on_battery,
        'battery_pct': battery_pct,
        'battery_saver': battery_saver,
    }
    _CACHE['ts'] = now
    _CACHE['snap'] = snap
    return dict(snap)


def compute_resource_policy(snap=None):
    """يحسب سياسة تقسيم الموارد بين واجهة المستخدم والعمليات الخلفية حسب الرامات والمعالج والبطارية."""
    s = snap if snap is not None else get_system_snapshot()
    total_gb = float(s.get('total_ram_gb', 8.0))
    avail_gb = float(s.get('avail_ram_gb', 4.0))
    mem_load = int(s.get('mem_load_pct', 50))
    cpus = int(s.get('cpu_count', 2))
    cpu_load = int(s.get('cpu_load_pct', 0))
    on_battery = bool(s.get('on_battery', False))
    bat_pct = int(s.get('battery_pct', 100))
    bat_saver = bool(s.get('battery_saver', False))

    # ضغط ذاكرة مرتفع أو معالج مشغول أو بطارية منخفضة جدًا -> إيقاف التحضير الخلفي مؤقتًا بالكامل لحماية سلاسة المستخدم
    low_headroom = (avail_gb < 2.2) or (mem_load >= 84)
    cpu_busy = cpu_load >= 72
    critical_battery = on_battery and (bat_saver or bat_pct < 20)

    if total_gb <= 8.5 or cpus <= 4 or avail_gb < 2.8:
        hw_tier = 'low'
    elif total_gb >= 15.5 and cpus >= 8 and avail_gb >= 4.5:
        hw_tier = 'high'
    else:
        hw_tier = 'medium'

    if on_battery or hw_tier == 'low':
        mode = 'eco'
    elif hw_tier == 'high':
        mode = 'performance'
    else:
        mode = 'balanced'

    if low_headroom or critical_battery or cpu_busy:
        prewarm_enabled = False
    else:
        prewarm_enabled = True

    if mode == 'eco':
        prewarm_max_bytes = 15 * 1024 * 1024
        prewarm_between_sleep_s = 6.0 if on_battery else 4.0
        prewarm_user_idle_s = 12.0 if on_battery else 10.0
        prewarm_cycle_sleep_s = 75.0 if on_battery else 60.0
        user_idle_min_s = 8.0 if on_battery else 6.0
        bg_priority_class = 0x00000040  # IDLE_PRIORITY_CLASS
        cad_overscan_px = 96
        watch_debounce_s = 2.5
    elif mode == 'balanced':
        prewarm_max_bytes = 25 * 1024 * 1024
        prewarm_between_sleep_s = 2.5
        prewarm_user_idle_s = 8.0
        prewarm_cycle_sleep_s = 45.0
        user_idle_min_s = 4.0
        bg_priority_class = 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS
        cad_overscan_px = 160
        watch_debounce_s = 1.5
    else:  # performance
        prewarm_max_bytes = 35 * 1024 * 1024
        prewarm_between_sleep_s = 1.5
        prewarm_user_idle_s = 6.0
        prewarm_cycle_sleep_s = 35.0
        user_idle_min_s = 2.5
        bg_priority_class = 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS
        cad_overscan_px = 200
        watch_debounce_s = 1.2

    return {
        'mode': mode,
        'hw_tier': hw_tier,
        'on_battery': on_battery,
        'battery_pct': bat_pct,
        'battery_saver': bat_saver,
        'low_headroom': low_headroom,
        'cpu_busy': cpu_busy,
        'prewarm_enabled': prewarm_enabled,
        'prewarm_max_bytes': prewarm_max_bytes,
        'prewarm_between_sleep_s': prewarm_between_sleep_s,
        'prewarm_user_idle_s': prewarm_user_idle_s,
        'prewarm_cycle_sleep_s': prewarm_cycle_sleep_s,
        'user_idle_min_s': user_idle_min_s,
        'bg_priority_class': bg_priority_class,
        'cad_overscan_px': cad_overscan_px,
        'watch_debounce_s': watch_debounce_s,
        'snapshot': s,
    }


def reclaim_memory_now():
    """يحرر الذاكرة غير المستخدمة فورًا بعد إغلاق نوافذ CAD الثقيلة ويقلص Working Set على ويندوز."""
    try:
        gc.collect()
    except Exception:
        pass
    if os.name == 'nt':
        try:
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetProcessWorkingSetSize(handle, ctypes.c_size_t(-1), ctypes.c_size_t(-1))
        except Exception:
            pass
