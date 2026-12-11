"""Conservative incremental extraction; complex revisions use sourced Agent tools.

Only direct first-person declarations are automatically extracted. Questions,
quoted speech and hypothetical statements remain searchable daily evidence.
"""

from __future__ import annotations

import hashlib
import re

from deskbot_server.dao import memory_file_store as store
from deskbot_server.model.memory import MemoryVersionConflict, fact_key, indirect_statement
from deskbot_server.service import memory_service as memory


def candidates(text: str) -> list[tuple[str, str]]:
    if indirect_statement(text):
        return []
    result = []
    first_person = False
    explicit = False
    for clause in re.split(r"[，,。！!；;\n]", text):
        clause = clause.strip()
        if clause in {"记住", "记一下", "请记住", "帮我记住", "纠正一下", "你记错了"}:
            explicit = True
            continue
        if not clause or len(clause) > 500 or re.search(r"[？?]|吗$|是不是|今天来|这次来", clause):
            continue
        directive = re.match(r"^(?:请|帮我)?记住[：: ]*", clause)
        if directive:
            explicit = True
            clause = clause[directive.end():]
        if not clause or re.search(r"(?:我|我家)(?:的)?(?:妈|爸|姐|妹|哥|弟|朋友|同事|爱人|孩子|女儿|儿子)(?:说|喜欢|爱好|想|住|是|不|平时)", clause):
            first_person = False
            continue
        if first_person and re.match(r"(?:喜欢|不喜欢|爱好|习惯|正在)", clause):
            clause = "我" + clause
        first_person = clause.startswith("我")
        if re.match(r"我(?:叫|的名字是|住在|的职业是|从事)", clause):
            section = "基本信息"
        elif re.match(r"(?:我)?(?:现在)?(?:已经)?(?:戒掉?|不再喝|不喝).+了$", clause) or re.match(r"(?:请)?以后(?:给我推荐|叫我|称呼我)|我(?:平时|一直|通常|希望|更喜欢|习惯)|请(?:每次|始终)", clause):
            section = "偏好"
        elif re.match(r"我(?:的爱好是|爱好|喜欢|不喜欢|讨厌)", clause):
            section = "最近关注" if any(w in clause for w in ("今天", "这次", "暂时", "最近")) else "爱好"
        elif re.match(r"我(?:正在|最近在|计划|准备)", clause):
            section = "项目" if any(w in clause for w in ("项目", "比赛", "论文", "开发")) else "最近关注"
        elif re.match(r"我(?:今天|最近|现在)?(?:心情|很难过|很开心|很焦虑|有点烦)", clause):
            section = "情绪"
        elif re.match(r"我(?:今天|最近|现在)?(?:头疼|头痛|发烧|感冒|不舒服|睡不好)", clause):
            section = "健康"
        elif re.match(r"我(?:上周|昨天|上次|第一次|去年|曾经)", clause):
            section = "经历"
        elif explicit and clause.startswith("我") and not re.search(r"今天|这次|此刻", clause):
            section = "最近关注"
        else:
            continue
        result.append((section, "用户自述：" + clause))
    return result


def _apply_candidate(device_id, event, section, text, expected_epoch):
    key = "auto:" + event["id"] + ":" + hashlib.sha256((section + text).encode()).hexdigest()
    with store.transaction(device_id) as files:
        state = memory._state(files, expected_epoch)
        if hashlib.sha256(key.encode()).hexdigest() in state["requests"]:
            return True
    for _ in range(3):
        profile = memory.read_person(device_id, event["person_id"])
        slot = fact_key(section, text)
        prior = next((e for e in reversed(profile["entries"]) if slot
                      and (e.get("fact_key") or fact_key(e["section"], e["text"])) == slot), None)
        if prior and prior.get("observed_at", prior["updated_at"]) > event["occurred_at"]:
            return True
        try:
            memory.update_person(device_id, event["person_id"], section=section, text=text, source_ids=[event["id"]],
                                 entry_id=prior["id"] if prior and prior["text"] != text else None,
                                 expected_version=profile["version"], request_key=key, expected_epoch=expected_epoch)
            return True
        except MemoryVersionConflict:
            continue
    return False


def consolidate_event(device_id: str, event_id: str, *, expected_epoch: str | None = None) -> None:
    with store.transaction(device_id) as files:
        state = memory._state(files, expected_epoch)
        if event_id in state.get("processed_events", []) or event_id in state["erased"]:
            return
        event = memory._find_event(files, event_id)
        if not event or event["status"] == "erased" or event["kind"] != "user" or not event.get("person_id"):
            return
    # Each update has its own durable idempotency key. A crash between entries
    # can replay the source safely; an erase changes epoch and invalidates it.
    for section, text in candidates(event["text"]):
        if not _apply_candidate(device_id, event, section, text, expected_epoch):
            # Leave the event uncheckpointed; a future recovery can retry it.
            return
    with store.transaction(device_id) as files:
        state = memory._state(files, expected_epoch)
        if event_id not in state["erased"]:
            state.setdefault("processed_events", []).append(event_id)
            profile = memory._profile(files, state, event["person_id"])
            profile["processed_event"] = event_id
            memory._save_profile(files, state, profile)
            store.save_state(files, state)


def resume_consolidation(device_id: str, *, expected_epoch: str) -> None:
    with store.transaction(device_id) as files:
        state = memory._state(files, expected_epoch)
        completed = set(state.get("processed_events", [])) | set(state["erased"])
        pending = [e["id"] for _, _, e in memory._chat_events(files) if e["kind"] == "user"
                   and e.get("person_id") and e["id"] not in completed and e["status"] != "erased"]
    for event_id in pending:
        consolidate_event(device_id, event_id, expected_epoch=expected_epoch)
