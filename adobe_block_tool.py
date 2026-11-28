# -*- coding: utf-8 -*-
"""
Adobe 联网阻断工具 (AdobeBlockTool)

绿色免安装单文件 GUI 工具：
  * 自动枚举所有盘符 + 只读卸载信息，发现 Adobe 安装目录并扫描其中的 .exe
  * 按「软件产品」分组展示，勾选一行即阻断该产品名下所有相关进程
  * 调用 Windows 防火墙（netsh advfirewall）成对创建 出站 + 入站 阻断规则
  * 所有规则统一前缀 AdobeBlockTool_，可一键恢复（删除规则）
  * 勾选状态与自定义扫描目录保存到 exe 同目录 adobe_block_config.json

打包：pyinstaller -F -w --uac-admin -n AdobeBlockTool adobe_block_tool.py
依赖：pywin32（读取 exe 版本信息；缺失时自动回退到 ctypes 读取，功能不受影响）
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import winreg

# --------------------------------------------------------------------------- #
# 常量配置
# --------------------------------------------------------------------------- #
APP_TITLE = "Adobe 联网阻断工具"
APP_VERSION = "2.1.0"

RULE_PREFIX = "AdobeBlockTool_"          # 所有防火墙规则固定前缀
CONFIG_NAME = "adobe_block_config.json"  # 与 exe 同目录

SCAN_DIRS = (
    r"C:\Program Files\Adobe",
    r"C:\Program Files (x86)\Adobe",
)

# 产品目录表：一个产品勾选框 = 一组 exe。
# 字段：id、界面显示名、exe 文件名集合、仅对通用文件名生效的路径关键字。
PRODUCTS = (
    {
        "id": "creative_cloud",
        "name": "Adobe Creative Cloud（含后台服务）",
        "exe": (
            "adobe creative cloud.exe", "creative cloud.exe", "adobe desktop service.exe",
            "coresync.exe", "ccxprocess.exe", "node.exe", "adobeipcbroker.exe",
            "creative cloud ui helper.exe", "adobe genuine service.exe",
            "adobegenuineservice.exe", "adobe crash processor.exe",
            "adobe crash reporter.exe", "crlogtransport application.exe",
            "coresynccustomhook.exe", "crwindowsclientservice.exe", "crlogtransport.exe",
            "logcollectortool.exe", "frameiohelper.exe", "teamprojectslocalhub.exe",
        ),
        "generic": ("node.exe", "adobe crash processor.exe", "adobe crash reporter.exe",
                    "crlogtransport application.exe", "crlogtransport.exe",
                    "logcollectortool.exe", "frameiohelper.exe", "teamprojectslocalhub.exe"),
        "hints": ("creative cloud", "adobe sync", "coresync", "ccxprocess", "adobe crash"),
    },
    {"id": "photoshop", "name": "Adobe Photoshop",
     "exe": ("photoshop.exe",), "generic": (), "hints": ()},
    {"id": "illustrator", "name": "Adobe Illustrator",
     "exe": ("illustrator.exe",), "generic": (), "hints": ()},
    {"id": "acrobat", "name": "Adobe Acrobat / Reader",
     "exe": ("acrobat.exe", "acrord32.exe", "adobecollabsync.exe", "acrobat elements.exe"),
     "generic": (), "hints": ()},
    {"id": "premiere", "name": "Adobe Premiere Pro",
     "exe": ("adobe premiere pro.exe", "premiere pro.exe"), "generic": (), "hints": ()},
    {"id": "after_effects", "name": "Adobe After Effects",
     "exe": ("afterfx.exe",), "generic": (), "hints": ()},
    {"id": "lightroom", "name": "Adobe Lightroom / Lightroom Classic",
     "exe": ("lightroom.exe", "lightroom classic.exe", "lrcc.exe", "adobe lightroom.exe"),
     "generic": (), "hints": ()},
    {"id": "indesign", "name": "Adobe InDesign",
     "exe": ("indesign.exe",), "generic": (), "hints": ()},
    {"id": "audition", "name": "Adobe Audition",
     "exe": ("audition.exe",), "generic": (), "hints": ()},
    {"id": "animate", "name": "Adobe Animate",
     "exe": ("animate.exe",), "generic": (), "hints": ()},
    {"id": "dreamweaver", "name": "Adobe Dreamweaver",
     "exe": ("dreamweaver.exe",), "generic": (), "hints": ()},
    {"id": "media_encoder", "name": "Adobe Media Encoder",
     "exe": ("adobe media encoder.exe", "media encoder.exe"), "generic": (), "hints": ()},
    {"id": "bridge", "name": "Adobe Bridge",
     "exe": ("bridge.exe", "adobe bridge.exe"), "generic": (), "hints": ()},
    {"id": "xd", "name": "Adobe XD",
     "exe": ("adobe xd.exe", "xd.exe"), "generic": (), "hints": ()},
    {"id": "character_animator", "name": "Adobe Character Animator",
     "exe": ("character animator.exe",), "generic": (), "hints": ()},
    {"id": "dimension", "name": "Adobe Dimension",
     "exe": ("adobe dimension.exe", "dimension.exe"), "generic": (), "hints": ()},
    {"id": "fresco", "name": "Adobe Fresco",
     "exe": ("adobe fresco.exe", "fresco.exe"), "generic": (), "hints": ()},
    {"id": "muse", "name": "Adobe Muse",
     "exe": ("muse.exe",), "generic": (), "hints": ()},
)

CREATE_NO_WINDOW = 0x08000000  # 静默执行，不弹黑窗口
NETSH_TIMEOUT = 90

# 配色 / 字体
BG = "#eef1f5"
CARD_BG = "#ffffff"
ROW_BG_A = "#ffffff"
ROW_BG_B = "#f6f8fb"
BORDER = "#dbe2ea"
TEXT = "#1f2933"
TEXT_MUTED = "#6b7885"
BLOCK_COLOR = "#c0392b"
RESTORE_COLOR = "#1e8449"
NEUTRAL_COLOR = "#546a7f"
ACCENT = "#2b6cb0"

FONT_UI = ("Microsoft YaHei UI", 10)
FONT_UI_SMALL = ("Microsoft YaHei UI", 9)
FONT_TITLE = ("Microsoft YaHei UI", 16, "bold")
FONT_BTN = ("Microsoft YaHei UI", 10, "bold")


# --------------------------------------------------------------------------- #
# 版本信息读取（优先 pywin32，失败回退 ctypes，再失败回退文件名）
# --------------------------------------------------------------------------- #
def _version_info_pywin32(path: str) -> str | None:
    """用 pywin32 读取 FileDescription / ProductName。"""
    try:
        import win32api  # noqa: F401  (pywin32)
    except Exception:
        return None

    try:
        trans = win32api.GetFileVersionInfo(path, "\\VarFileInfo\\Translation")
        if not trans:
            return None
        lang, codepage = trans[0][0], trans[0][1]
        for key in ("FileDescription", "ProductName"):
            try:
                value = win32api.GetFileVersionInfo(
                    path, "\\StringFileInfo\\%04x%04x\\%s" % (lang, codepage, key)
                )
            except Exception:
                continue
            if isinstance(value, str) and value.strip():
                return value.strip()
    except Exception:
        return None
    return None


def _version_info_ctypes(path: str) -> str | None:
    """无 pywin32 时的等价实现（纯 ctypes 调 version.dll）。"""
    try:
        from ctypes import wintypes

        ver = ctypes.WinDLL("version")
        ver.GetFileVersionInfoSizeW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        ver.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        ver.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        ver.GetFileVersionInfoW.restype = wintypes.BOOL
        ver.VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        ver.VerQueryValueW.restype = wintypes.BOOL

        dummy = wintypes.DWORD(0)
        size = ver.GetFileVersionInfoSizeW(path, ctypes.byref(dummy))
        if not size:
            return None

        buffer = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(path, 0, size, buffer):
            return None

        pointer = ctypes.c_void_p()
        length = wintypes.UINT(0)
        if not ver.VerQueryValueW(
            buffer, "\\VarFileInfo\\Translation", ctypes.byref(pointer), ctypes.byref(length)
        ):
            return None
        if length.value < 4:
            return None

        words = ctypes.cast(pointer, ctypes.POINTER(wintypes.WORD))
        lang, codepage = words[0], words[1]

        for key in ("FileDescription", "ProductName"):
            sub = "\\StringFileInfo\\%04x%04x\\%s" % (lang, codepage, key)
            if not ver.VerQueryValueW(
                buffer, sub, ctypes.byref(pointer), ctypes.byref(length)
            ):
                continue
            if not length.value:
                continue
            text = ctypes.wstring_at(pointer, length.value).strip("\x00").strip()
            if text:
                return text
    except Exception:
        return None
    return None


def get_display_name(path: str) -> str:
    """返回展示名称：优先产品/软件名，失败则回退 exe 文件名。"""
    name = _version_info_pywin32(path) or _version_info_ctypes(path)
    if name:
        # 一些 exe 的描述就是纯文件名（带 .exe），去掉后缀更好看
        if name.lower().endswith(".exe"):
            name = name[:-4]
        return name.strip()
    return os.path.splitext(os.path.basename(path))[0]


# --------------------------------------------------------------------------- #
# 扫描
# --------------------------------------------------------------------------- #
def app_dir() -> str:
    """当前程序所在目录（打包后为 exe 目录，源码运行时为脚本目录）。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def config_path() -> str:
    return os.path.join(app_dir(), CONFIG_NAME)


