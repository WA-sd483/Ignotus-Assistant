# -*- coding: utf-8 -*-.
"""Pet class _PatPatOverlay; moved verbatim from app/pet.py."""
from .geometry import *

class _PatPatOverlay(QWidget):
    """patpat 模式那一只「手」：一块**独立顶层窗**，盖在角色贴图**之上**。

    用户口径：左键点贴图 → 按顺序显示 `抬起`（0.3s）→ `下压`（0.3s）。

    ⚠️ 为什么是独立顶层窗、不是 `PetWindow` 的子控件 —— 与 `_PetBubble` / `_PetToast` 同一个理由：
    防遮挡态下叠加图会**高出贴图窗口的顶边**（爱丽丝扁平贴图 150×100 + 手 150×113 ⇒ 顶边 −50px），
    子控件会被父窗直接裁掉，而顶层窗想画到哪儿就画到哪儿。

    ⚠️ 三个属性都不能少：
      - `WindowTransparentForInput`：它整块盖在贴图上，**绝不能把点击吃掉** ——
        否则「点贴图摸她」这一下会被这层接走，越摸越点不动；
      - `WA_TranslucentBackground`：手是带 alpha 的 PNG，外圈必须透；
      - `WA_ShowWithoutActivating`：不能因为弹一下就抢走焦点（她本来就不抢焦点）。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._pm = QPixmap()
        # 当前画的是第几帧（0=抬起 / 1=下压）。**只给调试与冒烟测试用** ——
        # 不能靠 `pixmap().cacheKey()` 认帧：缩放会生成新的 QPixmap 对象，每次 cacheKey 都不同。
        self._index = -1
        self.hide()

    # ---- 对外 ----
    def set_pixmap(self, pm, index: int = -1):
        """换成这一帧（两帧同尺寸，所以窗口几何不用重算）。"""
        self._pm = pm if pm is not None else QPixmap()
        self._index = int(index)
        if not self._pm.isNull():
            self.setFixedSize(self._pm.size())
        self.update()

    def show_at(self, pos):
        """挪到 `pos`（左上角，屏幕坐标）并显示 / 置顶。

        ⚠️ `raise_()` 要留在 `show()` **之后**：桌宠窗口也是置顶的 `Qt.Tool`，
        只有把这一只再抬一次，手才稳稳压在她头上（而不是被贴图盖住）。
        """
        self.move(int(pos[0]), int(pos[1]))
        self.show()
        self.raise_()

    def move_to(self, pos):
        """只挪位置（贴图被拖动 / 防遮挡变形时跟着走）。"""
        if self.isVisible():
            self.move(int(pos[0]), int(pos[1]))

    def hide_now(self):
        self.hide()

    def is_shown(self) -> bool:
        return self.isVisible()

    def pixmap(self) -> QPixmap:
        """当前这一帧（冒烟测试用：判断此刻画的是「抬起」还是「下压」）。"""
        return self._pm

    def frame_index(self) -> int:
        """当前是第几帧（`0` = 抬起、`1` = 下压、`-1` = 还没放过）。"""
        return self._index

    # ---- 画 ----
    def paintEvent(self, e):  # noqa: N802 (Qt 命名)
        if self._pm.isNull():
            return
        p = QPainter(self)
        # 只贴这一张带 alpha 的手，**不刷任何底色**（窗口本来就是透明的）。
        p.drawPixmap(0, 0, self._pm)
        p.end()

class _ThinkingOverlay(QWidget):
    """思考气泡（**第二款气泡**）：非 patpat 模式单击贴图时，在旁边依次淡入三帧「思考泡泡」。

    规格见 `app/thinking.py`（常量 + 纯几何）与 docs/02 §20。三件事在这里落地：

    1. **画布**恒为 `THINKING_CANVAS`（248×228，= `thinking_fin` 的尺寸；fin 本身**不播放**，
       只用来定三帧的相对位置）。三帧按 `THINKING_OFFSETS` 落在画布上，**层层叠加**
       （0 亮完保留、再叠 1、再叠 2），不是逐个替换；
    2. **时序**：逐帧淡入（各 `THINKING_FADE_MS`，依次错开）→ 停留 `THINKING_HOLD_MS`
       → 整体淡出 `THINKING_OUT_MS` → 收；
    3. **朝向**：与聊天气泡（`_PetBubble`）同一套 —— 左侧放不下让到右侧、上方放不下让到下方；
       ★翻过去时**整张画布镜像**（各帧位置跟着镜像，尾点跑到另一侧）。

    ⚠️ 独立顶层窗 + `WindowTransparentForInput`（与 `_PatPatOverlay` / `_PetBubble` 同一个理由）：
    画布比可见内容大一圈（左下 / 右下那片是空的），而且气泡会伸出贴图窗口的边界
    （自尾尖往左最多 220px、往上最多 219px）—— 做子控件会被父窗直接裁掉，
    而那一圈透明区域又**不能吃掉桌面上的点击**。

    ⚠️ 淡入淡出**只走 `paintEvent` 里的 `setOpacity`**（与 `_PetBubble` 同一条绘制链），
    **不挂 `QGraphicsOpacityEffect`、也不用 `setWindowOpacity`**：那两条会各画一层再合成，
    和镜像变换混在一起容易错位，也让 `grab()` 抓不到真机像素。

    ---- 二十三改（2026-09-21）：跟着贴图等比缩放 + 放文字 + 连点每 2s 换句 ----

    4. **缩放**：比例 = **贴图显示宽 ÷ 贴图原图宽**（爱丽丝 150/300 = 0.5×，见
       `thinking_scale`）。比例由 `PetWindow` 经 `set_scale_provider()` 注入 —— 本窗**不认识**
       `app.pet`，只认「一个能吐出比例的零参回调」。`paintEvent` 里先 `scale(s, s)` 再镜像
       ⇒ 三帧、文字、落点一起缩（各处仍用**基准画布**坐标，不必各乘一遍）；
    5. **文字**：每轮抽**一句**（`play()` 里抽、`_on_switch_tick()` 里换）。文字块位置跟着镜像
       （`thinking_text_rect`），但**字本身不镜像** —— 所以画在 `restore()` 之后。文字有**自己的
       不透明度通道** `_text_op`（与整条气泡的 `_opacity` 相乘）：三帧全亮后 100ms 淡入；
       淡出直接跟气泡走；连点换句时旧字**瞬灭**、新字 100ms 淡入（见 `_fade_text_in`）；
    6. **连点**：`play()` 按「**距上一次单击**多久 ＋ **气泡还在不在**」分岔 ——
       在 `THINKING_MASH_MS` 内**且 `is_shown()`** = 连点：
       **不重装三帧、不重放淡入**（帧直接置全亮续上），只把停留计时续上；换句由一条
       **循环**定时器负责，它从这一轮第一次单击起就一直跑，点击**一个字都不碰它** ——
       这就是用户口径「切换次数仅由时间决定而非连点次数」。
       ★判据**必须**是「距**上一次**单击」：`_mash_origin` 在**每一次**点击时都要续期。
       只在「新一轮」分支里更新是错的 —— 那样连点累计超过 `THINKING_MASH_MS` 之后的那一下
       会掉进「新一轮」⇒ `_ops` 归零 + 三帧重新淡入 ⇒ 肉眼「**气泡消失再淡入**」；
       而用户口径是「**只有文字**该消失再淡入，气泡保持显示；气泡淡出**仅**由停手计时决定」。
       ★★**两个判据缺一不可**（2026-09-29 补第二条，用户口径「气泡消失后再次点击…随机内容要
       排除掉上一条」）：气泡一旦收干净（`THINKING_LIFE_MS` = 1.5+0.3+0.2 = **2s** 到点），
       再点就**必须是新一轮**（重新抽句），否则只是把旧那一句原样续上来 ⇒ 看起来像「重复显示」。
       ⇒ 而「一轮寿命 == 连点窗口（都是 2s）」本身就是用户口径「**气泡的显示时长与连点时
       一次内容显示时长一致**」的落地；两者对齐之后，气泡消失 ⇒ 距上次点击必然已超窗口。
    """

    def __init__(self, anchor_of=None, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        # 锚点由 `PetWindow` 提供（它才有 `bubble_anchor`）—— ★这样「与第一款气泡同一个贴合点」
        # 是**构造上就成立**的，而不是靠本文件再抄一遍 5/7 那套公式。
        self._anchor_of = anchor_of or (lambda side, face: (0, 0))
        # 内容池回调（`PetWindow` 注入）→ `[(kind, 标签, 数值), …]`；没注入 = 不画文字。
        self._content_of = None
        # 缩放比例回调（`PetWindow` 注入）→ 浮点 = 贴图显示宽 ÷ 原图宽（爱丽丝 0.5）；
        # 没注入 = 比例 1.0（保持基准画布，绝不 0）。
        self._scale_of = None
        self._frames = []                 # [(QPixmap, (dx, dy))]，与 `_ops` 一一对应
        self._ops = []                    # 各帧自己的不透明度（逐帧淡入）
        self._opacity = 1.0               # 整条气泡的不透明度（只管最后的整体淡出）
        # ★**文字自己**的不透明度（二十三改·二轮）：只被「文字淡入 / 连点换句」动。
        #   画的时候与 `_opacity` **相乘** ⇒ 淡出天然跟着气泡一起走，不用再排一段动画。
        self._text_op = 0.0
        self._side, self._face = SIDE_LEFT, FACE_DOWN
        self._sprite = None
        self._avail = QRect()
        self._scale = 1.0                 # 二十三改：等比缩放系数 = 贴图显示宽 ÷ 原图宽（爱丽丝 0.5）
        self._content = None              # 当前这一句 `(kind, 标签, 数值)`；`None` = 不画字
        self._mash_origin = None          # **上一次**单击的时刻（`time.monotonic()`）—— 判连点用的是「两次点击的间隔」
        self._in_anim = None
        self._out_anim = None
        self._text_anim = None
        self._flip_anim = None
        self._flip_delta = QPointF(0.0, 0.0)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(THINKING_HOLD_MS)
        self._hold_timer.timeout.connect(self._on_hold_done)
        # ★连点换句：**循环**定时器（从这一轮第一次单击起一直跑，点击不重排 —— 见类文档第 6 条）。
        #   气泡收掉之后它会在下一次 tick 自查并停表（`_on_switch_tick`），不会空转。
        self._switch_timer = QTimer(self)
        self._switch_timer.setInterval(THINKING_SWITCH_MS)
        self._switch_timer.timeout.connect(self._on_switch_tick)
        self.setFixedSize(THINKING_CANVAS[0], THINKING_CANVAS[1])
        self.hide()

    # ---- 素材 / 内容 ----
    def set_frames(self, pixmaps):
        """装三帧（**顺序 = 播放顺序**）。空列表 = 没有素材，之后 `play` 直接不显示。"""
        self._frames = []
        for i, pm in enumerate(pixmaps or ()):
            if pm is None or pm.isNull() or i >= len(THINKING_OFFSETS):
                continue
            self._frames.append((pm, THINKING_OFFSETS[i]))
        self._ops = [0.0] * len(self._frames)
        self.update()

    def set_content_provider(self, fn):
        """注入内容池回调（`PetWindow._thinking_content`）—— 返回 `[(kind, 标签, 数值), …]`。"""
        self._content_of = fn

    def set_scale_provider(self, fn):
        """注入缩放比例回调（`PetWindow._thinking_ratio`）—— 返回「贴图显示宽 ÷ 原图宽」。

        ★为什么用回调而不是直接传值：贴图会换角色、会在站姿/防遮挡态之间变形，比例是**变的**；
        而这个窗每帧都要用（`follow()` / `play()` 都要重算）⇒ 让它**每次来问**，别存快照。
        本窗**不** import `app.pet`（否则循环依赖），所以「怎么算」留在 `PetWindow` 里。
        """
        self._scale_of = fn

    def _roll_content(self):
        """从池子里抽**一句**（★**排除上一次那一句**）；没注入回调 / 池子空 / 回调出错 ⇒ `None`。

        ★★2026-09-29（用户口径）：把**当前这一句**（= 上一次显示的）当「这次别再来它」传进
        `pick_content(avoid=…)`。起因 —— 无 API 时第一类整类不进池子、只剩 2 条台词，
        纯均匀随机下**连点重复概率 50%**，用户报「出现重复显示的概率极大」。
        ★这条对**两个调用点都生效**（`show_bubble()` 新一轮 / `_on_switch_tick()` 连点换句）——
        用户只提了连点，但「新一轮也该换个花样」显然是同一个诉求，且只此一处逻辑。

        ⚠️★判据就用 `self._content`，**不另开字段**：`_stop_all()` 只清 `_ops` / `_text_op` /
        `_opacity`，**从不碰** `_content` ⇒ 连点链路上（`_patpat_stop()` → `_stop_all()`，
        见类文档第 6 条）它照样活着，正好就是「上一次显示的那一句」。
        """
        pool = []
        if self._content_of is not None:
            try:
                pool = list(self._content_of() or [])
            except Exception:  # noqa: BLE001
                # 内容池取数出错（比如余额线程正在写）最多让这一句不显示，不能把气泡带崩
                pool = []
        prev = self._content          # ★先抓住「上一次那一句」再覆盖 —— 它就是排除规则的唯一输入
        self._content = pick_content(pool, avoid=prev)

    def has_frames(self) -> bool:
        return bool(self._frames)

    def frame_rects(self):
        """三帧在当前朝向下该画在画布里的 `(x, y, w, h)`（冒烟测试用）。

        ⚠️ 这里算的是**镜像后**的位置（`thinking_frame_rect`），必须与 `paintEvent`
        里那把 `QTransform` 的结果一致 —— 测试会把两边对一遍。
        """
        sizes = [(pm.width(), pm.height()) for pm, _ in self._frames]
        return [thinking_frame_rect(i, self._side, self._face, sizes=sizes)
                for i in range(len(self._frames))]

    # ---- 朝向 / 位置 ----
    def _anchor(self, side, face):
        return self._anchor_of(side, face)

    def _target_pos(self):
        ax, ay = self._anchor(self._side, self._face)
        px, py = thinking_pos((ax, ay), self._side, self._face, scale=self._scale)
        return QPointF(px, py)

    def _move_to(self, pos):
        self.move(int(round(pos.x())), int(round(pos.y())))

    # ---- 缩放（二十三改）----
    def _scale_ratio(self):
        """向 `PetWindow` 要**当前**比例（贴图显示宽 ÷ 原图宽）；没注入 / 回调出错 ⇒ 1.0。"""
        if self._scale_of is None:
            return 1.0
        try:
            return float(self._scale_of())
        except Exception:  # noqa: BLE001
            # 拿不到比例最多让气泡按基准尺寸画，不能把整条链路带崩
            return 1.0

    def refresh_scale(self):
        """按注入的比例回调重算缩放（`play` / `_mash` / `show_bubble` / `follow` 都走它）。"""
        return self.set_sprite_scale(self._scale_ratio())

    def set_sprite_scale(self, ratio):
        """按「贴图显示宽 ÷ 原图宽」重定气泡大小（爱丽丝 150/300 ⇒ 0.5× → 124×114）。

        ⚠️ 只改窗口尺寸 + 落点 —— 三帧的落点、文字块位置**全都还是基准画布坐标**，
        缩放统一在 `paintEvent` 的 `scale(s, s)` 里做（各算一遍迟早会差 1px）。
        """
        s = thinking_scale(ratio)
        if abs(s - self._scale) < 1e-9:
            return False
        self._scale = s
        self.setFixedSize(*thinking_canvas_size(s))
        if self._sprite is not None:
            self._move_to(self._target_pos())
        self.update()
        return True

    def want_orientation(self):
        """按当前贴图 / 可用屏幕空间算**想要**的朝向（迟滞要拿当前朝向做比较）。

        ⚠️ 两个判据都拿**「左 + 面朝下」那个锚点**去问（与 `bubble_face` 同口径）：
        问的永远是「如果朝左 / 朝下，那边够不够」，而不是拿当前朝向的锚点去问。
        ⚠️ 判据里的「需要的空间」是**缩放后**的尾尖宽高（气泡变小了、要的地方也小）。
        """
        if self._sprite is None or self._avail.isNull():
            return (self._side, self._face)
        ax, ay = self._anchor(SIDE_LEFT, FACE_DOWN)
        side = thinking_side(self._avail, ax, self._side, scale=self._scale)
        face = thinking_face(self._avail, ay, self._face, scale=self._scale)
        return (side, face)

    def _apply_orientation(self, side, face):
        """换朝向：只记状态（画布尺寸不变，镜像在 `paintEvent` 里做）。"""
        self._side, self._face = side, face
        self.update()

    def _start_flip(self, side, face):
        """翻转 = **平移**（`THINKING_FLIP_MS`）：立即换朝向，位置从旧处插值到新处。

        与 `_PetBubble._start_flip` 同款：偏移量按「当前位置 − 新朝向的 ideal 位置」算，
        动画每帧把 ideal 重算一遍，所以动画期间继续拖贴图也不会脱节，
        也不会重放淡入 / 闪一下。
        """
        self._stop_flip()
        old = QPointF(self.pos())
        self._apply_orientation(side, face)
        self._flip_delta = old - self._target_pos()
        self._move_to(self._target_pos() + self._flip_delta)
        self._flip_anim = self._run_anim(0.0, 1.0, THINKING_FLIP_MS, QEasingCurve.OutCubic,
                                         self._on_flip_value, self._on_flip_done)

    def _on_flip_value(self, p):
        self._move_to(self._target_pos() + self._flip_delta * (1.0 - float(p)))

    def _on_flip_done(self):
        self._flip_anim = None
        self._move_to(self._target_pos())

    def _stop_flip(self):
        if self._flip_anim is not None:
            self._flip_anim.stop()
            self._flip_anim = None
            self._flip_delta = QPointF(0.0, 0.0)

    # ---- 对外 ----
    def play(self, pixmaps, sprite, avail):
        """单击入口：**重新播一轮**还是**连点续命**，由「**距上一次单击**多久 ＋ **气泡还在不在**」决定。

        - 距上一次单击 ≤ `THINKING_MASH_MS`（**2026-09-22 起定 2s**，原先按一轮寿命算得 1500ms）
          **且气泡仍显示着** ⇒ **连点**（用户口径「若出现连点…每两秒随机切换内容」）：
          不重装三帧、不重放淡入，见 `_mash`；
        - 否则 ⇒ **新一轮**：重装三帧 → 抽一句内容 → 从头淡入。

        ★是「距**上一次**」而不是「距这一轮**第一次**」——`_mash_origin` 在**每一次**点击时都续期
        （见下面那行 `self._mash_origin = now`）。用户口径「气泡淡出的判断条件**仅为**鼠标停止
        点击后的计时」⇒ 只要点击间隔还在窗口内，气泡就一直保持显示，换句时**只有文字**在动。

        ★★`is_shown()` 那一条是 **2026-09-29 补的**：「**气泡已经收掉了** ⇒ 这一下不算连点」。
        起因（用户原话）：

        > 气泡消失后再次点击也和连点时一样，随机内容要排除掉上一条显示过的。

        ⚠️ 光有「距上次点击 ≤ 2s」**不够**：气泡收干净的时刻是 **1.5s**（新一轮：300+1000+200）、
        或 **1.7s**（连点续命后：`_hold_timer` 1.5s + 淡出 200ms），而连点窗口要到 **2s** 才满
        ⇒ 那 **0.3~0.5s** 里点下去，按时间仍算连点 ⇒ 走 `_mash()` ⇒ **不重新抽句**、三帧直接置全亮
        ⇒ 用户看到「**同一条内容原样又冒出来**」。真机实测（改前）：连点两次**抽签 `1 → 1`、
        内容 `甲 → 甲`**。
        ★反向不受影响：气泡**还显示着**时点击照样只算连点（不换句、不重播三帧）—— 行为层有断言。
        ⚠️ 早先这里写着「判据**不许**看 `isVisible()` —— 单击链路上 `_patpat_play()` 会先把上一轮
        收掉」。**那条理由在二十三改之后就失效了**：`_patpat_stop()` 已不再收思考气泡
        （见 §20.13.5），连点期间气泡**一直是可见的** ⇒ 可见性完全能当判据用。
        """
        now = time.monotonic()
        mash = (self._mash_origin is not None
                and (now - self._mash_origin) * 1000.0 <= THINKING_MASH_MS
                and self.has_frames()
                # ★★气泡已经收掉 ⇒ 算**新一轮**（重新抽句、排除上一条），不是续命。
                and self.is_shown())
        # ★★判据是「**距上一次点击**」多久 ⇒ **每一次**点击（连点也好、新一轮也好）都要把原点
        #   推到当下。★只在「新一轮」分支里更新是**错的**：那样连点累计超过 `THINKING_MASH_MS`
        #   之后的那一下就会掉进「新一轮」⇒ `show_bubble()` ⇒ `_ops` 归零 + 三帧重新 0→1 淡入
        #   ⇒ 肉眼「**气泡消失再淡入**」（用户报的就是这个，节奏约 2s 所以容易被误当成换句所致
        #   —— 其实换句只动 `_text_op`，一个字都不碰气泡）。
        #   用户口径：「只需文字消失再淡入，**气泡保持显示状态**；气泡淡出的判断条件**仅为鼠标
        #   停止点击后的计时**」⇒ 只要两次点击的间隔还在窗口内，就一直算连点、气泡不重播。
        self._mash_origin = now
        if mash:
            return self._mash(sprite, avail)
        self.set_frames(pixmaps)
        return self.show_bubble(sprite, avail)

    def _mash(self, sprite, avail):
        """连点续命：**不重放三帧淡入**、也**不碰**换句定时器（见类文档第 6 条）。

        帧直接置成全亮再显示 —— 这一步是给「点击落在**淡入 / 淡出**半途」那种情形兜底的
        （淡入里点：不置全亮就会看见一次多余的淡入；淡出里点：不置全亮会先暗一下再亮）。
        走到这里时气泡**一定是可见的**（`play()` 的 `is_shown()` 判据），所以不必担心「窗口没显示」。

        ⚠️★**必须把在途的淡入 / 淡出都掐掉**（★淡出这一条是 2026-09-29 补的）：
        - 留着**三帧淡入**：它每帧都写 `self._ops`，16ms 后会把刚置好的全亮又打回半亮
          （连点在淡入那 300ms 之内发生时肉眼就是「闪一下」）；
        - 留着**整体淡出**：它的收尾 `_on_out_done()` 到点会把 `_ops` 归零 + `hide()` ⇒
          **点完反而没了**（它同时还会掐掉文字、清掉停留计时的意义）。真机实测「淡出中点击」正是这个现象。
        ★掐掉之后 `_on_in_done` 就不会来了 ⇒ 文字的淡入要**在这里补上**（帧已经全亮，
        正是用户口径「气泡完全显示后」那个时点）。
        """
        if not self._frames:
            return False
        self._sprite = QRect(sprite)
        self._avail = QRect(avail)
        self._stop_flip()
        want = self.want_orientation()
        self._side, self._face = want
        self.refresh_scale()
        if self._in_anim is not None:
            self._in_anim.stop()
            self._in_anim = None
        if self._out_anim is not None:      # ★2026-09-29：淡出里点一下 ⇒ 也得掐掉，否则点完接着淡没
            self._out_anim.stop()
            self._out_anim = None
        self._ops = [1.0] * len(self._frames)
        self._opacity = 1.0
        # ★只有还没亮起来的文字才补淡入 —— 已经全亮时不碰它（否则连点会把文字反复打回 0）
        if self._text_op < 1.0:
            self._fade_text_in()
        self._move_to(self._target_pos())
        if not self.isVisible():
            self.show()
            self.raise_()
        self._hold_timer.start(THINKING_HOLD_MS)   # 停手 1s 后照常收（用户口径「回到普通 1s 停留」）
        self.update()
        return True

    def show_bubble(self, sprite, avail):
        """叫出思考气泡：**重置**一轮（重新淡入 + 重新抽一句内容 + 换句节拍重新起表）。"""
        self._sprite = QRect(sprite)
        self._avail = QRect(avail)
        if not self._frames:
            return False
        self._stop_all()
        # ★先定缩放再算朝向/落点：让位判据用的就是缩放后的尾尖宽高。
        self._scale = thinking_scale(self._scale_ratio())
        self.setFixedSize(*thinking_canvas_size(self._scale))
        a0 = self._anchor(SIDE_LEFT, FACE_DOWN)
        side = thinking_side(self._avail, a0[0], SIDE_LEFT, scale=self._scale)
        face = thinking_face(self._avail, a0[1], FACE_DOWN, scale=self._scale)
        self._apply_orientation(side, face)
        self._move_to(self._target_pos())
        self._ops = [0.0] * len(self._frames)
        self._opacity = 1.0
        self._roll_content()          # 每次单击随机抽一句
        self._switch_timer.start()    # ★新一轮 → 节拍重新起表（之后连点不会再碰它）
        self.update()
        self.show()
        self.raise_()
        self._in_anim = self._run_anim(0.0, 1.0, THINKING_IN_TOTAL_MS, QEasingCurve.Linear,
                                       self._on_in_value, self._on_in_done)
        return True

    def follow(self, sprite, avail):
        """贴图挪了：跟着走（顺带按新尺寸重定缩放）；空间不够就翻到另一侧（平移动画）。"""
        self._sprite = QRect(sprite)
        self._avail = QRect(avail)
        if not self.isVisible():
            return
        # ★换角色 / 站姿↔防遮挡态都会改比例 ⇒ 这里每次都重问一次，气泡才会跟着「缩」。
        self.refresh_scale()
        want = self.want_orientation()
        if want != (self._side, self._face):
            self._start_flip(*want)
        elif self._flip_anim is None:
            self._move_to(self._target_pos())

    def hide_now(self):
        """立刻收掉（关模式 / 换角色 / 关窗 / 进防遮挡都走这一条）。"""
        self._stop_all()
        self.hide()

    def is_shown(self) -> bool:
        return self.isVisible()

    # ---- 时序 ----
    def _stop_all(self):
        """把在途的动画（淡入 / 淡出 / 文字淡入 / 平移）与停留计时一起掐掉（**不**改 `hide`）。

        ⚠️★**不掐换句定时器**：它是「按时间走」的那条 —— 连点时 `_patpat_stop()` 会经过这里，
        顺手停掉就等于「每次点击都重置节拍」，正好违背用户口径。它自己会在气泡收掉后的
        下一次 tick 停表（`_on_switch_tick`）。
        """
        for anim in (self._in_anim, self._out_anim):
            if anim is not None:
                anim.stop()
        self._in_anim = None
        self._out_anim = None
        self._hold_timer.stop()
        self._stop_flip()
        self._stop_text_anim()
        self._ops = [0.0] * len(self._frames)
        self._opacity = 1.0
        # 文字也归零：三帧都还没亮，字不该先露出来（`_on_in_done` 才会把它淡起来）。
        self._text_op = 0.0

    def _on_switch_tick(self):
        """连点换句：**只按时间**推进 —— 与期间点了多少次完全无关（用户口径）。

        ★用户口径（二十三改·二轮）「连点超过两秒（限制的文字替换时间）时的文字切换也要加入
        效果，替换前的文字**直接消失**，替换后的文字 100ms 淡入（这 100ms **也算入 2s 的文字
        替换时间**）」⇒ 旧字瞬灭 + 新字 100ms 淡入，且**换句定时器周期仍是整 `THINKING_SWITCH_MS`**
        （不因这 100ms 顺延 —— 这 100ms 就落在下一个 2s 区间里）。
        """
        if not self.isVisible():
            self._switch_timer.stop()      # 气泡已经收了 → 自己停表，别空转
            return
        self._stop_text_anim()
        self._text_op = 0.0                # 替换前的文字**直接消失**
        self._roll_content()
        self._fade_text_in()               # 替换后的文字 100ms 淡入

    def _run_anim(self, start, end, ms, curve, on_value, on_done):
        a = QVariantAnimation(self)
        a.setStartValue(float(start))
        a.setEndValue(float(end))
        a.setDuration(int(ms))
        a.setEasingCurve(curve)
        a.valueChanged.connect(lambda v: on_value(float(v)))
        a.finished.connect(on_done)
        a.start()
        return a

    def _on_in_value(self, p):
        self._ops = [thinking_frame_opacity(p, i) for i in range(len(self._frames))]
        self.update()

    def _on_in_done(self):
        """三帧**全亮** —— 用户口径的「气泡完全显示」这个时点：文字立刻开始 100ms 淡入。"""
        self._in_anim = None
        self._ops = [1.0] * len(self._frames)
        self._fade_text_in()
        self.update()
        self._hold_timer.start(THINKING_HOLD_MS)

    def _on_hold_done(self):
        self._out_anim = self._run_anim(1.0, 0.0, THINKING_OUT_MS, QEasingCurve.OutCubic,
                                        self._on_out_value, self._on_out_done)

    def _on_out_value(self, p):
        self._opacity = float(p)
        self.update()

    def _on_out_done(self):
        self._out_anim = None
        self._opacity = 1.0
        self._ops = [0.0] * len(self._frames)
        self._stop_text_anim()
        self._text_op = 0.0
        self.hide()

    # ---- 文字的不透明度（二十三改·二轮）----
    def _fade_text_in(self):
        """文字 100ms 淡入（0 → 1）。

        ★**只淡入、不单独淡出**：淡出直接靠 `_paint_content` 里那句
        `_opacity × _text_op` —— 气泡整体淡出时文字自然跟着一起淡（用户口径「淡出则与气泡
        一起淡出」），不用再排第二段动画。
        ★每次进来都**先归零**：连点换句时「替换前的文字直接消失」就是这一步。
        """
        self._stop_text_anim()
        self._text_op = 0.0
        self._text_anim = self._run_anim(0.0, 1.0, THINKING_TEXT_FADE_MS, QEasingCurve.OutCubic,
                                         self._set_text_op, self._on_text_in_done)
        self.update()

    def _set_text_op(self, v):
        self._text_op = max(0.0, min(1.0, float(v)))
        self.update()

    def _stop_text_anim(self):
        if self._text_anim is not None:
            self._text_anim.stop()
            self._text_anim = None

    def _on_text_in_done(self):
        self._text_anim = None
        self._text_op = 1.0
        self.update()

    # ---- 探针（冒烟测试用）----
    def side(self):
        return self._side

    def face(self):
        return self._face

    def opacity(self) -> float:
        """整条气泡的不透明度（只有最后的整体淡出会动它）。"""
        return float(self._opacity)

    def text_opacity(self) -> float:
        """**文字自己**的不透明度（文字淡入 / 连点换句看这个；0 = 字还看不见）。"""
        return float(self._text_op)

    def text_fading(self) -> bool:
        """文字的淡入动画此刻在不在跑（探针）。"""
        return self._text_anim is not None

    def frame_opacities(self):
        """各帧自己的不透明度（逐帧淡入看这个）。"""
        return list(self._ops)

    def scale(self) -> float:
        """当前等比缩放系数 = 贴图显示宽 ÷ 原图宽（爱丽丝 0.5）。"""
        return float(self._scale)

    def content(self):
        """当前这句内容 `(kind, 标签, 数值)`；没抽到 / 不显示文字 ⇒ `None`。"""
        return self._content

    def switch_running(self) -> bool:
        """连点换句定时器此刻在不在跑（探针）。"""
        return bool(self._switch_timer.isActive())

    def frame_rects_in_window(self):
        """三帧在**窗口坐标**里该占的 `(x, y, w, h)`（含缩放，冒烟测试对 `paintEvent` 用）。"""
        s = float(self._scale) or 1.0
        return [(r[0] * s, r[1] * s, r[2] * s, r[3] * s) for r in self.frame_rects()]

    # ---- 画 ----
    def paintEvent(self, e):  # noqa: N802 (Qt 命名)
        if not self._frames:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        s = float(self._scale) or 1.0
        p.save()
        # ★先按 scale 放大整个坐标系：下面三帧/文字块用的全是**基准画布**坐标，
        #   这样缩放只有一处真值（`self._scale`），不必每处各乘一遍。
        p.scale(s, s)
        # ★**整张画布镜像**：翻到右侧 → 左右翻；翻到下方 → 上下翻。
        #   于是各帧的落点也一起反过去了（`thinking_frame_rect` 算的就是这个结果）。
        # ⚠️ 镜像轴用 `窗口宽 / s`（= 基准画布宽），不能用 `self.width()` —— 那已经是缩放后的像素。
        if self._side == SIDE_RIGHT:
            p.translate(self.width() / s, 0)
            p.scale(-1.0, 1.0)
        if self._face == FACE_UP:
            p.translate(0, self.height() / s)
            p.scale(1.0, -1.0)
        for i, (pm, (dx, dy)) in enumerate(self._frames):
            op = float(self._ops[i]) * float(self._opacity)
            if op <= 0.0:
                continue
            p.setOpacity(op)
            p.drawPixmap(dx, dy, pm)
        p.restore()
        # ★文字**不镜像**：位置跟着镜像（`thinking_text_rect` 同一套 `p → 尺寸 − p`），
        #   但字本身照常正向画 —— 所以必须画在 `restore()` 之后、用**窗口坐标**。
        if self._content is not None and self._opacity > 0.0 and self._text_op > 0.0:
            self._paint_content(p, s)
        p.end()

    def _paint_content(self, p, s):
        """画这一句内容（不镜像）：标签 + 数值两行；台词类只有一行。

        ★不透明度 = `_opacity`（整条气泡，管淡出）× `_text_op`（文字自己，管淡入）——
        乘法就是用户口径「淡出与气泡一起、淡入自己来」的全部实现，不需要第二段淡出动画。
        """
        kind, label, value = self._content
        x, y, w, h = thinking_text_rect(self._side, self._face)
        box = QRectF(x * s, y * s, w * s, h * s)
        p.save()
        p.setOpacity(float(self._opacity) * float(self._text_op))
        f_val = QFont(THINKING_TEXT_FONT)
        f_val.setPixelSize(max(1, int(round(THINKING_VALUE_PX * s))))
        if not value:
            # 台词（第二类）：一行，用大字号居中
            p.setFont(f_val)
            p.setPen(QColor(THINKING_VALUE_COLOR))
            p.drawText(box, Qt.AlignHCenter | Qt.AlignVCenter | Qt.TextWordWrap, label)
            p.restore()
            return
        f_lab = QFont(THINKING_TEXT_FONT)
        f_lab.setPixelSize(max(1, int(round(THINKING_LABEL_PX * s))))
        fm_lab = QFontMetrics(f_lab)
        fm_val = QFontMetrics(f_val)
        gap = THINKING_LINE_GAP * s
        lh, vh = fm_lab.height(), fm_val.height()
        top = box.y() + (box.height() - (lh + gap + vh)) / 2.0
        p.setFont(f_lab)
        p.setPen(QColor(THINKING_LABEL_COLOR))
        p.drawText(QRectF(box.x(), top, box.width(), lh),
                   Qt.AlignHCenter | Qt.AlignVCenter, label)
        p.setFont(f_val)
        p.setPen(QColor(THINKING_VALUE_COLOR))
        p.drawText(QRectF(box.x(), top + lh + gap, box.width(), vh),
                   Qt.AlignHCenter | Qt.AlignVCenter, value)
        p.restore()
