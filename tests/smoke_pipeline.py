# -*- coding: utf-8 -*-
"""冒烟测试：回复流水线（**整段**合成 + 与中文就绪后同刻输出）。

覆盖两块，都不联网、不发声：
  1. `app.pipeline.SpeakPipeline` —— 时序用假函数卡准（合成 / 播放 / 清理全是记录器）；
  2. 回复气泡的界面部分（`MainWindow.begin/finish_assistant_message`）。

重点盯的是「会静默坏掉、肉眼不易发现」的那些行为：
  - 日语必须**整段一次**提交合成（一旦退回逐句，就会重新出现句间停顿）；
  - 合成不许等闸门（否则就退回成"整段串行"，白做流水线）；
  - 开场必须等「中文吐完」（闸门），否则「先听见声音、过一会儿才看见字」；
  - 开场时刻必须是 max(合成完, 闸门开) —— 两个方向都要验；
  - 「揭示文字」必须由 `play` 在**声音真正开始**处回调，绝不能在 play 之前 ——
    否则真机上就是「先看见字、后听见声」（设备打开耗时被算成了文字抢跑）；
  - `play` 异常 / 忘了回调时也必须把文字揭示出来（回复不能被吞掉）；
  - `should_start` 说不许开场（API 被切走）时不出字、不出声、不收尾，但文件要清掉；
  - 没有任何音频时 started / finished 也必须触发，否则状态永远停在「思考中」；
  - 中止后不许再回调（否则两条回复同时改界面状态）；
  - 气泡宽度必须「短文本单行紧贴、长文本撑到上限（聊天区一半）就换行」，
    且**窗口变宽时已有气泡要跟着放宽** —— 不能停在旧宽度上（Qt 对换行标签的
    sizeHint 会猜一个很窄的宽度，长文本永远撑不到上限，所以实际宽度是钉死的）。
  - **系统消息必须换行且不参与「最小宽度」诉求**：否则它那条单行宽会把滚动区内容顶到
    视口之外，水平滚动条又是关的 ⇒ 靠右的用户气泡右端被裁掉（看着像「向右偏移、只剩左半」）。

跑法（在项目根目录）：
    .venv\\Scripts\\python.exe tests\\smoke_pipeline.py
"""
import ast
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:  # 控制台重定向时保证中文输出可读
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

fails = []
total = [0]


