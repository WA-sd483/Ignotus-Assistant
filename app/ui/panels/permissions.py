# -*- coding: utf-8 -*-
"""GUI permissions; classes moved verbatim from app/gui.py."""
from ..theme import (COLOR_BLUE, COLOR_BLUE_DARK, COLOR_BLUE_LIGHT, COLOR_TEXT, COLOR_WHITE)

from ..common import *
from .api import _MessagePanel

class PermPanel(_MessagePanel, QWidget):
    """嵌入右侧的权限管理面板（白名单 + 危险级延迟执行）。"""

    # 可折叠分组的默认状态：True = 收起。四组白名单 + 「手不碰的窗口」（2026-12-18）都默认收起，
    # 「危险操作延迟」不参与折叠（只有一行，保持常显）。
    DEFAULT_GROUP_COLLAPSED = {"dirs": True, "apps": True, "actions": True, "blocked": True,
                               "protected": True}

    # 间距（用户确认值）：分组之间 20px；「危险操作延迟」与上方分组之间 30px。
    # 实现：滚动区行距由 `_BODY_SPACING` 给定，故每组后再补 `GROUP_GAP-_BODY_SPACING`；
    # 「危险操作延迟」前在末尾再补 `DELAY_GAP-GROUP_GAP`，两个值因此完全独立可调。
    GROUP_GAP = 20
    DELAY_GAP = 30
    _BODY_SPACING = 8    # = _panel_scroll() 里 body_lay 的 setSpacing 值

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        # 各分组的展开 / 收起状态，跨 rebuild 保留（删一行不会把分组弹回收起）
        self._group_state = dict(self.DEFAULT_GROUP_COLLAPSED)
        # 软件名 → 该行的 `_PermRow`（开关落地失败时要拨回它）；rebuild 时整体重建
        self._app_rows = {}
        # 分组 key（"dirs" / "apps" / …）→ 当前那一个 `_CollapsibleGroup`。★这批控件每次
        # `_rebuild()` 都重建，所以 `_groups` 跟着 rebuild 一起清零重填（`expand_group` 依赖它）。
        self._groups = {}
        self._build()
        self._apply_style()
        self._rebuild()

    # ---- 数据 ----

    def _perms(self):
        if not isinstance(self.cfg.get("permissions"), dict):
            self.cfg["permissions"] = {}
        return self.cfg["permissions"]

    def _materialize(self):
        """把当前生效值落成显式配置：首次编辑后不再依赖内置默认。"""
        from .tools import get_permissions
        eff = get_permissions()
        p = self._perms()
        for key in ("allowed_dirs", "allowed_apps", "allowed_actions", "blocked_keywords",
                    "no_uac", "protected_windows"):
            p[key] = list(eff.get(key, []))
        p["danger_delay"] = int(eff.get("danger_delay", 30))
        p["custom_apps"] = dict(eff.get("custom_apps") or {})
        # 从这里开始，空列表就是用户真正的选择（例如删掉最后一个允许目录）。
        # 没有这个标记时 `tools._pick_list()` 会把空列表当旧配置、回退到内置默认。
        p["explicit_lists"] = True
        return p

    def _commit(self, msg=None, error=False, rebuild=True):
        """写回权限并持久化。

        `rebuild=False` 用于**不改变列表结构**的操作（如切换操作类型开关）：滑块
        自身已经切好了视觉状态，重建整棵内容树只会让光标下那一行的 hover 态和
        滑块淡入被打断（重建后的新控件收不到 enter 事件，滑块会诡异地消失）。
        """
        from .tools import apply_permissions
        apply_permissions(self._perms())
        save_config(self.cfg)
        if rebuild:
            self._rebuild()
        if msg:
            self._msg(msg, error)

    def reset_groups(self):
        """把所有可折叠分组复位成默认的收起态。

        由 `MainWindow._refresh_settings_panel` 在**真正发生页面切换进入本页**时调用：
        分组展开状态只在当前停留期间有效，切走再回来一律回到收起。
        （rebuild 之类的内部刷新不调它 —— 删一行不该把分组弹回去。）
        """
        self._group_state = dict(self.DEFAULT_GROUP_COLLAPSED)

    def expand_group(self, key, animate=False):
        """把某个折叠分组**展开**（`key` 同 `_collapsible_group` 的 key，如 `"dirs"`）。

        ★给「使用引导 → 权限白名单 → 去设置」用（`MainWindow._go_health_target`）：那条路的
          落点是**权限页 + 展开「可操作目录/文件夹」** —— 收起时标题行右端的「添加目录」按钮
          是淡出隐藏的，用户落到一屏只有标题的页面，根本不知道下一步该点哪。
        ★走的是与点标题行**同一条** `set_collapsed`：箭头方向、添加按钮淡入、`_group_state`
          记录（rebuild / 切页之后仍原样恢复）全都一致。
        ★默认 `animate=False`：调用点紧接着一次跳页（面板可能还没显示），而 `set_collapsed`
          在不可见时本来就直接落到终态 —— 显式关掉动画，免得白算一轮还闪一帧。
        ★必须先写 `_group_state` 再动控件：`_rebuild()` 就是按 `_group_state` 摆初态的。
        """
        self._group_state[key] = False
        group = self._groups.get(key)
        if group is not None:
            group.set_collapsed(False, animate=animate)

    # ---- 界面 ----

    def _build(self):
        lay = QVBoxLayout(self)
        # 底边距用 TAIL_BOTTOM(4px)：底部消息行区的总高必须正好等于「滚动条到窗口右侧的
        # 间距」(24px) = TAIL_BOTTOM(4) + TAIL_GAP(4) + 消息行 16，见 _panel_bottom()。
        lay.setContentsMargins(24, 20, 24, TAIL_BOTTOM)
        lay.setSpacing(14)

        # 标题行：左「权限管理」、右侧「回到顶部」+「恢复默认」（同一行，按钮靠右上角）
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        title = QLabel("权限管理")
        title.setStyleSheet(('font-size:16px; font-weight:bold; color:' + COLOR_BLUE_DARK + '; background:transparent;'))
        head.addWidget(title, 0, Qt.AlignVCenter)
        # stretch 把右侧两个按钮一起顶到最右边。「回到顶部」排在它右边 ⇒ 隐藏 / 出现
        # 都只影响自己，不会顶动「恢复默认」（不需要靠"永远占位"来防抖）。
        head.addStretch(1)
        self._reset_btn = QPushButton("恢复默认")
        self._reset_btn.setObjectName("outlineBtn")
        self._reset_btn.setCursor(Qt.PointingHandCursor)
        self._reset_btn.clicked.connect(self._restore_defaults)
        head.addWidget(self._reset_btn, 0, Qt.AlignVCenter)
        lay.addLayout(head)
        self._head_row = head

        # 标题下**不写说明小字**（2026-09-18 用户口径，与通用设置同一次优化）：这一页的
        # 说明只留「危险操作延迟」那一条（见 `_rebuild()` 第 5 段），其余灰色文字全删。

        self._scroll, self._body, self._body_lay, self._msg_label = _panel_bottom(lay)

        # 「回到顶部」插到「恢复默认」左边（此时 head = [标题, stretch, 恢复默认]）。
        # 建在这里是因为它要拿到滚动区（`_panel_bottom` 之后才有 `self._scroll`）。
        self._top_btn = _ScrollTopButton(self._scroll)
        head.insertWidget(head.indexOf(self._reset_btn), self._top_btn, 0, Qt.AlignVCenter)

    def _apply_style(self):
        self.setStyleSheet(
            ('QWidget { background:' + COLOR_WHITE + '; color:' + COLOR_TEXT + '; font-size:13px; }QPushButton#outlineBtn { background:transparent; color:' + COLOR_BLUE + '; border:1px solid ' + COLOR_BLUE + '; border-radius:8px; padding:6px 14px; }QPushButton#outlineBtn:hover { background:' + COLOR_BLUE_LIGHT + '; }')
        )

    def _clear_body(self):
        _clear_body(self._body_lay)

    def _group(self, name, hint, add_text=None, on_add=None):
        """常显分组（不可折叠）：分组小标题（+ 可选添加按钮）+ 提示行。"""
        _group_header(self._body_lay, name, hint, add_text, on_add)

    def _collapsible_group(self, key, name, hint, add_text=None, on_add=None):
        """可折叠分组：**带边框卡片（标题行右端带添加按钮 + 提示行 + 内容区）**。

        内容行加在返回的 `group.body_lay` 上（不是 `self._body_lay`），加完记得调
        `group.finish_body()` 让末行补底部圆角；空列表提示用
        `_hint_tip(group.body_lay, ...)`。展开状态在 `_group_state` 里按 key 记着，
        rebuild 后原样恢复；页面切换重新进入时由 `reset_groups()` 清空。
        """
        group = _CollapsibleGroup(
            name, hint, add_text, on_add,
            collapsed=self._group_state.get(key, True),
        )
        group.toggled.connect(lambda c, k=key: self._group_state.__setitem__(k, c))
        self._groups[key] = group          # 给 `expand_group` 用（每次 rebuild 重填）
        self._body_lay.addWidget(group)
        # 组间间距 = 滚动区行距 8 + 这里 (GROUP_GAP-8) = GROUP_GAP（20px）
        self._body_lay.addSpacing(self.GROUP_GAP - self._BODY_SPACING)
        return group

    def _rebuild(self):
        from .tools import DEFAULT_ALLOWED_ACTIONS, get_permissions
        # 重建 = 拆掉全部内容再重新摆一遍。**滚动位置必须原样搬运**：用户要求
        # 「做出修改时画面不要滑动」—— 增删改一行不该把视口带到别处（行内按钮
        # 的焦点已经由 `_clear_body` 收掉，这里再兜一道硬的）。
        _sb = self._scroll.verticalScrollBar()
        _keep = _sb.value()
        self._clear_body()
        self._groups = {}      # ★旧分组控件已被 _clear_body 拆掉 ⇒ 那批引用一并作废
        eff = get_permissions()
        dirs = eff.get("allowed_dirs", [])
        apps = eff.get("allowed_apps", [])
        actions = eff.get("allowed_actions", [])
        blocked = eff.get("blocked_keywords", [])
        delay = int(eff.get("danger_delay", 30))

        # 1. 目录范围（可折叠，默认收起）
        # 分组标题后面**不再跟说明小字**（2026-09-18 用户口径，与通用设置同一件事）：
        # 只有「危险操作延迟」那一组保留（见本方法第 5 段）。
        g = self._collapsible_group(
            "dirs", "可操作目录/文件夹", "",
            "添加目录", self._add_dir,
        )
        if dirs:
            for d in dirs:
                g.body_lay.addWidget(
                    _PermRow(d, "删除", lambda p=d: self._remove_item("allowed_dirs", p),
                             mono=True, flat=True)
                )
        else:
            _hint_tip(g.body_lay, "暂无允许目录，所有打开操作都会被拒绝。")
        g.finish_body()

        # 2. 软件范围（可折叠，默认收起）
        #    提示行**必须保持单行**：四个分组的标题行高度要一致（`_head` 由
        #    「组名 + 提示」合成一个富文本 QLabel，提示多一行整块就高一截）。
        #    「免 UAC」的说明**不在内容区常驻**（用户要求删掉那一行），改成
        #    **悬停「免 UAC」字样或滑块时弹出的气泡**（蓝边 + 浅底 + 深字，同聊天气泡）。
        g = self._collapsible_group(
            "apps", "可启动软件", "",
            "添加软件", self._add_app,
        )
        self._app_rows = {}
        if apps:
            custom_apps = eff.get("custom_apps", {}) or {}
            no_uac = set(eff.get("no_uac", []) or [])
            for a in apps:
                # 只有「从磁盘添加的软件」才有「重命名」——内置软件的名字是固定映射，改不了；
                # 蓝色镂空按钮排在红色「删除」左侧（与 API 行「蓝编辑 / 红删除」同序）。
                # 「免 UAC」同理：只有自定义软件有 exe 绝对路径，建得出计划任务。
                is_custom = a in custom_apps
                kw = {}
                if is_custom:
                    kw["extra_text"] = "重命名"
                    kw["on_extra"] = (lambda x=a: self._rename_app(x))
                    kw["switch_text"] = "免 UAC"
                    kw["switch_checked"] = a in no_uac
                    kw["on_switch"] = (lambda want, x=a: self._toggle_no_uac(x, want))
                    # 「免 UAC」的说明**只在开启前的确认弹窗里**出现（2026-09-16 用户要求
                    # 删除悬停气泡、只留弹窗），所以行上不再挂任何提示。
                row = _PermRow(a, "删除", lambda x=a: self._remove_item("allowed_apps", x),
                               flat=True, **kw)
                self._app_rows[a] = row
                g.body_lay.addWidget(row)
        else:
            _hint_tip(g.body_lay, "暂无允许软件。")
        g.finish_body()

        # 3. 操作类型（可折叠，默认收起）
        g = self._collapsible_group(
            "actions", "可操作类型", ""
        )
        known = list(DEFAULT_ALLOWED_ACTIONS)
        for extra in actions:
            if extra not in known:
                known.append(extra)
        for atype in known:
            g.body_lay.addWidget(
                _PermToggleRow(
                    atype,
                    _ACTION_NAMES.get(atype, atype),
                    atype in actions,
                    self._toggle_action,
                    flat=True,
                )
            )
        g.finish_body()

        # 4. 禁止关键词（可折叠，默认收起）
        g = self._collapsible_group(
            "blocked", "禁止关键词", "",
            "添加关键词", self._add_blocked,
        )
        if blocked:
            for kw in blocked:
                g.body_lay.addWidget(
                    _PermRow(kw, "删除", lambda k=kw: self._remove_item("blocked_keywords", k),
                             flat=True)
                )
        else:
            _hint_tip(g.body_lay, "暂无禁止关键词。")
        g.finish_body()

        # 4b. 禁止点击窗口（2026-12-18；★2026-12-19 用户改文案：「手不碰的窗口」→「禁止点击窗口」）：
        #     可折叠、可添加、可删除；两个固定项（权限提示和锁屏 / 本软件自己的窗口）没有删除按钮，不能删。
        #     ★固定项排在最上面（用户要求），下面才是可删除的项；行上不再写「固定项」三个字。
        #     ★Taskmgr / regedit 显示中文名（protected_label：任务管理器 / 注册表编辑器），删除仍用原值。
        from .tools import get_permissions as _get_perms2  # noqa: F401
        from .hands import safety as _hands_safety
        protected_list = list(eff.get("protected_windows", []) or [])
        g = self._collapsible_group(
            "protected", _hands_safety.PROTECTED_GROUP_TITLE, "",
            "添加窗口", self._add_protected,
        )
        if protected_list:
            _ordered = ([e for e in protected_list if _hands_safety.is_fixed_protected(e)]
                        + [e for e in protected_list
                           if not _hands_safety.is_fixed_protected(e)])
            for _entry in _ordered:
                if _hands_safety.is_fixed_protected(_entry):
                    g.body_lay.addWidget(_PermRow(
                        _hands_safety.protected_label(_entry),
                        None, None, danger=False, flat=True))
                else:
                    g.body_lay.addWidget(_PermRow(
                        _hands_safety.protected_label(_entry), "删除",
                        lambda e=_entry: self._remove_protected(e), flat=True))
        else:
            _hint_tip(g.body_lay, "暂无禁止点击的窗口。")
        g.finish_body()

        # 5. 危险操作延迟（只有一行，不可折叠、常显）
        # 与上方分组的间距独立设置：上面那组后已加过 GROUP_GAP，这里补差额到 DELAY_GAP（30px）
        self._body_lay.addSpacing(self.DELAY_GAP - self.GROUP_GAP)
        self._group("危险操作延迟", "关机 / 重启 / 注销 / 锁屏执行前的等待时间，期间可语音取消。")
        self._body_lay.addWidget(
            _PermRow(f"{delay} 秒", "修改", self._edit_delay, danger=False)
        )

        self._body_lay.addStretch(1)
        # 复原滚动位置（内容变短时按新上限收敛，不会越界）
        _sb.setValue(min(_keep, _sb.maximum()))

    # ---- 交互 ----

    def _add_dir(self):
        """选一个可操作目录/文件夹：直接弹系统文件夹选择框，默认停在「计算机」。"""
        dlg = QFileDialog(self, "选择可操作目录/文件夹")
        dlg.setFileMode(QFileDialog.Directory)
        dlg.setOption(QFileDialog.ShowDirsOnly, True)
        dlg.setDirectoryUrl(_dialog_start_url())
        if not dlg.exec():
            return
        picked = dlg.selectedFiles()
        if not picked:
            return
        d = str(Path(picked[0])).replace("\\", "/")
        p = self._materialize()
        if d in p["allowed_dirs"]:
            self._msg(f"目录「{d}」已在允许列表内。", error=True)
            return
        p["allowed_dirs"].append(d)
        self._commit(f"已添加目录「{_elide_middle(d, 30)}」。")

    def _add_app(self):
        """选一个可启动软件：直接弹系统文件选择框（只列 exe），默认停在「计算机」。

        软件名取**文件名去扩展名**，exe 的绝对路径登记进 `custom_apps` ——
        这样内置表之外的程序也能被「打开 XXX」识别并启动。
        """
        from .tools import DEFAULT_DENIED_APPS, is_denied_app
        dlg = QFileDialog(self, "选择可启动软件")
        dlg.setFileMode(QFileDialog.ExistingFile)
        dlg.setNameFilter("程序 (*.exe)")
        dlg.setDirectoryUrl(_dialog_start_url())
        if not dlg.exec():
            return
        picked = dlg.selectedFiles()
        if not picked:
            return
        exe = Path(picked[0])
        name = exe.stem.strip()
        if not name:
            self._msg("无法从这个文件推断软件名，请换一个 exe。", error=True)
            return
        if is_denied_app(name) or is_denied_app(exe.name):
            self._msg(
                "「{}」属于默认禁止的命令入口（{}），不能添加。".format(
                    name, "、".join(DEFAULT_DENIED_APPS)
                ),
                error=True,
            )
            return
        p = self._materialize()
        if name in p["allowed_apps"]:
            self._msg(f"软件「{name}」已在允许列表内。", error=True)
            return
        p["allowed_apps"].append(name)
        p.setdefault("custom_apps", {})[name] = str(exe).replace("\\", "/")
        self._commit(f"已允许打开「{name}」。")

    def _toggle_no_uac(self, app_name, want):
        """「免 UAC」开关：开 = 建一个最高权限计划任务（弹一次授权）；关 = 只从配置里摘掉。

        **开之前先用弹窗确认**（弹窗里就是原来那条悬停说明）：开着要弹一次管理员授权、
        且会留下一个计划任务，属于「需要用户明确点头」的操作 —— 与删除类操作同一套约定。
        **关的时候不删任务** —— 任务没有触发器、只在被点名时启动，留着既无副作用，
        又省掉下次再开时那次授权。彻底删除交给「删除软件」和「恢复默认」里的批量清理。

        开关由滑块自己先切好了视觉，这里落地；用户取消 / 失败（取消授权、建任务失败）
        就把它拨回去 —— 不能让界面显示「已开启」而实际没生效。
        """
        from . import launch_task
        row = (self._app_rows or {}).get(app_name)
        p = self._materialize()
        no_uac = p.setdefault("no_uac", [])
        if not want:
            if app_name in no_uac:
                no_uac.remove(app_name)
                self._commit(rebuild=False)
            self._msg(f"已关闭「{app_name}」的免 UAC（下次打开会照常请求授权）。")
            return
        # 弹窗确认（说明只在**开启**方向给；文案不再夹带「点确认后会弹授权框」的括注，
        # 2026-09-16 用户要求去掉）
        if not ConfirmDialog.confirm(
            self,
            f"开启后，打开「{app_name}」不再弹出 UAC 授权框。\n\n"
            "需要一次管理员授权，之后一直有效。",
            "确认", "取消",
        ):
            if row is not None:
                row.set_switch(False)
            self._msg(f"已取消开启「{app_name}」的免 UAC。")
            return
        exe = (p.get("custom_apps") or {}).get(app_name) or ""
        if not exe:
            if row is not None:
                row.set_switch(False)
            self._msg(f"「{app_name}」没有登记可执行文件，无法免 UAC 启动。", error=True)
            return
        ok, info = launch_task.ensure_task(exe)
        if not ok:
            if row is not None:
                row.set_switch(False)
            self._msg(f"「{app_name}」免 UAC 设置失败：{info}", error=True)
            return
        if app_name not in no_uac:
            no_uac.append(app_name)
        self._commit(rebuild=False)
        self._msg(f"已为「{app_name}」开启免 UAC，之后打开它不再弹授权框。")

    def _add_protected(self):
        """「禁止点击窗口」添加一项：程序名（如 Taskmgr）或窗口标题里的文字。"""
        entry, ok = InputDialog.get_text(self, "添加禁止点击窗口", "程序名或窗口标题里的文字", "")
        if not ok:
            return
        entry = (entry or "").strip()
        if not entry:
            return
        from .hands import safety as _hands_safety
        p = self._materialize()
        cur = p.setdefault("protected_windows", [])
        # 与显示名（中文名 / 固定项的人话名）重了也算重复（例如再填「任务管理器」）
        _shown = {_hands_safety.protected_label(x) for x in cur}
        if entry in cur or entry in _shown:
            self._msg(f"「{entry}」已在名单内。", error=True)
            return
        cur.append(entry)
        self._commit(f"已添加「{entry}」：她不会读取也不会操作这个窗口。")

    def _remove_protected(self, value):
        from .hands import safety as _hands_safety
        if _hands_safety.is_fixed_protected(value):
            self._msg("这一项不能删除。", error=True)
            return
        if not ConfirmDialog.confirm(
                self, f"确定要删除受保护窗口「{_elide_middle(str(value), 30)}」吗？"):
            return
        p = self._materialize()
        cur = p.get("protected_windows") or []
        if value in cur:
            cur.remove(value)
            self._commit(f"已移除「{_elide_middle(str(value), 30)}」。")
        else:
            self._commit()

    def _add_blocked(self):
        kw, ok = InputDialog.get_text(self, "添加禁止关键词", "关键词", "")
        if not ok or not kw.strip():
            return
        kw = kw.strip()
        p = self._materialize()
        if kw in p["blocked_keywords"]:
            self._msg(f"禁止词「{kw}」已存在。", error=True)
            return
        p["blocked_keywords"].append(kw)
        self._commit(f"已添加禁止词「{kw}」。")

    def _remove_item(self, group, value):
        # 目录 / 软件 / 禁止词三处删除共用这一个入口 —— 在这里统一二次确认，
        # 与 API、唤醒词、恢复默认的删除行为保持一致。
        kind = {
            "allowed_dirs": "目录",
            "allowed_apps": "软件",
            "blocked_keywords": "禁止词",
        }.get(group, "条目")
        if not ConfirmDialog.confirm(
            self,
            f"确定要删除{kind}「{_elide_middle(str(value), 30)}」吗？此操作不可撤销。",
        ):
            return
        p = self._materialize()
        if value in p[group]:
            p[group].remove(value)
            extra = ""
            # 删掉软件时一并清掉它的自定义登记（内置 APP_MAP 的名字本来就不在表里）
            if group == "allowed_apps":
                exe = p.get("custom_apps", {}).pop(value, None)
                if value in (p.get("no_uac") or []):
                    p["no_uac"].remove(value)
                    # 顺手删掉它的免 UAC 计划任务（要一次管理员授权）。
                    # 用户取消授权也不影响：任务无触发器、又不再被引用，等同失效。
                    if exe:
                        from . import launch_task
                        ok, _info = launch_task.remove_task(exe)
                        if not ok:
                            extra = "（免 UAC 计划任务未删除，但已不再生效）"
            self._commit(f"已移除「{_elide_middle(str(value), 30)}」。{extra}")
        else:
            self._commit()

    def _rename_app(self, old):
        """重命名「从磁盘添加的软件」—— 改的是**匹配用的名字**，exe 路径不动。

        exe 的文件名常和用户平时说的名字对不上（`WeaselSetup.exe` / `QQMusic.exe`），
        而语音识别正是按这个显示名匹配的，所以允许改名才能让指令对上口语。
        内置 `APP_MAP` 的软件没有这一项（名字固定、也没有路径可改）。
        """
        from .tools import APP_MAP, DEFAULT_DENIED_APPS, is_denied_app
        p = self._materialize()
        custom = p.get("custom_apps", {})
        if old not in custom:
            self._msg(f"「{old}」是内置软件，名字固定，不支持重命名。", error=True)
            return
        new, ok = InputDialog.get_text(self, "重命名软件", "新的软件名", old)
        if not ok:
            return
        new = (new or "").strip()
        # 1) 空 / 与原名相同 → 视为取消
        if not new or new == old:
            return
        # 2) 命中默认禁止的命令入口 → 拒绝（否则等于用改名绕过黑名单）
        if is_denied_app(new):
            self._msg(
                "「{}」属于默认禁止的命令入口（{}），不能用这个名字。".format(
                    new, "、".join(DEFAULT_DENIED_APPS)
                ),
                error=True,
            )
            return
        # 3) 与内置软件或已添加的软件重名 → 拒绝。
        #    detect_action 是「先 APP_MAP 后 custom_apps」的顺序遍历，重名会让
        #    自定义这条永远匹配不到 —— 界面显示新名字、语音却启动另一个，静默失效。
        #    比对用**待写入的 p**（而不是 tools 里上一次落盘的状态），免得连续操作时口径不一致。
        taken = set(APP_MAP) | set(p.get("allowed_apps", []))
        if new in taken:
            self._msg(f"「{new}」已被内置软件或其他软件占用，请换一个名字。", error=True)
            return
        # 校验全部通过后再落盘，避免「改了一半」的中间态
        exe = custom.pop(old)
        custom[new] = exe
        p["allowed_apps"] = [new if x == old else x for x in p["allowed_apps"]]
        # 「免 UAC」记的也是显示名，必须一起改 —— 只改一边会让开关凭空消失
        # （计划任务名由 exe 路径推出，与显示名无关，所以任务本身不用动）。
        p["no_uac"] = [new if x == old else x for x in p.get("no_uac", [])]
        self._commit(f"已把「{old}」重命名为「{new}」。")

    def _toggle_action(self, atype):
        p = self._materialize()
        actions = p["allowed_actions"]
        if atype in actions:
            actions.remove(atype)
            self._commit(f"已禁止「{_ACTION_NAMES.get(atype, atype)}」类操作。", rebuild=False)
        else:
            actions.append(atype)
            self._commit(f"已允许「{_ACTION_NAMES.get(atype, atype)}」类操作。", rebuild=False)

    def _edit_delay(self):
        from .tools import get_permissions
        cur = int(get_permissions().get("danger_delay", 30))
        text, ok = InputDialog.get_text(self, "危险操作延迟", "延迟秒数（5~120）", str(cur))
        if not ok or not text.strip():
            return
        try:
            val = int(float(text.strip()))
        except ValueError:
            self._msg("请输入 5~120 之间的整数。", error=True)
            return
        if not 5 <= val <= 120:
            self._msg("请输入 5~120 之间的整数。", error=True)
            return
        p = self._materialize()
        p["danger_delay"] = val
        self._commit(f"危险操作延迟已设为 {val} 秒。")

    def _restore_defaults(self):
        if not ConfirmDialog.confirm(self, "确定要恢复默认权限设置吗？自定义的目录、软件、禁止词和禁止点击窗口名单都会被恢复成默认。"):
            return
        had_no_uac = bool(self._perms().get("no_uac"))
        from .tools import default_permissions
        self.cfg["permissions"] = default_permissions()
        # 恢复默认要写入**真实的默认列表**，不能靠「空列表 ⇒ 默认」的兼容分支；
        # 否则用户之后清空列表时，权限层又会把默认值填回来。
        self.cfg["permissions"]["explicit_lists"] = True
        # 自定义软件全清 → 它们的免 UAC 计划任务都成了孤儿，一次性清掉（要一次管理员授权；
        # 取消授权也不影响使用，只是任务还挂在任务计划里，无触发器、不会被自动触发）。
        extra = ""
        if had_no_uac:
            from . import launch_task
            if not launch_task.remove_all_tasks()[0]:
                extra = "（免 UAC 计划任务未清理，但已不再生效）"
        self._commit(f"已恢复默认权限。{extra}")
