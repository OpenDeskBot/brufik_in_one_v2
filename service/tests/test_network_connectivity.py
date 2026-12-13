def test_network_test_report_summary():
    from tools.network_connectivity_test import TestReport

    r = TestReport(device_id="d1", base_url="http://127.0.0.1:9000")
    r.ok("health")
    r.pb_ack_latencies_ms = [120.0, 180.0, 150.0]
    text = r.summary()
    assert "PASS: health" in text
    assert "p50=150" in text
    assert "全部通过" in text


def test_network_tool_only_counts_matching_completion():
    import asyncio
    import httpx
    from tools.network_connectivity_test import measure

    receipts = [("other", "pb_end"), ("current", "pb_credit"), ("current", "pb_end")]

    def reply(request):
        if request.url.path == "/api/device_servo":
            return httpx.Response(200, json=dict(req="current", delivered=1))
        req, kind = receipts.pop(0)
        return httpx.Response(200, json=dict(devices=[dict(device_id="d1", online=True, media_profile=2,
                                                           last_pb_ack=dict(req=req, ack_type=kind))]))

    async def run():
        async with httpx.AsyncClient(base_url="http://localhost", transport=httpx.MockTransport(reply)) as client:
            assert await measure(client, "d1", 150, 2) > 0
        assert not receipts

    asyncio.run(run())