def check(name, ok, detail=""):
    total[0] += 1
    print(("OK   " if ok else "FAIL ") + name + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def wait_until(pred, timeout=3.0, step=0.01):
    """轮询等待条件成立（流水线是异步的，只能等）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(step)
    return pred()


from app.pipeline import SpeakPipeline  # noqa: E402
from app import main as mainmod  # noqa: E402

# ---- ★2026-11-16：首唤醒「文字已出但语音迟到」的回收判据 ----
check("★语音迟到看门狗：固定再等 12 秒（绝对值）",
      mainmod.REPLY_AUDIO_ABANDON_MS == 12000, str(mainmod.REPLY_AUDIO_ABANDON_MS))
check("★语音迟到看门狗：当前轮 + 未睡下 + 尚未开口 ⇒ 放弃",
      mainmod.should_abandon_late_audio(3, 3, False, False) is True)
check("★语音迟到看门狗：已经开口 / 过期轮次 / 已睡下 ⇒ 都不许动",
      mainmod.should_abandon_late_audio(3, 3, False, True) is False
      and mainmod.should_abandon_late_audio(2, 3, False, False) is False
      and mainmod.should_abandon_late_audio(3, 3, True, False) is False)


class Recorder:
    """假 synth / play / remove：把调用记下来，并可控地失败或变慢。"""

    def __init__(self, delays=None):
        self.events = []
        self.synths = []
        self.plays = []
        self.removed = []
        self._delays = delays or {}
        self.lock = threading.Lock()

    def synth(self, text):
        with self.lock:
            self.synths.append(text)
        delay = self._delays.get(text, 0.0)
        if delay:
            time.sleep(delay)
        return f"wav::{text}"

    def play(self, path, on_started=None):
        """假播放：契约是「在声音真正开始处回调 on_started」。"""
        with self.lock:
            self.plays.append(path)
        if on_started is not None:
            on_started()

    def remove(self, path):
        with self.lock:
            self.removed.append(path)


def boom(_path, _on_started=None):
    raise RuntimeError("设备炸了")


# ========== 1. 整段一次合成，且合成不等闸门 ==========
print("== 1. 整段一次合成；合成照跑、播放等闸门 ==")
rec = Recorder()
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove)
TEXT = "おはよう。今日はいい天気ですね。"
pipe.speak(TEXT)
check("只提交一次合成", wait_until(lambda: len(rec.synths) == 1), str(rec.synths))
check("合成的是**整段**（没有被拆成一句句）", rec.synths == [TEXT], str(rec.synths))
time.sleep(0.1)
check("闸门没开 → 一次都不播（合成照跑）", rec.plays == [], str(rec.plays))
pipe.release_text_gate()
check("闸门一开就播", wait_until(lambda: len(rec.plays) == 1), str(rec.plays))
check("**只播一次**（整段无缝，不是逐句播）", rec.plays == [f"wav::{TEXT}"], str(rec.plays))
check("播完清理临时文件", rec.removed == rec.plays, str(rec.removed))


# ========== 2. 开场被闸门挡住（同步不变式）==========
print("== 2. on_started 被闸门挡住（文字与声音同刻）==")
rec = Recorder()
started, finished = [], []
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove,
                     on_started=lambda: started.append(time.monotonic()),
                     on_finished=lambda: finished.append(1))
pipe.speak("一整段日语。")
check("合成已完成", wait_until(lambda: len(rec.synths) == 1), str(rec.synths))
time.sleep(0.2)
check("闸门未开：不开场、不播放（等于界面不出字）",
      started == [] and rec.plays == [], str((started, rec.plays)))
check("has_started 仍是 False（回退判断要用）", pipe.has_started is False)
pipe.release_text_gate()
check("闸门一开立刻开场", wait_until(lambda: len(started) == 1), str(started))
check("has_started 变 True", wait_until(lambda: pipe.has_started), str(pipe.has_started))
check("on_started 只触发一次", len(started) == 1, str(started))
check("播完会收尾 finished", wait_until(lambda: len(finished) == 1), str(finished))


# ========== 3. 开场时刻 = max(合成完, 闸门开) ==========
print("== 3. 开场时刻 = max(合成完, 闸门开) ==")
# 3a. 合成慢（0.30s）、闸门立刻开 → 必须等合成
rec = Recorder(delays={"慢段。": 0.30})
started = []
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove,
                     on_started=lambda: started.append(time.monotonic()))
t0 = time.monotonic()
pipe.speak("慢段。")
pipe.release_text_gate()
ok = wait_until(lambda: len(started) == 1, 1.5)
dt = (started[0] - t0) if started else None
check("合成慢 → 等合成完才开场（>= 0.25s）", ok and dt is not None and dt >= 0.25, str(dt))

# 3b. 合成快、闸门晚到（0.30s）→ 必须等闸门
rec = Recorder()
started = []
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove,
                     on_started=lambda: started.append(time.monotonic()))
t0 = time.monotonic()
pipe.speak("快段。")
timer = threading.Timer(0.30, pipe.release_text_gate)
timer.start()
ok = wait_until(lambda: len(started) == 1, 1.5)
dt = (started[0] - t0) if started else None
check("合成快 → 等中文（闸门）才开场（>= 0.25s）", ok and dt is not None and dt >= 0.25, str(dt))
check("合成确实早于开场完成（真并行，不是串行）", rec.synths == ["快段。"], str(rec.synths))
timer.cancel()


# ========== 4. 揭示文字的时机 = play 回调（不能抢在声音前面）==========
print("== 4. 文字在「声音开始」那一刻才揭示（不能抢跑）；should_start 闸门 ==")
order = []


def play_with_cb(path, on_started=None):
    order.append("play_enter")
    if on_started:
        on_started()
    order.append("play_exit")


pipe = SpeakPipeline(synth=lambda t: "wav", play=play_with_cb, remove=lambda p: None,
                     on_started=lambda: order.append("reveal"))
pipe.speak("一整段。")
pipe.release_text_gate()
check("揭示发生在 play **内部**（= 声音开始时，不会先出字后出声）",
      wait_until(lambda: order[:3] == ["play_enter", "reveal", "play_exit"]), str(order))

# play 忘了回调 → 流水线必须在 play 返回后补一次（宁可文字晚一点，也不能把回复吞掉）
order2 = []
pipe = SpeakPipeline(synth=lambda t: "wav", play=lambda p, on_started=None: order2.append("play_enter"),
                     remove=lambda p: None, on_started=lambda: order2.append("reveal"))
pipe.speak("一整段。")
pipe.release_text_gate()
check("play 没回调时补一次揭示（回复不会被吞掉）",
      wait_until(lambda: order2 == ["play_enter", "reveal"]), str(order2))

# API 被切走 / 回退重试：should_start 说不许开场 → 不出字、不出声、不收尾
rec = Recorder()
hit = {"started": 0, "finished": 0}
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove,
                     on_started=lambda: hit.__setitem__("started", hit["started"] + 1),
                     on_finished=lambda: hit.__setitem__("finished", hit["finished"] + 1),
                     should_start=lambda: False)
pipe.speak("一整段。")
pipe.release_text_gate()
time.sleep(0.2)
check("should_start=False → 不出字、不出声",
      hit["started"] == 0 and rec.plays == [], str((hit, rec.plays)))
check("should_start=False → 不触发 finished（界面交给接替者）", hit["finished"] == 0, str(hit))
check("should_start=False → 合成出的文件仍被清理", rec.removed == ["wav::一整段。"], str(rec.removed))

# should_start 自己抛异常 → 按「允许」处理（判断出错不能把回复吞掉）
rec = Recorder()
hit = {"started": 0}
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove,
                     on_started=lambda: hit.__setitem__("started", hit["started"] + 1),
                     should_start=lambda: 1 / 0)
pipe.speak("一整段。")
pipe.release_text_gate()
check("should_start 抛异常时按允许处理（不吞回复）",
      wait_until(lambda: hit["started"] == 1), str(hit))


# ========== 5. 一句音频都没有时也要开场 / 收尾 ==========
print("== 5. 没有音频（静音 / 合成失败）==")
rec = Recorder()
hit = {"started": 0, "finished": 0}
pipe = SpeakPipeline(synth=lambda t: None, play=rec.play, remove=rec.remove,
                     on_started=lambda: hit.__setitem__("started", hit["started"] + 1),
                     on_finished=lambda: hit.__setitem__("finished", hit["finished"] + 1),
                     silent_hold=0.05)
pipe.speak("有字但不出声。")
time.sleep(0.15)
check("闸门没开时不算开场（不能抢在文字前面）", hit["started"] == 0, str(hit))
pipe.release_text_gate()
check("闸门开后照样触发 started", wait_until(lambda: hit["started"] == 1), str(hit))
check("并且会收尾 finished（否则状态永远停在思考中）",
      wait_until(lambda: hit["finished"] == 1), str(hit))
check("没有声音可播 → 一次播放都没有", rec.plays == [], str(rec.plays))


# ========== 6. 中止：不再回调、不再播放、合成出的文件要清掉 ==========
print("== 6. cancel 中止 ==")
rec = Recorder(delays={"慢段。": 0.4})
hit = {"started": 0, "finished": 0}
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove,
                     on_started=lambda: hit.__setitem__("started", hit["started"] + 1),
                     on_finished=lambda: hit.__setitem__("finished", hit["finished"] + 1))
pipe.speak("慢段。")
wait_until(lambda: len(rec.synths) == 1)
pipe.cancel()                      # 合成还在飞的时候中止
check("中止后不触发 started",
      wait_until(lambda: len(rec.removed) >= 1, 1.0) and hit["started"] == 0, str(hit))
check("中止后不触发 finished", hit["finished"] == 0, str(hit))
check("中止后不播放", rec.plays == [], str(rec.plays))
check("飞在半路的合成结果被清理（不留临时文件）", rec.removed == ["wav::慢段。"], str(rec.removed))

# 等在闸门上的合成线程要被 cancel **立刻**唤醒（而不是干等 gate_timeout）
rec = Recorder()
hit = {"started": 0}
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove,
                     on_started=lambda: hit.__setitem__("started", hit["started"] + 1),
                     gate_timeout=30.0)
pipe.speak("等着。")
wait_until(lambda: len(rec.synths) == 1)
pipe.cancel()
check("cancel 能立刻叫醒等闸门的线程（不干等 30s 超时）",
      wait_until(lambda: rec.removed == ["wav::等着。"], 1.0) and hit["started"] == 0,
      str((rec.removed, hit)))


# ========== 7. 边界：空文本 / 重复 speak / 播放失败 / 幂等 ==========
print("== 7. 边界行为 ==")
rec = Recorder()
hit = {"started": 0, "finished": 0}
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove,
                     on_started=lambda: hit.__setitem__("started", hit["started"] + 1),
                     on_finished=lambda: hit.__setitem__("finished", hit["finished"] + 1),
                     silent_hold=0.02)
pipe.speak("   ")
check("空文本不合成", rec.synths == [], str(rec.synths))
pipe.release_text_gate()
check("空文本仍会开场 + 收尾（界面不会卡在思考中）",
      wait_until(lambda: hit["started"] == 1 and hit["finished"] == 1), str(hit))

rec = Recorder()
pipe = SpeakPipeline(synth=rec.synth, play=rec.play, remove=rec.remove)
pipe.speak("第一次。")
pipe.speak("第二次。")
pipe.release_text_gate()
wait_until(lambda: len(rec.plays) == 1)
time.sleep(0.1)
check("一条回复只合成 / 播放一次（重复 speak 被忽略）",
      rec.synths == ["第一次。"] and rec.plays == ["wav::第一次。"], str((rec.synths, rec.plays)))

rec2 = Recorder()
hit2 = {"finished": 0, "started": 0}
pipe2 = SpeakPipeline(synth=rec2.synth, play=boom, remove=rec2.remove,
                      on_started=lambda: hit2.__setitem__("started", hit2["started"] + 1),
                      on_finished=lambda: hit2.__setitem__("finished", hit2["finished"] + 1))
pipe2.speak("一。")
pipe2.release_text_gate()
check("播放抛异常仍会收尾", wait_until(lambda: hit2["finished"] == 1), str(hit2))
check("播放抛异常时文字照样揭示（回复不会被吞掉）", hit2["started"] == 1, str(hit2))
check("播放抛异常仍会清理临时文件", rec2.removed == ["wav::一。"], str(rec2.removed))

pipe3 = SpeakPipeline(synth=rec2.synth, play=rec2.play, remove=rec2.remove)
pipe3.release_text_gate()
pipe3.release_text_gate()
pipe3.cancel()
pipe3.cancel()
check("release / cancel 幂等，不抛异常", True)


# ========== 8. 回复气泡：一次性出现 + 聊天记录 ==========
print("== 8. 界面：回复气泡一次性出现 + 聊天记录 ==")
import app.config as cfgmod  # noqa: E402

tmp_dir = Path(tempfile.mkdtemp(prefix="ignotus_pipeline_smoke_"))
cfgmod.CONFIG_PATH = tmp_dir / "config.json"
cfg = cfgmod.load_config()

from PySide6.QtWidgets import QApplication  # noqa: E402

from app import gui  # noqa: E402

qapp = QApplication.instance() or QApplication(sys.argv)

win = gui.MainWindow(cfg)
win.show()
win.activateWindow()
qapp.processEvents()
check("测试前置：主窗口停在聊天页且处于前台", win.is_chat_visible() is True)
role = cfg.get("current_role", "alice")

FULL = "今天天气不错，要不要一起出去走走？"
win.begin_assistant_message(role, "爱丽丝", FULL)
qapp.processEvents()
qapp.processEvents()
bubbles = win._chat_view._container.findChildren(gui._Bubble)
check("气泡里一次就是完整文本（不再逐段回填）",
      bool(bubbles) and bubbles[-1]._lbl.text() == FULL, [b._lbl.text() for b in bubbles][-1:])
check("气泡已按完整文本撑开（不是半截高度）", bool(bubbles) and bubbles[-1].height() > 20,
      str(bubbles[-1].height() if bubbles else None))

# ---- 2026-11-21：聊天区角色气泡的逐字水墨显影 ----
print("== 8b. 聊天角色气泡逐字水墨显影 ==")
check("相邻字的显影间隔 = 30ms",
      gui.INK_STAGGER_MS == 30, str(gui.INK_STAGGER_MS))
check("单字高斯模糊 → 清晰 = 150ms",
      gui.INK_FOCUS_MS == 150, str(gui.INK_FOCUS_MS))
check("总时长 = (字数-1)×30 + 150", gui._ink_total_ms(3) == 210
      and gui._ink_total_ms(0) == 0, str(gui._ink_total_ms(3)))
check("角色气泡用的是 _InkLabel，且实时消息开启水墨",
      bool(bubbles) and isinstance(bubbles[-1]._lbl, gui._InkLabel)
      and bubbles[-1]._lbl.ink_enabled,
      type(bubbles[-1]._lbl).__name__ if bubbles else "None")
_lay0 = gui._ink_layers_at(0, 30)
_lay1 = gui._ink_layers_at(1, 30)
check("★相邻字错开：第 0 字 30ms 已开始对焦，第 1 字此刻还没显影",
      _lay0[1] > 0 and _lay1[1] == 0 and _lay1[0] == 0,
      f"g0={_lay0} g1={_lay1}")
check("★晕染先出现再收束：中段有晕染层，结束时只剩清晰层",
      gui._ink_layers_at(0, 75)[0] > 0
      and gui._ink_layers_at(0, 75)[2] > 0
      and gui._ink_layers_at(0, 150) == (0.0, 1.0, 0.0),
      f"mid={gui._ink_layers_at(0, 75)} end={gui._ink_layers_at(0, 150)}")
_ink_lbl = bubbles[-1]._lbl
_ink_glyphs = _ink_lbl._ink_layout()
_ink_img, _ink_blur_pad = _ink_lbl._ink_art(_ink_glyphs[0])
_ink_corner = _ink_img.pixelColor(0, 0).alpha()
_ink_mid = max(_ink_img.pixelColor(_x, _y).alpha()
               for _y in range(_ink_img.height()) for _x in range(_ink_img.width()))
check("★高斯晕染位图：保留透明边，中心有墨色像素（不是简单放大文字）",
      len(_ink_glyphs) >= 5 and _ink_corner == 0 and _ink_mid > 0
      and _ink_img.width() > int(_ink_glyphs[0]["adv"]) + 2 * gui._InkLabel.PAD,
      f"glyphs={len(_ink_glyphs)} corner={_ink_corner} mid={_ink_mid} w={_ink_img.width()}")
check("★水平基线：_InkLabel 显式 indent=0（不再带 QLabel 默认隐式缩进）",
      _ink_lbl.indent() == 0, str(_ink_lbl.indent()))

# 同一条文字：自绘全清晰帧 vs 动画结束后的 QLabel 原生帧，边界必须重合
_shift_lbl = gui._InkLabel("对齐测试 ABC 123", ink=True)
_shift_lbl.setStyleSheet("padding:10px 14px; color:#334155; background:transparent;")
_shift_lbl.setWordWrap(True)
_shift_lbl.setFixedWidth(180)
_shift_lbl.show()
qapp.processEvents()
_shift_lbl._ink_layout()
_orig_layers = gui._ink_layers_at
try:
    gui._ink_layers_at = lambda _i, _t: (0.0, 1.0, 0.0)
    _shift_lbl._ink_done = False
    _shift_lbl._ink_clock.restart()
    _shift_lbl.update()
    qapp.processEvents()
    _custom_img = _shift_lbl.grab().toImage().convertToFormat(gui.QImage.Format_ARGB32)
    _shift_lbl.finish_ink()
    qapp.processEvents()
    _native_img = _shift_lbl.grab().toImage().convertToFormat(gui.QImage.Format_ARGB32)
finally:
    gui._ink_layers_at = _orig_layers
    _shift_lbl.hide()

def _alpha_bbox(_img):
    _xs, _ys = [], []
    for _py in range(_img.height()):
        for _px in range(_img.width()):
            if ((_img.pixel(_px, _py) >> 24) & 255) > 8:
                _xs.append(_px)
                _ys.append(_py)
    return (min(_xs), min(_ys), max(_xs), max(_ys)) if _xs else None

_shift_a = _alpha_bbox(_custom_img)
_shift_b = _alpha_bbox(_native_img)
check("★动画结束切回原生绘制不跳位：自绘清晰帧与 QLabel 原生帧边界完全一致",
      _shift_a is not None and _shift_a == _shift_b, f"custom={_shift_a} native={_shift_b}")
check("历史重建 / 用户消息可显式关闭水墨（不重放旧消息动画）",
      not gui._Bubble("旧消息", "assistant", ink=False)._lbl.ink_enabled)
check("★低层气泡默认关闭水墨，必须由实时可见路径显式开启",
      not gui._Bubble("默认静态", "assistant")._lbl.ink_enabled
      and not gui._Bubble("默认静态", "user")._lbl.ink_enabled)

# ---- 2026-12-04：只有聊天页可见且跟随时才播；晚到的首次绘制不补播 ----
_late_lbl = gui._InkLabel("迟到绘制", ink=True)
_late_lbl.resize(200, 60)
check("★水墨时钟从控件创建时开始走（不等到第一次 paintEvent）",
      _late_lbl._ink_clock.isValid())
time.sleep(0.3)
_late_lbl.show()
qapp.processEvents()
check("★创建后很久才首次显示：直接呈现完成态，不再补播一轮水墨",
      _late_lbl.ink_done is True and _late_lbl._ink_timer.isActive() is False)
_late_lbl.hide()

win._switch_right_panel(win.PAGE_API, animate=False)
qapp.processEvents()
win.begin_assistant_message(role, "爱丽丝", "设置在别的页面时的实时回复。")
qapp.processEvents()
_other_page_bubble = win._chat_view._container.findChildren(gui._Bubble)[-1]
check("★停在管理 / 设置页时创建的回复不启用水墨",
      not _other_page_bubble._lbl.ink_enabled
      and _other_page_bubble._lbl.ink_done is True)
win._switch_right_panel(win.PAGE_CHAT, animate=False)
qapp.processEvents()
check("★事后切回聊天页也不补播该条回复的水墨",
      not _other_page_bubble._lbl.ink_enabled
      and _other_page_bubble._lbl.ink_done is True)

win.hide()
qapp.processEvents()
win.begin_assistant_message(role, "爱丽丝", "窗口隐藏时的实时回复。")
qapp.processEvents()
_hidden_bubble = win._chat_view._container.findChildren(gui._Bubble)[-1]
check("★主窗口隐藏 / 最小化期间创建的回复不启用水墨",
      not _hidden_bubble._lbl.ink_enabled and _hidden_bubble._lbl.ink_done is True)
win.show()
win.activateWindow()
qapp.processEvents()
check("★重新显示并回到聊天页后，旧回复仍保持静态",
      not _hidden_bubble._lbl.ink_enabled and _hidden_bubble._lbl.ink_done is True)

before = len(win._chat_history.get(role, []))
win.finish_assistant_message(role, FULL)
hist = win._chat_history.get(role, [])
check("收尾时以完整中文写进聊天记录",
      len(hist) == before + 1 and hist[-1]["role"] == "assistant" and hist[-1]["text"] == FULL,
      str(hist[-1:]))
win.finish_assistant_message(role, "   ")
check("空白最终文字不写进聊天记录", len(win._chat_history.get(role, [])) == before + 1,
      str(win._chat_history.get(role, [])[-1:]))

# 非流式 / 回退路径：`add_assistant_message` 建气泡并落记录（等价于「建 + 收尾」）
n_before = len(win._chat_view._container.findChildren(gui._Bubble))
win.add_assistant_message(role, "爱丽丝", "回退路径的整段回复。")
qapp.processEvents()
qapp.processEvents()
n_after = len(win._chat_view._container.findChildren(gui._Bubble))
check("非流式路径也建气泡", n_after == n_before + 1, f"{n_before} -> {n_after}")
check("非流式路径也落聊天记录",
      win._chat_history.get(role, [])[-1]["text"] == "回退路径的整段回复。",
      str(win._chat_history.get(role, [])[-1:]))


# ========== 9. 气泡宽度：短文本单行紧贴、长文本撑到聊天区中线 ==========
print("== 9. 气泡宽度：单行紧贴 / 长文本撑到中线 ==")
cv = win._chat_view
qapp.processEvents()

SHORT_TXT = "收到，老师。"
LONG_TXT = ("今天天气不错，要不要一起出去走走？顺路可以看看新开的那家书店，"
            "听说里面有一整面墙的推理小说。")

half = cv._content_width() // 2
check("用户侧上限 = 聊天区可用宽的一半（左右平分）",
      cv.bubble_max_width("user") == max(cv.MIN_BUBBLE_W, half),
      f"{cv.bubble_max_width('user')} vs {max(cv.MIN_BUBBLE_W, half)}")
check("角色侧上限再扣掉头像占位（36+10），两侧气泡内边缘才都落在中线上",
      cv.bubble_max_width("assistant")
      == max(cv.MIN_BUBBLE_W, half - cv.AVATAR_W - cv.AVATAR_GAP),
      str(cv.bubble_max_width("assistant")))

b_us = cv.add_bubble("user", "你", SHORT_TXT)
b_ul = cv.add_bubble("user", "你", LONG_TXT)
b_as = cv.add_bubble("assistant", "爱丽丝", SHORT_TXT, role_key=role, ink=True)
b_al = cv.add_bubble("assistant", "爱丽丝", LONG_TXT, role_key=role, ink=True)
for _ in range(3):
    qapp.processEvents()

_ink_ys = [g["y"] for g in b_al._lbl._ink_layout()]
check("★多行角色气泡：逐字坐标按累计行高下移，不会把第二行叠在第一行",
      len(set(round(y, 3) for y in _ink_ys)) >= 2 and min(_ink_ys) == 0.0,
      str(sorted(set(round(y, 2) for y in _ink_ys))))

check("短文本：气泡宽度 = 单行自然宽（紧贴文字，没被撑到上限）",
      b_us.fit_width_value == cv._natural_width(SHORT_TXT)
      and b_us.fit_width_value < cv.bubble_max_width("user"),
      f"{b_us.fit_width_value} / nat {cv._natural_width(SHORT_TXT)} / max {cv.bubble_max_width('user')}")
check("★聊天区只给角色消息加水墨；用户消息立即显示",
      isinstance(b_us._lbl, gui._InkLabel) and not b_us._lbl.ink_enabled
      and isinstance(b_as._lbl, gui._InkLabel) and b_as._lbl.ink_enabled)
check("短文本：真的渲染成一行（高度 < 长文本气泡）",
      b_us._lbl.height() < b_ul._lbl.height(),
      f"{b_us._lbl.height()} vs {b_ul._lbl.height()}")
check("长文本：气泡撑到上限才换行（用户侧）",
      b_ul.fit_width_value == cv.bubble_max_width("user"), str(b_ul.fit_width_value))
check("长文本：气泡撑到上限才换行（角色侧，上限已扣头像）",
      b_al.fit_width_value == cv.bubble_max_width("assistant"), str(b_al.fit_width_value))
check("两侧气泡的「内边缘」对齐同一条中线（左边缘宽度差 = 头像占位）",
      b_ul.fit_width_value - b_al.fit_width_value == cv.AVATAR_W + cv.AVATAR_GAP,
      f"{b_ul.fit_width_value} - {b_al.fit_width_value}")
cv.show_thinking("爱丽丝", role_key=role)
qapp.processEvents()
think = cv._thinking_row.findChildren(gui._Bubble)[-1] if cv._thinking_row else None
check("「正在思考...」气泡短文本单行紧贴、不超过上限",
      think is not None and think.fit_width_value <= cv.bubble_max_width("assistant"),
      str(think.fit_width_value if think else None))
cv.hide_thinking()
qapp.processEvents()

# 窗口变宽 → 已有气泡跟着放宽（而不是停在旧宽度上）
wide_before = b_ul.fit_width_value
win.resize(1200, 540)
for _ in range(3):
    qapp.processEvents()
check("窗口变宽后，已有气泡的上限与宽度一起更新",
      b_ul.fit_width_value == cv.bubble_max_width("user")
      and b_ul.fit_width_value > wide_before,
      f"{wide_before} -> {b_ul.fit_width_value}")
check("窗口变宽后短文本气泡仍紧贴文字（不会被拉宽）",
      b_us.fit_width_value == cv._natural_width(SHORT_TXT), str(b_us.fit_width_value))
win.resize(820, 540)
for _ in range(3):
    qapp.processEvents()

# 极窄窗口：上限不能塌成 0（有 MIN 兜底）
win.resize(360, 540)
for _ in range(3):
    qapp.processEvents()
check("极窄窗口时上限有兜底（不塌成 0）",
      cv.bubble_max_width("user") == cv.MIN_BUBBLE_W
      and cv.bubble_max_width("assistant") == cv.MIN_BUBBLE_W,
      f"{cv.bubble_max_width('user')} / {cv.bubble_max_width('assistant')}")
win.resize(820, 540)
for _ in range(3):
    qapp.processEvents()

# ---- 系统消息不能把内容区「顶宽」（否则靠右的用户气泡右端被裁掉）----
# 真实现象：进入防遮挡模式后落了一条较长的系统消息，用户自己的气泡「向右偏移、只剩左半截」，
# 退出防遮挡也不恢复。根因是 `add_system()` 的 QLabel **没换行** → `minimumSizeHint` = 整段
# 单行宽 → 滚动区 `_container` 最小宽被顶到视口之外；水平滚动条关闭 ⇒ 直接裁右边。
# 靠右的 user 气泡首当其冲（assistant 靠左，所以只有「我的消息」看着坏了）。
from PySide6.QtCore import QPoint  # noqa: E402

LONG_SYS = ("已进入防遮挡模式：桌宠压扁待机、不再动画，避免挡住其他软件。"
            "说「退出防遮挡模式」或右键桌宠选「防遮挡模式」可恢复。")
cv.add_system(LONG_SYS)
b_sys_user = cv.add_bubble("user", "你", "进入防遮挡模式")
for _ in range(5):
    qapp.processEvents()

vp = cv._scroll.viewport()
check("长系统消息不会把内容区最小宽顶到视口之外",
      cv._container.width() <= vp.width(),
      f"container {cv._container.width()} vs viewport {vp.width()}")
check("长系统消息之后，用户气泡右边缘仍落在视口内（没有被裁）",
      b_sys_user.mapTo(vp, QPoint(0, 0)).x() + b_sys_user.width() <= vp.width(),
      f"right {b_sys_user.mapTo(vp, QPoint(0, 0)).x() + b_sys_user.width()} vs {vp.width()}")

sys_lbls = [lb for lb in cv._container.findChildren(gui.QLabel) if lb.text() == LONG_SYS]
sys_lbl = sys_lbls[0] if sys_lbls else None
check("系统消息标签已开启自动换行", sys_lbl is not None and sys_lbl.wordWrap())
check("系统消息标签的最小宽度诉求很小（不参与顶宽）",
      sys_lbl is not None and sys_lbl.minimumSizeHint().width() < 100,
      str(sys_lbl.minimumSizeHint().width() if sys_lbl else None))
check("系统消息换行后高度按真实宽度算（文字不被纵向裁）",
      sys_lbl is not None
      and abs(sys_lbl.height() - sys_lbl.heightForWidth(sys_lbl.width())) <= 1
      and sys_lbl.sizePolicy().hasHeightForWidth(),
      f"h={sys_lbl.height() if sys_lbl else None} hfw="
      f"{sys_lbl.heightForWidth(sys_lbl.width()) if sys_lbl else None}")

win.mark_quitting()
win.deleteLater()
qapp.processEvents()

# ---- 探针替身的「公开名」必须与真实模块对齐（2026-09-30 新增）----
# 4 个端到端探针（boot / danger / reply / sleep）用 `types.ModuleType` 造 `app.tts` / `app.asr` 替身，
# 再真的跑一次 `app.main.main()`。
# ★★**替身少一个名字 = `main.py` 的 worker 线程 `from .tts import X` 抛 ImportError** ⇒
#   线程**静默死掉**（异常只打在 stderr）⇒ 现象是「AI 一直不回复」，用例**级联**失败。
#   2026-09-30 实测踩过：新加的 `DEFAULT_TEXT_LANGUAGE` 没同步进替身，
#   `smoke_permissions` / `smoke_sleep` / `reply_probe` **三套集体假红** —— 而报错长这样：
#   `ImportError: cannot import name 'DEFAULT_TEXT_LANGUAGE' from 'app.tts' (unknown location)`
#   （`unknown location` 就是"这是个内存里造的替身、没有 __file__"的指纹）。
# 所以这里按 **AST** 把两边比一遍，让「加了新公开名、忘了同步替身」在**秒级**暴露，
# 而不是等到跑完整套才看到一堆莫名其妙的失败。
print()
print("== 10. 探针替身 ⊆ 真实模块：公开名不许漏 ==")


def _imported_names(modname: str) -> set:
    """`app/*.py` 里所有 `from .<modname> import a, b` 的**被导入名**。"""
    names = set()
    for src in (Path(__file__).resolve().parent.parent / "app").glob("*.py"):
        tree = ast.parse(src.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").lstrip(".") == modname:
                names.update(a.name for a in node.names)
    return names


def _stubbed_names(path: Path, modname: str) -> set:
    """探针里 `_stub("<modname>", **kwargs)` 提供的名字（只认**字面量**第一个参数）。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "_stub" and node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == modname):
            found.update(kw.arg for kw in node.keywords if kw.arg)
    return found


