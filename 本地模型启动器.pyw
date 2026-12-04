import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import subprocess
import threading
import queue
import os
import json
import time
import webbrowser
import socket
import ctypes
from ctypes import wintypes

# ====== Windows ctypes 结构体定义 (用于高性能无子进程系统监控) ======
class _FILETIME(ctypes.Structure):
    _fields_ = [('dwLowDateTime', ctypes.c_ulong), ('dwHighDateTime', ctypes.c_ulong)]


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
        ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
    ]


class _NVMLMemory(ctypes.Structure):
    _fields_ = [('total', ctypes.c_ulonglong), ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]


class _NVMLUtilization(ctypes.Structure):
    _fields_ = [('gpu', ctypes.c_uint), ('memory', ctypes.c_uint)]


class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
    _fields_ = [('CStatus', wintypes.DWORD), ('doubleValue', ctypes.c_double)]


class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
    _fields_ = [('szName', wintypes.LPWSTR), ('FmtValue', _PDH_FMT_COUNTERVALUE)]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", wintypes.BYTE * 8),
    ]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _DXGI_ADAPTER_DESC1(ctypes.Structure):
    _fields_ = [
        ("Description", wintypes.WCHAR * 128),
        ("VendorId", wintypes.UINT),
        ("DeviceId", wintypes.UINT),
        ("SubSysId", wintypes.UINT),
        ("Revision", wintypes.UINT),
        ("DedicatedVideoMemory", ctypes.c_size_t),
        ("DedicatedSystemMemory", ctypes.c_size_t),
        ("SharedSystemMemory", ctypes.c_size_t),
        ("AdapterLuid", _LUID),
        ("Flags", wintypes.UINT),
    ]


# ====== 枚举字段单一数据源: key -> (合法选项元组, 默认值) ======
_KV_TYPES = ("f16", "q8_0", "bf16", "q4_0", "q4_1", "q5_0", "q5_1", "iq4_nl", "f32")
_ENUM_OPTIONS = {
    "reasoning":        (("auto", "on", "off"), "auto"),
    "reasoning_format": (("auto", "none", "deepseek", "deepseek-legacy"), "auto"),
    "reasoning_effort": (("default", "minimal", "low", "medium", "high", "xhigh", "max"), "default"),
    "fa":               (("auto", "on", "off"), "auto"),
    "lazy_mode":        (("", "auto", "on", "off"), ""),
    "load_mode":        (("", "auto", "none", "mmap", "mlock", "mmap+mlock", "dio"), ""),
    "ctk":              (_KV_TYPES, "f16"),
    "ctv":              (_KV_TYPES, "f16"),
    "spec_type":        (
        ("", "draft-simple", "draft-mtp", "draft-eagle3", "draft-dflash",
         "draft-dspark", "ngram-simple", "ngram-mod", "ngram-cache",
         "ngram-map-k", "ngram-map-k4v"),
        "",
    ),
}


def _to_bool(val):
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _resolve_initial_dir(*paths):
    """按优先级从候选文件/目录路径中推断存在的初始目录。"""
    for p in paths:
        p = (p or "").strip()
        if not p:
            continue
        if os.path.isdir(p):
            return p
        if os.path.isfile(p):
            return os.path.dirname(p)
        parent = os.path.dirname(p)
        if parent and os.path.isdir(parent):
            return parent
    return None