def resource_path(filename: str) -> str:
    """兼容源码运行与 PyInstaller 单文件运行的内嵌资源路径。"""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None) or app_dir()
    else:
        base = app_dir()
    return os.path.join(base, filename)


def scan_adobe_exes(dirs=SCAN_DIRS) -> list[dict]:
    """遍历 Adobe 目录下所有 .exe，返回 [{'path','name','file'}]。"""
    results: list[dict] = []
    seen: set[str] = set()

    self_keys = {os.path.normcase(os.path.abspath(sys.executable))}
    if not getattr(sys, "frozen", False):
        self_keys.add(os.path.normcase(os.path.abspath(__file__)))

    for base in dirs:
        if not os.path.isdir(base):
            continue  # 目录不存在直接跳过
        for root, _dirs, files in os.walk(base, onerror=lambda _e: None):
            for filename in files:
                if not filename.lower().endswith(".exe"):
                    continue
                full = os.path.abspath(os.path.join(root, filename))
                key = os.path.normcase(full)
                if key in seen or key in self_keys:
                    continue
                seen.add(key)
                results.append({"path": full, "name": get_display_name(full), "file": filename})

    results.sort(key=lambda item: (item["name"].lower(), item["path"].lower()))
    return results


# --------------------------------------------------------------------------- #
# 扫描目录发现（全盘符 + 只读卸载信息 + 用户自定义）
# --------------------------------------------------------------------------- #
def logical_drives() -> list[str]:
    """枚举本机所有盘符，如 C:\\、D:\\。"""
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        return ["%s:\\" % chr(65 + i) for i in range(26) if mask & (1 << i)]
    except Exception:
        return ["C:\\"]


def _clean_registry_path(raw: str) -> str:
    """清理注册表中的路径值：去引号、去末尾分隔符，必要时取所在目录。"""
    path = str(raw or "").strip().strip('"')
    if not path:
        return ""
    path = os.path.expandvars(path)
    if os.path.isfile(path):
        path = os.path.dirname(path)
    path = os.path.abspath(path.rstrip("\\/"))
    return path if os.path.isdir(path) else ""