_TESTS = Path(__file__).resolve().parent
for _probe in sorted(_TESTS.glob("*_probe.py")):
    for _mod in ("tts", "asr"):
        _want = _imported_names(_mod)
        if not _want:
            continue
        _have = _stubbed_names(_probe, f"app.{_mod}")
        if not _have:
            continue          # 这个探针没替身该模块（比如 danger_probe 不替 asr 的某几个名）
        _miss = sorted(_want - _have)
        check(f"{_probe.name} 的 app.{_mod} 替身覆盖了 app 代码导入的全部名字",
              not _miss, f"缺 {_miss}")

# ========== 11. 分次输出：触发判据 / 拆显示 / 间隔（纯函数）==========
# 2026-10-08 第十七批 `rev61`。落地口径见仓库外 `new-proj/角色分次输出方案.md` §13（§14 是
# 第十八批 `rev62` 的四条修订），实现全在 `app/split_reply.py`（纯函数，不碰 Qt / tts / 文件）。
# ★这里全部**钉绝对值**：触发窗口（2 句 / 含短句抬到 3 句）、**按句子**分段、关联词合并、
#   段末去句号、口癖显示写法、间隔上下限（静音模式 1.0s）、段数上限 —— 这些数字一旦被改动
#   而没人发现，用户看到的就是「回复节奏变了」这种**肉眼不易复现**的回归（方案 §8.4）。
print()
print("== 11. 分次输出：触发判据 / 拆显示 / 间隔（纯函数）==")
import random as _random  # noqa: E402

