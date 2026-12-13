#!/usr/bin/env python3
"""Measure PB round trips on an enrolled device. Never replace its signed socket.

Run with DESKBOT_DEBUG_TOKEN for the device owner. For binary media and
cancellation measurements on an attached board use verify_media_protocol.py.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import statistics
import time
from dataclasses import dataclass, field

import httpx


@dataclass
class TestReport:
    __test__ = False
    device_id: str
    base_url: str
    checks: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    pb_ack_latencies_ms: list[float] = field(default_factory=list)
    pb_burst_latencies_ms: list[float] = field(default_factory=list)

    def ok(self, msg):
        self.checks.append(f"PASS: {msg}")

    def fail(self, msg):
        self.failures.append(f"FAIL: {msg}")

    def summary(self):
        lines = [f"{self.base_url}  {self.device_id}", *self.checks]
        for name, values in (("单次", self.pb_ack_latencies_ms), ("连发", self.pb_burst_latencies_ms)):
            if values:
                lines.append(f"PB {name} n={len(values)} p50={statistics.median(values):.0f}ms "
                             f"min={min(values):.0f}ms max={max(values):.0f}ms")
        lines.extend(self.failures)
        lines.append(f"{len(self.failures)} 项失败" if self.failures else "全部通过")
        return "\n".join(lines)


async def snapshot(client, device_id):
    data = (await client.get("/api/devices")).raise_for_status().json()
    for row in data["devices"]:
        if row["device_id"] == device_id and row["online"] and row.get("media_profile") == 2:
            return row
    raise ValueError("未找到当前账号下已完成签名握手的设备")


async def measure(client, device_id, duration, timeout):
    # A zero relative offset exercises PB without moving the robot.
    start = time.monotonic()
    async with asyncio.timeout(timeout):
        response = await client.get("/api/device_servo", params=dict(
            device_id=device_id, xm=1, ym=1, dyaw=0, dpitch=0, ms=duration, action="append"))
        command = response.raise_for_status().json()
        if not command.get("delivered"):
            raise ValueError("PB 未下发")
        while True:
            ack = (await snapshot(client, device_id)).get("last_pb_ack") or {}
            if ack.get("req") == command["req"]:
                if ack["ack_type"] == "pb_end":
                    return (time.monotonic() - start) * 1000
                if ack["ack_type"] in ("pb_error", "pb_cancelled"):
                    raise ValueError(ack["ack_type"])
            await asyncio.sleep(.05)


async def run_tests(args):
    report = TestReport(args.device_id, args.base_url)
    token = os.getenv("DESKBOT_DEBUG_TOKEN")
    url = httpx.URL(args.base_url)
    if not token or not (url.scheme == "https" or
                         (url.scheme == "http" and url.host in {"localhost", "127.0.0.1", "::1"})):
        report.fail("请提供 DESKBOT_DEBUG_TOKEN，并使用 HTTPS 或本机 HTTP")
        return report
    try:
        async with httpx.AsyncClient(base_url=url, headers={"X-Deskbot-Debug-Token": token}) as client:
            (await client.get("/health")).raise_for_status()
            await snapshot(client, args.device_id)
            report.ok("服务和设备在线")
            for count, ms, results in ((args.pb_single_rounds, 150, report.pb_ack_latencies_ms),
                                       (args.pb_burst_count, 100, report.pb_burst_latencies_ms)):
                for i in range(count):
                    if i and ms == 100:
                        await asyncio.sleep(args.pb_burst_interval_ms / 1000)
                    results.append(await measure(client, args.device_id, ms, args.ack_timeout))
            if (report.pb_burst_latencies_ms and
                    statistics.median(report.pb_burst_latencies_ms) > args.pb_burst_p50_limit_ms):
                report.fail("PB 连发 p50 超过阈值")
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError) as exc:
        report.fail(f"{type(exc).__name__} {exc}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:9000")
    parser.add_argument("--pb-single-rounds", type=int, default=3)
    parser.add_argument("--pb-burst-count", type=int, default=8)
    parser.add_argument("--pb-burst-interval-ms", type=float, default=50)
    parser.add_argument("--pb-burst-p50-limit-ms", type=float, default=800)
    parser.add_argument("--ack-timeout", type=float, default=8)
    report = asyncio.run(run_tests(parser.parse_args()))
    print(report.summary())
    raise SystemExit(int(bool(report.failures)))
