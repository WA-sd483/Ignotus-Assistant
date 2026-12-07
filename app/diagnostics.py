"""导出可直接发给维护者的诊断文本（不含明文 API Key / 人设全文）。"""
from __future__ import annotations

import datetime
import platform
import sys
from pathlib import Path

from .config import BASE_DIR
from .config_io import atomic_write_text
from .privacy import redact, redact_config


def _check_lines(checks) -> list[str]:
    lines = []
    for check in checks or ():
        level = str(getattr(check, "level", "?"))
        title = str(getattr(check, "title", "?"))
        detail = redact(getattr(check, "detail", ""))
        fix = redact(getattr(check, "fix", ""))
        line = f"- [{level}] {title}: {detail}"
        if fix:
            line += f"（建议：{fix}）"
        lines.append(line)
    return lines


def build_report(cfg: dict, *, checks=None, version: str = "", asr_ok=None,
                 tts_installed=None, log_path=None, extra=None) -> str:
    """生成诊断报告；纯组装，不写盘、不联网。"""
    safe_cfg = redact_config(cfg or {})
    apis = safe_cfg.get("apis") if isinstance(safe_cfg.get("apis"), dict) else {}
    api_lines = []
    for role, entries in sorted(apis.items()):
        names = []
        for entry in entries if isinstance(entries, list) else []:
            if not isinstance(entry, dict):
                continue
            names.append(f"{entry.get('name', '?')} / {entry.get('model', '?')} @ "
                         f"{entry.get('base_url', '?')}")
        api_lines.append(f"- {role}: " + ("、".join(names) if names else "（无）"))

    general = safe_cfg.get("general") if isinstance(safe_cfg.get("general"), dict) else {}
    perms = safe_cfg.get("permissions") if isinstance(safe_cfg.get("permissions"), dict) else {}
    lines = [
        "Ignotus Assistant 诊断报告",
        "=" * 36,
        f"版本：{version or '?'}",
        f"时间：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"系统：{platform.platform()}",
        f"Python：{sys.version.split()[0]}",
        f"项目目录：{BASE_DIR}",
        f"日志：{log_path or '（未知）'}",
        "",
        "外部状态",
        f"- ASR：{asr_ok!r}",
        f"- TTS：{tts_installed!r}",
        "",
        "自检",
    ]
    lines.extend(_check_lines(checks) or ["- （未运行）"])
    lines.extend(["", "API"])
    lines.extend(api_lines or ["- （未配置）"])
    lines.extend([
        "",
        "通用设置",
        f"- 当前角色：{safe_cfg.get('current_role', '?')}",
        f"- 静音模式：{bool(general.get('mute_mode', False))}",
        f"- 分段回复：{bool(general.get('split_reply', True))}",
        f"- 桌宠固定：{bool(general.get('lock_pet', True))}",
        f"- 桌宠默认位置：{general.get('pet_default_side', 'right')}",
        "",
        "权限",
        f"- 可操作目录：{len(perms.get('allowed_dirs') or [])} 个",
        f"- 可启动软件：{len(perms.get('allowed_apps') or [])} 个",
        f"- 允许操作类型：{', '.join(perms.get('allowed_actions') or []) or '（无）'}",
        f"- 危险操作延迟：{perms.get('danger_delay', '?')} 秒",
    ])
    if extra:
        lines.extend(["", "附加信息"])
        for key, value in extra.items():
            lines.append(f"- {key}：{redact(value)}")
    return "\n".join(lines) + "\n"


def default_report_path(*, directory=None) -> Path:
    base = Path(directory) if directory else Path.home() / "IgnotusAssistant"
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    return base / f"diagnostic-{stamp}.txt"


def write_report(cfg: dict, *, path=None, directory=None, **kwargs) -> Path:
    """生成并原子写入诊断文件；返回实际路径。"""
    target = Path(path) if path else default_report_path(directory=directory)
    text = build_report(cfg, **kwargs)
    atomic_write_text(target, text)
    return target


__all__ = ["build_report", "default_report_path", "write_report"]