from app import split_reply as sr  # noqa: E402

# ---- 11.1 常量（钉绝对值：下游全是「常量 × 系数」，不钉住就成假绿）----
check("触发窗口：普通 2 句、含短句 3 句；短句上限 4 字；段数上限 3",
      (sr.NORMAL_MIN_SENTENCES, sr.SHORT_SENTENCE_MIN_SENTENCES,
       sr.SHORT_SENTENCE_MAX, sr.MAX_SEGMENTS) == (2, 3, 4, 3),
      str((sr.NORMAL_MIN_SENTENCES, sr.SHORT_SENTENCE_MIN_SENTENCES,
           sr.SHORT_SENTENCE_MAX, sr.MAX_SEGMENTS)))
check("间隔区间 = 0.30 ~ 0.70 秒（用户 2026-10-08 口径）",
      (sr.PAUSE_MIN, sr.PAUSE_MAX) == (0.30, 0.70), str((sr.PAUSE_MIN, sr.PAUSE_MAX)))
check("口癖的界面规范写法 = `邦邦卡邦——！`", sr.BANG_DISPLAY == "邦邦卡邦——！", sr.BANG_DISPLAY)
check("★静音模式的固定间隔 = 1.0s（用户 2026-10-08 口径：间隔时间**全部**改成 1 秒）",
      sr.MUTE_PAUSE_SECONDS == 1.0, str(sr.MUTE_PAUSE_SECONDS))

# ---- 11.2 数句：★核心回归 —— 连续「……」只算一句（用 ai.split_sentences 会算两句）----
from app.ai import split_sentences as _ai_split  # noqa: E402

_ELL = "因為愛麗絲的行動，添了不少麻煩……"
check("★省略号句：`……` 并作**一处**句末 ⇒ 1 句（旧的 `ai.split_sentences` 会切成 2 段）",
      sr.count_sentences(_ELL) == 1 and len(_ai_split(_ELL)) == 2,
      f"count={sr.count_sentences(_ELL)} ai_split={len(_ai_split(_ELL))}")
check("`——` / 连写标点也并作一处（`邦邦卡邦——！` = 1 句）",
      sr.count_sentences("邦邦卡邦——！") == 1, str(sr.count_sentences("邦邦卡邦——！")))
check("句末没标点的那一小截也算一句（`好的，沒關係。謝謝老師` = 2 句）",
      sr.count_sentences("好的，沒關係。謝謝老師") == 2)
check("换行 = 模型自己划的分段边界，本身就是一个断句点",
      sr.count_sentences("哇！\n老師\n是的") == 3, str(sr.count_sentences("哇！\n老師\n是的")))
check("空文本 = 0 句", sr.count_sentences("") == 0 and sr.count_sentences("   ") == 0)

# ---- 11.3 短句判定（1~4 字，**含标点**）----
check("`哇！`(2) / `老師`(2) / `是的`(2) 都是短句", all(
    sr.is_short_sentence(x) for x in ("哇！", "老師", "是的")), "1~4 字")
check("`那個，其實`(5) 与 `好的，沒關係。`(7) **不是**短句",
      not sr.is_short_sentence("那個，其實") and not sr.is_short_sentence("好的，沒關係。"))
check("空片段不算短句（否则空行会把门槛抬起来）",
      sr.is_short_sentence("") is False and sr.is_short_sentence("   ") is False)

# ---- 11.4 触发门槛（≥2 句；含短句 ⇒ ≥3 句）----
check("★含短句 ⇒ 门槛抬到 3 句（2 句**不**触发）",
      sr.should_split("哇！老師知道和貓友好相處的方法嗎？") is False)
check("★不含短句 ⇒ 2 句就触发",
      sr.should_split("愛麗絲要出發了。請祝愛麗絲好運") is True)
check("两句里有一句是短句 ⇒ 仍不触发（`老師` 是短句）",
      sr.should_split("老師\n哇！") is False)
check("三句且含短句 ⇒ 触发（三条短句）",
      sr.should_split("哇！\n老師\n是的") is True)
check("单句（无论多长）都不触发", sr.should_split(_ELL) is False)

# ---- 11.5 拆显示：唯一真值（开关关 = 整段；开关开 = 按换行 + 口癖切出 + 上限 3）----
check("开关**关**：整条一段（只去段末句号），换行也不拆",
      sr.display_segments("邦邦卡邦——！\n升級了。", split_on=False) == ["邦邦卡邦——！\n升級了"])
check("开关关：**不**切口癖（用户 2026-10-08 拍板：口癖的单独显示受本开关控制）",
      sr.display_segments("邦邦卡邦——！升級了！", split_on=False) == ["邦邦卡邦——！升級了！"])
check("开关开 + 未达阈值：归档为**一整段**（天然兼容旧行为）",
      sr.display_segments("好的，沒關係。謝謝老師", split_on=True) == ["好的，沒關係。謝謝老師"])
check("★开关开 + 达标：**按句子**切成 N 条（`。` 处断；换行只是**又一个**断句点）", sr.display_segments(
    "日語一段。\n愛麗絲要出發了。\n請祝愛麗絲好運", split_on=True)
    == ["日語一段", "愛麗絲要出發了", "請祝愛麗絲好運"])
