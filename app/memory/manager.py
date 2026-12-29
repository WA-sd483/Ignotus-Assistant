"""运行期编排：把纯函数接到对话生命周期上（方案 §4.7、§7 的静默风险）。

职责：
- ``prepare``：每轮真实用户消息发送前 —— 人设要求检测 / 纠正即时入库 / 熔断检查 /
  检索并返回注入块；同时记下「这一轮选了哪些条目」等回复出来结算。
- ``finish_reply``：回复完成后 —— 强 / 弱命中结算、出界检测与熔断、记一轮对话；
  每 ``extraction_every`` 轮把攒下的对话异步交给模型抽取。
- ``consolidate``：睡下 / 空闲 10 分钟 / 退出时 —— 抽取剩余对话 → 超预算则合并（带护栏）
  → 状态迁移（活跃 / 沉睡 / 遗忘归档）。
- 后台线程里的任何异常**只记日志**，绝不向主流程抛出；跨线程交给界面只走字符串通知。

后台行为可关闭（``background=False``）便于离线测试；``complete`` 可注入桩（默认走
``app.ai.aux_complete``：该角色当前 API、不加 temperature、关闭思考模式）。
"""
from __future__ import annotations

import datetime as _dt
import threading

from ..config import current_api_name, get_current_api
from ..logging_setup import get_logger
from . import curate, graph as graphmod, guard, inject, knowledge, model, organize, recall, snapshot, store
from .scan import scan_memory_text

LOG = get_logger("memory.manager")

DEFAULT_EXTRACT_EVERY = 6          # 每 6 轮触发一次抽取（§4.7 ①）
MAX_PENDING_TURNS = 60             # 抽取失败时待处理对话的回滚上限，防止无限堆积
IDLE_CONSOLIDATE_MS = 10 * 60 * 1000  # 空闲 10 分钟以上触发巩固（§4.7 ③）