def installed_adobe_apps() -> list[dict]:
    """只读读取 Windows「应用和功能」中的 Adobe 程序，返回名称+安装目录。"""
    apps: list[dict] = []
    seen: set[str] = set()
    uninstall_paths = (
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
    )
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for base in uninstall_paths:
            try:
                parent = winreg.OpenKey(hive, base)
            except OSError:
                continue
            index = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(parent, index)
                    index += 1
                except OSError:
                    break
                try:
                    sub = winreg.OpenKey(parent, sub_name)
                except OSError:
                    continue

                def value(name: str) -> str:
                    try:
                        return str(winreg.QueryValueEx(sub, name)[0])
                    except OSError:
                        return ""

                try:
                    display = value("DisplayName").strip()
                    publisher = value("Publisher").strip()
                    if "adobe" not in display.lower() and "adobe" not in publisher.lower():
                        continue
                    if not display:
                        continue
                    # 运行库/支持组件不是用户可选择的“应用程序”，交给其他组件兜底
                    if "support" in display.lower() or "webview" in display.lower():
                        continue

                    directory = _clean_registry_path(value("InstallLocation"))
                    if not directory:
                        directory = _clean_registry_path(value("DisplayIcon"))
                    if not directory:
                        directory = _clean_registry_path(value("UninstallString"))
                    if not directory or "common files" in directory.lower():
                        continue

                    key = os.path.normcase(directory)
                    if key in seen:
                        continue
                    seen.add(key)
                    apps.append({
                        "name": display,
                        "dir": directory,
                        "icon": _clean_registry_path(value("DisplayIcon")),
                        "key": sub_name,
                    })
                except Exception:
                    pass
                finally:
                    winreg.CloseKey(sub)
            winreg.CloseKey(parent)
    apps.sort(key=lambda app: app["name"].lower())
    return apps


def _registry_adobe_dirs() -> list[str]:
    """兼容旧调用：返回已安装 Adobe 程序的安装目录。"""
    return [app["dir"] for app in installed_adobe_apps()]


def discover_scan_dirs(custom_dirs=()) -> list[str]:
    """默认目录 + 各盘符常见目录 + 卸载信息目录 + 用户自定义目录。"""
    candidates: list[str] = list(SCAN_DIRS)
    for drive in logical_drives():
        for relative in ("Program Files\\Adobe", "Program Files (x86)\\Adobe", "Adobe"):
            candidates.append(os.path.join(drive, relative))
    candidates.extend(_registry_adobe_dirs())
    for directory in custom_dirs:
        if isinstance(directory, str) and directory.strip():
            candidates.append(os.path.abspath(directory.strip()))

    result: list[str] = []
    seen: set[str] = set()
    for path in candidates:
        if not os.path.isdir(path):
            continue
        key = os.path.normcase(path)
        if key in seen:
            continue
        seen.add(key)
        result.append(path)
    return result


# --------------------------------------------------------------------------- #
# 按软件产品分组
# --------------------------------------------------------------------------- #
def _match_product(item: dict, product: dict) -> bool:
    filename = item["file"].lower()
    if filename not in product["exe"]:
        return False
    if filename in product["generic"] and product["hints"]:
        full = item["path"].lower()
        return any(hint in full for hint in product["hints"])
    return True


def group_products(items: list[dict]) -> list[dict]:
    """把 exe 列表归到软件产品；未识别的放进『其他组件』。"""
    buckets: dict[str, list[dict]] = {p["id"]: [] for p in PRODUCTS}
    buckets["other"] = []
    for item in items:
        for product in PRODUCTS:
            if _match_product(item, product):
                buckets[product["id"]].append(item)
                break
        else:
            buckets["other"].append(item)

    groups: list[dict] = []
    for product in PRODUCTS:
        exes = buckets[product["id"]]
        if exes:
            groups.append({
                "id": product["id"],
                "name": product["name"],
                "exes": exes,
                "other": False,
            })
    if buckets["other"]:
        groups.append({
            "id": "other",
            "name": "其他组件（高级）",
            "exes": buckets["other"],
            "other": True,
        })
    return groups


def _legacy_ids_for_app(name: str) -> tuple[str, ...]:
    """把已安装程序名映射到旧版产品 ID，便于迁移旧勾选。"""
    low = name.lower()
    ids = []
    for product in PRODUCTS:
        token = product["name"].lower().replace("adobe ", "").split("（")[0].strip()
        if token and token in low:
            ids.append(product["id"])
    return tuple(ids)


def group_installed_apps(items: list[dict], apps: list[dict]) -> list[dict]:
    """优先按 Windows 已安装程序分组，剩余 exe 再按产品表/其他组件归类。"""
    groups: list[dict] = []
    paths = [(item, os.path.normcase(item["path"])) for item in items]
    assigned: set[str] = set()

    for app in apps:
        base = os.path.normcase(app["dir"])
        exes = []
        for item, full in paths:
            if full == base or full.startswith(base + os.sep):
                exes.append(item)
                assigned.add(full)
        if not exes:
            continue
        app_id = "app:" + hashlib.sha1(base.encode("utf-8", "ignore")).hexdigest()[:10]
        groups.append({
            "id": app_id,
            "name": app["name"],
            "exes": exes,
            "other": False,
            "legacy_ids": _legacy_ids_for_app(app["name"]),
            "source": "installed",
            "detail": app["dir"],
        })

    remaining = [item for item, full in paths if full not in assigned]
    buckets: dict[str, list[dict]] = {product["id"]: [] for product in PRODUCTS}
    leftover: list[dict] = []
    for item in remaining:
        for product in PRODUCTS:
            if _match_product(item, product):
                buckets[product["id"]].append(item)
                break
        else:
            leftover.append(item)

    for product in PRODUCTS:
        exes = buckets[product["id"]]
        if not exes:
            continue
        groups.append({
            "id": product["id"],
            "name": product["name"],
            "exes": exes,
            "other": False,
            "legacy_ids": (product["id"],),
            "source": "catalog",
            "detail": "",
        })

    if leftover:
        groups.append({
            "id": "other",
            "name": "其他组件（高级）",
            "exes": leftover,
            "other": True,
            "legacy_ids": (),
            "source": "other",
            "detail": "",
        })
    return groups