check("★同一行里的多个句子也各成一条（不再需要模型自己换行）", sr.display_segments(
    "日語一段。愛麗絲要出發了！請祝愛麗絲好運？", split_on=True)
    == ["日語一段", "愛麗絲要出發了！", "請祝愛麗絲好運？"])
check("★★关联词：用户给的例子**逐字**验（`是……？还是……？` 不许被断开）", sr.display_segments(
    "那个，今天要和老师做什么呢？是新任务吗？还是要一起玩游戏呢？", split_on=True)
    == ["那个，今天要和老师做什么呢？", "是新任务吗？还是要一起玩游戏呢？"])
check("关联词并起来时，上一句句末的标点**原样留着**（只在段末才去「。」）", sr.display_segments(
    "今天去散步吧。或者在家玩遊戲？", split_on=True) == ["今天去散步吧。或者在家玩遊戲？"])
check("关联词只认**句首**（句中的「还是」不算，照常各成一条）", sr.display_segments(
    "好啊，愛麗絲知道了。愛麗絲還是想自己去。", split_on=True)
    == ["好啊，愛麗絲知道了", "愛麗絲還是想自己去"])
check("关联词表里的其它词同样并（`不然` / `但是`），表外的**不**并（普通句首）", sr.display_segments(
    "先去散步吧。不然要遲到了。", split_on=True) == ["先去散步吧。不然要遲到了"]
    and sr.display_segments("先去散步吧。但是要遲到了。", split_on=True)
    == ["先去散步吧。但是要遲到了"]
    and sr.display_segments("先去散步吧。要遲到了。", split_on=True)
    == ["先去散步吧", "要遲到了"])
check("★段末去句号：只吃「。」（「！」「？」「……」保留；4 句超上限 ⇒ 后两句并成最后一条）",
      sr.display_segments("愛麗絲知道了。\n出發了！真的嗎……\n為什麼？", split_on=True)
      == ["愛麗絲知道了", "出發了！", "真的嗎……為什麼？"])
# ★★2026-10-08 第二十批 `rev64`（真机问题②：第三段里明显有两句、中间却连标点都没有）：
# **cap 必须提到「去段末句号」之前** —— 以前先逐段去句号、再把溢出段拼进最后一段，被并进来的
# 每一段在拼接前就已经没有「。」了（`那里有宝箱。爱丽丝很期待` ⇒ `那里有宝箱爱丽丝很期待`）。
check("★★rev64：被并进最后一段的句子之间**标点不丢**（先 cap 再去段末句号）",
      sr.display_segments(
          "老师，爱丽丝想和你一起去冒险。今天天气很好呢。要不要去地下城？那里有宝箱。爱丽丝很期待。",
          split_on=True)
      == ["老师，爱丽丝想和你一起去冒险", "今天天气很好呢。要不要去地下城？",
          "那里有宝箱。爱丽丝很期待"])
check("★★rev64：段**中** / 段**间**的「。」保留、只有**段末**那个被去掉（同一份输入，5 句 ⇒ 3 段）",
      sr.display_segments("一。\n二。\n三。\n四。\n五。", split_on=True) == ["一", "二", "三。四。五"])
check("段**中**的句号保留（`好的，沒關係。謝謝老師`）",
      sr.strip_end_period("好的，沒關係。謝謝老師") == "好的，沒關係。謝謝老師")
check("★口癖切出独立一条 + 规范写法（`邦邦卡邦——！`）",
      sr.display_segments("邦邦卡邦——！升級了！", split_on=True)
      == ["邦邦卡邦——！", "升級了！"])
check("★口癖**不受句数阈值约束**（2 句 + 含短句本该不拆，口癖照样独立）",
      sr.should_split("邦邦卡邦——！升級了！") is False
      and len(sr.display_segments("邦邦卡邦——！升級了！", split_on=True)) == 2)
check("口癖只认**首段句首**那一次（句中 / 第二段里的不算 ⇒ 按句子分段后仍是 3 条，口癖留在原地）",
      sr.display_segments("愛麗絲說邦邦卡邦——！老師知道了。\n愛麗絲出發了。", split_on=True)
      == ["愛麗絲說邦邦卡邦——！", "老師知道了", "愛麗絲出發了"]
      and sr.display_segments("老師知道了。\n邦邦卡邦——！升級了！", split_on=True)
      == ["老師知道了", "邦邦卡邦——！", "升級了！"])
check("★段数上限 3（多出来的并进最后一段，一字不丢）",
      sr.cap_segments(["a", "b", "c", "d", "e"]) == ["a", "b", "cde"])
check("上限在 `display_segments` 里真的生效（5 行 ⇒ 3 段）",
      len(sr.display_segments("一。\n二。\n三。\n四。\n五。", split_on=True)) == 3)
check("空白 / 空文本 ⇒ 空列表（调用方不必再造一个空气泡）",
      sr.display_segments("", split_on=True) == []
      and sr.display_segments("  \n ", split_on=True) == [])

# ---- 11.6 间隔：字数插值 + 抖动，且**必在 [0.30, 0.70]** ----
class _ConstRng:
    """伪随机源：`uniform(a, b)` 恒返回给定值 —— 用它把**上下限钳位**单独测出来。"""

    def __init__(self, v):
        self.v = v

    def uniform(self, a, b):
        return self.v


check("★1 字档 → 无抖动时贴插值线，抖到负数也压不过下限 0.30",
      abs(sr.split_pause_seconds("嗯", rng=_ConstRng(0.0)) - (0.30 + 0.40 / 30)) < 1e-9
      and sr.split_pause_seconds("嗯", rng=_ConstRng(-9.0)) == sr.PAUSE_MIN)
check("★30 字及以上 → 贴着上限 0.70（抖到正数也顶不上去）",
      sr.split_pause_seconds("あ" * 40, rng=_ConstRng(0.0)) == sr.PAUSE_MAX
      and sr.split_pause_seconds("あ" * 40, rng=_ConstRng(9.0)) == sr.PAUSE_MAX)
check("★间隔**随下一段字数单调不减**（同一次抖动对比：短段 < 长段）",
      sr.split_pause_seconds("短句", rng=_random.Random(7))
      < sr.split_pause_seconds("這是一句比較長的話，大概二十來個字左右吧。", rng=_random.Random(7)))
check("「？」句尾多 0.08、「！」多 0.04（同长度、同抖动下比句号长）",
      sr.split_pause_seconds("愛麗絲知道了？", rng=_random.Random(1))
      > sr.split_pause_seconds("愛麗絲知道了。", rng=_random.Random(1))
      and sr.split_pause_seconds("愛麗絲知道了！", rng=_random.Random(1))
      > sr.split_pause_seconds("愛麗絲知道了。", rng=_random.Random(1)))
_many = [sr.split_pause_seconds("あ" * n, rng=_random.Random(n)) for n in range(0, 41)]
check("★随机取 41 个样本，全部落在 [0.30, 0.70]（含抖动后不许越界）",
      all(sr.PAUSE_MIN <= v <= sr.PAUSE_MAX for v in _many),
      str((min(_many), max(_many))))
check("★**最后一段之后没有间隔**（N 段 ⇒ N-1 个间隔）",
      len(sr.split_schedule(["一", "二", "三"], rng=_random.Random(0))) == 2
      and sr.split_schedule(["只有一段"], rng=_random.Random(0)) == ()
      and sr.split_schedule([], rng=_random.Random(0)) == ())
check("★段数 ≥ 3 时间隔取**低端**（乘 0.85，抵掉总时长增长）",
      abs(sr.split_schedule(["一", "二", "三"], rng=_random.Random(0))[0]
          - round(sr.split_pause_seconds("二", rng=_random.Random(0)) * 0.85, 4)) < 1e-9)

# ---- 11.7 音频切点占比：累计字数占比，N 段 ⇒ N-1 个值 ----
check("★2 段各半 ⇒ 一个 0.5 的切点",
      sr.segment_ratios(["aaaa", "bbbb"]) == (0.5,), str(sr.segment_ratios(["aaaa", "bbbb"])))
check("口癖（7 字）+ 内容（4 字）⇒ 切点在 7/11",
      abs(sr.segment_ratios(["邦邦卡邦——！", "升級了！"])[0] - 7 / 11) < 1e-9,
      str(sr.segment_ratios(["邦邦卡邦——！", "升級了！"])))
check("单段 / 空 ⇒ 没有切点（调用方据此不插静音）",
      sr.segment_ratios(["一整段"]) == () and sr.segment_ratios([]) == ())
check("空段按 1 字兜底（占比不许出现 0 长度段）",
      sr.segment_ratios(["", "ab"]) == (1 / 3,), str(sr.segment_ratios(["", "ab"])))

# ---- 11.8 分段回复固定开启：配置里的值不再影响输出 ----
check("`enabled()` 恒为 True（分段回复开关已删除）",
      sr.enabled({"general": {"split_reply": True}}) is True
      and sr.enabled({"general": {"split_reply": False}}) is True
      and sr.enabled({"general": {"split_reply": "yes"}}) is True
      and sr.enabled({}) is True and sr.enabled(None) is True)

# ========== 12. 分次输出：第十八批 `rev62` 四条修订（静音间隔 / 唤醒分次 / 组布局）==========
# 用户 2026-10-08 四条口径：①唤醒招呼也要分次；②静音模式间隔**全部 1.0s**；
# ③**按句子**分段 + 关联词并回同一条（第 11 节）；④界面：只有第 1 段（与中间短句）带头像、
# 其余段**只气泡且左边缘对齐**、组内竖直间距 **6px**、带头像那行**保持现有间距**。
print()
print("== 12. 分次输出：rev62 四条修订（静音 1.0s / 唤醒也分次 / 组布局）==")

# ---- 12.1 静音模式：间隔**全部** 1.0s（不插值、不抖动）----
_mute2 = sr.split_schedule(["一", "二"], rng=_random.Random(5), mute=True)
_mute3 = sr.split_schedule(["一", "二", "三"], rng=_random.Random(5), mute=True)
_nomute3 = sr.split_schedule(["一", "二", "三"], rng=_random.Random(5))
check("★静音模式：N 段 ⇒ N−1 个间隔，且**每个**都恰好 1.0s（不插值、不加抖动）",
      _mute2 == (1.0,) and _mute3 == (1.0, 1.0)
      and sr.split_schedule(["只有一段"], mute=True) == ()
      and sr.split_schedule([], mute=True) == (),
      f"{_mute2} / {_mute3}")
