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
import shlex
import urllib.request
import urllib.error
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
_KV_TYPES = ("", "f16", "q8_0", "bf16", "q4_0", "q4_1", "q5_0", "q5_1", "iq4_nl", "f32")
_ENUM_OPTIONS = {
    "reasoning":        (("", "auto", "on", "off"), ""),
    "reasoning_format": (("", "auto", "none", "deepseek", "deepseek-legacy"), ""),
    "reasoning_effort": (("", "default", "minimal", "low", "medium", "high", "xhigh", "max"), ""),
    "fa":               (("", "auto", "on", "off"), ""),
    "lazy_mode":        (("", "auto", "on", "off"), ""),
    "load_mode":        (("", "auto", "none", "mmap", "mlock", "mmap+mlock", "dio"), ""),
    "ctk":              (_KV_TYPES, ""),
    "ctv":              (_KV_TYPES, ""),
    "spec_type":        (
        ("", "draft-simple", "draft-mtp", "draft-eagle3", "draft-dflash",
         "draft-dflash2", "draft-dspark", "ngram-simple", "ngram-mod",
         "ngram-cache", "ngram-map-k", "ngram-map-k4v"),
        "",
    ),
}

# llama.cpp 最新上游默认值提示（仅在面板右侧灰字展示；留空表示省略 CLI 参数、由 llama-server 采用默认）
_LLAMA_DEFAULT_HINTS = {
    "alias": "默认文件名",
    "port": "默认 9931",
    "ctx": "默认 0",
    "image_min_tokens": "随模型",
    "image_max_tokens": "随模型",
    "ngl": "默认 auto",
    "ncmoe": "默认 0",
    "moe_cache_mib": "默认 0",
    "moe_cache_cpu_share": "默认 0",
    "b": "默认 2048",
    "ub": "默认 512",
    "reasoning": "默认 auto",
    "reasoning_effort": "随模型",
    "reasoning_format": "默认 auto",
    "threads": "默认自动",
    "threads_batch": "同 -t",
    "fa": "默认 auto",
    "ctk": "默认 f16",
    "ctv": "默认 f16",
    "load_mode": "默认 auto",
    "lazy_mode": "默认 auto",
    "cache_ram": "默认 8192",
    "ctx_checkpoints": "默认 32",
    "np": "默认 auto",
    "sleep_idle_seconds": "默认 -1",
    "spec_type": "默认关闭",
    "draft_ngl": "默认 auto",
    "draft_max": "默认 3",
    "draft_p_min": "默认 0",
    "n_predict": "默认 -1",
    "temp": "默认 0.8",
    "top_p": "默认 0.95",
    "top_k": "默认 40",
    "min_p": "默认 0.05",
    "presence_penalty": "默认 0",
    "repeat_penalty": "默认 1",
    "dry_multiplier": "默认 0",
    "seed": "默认随机",
}

# ====== Basalt v2 精简 Schema ======
# 每个字段元组: (key, default_section, label, kind, choices_or_filetypes, default)
# default_section: "server" | "models" | "engine"
_BASALT_KV_CHOICES = ("", "fp16", "int8", "nvfp4", "q4_0", "k8v4", "k8v5", "fp8")
_BASALT_CTX_CHOICES = ("", "8192", "16384", "32768", "65536", "131072", "262144", "524288", "1048576")
_BASALT_REASON_EFFORT = ("", "none", "low", "medium", "high", "xhigh", "max")
_BASALT_TRI_CHOICES = ("", "true", "false")

_BASALT_GROUPS = (
    ("基础设置 (必填)", (
        ("model", "models", "模型文件 (model, *.basalt):", "file", [("Basalt Model", "*.basalt"), ("All files", "*.*")], ""),
        ("vision", "models", "视觉模式 (vision):", "combo", ("", "off", "dynamic", "cpu"), ""),
        ("alias", "models", "模型别名 (alias):", "str", None, ""),
        ("host", "server", "监听地址 (host):", "str", None, "127.0.0.1"),
        ("port", "server", "监听端口 (port):", "int", None, "8080"),
    )),
    ("模型参数", (
        ("max-context", "models", "上下文长度 (max-context):", "combo", _BASALT_CTX_CHOICES, ""),
        ("expert-cache", "engine", "显存专家槽位数 (expert-cache):", "combo", ("", "auto"), ""),
        ("mmap-experts", "engine", "专家文件映射 (mmap-experts):", "tri_bool", _BASALT_TRI_CHOICES, ""),
        ("resident-budget-gib", "engine", "常驻内存上限 (resident-budget-gib):", "float", None, ""),
        ("expert-profile", "engine", "专家热点配置 (expert-profile):", "file", [("Expert Profile", "*.prof"), ("All files", "*.*")], ""),
        ("expert-profile-save", "engine", "热点保存路径 (expert-profile-save):", "str", None, ""),
        ("ple-io", "engine", "N-gram 读取 (ple-io):", "combo_ro", ("", "direct", "ram"), ""),
    )),
    ("推理/思考模式", (
        ("reasoning-effort", "models", "思考力度 (reasoning-effort):", "combo_ro", _BASALT_REASON_EFFORT, ""),
        ("reasoning-budget-tokens", "models", "思考预算 (reasoning-budget-tokens):", "int", None, ""),
        ("thinking-loop-tokens", "models", "循环截断 (thinking-loop-tokens):", "int", None, ""),
    )),
    ("性能与内存", (
        ("kv", "models", "KV Cache 精度 (kv):", "combo", _BASALT_KV_CHOICES, ""),
        ("kv-pool", "models", "KV 池共享 (kv-pool):", "combo", ("", "true", "false", "full"), ""),
        ("vram-reserve-mib", "engine", "显存预留 (vram-reserve-mib):", "int", None, ""),
        ("ram-reserve-mib", "engine", "内存预留 (ram-reserve-mib):", "int", None, ""),
        ("lazy", "server", "按需延迟加载 (lazy):", "tri_bool", _BASALT_TRI_CHOICES, ""),
        ("checkpoint-pool-mib", "engine", "检查点池 (checkpoint-pool-mib):", "int", None, ""),
        ("conversation-cache-mib", "engine", "会话 RAM 缓存 (conversation-cache-mib):", "int", None, ""),
        ("conversation-cache-disk-mib", "engine", "会话磁盘缓存 (conversation-cache-disk-mib):", "int", None, ""),
        ("conversation-cache-dir", "engine", "会话缓存目录 (conversation-cache-dir):", "dir", None, ""),
    )),
    ("请求控制", (
        ("max-running", "models", "并发槽位数 (max-running):", "int", None, ""),
        ("idle-unload", "models", "空闲卸载秒数 (idle-unload):", "float", None, ""),
    )),
    ("投机解码", (
        ("drafter", "engine", "草稿器类型 (drafter):", "combo", ("", "dflash2", "mtp", "dspark"), ""),
        ("spec", "engine", "投机验证窗口 (spec):", "int", None, ""),
    )),
    ("采样设置", (
        ("temperature", "models", "温度 (temperature):", "float", None, ""),
        ("top-p", "models", "Top-P (top-p):", "float", None, ""),
        ("top-k", "models", "Top-K (top-k):", "int", None, ""),
        ("min-p", "models", "Min-P (min-p):", "float", None, ""),
        ("presence-penalty", "models", "存在惩罚 (presence-penalty):", "float", None, ""),
        ("repetition-penalty", "models", "重复惩罚 (repetition-penalty):", "float", None, ""),
        ("seed", "models", "随机种子 (seed):", "int", None, ""),
    )),
)

_BASALT_SPEC_MAP = {
    spec[0]: spec
    for _, fields in _BASALT_GROUPS
    for spec in fields
}

# Basalt 官方默认值提示（仅在面板右侧灰字展示；留空表示省略键名、由引擎/模型包采用默认，不写入 JSON）
_BASALT_DEFAULT_HINTS = {
    "vision": "默认 off",
    "port": "默认 8080",
    "max-context": "随模型",
    "expert-cache": "默认 auto",
    "mmap-experts": "默认 false",
    "resident-budget-gib": "默认自动",
    "ple-io": "默认 direct",
    "reasoning-effort": "随模型",
    "reasoning-budget-tokens": "默认不限",
    "thinking-loop-tokens": "默认 256",
    "kv": "随模型",
    "kv-pool": "默认 true",
    "vram-reserve-mib": "随模型",
    "ram-reserve-mib": "默认 2048",
    "lazy": "默认 false",
    "checkpoint-pool-mib": "默认 4096",
    "conversation-cache-mib": "默认 0",
    "conversation-cache-disk-mib": "默认 0",
    "max-running": "默认 1",
    "idle-unload": "默认 off",
    "drafter": "随模型",
    "spec": "随模型",
    "temperature": "随模型",
    "top-p": "随模型",
    "top-k": "随模型",
    "min-p": "默认 0",
    "presence-penalty": "默认 0",
    "repetition-penalty": "默认 1",
    "seed": "默认随机",
}

# 随 Basalt 运行时写入 tmp/ 时需基于原配置目录转绝对路径的键
_BASALT_REL_PATH_KEYS = frozenset({
    "model", "tokenizer", "image-dir", "expert-profile", "expert-profile-save",
    "draft-vocab", "shared-expert-arena", "conversation-cache-dir", "control-vector",
    "trace-dir", "draft-log", "totals-file",
})


def _to_bool(val):
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def _basalt_parse_value(raw_val, kind, key=None):
    """将表单文本转换为符合 Basalt v2 JSON Schema 的原生类型；空字符串返回 None（表示省略）。"""
    if raw_val is None:
        return None
    if isinstance(raw_val, bool):
        return raw_val
    text = str(raw_val).strip()
    if not text:
        return None
    if kind == "tri_bool":
        low = text.lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
        return None
    if kind == "int":
        return int(text)
    if kind == "float":
        if key == "idle-unload" and text.lower() == "off":
            return "off"
        val = float(text)
        return int(val) if val.is_integer() and "." not in text else val
    if kind == "combo":
        if key == "kv-pool":
            low = text.lower()
            if low == "true":
                return True
            if low == "false":
                return False
            if low == "full":
                return "full"
            if text.isdigit():
                return int(text)
            return text
        if key not in ("vision", "kv", "drafter"):
            if text.isdigit() or (text.startswith("-") and text[1:].isdigit()):
                return int(text)
        return text
    return text


def _basalt_format_value(val, kind):
    """将 JSON 字段值格式化为 UI 表单字符串。"""
    if val is None:
        return ""
    if kind == "tri_bool":
        return "true" if _to_bool(val) else "false"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, list):
        return ",".join(str(x) for x in val)
    return str(val)


def _resolve_basalt_exe(raw_path):
    """根据用户填写的 Basalt 目录或文件路径定位 basalt(.exe)。"""
    raw = (raw_path or "").strip()
    exe_name = "basalt.exe" if os.name == "nt" else "basalt"
    if not raw:
        return os.path.join(".", "bin", exe_name)
    if os.path.isfile(raw):
        return os.path.abspath(raw)
    for cand in (os.path.join(raw, "bin", exe_name), os.path.join(raw, exe_name)):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    return os.path.abspath(os.path.join(raw, "bin", exe_name))


