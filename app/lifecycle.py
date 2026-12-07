"""进程收尾的小工具：停止可能阻塞的硬件 / 音频后端时不卡住 GUI 线程。

PortAudio 的 `stop()` / `close()` 没有超时参数，真机上前台退出时可能卡住数秒。
Qt 的窗口可以立即隐藏、配置可以立即保存，但不应为了等音频线程而让界面看起来
「关不掉」。这里的停止动作放到 daemon 线程，主线程只做短等待。
"""
from __future__ import annotations

import threading
from collections.abc import Callable

from .logging_setup import get_logger

LOG = get_logger("lifecycle")


def stop_in_background(obj, *, name: str = "service", wait: float = 0.0) -> threading.Thread | None:
    """在后台调用 `obj.stop()`；返回线程（没有可停止对象时返回 `None`）。

    `wait` 是主线程愿意等待的上限，不是停止动作的超时。线程是 daemon，
    即便后端永远不返回，也不会阻止解释器退出。
    """
    stop: Callable[[], object] | None = getattr(obj, "stop", None)
    if obj is None or not callable(stop):
        return None

    def _run() -> None:
        try:
            stop()
        except Exception:  # noqa: BLE001
            LOG.exception("%s 停止时出错（继续退出）", name)

    thread = threading.Thread(target=_run, name=f"stop-{name}", daemon=True)
    thread.start()
    if wait > 0:
        thread.join(float(wait))
    return thread


def stop_and_join(obj, *, name: str = "service", timeout: float = 1.0) -> bool:
    """同步停止，但只在明确需要「确认已停止」的测试 / 后台路径里使用。"""
    stop = getattr(obj, "stop", None)
    if obj is None or not callable(stop):
        return True
    done = threading.Event()

    def _run() -> None:
        try:
            stop()
        except Exception:  # noqa: BLE001
            LOG.exception("%s 停止时出错", name)
        finally:
            done.set()

    threading.Thread(target=_run, name=f"stop-{name}", daemon=True).start()
    return done.wait(max(0.0, float(timeout)))


__all__ = ["stop_and_join", "stop_in_background"]