check("★静音模式的固定间隔**比非静音的上限还长**（用户报：「分次输出的间隔有点太短了」）",
      sr.MUTE_PAUSE_SECONDS > sr.PAUSE_MAX, f"{sr.MUTE_PAUSE_SECONDS} vs {sr.PAUSE_MAX}")
check("静音模式走的是**同一个**常量 `MUTE_PAUSE_SECONDS`（调用方不许再写死一个数）",
      _mute3[0] == sr.MUTE_PAUSE_SECONDS == 1.0, str(_mute3))
check("非静音（正对照）：同一段结果与静音**不同**，且仍落在 [0.30, 0.70]",
      _nomute3 != _mute3 and all(sr.PAUSE_MIN <= v <= sr.PAUSE_MAX for v in _nomute3),
      f"{_nomute3} vs {_mute3}")

# ---- 12.2 唤醒招呼也参与分次 + 两处间隔都按静音取（源码级守卫）----
_main_src = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(
    encoding="utf-8")
_split_on_vals = [ast.unparse(n.value) for n in ast.walk(ast.parse(_main_src))
                  if isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == "split_on" for t in n.targets)]
check("★唤醒招呼也参与分次：`split_on` 固定为「非兜底」",
      _split_on_vals == ["canned is None"],
      str(_split_on_vals))
_pause_calls = [ln.strip() for ln in _main_src.splitlines() if "split_pause_schedule(" in ln]
# 界面计时器链那两处（`split_ui` / `_schedule_next_segment`）⇒ 必须带 `mute=`；
# 音频那条路（`pauses=` 传给 `play_wav`）⇒ **不带**：它插进的是**真实语音**里的停顿（仍按
# 字数插值），而静音模式 `synth()` 返回 None ⇒ 没有 wav ⇒ 那个分支根本不会执行。
_display_pause_calls = [c for c in _pause_calls if not c.startswith("pauses=")]
_audio_pause_calls = [c for c in _pause_calls if c.startswith("pauses=")]
check("★界面计时器链的**每处**间隔都按静音模式取（`mute=mute_mode_on()`）—— 漏一处静音还是短的",
      len(_display_pause_calls) >= 2
      and all("mute=mute_mode_on()" in c for c in _display_pause_calls),
      str(_pause_calls))
check("★音频那条路（`play_wav(pauses=…)`）**不**带 mute：静音模式不合成、走不到；"
      "真实语音里的停顿仍按字数插值",
      len(_audio_pause_calls) == 1 and "mute=" not in _audio_pause_calls[0],
      str(_audio_pause_calls))

# ---- 12.3 组布局：头像规则 / 左对齐 / 组内 6px（真控件实测）----
_SEG1 = "那個，其實愛麗絲有點想問老師一件事。"
_SEG2 = "老師今天下午有空陪愛麗絲画画吗？"
_SEG3 = "欸嘿！"
_FULL2 = _SEG1 + _SEG2 + _SEG3
_segs = sr.display_segments(_FULL2, split_on=True)
check("★这一轮真的会分次：整段被切成 3 条（前两条不是短句、末条是 4 字短句）",
      _segs == ["那個，其實愛麗絲有點想問老師一件事", _SEG2, _SEG3], str(_segs))


def _settle(seconds=0.45):
    """等「新行进入」动画（200ms）跑完 —— 间距要按**最终**位置量。"""
    _t0 = time.time()
    while time.time() - _t0 < seconds:
        qapp.processEvents()
        time.sleep(0.02)


def _gx(b):
    return b.mapTo(cv._container, QPoint(0, 0)).x()


def _gap(upper, lower):
    """`lower` 顶边与 `upper` 底边之间的竖直距离（像素实测，避开动画期）。"""
    return (lower.mapTo(cv._container, QPoint(0, 0)).y()
            - (upper.mapTo(cv._container, QPoint(0, 0)).y() + upper.height()))


def _row_avatars(col):
    """组内每一**行**的头像个数（`addSpacing` 的占位不是 widget —— 直接跳过）。"""
    rows = []
    for i in range(col.count()):
        holder = col.itemAt(i).widget()
        if holder is None:
            continue
        rows.append(len([w for w in holder.findChildren(gui.QLabel)
                         if w.pixmap() is not None and not w.pixmap().isNull()]))
    return rows


check("★组内间距的绝对值：`GROUP_GAP == 6`（用户口径）；组间仍是 `ROW_GAP == 14`",
      (cv.GROUP_GAP, cv.ROW_GAP) == (6, 14), f"{cv.GROUP_GAP} / {cv.ROW_GAP}")
check("★「保持现有间隔」的实现 = `ROW_GAP` + 行外边距**上下两个**（钉住公式）",
      cv._avatar_row_gap() == cv.ROW_GAP + 2 * cv._line_pad()[1]
      and cv._avatar_row_gap() > cv.GROUP_GAP, str(cv._avatar_row_gap()))

_ref1 = cv.add_bubble("assistant", "爱丽丝", "参考一：单条角色气泡。", role_key=role)
_ref2 = cv.add_bubble("assistant", "爱丽丝", "参考二：单条角色气泡。", role_key=role)
_b1 = cv.begin_reply_group(role, "爱丽丝", _segs[0])
_col = cv._reply_group["col"]
_b2 = cv.add_segment(role, "爱丽丝", _segs[1])
_b3 = cv.add_segment(role, "爱丽丝", _segs[2])
_settle()

check("★组内第 1 段的气泡 x 与**单条**角色气泡完全相同（组没有把它整体右移）",
      _gx(_b1) == _gx(_ref1), f"{_gx(_b1)} vs {_gx(_ref1)}")
check("★不带头像的段，气泡左边缘仍与带头像那行**严丝合缝对齐**"
      "（等宽占位；用户口径「气泡左侧要对齐」）",
      _gx(_b1) == _gx(_b2) == _gx(_b3), f"{_gx(_b1)} / {_gx(_b2)} / {_gx(_b3)}")
check("★组内**后续**气泡之间的竖直间距 = 6px（用户口径「竖直方向上的间隔缩短为 6px」）",
      _gap(_b1, _b2) == cv.GROUP_GAP, f"{_gap(_b1, _b2)} vs {cv.GROUP_GAP}")
check("★带头像的那一行保持**现有的**与上一行的间隔（= 两条单条消息之间的距离）",
      abs(_gap(_b2, _b3) - _gap(_ref1, _ref2)) <= 1,
      f"{_gap(_b2, _b3)} vs 单条 {_gap(_ref1, _ref2)}")
check("★组与上一条消息的间距也是**现有的**行间距（组首尾各补一个默认外边距）",
      abs(_gap(_ref2, _b1) - _gap(_ref1, _ref2)) <= 1,
      f"{_gap(_ref2, _b1)} vs {_gap(_ref1, _ref2)}")
check("★组内的行**竖向外边距已清零**（否则「6px」实测会被顶成 25px）、组内 spacing 0",
      _col.contentsMargins().top() == cv._line_pad()[1]
      and _col.contentsMargins().bottom() == cv._line_pad()[1]
      and _col.spacing() == 0,
      f"{_col.contentsMargins().top()} / {_col.spacing()}")
check("★头像：第 1 段 + 中间那条**短句**带、其余段不带（`segment_avatar` 是唯一真值）",
      _row_avatars(_col) == [1, 0, 1]
      and sr.segment_avatar(_segs[0], first=True) is True
      and sr.segment_avatar(_segs[1]) is False
      and sr.segment_avatar(_segs[2]) is True
      and sr.segment_avatar("   ", first=True) is False,
      str(_row_avatars(_col)))

_after = cv.add_bubble("assistant", "爱丽丝", "参考三：单条角色气泡。", role_key=role)
check("★`add_bubble`（用户 / 系统 / 单条角色消息）会**关掉当前组**："
      "迟到的 `add_segment` 不会挂到上一条回复的组里",
      _after is not None and cv._reply_group is None)
cv.add_segment(role, "爱丽丝", "隔壁组的第 1 段。")
check("组不在时 `add_segment` **退化**成另起一组（新组的第 1 段恒带头像）",
      cv._reply_group is not None and cv._reply_group["col"] is not _col
      and _row_avatars(cv._reply_group["col"]) == [1])

# ---- 12.4 历史重建：切页 / 换角色后长得**一模一样**（同一个纯函数 + 同一个头像判据）----
win.cfg.setdefault("general", {})["split_reply"] = False
check("★即使配置里残留 False，`win.display_segments` 仍按 3 条拆（固定分段）",
      win.display_segments(_FULL2) == _segs, str(win.display_segments(_FULL2)))
win._save_chat_message(role, "assistant", _FULL2)
win._load_chat_history()
_settle()
_rebuilt = cv._container.findChildren(gui._Bubble)
_tail3 = [b._lbl.text() for b in _rebuilt][-3:]
check("★切页 / 换角色后重建：同一条回复被拆回**同样的 3 条**（`display_segments` 共用）",
      _tail3 == _segs, str(_tail3))
check("★重建出来的组：x 全部对齐、头像仍是 1 / 0 / 1、组内 6px 与带头像行的间隔都照旧",
      len({_gx(b) for b in _rebuilt[-3:]}) == 1
      and _row_avatars(cv._reply_group["col"]) == [1, 0, 1]
      and _gap(_rebuilt[-3], _rebuilt[-2]) == cv.GROUP_GAP
      and abs(_gap(_rebuilt[-2], _rebuilt[-1]) - cv._avatar_row_gap()) <= 1,
      f"{[_gx(b) for b in _rebuilt[-3:]]} / {_row_avatars(cv._reply_group['col'])}"
      f" / {_gap(_rebuilt[-3], _rebuilt[-2])} / {_gap(_rebuilt[-2], _rebuilt[-1])}")