# --------------------------------------------------------------------------- #
# 防火墙操作
# --------------------------------------------------------------------------- #
def _decode_output(raw: bytes) -> str:
    """netsh 输出编码随系统区域设置变化，依次尝试 UTF-8 / 本地代码页。"""
    if not raw:
        return ""
    for encoding in ("utf-8", "mbcs", "gbk"):
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _run_netsh(args: str) -> tuple[int, str]:
    """执行 netsh advfirewall firewall <args>，静默运行并返回 (returncode, 输出)。"""
    command = "netsh advfirewall firewall " + args
    try:
        proc = subprocess.run(
            command,
            shell=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=CREATE_NO_WINDOW,
            timeout=NETSH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return 1, "命令执行超时"
    except Exception as exc:  # noqa: BLE001
        return 1, "命令执行失败: %s" % exc

    return proc.returncode, _decode_output(proc.stdout or b"").strip()


def rule_base(path: str) -> str:
    """由程序路径生成稳定、唯一的规则名前缀。"""
    normalized = os.path.normcase(os.path.abspath(path))
    digest = hashlib.sha1(normalized.encode("utf-8", "ignore")).hexdigest()[:8]
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = re.sub(r"[^0-9A-Za-z_.-]", "_", stem)[:40].strip("_") or "app"
    return "%s%s_%s" % (RULE_PREFIX, stem, digest)


def block_program(path: str) -> tuple[bool, str]:
    """为单个程序创建 出站 + 入站 阻断规则（成对）。"""
    base = rule_base(path)
    errors: list[str] = []

    # 先删除同名旧规则，避免重复堆叠
    for direction in ("Out", "In"):
        _run_netsh('delete rule name="%s_%s"' % (base, direction))

    ok = True
    for direction in ("Out", "In"):
        name = "%s_%s" % (base, direction)
        args = (
            'add rule name="%s" dir=%s action=block program="%s" '
            'enable=yes profile=any description="%s managed rule"'
            % (name, direction.lower(), path, RULE_PREFIX)
        )
        code, output = _run_netsh(args)
        if code != 0:
            ok = False
            errors.append(output.splitlines()[-1] if output else "退出码 %d" % code)

    return ok, "; ".join(errors)


def unblock_program(path: str) -> tuple[bool, str]:
    """删除该程序的 出站 + 入站 规则。"""
    base = rule_base(path)
    for direction in ("Out", "In"):
        _run_netsh('delete rule name="%s_%s"' % (base, direction))
    return True, ""  # 删除是幂等操作，规则不存在时同样视为成功


RULE_RE = re.compile(re.escape(RULE_PREFIX) + r"[0-9A-Za-z_.\-]+")


def query_rule_names() -> set[str]:
    """一次性列出当前系统里所有本工具创建的规则名。"""
    _code, output = _run_netsh("show rule name=all")
    if not output:
        return set()
    return set(RULE_RE.findall(output))


# --------------------------------------------------------------------------- #
# 权限
# --------------------------------------------------------------------------- #
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """以管理员身份重启自身，成功返回 True。"""
    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = " ".join('"%s"' % a for a in sys.argv[1:])
    else:
        exe = sys.executable
        params = " ".join(['"%s"' % os.path.abspath(__file__)] + ['"%s"' % a for a in sys.argv[1:]])

    try:
        from ctypes import wintypes

        shell32 = ctypes.windll.shell32
        shell32.ShellExecuteW.argtypes = [
            wintypes.HWND,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            ctypes.c_int,
        ]
        shell32.ShellExecuteW.restype = ctypes.c_void_p
        result = shell32.ShellExecuteW(None, "runas", exe, params, app_dir(), 1)
        return (result or 0) > 32
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# 配置读写
# --------------------------------------------------------------------------- #
def load_config() -> dict:
    """读取 v2 配置；v1 的 exe 路径列表转成交给界面做迁移。"""
    empty = {"selected": set(), "custom_dirs": [], "legacy_paths": set()}
    path = config_path()
    if not os.path.isfile(path):
        return empty
    try:
        with open(path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        if not isinstance(data, dict):
            return empty

        selected: set[str] = set()
        for value in data.get("selected_products", []):
            if isinstance(value, str) and value:
                selected.add(value)
        for value in data.get("custom_selections", []):
            if isinstance(value, str) and value:
                selected.add("file:" + os.path.normcase(os.path.abspath(value)))

        custom_dirs = [
            os.path.abspath(value) for value in data.get("custom_dirs", [])
            if isinstance(value, str) and value.strip()
        ]
        legacy = {
            os.path.normcase(os.path.abspath(value))
            for value in data.get("checked", []) if isinstance(value, str)
        }
        return {"selected": selected, "custom_dirs": custom_dirs, "legacy_paths": legacy}
    except Exception:
        return empty


def save_config(selected_keys, custom_dirs) -> bool:
    path = config_path()
    products = sorted(key for key in selected_keys if not key.startswith("file:"))
    custom_selections = sorted(
        os.path.abspath(key[5:]) for key in selected_keys if key.startswith("file:")
    )
    payload = {
        "version": 2,
        "selected_products": products,
        "custom_selections": custom_selections,
        "custom_dirs": sorted(set(custom_dirs)),
    }
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(payload, fp, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return False


# --------------------------------------------------------------------------- #
# 主界面
# --------------------------------------------------------------------------- #
class AdobeBlockApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("%s v%s" % (APP_TITLE, APP_VERSION))
        self.geometry("920x660")
        self.minsize(780, 520)
        self.configure(bg=BG)

        config = load_config()
        self.items: list[dict] = []
        self.groups: list[dict] = []
        self.scan_dirs: list[str] = []
        self.checked_saved: set[str] = config["selected"]
        self.legacy_paths: set[str] = config["legacy_paths"]
        self.custom_dirs: list[str] = config["custom_dirs"]
        self.show_other = False
        self.vars: dict[str, tk.BooleanVar] = {}
        self.rows: dict[str, tuple[tk.Frame, tk.Label, tk.Label]] = {}
        self.rule_names: set[str] = set()
        self.busy = False
        self._closing = False
        self._save_job = None
        self._filter_job = None
        self._donate_photos: list[tk.PhotoImage] = []
        self._ui_queue: queue.Queue = queue.Queue()

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(60, self._drain_ui_queue)
        self.after(80, self.start_scan)
        self.after(700, self.start_rule_refresh)

    # ---------------- 线程 → 界面 安全通信 ----------------
    def _post(self, callback) -> None:
        """工作线程通过队列交回主线程执行，避免跨线程操作 Tk 控件。"""
        self._ui_queue.put(callback)

    def _drain_ui_queue(self) -> None:
        if self._closing:
            return
        try:
            while True:
                callback = self._ui_queue.get_nowait()
                try:
                    callback()
                except Exception:
                    pass
        except queue.Empty:
            pass
        try:
            self.after(60, self._drain_ui_queue)
        except tk.TclError:
            pass

    # ---------------- UI 构建 ----------------
    def _build_ui(self) -> None:
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=18, pady=(16, 8))
        title_row = tk.Frame(header, bg=BG)
        title_row.pack(fill="x")
        tk.Label(
            title_row, text=APP_TITLE, font=FONT_TITLE, bg=BG, fg=TEXT, anchor="w"
        ).pack(side="left")
        tk.Button(
            title_row,
            text="♥ 打赏支持",
            font=FONT_BTN,
            bg="#e8a33d",
            fg="#ffffff",
            activebackground="#cf8d2e",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=14,
            pady=5,
            cursor="hand2",
            command=self.show_donate,
        ).pack(side="right")
        self.scan_label = tk.Label(
            header,
            text="正在发现 Adobe 安装目录…",
            font=FONT_UI_SMALL,
            bg=BG,
            fg=TEXT_MUTED,
            anchor="w",
            justify="left",
        )
        self.scan_label.pack(fill="x", pady=(4, 0))

        self.admin_bar = tk.Frame(self, bg="#fff4e5")
        self.admin_label = tk.Label(
            self.admin_bar,
            text="当前不是管理员权限，防火墙规则将无法创建。",
            font=FONT_UI_SMALL,
            bg="#fff4e5",
            fg="#8a5a00",
            anchor="w",
        )
        self.admin_label.pack(side="left", padx=12, pady=6)
        tk.Button(
            self.admin_bar,
            text="以管理员身份重启",
            font=FONT_UI_SMALL,
            bg="#f0ad4e",
            fg="#ffffff",
            activebackground="#dd942b",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._elevate,
        ).pack(side="right", padx=10, pady=6)
        if not is_admin():
            self.admin_bar.pack(fill="x", padx=18, pady=(0, 8))

        # 工具条：搜索 + 刷新
        toolbar = tk.Frame(self, bg=BG)
        toolbar.pack(fill="x", padx=18, pady=(4, 8))
        tk.Label(toolbar, text="筛选：", font=FONT_UI_SMALL, bg=BG, fg=TEXT_MUTED).pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_entry = tk.Entry(
            toolbar,
            textvariable=self.filter_var,
            font=FONT_UI_SMALL,
            relief="flat",
            bg=CARD_BG,
            fg=TEXT,
            insertbackground=TEXT,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        self.filter_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 10))
        self.filter_var.trace_add("write", lambda *_: self._schedule_filter())
        for text, command in (("添加目录", self.add_scan_dir), ("重新扫描", self.start_scan)):
            tk.Button(
                toolbar,
                text=text,
                font=FONT_UI_SMALL,
                bg=CARD_BG,
                fg=TEXT,
                activebackground="#e6ebf1",
                relief="flat",
                bd=0,
                padx=12,
                pady=5,
                cursor="hand2",
                highlightthickness=1,
                highlightbackground=BORDER,
                command=command,
            ).pack(side="right", padx=(6, 0) if text == "添加目录" else 0)
        self.count_label = tk.Label(toolbar, text="", font=FONT_UI_SMALL, bg=BG, fg=TEXT_MUTED)
        self.count_label.pack(side="right", padx=10)

        # 列表卡片
        card = tk.Frame(self, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill="both", expand=True, padx=18, pady=(0, 12))

        self.canvas = tk.Canvas(card, bg=CARD_BG, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(card, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        self.list_frame = tk.Frame(self.canvas, bg=CARD_BG)
        self._list_window = self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.list_frame.bind(
            "<Configure>",
            lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")),
        )
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self._list_window, width=e.width),
        )
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.list_frame.bind("<MouseWheel>", self._on_mousewheel)
        self._empty_label = tk.Label(
            self.list_frame,
            text="正在扫描…",
            font=FONT_UI,
            bg=CARD_BG,
            fg=TEXT_MUTED,
            pady=30,
        )
        self._empty_label.pack(fill="x")

        # 底部按钮区
        footer = tk.Frame(self, bg=BG)
        footer.pack(fill="x", padx=18, pady=(0, 8))
        self.btn_block = self._make_button(
            footer, "阻止选中程序联网", BLOCK_COLOR, self.do_block
        )
        self.btn_unblock = self._make_button(
            footer, "恢复选中程序联网", RESTORE_COLOR, self.do_unblock
        )
        self.btn_all = self._make_button(footer, "一键全选", NEUTRAL_COLOR, self.select_all)
        self.btn_none = self._make_button(footer, "一键清空", NEUTRAL_COLOR, self.clear_all)
        for button in (self.btn_all, self.btn_none):
            button.pack(side="left", padx=(0, 8))
        for button in (self.btn_unblock, self.btn_block):
            button.pack(side="right", padx=(8, 0))

        # 状态栏
        status = tk.Frame(self, bg="#e3e8ef")
        status.pack(fill="x", side="bottom")
        self.status_label = tk.Label(
            status, text="就绪", font=FONT_UI_SMALL, bg="#e3e8ef", fg=TEXT_MUTED, anchor="w"
        )
        self.status_label.pack(side="left", padx=18, pady=6)
        self.progress = ttk.Progressbar(status, mode="indeterminate", length=140)

    def _make_button(self, parent, text, color, command) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            font=FONT_BTN,
            bg=color,
            fg="#ffffff",
            activebackground=color,
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=18,
            pady=9,
            cursor="hand2",
            command=command,
        )

    def show_donate(self) -> None:
        """弹出打赏窗口，展示支付宝与微信收款码。"""
        window = tk.Toplevel(self)
        window.title("打赏支持")
        window.configure(bg=CARD_BG)
        window.resizable(False, False)
        window.transient(self)
        window.protocol("WM_DELETE_WINDOW", window.destroy)

        tk.Label(
            window,
            text="没有广告，全靠热爱维护。如果工具帮到你，不妨扫码支持一下，蟹蟹你！🧡",
            font=FONT_UI,
            bg=CARD_BG,
            fg=TEXT,
        ).pack(pady=(16, 8))

        photos: list[tk.PhotoImage] = []
        for filename, caption in (
            ("donate_alipay_display.png", "支付宝"),
            ("donate_wechat_display.png", "微信赞赏"),
        ):
            frame = tk.Frame(window, bg=CARD_BG, padx=12, pady=8)
            frame.pack(side="left", padx=10, pady=4)
            try:
                photo = tk.PhotoImage(file=resource_path(filename))
                photos.append(photo)
                tk.Label(frame, image=photo, bg=CARD_BG).pack()
            except Exception:
                tk.Label(
                    frame, text="图片缺失：%s" % filename, font=FONT_UI_SMALL,
                    bg=CARD_BG, fg=TEXT_MUTED, width=26, height=14,
                ).pack()
            tk.Label(frame, text=caption, font=FONT_BTN, bg=CARD_BG, fg=TEXT).pack(pady=(6, 0))

        self._donate_photos = photos
        window._photos = photos  # 防止 PhotoImage 被垃圾回收

        tk.Button(
            window,
            text="关闭",
            font=FONT_BTN,
            bg=NEUTRAL_COLOR,
            fg="#ffffff",
            activebackground=NEUTRAL_COLOR,
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            padx=24,
            pady=6,
            cursor="hand2",
            command=window.destroy,
        ).pack(pady=(4, 14))

        window.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - window.winfo_width()) // 2
        y = self.winfo_y() + (self.winfo_height() - window.winfo_height()) // 2
        window.geometry("+%d+%d" % (max(x, 0), max(y, 0)))

    def _on_mousewheel(self, event) -> None:
        try:
            self.canvas.yview_scroll(int(-event.delta / 120), "units")
        except Exception:
            pass

    # ---------------- 状态 ----------------
    def _set_status(self, text: str) -> None:
        self.status_label.configure(text=text)

    def _set_busy(self, busy: bool, status: str | None = None) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for button in (self.btn_block, self.btn_unblock, self.btn_all, self.btn_none):
            button.configure(state=state)
        if busy:
            self.progress.pack(side="right", padx=18, pady=6)
            self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.pack_forget()
        if status:
            self._set_status(status)

    # ---------------- 扫描 ----------------
    def start_scan(self) -> None:
        if self.busy:
            return
        self._set_busy(True, "正在扫描 Adobe 目录…")
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self) -> None:
        try:
            apps = installed_adobe_apps()
            dirs = discover_scan_dirs(self.custom_dirs)
            items, error = scan_adobe_exes(dirs), None
        except Exception as exc:  # noqa: BLE001
            apps, dirs, items, error = [], [], [], str(exc)
        self._post(lambda: self._on_scan_done(dirs, apps, items, error))

    def _on_scan_done(
        self, dirs: list[str], apps: list[dict], items: list[dict], error: str | None
    ) -> None:
        self.scan_dirs = dirs
        self.items = items
        self.groups = group_installed_apps(items, apps)

        preview = "  ·  ".join(dirs[:3]) + ("…等 %d 个目录" % len(dirs) if len(dirs) > 3 else "")
        self.scan_label.configure(
            text="已读取 %d 个已安装 Adobe 程序，扫描 %d 个目录：%s"
            % (len(apps), len(dirs), preview or "未找到 Adobe 目录")
        )

        for group in self.groups:
            key = group["id"]
            if key not in self.vars:
                restored = key in self.checked_saved or any(
                    legacy in self.checked_saved for legacy in group.get("legacy_ids", ())
                )
                self.vars[key] = tk.BooleanVar(value=restored)

        # 兼容 v1 配置：旧的 exe 路径勾选迁移到所属产品（未识别的迁到单个文件）
        for old_path in self.legacy_paths:
            key = None
            for group in self.groups:
                if any(os.path.normcase(exe["path"]) == old_path for exe in group["exes"]):
                    key = "file:" + old_path if group["other"] else group["id"]
                    break
            if key and key in self.vars:
                self.vars[key].set(True)
                self.checked_saved.add(key)
                if key.startswith("file:"):
                    self.show_other = True
        if self.legacy_paths:
            self.legacy_paths = set()

        self._render_rows()
        self._apply_rule_state()
        message = "共识别 %d 个可勾选程序、%d 个相关进程" % (
            len([g for g in self.groups if not g["other"]]), len(items)
        )
        if error:
            message += "（扫描异常：%s）" % error
        self._set_busy(False, message)

    def add_scan_dir(self) -> None:
        directory = filedialog.askdirectory(title="选择 Adobe 安装目录（会记住，下次自动扫描）")
        if not directory:
            return
        directory = os.path.abspath(directory)
        if not os.path.isdir(directory):
            messagebox.showwarning(APP_TITLE, "目录不存在：%s" % directory)
            return
        if any(os.path.normcase(d) == os.path.normcase(directory) for d in self.custom_dirs):
            messagebox.showinfo(APP_TITLE, "该目录已在扫描列表中。")
            return
        self.custom_dirs.append(directory)
        self._flush_config()
        self.start_scan()

    # ---------------- 列表渲染 ----------------
    def _keyword(self) -> str:
        return self.filter_var.get().strip().lower()

    def _match_group(self, group: dict) -> bool:
        keyword = self._keyword()
        if not keyword:
            return True
        if keyword in group["name"].lower():
            return True
        return any(
            keyword in item["name"].lower()
            or keyword in item["file"].lower()
            or keyword in item["path"].lower()
            for item in group["exes"]
        )

    def _match_file(self, item: dict) -> bool:
        keyword = self._keyword()
        if not keyword:
            return True
        return (
            keyword in item["name"].lower()
            or keyword in item["file"].lower()
            or keyword in item["path"].lower()
        )

    def _render_rows(self) -> None:
        for child in self.list_frame.winfo_children():
            child.destroy()
        self.rows.clear()

        visible = [group for group in self.groups if self._match_group(group)]
        products = [group for group in visible if not group["other"]]
        other = next((group for group in visible if group["other"]), None)
        self.count_label.configure(
            text="显示 %d / 共 %d 个软件" % (len(visible), len(self.groups))
        )

        if not products and not other:
            text = "未找到 Adobe 软件，可点「添加目录」指定安装位置" if not self.groups else "没有匹配的项目"
            tk.Label(
                self.list_frame, text=text, font=FONT_UI, bg=CARD_BG, fg=TEXT_MUTED, pady=40
            ).pack(fill="x")
            return

        index = 0
        for group in products:
            if group.get("source") == "installed":
                detail = "安装目录：%s  ·  含 %d 个进程" % (group["detail"], len(group["exes"]))
            else:
                detail = "含 %d 个进程：%s" % (
                    len(group["exes"]),
                    "、".join(os.path.basename(item["path"]) for item in group["exes"][:5])
                    + ("…" if len(group["exes"]) > 5 else ""),
                )
            self._create_row(
                group["id"],
                group["name"],
                [item["path"] for item in group["exes"]],
                detail,
                index,
            )
            index += 1

        if other:
            section = tk.Frame(self.list_frame, bg=CARD_BG)
            section.pack(fill="x", pady=(6, 2))
            arrow = "▾" if self.show_other else "▸"
            tk.Button(
                section,
                text="%s 其他组件（高级，%d 个文件）" % (arrow, len(other["exes"])),
                font=FONT_UI_SMALL,
                bg=CARD_BG,
                fg=TEXT_MUTED,
                relief="flat",
                bd=0,
                anchor="w",
                cursor="hand2",
                command=self._toggle_other,
            ).pack(fill="x", padx=12, pady=4)
            if self.show_other:
                for item in other["exes"]:
                    if self._match_file(item):
                        key = "file:" + os.path.normcase(item["path"])
                        self._create_row(
                            key,
                            item["name"],
                            [item["path"]],
                            item["path"],
                            index,
                        )
                        index += 1

    def _create_row(self, key: str, title: str, paths: list[str], detail: str, index: int) -> None:
        row_bg = ROW_BG_A if index % 2 == 0 else ROW_BG_B
        row = tk.Frame(self.list_frame, bg=row_bg)
        row.pack(fill="x")
        row.columnconfigure(0, weight=1)

        var = self.vars.setdefault(key, tk.BooleanVar(value=key in self.checked_saved))
        check = tk.Checkbutton(
            row,
            text=title,
            variable=var,
            font=FONT_UI,
            bg=row_bg,
            fg=TEXT,
            activebackground=row_bg,
            activeforeground=TEXT,
            selectcolor="#ffffff",
            anchor="w",
            bd=0,
            highlightthickness=0,
            padx=12,
            pady=4,
            cursor="hand2",
            command=self._on_toggle,
        )
        check.grid(row=0, column=0, sticky="w")

        tag = tk.Label(row, text="", font=FONT_UI_SMALL, bg=row_bg, fg=TEXT_MUTED)
        tag.grid(row=0, column=1, sticky="e", padx=12)

        detail_label = tk.Label(
            row, text=detail, font=FONT_UI_SMALL, bg=row_bg, fg=TEXT_MUTED, anchor="w"
        )
        detail_label.grid(
            row=1, column=0, columnspan=2, sticky="w", padx=(38, 12), pady=(0, 5)
        )

        for widget in (row, check, tag, detail_label):
            widget.bind("<MouseWheel>", self._on_mousewheel)
        self.rows[key] = (row, tag, detail_label)

    def _toggle_other(self) -> None:
        self.show_other = not self.show_other
        self._render_rows()
        self._apply_rule_state()

    def _schedule_filter(self) -> None:
        if self._filter_job:
            self.after_cancel(self._filter_job)
        self._filter_job = self.after(180, self._render_rows)

    # ---------------- 勾选状态 ----------------
    def _on_toggle(self) -> None:
        self.checked_saved = self._selected_set()
        self._schedule_save()
        self._update_count_hint()

    def _selected_set(self) -> set[str]:
        return {key for key, var in self.vars.items() if var.get()}

    def _selected_products(self) -> list[dict]:
        return [
            group for group in self.groups
            if not group["other"] and self.vars.get(group["id"]) and self.vars[group["id"]].get()
        ]

    def _selected_paths(self) -> list[str]:
        result: list[str] = []
        seen: set[str] = set()

        def add(path: str) -> None:
            key = os.path.normcase(path)
            if key not in seen:
                seen.add(key)
                result.append(path)

        for group in self._selected_products():
            for item in group["exes"]:
                add(item["path"])
        for key, var in self.vars.items():
            if key.startswith("file:") and var.get() and os.path.isfile(key[5:]):
                add(key[5:])
        return result

    def _update_count_hint(self) -> None:
        self._set_status(
            "已勾选 %d 个软件 / %d 个进程"
            % (len(self._selected_products()), len(self._selected_paths()))
        )

    def _schedule_save(self) -> None:
        if self._save_job:
            self.after_cancel(self._save_job)
        self._save_job = self.after(400, self._flush_config)

    def _flush_config(self) -> None:
        self._save_job = None
        save_config(self._selected_set(), self.custom_dirs)

    # ---------------- 防火墙规则状态 ----------------
    def start_rule_refresh(self) -> None:
        threading.Thread(target=self._rule_worker, daemon=True).start()

    def _rule_worker(self) -> None:
        try:
            names = query_rule_names()
        except Exception:
            names = set()
        self._post(lambda: self._on_rules_loaded(names))

    def _on_rules_loaded(self, names: set[str]) -> None:
        self.rule_names = names
        self._apply_rule_state()

    def _apply_rule_state(self) -> None:
        for group in self.groups:
            if group["other"]:
                for item in group["exes"]:
                    self._set_tag("file:" + os.path.normcase(item["path"]), [item["path"]])
            else:
                self._set_tag(group["id"], [item["path"] for item in group["exes"]])

    def _set_tag(self, key: str, paths: list[str]) -> None:
        pair = self.rows.get(key)
        if not pair or not paths:
            return
        states = []
        for path in paths:
            base = rule_base(path)
            out_blocked = ("%s_Out" % base) in self.rule_names
            in_blocked = ("%s_In" % base) in self.rule_names
            states.append(2 if out_blocked and in_blocked else 1 if out_blocked or in_blocked else 0)

        complete = sum(1 for state in states if state == 2)
        partial = sum(1 for state in states if state == 1)
        tag = pair[1]
        if complete == len(states):
            tag.configure(text="● 已阻断", fg=BLOCK_COLOR)
        elif complete or partial:
            tag.configure(
                text="● 部分阻断 %d/%d" % (complete + partial, len(states)), fg="#b9770e"
            )
        else:
            tag.configure(text="", fg=TEXT_MUTED)

    # ---------------- 全选 / 清空 ----------------
    def select_all(self) -> None:
        for group in self.groups:
            if group["other"]:
                if not self.show_other:
                    continue
                for item in group["exes"]:
                    if self._match_file(item):
                        key = "file:" + os.path.normcase(item["path"])
                        self.vars.setdefault(key, tk.BooleanVar(value=False)).set(True)
            elif self._match_group(group) and group["id"] in self.vars:
                self.vars[group["id"]].set(True)
        self._on_toggle()

    def clear_all(self) -> None:
        for var in self.vars.values():
            var.set(False)
        self._on_toggle()

    # ---------------- 阻止 / 恢复 ----------------
    def do_block(self) -> None:
        self._run_firewall_task(block=True)

    def do_unblock(self) -> None:
        self._run_firewall_task(block=False)

    def _run_firewall_task(self, block: bool) -> None:
        if self.busy:
            return
        paths = self._selected_paths()
        if not paths:
            messagebox.showinfo(APP_TITLE, "请先勾选需要处理的程序。")
            return
        if not is_admin():
            if messagebox.askyesno(
                APP_TITLE,
                "创建/删除防火墙规则需要管理员权限。\n是否以管理员身份重新启动本工具？",
            ):
                if relaunch_as_admin():
                    self.destroy()
                else:
                    messagebox.showerror(APP_TITLE, "提权被取消或失败，请手动右键“以管理员身份运行”。")
            return

        action = "阻止" if block else "恢复"
        if block and not messagebox.askyesno(
            APP_TITLE,
            "即将为 %d 个软件（%d 个进程）添加防火墙规则（出站 + 入站阻断）。\n"
            "阻断后这些程序将无法访问网络，可能影响在线验证、云同步等功能。\n\n确定继续？"
            % (len(self._selected_products()), len(paths)),
        ):
            return

        self._set_busy(
            True,
            "正在%s %d 个软件（%d 个进程）联网…"
            % (action, len(self._selected_products()), len(paths)),
        )
        threading.Thread(
            target=self._firewall_worker, args=(paths, block), daemon=True
        ).start()

    def _firewall_worker(self, paths: list[str], block: bool) -> None:
        successes, failures = 0, []
        for path in paths:
            try:
                ok, message = block_program(path) if block else unblock_program(path)
            except Exception as exc:  # noqa: BLE001
                ok, message = False, str(exc)
            if ok:
                successes += 1
            else:
                failures.append((path, message))
        self._post(lambda: self._on_firewall_done(block, successes, failures))

    def _on_firewall_done(self, block: bool, successes: int, failures: list) -> None:
        action = "阻止" if block else "恢复"
        self._set_busy(False, "已%s %d 个程序联网，失败 %d 个" % (action, successes, len(failures)))
        self._rule_worker()

        if failures:
            detail = "\n".join(
                "%s  →  %s" % (os.path.basename(path), message)
                for path, message in failures[:8]
            )
            if len(failures) > 8:
                detail += "\n…共 %d 个失败项" % len(failures)
            messagebox.showwarning(
                APP_TITLE,
                "成功：%d 个\n失败：%d 个\n\n失败详情：\n%s" % (successes, len(failures), detail),
            )
        else:
            messagebox.showinfo(APP_TITLE, "已成功%s %d 个程序联网（入站 + 出站规则）。" % (action, successes))

    # ---------------- 提权 / 关闭 ----------------
    def _elevate(self) -> None:
        if relaunch_as_admin():
            self.destroy()
        else:
            messagebox.showerror(APP_TITLE, "提权被取消或失败，请手动右键“以管理员身份运行”。")

    def _on_close(self) -> None:
        self._closing = True
        try:
            if self._save_job:
                self.after_cancel(self._save_job)
            save_config(self._selected_set(), self.custom_dirs)
        except Exception:
            pass
        self.destroy()


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def enable_dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def main() -> None:
    enable_dpi_awareness()
    # 运行期兜底提权（打包参数 --uac-admin 已能保证，此处防止直接双击 py 脚本时无权限）
    if not is_admin() and getattr(sys, "frozen", False):
        if relaunch_as_admin():
            return
    app = AdobeBlockApp()
    app.mainloop()


if __name__ == "__main__":
    main()
