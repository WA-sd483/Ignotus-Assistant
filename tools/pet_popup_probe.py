"""真机量测：桌宠一族顶层窗的 **Windows 身份**（标题 / 样式 / 属主 / 进程 AUMID）。

用法（项目根目录；**不是**离屏，屏幕上会闪一下桌宠）：
    .venv\\Scripts\\python.exe tools\\pet_popup_probe.py

为什么要单独留一个真机探针（docs/02 §34）：
  「被管家类软件当成弹窗拦截」这条**离屏量不出来** —— 离屏平台不建真正的 HWND，
  `GetWindowTextW` / `GetWindowLongPtrW` / `GetCurrentProcessExplicitAppUserModelID`
  全都**没有对象可量**（这正是它必须走真机的原因，与 §17 的窗口探针同一种情况）。

量什么（修前 / 修后的对照就在这几行）：
  * 窗口**标题**：修前 = 解释器名 `python`（Qt 用 `applicationName` 给「没标题的顶层窗」兜底，
    而我们从没设过它），修后 = `Ignotus Assistant`；
  * 进程 **AppUserModelID**：修前 `GetCurrentProcessExplicitAppUserModelID` 返回 `E_FAIL`（没有），
    修后 = `IgnotusAssistant`；
  * 窗口类名 / `GWL_STYLE` / `GWL_EXSTYLE` / `GW_OWNER`：**只留档、不做判据** ——
    `WS_POPUP` + `WS_EX_TOOLWINDOW|WS_EX_TOPMOST` + **无属主** + 无标题就是弹窗画像；
    但这几项都是**设计**（无边框 + 置顶 + 不进任务栏），不打算改，改了就不再是桌宠。

  ★本机的「弹窗拦截」来自 **华为电脑管家**（`components\\PCOptimization\\PopUpBlockingMgr.dll`），
    它的白名单在管家自己的界面里 —— **探针动不了它**，这里只保证我们这侧不像匿名弹窗。

不写 config.json（`save_config` 被拦）、不碰注册表、不起麦克风、不出声。
"""
import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))

from PySide6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from app import gui  # noqa: E402
from app import winapp  # noqa: E402
from app.pet import PetWindow  # noqa: E402

gui.save_config = lambda cfg: None          # 不写回真实 config.json

u32 = ctypes.windll.user32
sh = ctypes.windll.shell32
u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
u32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
u32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
u32.GetWindow.restype = wintypes.HWND
u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
sh.GetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.POINTER(ctypes.c_wchar_p)]

GWL_STYLE, GWL_EXSTYLE, GW_OWNER = -16, -20, 4
TOOL_FLAGS = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
BITS = {
    "WS_POPUP": 0x80000000, "WS_CAPTION": 0x00C00000,
    "WS_EX_TOOLWINDOW": 0x00000080, "WS_EX_TOPMOST": 0x8, "WS_EX_NOACTIVATE": 0x08000000,
    "WS_EX_LAYERED": 0x00080000, "WS_EX_TRANSPARENT": 0x20,
}

app = QApplication.instance() or QApplication([])
print("platform =", app.platformName())


def settle(ms=250):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    app.processEvents()


def ident(w):
    """一个顶层窗的 Windows 身份（标题 / 类名 / 样式位 / 属主）。"""
    h = int(w.winId())
    buf = ctypes.create_unicode_buffer(512)
    u32.GetClassNameW(h, buf, 512)
    cls = buf.value
    u32.GetWindowTextW(h, buf, 512)
    style = u32.GetWindowLongPtrW(h, GWL_STYLE) & 0xFFFFFFFF
    ex = u32.GetWindowLongPtrW(h, GWL_EXSTYLE) & 0xFFFFFFFF
    return {"hwnd": h, "class": cls, "title": buf.value, "style": style, "ex": ex,
            "owner": u32.GetWindow(h, GW_OWNER),
            "style_bits": [k for k, v in BITS.items() if style & v],
            "ex_bits": [k for k, v in BITS.items() if ex & v]}


REPORT = []


def check(name, ok, extra=""):
    REPORT.append((name, bool(ok)))
    print(("OK   " if ok else "FAIL ") + name + (("   <" + str(extra) + ">") if extra else ""))


# --- 对照：**设应用名之前**建的窗口，标题就是解释器名（= 用户看到的那版画像） ---
_control = QWidget()
_control.setWindowFlags(TOOL_FLAGS)
_control.setAttribute(Qt.WA_TranslucentBackground)
_control.resize(120, 120)
_control.show()
settle()
_control_id = ident(_control)
_control.hide()

# --- 修法：与 `app/main.py` 启动时**同一顺序**（注册 AUMID → 设应用名 → 再建窗） ---
aumid_ok = winapp.ensure_app_id()
app.setApplicationName(winapp.APP_TITLE)

pet = PetWindow(BASE / "pet" / "alice")
pet.move(200, 200)
pet.show()
settle(500)

# 气泡 / 状态提示 / 手图 / 思考气泡都是**独立的顶层窗**，但只有真建过 HWND 才量得到 ——
# 用 `winId()` 强制生成（不 show，不打扰用户）。
for _attr in ("_bubble", "_toast", "_patpat_ov", "_thinking_ov"):
    try:
        int(getattr(pet, _attr).winId())
    except Exception as _exc:  # noqa: BLE001
        print("  (跳过 %s: %s)" % (_attr, _exc))
settle()

FAMILY = [("桌宠窗", pet)]
for _attr, _name in (("_bubble", "聊天气泡"), ("_toast", "状态提示"),
                     ("_patpat_ov", "摸摸手图"), ("_thinking_ov", "思考气泡")):
    _w = getattr(pet, _attr, None)
    if _w is not None:
        FAMILY.append((_name, _w))

print()
print("== 1. 身份对照（修前画像 / 修后） ==")
print("  对照（设应用名之前）：title=%r  ex=%s" % (_control_id["title"], _control_id["ex_bits"]))
check("对照：设应用名之前建的窗口，标题是解释器名（不是应用名）—— 这就是修前的画像",
      _control_id["title"] != winapp.APP_TITLE, _control_id["title"])

print()
print("== 2. 桌宠一族顶层窗的身份 ==")
for _name, _w in FAMILY:
    i = ident(_w)
    print("  %-6s hwnd=%d class=%s" % (_name, i["hwnd"], i["class"]))
    print("         title=%r  owner=%s" % (i["title"], i["owner"]))
    print("         style=0x%08X %s" % (i["style"], i["style_bits"]))
    print("         ex   =0x%08X %s" % (i["ex"], i["ex_bits"]))
    check("%s 的标题 = %s（不是 python）" % (_name, winapp.APP_TITLE),
          i["title"] == winapp.APP_TITLE, i["title"])

p = ctypes.c_wchar_p()
hr = sh.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(p))
print()
print("== 3. 进程身份 ==")
print("  ensure_app_id() =", aumid_ok)
print("  GetCurrentProcessExplicitAppUserModelID hr=%s value=%r"
      % (hex(hr & 0xFFFFFFFF), p.value or ""))
check("★进程 AppUserModelID 读回来 = %s" % winapp.APP_ID,
      (p.value or "") == winapp.APP_ID, "%r hr=%s" % (p.value, hex(hr & 0xFFFFFFFF)))

print()
_bad = [n for n, ok in REPORT if not ok]
print("真机探针：%d 项，失败 %d 项" % (len(REPORT), len(_bad)))
print("ALL_OK" if not _bad else "FAILED")

pet.close()
settle(200)
sys.exit(1 if _bad else 0)