# ---- 12.5 聊天区灰字：只保留两条启动状态，其余系统消息一律不显示 / 不入历史 ----
_hist_before = list(win._chat_history.get(role, []))
cv.clear()
win.add_system_message("这条普通系统灰字不应出现")
check("★普通 add_system_message 不再显示、也不写历史",
      not any(lb.text() == "这条普通系统灰字不应出现"
              for lb in cv._container.findChildren(gui.QLabel))
      and win._chat_history.get(role, []) == _hist_before)
win.add_startup_status("语音识别已就绪")
check("★启动状态「语音识别已就绪」显示并写入历史",
      any(lb.text() == "语音识别已就绪"
          for lb in cv._container.findChildren(gui.QLabel))
      and win._chat_history[role][-1] == {"role": "system", "text": "语音识别已就绪"})
_startup_n = len(win._chat_history[role])
win.add_startup_status("语音识别已就绪")
check("★同一条启动状态不重复追加", len(win._chat_history[role]) == _startup_n)
win.add_startup_status("随便一条其他提示")
check("★add_startup_status 只接受两条白名单文案",
      len(win._chat_history[role]) == _startup_n)
win.add_startup_status("语音模型已就绪")
win._save_chat_message(role, "system", "旧版遗留灰字")
win._load_chat_history()
_sys_texts = [lb.text() for lb in cv._container.findChildren(gui.QLabel)
              if lb.text() in ("语音识别已就绪", "语音模型已就绪", "旧版遗留灰字")]
check("★历史重建只恢复两条启动状态，旧系统灰字被跳过",
      _sys_texts.count("语音识别已就绪") == 1
      and _sys_texts.count("语音模型已就绪") == 1
      and "旧版遗留灰字" not in _sys_texts,
      str(_sys_texts))
win._chat_history[role] = _hist_before
win._load_chat_history()

# ========== 13. 聊天输入区：语音 / 打字切换（2026-12-28，v0.13.0，docs/02 §75 / design §4.26）==========
print()
print("== 13. 聊天输入区：语音 / 打字切换 ==")
from PySide6.QtCore import QEvent, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QEnterEvent, QKeyEvent  # noqa: E402

_bar_cls = gui.ChatInputBar
_btn_cls = gui._CircleIconButton
check("★圆形按钮 / 输入条都已从门面导出",
      gui.ChatInputBar is _bar_cls and gui._CircleIconButton is _btn_cls
      and isinstance(win._chat_view.input_bar, _bar_cls)
      and win._chat_input is win._chat_view.input_bar)
check("★输入条常量：右下各 24px / 按钮 48 / 框高 44 / 间距 8 / 最小宽 120（v0.13.1 取消 300px 上限）",
      (_bar_cls.MARGIN_RIGHT, _bar_cls.MARGIN_BOTTOM, _bar_cls.BUTTON_D, _bar_cls.INPUT_H,
       _bar_cls.GAP, _bar_cls.INPUT_MIN_W)
      == (24, 24, 48, 44, 8, 120)
      and not hasattr(_bar_cls, "INPUT_MAX_W"),
      str((_bar_cls.MARGIN_RIGHT, _bar_cls.MARGIN_BOTTOM, _bar_cls.BUTTON_D, _bar_cls.INPUT_H,
           _bar_cls.GAP, _bar_cls.INPUT_MIN_W)))
check("★输入条节奏常量：展开 360ms / 提示 1.6s / 提示高 48px（= 导航栏）/ 文案 / 占位",
      (_bar_cls.EXPAND_MS, _bar_cls.TOAST_MS, _bar_cls.TOAST_H, _bar_cls.TOAST_TEXT,
       _bar_cls.PLACEHOLDER)
      == (360, 1600, 48, "角色回复中，请稍候", "输入消息…")
      and _bar_cls.INPUT_MIN_W > 0,
      str((_bar_cls.EXPAND_MS, _bar_cls.TOAST_MS, _bar_cls.TOAST_H, _bar_cls.TOAST_TEXT,
           _bar_cls.PLACEHOLDER)))
check("★聊天区底部给输入条留白 64px（最后一条消息不被按钮 / 输入框挡住）",
      cv.INPUT_RESERVE_BOTTOM == 64
      and cv._rows_lay.contentsMargins().bottom() == 20 + 64
      and cv._rows_lay.contentsMargins().left() == cv.ROW_MARGIN
      and cv._rows_lay.contentsMargins().right() == cv.ROW_MARGIN
      and cv._rows_lay.contentsMargins().top() == 20,
      str(cv._rows_lay.contentsMargins()))

win._switch_right_panel(win.PAGE_CHAT, animate=False)
qapp.processEvents()
win.activateWindow()
qapp.processEvents()
bar = cv.input_bar
btn = bar.button
_orig_submit = bar.on_submit
_orig_mode_cb = bar.on_mode_change
bar.set_text_mode(False)
bar.finish_animations()
qapp.processEvents()
check("★输入条接线：模式变化 / 提交都转到主窗口（main.py 未注入时提交视为成功）",
      bar.on_mode_change == win._notify_input_mode
      and bar.on_submit == win._submit_text_input
      and win._on_text_submit is None and win._submit_text_input("测试") is True)

check("★默认是语音态：未展开、文本框隐藏、按钮是麦克风",
      bar.text_mode is False and btn.icon_mode is False
      and bar.expand_t == 0.0 and not bar.edit.isVisible()
      and bar.edit.placeholderText() == _bar_cls.PLACEHOLDER
      and bar.edit.objectName() == "chatInput" and bar.edit.RADIUS == 22.0
      and bar.edit.height() == _bar_cls.INPUT_H,
      f"mode={bar.text_mode} icon={btn.icon_mode} vis={bar.edit.isVisible()}")

_btn_abs = (bar.x() + btn.x(), bar.y() + btn.y(), btn.width(), btn.height())
check("★按钮贴在聊天区右下角（右 / 下各留 24px），48×48",
      btn.width() == 48 and btn.height() == 48
      and _btn_abs[0] + _btn_abs[2] == cv.width() - 24
      and _btn_abs[1] + _btn_abs[3] == cv.height() - 24,
      f"abs={_btn_abs} cv=({cv.width()},{cv.height()})")

_img0 = btn.grab().toImage()
check("★圆钮常态主蓝 #378ADD、图标纯白",
      _img0.pixelColor(24, 8).name().upper() == "#378ADD"
      and any(_img0.pixelColor(x, y).red() > 200 and _img0.pixelColor(x, y).green() > 200
              and _img0.pixelColor(x, y).blue() > 200
              for y in range(48) for x in range(48)),
      _img0.pixelColor(24, 8).name())

