"""基础设施回归：配置原子写 / 脱敏 / URL / 退出 / 诊断 / 权限边界。

这些模块不是界面的一部分，但一旦退化，表现通常是「配置莫名丢失」「日志泄露
API Key」「点退出卡住」这类难复现问题。本套件全部使用临时目录，不联网、不写
真实 config.json，也不启动 Qt。
"""
import logging
import json
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

from app import config as cfgmod  # noqa: E402
from app import config_io as cio  # noqa: E402
from app import diagnostics, health, lifecycle, privacy, tools, web_guard  # noqa: E402

# 本套故意触发 stop()/备份失败，日志里会有预期异常。测试只关心断言结果，
# 不让 traceback 混进控制台（也避免中文 Windows 下 stderr 的编码噪音）。
_test_logger = logging.getLogger("ignotus")
_test_logger.handlers[:] = [logging.NullHandler()]
_test_logger.propagate = False

fails = []
total = [0]


def check(name, cond, extra=""):
    total[0] += 1
    print(("  OK   " if cond else "  FAIL ") + name + (f"  <{extra}>" if extra else ""))
    if not cond:
        fails.append(name)


def _raises(fn):
    try:
        fn()
    except Exception:  # noqa: BLE001
        return True
    return False


with tempfile.TemporaryDirectory() as td:
    root = Path(td)

    print("== 1. config_io：原子写 / 备份 / 损坏恢复 ==")
    data = root / "data.json"
    cio.atomic_write_json(data, {"v": 1})
    check("原子写后能读回", cio.read_json_object(data) == {"v": 1})

    cio.atomic_write_json(data, {"v": 2}, backup=True)
    check("第二次写入生成上一版备份",
          cio.read_json_object(cio.backup_path(data)) == {"v": 1})
    check("主文件是最新一版", cio.read_json_object(data) == {"v": 2})

    old_replace = cio.os.replace

    def _boom_replace(*_a, **_k):
        raise OSError("simulated replace failure")

    cio.os.replace = _boom_replace
    try:
        failed = _raises(lambda: cio.atomic_write_json(data, {"v": 3}))
    finally:
        cio.os.replace = old_replace
    check("写失败会抛异常", failed)
    check("写失败时原文件保持不变", cio.read_json_object(data) == {"v": 2})
    check("写失败会清理临时文件", list(data.parent.glob(".data.json.*.tmp")) == [])

    small = root / "small.json"
    small.write_text('{"x":"' + "a" * 100 + '"}', encoding="utf-8")
    check("超过 max_bytes 被拒绝", _raises(lambda: cio.read_json_object(small, max_bytes=20)))
    not_obj = root / "list.json"
    not_obj.write_text("[1, 2]", encoding="utf-8")
    check("顶层不是对象被拒绝", _raises(lambda: cio.read_json_object(not_obj)))

    recover = root / "recover.json"
    recover.write_text("{bad json", encoding="utf-8")
    cio.backup_path(recover).write_text('{"ok": true}', encoding="utf-8")
    loaded, source, error = cio.load_json_object_with_recovery(recover)
    check("主文件损坏时回退备份", source == "backup" and loaded == {"ok": True}, source)
    check("恢复结果带原始错误说明", bool(error), error)

    kept = cio.quarantine_corrupt(recover)
    check("损坏文件被复制保留", kept is not None and kept.exists())
    check("隔离副本内容与原文一致", kept.read_bytes() == recover.read_bytes())
    kept2 = cio.quarantine_corrupt(recover)
    check("第二次隔离不会覆盖上一份证据", kept2 is not None and kept2 != kept)

    missing = root / "missing.json"
    missing_data, missing_source, _ = cio.load_json_object_with_recovery(missing)
    check("主文件与备份都不存在时返回 missing",
          missing_data is None and missing_source == "missing")

    safe_backup = root / "safe.json.bak"
    safe_backup.write_text('{"keep": true}', encoding="utf-8")
    bad_primary = root / "safe.json"
    bad_primary.write_text("{bad", encoding="utf-8")
    check("主文件损坏时不更新旧备份", cio.promote_to_backup(bad_primary) is False)
    check("旧备份内容保持可救", cio.read_json_object(safe_backup) == {"keep": True})

    print("== 2. privacy：日志与诊断脱敏 ==")
    secret = "sk-abcdefghijklmnopqrstuvwxyz123456"
    bearer = "Bearer abcdefghijklmnop"
    samples = [
        f"Authorization: {bearer}",
        f"api_key={secret}",
        json.dumps({"api_key": secret}),
        f"request failed: {secret}",
    ]
    check("四类密钥片段都不再以明文出现",
          all(secret not in privacy.redact(s) and "abcdefghijklmnop" not in privacy.redact(s)
              for s in samples))
    check("普通中文文本保持不变", privacy.redact("打开记事本") == "打开记事本")
    check("短密钥全遮", privacy.mask_secret("abc") == "***")
    check("长密钥保留首尾", "…" in privacy.mask_secret(secret))

    nested = privacy.redact_mapping({"a": [{"token": secret}], "n": 3})
    check("递归脱敏保留结构", nested["n"] == 3 and secret not in str(nested))
    cfg_for_redaction = {
        "apis": {"alice": [{"name": "DeepSeek", "api_key": secret}]},
        "general": {"note": secret},
    }
    cfg_redacted = privacy.redact_config(cfg_for_redaction)
    check("配置脱敏保留软件名", cfg_redacted["apis"]["alice"][0]["name"] == "DeepSeek")
    check("配置里的 API Key 被遮", secret not in json.dumps(cfg_redacted, ensure_ascii=False))
    check("redact_config 不修改入参",
          cfg_for_redaction["general"]["note"] == secret)

    try:
        raise RuntimeError(f"traceback secret {secret}")
    except RuntimeError:
        record = logging.LogRecord("ignotus.test", logging.ERROR, __file__, 1,
                                   "boom", (), sys.exc_info())
    formatted = privacy.RedactingFormatter("%(message)s").format(record)
    check("日志 formatter 连 traceback 一起脱敏", secret not in formatted, formatted[-80:])
    check("非 UTF-8 字节原样返回",
          privacy.redact_bytes(b"\xff\xfe") == b"\xff\xfe")

    print("== 3. web_guard：只放行 http/https ==")
    check("https 通过", web_guard.normalize_web_url("https://example.com/a?b=1") ==
          "https://example.com/a?b=1")
    check("http 通过", web_guard.is_safe_web_url("http://example.com"))
    check("www 自动补 https", web_guard.normalize_web_url("www.example.com") ==
          "https://www.example.com")
    check("大小写 scheme 规范化为小写",
          web_guard.normalize_web_url("HTTPS://Example.com/x").startswith("https://"))
    for bad in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "ftp://example.com",
                "https:///no-host", "https://example.com:99999", "", "example.com"):
        check(f"拒绝 {bad!r}", web_guard.normalize_web_url(bad) is None)
    check("base_url 去掉末尾斜杠",
          web_guard.normalize_base_url("https://api.deepseek.com/") ==
          "https://api.deepseek.com")
    check("base_url 非法时返回默认值",
          web_guard.normalize_base_url("file:///x", "https://fallback") == "https://fallback")

    print("== 4. lifecycle：停止不阻塞、异常不反噬 ==")
    event = threading.Event()

    class _GoodStop:
        def stop(self):
            event.set()

    thread = lifecycle.stop_in_background(_GoodStop(), name="good", wait=1.0)
    check("后台停止确实执行", event.is_set())
    check("返回线程已结束", thread is not None and not thread.is_alive())

    class _BadStop:
        def stop(self):
            raise RuntimeError("simulated stop failure")

    bad_thread = lifecycle.stop_in_background(_BadStop(), name="bad", wait=1.0)
    check("stop 抛异常不影响调用方", bad_thread is not None and not bad_thread.is_alive())
    check("stop_and_join 在异常时也返回 True",
          lifecycle.stop_and_join(_BadStop(), name="bad2", timeout=1.0))
    check("没有可停止对象时返回 None", lifecycle.stop_in_background(None) is None)

    print("== 5. diagnostics：脱敏报告可写盘 ==")
    diag_cfg = {
        "current_role": "alice",
        "apis": {"alice": [{"name": "DeepSeek", "api_key": secret,
                            "base_url": "https://api.deepseek.com", "model": "deepseek-flash"}]},
        "general": {"mute_mode": False, "split_reply": True, "lock_pet": True},
        "permissions": {"allowed_dirs": ["C:/Allowed"], "allowed_apps": [],
                        "allowed_actions": ["query_info"], "danger_delay": 30},
    }
    checks = [health.Check("api", "API 配置", health.LEVEL_OK,
                           f"key={secret}", "无需处理")]
    report = diagnostics.build_report(
        diag_cfg, checks=checks, version="0.1.1", asr_ok=True,
        tts_installed=False, log_path="app.log",
        extra={"request": f"Bearer {secret}"})
    check("报告不含明文 API Key", secret not in report)
    check("报告包含版本与自检标题", "0.1.1" in report and "自检" in report)
    check("报告列出自检结果", "[ok] API 配置" in report)
    check("报告列出 ASR/TTS 状态", "ASR：True" in report and "TTS：False" in report)
    check("报告不包含人设全文键", "persona" not in report)
    diag_path = diagnostics.write_report(
        diag_cfg, path=root / "diagnostic.txt", checks=checks, version="0.1.1")
    check("诊断文件成功写入", diag_path.exists() and diag_path.stat().st_size > 0)
    check("写盘内容同样脱敏", secret not in diag_path.read_text(encoding="utf-8"))

    print("== 6. config：损坏恢复与备份 best-effort ==")
    original_path = cfgmod.CONFIG_PATH
    original_promote = cfgmod.promote_to_backup
    try:
        cfgmod.CONFIG_PATH = root / "config.json"
        fresh = cfgmod.load_config()
        check("首次加载没有恢复警告", cfgmod.config_load_warning() == "")
        check("首次加载仍有默认配置", isinstance(fresh.get("permissions"), dict))

        cfgmod.save_config(fresh)
        check("首次保存写出 config.json", cfgmod.CONFIG_PATH.exists())
        cfgmod.save_config(fresh)
        check("第二次保存生成 config.json.bak",
              cio.backup_path(cfgmod.CONFIG_PATH).exists())

        cfgmod.CONFIG_PATH.write_text("{broken", encoding="utf-8")
        restored = cfgmod.load_config()
        warning = cfgmod.config_load_warning()
        check("坏主文件从备份恢复", "备份恢复" in warning, warning)
        check("修复后仍能拿到角色配置", bool(restored.get("roles", {}).get("alice")))
        check("坏主文件保留隔离副本",
              bool(list(root.glob("config.json.corrupt-*"))))

        cfgmod.CONFIG_PATH.unlink()
        cfgmod.load_config()
        check("主文件缺失但备份存在时也能恢复",
              "缺失" in cfgmod.config_load_warning(), cfgmod.config_load_warning())

        def _backup_fails(*_a, **_k):
            raise OSError("simulated backup failure")

        cfgmod.promote_to_backup = _backup_fails
        cfgmod.save_config(restored)
        check("备份失败不阻止主配置保存", cfgmod.CONFIG_PATH.exists())
        check("主配置仍可正常解析",
              isinstance(json.loads(cfgmod.CONFIG_PATH.read_text(encoding="utf-8")), dict))
    finally:
        cfgmod.CONFIG_PATH = original_path
        cfgmod.promote_to_backup = original_promote

    print("== 7. tools：权限边界 ==")
    try:
        tools.apply_permissions({})
        check("默认权限列表未改变",
              "run_command" in tools.get_permissions()["allowed_actions"])

        allowed = root / "allowed"
        allowed.mkdir()
        (allowed / "hello.txt").write_text("x", encoding="utf-8")
        outside = root / "outside"
        outside.mkdir()

        tools.apply_permissions({"allowed_dirs": [str(allowed)]})
        ok, why = tools.check_permission(
            {"type": "list_dir", "label": "allowed", "target": str(allowed)})
        check("允许目录内 list_dir 放行", ok, why)
        ok, why = tools.check_permission(
            {"type": "list_dir", "label": "outside", "target": str(outside)})
        check("目录外 list_dir 被拒绝", not ok and "[权限拦截]" in why, why)
        ok, why = tools.check_permission(
            {"type": "list_dir", "label": "此电脑", "target": tools.DIR_MAP["此电脑"]})
        check("shell: 固定快捷方式仍按 DIR_MAP 放行", ok, why)
        listed = tools.execute_action(
            {"type": "list_dir", "label": "allowed", "target": str(allowed)})
        check("允许目录内 list_dir 能正常列出内容", "hello.txt" in listed, listed)
        blocked = tools.execute_action(
            {"type": "list_dir", "label": "outside", "target": str(outside)})
        check("execute_action 同样挡住目录外 list_dir",
              blocked.startswith("[权限拦截]"), blocked)

        tools.apply_permissions({"allowed_actions": [], "explicit_lists": True})
        check("显式空 allowed_actions 保持为空",
              tools.get_permissions()["allowed_actions"] == [])
        ok, _ = tools.check_permission({"type": "query_info", "kind": "time"})
        check("显式清空后所有操作类型都被拒绝", not ok)
        tools.apply_permissions({"allowed_actions": [], "explicit_lists": False})
        check("旧配置空列表仍回退内置默认",
              "query_info" in tools.get_permissions()["allowed_actions"])

        tools.apply_permissions({"allowed_apps": [], "explicit_lists": True})
        check("显式空 allowed_apps 保持为空", tools.get_permissions()["allowed_apps"] == [])
        ok, why = tools.check_permission(
            {"type": "open_app", "label": "记事本", "target": "notepad"})
        check("显式清空后软件也被拒绝", not ok, why)

        tools.apply_permissions({})
        ok, why = tools.check_permission(
            {"type": "run_command", "label": "关机", "target": tools.COMMAND_MAP["关机"]})
        check("固定命令表内 run_command 放行", ok, why)
        ok, why = tools.check_permission(
            {"type": "run_command", "label": "关机", "target": ["shutdown"]})
        check("固定命令表外 run_command 被拒绝", not ok and "[权限拦截]" in why, why)
        ok, why = tools.check_permission(
            {"type": "run_command", "label": "关机",
             "target": list(tools.COMMAND_MAP["关机"]) + ["999"]})
        check("固定命令被追加参数也拒绝", not ok, why)

        ok, why = tools.check_permission(
            {"type": "open_url", "label": "example", "target": "https://example.com"})
        check("open_url 放行 https", ok, why)
        ok, why = tools.check_permission(
            {"type": "open_url", "label": "local", "target": "file:///C:/Windows/win.ini"})
        check("open_url 拒绝 file://", not ok and "[权限拦截]" in why, why)
    finally:
        tools.apply_permissions({})

print()
print(f"共 {total[0]} 项断言，失败 {len(fails)} 项")
print("FAILED: " + ", ".join(fails) if fails else "ALL_OK")
sys.exit(1 if fails else 0)