def _basalt_work_dir(exe_path):
    """basalt serve 需在含 serve/ 的源码根目录运行（如 bin/basalt.exe 的上一级目录）。"""
    if not exe_path:
        return None
    exe_dir = os.path.dirname(os.path.abspath(exe_path))
    if os.path.basename(exe_dir).lower() == "bin":
        parent = os.path.dirname(exe_dir)
        if os.path.isdir(os.path.join(parent, "serve")):
            return parent
    return exe_dir


def _parse_extra_cli_args(extra_raw):
    """将附加 CLI 参数字符串拆分为参数列表；兼容 Windows 引号清洗。"""
    if not extra_raw or not extra_raw.strip():
        return []
    tokens = shlex.split(extra_raw.strip(), posix=(os.name != "nt"))
    if os.name == "nt":
        cleaned = []
        for tok in tokens:
            if len(tok) >= 2 and ((tok[0] == '"' and tok[-1] == '"') or (tok[0] == "'" and tok[-1] == "'")):
                tok = tok[1:-1]
            cleaned.append(tok)
        return cleaned
    return tokens


def _absolutize_basalt_path(val, base_dir):
    if not base_dir or not isinstance(val, str) or not val.strip():
        return val
    expanded = os.path.expanduser(val.strip())
    if expanded.lower() in ("none", "off", "auto") or os.path.isabs(expanded):
        return expanded
    return os.path.normpath(os.path.join(base_dir, expanded))


def _is_basalt_v2_data(data):
    return isinstance(data, dict) and (data.get("version") == 2 or isinstance(data.get("models"), list))