qapp.sendEvent(btn, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
_ht0 = time.time()
while time.time() - _ht0 < 0.5 and btn.hover_t < 0.99:
    qapp.processEvents()
    time.sleep(0.01)
_hover_img = btn.grab().toImage()
check("★鼠标悬停：底色渐变到深蓝 #2F74BF（图标同时放大）",
      btn.hover_t > 0.99 and _hover_img.pixelColor(24, 8).name().upper() == "#2F74BF",
      f"t={btn.hover_t} px={_hover_img.pixelColor(24, 8).name()}")
qapp.sendEvent(btn, QEvent(QEvent.Leave))
_ht1 = time.time()
while time.time() - _ht1 < 0.5 and btn.hover_t > 0.01:
    qapp.processEvents()
    time.sleep(0.01)
check("★鼠标移开：悬停态回落（回到主蓝）", btn.hover_t < 0.01, str(btn.hover_t))
btn.finish_animations()


def _white_count(img):
    return sum(1 for y in range(img.height()) for x in range(img.width())
               if img.pixelColor(x, y).red() > 200 and img.pixelColor(x, y).green() > 200
               and img.pixelColor(x, y).blue() > 200)


_mic_full = _white_count(_img0)
btn._icon_progress = 0.5
btn.update()
qapp.processEvents()
_mid_cnt = _white_count(btn.grab().toImage())
btn._icon_progress = 0.25
btn.update()
qapp.processEvents()
_mic_half = _white_count(btn.grab().toImage())
btn._icon_progress = 0.75
btn.update()
qapp.processEvents()
_send_half = _white_count(btn.grab().toImage())
btn._icon_progress = 1.0
btn.update()
qapp.processEvents()
_send_img = btn.grab().toImage()
_send_full = _white_count(_send_img)
check("★图标切换：旧图标缩小至消失（p=0.5 无图标）→ 新图标从最小放大",
      _mic_full > 0 and _send_full > 0 and _mid_cnt == 0
      and 0 < _mic_half < _mic_full and 0 < _send_half < _send_full,
      f"mic {_mic_half}/{_mic_full} mid={_mid_cnt} send {_send_half}/{_send_full}")
# v0.13.1：发送图标改为实心向上箭头（尖顶 / 两翼 / 底边内凹），颜色仍是纯白
_send_body = _send_img.pixelColor(26, 24)
_send_notch = _send_img.pixelColor(24, 29)
check("★发送图标为实心向上箭头（中心两侧有白色实心、底边内凹处露出蓝底）",
      _send_body.red() > 200 and _send_body.green() > 200 and _send_body.blue() > 200
      and _send_notch.red() < 130 and _send_notch.blue() > 180,
      f"body+2={_send_body.name()} notch={_send_notch.name()}")
btn._icon_progress = 0.0
btn._icon_mode = False
btn.finish_animations()

# 切回语音（空输入点按钮）
btn.clicked.emit()
qapp.processEvents()
check("★点击麦克风按钮 → 进入打字态：图标切发送、文本框从 0 展开",
      bar.text_mode is True and btn.icon_mode is True
      and bar.expand_t < 0.5 and bar.edit.width() < bar.target_width // 2,
      f"mode={bar.text_mode} icon={btn.icon_mode} t={bar.expand_t} w={bar.edit.width()}")
_it0 = time.time()
while time.time() - _it0 < 1.0 and (bar.expand_t < 0.9999 or btn.icon_progress < 0.9999):
    qapp.processEvents()
    time.sleep(0.01)
_focus_deadline = time.time() + 0.4
while time.time() < _focus_deadline and not bar.edit.hasFocus():
    qapp.processEvents()
    time.sleep(0.01)
check("★展开动画跑完：文本框达到目标宽、动画 360ms、获得焦点",
      bar.expand_t > 0.9999 and btn.icon_progress > 0.9999
      and bar.edit.width() == bar.target_width == max(120, cv.width() - 2 * 24 - 48 - 8)
      and bar._expand_anim.duration() == 360
      and bar.edit.hasFocus(),
      f"t={bar.expand_t} p={btn.icon_progress} w={bar.edit.width()} target={bar.target_width} "
      f"dur={bar._expand_anim.duration()} focus={bar.edit.hasFocus()}")
check("★文本框以按钮为起点向左延伸：输入框左缘与按钮右缘各留 24px（视觉等距），贴右下",
      bar.x() + btn.x() + btn.width() == cv.width() - 24
      and bar.y() + btn.y() + btn.height() == cv.height() - 24
      and bar.x() + bar.edit.x() == 24
      and cv.width() - (bar.x() + btn.x() + btn.width()) == 24
      and bar.edit.x() + bar.edit.width() + bar.GAP == btn.x()
      and bar.edit.y() == (bar.height() - bar.INPUT_H) // 2,
      f"bar={bar.geometry().getRect()} btn={btn.geometry().getRect()} edit={bar.edit.geometry().getRect()}")

# 再次点击（有文字）= 发送；空输入点按钮 = 切回语音
_sent = []
bar.on_submit = lambda t: (_sent.append(t), True)[1]
bar.edit.setText("  你好  ")
bar.edit.returnPressed.emit()
check("★回车发送：去掉首尾空白交给提交回调，成功后清空并留在打字态",
      _sent == ["你好"] and bar.edit.text() == "" and bar.text_mode is True, str(_sent))
bar.edit.setText("再发一条")
btn.clicked.emit()
check("★有文字时点发送按钮：同样提交并清空",
      _sent == ["你好", "再发一条"] and bar.edit.text() == "" and bar.text_mode is True,
      str(_sent))
bar.edit.setText("")
btn.clicked.emit()
qapp.processEvents()
check("★空输入时点发送按钮：切回语音（图标变回麦克风）",
      bar.text_mode is False and btn.icon_mode is False, f"mode={bar.text_mode} icon={btn.icon_mode}")
_it1 = time.time()
while time.time() - _it1 < 1.0 and (bar.expand_t > 0.0001 or bar.edit.isVisible()):
    qapp.processEvents()
    time.sleep(0.01)
qapp.processEvents()
check("★收起动画跑完：文本框宽度归 0 并隐藏（回到只有圆钮）",
      bar.expand_t < 0.01 and not bar.edit.isVisible()
      and bar.width() == 48 and bar.x() == cv.width() - 24 - 48,
      f"t={bar.expand_t} vis={bar.edit.isVisible()} bar={bar.geometry().getRect()}")

# 回复中：可以打字但不可发送，弹「角色回复中，请稍候」
bar.set_text_mode(True)
bar.finish_animations()
bar.on_submit = lambda t: False
bar.edit.setText("在吗")
bar.edit.returnPressed.emit()
check("★回复中按回车：不可发送（文字保留、仍在打字态），顶部弹出提示",
      bar.edit.text() == "在吗" and bar.text_mode is True
      and bar.toast.isVisible() and bar.toast.text() == "角色回复中，请稍候"
      and bar._toast_timer.isActive() and bar._toast_timer.interval() == 1600,
      f"text={bar.edit.text()} toast={bar.toast.isVisible()} {bar.toast.text()}")
check("★提示位于聊天区上方居中（y=16）、高 48px（= 顶部导航栏）",
      bar.toast.y() == 16 and bar.toast.height() == 48 == _bar_cls.TOAST_H
      and abs((bar.toast.x() + bar.toast.width() // 2) - cv.width() // 2) <= 1,
      f"toast={bar.toast.geometry().getRect()} cv_w={cv.width()}")
# v0.13.2：提示从「胶囊」（QSS border-radius:24px）改为**长方形 + 连续曲率圆角**
#   （SquircleLabel 自绘底：半径 12、高 48 ⇒ 不是胶囊；颜色仍是浅蓝底 + 深蓝字）
_toast_img = bar.toast.grab().toImage()


def _is_toast_fill(c):
    return c.alpha() > 200 and c.red() > 215 and c.green() > 225 and c.blue() > 240


check("★提示改为连续曲率长方形圆角（SquircleLabel 自绘，半径 12 ≠ 胶囊 24；文字色不变）",
      isinstance(bar.toast, gui.SquircleLabel)
      and bar.toast._surface_radius == _bar_cls.TOAST_RADIUS == 12
      and _bar_cls.TOAST_RADIUS * 2 < _bar_cls.TOAST_H
      and bar.toast._surface_fill.name().upper() == "#E6F1FB"
      and bar.toast._surface_border is None
      and "border-radius" not in bar.toast.styleSheet()
      and "transparent" in bar.toast.styleSheet()
      and "#0C447C" in bar.toast.styleSheet().upper(),
      f"r={bar.toast._surface_radius} fill={bar.toast._surface_fill.name()} "
      f"qss={bar.toast.styleSheet()!r}")
check("★像素判据：连续曲率圆角在 (4,4) 已落底色、最角点 (1,1) 仍未落色、顶边中点落色",
      _is_toast_fill(_toast_img.pixelColor(4, 4))
      and not _is_toast_fill(_toast_img.pixelColor(1, 1))
      and _is_toast_fill(_toast_img.pixelColor(bar.toast.width() // 2, 1)),
      f"(4,4)={_toast_img.pixelColor(4, 4).getRgb()} "
      f"(1,1)={_toast_img.pixelColor(1, 1).getRgb()} "
      f"top={_toast_img.pixelColor(bar.toast.width() // 2, 1).getRgb()}")
bar.toast.hide()
bar._toast_timer.stop()
bar.edit.setText("点按钮也不行")
btn.clicked.emit()
check("★回复中点发送按钮：同样不可发送并弹提示",
      bar.edit.text() == "点按钮也不行" and bar.text_mode is True and bar.toast.isVisible())
bar.toast.hide()
bar._toast_timer.stop()
bar.on_submit = lambda t: True
bar.edit.setText("离开打字态")
qapp.sendEvent(bar.edit, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
qapp.processEvents()
check("★按 Esc：切回语音输入（清空草稿）",
      bar.text_mode is False and bar.edit.text() == "" and btn.icon_mode is False,
      f"mode={bar.text_mode} text={bar.edit.text()!r} icon={btn.icon_mode}")
bar.finish_animations()
check("★Esc 收起后文本框隐藏（只留圆钮）", not bar.edit.isVisible())

# v0.13.2：输入模式只通过指令 / 按钮 / Esc 切换 —— 切页 / 切角色 / 隐藏 / 最小化都**保持**
bar.set_text_mode(True)
bar.finish_animations()
bar.edit.setText("还没发出去的草稿")
win._switch_right_panel(win.PAGE_API, animate=False)
qapp.processEvents()
check("★切到其他页面（设置 / 管理）：保持打字态并保留草稿（不再自动收回）",
      bar.text_mode is True and bar.edit.text() == "还没发出去的草稿"
      and btn.icon_mode is True,
      f"mode={bar.text_mode} text={bar.edit.text()!r}")
win._switch_right_panel(win.PAGE_CHAT, animate=False)
qapp.processEvents()
check("★切回聊天页：仍是打字态（输入框保持展开）",
      bar.text_mode is True and btn.icon_mode is True, f"mode={bar.text_mode}")
win.hide()
qapp.processEvents()
check("★窗口隐藏（关闭到托盘）：保持打字输入", bar.text_mode is True, str(bar.text_mode))
win.show()
win.activateWindow()
qapp.processEvents()
win.showMinimized()
qapp.processEvents()
time.sleep(0.05)
qapp.processEvents()
check("★最小化到任务栏：保持打字输入",
      win.isMinimized() and bar.text_mode is True,
      f"min={win.isMinimized()} mode={bar.text_mode}")
win.showNormal()
qapp.processEvents()
check("还原窗口后仍保持打字输入", bar.text_mode is True, str(bar.text_mode))
win.hide()
qapp.processEvents()
win.show()
win.activateWindow()
qapp.processEvents()

# 主窗口对外接口：set_chat_input_mode（启动初始化 / 设置页 / 指令切输入模式用）
_mode_calls = []
bar.on_mode_change = lambda v: _mode_calls.append(bool(v))
bar.set_text_mode(False, notify=False)
bar.finish_animations()
win.set_chat_input_mode(True, notify=False)
check("★win.set_chat_input_mode(True, notify=False)：切到打字态但不回调（由调用方自己同步主流程）",
      bar.text_mode is True and btn.icon_mode is True and _mode_calls == [],
      f"mode={bar.text_mode} calls={_mode_calls}")
win.set_chat_input_mode(False, notify=True)
check("★win.set_chat_input_mode(False, notify=True)：切回语音并回调一次 on_mode_change",
      bar.text_mode is False and btn.icon_mode is False and _mode_calls == [False],
      f"mode={bar.text_mode} calls={_mode_calls}")
bar.finish_animations()
bar.on_mode_change = _orig_mode_cb

# 窗口宽度变化：输入条跟着重算位置与目标宽
_old_size = (win.width(), win.height())
win.resize(1040, 620)
qapp.processEvents()
qapp.processEvents()
bar.set_text_mode(True)
bar.finish_animations()
qapp.processEvents()
check("★窗口变宽：输入条仍贴右下、目标宽按新聊天区宽度重算（左右仍各留 24px）",
      bar.x() + btn.x() + btn.width() == cv.width() - 24
      and bar.y() + btn.y() + btn.height() == cv.height() - 24
      and bar.target_width == max(120, cv.width() - 2 * 24 - 48 - 8)
      and bar.edit.width() == bar.target_width
      and bar.x() + bar.edit.x() == 24,
      f"cv={cv.width()} target={bar.target_width} edit_w={bar.edit.width()} bar_x={bar.x()}")
bar.set_text_mode(False)
bar.finish_animations()
win.resize(*_old_size)
qapp.processEvents()
bar.on_submit = _orig_submit
bar.on_mode_change = _orig_mode_cb
bar.finish_animations()

print()
print(f"共 {total[0]} 项断言，失败 {len(fails)} 项")
print("FAILED: " + ", ".join(fails) if fails else "ALL_OK")
sys.exit(1 if fails else 0)
