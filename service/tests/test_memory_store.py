from __future__ import annotations


def test_memory_crud():
    from deskbot_server.service.memory_service import (
        add_memory, clear_memory, delete_memory, get_memory, list_memory_for_device, update_memory,
    )

    e1 = add_memory("喜欢猫", device_id="test_dev_mem")
    e2 = add_memory("住在上海", device_id="test_dev_mem")
    assert len(list_memory_for_device("test_dev_mem")) == 2

    got = get_memory(e1["id"], device_id="test_dev_mem")
    assert got is not None
    assert got["text"] == "喜欢猫"

    updated = update_memory(e1["id"], "喜欢狗", device_id="test_dev_mem")
    assert updated is not None
    assert updated["text"] == "喜欢狗"

    assert delete_memory(e2["id"], device_id="test_dev_mem")
    assert get_memory(e2["id"], device_id="test_dev_mem") is None
    assert len(list_memory_for_device("test_dev_mem")) == 1

    assert clear_memory("test_dev_mem") == 1
    assert list_memory_for_device("test_dev_mem") == []