def _quote_bat_arg(item):
    """按 Windows cmd.exe 与 CommandLineToArgvW 规则安全转义 .bat 参数。"""
    s = str(item).replace("%", "%%")
    if not s:
        return '""'
    _bat_special = set(' \t&|<>()^!;=,"')
    if not any(c in _bat_special for c in s.replace("%%", "")):
        return s
    out = []
    bs_count = 0
    for ch in s:
        if ch == "\\":
            bs_count += 1
        elif ch == '"':
            out.append("\\" * (bs_count * 2 + 1))
            out.append('"')
            bs_count = 0
        else:
            if bs_count:
                out.append("\\" * bs_count)
                bs_count = 0
            out.append(ch)
    if bs_count:
        out.append("\\" * (bs_count * 2))
    return '"' + "".join(out) + '"'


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
            if nvml.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0:
                nvml.nvmlShutdown()
                return []
            for i in range(count.value):
                handle = ctypes.c_void_p()
                if nvml.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(handle)) != 0:
                    continue
                name_buf = ctypes.create_string_buffer(64)
                if nvml.nvmlDeviceGetName(handle, name_buf, 64) != 0:
                    short = f"NVIDIA GPU {i}"
                else:
                    raw = name_buf.value.decode('utf-8', errors='ignore')
                    short = (
                        raw.replace('NVIDIA GeForce ', '')
                        .replace('NVIDIA ', '')
                        .replace('(R)', '')
                        .replace('(TM)', '')
                        .strip()
                    )
                gpus.append({'type': 'nvml', 'name': short, 'handle': handle, 'vendor_id': 0x10DE})
            if not gpus:
                nvml.nvmlShutdown()
                return []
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
                        if (
                            self._nvml.nvmlDeviceGetMemoryInfo(g['handle'], ctypes.byref(mem)) != 0
                            or self._nvml.nvmlDeviceGetUtilizationRates(g['handle'], ctypes.byref(util)) != 0
                        ):
                            continue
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
    _LABEL_WIDTH = 38
    _BROWSE_BTN_WIDTH = 9

    def __init__(self, root, load_initial=True):
        self.root = root
        self.root.title("本地模型启动器 (llama.cpp / Basalt)")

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
        self._run_token = 0
        self._active_backend = None
        self._active_host_port = None
        self.vars = {}          # llama.cpp 输入变量
        self._defaults = {}     # llama.cpp 默认值
        self.basalt_cli_vars = {}
        self._basalt_cli_defaults = {}
        self.basalt_vars = {}
        self._basalt_defaults = {}
        self._basalt_field_origin = {}
        self._basalt_model_extras = {}
        self._basalt_extra_models = []
        self._basalt_server_extras = {}
        self._basalt_engine_extras = {}
        self._log_queue = queue.Queue()

        self._base_dir = os.path.dirname(os.path.abspath(__file__))
        self._detect_token = 0
        self._basalt_initial_loaded = False
        self.backend_var = tk.StringVar(value="llama.cpp")
        self.llama_config_file = os.path.join(self._base_dir, "llama_config.json")
        self.basalt_config_file = os.path.join(self._base_dir, "basalt_config.json")
        self.current_config_file = self.llama_config_file
        self.monitor = SystemMonitor()
        self._right_col_width, self._right_btn_height = self._measure_right_col_metrics()

        self.setup_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        if load_initial:
            self._load_launcher_prefs()
            self.load_settings()

        # 异步探测端口上是否已有服务器在运行（避免阻塞窗口显示）
        self.root.after(300, self.check_existing_server)
        # 启动日志批量刷新循环与系统资源监控循环
        self.root.after(60, self._flush_log_queue)
        self.root.after(200, self._update_sys_stats)

    def _get_backend(self):
        val = (self.backend_var.get() or "").strip().lower()
        return "basalt" if val == "basalt" else "llama.cpp"

    def _get_var_str(self, var_map, key, default=""):
        var = var_map.get(key)
        if var is None:
            return default
        val = var.get()
        return val.strip() if isinstance(val, str) else default

    def _get_str(self, key, default=""):
        return self._get_var_str(self.vars, key, default)

    def _prefs_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "tmp", "launcher_prefs.json")

    def _load_launcher_prefs(self):
        path = self._prefs_path()
        if not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                prefs = json.load(f)
            if not isinstance(prefs, dict):
                return
            for k, var in (
                ("llama_dir", self.vars.get("llama_dir")),
                ("basalt_dir", self.basalt_cli_vars.get("basalt_dir")),
                ("basalt_extra_args", self.basalt_cli_vars.get("extra_args")),
            ):
                if var is not None and isinstance(prefs.get(k), str):
                    var.set(prefs[k])
            if isinstance(prefs.get("llama_config_file"), str) and prefs["llama_config_file"].strip():
                p_llama = prefs["llama_config_file"].strip()
                self.llama_config_file = p_llama if os.path.isabs(p_llama) else os.path.join(self._base_dir, p_llama)
            if isinstance(prefs.get("basalt_config_file"), str) and prefs["basalt_config_file"].strip():
                p_basalt = prefs["basalt_config_file"].strip()
                self.basalt_config_file = p_basalt if os.path.isabs(p_basalt) else os.path.join(self._base_dir, p_basalt)
            # 启动默认进入 llama.cpp 模式
            self.switch_backend("llama.cpp", update_config_label=False)
            if os.path.isfile(self.llama_config_file):
                self.current_config_file = self.llama_config_file
        except Exception:
            pass

    def _save_launcher_prefs(self):
        path = self._prefs_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            prefs = {
                "llama_config_file": self.llama_config_file,
                "basalt_config_file": self.basalt_config_file,
                "llama_dir": self._get_str("llama_dir"),
                "basalt_dir": self._get_var_str(self.basalt_cli_vars, "basalt_dir"),
                "basalt_extra_args": self._get_var_str(self.basalt_cli_vars, "extra_args"),
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(prefs, f, indent=2, ensure_ascii=False)
        except Exception:
            pass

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

    # ---- 统一控件生成，自动注册到指定变量字典与默认值字典 ----
    def _register_var(self, var_key, var, default_val, target_vars=None, target_defaults=None):
        vmap = self.vars if target_vars is None else target_vars
        dmap = self._defaults if target_defaults is None else target_defaults
        vmap[var_key] = var
        dmap[var_key] = default_val
        return var

    def _measure_right_col_metrics(self):
        """动态测量右侧按钮列与双端默认值提示的最大像素宽/高，确保所有输入框与模型文件选择框严格等宽。"""
        probe = ttk.Frame(self.root)
        btn = ttk.Button(probe, text="选择目录...", width=self._BROWSE_BTN_WIDTH)
        btn.pack()
        hint_lbls = []
        all_hints = set(_BASALT_DEFAULT_HINTS.values()) | set(_LLAMA_DEFAULT_HINTS.values())
        for text in all_hints:
            if text:
                lbl = ttk.Label(probe, text=text)
                lbl.pack()
                hint_lbls.append(lbl)
        probe.update_idletasks()
        col_w = max([btn.winfo_reqwidth()] + [lbl.winfo_reqwidth() for lbl in hint_lbls])
        btn_h = btn.winfo_reqheight()
        probe.destroy()
        return col_w, btn_h

    def _create_labeled_row(self, parent, label_text, default_val, var_key,
                            target_vars=None, target_defaults=None):
        """生成 标签 + 字符串变量 公共骨架，返回 (frame, var)。"""
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, padx=5, pady=2)
        ttk.Label(frame, text=label_text, width=self._LABEL_WIDTH, anchor=tk.W).pack(side=tk.LEFT, padx=(0, 5))
        var = self._register_var(var_key, tk.StringVar(value=default_val), default_val, target_vars, target_defaults)
        return frame, var

    def _pack_right_button(self, parent, text, command):
        slot = ttk.Frame(parent, width=self._right_col_width, height=self._right_btn_height)
        slot.pack_propagate(False)
        slot.pack(side=tk.LEFT)
        btn = ttk.Button(slot, text=text, command=command)
        btn.pack(fill=tk.BOTH, expand=True)
        return btn

    def _pack_hint_slot(self, parent, hint):
        slot = ttk.Frame(parent, width=self._right_col_width, height=1)
        slot.pack_propagate(False)
        slot.pack(side=tk.LEFT, fill=tk.Y)
        ttk.Label(slot, text=hint, anchor=tk.W, foreground="#777777").pack(fill=tk.BOTH, expand=True)

    def create_input_row(self, parent, label_text, default_val, var_key,
                         target_vars=None, target_defaults=None, hint=None):
        frame, var = self._create_labeled_row(parent, label_text, default_val, var_key, target_vars, target_defaults)
        entry = ttk.Entry(frame, textvariable=var, width=16)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5) if hint is not None else 0)
        if hint is not None:
            self._pack_hint_slot(frame, hint)
        return entry

    def create_combo_row(self, parent, label_text, values, default_val, var_key, readonly=False,
                         target_vars=None, target_defaults=None, hint=None):
        frame, var = self._create_labeled_row(parent, label_text, default_val, var_key, target_vars, target_defaults)
        cb = ttk.Combobox(frame, textvariable=var, values=list(values), width=16,
                          state="readonly" if readonly else "normal")
        cb.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5) if hint is not None else 0)
        if hint is not None:
            self._pack_hint_slot(frame, hint)
        return cb

    def create_enum_row(self, parent, label_text, var_key, readonly=True, hint=None):
        values, default_val = _ENUM_OPTIONS[var_key]
        if hint is None:
            hint = _LLAMA_DEFAULT_HINTS.get(var_key, "")
        return self.create_combo_row(parent, label_text, values, default_val, var_key, readonly=readonly, hint=hint)

    def create_check_row(self, parent, label_text, default_val, var_key,
                         target_vars=None, target_defaults=None):
        frame = ttk.Frame(parent)
        frame.pack(fill=tk.X, padx=5, pady=2)
        var = self._register_var(var_key, tk.BooleanVar(value=default_val), default_val, target_vars, target_defaults)
        chk = ttk.Checkbutton(frame, text=label_text, variable=var)
        chk.pack(anchor=tk.W)
        return chk

    def create_file_row(self, parent, label_text, default_val, var_key,
                        filetypes=(("All files", "*.*"),), initial_var_key=None,
                        target_vars=None, target_defaults=None, initial_var_map=None, on_picked=None):
        """生成 文件路径 + 浏览按钮 的行；返回 (entry, browse_button)"""
        frame, var = self._create_labeled_row(parent, label_text, default_val, var_key, target_vars, target_defaults)
        entry = ttk.Entry(frame, textvariable=var, width=15)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        ref_map = self.vars if initial_var_map is None else initial_var_map

        def browse_file():
            ref_path = self._get_var_str(ref_map, initial_var_key) if initial_var_key else ""
            init_dir = _resolve_initial_dir(ref_path, var.get())
            kwargs = {"filetypes": filetypes}
            if init_dir:
                kwargs["initialdir"] = init_dir
            filepath = filedialog.askopenfilename(**kwargs)
            if filepath:
                var.set(filepath)
                if on_picked is not None:
                    on_picked(filepath)

        btn = self._pack_right_button(frame, "浏览...", browse_file)
        return entry, btn

    def create_dir_row(self, parent, label_text, default_val, var_key,
                       target_vars=None, target_defaults=None):
        frame, var = self._create_labeled_row(parent, label_text, default_val, var_key, target_vars, target_defaults)
        entry = ttk.Entry(frame, textvariable=var, width=15)
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        def browse_dir():
            init_dir = _resolve_initial_dir(var.get())
            dirpath = filedialog.askdirectory(**({"initialdir": init_dir} if init_dir else {}))
            if dirpath:
                var.set(dirpath)

        self._pack_right_button(frame, "选择目录...", browse_dir)

    def _build_basalt_spec_rows(self, parent, fields, vmap, dmap):
        def _on_basalt_model_picked(filepath):
            alias_var = vmap.get("alias")
            if alias_var and not alias_var.get().strip():
                alias_var.set(os.path.splitext(os.path.basename(filepath))[0])

        for key, _sec, label, kind, extra, default in fields:
            hint = _BASALT_DEFAULT_HINTS.get(key, "")
            if kind in ("tri_bool", "combo_ro"):
                self.create_combo_row(parent, label, extra or (), default, key, readonly=True,
                                      target_vars=vmap, target_defaults=dmap, hint=hint)
            elif kind == "combo":
                self.create_combo_row(parent, label, extra or (), default, key, readonly=False,
                                      target_vars=vmap, target_defaults=dmap, hint=hint)
            elif kind == "dir":
                self.create_dir_row(parent, label, default, key,
                                    target_vars=vmap, target_defaults=dmap)
            elif kind == "file":
                self.create_file_row(parent, label, default, key,
                                     filetypes=extra or [("All files", "*.*")],
                                     initial_var_key="basalt_dir",
                                     initial_var_map=self.basalt_cli_vars,
                                     target_vars=vmap, target_defaults=dmap,
                                     on_picked=_on_basalt_model_picked if key == "model" else None)
            else:
                self.create_input_row(parent, label, default, key,
                                      target_vars=vmap, target_defaults=dmap, hint=hint)

    def _set_backend_switch_enabled(self, enabled):
        state = "normal" if enabled else "disabled"
        for rb in getattr(self, "_backend_radios", ()):
            try:
                rb.configure(state=state)
            except tk.TclError:
                pass

    def build_left_panel(self):
        # --- 0. 后端引擎切换 ---
        g_backend = ttk.LabelFrame(self.left_frame, text="推理后端引擎")
        g_backend.pack(fill=tk.X, padx=5, pady=(5, 2))
        row_be = ttk.Frame(g_backend)
        row_be.pack(fill=tk.X, padx=5, pady=4)
        ttk.Label(row_be, text="当前后端模式:").pack(side=tk.LEFT)
        opt_be = ttk.Frame(row_be)
        opt_be.pack(side=tk.LEFT, expand=True)
        rb_llama = ttk.Radiobutton(
            opt_be, text="llama.cpp (.gguf)", variable=self.backend_var, value="llama.cpp",
            command=lambda: self.switch_backend("llama.cpp"),
        )
        rb_llama.pack(side=tk.LEFT, padx=(0, 24))
        rb_basalt = ttk.Radiobutton(
            opt_be, text="Basalt (.basalt)", variable=self.backend_var, value="basalt",
            command=lambda: self.switch_backend("basalt"),
        )
        rb_basalt.pack(side=tk.LEFT)
        self._backend_radios = (rb_llama, rb_basalt)

        self.llama_panel = ttk.Frame(self.left_frame)
        self.basalt_panel = ttk.Frame(self.left_frame)

        self._build_llama_panel(self.llama_panel)
        self._build_basalt_panel(self.basalt_panel)

        self.llama_panel.pack(fill=tk.X, expand=True)

    def switch_backend(self, target_backend, update_config_label=True):
        prev = self._get_backend()
        target = "basalt" if target_backend == "basalt" else "llama.cpp"
        self.backend_var.set(target)
        if target == "basalt":
            self.llama_panel.pack_forget()
            self.basalt_panel.pack(fill=tk.X, expand=True)
            if update_config_label and hasattr(self, "lbl_config"):
                if not _is_basalt_v2_data(self._peek_json_if_exists(self.current_config_file)):
                    self.current_config_file = self.basalt_config_file or os.path.join(self._base_dir, "basalt_config.json")
                    if (
                        not self._basalt_initial_loaded
                        and not self._get_var_str(self.basalt_vars, "model")
                        and os.path.isfile(self.current_config_file)
                    ):
                        self.load_settings(self.current_config_file)
                self._basalt_initial_loaded = True
                self.lbl_config.config(text=f"当前配置: {os.path.basename(self.current_config_file)}")
        else:
            self.basalt_panel.pack_forget()
            self.llama_panel.pack(fill=tk.X, expand=True)
            if update_config_label and hasattr(self, "lbl_config"):
                if _is_basalt_v2_data(self._peek_json_if_exists(self.current_config_file)):
                    self.current_config_file = self.llama_config_file or os.path.join(self._base_dir, "llama_config.json")
                self.lbl_config.config(text=f"当前配置: {os.path.basename(self.current_config_file)}")
        if update_config_label and target != prev and not self._running:
            self._detect_token += 1
            if self._external_running:
                self._external_running = False
                try:
                    self.lbl_status.config(text="未运行", fg="red")
                    self.start_btn.config(text="▶ 启动服务器")
                except tk.TclError:
                    pass
                self.update_process_info(False)
            self._safe_after(50, self.check_existing_server)
        try:
            self.canvas.yview_moveto(0)
        except tk.TclError:
            pass

    def _peek_json_if_exists(self, path):
        if not path or not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None

    def _build_llama_panel(self, root_panel):
        # --- 1. 基础设置 ---
        g_basic = ttk.LabelFrame(root_panel, text="基础设置 (必填)")
        g_basic.pack(fill=tk.X, padx=5, pady=5)

        def _on_llama_model_picked(filepath):
            alias_var = self.vars.get("alias")
            if alias_var and not alias_var.get().strip():
                alias_var.set(os.path.splitext(os.path.basename(filepath))[0])

        self.create_dir_row(g_basic, "llama.cpp 所在目录:", "", "llama_dir")
        self.create_file_row(g_basic, "模型路径 (-m):", "", "model",
                             filetypes=[("GGUF Model", "*.gguf"), ("All files", "*.*")],
                             on_picked=_on_llama_model_picked)
        self.create_file_row(g_basic, "多模态投影文件 (--mmproj):", "", "mmproj",
                             filetypes=[("GGUF Projector", "*.gguf"), ("All files", "*.*")],
                             initial_var_key="model")
        chk_no_mmproj_offload = self.create_check_row(g_basic, "视觉模型交由CPU处理 (--no-mmproj-offload)", False, "no_mmproj_offload")

        def _update_mmproj_state(*_):
            state = "normal" if self._get_str("mmproj") else "disabled"
            try:
                chk_no_mmproj_offload.configure(state=state)
            except tk.TclError:
                pass

        self.vars["mmproj"].trace_add("write", _update_mmproj_state)
        _update_mmproj_state()
        self.create_input_row(g_basic, "模型别名 (-a, --alias):", "", "alias", hint=_LLAMA_DEFAULT_HINTS["alias"])
        self.create_input_row(g_basic, "API 密钥 (--api-key):", "", "api_key", hint="")
        self.create_input_row(g_basic, "监听地址 (--host):", "127.0.0.1", "host", hint="")
        self.create_input_row(g_basic, "监听端口 (--port):", "", "port", hint=_LLAMA_DEFAULT_HINTS["port"])

        # --- 2. 模型参数 ---
        g_model = ttk.LabelFrame(root_panel, text="模型参数")
        g_model.pack(fill=tk.X, padx=5, pady=5)
        self.create_combo_row(g_model, "上下文长度 (-c, --ctx-size):",
                              ("", "16384", "24576", "32768", "65536", "81920", "98304", "131072", "262144"),
                              "", "ctx", hint=_LLAMA_DEFAULT_HINTS["ctx"])
        self.create_input_row(g_model, "图像最小Tokens (--image-min-tokens):", "", "image_min_tokens", hint=_LLAMA_DEFAULT_HINTS["image_min_tokens"])
        self.create_input_row(g_model, "图像最大Tokens (--image-max-tokens):", "", "image_max_tokens", hint=_LLAMA_DEFAULT_HINTS["image_max_tokens"])
        self.create_input_row(g_model, "GPU加速层数 (-ngl):", "", "ngl", hint=_LLAMA_DEFAULT_HINTS["ngl"])
        self.create_check_row(g_model, "全量 MoE 专家置内存 (-cmoe)", False, "cmoe")
        entry_ncmoe = self.create_input_row(g_model, "CPU MoE专家层数 (-ncmoe):", "", "ncmoe", hint=_LLAMA_DEFAULT_HINTS["ncmoe"])
        self.create_input_row(g_model, "MoE 显存缓存 (--moe-cache-mib):", "", "moe_cache_mib", hint=_LLAMA_DEFAULT_HINTS["moe_cache_mib"])
        self.create_input_row(g_model, "MoE CPU分担 (--moe-cache-cpu-share):", "", "moe_cache_cpu_share", hint=_LLAMA_DEFAULT_HINTS["moe_cache_cpu_share"])
        self.create_input_row(g_model, "张量设备覆盖 (-ot, --override-tensor):", "", "override_tensor", hint="")

        def _update_moe_state(*_):
            state = "disabled" if self.vars["cmoe"].get() else "normal"
            try:
                entry_ncmoe.configure(state=state)
            except tk.TclError:
                pass

        self.vars["cmoe"].trace_add("write", _update_moe_state)
        _update_moe_state()
        self.create_input_row(g_model, "批处理大小 (-b):", "", "b", hint=_LLAMA_DEFAULT_HINTS["b"])
        self.create_input_row(g_model, "物理批处理大小 (-ub):", "", "ub", hint=_LLAMA_DEFAULT_HINTS["ub"])
        self.create_check_row(g_model, "允许上下文滑动 (--context-shift)", False, "context_shift")
        self.create_file_row(g_model, "LoRA 适配器 (--lora):", "", "lora",
                             filetypes=[("GGUF LoRA", "*.gguf"), ("All files", "*.*")],
                             initial_var_key="model")

        # --- 3. 推理/思考模式 ---
        g_reason = ttk.LabelFrame(root_panel, text="推理/思考模式")
        g_reason.pack(fill=tk.X, padx=5, pady=5)
        self.create_enum_row(g_reason, "推理模式 (--reasoning):", "reasoning")
        self.create_enum_row(g_reason, "思考力度 (--reasoning-effort):", "reasoning_effort")
        self.create_enum_row(g_reason, "思考格式 (--reasoning-format):", "reasoning_format")
        self.create_check_row(g_reason, "不保留历史思考 (--no-reasoning-preserve)", False, "no_reasoning_preserve")

        # --- 4. 性能与内存 ---
        g_perf = ttk.LabelFrame(root_panel, text="性能与内存")
        g_perf.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_perf, "CPU线程数 (-t):", "", "threads", hint=_LLAMA_DEFAULT_HINTS["threads"])
        self.create_input_row(g_perf, "批处理线程数 (-tb):", "", "threads_batch", hint=_LLAMA_DEFAULT_HINTS["threads_batch"])
        self.create_enum_row(g_perf, "Flash Attention (-fa):", "fa")
        self.create_enum_row(g_perf, "KV Cache 类型 K (-ctk):", "ctk")
        self.create_enum_row(g_perf, "KV Cache 类型 V (-ctv):", "ctv")
        self.create_check_row(g_perf, "优化/卸载KV缓存 (-kvo)", True, "kvo")
        self.create_enum_row(g_perf, "加载模式 (-lm, --load-mode):", "load_mode")
        self.create_enum_row(g_perf, "按需延迟加载 (-lzm, --lazy-mode):", "lazy_mode")
        self.create_input_row(g_perf, "缓存 RAM 限制 (--cache-ram):", "", "cache_ram", hint=_LLAMA_DEFAULT_HINTS["cache_ram"])
        self.create_input_row(g_perf, "上下文检查点 (--ctx-checkpoints):", "", "ctx_checkpoints", hint=_LLAMA_DEFAULT_HINTS["ctx_checkpoints"])

        # --- 5. 请求控制与模板 ---
        g_req = ttk.LabelFrame(root_panel, text="请求控制与模板")
        g_req.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_req, "并发槽位数 (-np, --parallel):", "", "np", hint=_LLAMA_DEFAULT_HINTS["np"])
        self.create_input_row(g_req, "空闲休眠超时 (--sleep-idle-seconds):", "", "sleep_idle_seconds", hint=_LLAMA_DEFAULT_HINTS["sleep_idle_seconds"])
        self.create_check_row(g_req, "启用向量嵌入 (--embedding)", False, "embedding")
        self.create_check_row(g_req, "启用重排序 (--reranking)", False, "reranking")
        self.create_check_row(g_req, "使用 Jinja 模板 (--jinja)", True, "jinja")
        self.create_file_row(g_req, "外部模板文件 (--chat-template-file):", "", "chat_template_file",
                             filetypes=[("Jinja Template", "*.jinja;*.jinja2;*.j2"), ("All files", "*.*")])
        self.create_input_row(g_req, "模板附加参数 (--chat-template-kwargs):", "", "kwargs", hint="")

        # --- 5b. 投机解码 ---
        g_spec = ttk.LabelFrame(root_panel, text="投机解码")
        g_spec.pack(fill=tk.X, padx=5, pady=5)
        self.create_enum_row(g_spec, "投机解码类型 (--spec-type):", "spec_type")

        entry_draft_model, btn_draft_model = self.create_file_row(
            g_spec, "草稿模型路径 (--spec-draft-model):", "", "draft_model",
            filetypes=[("GGUF Model", "*.gguf"), ("All files", "*.*")]
        )
        combo_draft_ngl = self.create_combo_row(g_spec, "草稿GPU层数 (-ngld, --spec-draft-ngl):",
                                                ("", "all", "99", "0"), "", "draft_ngl", readonly=False,
                                                hint=_LLAMA_DEFAULT_HINTS["draft_ngl"])
        entry_draft_max = self.create_input_row(g_spec, "草稿最大Tokens (--spec-draft-n-max):", "", "draft_max",
                                                hint=_LLAMA_DEFAULT_HINTS["draft_max"])
        entry_draft_p_min = self.create_input_row(g_spec, "草稿最小概率 (--spec-draft-p-min):", "", "draft_p_min",
                                                  hint=_LLAMA_DEFAULT_HINTS["draft_p_min"])

        self._ext_draft_widgets = (entry_draft_model, btn_draft_model, combo_draft_ngl)
        self._general_spec_entries = (entry_draft_max, entry_draft_p_min)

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
        g_sample = ttk.LabelFrame(root_panel, text="采样设置")
        g_sample.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_sample, "最大生成数 (-n, --n-predict):", "", "n_predict", hint=_LLAMA_DEFAULT_HINTS["n_predict"])
        self.create_input_row(g_sample, "温度 (--temp):", "", "temp", hint=_LLAMA_DEFAULT_HINTS["temp"])
        self.create_input_row(g_sample, "Top-P采样 (--top-p):", "", "top_p", hint=_LLAMA_DEFAULT_HINTS["top_p"])
        self.create_input_row(g_sample, "Top-K采样 (--top-k):", "", "top_k", hint=_LLAMA_DEFAULT_HINTS["top_k"])
        self.create_input_row(g_sample, "最小概率 (--min-p):", "", "min_p", hint=_LLAMA_DEFAULT_HINTS["min_p"])
        self.create_input_row(g_sample, "存在惩罚 (--presence-penalty):", "", "presence_penalty", hint=_LLAMA_DEFAULT_HINTS["presence_penalty"])
        self.create_input_row(g_sample, "重复惩罚 (--repeat-penalty):", "", "repeat_penalty", hint=_LLAMA_DEFAULT_HINTS["repeat_penalty"])
        self.create_input_row(g_sample, "DRY 惩罚系数 (--dry-multiplier):", "", "dry_multiplier", hint=_LLAMA_DEFAULT_HINTS["dry_multiplier"])
        self.create_input_row(g_sample, "随机种子 (-s, --seed):", "", "seed", hint=_LLAMA_DEFAULT_HINTS["seed"])

        # --- 7. 高级设置 ---
        g_adv = ttk.LabelFrame(root_panel, text="高级设置")
        g_adv.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_adv, "附加 CLI 参数 (兜底透传):", "", "extra_args", hint="")

    def _build_basalt_panel(self, root_panel):
        # 分组顺序严格对齐 llama.cpp：CLI 专属项归入对应组，仍不写入 config.json
        groups_by_title = {title: fields for title, fields in _BASALT_GROUPS}

        # --- 1. 基础设置 (必填) ---
        g_basic = ttk.LabelFrame(root_panel, text="基础设置 (必填)")
        g_basic.pack(fill=tk.X, padx=5, pady=5)
        self.create_dir_row(g_basic, "Basalt 目录 (CLI, 不写入 JSON):", "", "basalt_dir",
                            target_vars=self.basalt_cli_vars, target_defaults=self._basalt_cli_defaults)
        basic_fields = groups_by_title["基础设置 (必填)"]
        # 顺序对齐 llama.cpp: model -> vision -> alias -> api_key(CLI) -> host -> port
        self._build_basalt_spec_rows(g_basic, basic_fields[:3], self.basalt_vars, self._basalt_defaults)
        self.create_input_row(g_basic, "API 密钥 (--api-key, CLI):", "", "api_key",
                              target_vars=self.basalt_cli_vars, target_defaults=self._basalt_cli_defaults, hint="")
        self._build_basalt_spec_rows(g_basic, basic_fields[3:], self.basalt_vars, self._basalt_defaults)

        # --- 2~7. 其余核心配置组（与 llama.cpp 同序） ---
        for title, fields in _BASALT_GROUPS:
            if title == "基础设置 (必填)":
                continue
            grp = ttk.LabelFrame(root_panel, text=title)
            grp.pack(fill=tk.X, padx=5, pady=5)
            self._build_basalt_spec_rows(grp, fields, self.basalt_vars, self._basalt_defaults)

        # --- 8. 高级设置 ---
        g_adv = ttk.LabelFrame(root_panel, text="高级设置")
        g_adv.pack(fill=tk.X, padx=5, pady=5)
        self.create_input_row(g_adv, "附加 CLI 参数 (兜底透传):", "", "extra_args",
                              target_vars=self.basalt_cli_vars, target_defaults=self._basalt_cli_defaults, hint="")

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
        help_win.title("本地模型启动器参数详解与帮助 (llama.cpp / Basalt)")
        help_win.geometry("740x760")
        help_win.transient(self.root)
        help_win.grab_set()

        x = self.root.winfo_x() + (self.root.winfo_width() // 2) - 370
        y = self.root.winfo_y() + (self.root.winfo_height() // 2) - 380
        help_win.geometry(f"+{max(0, x)}+{max(0, y)}")

        txt = tk.Text(help_win, font=("Microsoft YaHei", 10), padx=15, pady=15, wrap=tk.WORD, bg="#f9f9f9")
        scrollbar = ttk.Scrollbar(help_win, command=txt.yview)
        txt.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        help_content = """=== 本地模型启动器 使用指南 (llama.cpp / Basalt 双引擎) ===

【后端引擎切换】
- 顶部可随时切换 llama.cpp (.gguf，启动默认) 与 Basalt (.basalt)，两套配置互不覆盖。
- 打开配置文件时自动识别 JSON 结构：含 "version": 2 或 "models" 数组自动切换到 Basalt 模式；旧版扁平 JSON 自动切回 llama.cpp 模式。

=== 第一部分：llama.cpp 启动器 使用指南 (最新版规范) ===
提示：输入框保持留空时不传对应 CLI 参数，由 llama-server 采用右侧灰字所示最新上游默认（-c 的 0 表示从模型读取；-1 表示关闭/不限/自动）。

1. 基础设置 (必填)
llama.cpp 所在目录： 存放 llama-server.exe（优先）或 llama.exe 的文件夹，也可直接指定可执行文件。
模型路径 (-m)： 大语言模型文件绝对路径（.gguf 格式）。
多模态投影文件 (--mmproj)： 视觉模型（LLaVA、Qwen-VL）的投射权重；纯文本模型保持为空。
视觉模型交CPU处理 (--no-mmproj-offload)： 勾选后将视觉投影模型交由 CPU 运算，节省 ~1.0-1.5GB 显存。
模型别名 (-a, --alias)： 映射模型对外名称（如 gpt-4o / default），留空时自动回退为模型文件名。
API 密钥 (--api-key)： 设置服务鉴权 Token，防误调或满足客户端鉴权必填项。
监听地址 (--host) 与 端口 (--port)： 默认 127.0.0.1 : 9931（新版 llama.cpp 上游默认端口；如旧配置或脚本约定 8080 可自行改回 8080）。

2. 模型参数
上下文长度 (-c, --ctx-size)： 模型最大上下文 Token 数（留空使用引擎默认）。
图像 Token 限制 (--image-min-tokens / --image-max-tokens)： 动态分辨率视觉模型单图 Token 上下限。
GPU 加速层数 (-ngl)： 卸载到 GPU 的层数，显存充裕填 99/999。
全量 MoE 专家置内存 (-cmoe)： 将全部 MoE 专家留存系统内存，配合 --moe-cache-mib 动态缓存热专家（启用后与 -ncmoe 互斥）。
CPU MoE 专家层数 (-ncmoe)： 仅将前 N 层 MoE 专家留存内存、其余层静态放入显存；可单独使用，也可叠加 --moe-cache-mib 缓存前 N 层热专家。
MoE 显存缓存 (--moe-cache-mib) / CPU分担 (--moe-cache-cpu-share)： 在显存中动态缓存热专家的 MiB 预算及未命中时的 CPU 分担比例（如 0.8），兼容 -cmoe 与 -ncmoe。
张量设备覆盖 (-ot, --override-tensor)： 按正则强制指定张量存放设备（如 per_layer_token_embd=CPU 将大模型 n-gram 记忆表留在内存）。
批处理大小 (-b / -ub)： -b 为逻辑 Batch，-ub 为物理硬件计算 Batch。
允许上下文滑动 (--context-shift)： 默认关闭；勾选后超长上下文将自动滑动窗口裁剪历史，不勾选则在超出上下文上限时报错/截断。
LoRA 适配器 (--lora)： 外挂 LoRA 适配器（.gguf）文件路径；留空表示不加载。支持浏览选择单个文件，或手动输入英文逗号分隔的多个路径（默认权重 1.0）。

3. 推理/思考模式
推理模式 (--reasoning)： auto / on / off。
思考力度 (--reasoning-effort)： default / minimal / low / medium / high / xhigh / max。
思考格式 (--reasoning-format)： auto / none / deepseek / deepseek-legacy。
不保留历史思考 (--no-reasoning-preserve)： 剥离历史轮次中的 <think> 思考过程，节省长对话上下文与 KV 显存（可能降低前缀缓存命中率，默认不勾选）。

4. 性能与内存
CPU 线程数 (-t / -tb)： 生成线程与 Batch 提示词处理线程数。
Flash Attention (-fa)： 闪烁注意力（推荐 auto / on），大幅降低显存并提速。
KV Cache 类型 (-ctk / -ctv)： 上下文量化（留空使用引擎默认；支持 f16/q8_0/bf16/q4_0/q4_1/q5_0/q5_1/iq4_nl/f32）。
优化/卸载 KV 缓存 (-kvo)： 默认开启；取消勾选将显式传 --no-kv-offload 禁用卸载。
加载模式 (-lm, --load-mode)： auto / none / mmap / mlock / mmap+mlock / dio。
按需延迟加载 (-lzm, --lazy-mode)： auto / on / off，大模型在 mmap 下按需读取层嵌入张量，大幅降低物理 RAM 占用。
缓存 RAM 限制 (--cache-ram)： 限制主机缓存 RAM（设为 0 可关闭内存缓存）。
上下文检查点 (--ctx-checkpoints)： 长上下文回退与分支检查点数（默认 32）。

5. 请求控制与模板
并发槽位数 (-np)： 并发处理槽位数（默认 -1 即 auto，启动时按 4 槽位并启用统一 KV 缓存；单用户推荐 1）。
空闲休眠超时 (--sleep-idle-seconds)： 连续空闲 N 秒后自动将模型置入休眠（降功耗降温），新请求到来自动毫秒级唤醒。
向量嵌入 / 重排序 (--embedding / --reranking)： 分别开启 Embedding 向量接口或 Rerank 重排接口（常规对话模型留空不勾选）。
使用 Jinja 模板 (--jinja)： 默认开启；取消勾选将传 --no-jinja。
外部模板文件 (--chat-template-file)： 指定自定义外部 Jinja 模板文件（如 deepseek 格式模板）。
模板附加参数 (--chat-template-kwargs)： 向 Jinja 对话模板传递 JSON 附加参数（如控制特定模板开关）。

5b. 投机解码 (Speculative Decoding)
投机解码类型 (--spec-type)：
  - draft-mtp: 多 Token 预测（如 Ornith/DeepSeek 内置头可留空草稿路径；Qwen4-35B-A3B 需在 --spec-draft-model 指定独立 mtp-*.gguf 并设 --spec-draft-ngl all）。
  - draft-simple / draft-eagle3 / draft-dflash / draft-dflash2: 外挂轻量小草稿模型 (--spec-draft-model)。
  - ngram-mod / ngram-simple: 纯 CPU 零显存开销的 N-gram 自推测加速。
草稿GPU层数 (-ngld, --spec-draft-ngl)： 外挂草稿/MTP 模型卸载到 GPU 的层数（推荐填 all 或 99；内置头留空）。
草稿最小概率 (--spec-draft-p-min)： 投机置信度门限（外挂小草稿建议 0.5~0.6，内置MTP/大步长建议 0.75~0.80），低于此概率提前退出，避免无效草稿拖慢速度。
草稿最大 Tokens (--spec-draft-n-max)： 单步投机最大生成数量。

6. 采样设置
最大生成数 (-n, --n-predict)： 单次响应最大生成 Token 数（-1 表示不限制）。
温度 (--temp) / Top-P / Top-K / Min-P： 标准核采样与最小概率门限。
存在惩罚 (--presence-penalty)： 对已出现过的 Token 施加固定惩罚，抑制思考循环与主题复读（通常设 0.0~1.5）。
重复惩罚 (--repeat-penalty)： 传统乘除式重复抑制系数（1.00 表示关闭，Qwen 建议保持 1.00）。
DRY 惩罚系数 (--dry-multiplier)： 重复序列指数惩罚总强度（默认 0 关闭；易复读的写作/小量化模型可试 0.8，代码/表格/排版任务建议留空或 0；dry-base/dry-allowed-length 按需走附加参数）。
随机种子 (-s, --seed)： 固定随机数种子以复现结果（-1 表示每次随机）。

7. 高级设置
附加 CLI 参数 (兜底透传)： 直接向 llama-server 追加未在界面列出的命令行选项（如新增参数或实验性开关），按空格拆分并支持引号，追加于命令末尾。

=== 第二部分：Basalt 模式使用说明 (v2) ===
直接读写标准 Basalt v2 配置 JSON (version: 2, models[], engine{}, server{})，并以：
  bin\\basalt.exe serve --config <config.json> [CLI参数]
在 Basalt 根目录（含 serve/ 的目录）下启动。
提示：输入框保持留空时不会写入 config.json，运行时由 Basalt 采用右侧灰字所示的官方默认或模型包内置默认（避免硬编码覆盖架构默认值）。

1. 基础设置 (必填)
Basalt 目录 (CLI, 不写入 JSON)： 选择 Basalt 根目录或其 bin 目录，也可直接指定 basalt.exe。
模型文件 (model) / 模型别名 (alias) / 监听地址 (host) / 监听端口 (port)： 含义与用法参考 llama.cpp 第 1 节（模型为单文件 *.basalt 包，视觉投影/Tokenizer/模板通常已内置）。
视觉模式 (vision)： off（关闭）/ dynamic（借用专家缓存槽位编码图像，空闲不占显存）/ cpu（纯 CPU 运算，参考 llama.cpp 第 1 节 `--no-mmproj-offload`）。
API 密钥 (--api-key, CLI)： 用法参考 llama.cpp（Basalt 须由命令行追加，不写入 config JSON）。

2. 模型参数
上下文长度 (max-context)： 用法参考 llama.cpp 第 2 节（随模型包默认，常见如 8192 或 32768~262144）。
显存专家槽位数 (expert-cache)： 常驻显存的专家槽位上限，auto（默认）按扣除显存预留后的剩余显存自动填充；若填精确整数且超出可用显存，引擎会直接拒绝启动（不会自动缩减）。
专家文件映射 (mmap-experts)： 三态开关（留空=默认关闭，true=启用文件映射读取非显存专家，显著降低物理内存占用）。
常驻内存上限 (resident-budget-gib)： 限制锁页常驻系统内存的 MoE 专家最大容量（GiB）；带热点配置时常驻默认已开启，留空由引擎自动占用安全余量。不可挤压低于“内存预留”底线，否则拒绝启动。如需退回文件映射请留空并将“专家文件映射 (mmap-experts)”设为 true。
专家热点配置 (expert-profile) / 热点保存路径 (expert-profile-save)： 两者均为 *.prof 热点布局路径；若“热点保存路径”指向的文件已存在，启动时会自动读取它作为初始布局，通常无需再重复填写“专家热点配置”（仅当加载只读预设且不希望写回覆盖时才分开设置）。
N-gram 读取 (ple-io)： direct（默认，SSD 直读，节省系统内存）或 ram（启动时全表锁页载入内存，读取更快）。

3. 推理/思考模式
思考力度 (reasoning-effort)： 用法参考 llama.cpp 第 3 节（设为 none 可关闭思考）。
思考预算 (reasoning-budget-tokens) / 循环截断 (thinking-loop-tokens)： config 层 0 表示不设固定上限（按 answer-room auto 自动预留约 25% 回答空间、约 75% 给思考，如 262k 上下文下约为 196k）；如需默认关闭思考请将 reasoning-effort 设为 none（注意：请求级 reasoning_budget_tokens: 0 才表示单次关闭思考）。thinking-loop-tokens 默认 256，连续重复同一 Token 时强制结束思考。

4. 性能与内存
KV Cache 精度 (kv)： 用法参考 llama.cpp 第 4 节（按模型架构支持 fp16 / int8 / nvfp4 / q4_0 / k8v4 / k8v5 / fp8）。
KV 池共享 (kv-pool)： 可选 true（按需动态分配 KV 池）/ false（各槽位固定预分配全上下文）/ full（按满额上下文分配），也可手动填写 token 下限（如 300000 或 1M）。
显存预留 (vram-reserve-mib)： 为计算图、草稿缓冲与输出头预留的显存下限（随模型包默认，常见如 700，最低 256），防显存溢出。
内存预留 (ram-reserve-mib)： 为系统保留的物理内存下限（默认 2048，0=关闭保护）。
按需延迟加载 (lazy)： 三态选项（留空=使用 Basalt 默认，true=显式开启，false=显式关闭）。
检查点池 (checkpoint-pool-mib)： 用法参考 llama.cpp 第 4 节 `--ctx-checkpoints` / `--cache-ram`，共享锁页检查点内存池（默认高达 4096 MiB）；内存紧张或提高常驻专家上限时建议调小（如 512~1024），但不得低于 2 个检查点容量以免报错。
会话 RAM 缓存 (conversation-cache-mib) / 会话磁盘缓存 (conversation-cache-disk-mib) / 会话缓存目录 (conversation-cache-dir)： 多轮长对话停放与恢复缓存，分别控制主机内存预算、磁盘溢出预算与落盘目录；不设或留空则使用引擎默认。

5. 请求控制
并发槽位数 (max-running)： 用法参考 llama.cpp 第 5 节 `-np`。
空闲卸载秒数 (idle-unload)： 用法参考 llama.cpp 第 5 节空闲休眠超时，连续空闲 N 秒后卸载模型释放显存，新请求到来时重新加载；支持填 off 显式关闭。

6. 投机解码
草稿器类型 (drafter) / 投机验证窗口 (spec)： 用法参考 llama.cpp 第 5b 节；Basalt 草稿器已内置于 .basalt 包（支持 dflash2 / mtp / dspark，也可手动输入其他名称），spec 设为 0 或 1 关闭投机解码，大于 1 为最大验证步长，留空使用模型包默认。

7. 采样设置
温度 / Top-P / Top-K / Min-P / 存在惩罚 / 重复惩罚 / 随机种子： 用法参考 llama.cpp 第 6 节（作为请求未传采样参数时的默认值；注意 Basalt 重复惩罚键名为 repetition-penalty，1 表示关闭，存在惩罚 0 表示关闭）。

8. 高级设置
附加 CLI 参数 (兜底透传)： 透传其余未列出的 CLI 选项（如 --python、--api-key-file、--more-samplers on、--totals-reset、--gbnf-grammar on 等），不写入 config.json。

9. 无损兼容说明
加载任意标准 v2 basalt_config.json 时，界面未列出的扩展键名及多模型额外条目会无损保留，保存时不丢失；若启动前界面有未保存修改，启动器会在工作区 tmp/ 自动生成绝对路径版运行配置。
"""
        txt.insert(tk.END, help_content)
        txt.config(state=tk.DISABLED)

    def open_webui(self):
        host, port = self._active_host_port if (self._running and self._active_host_port) else self._current_host_port()
        url = f"http://{host}:{port}"
        if not self.detect_server(host, port):
            if self._running and not self._server_ready:
                messagebox.showinfo("提示", "服务端口尚未就绪，请稍候片刻再打开控制台。")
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

    def _build_basalt_config_dict(self):
        """将当前精简单模型 Basalt UI 状态序列化为标准 Basalt v2 配置字典（保持原属分区与未知键）。"""
        server = {}
        engine = {}
        entry = {}

        for key, spec in _BASALT_SPEC_MAP.items():
            default_sec, kind = spec[1], spec[3]
            raw = self._get_var_str(self.basalt_vars, key)
            parsed = _basalt_parse_value(raw, kind, key=key)
            if parsed is None:
                continue
            target_sec = self._basalt_field_origin.get(key, default_sec)
            if target_sec == "server":
                server[key] = parsed
            elif target_sec == "engine":
                engine[key] = parsed
            else:
                entry[key] = parsed

        for k, v in self._basalt_model_extras.items():
            if k not in entry and v is not None and (not isinstance(v, str) or v.strip()):
                entry[k] = v
        for k, v in self._basalt_engine_extras.items():
            if k not in engine:
                engine[k] = v
        for k, v in self._basalt_server_extras.items():
            if k not in server:
                server[k] = v

        cfg = {"version": 2, "models": [entry] + list(self._basalt_extra_models)}
        if engine:
            cfg["engine"] = engine
        if server:
            cfg["server"] = server
        return cfg

    def _load_basalt_config_dict(self, config_data, source_path=None):
        """将 Basalt v2 JSON 对象加载到单模型 UI，自动归并 models[0]/engine 并保留未知键与其余模型条目。"""
        self._reset_basalt_to_defaults()
        server = config_data.get("server") or {}
        engine = config_data.get("engine") or {}
        entries = config_data.get("models") or [{}]
        entry0 = entries[0] if isinstance(entries, list) and entries and isinstance(entries[0], dict) else {}

        if isinstance(entries, list) and len(entries) > 1:
            self._basalt_extra_models = [e for e in entries[1:] if isinstance(e, dict)]
            self.enqueue_log(
                f"[系统] 当前为精简单模型模式，检测到 {len(entries)} 个模型条目，已载入第 1 个（其余 {len(self._basalt_extra_models)} 个保存时无损保留）。\n"
            )

        if isinstance(server, dict):
            for k, v in server.items():
                spec = _BASALT_SPEC_MAP.get(k)
                if spec and spec[1] == "server" and k in self.basalt_vars:
                    self._basalt_field_origin[k] = "server"
                    self.basalt_vars[k].set(_basalt_format_value(v, spec[3]))
                else:
                    self._basalt_server_extras[k] = v

        if isinstance(engine, dict):
            for k, v in engine.items():
                spec = _BASALT_SPEC_MAP.get(k)
                if spec and spec[1] != "server" and k in self.basalt_vars and k not in entry0:
                    self._basalt_field_origin[k] = "engine"
                    self.basalt_vars[k].set(_basalt_format_value(v, spec[3]))
                else:
                    self._basalt_engine_extras[k] = v

        for k, v in entry0.items():
            spec = _BASALT_SPEC_MAP.get(k)
            if spec and spec[1] != "server" and k in self.basalt_vars:
                self._basalt_field_origin[k] = "models"
                self.basalt_vars[k].set(_basalt_format_value(v, spec[3]))
            else:
                self._basalt_model_extras[k] = v

        # 若尚未配置 basalt_dir 且配置文件所在目录存在 basalt.exe，则自动填充
        if source_path and not self._get_var_str(self.basalt_cli_vars, "basalt_dir"):
            cfg_dir = os.path.dirname(os.path.abspath(source_path))
            exe_name = "basalt.exe" if os.name == "nt" else "basalt"
            if os.path.isfile(os.path.join(cfg_dir, "bin", exe_name)) or os.path.isfile(os.path.join(cfg_dir, exe_name)):
                self.basalt_cli_vars["basalt_dir"].set(cfg_dir)

    def _reset_basalt_to_defaults(self):
        for k, val in self._basalt_defaults.items():
            if k in self.basalt_vars:
                self.basalt_vars[k].set(val)
        self._basalt_field_origin = {}
        self._basalt_model_extras = {}
        self._basalt_extra_models = []
        self._basalt_server_extras = {}
        self._basalt_engine_extras = {}

    def save_settings(self):
        backend = self._get_backend()
        default_name = "basalt_config.json" if backend == "basalt" else "llama_config.json"
        initial_dir = os.path.dirname(os.path.abspath(self.current_config_file)) if self.current_config_file else "."
        initial_file = os.path.basename(self.current_config_file) if self.current_config_file else default_name

        if backend == "basalt":
            try:
                config_data = self._build_basalt_config_dict()
            except ValueError as e:
                messagebox.showerror("参数格式错误", f"Basalt 配置校验失败:\n{str(e)}")
                return
        else:
            config_data = {k: v.get() for k, v in self.vars.items()}

        filepath = filedialog.asksaveasfilename(
            title="保存配置文件",
            initialdir=initial_dir,
            defaultextension=".json",
            initialfile=initial_file,
            filetypes=[("JSON 配置文件", "*.json"), ("所有文件", "*.*")],
        )
        if filepath:
            try:
                with open(filepath, "w", encoding="utf-8") as f:
                    json.dump(config_data, f, indent=2 if backend == "basalt" else 4, ensure_ascii=False)
                self.current_config_file = filepath
                if backend == "basalt":
                    self.basalt_config_file = filepath
                else:
                    self.llama_config_file = filepath
                self.lbl_config.config(text=f"当前配置: {os.path.basename(filepath)}")
                self._save_launcher_prefs()
                messagebox.showinfo("成功", f"配置已成功保存至：\n{os.path.basename(filepath)}")
                self.enqueue_log(f"[系统] 已切换并保存配置 ({backend}): {os.path.basename(filepath)}\n")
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

            if _is_basalt_v2_data(config_data):
                self.switch_backend("basalt", update_config_label=False)
                self._load_basalt_config_dict(config_data, source_path=filepath)
                self._basalt_initial_loaded = True
                self.current_config_file = filepath
                self.basalt_config_file = filepath
                self.lbl_config.config(text=f"当前配置: {os.path.basename(filepath)}")
                self._save_launcher_prefs()
                self.enqueue_log(f"[系统] 已加载 Basalt v2 配置: {os.path.basename(filepath)}\n")
                return

            # llama.cpp 配置加载路径（保留旧版兼容迁移，且不抹除全局 prefs 的 llama_dir）
            prev_llama_dir = self._get_str("llama_dir")
            self.switch_backend("llama.cpp", update_config_label=False)
            self._reset_to_defaults()

            # 兼容旧版配置迁移：no_context_shift -> context_shift（官方默认均为关闭滑动）
            if "context_shift" not in config_data and "no_context_shift" in config_data:
                self.vars["context_shift"].set(False)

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

            if not self._get_str("llama_dir") and prev_llama_dir:
                self.vars["llama_dir"].set(prev_llama_dir)
            self.current_config_file = filepath
            self.llama_config_file = filepath
            self.lbl_config.config(text=f"当前配置: {os.path.basename(filepath)}")
            self._save_launcher_prefs()
            self.enqueue_log(f"[系统] 已加载配置: {os.path.basename(filepath)}\n")
        except Exception as e:
            self.enqueue_log(f"[系统] 读取配置文件失败: {str(e)}\n")

    def _read_current_basalt_disk_cfg(self):
        if not self.current_config_file or not os.path.isfile(self.current_config_file):
            return None
        disk = self._peek_json_if_exists(self.current_config_file)
        return disk if _is_basalt_v2_data(disk) else None

    def _basalt_base_dir(self, exe_path=None, disk_cfg=None):
        if disk_cfg is None:
            disk_cfg = self._read_current_basalt_disk_cfg()
        if disk_cfg is not None:
            return os.path.dirname(os.path.abspath(self.current_config_file))
        if exe_path:
            wdir = _basalt_work_dir(exe_path)
            if wdir:
                return wdir
        return os.path.dirname(os.path.abspath(__file__))

    def _basalt_config_matches_disk(self, cfg_dict, disk_cfg=None):
        if disk_cfg is None:
            disk_cfg = self._read_current_basalt_disk_cfg()
        if disk_cfg is None:
            return False

        # 规范化对比（忽略空 engine/server 与键顺序差异）
        def _norm(d):
            out = {"version": d.get("version", 2), "models": d.get("models", [])}
            if d.get("engine"):
                out["engine"] = d["engine"]
            if d.get("server"):
                out["server"] = d["server"]
            return out

        return _norm(cfg_dict) == _norm(disk_cfg)

    def _absolutize_basalt_cfg(self, cfg_dict, base_dir):
        """生成深拷贝后的 Basalt 运行配置，将相对路径转为绝对路径。"""
        runtime_cfg = json.loads(json.dumps(cfg_dict))
        for entry in runtime_cfg.get("models", []):
            for k in list(entry.keys()):
                if k in _BASALT_REL_PATH_KEYS and isinstance(entry[k], str):
                    entry[k] = _absolutize_basalt_path(entry[k], base_dir)
        for sec_key in ("engine", "server"):
            sec = runtime_cfg.get(sec_key)
            if not isinstance(sec, dict):
                continue
            for k in list(sec.keys()):
                if k not in _BASALT_REL_PATH_KEYS:
                    continue
                if isinstance(sec[k], str):
                    sec[k] = _absolutize_basalt_path(sec[k], base_dir)
                elif isinstance(sec[k], list):
                    sec[k] = [_absolutize_basalt_path(item, base_dir) if isinstance(item, str) else item for item in sec[k]]
        return runtime_cfg

    def _write_basalt_runtime_config(self, cfg_dict, base_dir, port, target_path=None):
        """将绝对路径化后的 Basalt 配置写入指定路径或 tmp/ 运行时 JSON。"""
        if target_path is None:
            tmp_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tmp")
            os.makedirs(tmp_dir, exist_ok=True)
            safe_port = "".join(c for c in str(port) if c.isalnum()) or "8080"
            target_path = os.path.join(tmp_dir, f"basalt_runtime_{safe_port}.json")

        runtime_cfg = self._absolutize_basalt_cfg(cfg_dict, base_dir)
        with open(target_path, "w", encoding="utf-8") as f:
            json.dump(runtime_cfg, f, indent=2, ensure_ascii=False)
        return target_path

    def build_basalt_command(self, allow_write_runtime=True, cfg_dict=None, disk_cfg=None, cfg_path_override=None):
        """构建 Basalt 完全配置模式命令，返回 (cmd_list, config_path, is_runtime_tmp)。"""
        exe_path = _resolve_basalt_exe(self._get_var_str(self.basalt_cli_vars, "basalt_dir"))
        if cfg_dict is None:
            cfg_dict = self._build_basalt_config_dict()
        if disk_cfg is None:
            disk_cfg = self._read_current_basalt_disk_cfg()
        _, port = self._current_host_port()

        if cfg_path_override:
            cfg_path = os.path.abspath(cfg_path_override)
            is_runtime_tmp = False
        elif self._basalt_config_matches_disk(cfg_dict, disk_cfg=disk_cfg):
            cfg_path = os.path.abspath(self.current_config_file)
            is_runtime_tmp = False
        elif allow_write_runtime:
            base_dir = self._basalt_base_dir(exe_path, disk_cfg=disk_cfg)
            cfg_path = self._write_basalt_runtime_config(cfg_dict, base_dir, port)
            is_runtime_tmp = True
        else:
            cfg_path = os.path.abspath(self.current_config_file or self.basalt_config_file or "basalt_config.json")
            is_runtime_tmp = False

        cmd = [exe_path, "serve", "--config", cfg_path]

        api_key = self._get_var_str(self.basalt_cli_vars, "api_key")
        if api_key:
            cmd.extend(["--api-key", api_key])

        extra_raw = self._get_var_str(self.basalt_cli_vars, "extra_args")
        extras = _parse_extra_cli_args(extra_raw)
        if extras:
            cmd.extend(extras)

        # 默认关闭 .totals.json 统计落盘（若配置或附加 CLI 参数显式指定了 totals-file 则尊重原设置）
        server_cfg = cfg_dict.get("server") or {}
        has_cfg_totals = any(str(k).strip().lower().replace("_", "-") == "totals-file" for k in server_cfg)
        has_cli_totals = any(tok == "--totals-file" or tok.startswith("--totals-file=") for tok in extras)
        if not has_cfg_totals and not has_cli_totals:
            cmd.extend(["--totals-file", "none"])

        return cmd, cfg_path, is_runtime_tmp

    def build_command(self):
        if self._get_backend() == "basalt":
            cmd, _, _ = self.build_basalt_command(allow_write_runtime=True)
            return cmd

        llama_dir = self._get_str("llama_dir") or "."

        # 优先选用专用的 llama-server，避免传非法子命令
        if os.path.isfile(llama_dir):
            server_exe = os.path.abspath(llama_dir)
            cmd = [server_exe] if "llama-server" in os.path.basename(server_exe).lower() else [server_exe, "serve"]
        else:
            server_bin = "llama-server.exe" if os.name == 'nt' else "llama-server"
            cli_bin = "llama.exe" if os.name == 'nt' else "llama"
            server_candidate = os.path.join(llama_dir, server_bin)
            cli_candidate = os.path.join(llama_dir, cli_bin)
            if os.path.isfile(server_candidate):
                cmd = [server_candidate]
            elif os.path.isfile(cli_candidate):
                cmd = [cli_candidate, "serve"]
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
            ("context_shift", "--context-shift", True),
            ("ngl", "-ngl", False),
            ("cmoe", "-cmoe", True),
            ("ncmoe", "-ncmoe", False),
            ("moe_cache_mib", "--moe-cache-mib", False),
            ("moe_cache_cpu_share", "--moe-cache-cpu-share", False),
            ("override_tensor", "-ot", False),
            ("b", "-b", False),
            ("ub", "-ub", False),
            ("lora", "--lora", False),
            # --- 性能与内存 ---
            ("threads", "-t", False),
            ("threads_batch", "-tb", False),
            ("fa", "-fa", False),
            ("ctk", "-ctk", False),
            ("ctv", "-ctv", False),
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
            ("repeat_penalty", "--repeat-penalty", False),
            ("dry_multiplier", "--dry-multiplier", False),
            ("seed", "-s", False),
            # --- 模板 ---
            ("chat_template_file", "--chat-template-file", False),
            ("kwargs", "--chat-template-kwargs", False),
            # --- 投机解码 ---
            ("spec_type", "--spec-type", False),
            ("draft_model", "--spec-draft-model", False),
            ("draft_ngl", "--spec-draft-ngl", False),
            ("draft_max", "--spec-draft-n-max", False),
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
            if var_key in ("draft_max", "draft_p_min") and not is_spec:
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

        extras = _parse_extra_cli_args(self._get_str("extra_args"))
        if extras:
            cmd.extend(extras)

        return cmd

    def export_script(self):
        backend = self._get_backend()
        base_name = os.path.splitext(os.path.basename(self.current_config_file))[0] if self.current_config_file else "server"
        prefix = "start_basalt" if backend == "basalt" else "start_server"
        default_bat_name = f"{prefix}_{base_name}.bat"
        initial_dir = os.path.dirname(os.path.abspath(self.current_config_file)) if self.current_config_file else "."

        basalt_cfg_dict = None
        basalt_disk_cfg = None
        if backend == "basalt":
            try:
                basalt_cfg_dict = self._build_basalt_config_dict()
                basalt_disk_cfg = self._read_current_basalt_disk_cfg()
            except Exception as e:
                messagebox.showerror("导出失败", f"构建 Basalt 配置失败:\n{str(e)}")
                return

        filepath = filedialog.asksaveasfilename(
            title="导出独立 BAT 脚本",
            initialdir=initial_dir,
            initialfile=default_bat_name,
            defaultextension=".bat",
            filetypes=[("BAT 批处理脚本", "*.bat"), ("所有文件", "*.*")],
        )
        if not filepath:
            return

        try:
            companion_cfg = None
            if backend == "basalt":
                exe_path = _resolve_basalt_exe(self._get_var_str(self.basalt_cli_vars, "basalt_dir"))
                if self._basalt_config_matches_disk(basalt_cfg_dict, disk_cfg=basalt_disk_cfg):
                    cmd_list, _, _ = self.build_basalt_command(
                        allow_write_runtime=False, cfg_dict=basalt_cfg_dict, disk_cfg=basalt_disk_cfg
                    )
                else:
                    # 未保存修改时，在 .bat 同级生成独立配套 JSON，避免引用易被覆写的 tmp/ 运行时配置
                    bat_stem = os.path.splitext(filepath)[0]
                    companion_cfg = f"{bat_stem}.config.json"
                    base_dir = self._basalt_base_dir(exe_path, disk_cfg=basalt_disk_cfg)
                    _, port = self._current_host_port()
                    self._write_basalt_runtime_config(
                        basalt_cfg_dict, base_dir, port, target_path=companion_cfg
                    )
                    cmd_list, _, _ = self.build_basalt_command(
                        allow_write_runtime=False, cfg_dict=basalt_cfg_dict,
                        disk_cfg=basalt_disk_cfg, cfg_path_override=companion_cfg,
                    )
                work_dir = _basalt_work_dir(cmd_list[0])
                title_line = "Basalt 启动脚本"
            else:
                cmd_list = self.build_command()
                exe_path = cmd_list[0]
                work_dir = os.path.dirname(os.path.abspath(exe_path)) if os.path.exists(exe_path) else ""
                title_line = "Llama 启动脚本"

            safe_cmd = [_quote_bat_arg(item) for item in cmd_list]

            script_content = f"@echo off\nchcp 65001 > nul\ntitle {title_line}\n\n"
            if work_dir:
                safe_work_dir = work_dir.replace("%", "%%")
                script_content += f'cd /d "{safe_work_dir}"\n\n'
            script_content += " ".join(safe_cmd) + "\n\npause"

            with open(filepath, "w", encoding="utf-8") as f:
                f.write(script_content)

            extra_msg = f"\n配套配置：{os.path.basename(companion_cfg)}" if companion_cfg else ""
            messagebox.showinfo("成功", f"已成功导出启动脚本：\n{os.path.basename(filepath)}{extra_msg}")
            self.enqueue_log(f"[系统] 已生成独立启动脚本: {filepath}\n")
            if companion_cfg:
                self.enqueue_log(f"[系统] 已生成独立配套配置: {companion_cfg}\n")
        except Exception as e:
            messagebox.showerror("失败", f"生成脚本失败:\n{str(e)}")

    def _current_host_port(self):
        if self._get_backend() == "basalt":
            host = self._get_var_str(self.basalt_vars, "host") or "127.0.0.1"
            port = self._get_var_str(self.basalt_vars, "port") or "8080"
        else:
            host = self._get_str("host") or "127.0.0.1"
            port = self._get_str("port") or "9931"
        if host in ("0.0.0.0", "::", ""):
            host = "127.0.0.1"
        return host, port

    def detect_server(self, host=None, port=None):
        if host is None or port is None:
            host, port = self._current_host_port()
        try:
            with socket.create_connection((host, int(port)), timeout=0.3):
                return True
        except (OSError, ValueError):
            return False

    def check_existing_server(self):
        # 在主线程读取 Tk 变量，避免子线程跨线程访问 StringVar
        host, port = self._current_host_port()
        self._detect_token += 1
        token = self._detect_token

        def _worker():
            if not self.detect_server(host, port):
                return
            pid = self._find_pid_on_port(port)

            def _update_ui():
                if self._is_destroyed or token != self._detect_token or self._running:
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
                capture_output=True, text=True, timeout=5,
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
                    capture_output=True, text=True, timeout=5,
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
        self._save_launcher_prefs()
        is_internal = bool(self._running and self._current_proc and self._current_proc.poll() is None)
        is_external = bool(self._external_running)

        if is_internal or is_external:
            host, port = (
                self._active_host_port
                if (is_internal and self._active_host_port)
                else self._current_host_port()
            )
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
                        # 严禁全局 taskkill /IM，避免误杀其他端口上的服务实例
                        self.enqueue_log(f"[警告] 未定位到端口 {port} 的进程 PID，已跳过强制终止以避免误杀其他实例。\n")
        else:
            try:
                self.root.withdraw()
            except Exception:
                pass

        self._is_destroyed = True
        self._run_token += 1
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
            self._run_token += 1
            if self._current_proc and self._current_proc.poll() is None:
                self._kill_internal_proc()
            self._server_ready = False
            self._active_backend = None
            self._active_host_port = None
            self._set_backend_switch_enabled(True)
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

    def _on_server_ready(self, token=None):
        if self._server_ready or not self._running or self._is_destroyed:
            return
        if token is not None and token != self._run_token:
            return
        self._server_ready = True
        try:
            self.lbl_status.config(text="运行中 (已就绪)", fg="green")
        except tk.TclError:
            pass
        self.enqueue_log("\n[系统] ✅ 模型已加载完成，HTTP/Web 服务已就绪！\n")

    def _update_loading_status(self, text, token=None):
        if self._server_ready or not self._running or self._is_destroyed:
            return
        if token is not None and token != self._run_token:
            return
        try:
            self.lbl_status.config(text=text, fg="orange")
        except tk.TclError:
            pass

    def _validate_basalt_before_start(self):
        """校验 Basalt 可执行文件、认证与模型路径，失败弹窗并记录日志，返回 (cmd, work_dir, bin_dir) 或 None。"""
        exe_path = _resolve_basalt_exe(self._get_var_str(self.basalt_cli_vars, "basalt_dir"))
        if not os.path.isfile(exe_path):
            messagebox.showerror(
                "程序未找到",
                f"未找到 Basalt 可执行程序：\n{exe_path}\n请检查 Basalt 根目录或可执行文件设置。",
            )
            self.enqueue_log(f"[错误] 未找到 Basalt 可执行文件: {exe_path}\n")
            return None

        api_key = self._get_var_str(self.basalt_cli_vars, "api_key")
        if self._get_var_str(self.basalt_vars, "host") in ("0.0.0.0", "::") and not api_key:
            if not messagebox.askyesno(
                "安全提醒",
                "当前监听地址对局域网可见（0.0.0.0 / ::）且未配置 --api-key。\nBasalt 强烈建议配合 --api-key 使用。确定仍要继续启动吗？",
            ):
                return None

        try:
            cfg_dict = self._build_basalt_config_dict()
        except ValueError as e:
            messagebox.showerror("配置校验失败", f"Basalt 配置存在格式错误：\n{str(e)}")
            self.enqueue_log(f"[错误] Basalt 配置校验失败: {str(e)}\n")
            return None

        disk_cfg = self._read_current_basalt_disk_cfg()
        is_mock = bool((cfg_dict.get("server") or {}).get("mock-engine"))
        base_dir = self._basalt_base_dir(exe_path, disk_cfg=disk_cfg)
        if not is_mock:
            models = cfg_dict.get("models") or []
            if not models:
                messagebox.showerror("缺少模型", "models[] 不能为空，请至少配置 1 个 .basalt 模型。")
                return None
            for idx, entry in enumerate(models):
                raw_m = str(entry.get("model", "") or "").strip()
                if not raw_m:
                    messagebox.showerror("缺少模型路径", f"第 {idx + 1} 个模型条目未填写模型路径 (.basalt)。")
                    return None
                abs_m = _absolutize_basalt_path(raw_m, base_dir)
                if not os.path.isfile(abs_m):
                    messagebox.showerror("模型文件不存在", f"模型[{idx + 1}]文件不存在：\n{abs_m}")
                    self.enqueue_log(f"[错误] Basalt 模型文件不存在: {abs_m}\n")
                    return None

        try:
            cmd, cfg_path, is_tmp = self.build_basalt_command(
                allow_write_runtime=True, cfg_dict=cfg_dict, disk_cfg=disk_cfg
            )
        except Exception as e:
            messagebox.showerror("构建命令失败", str(e))
            return None

        if is_tmp:
            self.enqueue_log(f"[系统] 当前与已保存文件存在差异，已生成临时运行配置: {cfg_path}\n")
        else:
            self.enqueue_log(f"[系统] 使用配置文件启动: {cfg_path}\n")

        work_dir = _basalt_work_dir(exe_path)
        bin_dir = os.path.dirname(os.path.abspath(exe_path))
        return cmd, work_dir, bin_dir

    def start_server(self):
        backend = self._get_backend()
        if backend == "basalt":
            prep = self._validate_basalt_before_start()
            if prep is None:
                return
            cmd, work_dir, bin_dir = prep
        else:
            model_path = self._get_str("model")
            if not model_path:
                messagebox.showerror("缺少必要参数", "未指定模型路径 (-m)！\n请先选择或输入模型 GGUF 文件路径。")
                self.enqueue_log("[错误] 未指定模型路径 (-m)，启动已取消。\n")
                return
            if not os.path.isfile(model_path):
                messagebox.showerror("文件不存在", f"指定的模型文件不存在：\n{model_path}")
                self.enqueue_log(f"[错误] 模型文件不存在: {model_path}\n")
                return

            lora_path = self._get_str("lora")
            if lora_path:
                missing_lora = [
                    p.strip() for p in lora_path.split(",")
                    if p.strip() and not os.path.isfile(p.strip())
                ]
                if missing_lora:
                    messagebox.showerror("文件不存在", f"指定的 LoRA 文件不存在：\n{missing_lora[0]}")
                    self.enqueue_log(f"[错误] LoRA 文件不存在: {missing_lora[0]}\n")
                    return

            try:
                cmd = self.build_command()
            except ValueError as e:
                messagebox.showerror("参数格式错误", f"附加 CLI 参数解析失败：\n{str(e)}")
                self.enqueue_log(f"[错误] 附加 CLI 参数解析失败: {str(e)}\n")
                return
            exe_path = cmd[0]
            if not os.path.isfile(exe_path):
                messagebox.showerror(
                    "程序未找到",
                    f"在指定的路径下未找到可执行程序：\n{exe_path}\n请检查 llama.cpp 所在目录设置。",
                )
                self.enqueue_log(f"[错误] 未找到可执行文件: {exe_path}\n")
                return
            work_dir = os.path.dirname(os.path.abspath(exe_path)) if os.path.exists(exe_path) else None
            bin_dir = work_dir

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

        self._save_launcher_prefs()
        self.enqueue_log(f"[系统] 正在执行后台命令 ({backend}):\n{' '.join(cmd)}\n" + "-" * 60 + "\n")

        try:
            self.start_btn.config(text="⏹ 停止服务器")
            self.lbl_status.config(text="加载中...", fg="orange")
        except tk.TclError:
            pass
        self._running = True
        self._server_ready = False
        self._external_running = False
        self._active_backend = backend
        self._active_host_port = (host, port)
        self._set_backend_switch_enabled(False)
        self._run_token += 1
        token = self._run_token
        is_lazy = (
            backend == "basalt"
            and (
                self._get_var_str(self.basalt_vars, "lazy").lower() == "true"
                or "--lazy" in cmd
            )
        )

        threading.Thread(
            target=self.run_process,
            args=(cmd, port, backend, work_dir, bin_dir, token),
            daemon=True,
        ).start()
        threading.Thread(
            target=self._poll_http_ready,
            args=(host, port, backend, token, is_lazy),
            daemon=True,
        ).start()

    def _poll_http_ready(self, host, port, backend, token, is_lazy=False):
        """后台轻量化轮询 /health（绕过系统代理直连本机），兼容 Basalt 异步加载与 llama.cpp。"""
        url = f"http://{host}:{port}/health"
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        last_status_text = None
        while not self._is_destroyed and self._running and not self._server_ready and token == self._run_token:
            try:
                req = urllib.request.Request(url, method="GET")
                with opener.open(req, timeout=0.6) as resp:
                    if resp.status == 200:
                        if backend != "basalt":
                            self._safe_after(0, self._on_server_ready, token)
                            return
                        raw = resp.read().decode("utf-8", errors="replace")
                        data = json.loads(raw) if raw.strip() else {}
                        # Basalt 在模型注册完成至 start_load() 启动的瞬间会返回 200 且 loaded=false, loading=false；
                        # 非 lazy 模式必须等到 loaded=true 才算真正加载就绪。
                        if data.get("loaded") is True or (is_lazy and data.get("status") == "ok"):
                            self._safe_after(0, self._on_server_ready, token)
                            return
                        pct = data.get("percent")
                        text = f"加载模型中... ({pct}%)" if pct is not None else "加载模型中..."
                        if text != last_status_text:
                            last_status_text = text
                            self._safe_after(0, self._update_loading_status, text, token)
            except urllib.error.HTTPError as e:
                if backend == "basalt" and e.code == 503:
                    text = "模型校验初始化中..."
                    if text != last_status_text:
                        last_status_text = text
                        self._safe_after(0, self._update_loading_status, text, token)
            except Exception:
                pass
            time.sleep(0.5)

    def _safe_after(self, ms, func, *args):
        try:
            self.root.after(ms, func, *args)
        except tk.TclError:
            pass

    def _prepare_log_file(self, port="8080", backend="llama.cpp"):
        """在工作区 tmp/ 下按后端与端口隔离准备子进程日志文件，解耦管道以安全支持“留驻后台”。"""
        try:
            tmp_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tmp")
            os.makedirs(tmp_dir, exist_ok=True)
            safe_port = "".join(c for c in str(port) if c.isalnum()) or "8080"
            prefix = "basalt_server" if backend == "basalt" else "llama_server"
            log_path = os.path.join(tmp_dir, f"{prefix}_{safe_port}.log")
            f_out = open(log_path, "wb")
            return log_path, f_out
        except Exception:
            return None, None

    def _handle_output_line(self, line, backend="llama.cpp", token=None):
        if not self._server_ready:
            low = line.lower()
            if backend == "basalt":
                if "[server] ready" in low:
                    self._safe_after(0, self._update_loading_status, "HTTP 已监听，模型加载中...", token)
                elif "[server] weights" in low and "loaded" in low:
                    self._safe_after(0, self._on_server_ready, token)
            else:
                if any(k in low for k in ("listening on", "server is listening", "all slots are idle")):
                    self._safe_after(0, self._on_server_ready, token)
        self.enqueue_log(line)

    def run_process(self, cmd, port="8080", backend="llama.cpp", work_dir=None, bin_dir=None, token=0):
        proc = None
        log_path, f_out = self._prepare_log_file(port, backend=backend)
        try:
            exe_path = cmd[0]
            if work_dir is None:
                work_dir = os.path.dirname(os.path.abspath(exe_path)) if os.path.exists(exe_path) else None

            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            extra_path_dirs = [d for d in (bin_dir, work_dir) if d and os.path.isdir(d)]
            if extra_path_dirs:
                env["PATH"] = os.pathsep.join(extra_path_dirs) + os.pathsep + env.get("PATH", "")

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
            if not self._running or token != self._run_token:
                try:
                    if os.name == 'nt' and proc.pid:
                        self._kill_pid_tree(proc.pid)
                    else:
                        proc.terminate()
                    proc.wait(timeout=3)
                except Exception:
                    pass
                if self._current_proc is proc:
                    self._current_proc = None
                return

            if log_path is not None:
                with open(log_path, "r", encoding="utf-8", errors="replace") as f_read:
                    while not self._is_destroyed:
                        line = f_read.readline()
                        if line:
                            self._handle_output_line(line, backend=backend, token=token)
                        elif proc.poll() is not None:
                            # 进程已结束，读净剩余尾部
                            rest = f_read.read()
                            if rest:
                                for tail_line in rest.splitlines(keepends=True):
                                    self._handle_output_line(tail_line, backend=backend, token=token)
                            break
                        else:
                            time.sleep(0.05)
            else:
                for line in proc.stdout:
                    if self._is_destroyed:
                        break
                    self._handle_output_line(line, backend=backend, token=token)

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
                f"\n[错误] 找不到可执行程序 ({cmd[0]})！\n请检查后端目录或程序路径设置。\n"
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
        self._active_backend = None
        self._active_host_port = None
        self._set_backend_switch_enabled(True)
        self._run_token += 1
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
                at_bottom = self.log_text.yview()[1] >= 0.99
                line_count = int(self.log_text.index('end').split('.')[0])
                if line_count > 10000:
                    self.log_text.delete("1.0", "2000.0")
                self.log_text.insert(tk.END, "".join(chunks))
                if at_bottom:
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