class MemoryManager:
    """一个进程一份；状态按 ``role_key`` 隔离（文件也按角色分目录）。"""

    def __init__(self, cfg: dict, *, notify=None, complete=None,
                 background: bool = True,
                 extraction_every: int = DEFAULT_EXTRACT_EVERY,
                 merge_budget: int | None = None, clock=None):
        self.cfg = cfg
        self._notify = notify or (lambda _text: None)
        self._complete_override = complete
        self.background = bool(background)
        self.extraction_every = max(1, int(extraction_every))
        self.merge_budget = int(merge_budget or curate.STORE_CHAR_BUDGET)
        self._clock = clock or _dt.datetime.now
        self._lock = threading.RLock()
        self._pending: dict[str, list[dict]] = {}
        self._rounds: dict[str, int] = {}
        self._selection: dict[str, dict] = {}
        self._last_injection: dict[str, dict] = {}   # 上一轮注入清单（再巩固窗口用，方案 §6.5/§9.4）
        self._turn_seq = 0
        self._extracting: set[str] = set()
        self._organizing: set[str] = set()
        self._threads: list[threading.Thread] = []

    # ---- 配置 / 小工具 ----

    def _now(self, now=None):
        return now if now is not None else self._clock()

    def _general(self, key: str, default):
        general = self.cfg.get("general")
        if not isinstance(general, dict):
            return default
        return general.get(key, default)

    @property
    def enabled(self) -> bool:
        return bool(self._general("memory_enabled", True))

    @property
    def max_items(self) -> int:
        try:
            return max(1, int(self._general("memory_inject_max", 4)))
        except (TypeError, ValueError):
            return 4

    @property
    def char_budget(self) -> int:
        try:
            return max(20, int(self._general("memory_char_budget", 300)))
        except (TypeError, ValueError):
            return 300

    @property
    def learning_enabled(self) -> bool:
        """整理 / 学习 / 练习子开关（`memory_enabled=False` 时无条件不跑）。"""
        return bool(self.enabled and self._general("memory_learning_enabled", True) is True)

    @property
    def learn_inject_max(self) -> int:
        try:
            return max(0, min(4, int(self._general("memory_learn_inject_max", 2))))
        except (TypeError, ValueError):
            return 2

    @property
    def learn_char_budget(self) -> int:
        try:
            return max(80, min(400, int(self._general("memory_learn_char_budget", 160))))
        except (TypeError, ValueError):
            return 160

    def _role_name(self, role_key: str, role_name: str = "") -> str:
        if role_name:
            return str(role_name)
        roles = self.cfg.get("roles")
        if isinstance(roles, dict) and isinstance(roles.get(role_key), dict):
            return str(roles[role_key].get("name") or role_key)
        return str(role_key)

    def _emit(self, text: str) -> None:
        """发给界面的提示（串）。回调异常只记日志。"""
        if not text:
            return
        try:
            self._notify(str(text))
        except Exception:  # noqa: BLE001
            LOG.debug("记忆提示回调异常已忽略", exc_info=True)

    def _role_still_current(self, role_key: str, api_name: str) -> bool:
        """在途请求返回时核对：角色 / 该角色的当前 API 都没被换走才采纳。"""
        try:
            cur = str(self.cfg.get("current_role") or "")
            return ((not cur or cur == str(role_key))
                    and current_api_name(self.cfg, role_key) == api_name)
        except Exception:  # noqa: BLE001
            LOG.debug("核对角色 / API 失败", exc_info=True)
            return False

    def _has_api(self, role_key: str) -> bool:
        try:
            api = get_current_api(self.cfg, role_key)
            return bool(api and api.get("api_key"))
        except Exception:  # noqa: BLE001
            return False

    def _complete_for(self, role_key: str):
        if self._complete_override is not None:
            return self._complete_override

        def call(messages):
            from .. import ai
            api = get_current_api(self.cfg, role_key)
            if not api or not api.get("api_key"):
                raise RuntimeError("当前角色没有可用的 API")
            return ai.aux_complete(api, messages)

        return call

    # ---- ① 发送前：人设要求 / 纠正 / 检索 ----

    def prepare(self, role_key: str, role_name: str, user_text: str,
                *, now=None, is_user: bool = True) -> str:
        """一轮开始前调用，返回要插入的注入块（空串 = 不注入）。"""
        with self._lock:
            self._selection[role_key] = {"active": False, "ids": [], "seq": 0}
        if not self.enabled or not is_user:
            return ""
        text = str(user_text or "").strip()
        if not text:
            return ""
        # 记忆目录不可写时整体跳过（只在日志留一条简短警告，不抛异常、不刷 traceback）。
        if not store.ensure_ready(role_key):
            return ""
        now = self._now(now)
        role_name = self._role_name(role_key, role_name)
        correction_entry = None
        # 第一道关卡：涉及人设的话不入库 + 界面提示
        if curate.is_persona_request(text):
            LOG.info("涉及人设的要求不入库（role=%s）：%r", role_key, text[:80])
            self._emit(curate._PERSONA_HINT)
        else:
            level = curate.classify_correction(text)
            if level in ("strong", "weak"):
                entry = curate.make_correction_entry(text, now)
                if entry is not None:
                    try:
                        added = store.append_entries(role_key, [entry])
                    except Exception:  # noqa: BLE001
                        LOG.warning("纠正入库失败（不影响回复）", exc_info=True)
                        added = 0
                    if added:
                        LOG.info("纠正即时入库（role=%s, level=%s）：%r",
                                 role_key, level, entry.text[:60])
                        correction_entry = entry
                        self._mark_dirty(role_key, [entry.id])
        # 熔断中 → 不注入（状态文件每个角色一份）
        try:
            if store.load_state(role_key).get("disabled"):
                return ""
        except Exception:  # noqa: BLE001
            LOG.warning("读取记忆状态失败，按不注入处理", exc_info=True)
            return ""
        # 再巩固窗口（2026-12-19，整理方案 §6.5 / §9.4）：短肯定 → 调确信度；纠正 → 定向取代
        if self.learning_enabled:
            try:
                self._reconsolidate(role_key, text, correction_entry, now)
            except Exception:  # noqa: BLE001
                LOG.warning("再巩固处理失败（不影响本轮回复）", exc_info=True)
        try:
            with store.locked(role_key):
                today = model.today_str(now)
                learning = store.load_learning(role_key)
                sup_ids = set(learning.get("superseded") or {})
                entries = store.load_entries(role_key, today=today)
                cards = store.load_cards(role_key, today=today)
                graph = graphmod.load_graph(role_key)
                with self._lock:
                    self._turn_seq += 1
                    seq = self._turn_seq
                result = inject.retrieve(
                    entries, text, now, turn_seq=seq,
                    max_items=self.max_items, char_budget=self.char_budget,
                    exclude_ids=sup_ids)
                if result["changed"]:
                    store.save_entries(role_key, entries)
                kresult = {"block": "", "selected": []}
                if self.learning_enabled and self.learn_inject_max > 0:
                    kresult = inject.retrieve_knowledge(
                        cards, text, now, graph=graph,
                        seed_ids=[item["id"] for item in result["selected"]],
                        max_items=self.learn_inject_max,
                        char_budget=self.learn_char_budget, exclude_ids=sup_ids)
        except Exception:  # noqa: BLE001
            LOG.warning("记忆检索失败（本轮不注入，不影响回复）", exc_info=True)
            return ""
        block = result["block"]
        kblock = kresult.get("block") or ""
        if kblock:
            block = (block + "\n\n" + kblock) if block else kblock
        card_ids = [item["id"] for item in kresult.get("selected") or []]
        with self._lock:
            self._selection[role_key] = {
                "active": True,
                "ids": [item["id"] for item in result["selected"]],
                "card_ids": card_ids,
                "seq": seq,
                "user": text,
                "now": now,
            }
        if result["woken_ids"]:
            LOG.info("沉睡记忆被关键词唤醒（role=%s）：%s",
                     role_key, ",".join(result["woken_ids"]))
        return block

    def remember_instruction(self, role_key: str, role_name: str, text: str,
                             *, now=None) -> bool:
        """★2026-12-26（v0.12.1）：对话学会 / 改记口令（或自建功能）时同步写一条规范记忆。

        不依赖模型抽取（抽取常返回空数组，教学轮被标记拦截时也没有正常回复结算）：
        代码直接把这句话落进 `memory.md`（promise，带 dirty 标记等后续整理）。
        任何失败只记日志、返回 False，不影响口令已经落账本。
        """
        if not self.enabled:
            return False
        t = str(text or "").strip()
        if not t:
            return False
        if len(t) > curate.MAX_ENTRY_CHARS:
            t = t[:curate.MAX_ENTRY_CHARS - 1] + "…"
        try:
            if curate.is_persona_request(t) or not scan_memory_text(t).ok:
                return False
            if not store.ensure_ready(role_key):
                return False
            now = self._now(now)
            today = model.today_str(now)
            entry = curate.model_entry(t, "promise", t[:40], today)
            added = store.append_entries(role_key, [entry])
            if added:
                self._mark_dirty(role_key, [entry.id])
            return bool(added)
        except Exception:  # noqa: BLE001
            LOG.warning("学习结果写入记忆失败（已忽略）", exc_info=True)
            return False

    # ---- ①·补 再巩固 / 脏标记（2026-12-19）----

    def _mark_dirty(self, role_key: str, ids) -> None:
        """把新增 / 被更正 / 被取代的 id 记进 learning.json 的 dirty_ids。"""
        ids = [str(i) for i in (ids or ()) if str(i)]
        if not ids:
            return
        try:
            with store.locked(role_key):
                learning = store.load_learning(role_key)
                dirty = list(learning.get("dirty_ids") or [])
                for i in ids:
                    if i not in dirty:
                        dirty.append(i)
                learning["dirty_ids"] = dirty[-300:]
                store.save_learning(role_key, learning)
        except Exception:  # noqa: BLE001
            LOG.warning("标记待整理失败（已忽略）", exc_info=True)

    def _reconsolidate(self, role_key: str, text: str, correction_entry, now) -> None:
        """回忆后的再巩固窗口：短肯定 → ``confirmed+1, cf+0.03``；纠正 → 定向取代。

        全部只改旁路文件（``learning.json`` / ``knowledge.md`` / ``links.json``），不删任何原文。
        """
        with self._lock:
            last = dict(self._last_injection.get(role_key) or {})
        if not last and correction_entry is None:
            return
        today = model.today_str(now)
        with store.locked(role_key):
            learning = store.load_learning(role_key)
            cards = store.load_cards(role_key, today=today)
            graph = graphmod.load_graph(role_key)
            changed_cards = False
            changed_learning = False
            if correction_entry is not None:
                entries = store.load_entries(role_key, today=today)
                forgotten = store.load_entries(role_key, kind="forgotten", today=today)
                all_entries = {e.id: e for e in entries + forgotten}
                cards_by_id = {c.id: c for c in cards}
                # `finish_reply` 落的是 `memory_ids`；兼容旧键 `ids`
                last_mem_ids = list(last.get("memory_ids") or last.get("ids") or ())
                last_card_ids = list(last.get("card_ids") or ())
                last_ids = set(last_mem_ids) | set(last_card_ids)
                candidates = []
                for mid in last_mem_ids:
                    if mid in all_entries:
                        candidates.append(all_entries[mid])
                for cid in last_card_ids:
                    if cid in cards_by_id:
                        candidates.append(cards_by_id[cid])
                if not candidates:
                    # 没有上一轮注入清单：退回全部活跃条目（下面只认「明确点名」）
                    candidates = list(entries)
                ctext = curate.correction_text(text)
                target = curate.find_correction_target(ctext, candidates, last_ids=last_ids)
                if target:
                    learning.setdefault("superseded", {})[target] = correction_entry.id
                    graphmod.add_edge(graph, target, correction_entry.id,
                                      "superseded_by", 0.95, by="program")
                    for c in cards:
                        if c.id == target:
                            c.status = knowledge.STATUS_RETIRED
                            changed_cards = True
                        elif target in c.evidence and c.status == knowledge.STATUS_ACTIVE:
                            c.status = knowledge.STATUS_CONTESTED
                            learning.setdefault("cards", {}).setdefault(c.id, {})["needs_review"] = True
                            changed_cards = True
                    dirty = list(learning.get("dirty_ids") or [])
                    for did in (target, correction_entry.id):
                        if did and did not in dirty:
                            dirty.append(did)
                    learning["dirty_ids"] = dirty[-300:]
                    changed_learning = True
                    LOG.info("纠正定向取代（role=%s）：旧=%s → 新=%s",
                             role_key, target, correction_entry.id)
                else:
                    # 找不到目标：不猜，只入 correction + 一条疑问
                    qtext = ("老师纠正过：" + ctext[:60] + "，但不确定说的是哪件旧事")[:knowledge.CARD_MAX_CHARS]
                    if scan_memory_text(qtext).ok and knowledge.validate_card_text(qtext)[0]:
                        taken = {c.id for c in cards}
                        cid = knowledge.new_card_id(qtext, role_key, today, 0)
                        if cid not in taken:
                            cards.append(knowledge.KnowledgeCard(
                                text=qtext, kind="question", id=cid, created=today, reviewed=today,
                                cf=0.0, status=knowledge.STATUS_ACTIVE,
                                evidence=[correction_entry.id], tags=[], gist=""))
                            graphmod.sync_node(graph, cid, src="i")
                            graphmod.add_edge(graph, cid, correction_entry.id,
                                              "derived_from", 0.95, by="program")
                            changed_cards = True
                            LOG.info("纠正未找到目标 ⇒ 只记一条疑问（role=%s）", role_key)
                if changed_cards:
                    store.save_cards(role_key, cards)
                    graphmod.save_graph(role_key, graph)
                if changed_learning or changed_cards:
                    store.save_learning(role_key, learning)
                return
            if curate.is_confirmation(text):
                card_ids = [cid for cid in (last.get("card_ids") or ())]
                if not card_ids:
                    return
                cards_by_id = {c.id: c for c in cards}
                for cid in card_ids:
                    c = cards_by_id.get(cid)
                    if c is None or c.status != knowledge.STATUS_ACTIVE:
                        continue
                    st = learning.setdefault("cards", {}).setdefault(cid, {})
                    if not isinstance(st, dict):
                        continue
                    st["confirmed"] = int(st.get("confirmed") or 0) + 1
                    changed_learning = True
                    if c.kind in ("question", "hypothesis"):
                        continue
                    cap = float(knowledge.MAX_CF.get(c.kind, 0.85))
                    c.cf = round(min(cap, float(c.cf or 0.0) + 0.03), 2)
                    changed_cards = True
                if changed_cards:
                    store.save_cards(role_key, cards)
                    LOG.info("再巩固：用户确认上一轮理解（role=%s，注入卡 %d 张）",
                             role_key, len(card_ids))
                if changed_learning:
                    store.save_learning(role_key, learning)

    # ---- ② 回复完成后：结算 / 出界检测 / 记对话 ----

    def finish_reply(self, role_key: str, role_name: str, zh: str, *, now=None,
                     record: str = "") -> dict:
        """回复完成后调用（主线程）。只处理 ``prepare`` 标记过的真实用户轮次。

        ``record``（2026-12-18，手部操作方案 §9）：这一轮帮忙操作电脑的记录，
        会和用户的话 / 角色的回答一起交给记忆整理（不另记日志）。
        """
        with self._lock:
            sel = self._selection.pop(role_key, None)
        if not sel or not sel.get("active"):
            return {"handled": False}
        now = self._now(now or sel.get("now"))
        role_name = self._role_name(role_key, role_name)
        today = model.today_str(now)
        selected_ids = list(sel.get("ids") or [])
        card_ids = list(sel.get("card_ids") or [])
        had_memory = bool(selected_ids or card_ids)
        out = {"handled": True, "strong": [], "weak": [], "guard": None, "cards_used": []}
        try:
            with store.locked(role_key):
                entries = store.load_entries(role_key, today=today)
                if selected_ids:
                    hits = inject.finalize_hits(entries, selected_ids, zh, now)
                    out["strong"] = hits["strong"]
                    out["weak"] = hits["weak"]
                    store.save_entries(role_key, entries)
                if card_ids:
                    try:
                        # 知识卡结算（方案 §9.3）：回复里提到 keys / 标签 ⇒ 记 last_used（不加 cf）
                        cards = store.load_cards(role_key, today=today)
                        learning = store.load_learning(role_key)
                        used = recall.mark_used(learning, cards, card_ids, zh, today)
                        if used:
                            store.save_learning(role_key, learning)
                            out["cards_used"] = used
                    except Exception:  # noqa: BLE001
                        LOG.warning("知识卡 used 结算失败（不影响回复）", exc_info=True)
                state = store.load_state(role_key)
                result = guard.observe_reply(state, zh, had_memory=had_memory, today=today)
                if result["matches"]:
                    store.save_state(role_key, state)
                    out["guard"] = result
                    LOG.warning("回复出界（role=%s, had_memory=%s）：%s",
                                role_key, had_memory, "、".join(result["matches"]))
                    self._emit(result["notice"])
        except Exception:  # noqa: BLE001
            LOG.warning("回复后的记忆结算失败（不影响已显示的回复）", exc_info=True)
        with self._lock:
            self._last_injection[role_key] = {
                "memory_ids": selected_ids,
                "card_ids": card_ids,
                "user": str(sel.get("user") or ""),
                "zh": zh,
                "now": now,
            }
        self._record_turn(role_key, role_name, str(sel.get("user") or ""), zh,
                          record=str(record or "").strip())
        return out

    def discard(self, role_key: str) -> None:
        """本轮不参与记忆（固定回复 / 招呼 / 被中止）时清掉待结算的选择。"""
        with self._lock:
            self._selection.pop(role_key, None)

    # ---- 待处理对话 / 后台抽取 ----

    def _record_turn(self, role_key: str, role_name: str, user_text: str, zh: str,
                     record: str = "") -> None:
        turn = {"user": user_text, "assistant": zh}
        if record:
            turn["record"] = record
        with self._lock:
            self._pending.setdefault(role_key, []).append(turn)
            n = self._rounds.get(role_key, 0) + 1
            self._rounds[role_key] = n
            due = (n % self.extraction_every == 0)
        if due:
            self._spawn_extract(role_key, role_name)

    def pending_count(self, role_key: str) -> int:
        with self._lock:
            return len(self._pending.get(role_key) or [])

    def _restore_pending(self, role_key: str, turns) -> None:
        if not turns:
            return
        with self._lock:
            cur = list(turns) + list(self._pending.get(role_key) or [])
            self._pending[role_key] = cur[-MAX_PENDING_TURNS:]

    def _spawn_extract(self, role_key: str, role_name: str) -> bool:
        with self._lock:
            if role_key in self._extracting:
                return False
            self._extracting.add(role_key)

        def run():
            try:
                self._extract_pending(role_key, role_name)
            except Exception:  # noqa: BLE001
                LOG.warning("后台记忆抽取异常（已忽略）", exc_info=True)
            finally:
                with self._lock:
                    self._extracting.discard(role_key)

        if self.background:
            t = threading.Thread(target=run, daemon=True,
                                 name=f"memory-extract-{role_key}")
            self._threads.append(t)
            t.start()
        else:
            run()
        return True

    def _extract_pending(self, role_key: str, role_name: str, *, now=None) -> int:
        """把待处理对话交给模型抽取并落盘；失败时回滚待处理队列。返回新增条数。"""
        with self._lock:
            pending = list(self._pending.get(role_key) or [])
            self._pending[role_key] = []
        if not pending:
            return 0
        if not self.enabled or (self._complete_override is None
                                and not self._has_api(role_key)):
            self._restore_pending(role_key, pending)
            return 0
        # ★先确认落盘目录可写再调用模型（2026-12-17）：否则用户数据目录不可写时，
        # 会先白烧一次 API、再在保存时抛 PermissionError（终端还会看到 traceback）。
        if not store.ensure_ready(role_key):
            self._restore_pending(role_key, pending)
            return 0
        api_name = current_api_name(self.cfg, role_key)
        dialogue = curate.compose_dialogue(pending, role_name)
        complete = self._complete_for(role_key)
        try:
            raw = complete(curate.build_extract_messages(role_name, dialogue))
        except Exception:  # noqa: BLE001
            LOG.warning("记忆抽取调用失败（对话保留到下次）", exc_info=True)
            self._restore_pending(role_key, pending)
            return 0
        if not self._role_still_current(role_key, api_name):
            LOG.info("记忆抽取返回时角色 / API 已切换 ⇒ 丢弃在途结果（role=%s）", role_key)
            return 0
        items = curate.parse_extraction(raw)
        if items is None:
            LOG.warning("记忆抽取结果不可解析，保留对话到下次：%r", str(raw)[:120])
            self._restore_pending(role_key, pending)
            return 0
        if items == []:
            # 诊断（2026-12-17）：模型返回了合法的空数组时，把「看了多少轮 / 多少字」记下来，
            # 便于区分「对话没传进去」与「模型认为没有值得记的」（不写对话原文，避免泄露隐私）。
            LOG.info("记忆抽取：模型返回空数组（role=%s，待处理 %d 轮 / 对话 %d 字）",
                     role_key, len(pending), len(dialogue))
        try:
            with store.locked(role_key):
                today = model.today_str(self._now(now))
                entries = store.load_entries(role_key, today=today)
                result = curate.curate_items(items, entries, self._now(now))
                if result["accepted"]:
                    entries.extend(result["accepted"])
                    store.save_entries(role_key, entries)
            new_ids = [e.id for e in result["accepted"]]
            if new_ids:
                # 2026-12-19（整理方案 §5.4）：新抽到的痕迹进 dirty_ids，等整理周期重新看
                self._mark_dirty(role_key, new_ids)
            LOG.info("记忆抽取完成（role=%s）：新增 %d 条 / 丢弃 %d 条",
                     role_key, len(result["accepted"]), len(result["rejected"]))
            return len(result["accepted"])
        except Exception:  # noqa: BLE001
            LOG.warning("记忆抽取结果落盘失败（对话保留到下次）", exc_info=True)
            self._restore_pending(role_key, pending)
            return 0

    # ---- ③ 巩固：抽剩余 → 超预算合并 → 状态迁移 ----

    def consolidate(self, role_key: str, role_name: str = "", *, now=None,
                    sync: bool = False) -> None:
        """睡下 / 空闲 10 分钟 / 退出时调用。默认在后台线程跑，不阻塞界面。"""
        if not self.enabled:
            return
        role_name = self._role_name(role_key, role_name)
        if self.background and not sync:
            t = threading.Thread(
                target=self._consolidate_sync, args=(role_key, role_name, now),
                daemon=True, name=f"memory-consolidate-{role_key}")
            self._threads.append(t)
            t.start()
            return
        self._consolidate_sync(role_key, role_name, now)

    def _consolidate_sync(self, role_key: str, role_name: str, now=None, *,
                          allow_learning: bool = True) -> None:
        try:
            self._extract_pending(role_key, role_name, now=now)
        except Exception:  # noqa: BLE001
            LOG.warning("巩固：抽取剩余对话失败（继续后续步骤）", exc_info=True)
        if allow_learning:
            try:
                self._learn_cycle(role_key, role_name, now)
            except Exception:  # noqa: BLE001
                LOG.warning("巩固：整理 / 练习失败（继续后续步骤）", exc_info=True)
        try:
            self._maybe_merge(role_key, role_name, now)
        except Exception:  # noqa: BLE001
            LOG.warning("巩固：合并失败（保持原样）", exc_info=True)
        try:
            moved = store.archive_forgotten(role_key, now)
            if moved:
                LOG.info("巩固：%d 条记忆移入遗忘归档（role=%s）", moved, role_key)
        except Exception:  # noqa: BLE001
            LOG.warning("巩固：归档遗忘条目失败", exc_info=True)

    def _learn_cycle(self, role_key: str, role_name: str, now=None) -> None:
        """一个学习周期（方案 §4.2 / §6.1）：沉淀期（+ 联想期）→ 提取练习（+ 线索唤醒）。

        硬约束：单飞（同角色同时只一个任务）、每周期 ≤2 次 / 每日 ≤24 次模型调用、
        返回后核对角色 / API / 开关（关掉的状态不能被迟到回调改回来）。
        """
        if not self.learning_enabled:
            return
        if self._complete_override is None and not self._has_api(role_key):
            return
        if not store.ensure_ready(role_key):
            return
        with self._lock:
            if role_key in self._organizing:
                return
            self._organizing.add(role_key)
        try:
            now = self._now(now)
            api_name = current_api_name(self.cfg, role_key)
            complete = self._complete_for(role_key)

            def still():
                return self._role_still_current(role_key, api_name)

            def enabled():
                return self.learning_enabled

            calls_used = 0
            try:
                res = organize.organize_once(role_key, role_name, complete=complete, now=now,
                                             still_current=still, enabled=enabled)
                if res.get("ok"):
                    calls_used = int(res.get("calls") or 0)
            except Exception:  # noqa: BLE001
                LOG.warning("整理阶段失败（已忽略）", exc_info=True)
            try:
                recall.run_recall_once(role_key, role_name, complete=complete, now=now,
                                       calls_left=max(0, organize.MAX_CALLS_PER_CYCLE - calls_used),
                                       still_current=still, enabled=enabled)
            except Exception:  # noqa: BLE001
                LOG.warning("复习阶段失败（已忽略）", exc_info=True)
        finally:
            with self._lock:
                self._organizing.discard(role_key)

    def learn_now(self, role_key: str, role_name: str = "", *, now=None) -> dict:
        """手动触发一次整理 + 练习（越过冷却；不能越过开关 / 单飞 / 预算）。"""
        if not self.learning_enabled:
            return {"ok": False, "reason": "disabled"}
        if self._complete_override is None and not self._has_api(role_key):
            return {"ok": False, "reason": "no_api"}
        if not store.ensure_ready(role_key):
            return {"ok": False, "reason": "unwritable"}
        role_name = self._role_name(role_key, role_name)
        now = self._now(now)
        api_name = current_api_name(self.cfg, role_key)
        complete = self._complete_for(role_key)

        def still():
            return self._role_still_current(role_key, api_name)

        def enabled():
            return self.learning_enabled

        out = organize.organize_once(role_key, role_name, complete=complete, now=now,
                                     force=True, still_current=still, enabled=enabled)
        calls_used = int(out.get("calls") or 0) if out.get("ok") else 0
        out["recall"] = recall.run_recall_once(
            role_key, role_name, complete=complete, now=now,
            calls_left=max(0, organize.MAX_CALLS_PER_CYCLE - calls_used),
            still_current=still, enabled=enabled)
        return out

    def _maybe_merge(self, role_key: str, role_name: str, now=None) -> bool:
        today = model.today_str(self._now(now))
        entries = store.load_entries(role_key, today=today)
        if not entries or store.total_chars(entries) <= self.merge_budget:
            return False
        if self._complete_override is None and not self._has_api(role_key):
            return False
        if not store.ensure_ready(role_key):
            return False
        api_name = current_api_name(self.cfg, role_key)
        before = [(e.id, e.text) for e in entries]
        merged = curate.merge_entries(self._complete_for(role_key), role_name,
                                      entries, self._now(now))
        if not merged:
            LOG.info("合并护栏未通过（不更小 / 不可解析 / 未过安检）⇒ 保持原样（role=%s）",
                     role_key)
            return False
        if not self._role_still_current(role_key, api_name):
            LOG.info("合并返回时角色 / API 已切换 ⇒ 丢弃（role=%s）", role_key)
            return False
        with store.locked(role_key):
            current = store.load_entries(role_key, today=today)
            if [(e.id, e.text) for e in current] != before:
                LOG.info("合并期间记忆有变动 ⇒ 放弃本次合并（role=%s）", role_key)
                return False
            learning = store.load_learning(role_key)
            mapping = curate.match_merged(entries, merged)
            merged_into = dict(learning.get("merged_into") or {})
            merged_into.update(mapping)
            learning["merged_into"] = merged_into
            learning["generation"] = int(learning.get("generation") or 0) + 1
            # 2026-12-19（整理方案 §6.6）：旧 id → 新条目映射落盘，知识卡证据靠 resolve_id 不断链
            ok = snapshot.commit_files(
                role_key,
                {"memory.md": store.render_entries(merged), "learning.json": learning},
                now=self._now(now))
            if not ok:
                LOG.warning("合并提交失败（已回滚，保持原样）（role=%s）", role_key)
                return False
        LOG.info("记忆合并完成（role=%s）：%d 条 → %d 条", role_key,
                 len(entries), len(merged))
        return True

    # ---- 退出 ----

    def flush_on_exit(self, timeout: float = 1.5) -> None:
        """程序退出：把当前角色剩余对话尽量处理掉（最多等 ``timeout`` 秒）。

        ★退出路径**跳过**学习 / 整理 / 练习的模型调用（方案 §6.1）：1.5 秒等不到模型返回，
        只会把文件写一半；``dirty_ids`` / ``cursor`` 已落盘，下次睡下 / 空闲接着做。
        """
        if not self.enabled:
            return
        role_key = str(self.cfg.get("current_role") or "alice")
        role_name = self._role_name(role_key)

        def run():
            self._consolidate_sync(role_key, role_name, None, allow_learning=False)

        t = threading.Thread(target=run, daemon=True, name="memory-flush-exit")
        t.start()
        if timeout and timeout > 0:
            t.join(timeout)


__all__ = ["DEFAULT_EXTRACT_EVERY", "IDLE_CONSOLIDATE_MS", "MAX_PENDING_TURNS",
           "MemoryManager"]