class SystemMonitor:
    """纯 ctypes 底层系统监控（CPU / RAM / N卡 NVML / A卡与核显 DXGI+PDH），0 子进程开销。"""

    def __init__(self):
        self._prev_cpu_times = None
        self._nvml = None
        self._gpu_list = []
        self._pdh = None
        self._pdh_query = None
        self._pdh_eng_counter = None
        self._pdh_mem_counter = None

        if os.name == 'nt':
            self._init_gpus()

    @property
    def gpu_names(self):
        return [g['name'] for g in self._gpu_list]

    def _init_gpus(self):
        nvml_gpus = self._probe_nvml()
        dxgi_gpus = self._probe_dxgi()

        # 若存在独立显存 >= 1GB 的独显，过滤掉共享显存极小的核显
        if any(g['total_vram_gb'] >= 1.0 for g in dxgi_gpus):
            dxgi_gpus = [g for g in dxgi_gpus if g['total_vram_gb'] >= 1.0]

        if nvml_gpus:
            self._gpu_list = nvml_gpus + [g for g in dxgi_gpus if g['vendor_id'] != 0x10DE]
        else:
            self._gpu_list = dxgi_gpus

        if any(g['type'] == 'pdh' for g in self._gpu_list):
            self._init_pdh()

    def _probe_nvml(self):
        gpus = []
        nvml = None
        inited = False
        try:
            nvml = ctypes.CDLL('nvml.dll')
            if nvml.nvmlInit() != 0:
                return []
            inited = True
            count = ctypes.c_uint()
            nvml.nvmlDeviceGetCount_v2(ctypes.byref(count))
            for i in range(count.value):
                handle = ctypes.c_void_p()
                nvml.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(handle))
                name_buf = ctypes.create_string_buffer(64)
                nvml.nvmlDeviceGetName(handle, name_buf, 64)
                raw = name_buf.value.decode('utf-8', errors='ignore')
                short = (
                    raw.replace('NVIDIA GeForce ', '')
                    .replace('NVIDIA ', '')
                    .replace('(R)', '')
                    .replace('(TM)', '')
                    .strip()
                )
                gpus.append({'type': 'nvml', 'name': short, 'handle': handle, 'vendor_id': 0x10DE})
            self._nvml = nvml
            return gpus
        except Exception:
            if inited and nvml is not None:
                try:
                    nvml.nvmlShutdown()
                except Exception:
                    pass
            self._nvml = None
            return []

    def _probe_dxgi(self):
        gpus = []
        try:
            dxgi = ctypes.windll.dxgi
            iid = _GUID(
                0x770aae78, 0xf26f, 0x4dba,
                (wintypes.BYTE * 8)(0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87),
            )
            p_factory = ctypes.c_void_p()
            if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(p_factory)) != 0:
                return []
            f_vtbl = ctypes.cast(p_factory, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            enum_adapters = ctypes.WINFUNCTYPE(
                wintypes.HRESULT, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p)
            )(f_vtbl[12])
            release_fn = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)

            idx = 0
            while True:
                p_adapter = ctypes.c_void_p()
                if enum_adapters(p_factory, idx, ctypes.byref(p_adapter)) != 0:
                    break
                a_vtbl = ctypes.cast(p_adapter, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                get_desc = ctypes.WINFUNCTYPE(
                    wintypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(_DXGI_ADAPTER_DESC1)
                )(a_vtbl[10])
                desc = _DXGI_ADAPTER_DESC1()
                if get_desc(p_adapter, ctypes.byref(desc)) == 0:
                    # 过滤软件适配器 (DXGI_ADAPTER_FLAG_SOFTWARE = 2) 与显存为 0 的设备
                    if not (desc.Flags & 2) and desc.DedicatedVideoMemory > 0:
                        luid_str = f"0x{desc.AdapterLuid.HighPart:08x}_0x{desc.AdapterLuid.LowPart:08x}".lower()
                        clean_name = (
                            desc.Description.replace('(TM)', '')
                            .replace('(R)', '')
                            .replace('AMD Radeon ', '')
                            .replace('Radeon ', '')
                            .replace('NVIDIA GeForce ', '')
                            .replace('NVIDIA ', '')
                            .replace('Intel Arc ', 'Arc ')
                            .replace('Intel ', '')
                            .replace(' Graphics', '')
                            .strip()
                        )
                        gpus.append({
                            'type': 'pdh',
                            'name': clean_name,
                            'vendor_id': desc.VendorId,
                            'total_vram_gb': desc.DedicatedVideoMemory / (1024 ** 3),
                            'luid_str': luid_str,
                        })
                release_fn(a_vtbl[2])(p_adapter)
                idx += 1
            release_fn(f_vtbl[2])(p_factory)
        except Exception:
            return []
        return gpus

    def _init_pdh(self):
        h_query = ctypes.c_void_p()
        try:
            pdh = ctypes.windll.pdh
            if pdh.PdhOpenQueryW(None, 0, ctypes.byref(h_query)) == 0:
                h_eng = ctypes.c_void_p()
                h_mem = ctypes.c_void_p()
                res_eng = pdh.PdhAddEnglishCounterW(
                    h_query, r"\GPU Engine(*)\Utilization Percentage", 0, ctypes.byref(h_eng)
                )
                res_mem = pdh.PdhAddEnglishCounterW(
                    h_query, r"\GPU Adapter Memory(*)\Dedicated Usage", 0, ctypes.byref(h_mem)
                )
                if res_eng == 0 and res_mem == 0:
                    self._pdh = pdh
                    self._pdh_query = h_query
                    self._pdh_eng_counter = h_eng
                    self._pdh_mem_counter = h_mem
                    h_query = ctypes.c_void_p()  # 所有权转移至实例
                    self._pdh.PdhCollectQueryData(self._pdh_query)
        except Exception:
            pass
        finally:
            if h_query.value:
                try:
                    ctypes.windll.pdh.PdhCloseQuery(h_query)
                except Exception:
                    pass
            if not self._pdh_query:
                self._pdh = None

    def _read_pdh_array(self, counter):
        """读取 PDH 格式化计数器数组，返回 [(name_lower, value), ...]。"""
        if not (self._pdh and counter):
            return []
        dw_buf = wintypes.DWORD(0)
        dw_cnt = wintypes.DWORD(0)
        self._pdh.PdhGetFormattedCounterArrayW(
            counter, 0x00000200, ctypes.byref(dw_buf), ctypes.byref(dw_cnt), None
        )
        if dw_buf.value == 0 or dw_cnt.value == 0:
            return []
        buf = (ctypes.c_byte * dw_buf.value)()
        status = self._pdh.PdhGetFormattedCounterArrayW(
            counter, 0x00000200, ctypes.byref(dw_buf), ctypes.byref(dw_cnt), buf
        )
        if status != 0:
            return []
        items = ctypes.cast(buf, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
        result = []
        for i in range(dw_cnt.value):
            it = items[i]
            if it.szName:
                result.append((it.szName.lower(), it.FmtValue.doubleValue))
        return result

    def _get_cpu_pct(self):
        if os.name != 'nt':
            return None
        try:
            idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
            ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
            i_val = (idle.dwHighDateTime << 32) | idle.dwLowDateTime
            k_val = (kernel.dwHighDateTime << 32) | kernel.dwLowDateTime
            u_val = (user.dwHighDateTime << 32) | user.dwLowDateTime
            pct = None
            if self._prev_cpu_times:
                prev_i, prev_k, prev_u = self._prev_cpu_times
                total_sys = (k_val - prev_k) + (u_val - prev_u)
                if total_sys > 0:
                    pct = max(0.0, min(100.0, ((total_sys - (i_val - prev_i)) / total_sys) * 100.0))
                else:
                    pct = 0.0
            self._prev_cpu_times = (i_val, k_val, u_val)
            return pct
        except Exception:
            return None

    def _get_ram_info(self):
        if os.name != 'nt':
            return None
        try:
            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            total_gb = stat.ullTotalPhys / (1024 ** 3)
            used_gb = (stat.ullTotalPhys - stat.ullAvailPhys) / (1024 ** 3)
            return used_gb, total_gb, stat.dwMemoryLoad
        except Exception:
            return None

    def sample(self):
        """采样一次 CPU、RAM 与所有 GPU 指标。"""
        cpu_pct = self._get_cpu_pct()
        ram_info = self._get_ram_info()
        gpus_stats = []

        if self._gpu_list:
            pdh_mem_map = {}
            pdh_eng_map = {}
            pdh_luids = [g['luid_str'] for g in self._gpu_list if g['type'] == 'pdh']
            if pdh_luids and self._pdh and self._pdh_query:
                try:
                    self._pdh.PdhCollectQueryData(self._pdh_query)
                    for name_low, val in self._read_pdh_array(self._pdh_mem_counter):
                        for luid in pdh_luids:
                            if luid in name_low:
                                pdh_mem_map[luid] = val
                    for name_low, val in self._read_pdh_array(self._pdh_eng_counter):
                        if 'engtype_3d' in name_low or 'engtype_compute' in name_low:
                            for luid in pdh_luids:
                                if luid in name_low:
                                    pdh_eng_map[luid] = pdh_eng_map.get(luid, 0.0) + val
                except Exception:
                    pass

            for idx, g in enumerate(self._gpu_list):
                try:
                    name = g.get('name', f'GPU {idx}')
                    gpu_pct = 0.0
                    used_gb = 0.0
                    total_gb = g.get('total_vram_gb', 0.0)

                    if g['type'] == 'nvml' and self._nvml:
                        mem = _NVMLMemory()
                        util = _NVMLUtilization()
                        self._nvml.nvmlDeviceGetMemoryInfo(g['handle'], ctypes.byref(mem))
                        self._nvml.nvmlDeviceGetUtilizationRates(g['handle'], ctypes.byref(util))
                        used_gb = mem.used / (1024 ** 3)
                        total_gb = mem.total / (1024 ** 3)
                        gpu_pct = float(util.gpu)
                    elif g['type'] == 'pdh':
                        luid = g['luid_str']
                        used_gb = pdh_mem_map.get(luid, 0.0) / (1024 ** 3)
                        gpu_pct = min(100.0, pdh_eng_map.get(luid, 0.0))

                    vram_pct = (used_gb / total_gb * 100.0) if total_gb > 0 else 0.0
                    gpus_stats.append((idx, name, gpu_pct, used_gb, total_gb, vram_pct))
                except Exception:
                    pass

        return cpu_pct, ram_info, gpus_stats

    def close(self):
        if self._nvml:
            try:
                self._nvml.nvmlShutdown()
            except Exception:
                pass
            self._nvml = None
        if self._pdh_query and self._pdh:
            try:
                self._pdh.PdhCloseQuery(self._pdh_query)
            except Exception:
                pass
            self._pdh_query = None
            self._pdh = None


class LlamaLauncherApp:
    _LABEL_WIDTH = 34
    _BROWSE_BTN_WIDTH = 9

    def __init__(self, root):
        self.root = root
        self.root.title("llama.cpp 启动器")

        # 窗口自适应与居中逻辑 (默认 1134x860，左右等宽且为右侧按钮栏保留舒适边距，小屏幕下自适应)
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        window_width = min(1134, max(980, screen_width - 80))
        window_height = min(860, max(660, screen_height - 100))
        x = max(0, (screen_width - window_width) // 2)
        y = max(0, (screen_height - window_height) // 2)
        self.root.geometry(f"{window_width}x{window_height}+{x}+{y}")
        self.root.minsize(min(1134, max(980, screen_width - 40)), min(620, max(500, screen_height - 60)))

        self._running = False
        self._server_ready = False
        self._current_proc = None
        self._external_running = False
        self._is_destroyed = False
        self.vars = {}      # 统一管理所有输入变量
        self._defaults = {} # 同步记录所有字段默认值，切换配置时用于重置
        self._log_queue = queue.Queue()

        self.current_config_file = "llama_config.json"
        self.monitor = SystemMonitor()

        self.setup_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.load_settings()

        # 异步探测端口上是否已有服务器在运行（避免阻塞窗口显示）
        self.root.after(300, self.check_existing_server)
        # 启动日志批量刷新循环与系统资源监控循环
        self.root.after(60, self._flush_log_queue)
        self.root.after(200, self._update_sys_stats)

    def _get_str(self, key, default=""):
        var = self.vars.get(key)
        if var is None:
            return default
        val = var.get()
        return val.strip() if isinstance(val, str) else default

    def setup_ui(self):
        # 禁用 Combobox 的默认滚轮事件，防止误触
        self.root.unbind_class("TCombobox", "<MouseWheel>")
        self.root.unbind_class("TCombobox", "<Button-4>")
        self.root.unbind_class("TCombobox", "<Button-5>")

        self.main_container = ttk.Frame(self.root)
        self.main_container.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.main_container.columnconfigure(0, weight=1, uniform="ratio_lock")
        self.main_container.columnconfigure(1, weight=1, uniform="ratio_lock")
        self.main_container.rowconfigure(0, weight=1)

        # ====== 左侧：参数设置区 ======
        self.left_frame_container = ttk.Frame(self.main_container)
        self.left_frame_container.grid(row=0, column=0, sticky="nsew", padx=(0, 2))

        self.canvas = tk.Canvas(self.left_frame_container, highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(self.left_frame_container, orient="vertical", command=self.canvas.yview)

        self.left_frame_container.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._on_mousewheel))
        self.left_frame_container.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))
        self.left_frame_container.bind("<Button-4>", self._on_mousewheel)
        self.left_frame_container.bind("<Button-5>", self._on_mousewheel)

        self.left_frame = ttk.Frame(self.canvas)
        self.left_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas_window = self.canvas.create_window((0, 0), window=self.left_frame, anchor="nw")
        self.canvas.bind('<Configure>', lambda e: self.canvas.itemconfig(self.canvas_window, width=e.width))
        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.build_left_panel()

        # ====== 右侧：控制与日志区 ======
        self.right_frame = ttk.Frame(self.main_container)
        self.right_frame.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        self.build_right_panel()

    def _on_mousewheel(self, event):
        if event.num == 4 or (hasattr(event, 'delta') and event.delta > 0):
            self.canvas.yview_scroll(-3, "units")
        elif event.num == 5 or (hasattr(event, 'delta') and event.delta < 0):
            self.canvas.yview_scroll(3, "units")

    # ---- 统一控件生成，自动注册到 self.vars 与 self._defaults ----
    def _register_var(self, var_key, var, default_val):
        self.vars[var_key] = var
        self._defaults[var_key] = default_val
        return var

    def create_input_row(self, parent, label_text, default_val, var_key):
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, padx=5, pady=2)
        ttk.Label(frame, text=label_text, width=self._LABEL_WIDTH, anchor=tk.W).pack(side=tk.LEFT, padx=(0, 5))
        var = self._register_var(var_key, tk.StringVar(value=default_val), default_val)
        entry = ttk.Entry(frame, textvariable=var, width=16)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        return entry

    def create_combo_row(self, parent, label_text, values, default_val, var_key, readonly=False):
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, padx=5, pady=2)
        ttk.Label(frame, text=label_text, width=self._LABEL_WIDTH, anchor=tk.W).pack(side=tk.LEFT, padx=(0, 5))
        var = self._register_var(var_key, tk.StringVar(value=default_val), default_val)
        cb = ttk.Combobox(frame, textvariable=var, values=list(values), width=16,
                          state="readonly" if readonly else "normal")
        cb.pack(side=tk.LEFT, fill=tk.X, expand=True)
        return cb

    def create_enum_row(self, parent, label_text, var_key, readonly=True):
        values, default_val = _ENUM_OPTIONS[var_key]
        return self.create_combo_row(parent, label_text, values, default_val, var_key, readonly=readonly)

    def create_check_row(self, parent, label_text, default_val, var_key):
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, padx=5, pady=2)
        var = self._register_var(var_key, tk.BooleanVar(value=default_val), default_val)
        chk = ttk.Checkbutton(frame, text=label_text, variable=var)
        chk.pack(anchor=tk.W)
        return chk

    def create_file_row(self, parent, label_text, default_val, var_key,
                        filetypes=(("All files", "*.*"),), initial_var_key=None):
        """生成 文件路径 + 浏览按钮 的行；返回 (entry, browse_button)"""
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, padx=5, pady=2)
        ttk.Label(frame, text=label_text, width=self._LABEL_WIDTH, anchor=tk.W).pack(side=tk.LEFT, padx=(0, 5))
        var = self._register_var(var_key, tk.StringVar(value=default_val), default_val)

        entry = ttk.Entry(frame, textvariable=var, width=15)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        def browse_file():
            ref_path = self._get_str(initial_var_key) if initial_var_key else ""
            init_dir = _resolve_initial_dir(ref_path, var.get())
            kwargs = {"filetypes": filetypes}
            if init_dir:
                kwargs["initialdir"] = init_dir
            filepath = filedialog.askopenfilename(**kwargs)
            if filepath:
                var.set(filepath)
                if var_key == "model":
                    alias_var = self.vars.get("alias")
                    if alias_var and not alias_var.get().strip():
                        alias_var.set(os.path.splitext(os.path.basename(filepath))[0])

        btn = ttk.Button(frame, text="浏览...", command=browse_file, width=self._BROWSE_BTN_WIDTH)
        btn.pack(side=tk.LEFT)
        return entry, btn

    def create_dir_row(self, parent, label_text, default_val, var_key):
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, padx=5, pady=2)
        ttk.Label(frame, text=label_text, width=self._LABEL_WIDTH, anchor=tk.W).pack(side=tk.LEFT, padx=(0, 5))
        var = self._register_var(var_key, tk.StringVar(value=default_val), default_val)

        entry = ttk.Entry(frame, textvariable=var, width=15)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        def browse_dir():
            init_dir = _resolve_initial_dir(var.get())
            dirpath = filedialog.askdirectory(**({"initialdir": init_dir} if init_dir else {}))
            if dirpath:
                var.set(dirpath)

        ttk.Button(frame, text="选择目录...", command=browse_dir, width=self._BROWSE_BTN_WIDTH).pack(side=tk.LEFT)

    def build_left_panel(self):
        # --- 1. 基础设置 ---
        g_basic = ttk.LabelFrame(self.left_frame, text="基础设置 (必填)")
        g_basic.pack(fill=tk.X, padx=5, pady=5)

        self.create_dir_row(g_basic, "llama.cpp 所在目录:", "", "llama_dir")
        self.create_file_row(g_basic, "模型路径 (-m):", "", "model",
                             filetypes=[("GGUF Model", "*.gguf"), ("All files", "*.*")])
        self.create_file_row(g_basic, "多模态投影文件 (--mmproj):", "", "mmproj",
                             filetypes=[("GGUF Projector", "*.gguf"), ("All files", "*.*")],
                             initial_var_key="model")
        self.create_check_row(g_basic, "视觉模型交由CPU处理 (--no-mmproj-offload)", False, "no_mmproj_offload")
        self.create_input_row(g_basic, "模型别名 (-a, --alias):", "", "alias")
        self.create_input_row(g_basic, "API 密钥 (--api-key):", "", "api_key")
        self.create_input_row(g_basic, "监听地址 (--host):", "127.0.0.1", "host")
        self.create_input_row(g_basic, "监听端口 (--port):", "8080", "port")

        # --- 2. 模型参数 ---
        g_model = ttk.LabelFrame(self.left_frame, text="模型参数")
        g_model.pack(fill=tk.X, padx=5, pady=5)
        self.create_combo_row(g_model, "上下文长度 (-c, --ctx-size):",
                              ("16384", "24576", "32768", "65536", "81920", "98304", "131072", "262144"),
                              "16384", "ctx")
        self.create_input_row(g_model, "图像最小Tokens (--image-min-tokens):", "", "image_min_tokens")
        self.create_input_row(g_model, "图像最大Tokens (--image-max-tokens):", "", "image_max_tokens")
        self.create_input_row(g_model, "GPU加速层数 (-ngl):", "", "ngl")
        self.create_check_row(g_model, "全量 MoE 专家置内存 (-cmoe)", False, "cmoe")
        entry_ncmoe = self.create_input_row(g_model, "CPU MoE专家层数 (-ncmoe):", "", "ncmoe")
        self.create_input_row(g_model, "MoE 显存缓存 (--moe-cache-mib):", "", "moe_cache_mib")
        self.create_input_row(g_model, "MoE CPU分担 (--moe-cache-cpu-share):", "", "moe_cache_cpu_share")
        self.create_input_row(g_model, "张量设备覆盖 (-ot, --override-tensor):", "", "override_tensor")

        def _update_moe_state(*_):
            state = "disabled" if self.vars["cmoe"].get() else "normal"
            try:
                entry_ncmoe.configure(state=state)
            except tk.TclError:
                pass

        self.vars["cmoe"].trace_add("write", _update_moe_state)
        _update_moe_state()
        self.create_input_row(g_model, "批处理大小 (-b):", "2048", "b")
        self.create_input_row(g_model, "物理批处理大小 (-ub):", "512", "ub")
        self.create_check_row(g_model, "禁止上下文滑动 (--no-context-shift)", False, "no_context_shift")

        # --- 3. 推理/思考模式 ---
        g_reason = ttk.LabelFrame(self.left_frame, text="推理/思考模式")
        g_reason.pack(fill=tk.X, padx=5, pady=5)
        self.create_enum_row(g_reason, "推理模式 (--reasoning):", "reasoning")
        self.create_enum_row(g_reason, "思考力度 (--reasoning-effort):", "reasoning_effort")
        self.create_enum_row(g_reason, "思考格式 (--reasoning-format):", "reasoning_format")
        self.create_check_row(g_reason, "不保留历史思考 (--no-reasoning-preserve)", False, "no_reasoning_preserve")

        # --- 4. 性能与内存 ---
        g_perf = ttk.LabelFrame(self.left_frame, text="性能与内存")
        g_perf.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_perf, "CPU线程数 (-t):", "", "threads")
        self.create_input_row(g_perf, "批处理线程数 (-tb):", "", "threads_batch")
        self.create_enum_row(g_perf, "Flash Attention (-fa):", "fa")
        self.create_enum_row(g_perf, "KV Cache 类型 K (-ctk):", "ctk")
        self.create_enum_row(g_perf, "KV Cache 类型 V (-ctv):", "ctv")
        self.create_check_row(g_perf, "优化/卸载KV缓存 (-kvo)", True, "kvo")
        self.create_input_row(g_perf, "缓存块重用 (--cache-reuse):", "", "cache_reuse")
        self.create_enum_row(g_perf, "加载模式 (-lm, --load-mode):", "load_mode")
        self.create_enum_row(g_perf, "按需延迟加载 (-lzm, --lazy-mode):", "lazy_mode")
        self.create_input_row(g_perf, "缓存 RAM 限制 (--cache-ram):", "", "cache_ram")
        self.create_input_row(g_perf, "上下文检查点 (--ctx-checkpoints):", "", "ctx_checkpoints")

        # --- 5. 请求控制与模板 ---
        g_req = ttk.LabelFrame(self.left_frame, text="请求控制与模板")
        g_req.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_req, "并发槽位数 (-np, --parallel):", "1", "np")
        self.create_input_row(g_req, "空闲休眠超时 (--sleep-idle-seconds):", "", "sleep_idle_seconds")
        self.create_check_row(g_req, "启用向量嵌入 (--embedding)", False, "embedding")
        self.create_check_row(g_req, "启用重排序 (--reranking)", False, "reranking")
        self.create_check_row(g_req, "使用 Jinja 模板 (--jinja)", True, "jinja")
        self.create_file_row(g_req, "外部模板文件 (--chat-template-file):", "", "chat_template_file",
                             filetypes=[("Jinja Template", "*.jinja;*.jinja2;*.j2"), ("All files", "*.*")])
        self.create_input_row(g_req, "模板附加参数 (--chat-template-kwargs):", "", "kwargs")

        # --- 5b. 投机解码 ---
        g_spec = ttk.LabelFrame(self.left_frame, text="投机解码")
        g_spec.pack(fill=tk.X, padx=5, pady=5)
        self.create_enum_row(g_spec, "投机解码类型 (--spec-type):", "spec_type")

        entry_draft_model, btn_draft_model = self.create_file_row(
            g_spec, "草稿模型路径 (--model-draft):", "", "draft_model",
            filetypes=[("GGUF Model", "*.gguf"), ("All files", "*.*")]
        )
        combo_draft_ngl = self.create_combo_row(g_spec, "草稿GPU层数 (--spec-draft-ngl):",
                                                ("", "all", "99", "0"), "", "draft_ngl", readonly=False)
        entry_draft_max = self.create_input_row(g_spec, "草稿最大Tokens (--spec-draft-n-max):", "", "draft_max")
        entry_draft_min = self.create_input_row(g_spec, "草稿最小Tokens (--spec-draft-n-min):", "", "draft_min")
        entry_draft_p_min = self.create_input_row(g_spec, "草稿最小概率 (--spec-draft-p-min):", "", "draft_p_min")

        self._ext_draft_widgets = (entry_draft_model, btn_draft_model, combo_draft_ngl)
        self._general_spec_entries = (entry_draft_max, entry_draft_min, entry_draft_p_min)

        def _update_draft_state(*_):
            spec = self._get_str("spec_type")
            is_active = bool(spec)
            is_ext_draft = is_active and ("draft" in spec)

            for w in self._general_spec_entries:
                try:
                    w.configure(state="normal" if is_active else "disabled")
                except tk.TclError:
                    pass
            ext_state = "normal" if is_ext_draft else "disabled"
            for w in self._ext_draft_widgets:
                try:
                    w.configure(state=ext_state)
                except tk.TclError:
                    pass

        self.vars["spec_type"].trace_add("write", _update_draft_state)
        _update_draft_state()

        # --- 6. 采样设置 ---
        g_sample = ttk.LabelFrame(self.left_frame, text="采样设置")
        g_sample.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_sample, "最大生成数 (-n, --n-predict):", "-1", "n_predict")
        self.create_input_row(g_sample, "温度 (--temp):", "0.80", "temp")
        self.create_input_row(g_sample, "Top-P采样 (--top-p):", "0.95", "top_p")
        self.create_input_row(g_sample, "Top-K采样 (--top-k):", "40", "top_k")
        self.create_input_row(g_sample, "最小概率 (--min-p):", "0.05", "min_p")
        self.create_input_row(g_sample, "存在惩罚 (--presence-penalty):", "0.00", "presence_penalty")
        self.create_input_row(g_sample, "频率惩罚 (--frequency-penalty):", "0.00", "frequency_penalty")

        # --- 7. 高级采样 ---
        g_adv = ttk.LabelFrame(self.left_frame, text="高级采样")
        g_adv.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_adv, "重复惩罚 (--repeat-penalty):", "1.00", "repeat_penalty")
        self.create_input_row(g_adv, "重复惩罚范围 (--repeat-last-n):", "64", "repeat_last_n")
        self.create_input_row(g_adv, "随机种子 (-s, --seed):", "-1", "seed")

    def build_right_panel(self):
        top_frame = ttk.Frame(self.right_frame)
        top_frame.pack(fill=tk.X, padx=5, pady=(10, 5))

        self.start_btn = ttk.Button(top_frame, text="▶ 启动服务器", command=self.toggle_server)
        self.start_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 2))
        ttk.Button(top_frame, text="📂 加载配置", command=self.load_config_dialog).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(top_frame, text="💾 保存配置", command=self.save_settings).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(top_frame, text="📜 导出脚本", command=self.export_script).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(top_frame, text="🌐 打开控制台", command=self.open_webui).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=2)
        ttk.Button(top_frame, text="❓ 帮助指南", command=self.open_help_doc).pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(2, 4))

        status_header_frame = ttk.Frame(self.right_frame)
        status_header_frame.pack(fill=tk.X, padx=5, pady=(8, 0))

        ttk.Label(status_header_frame, text="服务器状态").pack(side=tk.LEFT)
        self.lbl_config = ttk.Label(
            status_header_frame,
            text=f"当前配置: {os.path.basename(self.current_config_file)}",
            foreground="blue",
        )
        self.lbl_config.pack(side=tk.RIGHT)

        status_info_frame = ttk.Frame(self.right_frame)
        status_info_frame.pack(fill=tk.X, padx=5, pady=(1, 3))
        self.lbl_status = tk.Label(status_info_frame, text="未运行", fg="red",
                                   font=("Microsoft YaHei", 10, "bold"))
        self.lbl_status.pack(side=tk.LEFT)
        self.lbl_run_status = ttk.Label(status_info_frame, text="运行状态: 否")
        self.lbl_run_status.pack(side=tk.LEFT, padx=(15, 0))
        self.lbl_pid = ttk.Label(status_info_frame, text="进程号 (PID): -")
        self.lbl_pid.pack(side=tk.LEFT, padx=(15, 0))

        ttk.Separator(self.right_frame, orient='horizontal').pack(fill=tk.X, padx=5, pady=2)

        # ====== 系统硬件资源监控区 ======
        sys_frame = ttk.LabelFrame(self.right_frame, text="系统监控")
        sys_frame.pack(fill=tk.X, padx=5, pady=(1, 3))
        sys_frame.columnconfigure(0, weight=0, minsize=245)
        sys_frame.columnconfigure(1, weight=0)
        sys_frame.columnconfigure(2, weight=1)

        self.lbl_cpu = ttk.Label(sys_frame, text="CPU: 计算中...", font=("Microsoft YaHei", 9))
        self.lbl_cpu.grid(row=0, column=0, padx=(8, 4), pady=2, sticky="w")
        ttk.Label(sys_frame, text="│", foreground="#888888", font=("Microsoft YaHei", 9)).grid(
            row=0, column=1, padx=6, pady=2
        )
        self.lbl_ram = ttk.Label(sys_frame, text="内存: -- / -- ( -- %)", font=("Microsoft YaHei", 9))
        self.lbl_ram.grid(row=0, column=2, padx=(4, 8), pady=2, sticky="w")

        self.lbl_gpu_cores = []
        self.lbl_gpu_mems = []
        gpu_names = self.monitor.gpu_names
        if gpu_names:
            for i, name in enumerate(gpu_names):
                row_idx = i + 1
                lbl_core = ttk.Label(sys_frame, text=f"显卡 {i} ({name}): 核心负载 -- %",
                                     font=("Microsoft YaHei", 9))
                lbl_core.grid(row=row_idx, column=0, padx=(8, 4), pady=2, sticky="w")
                ttk.Label(sys_frame, text="│", foreground="#888888", font=("Microsoft YaHei", 9)).grid(
                    row=row_idx, column=1, padx=6, pady=2
                )
                lbl_mem = ttk.Label(sys_frame, text="显存占用 -- / --", font=("Microsoft YaHei", 9))
                lbl_mem.grid(row=row_idx, column=2, padx=(4, 8), pady=2, sticky="w")
                self.lbl_gpu_cores.append(lbl_core)
                self.lbl_gpu_mems.append(lbl_mem)
        else:
            ttk.Label(
                sys_frame,
                text="独立显卡: 未检测到独立显卡 (N卡/A卡) 或驱动未就绪",
                font=("Microsoft YaHei", 9),
                foreground="gray",
            ).grid(row=1, column=0, columnspan=3, padx=(8, 4), pady=2, sticky="w")

        ttk.Separator(self.right_frame, orient='horizontal').pack(fill=tk.X, padx=5, pady=2)

        ttk.Label(self.right_frame, text="日志输出").pack(anchor=tk.W, padx=5, pady=(2, 0))
        log_frame = ttk.Frame(self.right_frame)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.log_text = tk.Text(log_frame, bg="black", fg="white", font=("Consolas", 10), width=1)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        log_scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        log_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_text.config(yscrollcommand=log_scrollbar.set)

        bottom_frame = ttk.Frame(self.right_frame)
        bottom_frame.pack(fill=tk.X, padx=5, pady=5)
        ttk.Button(bottom_frame, text="清空日志",
                   command=self._clear_log_view).pack(side=tk.LEFT)

    def open_help_doc(self):
        """以内部窗口的形式弹出帮助文档"""
        help_win = tk.Toplevel(self.root)
        help_win.title("llama.cpp 启动器参数详解与帮助")
        help_win.geometry("700x750")
        help_win.transient(self.root)
        help_win.grab_set()

        x = self.root.winfo_x() + (self.root.winfo_width() // 2) - 350
        y = self.root.winfo_y() + (self.root.winfo_height() // 2) - 375
        help_win.geometry(f"+{max(0, x)}+{max(0, y)}")

        txt = tk.Text(help_win, font=("Microsoft YaHei", 10), padx=15, pady=15, wrap=tk.WORD, bg="#f9f9f9")
        scrollbar = ttk.Scrollbar(help_win, command=txt.yview)
        txt.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        help_content = """=== llama.cpp 启动器 使用指南 (最新版规范) ===

1. 基础设置 (必填)
llama.cpp 所在目录： 存放 llama-server.exe（优先）或 llama.exe 的文件夹，也可直接指定可执行文件。
模型路径 (-m)： 大语言模型文件绝对路径（.gguf 格式）。
多模态投影文件 (--mmproj)： 视觉模型（LLaVA、Qwen-VL）的投射权重；纯文本模型保持为空。
视觉模型交CPU处理 (--no-mmproj-offload)： 勾选后将视觉投影模型交由 CPU 运算，节省 ~1.0-1.5GB 显存。
模型别名 (-a, --alias)： 映射模型对外名称（如 gpt-4o / default），留空时自动回退为模型文件名。
API 密钥 (--api-key)： 设置服务鉴权 Token，防误调或满足客户端鉴权必填项。
监听地址 (--host) 与 端口 (--port)： 默认 127.0.0.1 : 8080。

2. 模型参数
上下文长度 (-c, --ctx-size)： 模型最大上下文 Token 数（默认 16384）。
图像 Token 限制 (--image-min-tokens / --image-max-tokens)： 动态分辨率视觉模型单图 Token 上下限。
GPU 加速层数 (-ngl)： 卸载到 GPU 的层数，显存充裕填 99/999。
全量 MoE 专家置内存 (-cmoe)： 将全部 MoE 专家留存系统内存，配合 --moe-cache-mib 动态缓存热专家（启用后与 -ncmoe 互斥）。
CPU MoE 专家层数 (-ncmoe)： 仅将前 N 层 MoE 专家留存内存、其余层静态放入显存；可单独使用，也可叠加 --moe-cache-mib 缓存前 N 层热专家。
MoE 显存缓存 (--moe-cache-mib) / CPU分担 (--moe-cache-cpu-share)： 在显存中动态缓存热专家的 MiB 预算及未命中时的 CPU 分担比例（如 0.8），兼容 -cmoe 与 -ncmoe。
张量设备覆盖 (-ot, --override-tensor)： 按正则强制指定张量存放设备（如 per_layer_token_embd=CPU 将大模型 n-gram 记忆表留在内存）。
批处理大小 (-b / -ub)： -b 为逻辑 Batch，-ub 为物理硬件计算 Batch。
禁止上下文滑动 (--no-context-shift)： 勾选后超长上下文将直接报错截断，禁止自动滑动窗口裁剪历史。

3. 推理/思考模式
推理模式 (--reasoning)： auto / on / off。
思考力度 (--reasoning-effort)： default / minimal / low / medium / high / xhigh / max。
思考格式 (--reasoning-format)： auto / none / deepseek / deepseek-legacy。
不保留历史思考 (--no-reasoning-preserve)： 剥离历史轮次中的 <think> 思考过程，节省长对话上下文与 KV 显存（可能降低前缀缓存命中率，默认不勾选）。

4. 性能与内存
CPU 线程数 (-t / -tb)： 生成线程与 Batch 提示词处理线程数。
Flash Attention (-fa)： 闪烁注意力（推荐 auto / on），大幅降低显存并提速。
KV Cache 类型 (-ctk / -ctv)： 上下文量化（默认 f16；支持 f16/q8_0/bf16/q4_0/q4_1/q5_0/q5_1/iq4_nl/f32）。
优化/卸载 KV 缓存 (-kvo)： 默认开启；取消勾选将显式传 --no-kv-offload 禁用卸载。
缓存块重用 (--cache-reuse)： 设置 KV 缓存块重用阈值（建议 256 或 512），大幅降低多轮长对话与 RAG 的首字延迟。
加载模式 (-lm, --load-mode)： auto / none / mmap / mlock / mmap+mlock / dio。
按需延迟加载 (-lzm, --lazy-mode)： auto / on / off，大模型在 mmap 下按需读取层嵌入张量，大幅降低物理 RAM 占用。
缓存 RAM 限制 (--cache-ram)： 限制主机缓存 RAM（设为 0 可关闭内存缓存）。
上下文检查点 (--ctx-checkpoints)： 长上下文回退与分支检查点数（默认 32）。

5. 请求控制与模板
并发槽位数 (-np)： 并发处理槽位数（单用户推荐 1）。
空闲休眠超时 (--sleep-idle-seconds)： 连续空闲 N 秒后自动将模型置入休眠（降功耗降温），新请求到来自动毫秒级唤醒。
向量嵌入 / 重排序 (--embedding / --reranking)： 分别开启 Embedding 向量接口或 Rerank 重排接口（常规对话模型留空不勾选）。
使用 Jinja 模板 (--jinja)： 默认开启；取消勾选将传 --no-jinja。
外部模板文件 (--chat-template-file)： 指定自定义外部 Jinja 模板文件（如 deepseek 格式模板）。
模板附加参数 (--chat-template-kwargs)： 向 Jinja 对话模板传递 JSON 附加参数（如控制特定模板开关）。

5b. 投机解码 (Speculative Decoding)
投机解码类型 (--spec-type)：
  - draft-mtp: 多 Token 预测（如 Ornith/DeepSeek 内置头可留空草稿路径；Qwen4-35B-A3B 需在 --model-draft 指定独立 mtp-*.gguf 并设 --spec-draft-ngl all）。
  - draft-simple / draft-eagle3 / draft-dflash: 外挂轻量小草稿模型 (--model-draft)。
  - ngram-mod / ngram-simple: 纯 CPU 零显存开销的 N-gram 自推测加速。
草稿GPU层数 (--spec-draft-ngl)： 外挂草稿/MTP 模型卸载到 GPU 的层数（推荐填 all；内置头留空）。
草稿最小概率 (--spec-draft-p-min)： 投机置信度门限（外挂小草稿建议 0.5~0.6，内置MTP/大步长建议 0.75~0.80），低于此概率提前退出，避免无效草稿拖慢速度。
草稿 Tokens 范围 (--spec-draft-n-max / --spec-draft-n-min)： 单步投机最大/最小生成数量。

6. 采样与高级采样
最大生成数 (-n, --n-predict)： 单次响应最大生成 Token 数（-1 表示不限制）。
温度 (--temp) / Top-P / Top-K / Min-P： 标准核采样与最小概率门限。
存在惩罚 (--presence-penalty) / 频率惩罚 (--frequency-penalty)： 抑制主题重复与高频词复读。
重复惩罚 (--repeat-penalty) / 惩罚范围 (--repeat-last-n)： 传统滑窗重复抑制及回溯 Token 窗口。
随机种子 (-s, --seed)： 固定随机数种子以复现结果（-1 表示每次随机）。
"""
        txt.insert(tk.END, help_content)
        txt.config(state=tk.DISABLED)

    def open_webui(self):
        host, port = self._current_host_port()
        url = f"http://{host}:{port}"
        if not self.detect_server(host, port):
            if self._running and not self._server_ready:
                messagebox.showinfo("提示", "模型权重正在加载中，HTTP/Web 服务尚未就绪，请稍候片刻再打开控制台。")
            else:
                messagebox.showinfo("提示", f"服务未在运行 ({host}:{port})。\n请先启动模型服务器。")
            return
        try:
            webbrowser.open(url, new=2)
            self.enqueue_log(f"\n[系统] 正在浏览器中尝试打开 WebUI: {url}\n")
        except Exception as e:
            self.enqueue_log(f"\n[错误] 无法打开浏览器: {str(e)}\n")

    def update_process_info(self, is_running, pid="-"):
        try:
            if is_running:
                self.lbl_run_status.config(text="运行状态: 是")
                self.lbl_pid.config(text=f"进程号 (PID): {pid}")
            else:
                self.lbl_run_status.config(text="运行状态: 否")
                self.lbl_pid.config(text="进程号 (PID): -")
        except tk.TclError:
            pass

    def load_config_dialog(self):
        initial_dir = os.path.dirname(os.path.abspath(self.current_config_file)) if self.current_config_file else "."
        filepath = filedialog.askopenfilename(
            title="加载配置文件",
            initialdir=initial_dir,
            filetypes=[("JSON 配置文件", "*.json"), ("所有文件", "*.*")],
        )
        if filepath:
            self.load_settings(filepath)

    def save_settings(self):
        initial_dir = os.path.dirname(os.path.abspath(self.current_config_file)) if self.current_config_file else "."
        filepath = filedialog.asksaveasfilename(
            title="保存配置文件",
            initialdir=initial_dir,
            defaultextension=".json",
            initialfile=os.path.basename(self.current_config_file) if self.current_config_file else "llama_config.json",
            filetypes=[("JSON 配置文件", "*.json"), ("所有文件", "*.*")],
        )
        if filepath:
            config_data = {k: v.get() for k, v in self.vars.items()}
            try:
                with open(filepath, "w", encoding="utf-8") as f:
                    json.dump(config_data, f, indent=4, ensure_ascii=False)
                self.current_config_file = filepath
                self.lbl_config.config(text=f"当前配置: {os.path.basename(filepath)}")
                messagebox.showinfo("成功", f"配置已成功保存至：\n{os.path.basename(filepath)}")
                self.enqueue_log(f"[系统] 已切换并保存配置: {os.path.basename(filepath)}\n")
            except Exception as e:
                messagebox.showerror("保存失败", f"保存配置文件失败:\n{str(e)}")

    def _reset_to_defaults(self):
        for k, default_val in self._defaults.items():
            if k in self.vars:
                self.vars[k].set(default_val)

    def load_settings(self, filepath=None):
        if filepath is None:
            filepath = self.current_config_file
        if not os.path.exists(filepath):
            return

        try:
            with open(filepath, "r", encoding="utf-8") as f:
                config_data = json.load(f)

            # 切换配置前先重置为默认值，防止旧配置字段残留
            self._reset_to_defaults()

            # 兼容旧版配置迁移：no_mmap / mlock -> load_mode（仅在新键缺失时生效）
            if "load_mode" not in config_data and ("no_mmap" in config_data or "mlock" in config_data):
                if _to_bool(config_data.get("mlock", False)):
                    self.vars["load_mode"].set("mlock")
                elif _to_bool(config_data.get("no_mmap", False)):
                    self.vars["load_mode"].set("none")

            # 兼容旧版配置迁移：tensor_read_lazy -> lazy_mode（仅在新键缺失时生效）
            if "lazy_mode" not in config_data and "tensor_read_lazy" in config_data:
                old_lazy = config_data["tensor_read_lazy"]
                valid_lazy, _ = _ENUM_OPTIONS["lazy_mode"]
                if isinstance(old_lazy, str) and old_lazy in valid_lazy:
                    self.vars["lazy_mode"].set(old_lazy)

            for k, v in config_data.items():
                if k not in self.vars:
                    continue
                var = self.vars[k]
                if isinstance(var, tk.BooleanVar):
                    var.set(_to_bool(v))
                else:
                    if k == "spec_type" and v == "none":
                        v = ""
                    elif k in _ENUM_OPTIONS:
                        valid, fallback = _ENUM_OPTIONS[k]
                        if not isinstance(v, str) or v not in valid:
                            v = fallback
                    elif v is None:
                        v = ""
                    var.set(v)

            self.current_config_file = filepath
            self.lbl_config.config(text=f"当前配置: {os.path.basename(filepath)}")
            self.enqueue_log(f"[系统] 已加载配置: {os.path.basename(filepath)}\n")
        except Exception as e:
            self.enqueue_log(f"[系统] 读取配置文件失败: {str(e)}\n")

    def build_command(self):
        llama_dir = self._get_str("llama_dir") or "."

        # 优先选用专用的 llama-server，避免传非法子命令
        if os.path.isfile(llama_dir):
            server_exe = os.path.abspath(llama_dir)
            cmd = [server_exe] if "llama-server" in os.path.basename(server_exe).lower() else [server_exe, "server"]
        else:
            server_bin = "llama-server.exe" if os.name == 'nt' else "llama-server"
            cli_bin = "llama.exe" if os.name == 'nt' else "llama"
            server_candidate = os.path.join(llama_dir, server_bin)
            cli_candidate = os.path.join(llama_dir, cli_bin)
            if os.path.isfile(server_candidate):
                cmd = [server_candidate]
            elif os.path.isfile(cli_candidate):
                cmd = [cli_candidate, "server"]
            else:
                cmd = [server_candidate]

        mappings = (
            # --- 基础设置 ---
            ("model", "-m", False),
            ("mmproj", "--mmproj", False),
            ("no_mmproj_offload", "--no-mmproj-offload", True),
            ("alias", "--alias", False),
            ("api_key", "--api-key", False),
            ("image_min_tokens", "--image-min-tokens", False),
            ("image_max_tokens", "--image-max-tokens", False),
            ("host", "--host", False),
            ("port", "--port", False),
            # --- 模型参数 ---
            ("ctx", "-c", False),
            ("no_context_shift", "--no-context-shift", True),
            ("ngl", "-ngl", False),
            ("cmoe", "-cmoe", True),
            ("ncmoe", "-ncmoe", False),
            ("moe_cache_mib", "--moe-cache-mib", False),
            ("moe_cache_cpu_share", "--moe-cache-cpu-share", False),
            ("override_tensor", "-ot", False),
            ("b", "-b", False),
            ("ub", "-ub", False),
            # --- 性能与内存 ---
            ("threads", "-t", False),
            ("threads_batch", "-tb", False),
            ("fa", "-fa", False),
            ("ctk", "-ctk", False),
            ("ctv", "-ctv", False),
            ("cache_reuse", "--cache-reuse", False),
            ("load_mode", "--load-mode", False),
            ("lazy_mode", "--lazy-mode", False),
            ("cache_ram", "--cache-ram", False),
            ("ctx_checkpoints", "--ctx-checkpoints", False),
            # --- 请求控制 ---
            ("np", "-np", False),
            ("sleep_idle_seconds", "--sleep-idle-seconds", False),
            ("embedding", "--embedding", True),
            ("reranking", "--reranking", True),
            # --- 推理/思考 ---
            ("reasoning", "--reasoning", False),
            ("reasoning_effort", "--reasoning-effort", False),
            ("reasoning_format", "--reasoning-format", False),
            ("no_reasoning_preserve", "--no-reasoning-preserve", True),
            # --- 采样设置 ---
            ("n_predict", "-n", False),
            ("temp", "--temp", False),
            ("top_p", "--top-p", False),
            ("top_k", "--top-k", False),
            ("min_p", "--min-p", False),
            ("presence_penalty", "--presence-penalty", False),
            ("frequency_penalty", "--frequency-penalty", False),
            # --- 高级采样 ---
            ("repeat_penalty", "--repeat-penalty", False),
            ("repeat_last_n", "--repeat-last-n", False),
            ("seed", "-s", False),
            # --- 模板 ---
            ("chat_template_file", "--chat-template-file", False),
            ("kwargs", "--chat-template-kwargs", False),
            # --- 投机解码 ---
            ("spec_type", "--spec-type", False),
            ("draft_model", "--model-draft", False),
            ("draft_ngl", "--spec-draft-ngl", False),
            ("draft_max", "--spec-draft-n-max", False),
            ("draft_min", "--spec-draft-n-min", False),
            ("draft_p_min", "--spec-draft-p-min", False),
        )

        spec = self._get_str("spec_type")
        is_spec = bool(spec)
        is_ext_draft = is_spec and ("draft" in spec)
        has_mmproj = bool(self._get_str("mmproj"))
        use_cmoe = bool(self.vars.get("cmoe") and self.vars["cmoe"].get())
        model_path = self._get_str("model")

        for var_key, flag, is_boolean in mappings:
            if var_key not in self.vars:
                continue
            if var_key == "ncmoe" and use_cmoe:
                continue
            if var_key == "no_mmproj_offload" and not has_mmproj:
                continue
            if var_key in ("draft_model", "draft_ngl") and not is_ext_draft:
                continue
            if var_key in ("draft_max", "draft_min", "draft_p_min") and not is_spec:
                continue

            if is_boolean:
                if self.vars[var_key].get():
                    cmd.append(flag)
            else:
                val = self._get_str(var_key)
                if var_key == "alias" and not val and model_path:
                    val = os.path.splitext(os.path.basename(model_path))[0]
                if not val:
                    continue
                if var_key == "reasoning_effort" and val == "default":
                    continue
                cmd.extend([flag, val])

        if "kvo" in self.vars and not self.vars["kvo"].get():
            cmd.append("--no-kv-offload")
        if "jinja" in self.vars:
            cmd.append("--jinja" if self.vars["jinja"].get() else "--no-jinja")

        return cmd

    def export_script(self):
        cmd_list = self.build_command()
        exe_path = cmd_list[0]
        work_dir = os.path.dirname(os.path.abspath(exe_path)) if os.path.exists(exe_path) else ""

        _bat_special = set(' &|<>()^!;=,"')
        safe_cmd = []
        for item in cmd_list:
            item = item.replace("%", "%%")
            if any(c in _bat_special for c in item.replace("%%", "")):
                escaped = item.replace('"', '\\"')
                safe_cmd.append(f'"{escaped}"')
            else:
                safe_cmd.append(item)

        script_content = "@echo off\nchcp 65001 > nul\ntitle Llama 启动脚本\n\n"
        if work_dir:
            script_content += f'cd /d "{work_dir}"\n\n'
        script_content += " ".join(safe_cmd) + "\n\npause"

        base_name = os.path.splitext(os.path.basename(self.current_config_file))[0] if self.current_config_file else "server"
        default_bat_name = f"start_server_{base_name}.bat"
        initial_dir = os.path.dirname(os.path.abspath(self.current_config_file)) if self.current_config_file else "."

        filepath = filedialog.asksaveasfilename(
            title="导出独立 BAT 脚本",
            initialdir=initial_dir,
            initialfile=default_bat_name,
            defaultextension=".bat",
            filetypes=[("BAT 批处理脚本", "*.bat"), ("所有文件", "*.*")],
        )
        if filepath:
            try:
                with open(filepath, "w", encoding="utf-8-sig") as f:
                    f.write(script_content)
                messagebox.showinfo("成功", f"已成功导出启动脚本：\n{os.path.basename(filepath)}")
                self.enqueue_log(f"[系统] 已生成独立启动脚本: {filepath}\n")
            except Exception as e:
                messagebox.showerror("失败", f"生成脚本失败:\n{str(e)}")

    def _current_host_port(self):
        host = self._get_str("host") or "127.0.0.1"
        port = self._get_str("port") or "8080"
        if host == "0.0.0.0":
            host = "127.0.0.1"
        return host, port

    def detect_server(self, host=None, port=None):
        if host is None or port is None:
            host, port = self._current_host_port()
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.3)
        try:
            return s.connect_ex((host, int(port))) == 0
        except (OSError, ValueError):
            return False
        finally:
            try:
                s.close()
            except Exception:
                pass

    def check_existing_server(self):
        # 在主线程读取 Tk 变量，避免子线程跨线程访问 StringVar
        host, port = self._current_host_port()

        def _worker():
            if not self.detect_server(host, port):
                return
            pid = self._find_pid_on_port(port)

            def _update_ui():
                if self._is_destroyed:
                    return
                self._external_running = True
                try:
                    self.lbl_status.config(text=f"检测到服务器已在运行 ({host}:{port})", fg="orange")
                    self.start_btn.config(text="⏹ 停止服务器")
                except tk.TclError:
                    pass
                if pid:
                    self.update_process_info(True, pid)
                self.enqueue_log(
                    f"[系统] 检测到 {host}:{port} 已有服务器在运行"
                    + (f" (PID {pid})" if pid else "") + "。\n"
                )

            self._safe_after(0, _update_ui)

        threading.Thread(target=_worker, daemon=True).start()

    def _find_pid_on_port(self, port):
        if os.name != 'nt':
            return None
        try:
            out = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True, text=True,
                creationflags=subprocess.CREATE_NO_WINDOW,
            ).stdout
            target_port = str(port)
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[0] == "TCP" and parts[3] == "LISTENING":
                    local_addr = parts[1]
                    if ":" in local_addr and local_addr.rsplit(":", 1)[1] == target_port:
                        return int(parts[4])
        except Exception:
            pass
        return None

    def _kill_pid_tree(self, pid):
        """强制终止指定 PID 及其子进程树，返回是否成功。"""
        if not pid:
            return False
        try:
            if os.name == 'nt':
                r = subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    capture_output=True, text=True,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                return r.returncode == 0
            os.kill(pid, 15)
            return True
        except Exception:
            return False

    def _kill_internal_proc(self):
        proc = self._current_proc
        if not proc:
            return False
        try:
            if os.name == 'nt' and proc.pid:
                return self._kill_pid_tree(proc.pid)
            proc.terminate()
            return True
        except Exception:
            return False

    def stop_external_server(self):
        host, port = self._current_host_port()
        pid = self._find_pid_on_port(port)
        if pid:
            if not messagebox.askyesno("确认", f"检测到端口 {port} 被 PID {pid} 占用。\n确定要终止该进程及子进程吗？"):
                return
            if self._kill_pid_tree(pid):
                self.enqueue_log(f"[系统] 已终止外部服务器进程 (PID {pid}) 及其进程树。\n")
            else:
                self.enqueue_log(f"[错误] 终止进程 (PID {pid}) 失败，状态未重置。\n")
                messagebox.showerror("终止失败", f"无法终止进程 (PID {pid})。\n请手动处理后再试。")
                return
        else:
            if not messagebox.askyesno("确认", f"未定位到端口 {port} 的监听进程。\n是否重置界面状态？"):
                return
            self.enqueue_log("[系统] 未能定位到监听该端口的进程，已重置状态。\n")

        self._external_running = False
        try:
            self.lbl_status.config(text="未运行", fg="red")
            self.start_btn.config(text="▶ 启动服务器")
        except tk.TclError:
            pass
        self.update_process_info(False)

    def _update_sys_stats(self):
        if self._is_destroyed:
            return
        try:
            cpu_pct, ram_info, gpus_stats = self.monitor.sample()
            if cpu_pct is not None:
                self.lbl_cpu.config(text=f"CPU: {cpu_pct:>4.1f}%")
            if ram_info:
                used_gb, total_gb, load_pct = ram_info
                self.lbl_ram.config(text=f"内存: {used_gb:.1f} GB / {total_gb:.1f} GB ({load_pct}%)")
            for idx, name, gpu_pct, used_gb, total_gb, vram_pct in gpus_stats:
                if idx < len(self.lbl_gpu_cores):
                    self.lbl_gpu_cores[idx].config(text=f"显卡 {idx} ({name}): 核心负载 {gpu_pct:>4.1f}%")
                    self.lbl_gpu_mems[idx].config(
                        text=f"显存占用 {used_gb:.1f} GB / {total_gb:.1f} GB ({vram_pct:.1f}%)"
                    )
        except Exception:
            pass

        if not self._is_destroyed:
            self._safe_after(1000, self._update_sys_stats)

    def _prompt_exit_action(self, pid, host, port, is_internal):
        """弹出退出处理对话框：提供关闭本地模型与留驻后台选项"""
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("退出确认")
        dialog.resizable(False, False)
        dialog.transient(self.root)

        result = [None]  # 'stop', 'keep', 'cancel'

        def _finish(choice):
            result[0] = choice
            dialog.destroy()

        dialog.protocol("WM_DELETE_WINDOW", lambda: _finish('cancel'))
        dialog.bind("<Escape>", lambda e: _finish('cancel'))

        main_f = ttk.Frame(dialog, padding=(22, 18, 22, 18))
        main_f.pack(fill=tk.BOTH, expand=True)

        ttk.Label(main_f, text="⚠️  本地模型服务器正在运行",
                  font=("Microsoft YaHei", 11, "bold"), foreground="#c05621").pack(anchor="w", pady=(0, 10))

        pid_info = f" (PID: {pid})" if pid else ""
        proc_desc = "当前程序启动的" if is_internal else "检测到外部运行的"
        desc_msg = (
            f"{proc_desc}本地模型服务仍在运行{pid_info}，监听地址为 {host}:{port}。\n\n"
            f"请选择退出启动器时的处理方式：\n"
            f"• 【关闭本地模型】：终止模型服务进程并释放显存/内存后退出。\n"
            f"• 【留驻后台】：保持模型服务在后台继续运行，仅退出启动器窗口。"
        )
        ttk.Label(main_f, text=desc_msg, font=("Microsoft YaHei", 9),
                  justify=tk.LEFT, wraplength=450).pack(anchor="w", fill=tk.X, expand=True)

        btn_f = ttk.Frame(main_f)
        btn_f.pack(fill=tk.X, pady=(16, 0))

        ttk.Button(btn_f, text="取消", width=8, command=lambda: _finish('cancel')).pack(side=tk.RIGHT, padx=(6, 0))
        btn_keep = ttk.Button(btn_f, text="⚡ 留驻后台", width=12, command=lambda: _finish('keep'))
        btn_keep.pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(btn_f, text="🛑 关闭本地模型", width=15, command=lambda: _finish('stop')).pack(side=tk.RIGHT)
        btn_keep.focus_set()

        dialog.update_idletasks()
        win_w = max(490, dialog.winfo_reqwidth() + 30)
        win_h = max(230, dialog.winfo_reqheight() + 20)
        try:
            rx = self.root.winfo_rootx() + (self.root.winfo_width() - win_w) // 2
            ry = self.root.winfo_rooty() + (self.root.winfo_height() - win_h) // 2
            dialog.geometry(f"{win_w}x{win_h}+{max(0, rx)}+{max(0, ry)}")
        except Exception:
            dialog.geometry(f"{win_w}x{win_h}")

        dialog.deiconify()
        dialog.grab_set()
        self.root.wait_window(dialog)
        return result[0]

    def on_close(self):
        """窗口关闭处理：支持关闭本地模型或留驻后台"""
        is_internal = bool(self._running and self._current_proc and self._current_proc.poll() is None)
        is_external = bool(self._external_running)

        if is_internal or is_external:
            host, port = self._current_host_port()
            pid = self._current_proc.pid if is_internal else self._find_pid_on_port(port)
            action = self._prompt_exit_action(pid, host, port, is_internal)
            if action not in ('stop', 'keep'):
                return

            try:
                self.root.withdraw()
            except Exception:
                pass

            if action == 'stop':
                if is_internal:
                    self._kill_internal_proc()
                elif is_external:
                    if pid:
                        self._kill_pid_tree(pid)
                    else:
                        try:
                            subprocess.run(
                                ["taskkill", "/F", "/IM", "llama-server.exe"],
                                capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                            )
                        except Exception:
                            pass
        else:
            try:
                self.root.withdraw()
            except Exception:
                pass

        self._is_destroyed = True
        self.monitor.close()
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def toggle_server(self):
        if self._external_running:
            self.stop_external_server()
            return
        if self._running:
            self._running = False
            if self._current_proc and self._current_proc.poll() is None:
                self._kill_internal_proc()
            self._server_ready = False
            self.enqueue_log("\n[系统] 正在终止服务器进程...\n")
            try:
                self.start_btn.config(text="▶ 启动服务器")
                self.lbl_status.config(text="未运行", fg="red")
            except tk.TclError:
                pass
            self.update_process_info(False)
        else:
            self._clear_log_view()
            self.start_server()

    def _on_server_ready(self):
        try:
            self.lbl_status.config(text="运行中 (已就绪)", fg="green")
        except tk.TclError:
            pass
        self.enqueue_log("\n[系统] ✅ 模型已加载完成，HTTP/Web 服务已就绪！\n")

    def start_server(self):
        model_path = self._get_str("model")
        if not model_path:
            messagebox.showerror("缺少必要参数", "未指定模型路径 (-m)！\n请先选择或输入模型 GGUF 文件路径。")
            self.enqueue_log("[错误] 未指定模型路径 (-m)，启动已取消。\n")
            return
        if not os.path.isfile(model_path):
            messagebox.showerror("文件不存在", f"指定的模型文件不存在：\n{model_path}")
            self.enqueue_log(f"[错误] 模型文件不存在: {model_path}\n")
            return

        cmd = self.build_command()
        exe_path = cmd[0]
        if not os.path.isfile(exe_path):
            messagebox.showerror(
                "程序未找到",
                f"在指定的路径下未找到可执行程序：\n{exe_path}\n请检查 llama.cpp 所在目录设置。",
            )
            self.enqueue_log(f"[错误] 未找到可执行文件: {exe_path}\n")
            return

        host, port = self._current_host_port()
        if self.detect_server(host, port):
            pid = self._find_pid_on_port(port)
            pid_str = f" (PID {pid})" if pid else ""
            if messagebox.askyesno(
                "端口冲突",
                f"检测到端口 {port} 当前已被占用{pid_str}！\n\n"
                f"若继续启动，新服务器将因端口冲突而启动失败，Web 端也将显示残留旧服务或空白。\n"
                f"是否立即终止占用该端口的残留进程，并启动新模型？",
            ):
                if pid:
                    if self._kill_pid_tree(pid):
                        time.sleep(0.5)
                        self.enqueue_log(f"[系统] 已终止占用端口 {port} 的原进程{pid_str}。\n")
                    else:
                        messagebox.showerror("错误", f"无法终止占用进程 (PID {pid})。")
                        return
                else:
                    messagebox.showwarning("警告", f"未能定位到占用端口 {port} 的 PID，请手动排查后再启动。")
                    return
            else:
                self.enqueue_log(f"[提示] 用户取消启动，端口 {port} 当前仍被占用。\n")
                return

        self.enqueue_log(f"[系统] 正在执行后台命令:\n{' '.join(cmd)}\n" + "-" * 60 + "\n")

        try:
            self.start_btn.config(text="⏹ 停止服务器")
            self.lbl_status.config(text="加载中...", fg="orange")
        except tk.TclError:
            pass
        self._running = True
        self._server_ready = False
        self._external_running = False

        threading.Thread(target=self.run_process, args=(cmd, port), daemon=True).start()

    def _safe_after(self, ms, func, *args):
        try:
            self.root.after(ms, func, *args)
        except tk.TclError:
            pass

    def _prepare_log_file(self, port="8080"):
        """在工作区 tmp/ 下按端口隔离准备子进程日志文件，解耦管道以安全支持“留驻后台”。"""
        try:
            tmp_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tmp")
            os.makedirs(tmp_dir, exist_ok=True)
            safe_port = "".join(c for c in str(port) if c.isalnum()) or "8080"
            log_path = os.path.join(tmp_dir, f"llama_server_{safe_port}.log")
            f_out = open(log_path, "wb")
            return log_path, f_out
        except Exception:
            return None, None

    def _handle_output_line(self, line):
        if not self._server_ready and any(
            k in line.lower() for k in ("listening on", "server is listening", "all slots are idle")
        ):
            self._server_ready = True
            self._safe_after(0, self._on_server_ready)
        self.enqueue_log(line)

    def run_process(self, cmd, port="8080"):
        proc = None
        log_path, f_out = self._prepare_log_file(port)
        try:
            exe_path = cmd[0]
            work_dir = os.path.dirname(os.path.abspath(exe_path)) if os.path.exists(exe_path) else None

            env = os.environ.copy()
            if work_dir and os.path.isdir(work_dir):
                env["PATH"] = work_dir + os.pathsep + env.get("PATH", "")

            creation_flags = (
                (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
                if os.name == 'nt' else 0
            )

            if f_out is not None:
                proc = subprocess.Popen(
                    cmd,
                    stdout=f_out,
                    stderr=subprocess.STDOUT,
                    cwd=work_dir,
                    env=env,
                    creationflags=creation_flags,
                )
                f_out.close()
                f_out = None
            else:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    bufsize=1,
                    cwd=work_dir,
                    env=env,
                    creationflags=creation_flags,
                )

            self._current_proc = proc
            self._safe_after(0, self.update_process_info, True, proc.pid)

            # 竞态保护：Popen 与 _current_proc 赋值之间用户已点击停止
            if not self._running:
                try:
                    if os.name == 'nt' and proc.pid:
                        self._kill_pid_tree(proc.pid)
                    else:
                        proc.terminate()
                except Exception:
                    pass

            if log_path is not None:
                with open(log_path, "r", encoding="utf-8", errors="replace") as f_read:
                    while not self._is_destroyed:
                        line = f_read.readline()
                        if line:
                            self._handle_output_line(line)
                        elif proc.poll() is not None:
                            # 进程已结束，读净剩余尾部
                            rest = f_read.read()
                            if rest:
                                for tail_line in rest.splitlines(keepends=True):
                                    self._handle_output_line(tail_line)
                            break
                        else:
                            time.sleep(0.05)
            else:
                for line in proc.stdout:
                    if self._is_destroyed:
                        break
                    self._handle_output_line(line)

            if self._is_destroyed:
                return

            proc.wait()
            if proc.returncode != 0:
                self.enqueue_log(f"\n[提示] 服务器进程退出，返回码: {proc.returncode}\n")
            if self._current_proc is proc:
                self._current_proc = None
                self._safe_after(0, self.server_stopped)

        except FileNotFoundError:
            self.enqueue_log(
                f"\n[错误] 在指定的目录下找不到执行程序 ({cmd[0]})！\n请确保 llama.cpp 目录或执行文件选择正确。\n"
            )
            self._safe_after(0, self.server_stopped)
        except Exception as e:
            self.enqueue_log(f"\n[错误] 发生异常: {str(e)}\n")
            self._safe_after(0, self.server_stopped)
        finally:
            if f_out is not None:
                try:
                    f_out.close()
                except Exception:
                    pass

    def server_stopped(self):
        if not self._running and self._current_proc is None:
            return
        self._running = False
        self._server_ready = False
        try:
            self.start_btn.config(text="▶ 启动服务器")
            self.lbl_status.config(text="未运行", fg="red")
        except tk.TclError:
            pass
        self.update_process_info(False)
        self.enqueue_log("\n[系统] 服务器进程已结束。\n")

    def _clear_log_view(self):
        while True:
            try:
                self._log_queue.get_nowait()
            except queue.Empty:
                break
        try:
            self.log_text.delete(1.0, tk.END)
        except tk.TclError:
            pass

    def enqueue_log(self, text):
        if not self._is_destroyed:
            self._log_queue.put(text)

    def _flush_log_queue(self):
        if self._is_destroyed:
            return
        chunks = []
        try:
            while len(chunks) < 500:
                chunks.append(self._log_queue.get_nowait())
        except queue.Empty:
            pass

        if chunks:
            try:
                line_count = int(self.log_text.index('end').split('.')[0])
                if line_count > 10000:
                    self.log_text.delete("1.0", "2000.0")
                self.log_text.insert(tk.END, "".join(chunks))
                self.log_text.see(tk.END)
            except tk.TclError:
                pass

        if not self._is_destroyed:
            self._safe_after(60, self._flush_log_queue)


if __name__ == "__main__":
    root = tk.Tk()
    style = ttk.Style()
    if "vista" in style.theme_names():
        style.theme_use("vista")
    app = LlamaLauncherApp(root)
    root.mainloop()
