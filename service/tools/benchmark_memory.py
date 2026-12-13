"""Offline benchmark, using a new database and synthetic profiles only."""

import asyncio
import os
import tempfile
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter_ns, time


async def measure():
    from sqlalchemy import event

    from deskbot_server.db.engine import init_engine
    from deskbot_server.db.models import Base
    from deskbot_server.service import memory_service as memory
    from deskbot_server.service.application.memory_session import MemorySession

    engine = init_engine()
    Base.metadata.create_all(engine)
    pid = memory.ensure_person("benchmark", "小明", identity="voice:1")["id"]
    session = MemorySession("benchmark")
    await session.start()
    observation = {"speaker": {"state": "found", "profile_id": "1", "name": "小明"}}
    session.begin_turn("a")
    calls = []
    event.listen(engine, "before_cursor_execute", lambda *args: calls.append(1))
    prior = 0
    for count in (0, 10, 100):
        for index in range(prior, count):
            memory.update_person("benchmark", pid, section="爱好", text=f"喜欢摄影和机器人制作，主题编号 {index}")
        prior = count
        for query in ("", "我之前说过哪些摄影爱好？"):
            session.last_activity = time()
            session.question = query
            samples = []
            calls.clear()
            for _ in range(1000):
                start = perf_counter_ns()
                result = await session.prepare("a", observation)
                samples.append((perf_counter_ns() - start) / 1e6)
                assert len(result) <= 300
            assert not calls
            p95 = quantiles(samples, n=100)[94]
            print(
                f"entries={count} query={bool(query)} n=1000 p50={median(samples):.3f}ms p95={p95:.3f}ms sql={len(calls)} chars={len(result)}"
            )
    await session.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as root:
        os.environ["DESKBOT_DB_PATH"] = str(Path(root) / "test.db")
        asyncio.run(measure())
