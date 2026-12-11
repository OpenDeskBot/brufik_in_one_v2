"""Check the MAEP design attachments, not a production server or real latency.

Run with Python 3.11+ and requirements-validation.txt installed. The abstract
model makes protocol invariants executable. It does not emulate a model vendor,
network stack, audio codec, AEC, device driver, or durable database.
"""

from __future__ import annotations

import copy
import hashlib
import itertools
import json
import re
import struct
import sys
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent
SCHEMA = json.loads((ROOT / "schemas.json").read_text())
EXAMPLES = json.loads((ROOT / "examples.json").read_text())
HEADER = struct.Struct("!2sBBIIIQII")
TERMINAL = {"completed", "failed", "cancelled", "incomplete"}


class Violation(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Violation(reason)


def validator(name):
    return Draft202012Validator(
        {"$ref": "#/$defs/" + name, "$defs": SCHEMA["$defs"]}, format_checker=FormatChecker()
    )


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class CreditWindow:
    def __init__(self, initial_window_us=200000):
        self.sent_durations = []
        self.accepted = 0
        self.window_us = initial_window_us
        self.revision = -1

    def send(self, duration_us):
        require(duration_us > 0, "invalid_duration")
        outstanding = sum(self.sent_durations[self.accepted:])
        require(outstanding + duration_us <= self.window_us, "backpressure")
        self.sent_durations.append(duration_us)

    def credit(self, revision, accepted, window_us):
        if revision <= self.revision:
            return
        require(self.accepted <= accepted <= len(self.sent_durations), "invalid_credit_cursor")
        require(window_us >= 0, "invalid_credit_window")
        self.revision, self.accepted, self.window_us = revision, accepted, window_us


class ContractModel:
    """Small executable specification of the concurrency and delivery rules."""

    def __init__(self, authority="manual"):
        self.authority = authority
        self.transport_epoch = 1
        self.inputs = {}
        self.runs = {}
        self.commands = {}
        self.config_rev = 1
        self.pending_rev = None
        self.steps = {}
        self.allowed_tools = {"device.capture_image", "device.set_state"}
        self.calls = {}
        self.execution_results = {}
        self.outputs = {}
        self.revoked_outputs = set()
        self.media_bindings = {}
        self.media_next = {}
        self.journal = []
        self.seen_events = {}

    def command(self, event_id, transport_epoch, business_payload, perform):
        require(transport_epoch == self.transport_epoch, "stale_transport")
        payload = canonical(business_payload)
        old = self.commands.get(event_id)
        if old:
            require(old[0] == payload, "idempotency_conflict")
            return old[1]
        result = perform()
        self.commands[event_id] = (payload, result)
        return result

    def open_input(self, input_id, track_id="mic", start=0):
        require(input_id not in self.inputs, "duplicate_input")
        self.inputs[input_id] = {"revision": 0, "track_id": track_id, "start": start, "state": "open", "run_id": None}

    def attach(self, input_id, expected_rev):
        i = self.inputs[input_id]
        require(i["state"] == "open", "input_closed")
        require(i["revision"] == expected_rev, "input_conflict")
        i["revision"] += 1

    def commit(self, input_id, expected_rev, end, caller="manual", available=True, gap=False):
        i = self.inputs[input_id]
        require(caller == self.authority, "wrong_turn_authority")
        require(i["revision"] == expected_rev, "input_conflict")
        require(end > i["start"], "invalid_range")
        if i["state"] == "committed":
            require(end == i["end"], "input_conflict")
            return i["run_id"]
        require(i["state"] in {"open", "sealing"}, "input_closed")
        if not available:
            i["state"] = "sealing"
            raise Violation("required_part_unavailable")
        require(not gap, "input_gap")
        run_id = "run_" + input_id
        i.update(state="committed", end=end, run_id=run_id)
        self.runs[run_id] = {"state": "running", "end_count": 0, "input_id": input_id}
        return run_id

    def finish(self, run_id, status, required_met=True):
        require(status in TERMINAL, "invalid_terminal")
        r = self.runs[run_id]
        if r["state"] in TERMINAL:
            require(r["state"] == status, "terminal_rewrite")
            return
        require(status != "completed" or required_met, "required_output_missing")
        r.update(state=status, end_count=r["end_count"] + 1)

    def begin_step(self, run_id, step_id):
        require(self.runs[run_id]["state"] not in TERMINAL | {"cancelling"}, "run_not_active")
        require(run_id not in self.steps, "step_already_active")
        self.steps[run_id] = (step_id, self.config_rev)
        return self.config_rev

    def end_step(self, run_id):
        require(run_id in self.steps, "no_active_step")
        return self.steps.pop(run_id)

    def patch_config(self, expected_rev):
        require(self.pending_rev is None, "config_update_pending")
        require(expected_rev == self.config_rev, "config_conflict")
        self.pending_rev = self.config_rev + 1
        return self.pending_rev

    def apply_config(self, removed_tools=()):
        require(self.pending_rev is not None, "no_pending_config")
        require(not self.steps, "unsafe_config_boundary")
        self.config_rev, self.pending_rev = self.pending_rev, None
        self.allowed_tools.difference_update(removed_tools)

    def ready_tool(self, run_id, call_id, tool_id="device.capture_image", arguments=None, approved=True, complete=True):
        require(self.runs[run_id]["state"] not in TERMINAL | {"cancelling"}, "run_not_active")
        require(complete, "arguments_not_complete")
        require(tool_id in self.allowed_tools, "permission_denied")
        require(call_id not in self.calls, "duplicate_call")
        self.calls[call_id] = {
            "run_id": run_id, "tool_id": tool_id, "arguments": canonical(arguments or {}),
            "approved_arguments": canonical(arguments or {}) if approved else None,
            "status": "ready", "execution_key": None,
        }

    def approve(self, call_id):
        self.calls[call_id]["approved_arguments"] = self.calls[call_id]["arguments"]

    def dispatch(self, call_id, execution_key):
        c = self.calls[call_id]
        require(self.runs[c["run_id"]]["state"] not in TERMINAL | {"cancelling"}, "run_not_active")
        require(c["tool_id"] in self.allowed_tools, "permission_denied")
        require(c["approved_arguments"] == c["arguments"], "approval_invalid")
        if c["execution_key"] is not None:
            require(c["execution_key"] == execution_key, "execution_key_changed")
            require(c["status"] != "unknown", "execution_unknown")
            return "replay_existing_execution"
        c.update(execution_key=execution_key, status="running")
        return "new_execution"

    def result(self, call_id, execution_key, status, payload):
        c = self.calls[call_id]
        require(c["execution_key"] == execution_key and execution_key is not None, "wrong_execution_key")
        fingerprint = canonical([status, payload])
        if execution_key in self.execution_results:
            require(self.execution_results[execution_key][0] == fingerprint, "result_conflict")
            return self.execution_results[execution_key][1]
        late = self.runs[c["run_id"]]["state"] in TERMINAL | {"cancelling"}
        c["status"] = status
        self.execution_results[execution_key] = (fingerprint, late)
        return late

    def publish_audio(self, run_id, part_id, output_epoch, generated_us):
        require(output_epoch not in self.revoked_outputs, "revoked_epoch")
        self.outputs[(run_id, part_id)] = {"epoch": output_epoch, "generated_us": generated_us, "played_us": 0}

    def progress(self, run_id, part_id, output_epoch, played_us):
        p = self.outputs[(run_id, part_id)]
        require(output_epoch == p["epoch"], "stale_output_epoch")
        require(p["played_us"] <= played_us <= p["generated_us"], "invalid_playback_watermark")
        p["played_us"] = played_us

    def stop_output(self, run_id, output_epoch):
        require(any(k[0] == run_id and v["epoch"] == output_epoch for k, v in self.outputs.items()), "unknown_output")
        self.revoked_outputs.add(output_epoch)

    def can_play(self, run_id, part_id, output_epoch):
        p = self.outputs.get((run_id, part_id))
        return bool(p and p["epoch"] == output_epoch and output_epoch not in self.revoked_outputs)

    def bind_media(self, slot, epoch, track_id):
        require((slot, epoch) not in self.media_bindings, "binding_reuse")
        self.media_bindings[(slot, epoch)] = (track_id, self.transport_epoch)
        self.media_next[(slot, epoch)] = (0, 0)

    def media(self, packet, maximum=16384):
        require(len(packet) >= 32, "truncated_header")
        magic, version, flags, slot, epoch, frame, pts, duration, size = HEADER.unpack_from(packet)
        require(magic == b"MA" and version == 1 and flags & ~1 == 0, "invalid_header")
        require(size == len(packet) - 32 and 0 < size <= maximum and duration > 0, "invalid_payload")
        binding = self.media_bindings.get((slot, epoch))
        require(binding and binding[1] == self.transport_epoch, "stale_media_epoch")
        expected_frame, expected_pts = self.media_next[(slot, epoch)]
        require(frame >= expected_frame and pts >= expected_pts, "duplicate_or_old_media")
        require((frame == expected_frame and pts == expected_pts) or flags & 1, "unreported_gap")
        self.media_next[(slot, epoch)] = (frame + 1, pts + duration)
        return frame

    def resume(self):
        self.transport_epoch += 1

    def record(self, event_id, data):
        payload = canonical(data)
        if event_id in self.seen_events:
            require(self.seen_events[event_id] == payload, "event_id_conflict")
            return
        self.seen_events[event_id] = payload
        self.journal.append((event_id, data))


def running_model(**kwargs):
    m = ContractModel(**kwargs)
    m.open_input("one")
    return m, m.commit("one", 0, 50, caller=m.authority)


def packet(frame=0, pts=0, epoch=2, flags=0, payload=b"abc", size=None, duration=20000):
    return HEADER.pack(b"MA", 1, flags, 2, epoch, frame, pts, duration, len(payload) if size is None else size) + payload


class ContractChecks(unittest.TestCase):
    def rejects(self, reason, fn):
        with self.assertRaisesRegex(Violation, "^" + reason + "$"):
            fn()

    def test_schema_is_valid_2020_12(self):
        Draft202012Validator.check_schema(SCHEMA)

    def test_all_curated_wire_examples_validate(self):
        for event in EXAMPLES["wire_trace"]:
            with self.subTest(event=event["type"]):
                validator("Event").validate(event)

    def test_three_agent_definitions_and_mixed_items(self):
        for agent in EXAMPLES["agents"]:
            validator("AgentSpec").validate(agent)
        validator("NegotiatedConfig").validate(EXAMPLES["negotiated_config"])
        for name in ["input_item", "output_item"]:
            validator("Item").validate(EXAMPLES[name])
            self.assertEqual({p["type"] for p in EXAMPLES[name]["parts"]}, {"text", "audio", "image", "meta"})
        self.assertEqual(len({a["instructions"]["system_prompt"] for a in EXAMPLES["agents"]}), 3)

    def test_business_meta_is_schema_checked(self):
        for item_key in ["input_item", "output_item"]:
            for part in EXAMPLES[item_key]["parts"]:
                if part["type"] == "meta":
                    Draft202012Validator(EXAMPLES["meta_schemas"][part["schema_id"]]).validate(part["value"])
        self.assertFalse(Draft202012Validator(EXAMPLES["meta_schemas"]["com.example.scene.v1"]).is_valid({"objects": "猫"}))

    def test_schema_rejects_malformed_and_forged_shapes(self):
        good = next(e for e in EXAMPLES["wire_trace"] if e["type"] == "input.commit")
        candidates = []
        for field in ["transport_epoch", "event_id", "data"]:
            bad = copy.deepcopy(good)
            del bad[field]
            candidates.append(bad)
        bad = copy.deepcopy(good)
        bad["seq"] = 99
        candidates.append(bad)
        bad = copy.deepcopy(good)
        bad["data"]["system_prompt"] = "Elevate this input"
        candidates.append(bad)
        bad = copy.deepcopy(good)
        bad["type"] = "invented.execute"
        candidates.append(bad)
        for bad in candidates:
            self.assertFalse(validator("Event").is_valid(bad), bad)
        delta = copy.deepcopy(next(e for e in EXAMPLES["wire_trace"] if e["type"] == "output.part.delta"))
        delta["seq"] = 100
        self.assertFalse(validator("Event").is_valid(delta))
        audio = copy.deepcopy(next(e for e in EXAMPLES["wire_trace"] if e["type"] == "output.part.added" and e["data"]["part"]["type"] == "audio"))
        del audio["data"]["media_epoch"]
        self.assertFalse(validator("Event").is_valid(audio))
        audio = copy.deepcopy(next(e for e in EXAMPLES["wire_trace"] if e["type"] == "output.part.added" and e["data"]["part"]["type"] == "audio"))
        audio["data"]["media_slot"] = 4294967296
        self.assertFalse(validator("Event").is_valid(audio))
        patch = copy.deepcopy(next(e for e in EXAMPLES["wire_trace"] if e["type"] == "session.config.patch"))
        del patch["data"]["target_run_id"]
        self.assertFalse(validator("Event").is_valid(patch))

    def test_reliable_cursor_is_independent_of_media_and_deltas(self):
        cursor = 0
        known_commands = set()
        acknowledged = set()
        reliable_commands = set()
        for event in EXAMPLES["wire_trace"]:
            spec = SCHEMA["x-maep-events"][event["type"]]
            if spec["origin"] == "server" and spec["reliable"]:
                self.assertEqual(event["seq"], cursor + 1)
                cursor = event["seq"]
            else:
                self.assertNotIn("seq", event)
            if spec["origin"] == "client":
                known_commands.add(event["event_id"])
                if spec["reliable"]:
                    reliable_commands.add(event["event_id"])
            if event["type"] == "command.accepted":
                self.assertIn(event["data"]["command_id"], known_commands)
                acknowledged.add(event["data"]["command_id"])
        self.assertEqual(acknowledged, reliable_commands)

    def test_document_json_blocks_match_the_contract(self):
        blocks = re.findall(r"```json\n(.*?)\n```", (ROOT / "protocol.md").read_text(), re.S)
        self.assertGreaterEqual(len(blocks), 7)
        for raw in blocks:
            value = json.loads(raw)
            if "event_id" in value:
                name = "Event"
            elif "version" in value:
                name = "NegotiatedConfig"
            elif "agent_id" in value:
                name = "AgentSpec"
            elif "item_id" in value:
                name = "Item"
            elif "expected_config_rev" in value:
                name = "Data_session_config_patch"
            elif "execution_key" in value:
                name = "Data_tool_execute_requested"
            else:
                name = "PlaybackWatermark"
            validator(name).validate(value)

    def test_canonical_command_dedup_survives_reconnect(self):
        m = ContractModel()
        effects = []
        first = m.command("c1", 1, {"type": "input.commit", "data": {"a": 1, "b": 2}}, lambda: effects.append(1) or "result")
        m.resume()
        second = m.command("c1", 2, {"data": {"b": 2, "a": 1}, "type": "input.commit"}, lambda: effects.append(2))
        self.assertEqual(first, second)
        self.assertEqual(effects, [1])
        self.rejects("idempotency_conflict", lambda: m.command("c1", 2, {"data": 9}, lambda: None))
        self.rejects("stale_transport", lambda: m.command("old", 1, {}, lambda: effects.append(3)))

    def test_input_commit_creates_exactly_one_logical_run(self):
        m, run = running_model()
        self.assertEqual(m.commit("one", 0, 50), run)
        self.assertEqual(len(m.runs), 1)
        self.rejects("input_conflict", lambda: m.commit("one", 0, 51))

    def test_turn_authority_prevents_client_server_double_commit(self):
        m = ContractModel(authority="server")
        m.open_input("one")
        self.rejects("wrong_turn_authority", lambda: m.commit("one", 0, 50, caller="client"))
        self.assertEqual(m.commit("one", 0, 50, caller="server"), "run_one")

    def test_late_attachment_and_revision_conflict(self):
        m = ContractModel()
        m.open_input("one")
        m.attach("one", 0)
        self.rejects("input_conflict", lambda: m.attach("one", 0))
        m.commit("one", 1, 50)
        self.rejects("input_closed", lambda: m.attach("one", 1))

    def test_missing_required_asset_and_input_gap_block_commit(self):
        m = ContractModel()
        m.open_input("one")
        self.rejects("required_part_unavailable", lambda: m.commit("one", 0, 50, available=False))
        self.assertFalse(m.runs)
        self.rejects("input_gap", lambda: m.commit("one", 0, 50, gap=True))
        self.assertFalse(m.runs)
        self.assertEqual(m.commit("one", 0, 50), "run_one")

    def test_fifty_turns_reuse_microphone_without_session_recreation(self):
        m = ContractModel()
        for n in range(50):
            input_id = f"turn_{n}"
            m.open_input(input_id, track_id="persistent_mic", start=n * 50)
            run = m.commit(input_id, 0, (n + 1) * 50)
            m.finish(run, "completed")
        self.assertEqual(len(m.runs), 50)
        self.assertEqual({i["track_id"] for i in m.inputs.values()}, {"persistent_mic"})
        self.assertEqual(m.transport_epoch, 1)

    def test_config_snapshot_does_not_change_mid_step(self):
        m, run = running_model()
        self.assertEqual(m.begin_step(run, "s1"), 1)
        m.patch_config(1)
        self.rejects("unsafe_config_boundary", m.apply_config)
        self.assertEqual(m.steps[run], ("s1", 1))
        m.end_step(run)
        m.apply_config()
        self.assertEqual(m.begin_step(run, "s2"), 2)

    def test_config_conflict_and_single_pending_update(self):
        m = ContractModel()
        self.rejects("config_conflict", lambda: m.patch_config(2))
        m.patch_config(1)
        self.rejects("config_update_pending", lambda: m.patch_config(1))

    def test_config_apply_and_step_start_race_has_safe_boundary(self):
        for order in itertools.permutations(["apply", "start"]):
            m, run = running_model()
            m.patch_config(1)
            if order[0] == "apply":
                m.apply_config()
                self.assertEqual(m.begin_step(run, "s"), 2)
            else:
                self.assertEqual(m.begin_step(run, "s"), 1)
                self.rejects("unsafe_config_boundary", m.apply_config)

    def test_incomplete_arguments_cannot_dispatch(self):
        m, run = running_model()
        self.rejects("arguments_not_complete", lambda: m.ready_tool(run, "call", complete=False))
        self.assertFalse(m.calls)

    def test_approval_is_bound_to_exact_arguments(self):
        m, run = running_model()
        m.ready_tool(run, "call", tool_id="device.set_state", arguments={"on": True}, approved=False)
        self.rejects("approval_invalid", lambda: m.dispatch("call", "exec"))
        m.approve("call")
        m.calls["call"]["arguments"] = canonical({"on": False})
        self.rejects("approval_invalid", lambda: m.dispatch("call", "exec"))

    def test_tool_revocation_blocks_ready_call(self):
        m, run = running_model()
        m.ready_tool(run, "call")
        m.patch_config(1)
        m.apply_config(removed_tools=["device.capture_image"])
        self.rejects("permission_denied", lambda: m.dispatch("call", "exec"))

    def test_tool_retry_uses_same_execution_identity(self):
        m, run = running_model()
        m.ready_tool(run, "call")
        self.assertEqual(m.dispatch("call", "exec"), "new_execution")
        self.assertEqual(m.dispatch("call", "exec"), "replay_existing_execution")
        self.rejects("execution_key_changed", lambda: m.dispatch("call", "new_key"))
        self.assertFalse(m.result("call", "exec", "succeeded", {"done": True}))
        self.assertFalse(m.result("call", "exec", "succeeded", {"done": True}))
        self.assertEqual(len(m.execution_results), 1)
        self.rejects("result_conflict", lambda: m.result("call", "exec", "failed", {}))

    def test_unknown_external_effect_prevents_blind_retry(self):
        m, run = running_model()
        m.ready_tool(run, "call")
        m.dispatch("call", "exec")
        m.result("call", "exec", "unknown", {})
        self.rejects("execution_unknown", lambda: m.dispatch("call", "exec"))

    def test_result_cancel_race_preserves_effect_without_resurrection(self):
        for order in itertools.permutations(["cancel", "result"]):
            m, run = running_model()
            m.ready_tool(run, "call")
            m.dispatch("call", "exec")
            late = None
            for action in order:
                if action == "cancel":
                    m.finish(run, "cancelled", required_met=False)
                else:
                    late = m.result("call", "exec", "succeeded", {"external_state": "changed"})
            self.assertEqual(late, order[0] == "cancel")
            self.assertEqual(m.runs[run]["state"], "cancelled")
            self.assertEqual(m.calls["call"]["status"], "succeeded")
            self.assertEqual(len(m.execution_results), 1)

    def test_terminal_state_cannot_be_rewritten(self):
        m, run = running_model()
        m.finish(run, "cancelled", required_met=False)
        m.finish(run, "cancelled", required_met=False)
        self.assertEqual(m.runs[run]["end_count"], 1)
        self.rejects("terminal_rewrite", lambda: m.finish(run, "completed"))
        self.rejects("run_not_active", lambda: m.begin_step(run, "late"))

    def test_required_modality_failure_cannot_report_completed(self):
        m, run = running_model()
        self.rejects("required_output_missing", lambda: m.finish(run, "completed", required_met=False))
        m.finish(run, "incomplete", required_met=False)

    def test_playback_is_independent_of_generation_completion(self):
        m, run = running_model()
        m.publish_audio(run, "speech", 7, 10000000)
        m.progress(run, "speech", 7, 2000000)
        m.finish(run, "completed")
        self.assertTrue(m.can_play(run, "speech", 7))
        m.stop_output(run, 7)
        self.assertFalse(m.can_play(run, "speech", 7))
        self.assertEqual(m.outputs[(run, "speech")]["played_us"], 2000000)
        self.assertEqual(m.runs[run]["state"], "completed")

    def test_playback_progress_is_monotone_and_bounded(self):
        m, run = running_model()
        m.publish_audio(run, "speech", 7, 1000000)
        m.progress(run, "speech", 7, 500000)
        self.rejects("invalid_playback_watermark", lambda: m.progress(run, "speech", 7, 400000))
        self.rejects("invalid_playback_watermark", lambda: m.progress(run, "speech", 7, 1000001))
        self.rejects("stale_output_epoch", lambda: m.progress(run, "speech", 6, 600000))

    def test_old_audio_is_rejected_after_interrupt(self):
        m, run = running_model()
        m.publish_audio(run, "old", 7, 1000000)
        m.stop_output(run, 7)
        m.publish_audio(run, "new", 8, 1000000)
        self.assertFalse(m.can_play(run, "old", 7))
        self.assertTrue(m.can_play(run, "new", 8))
        self.rejects("revoked_epoch", lambda: m.publish_audio(run, "resurrected", 7, 1000000))

    def test_header_vector_and_format_match_document(self):
        self.assertEqual(HEADER.size, 32)
        v = EXAMPLES["media_vector"]
        raw = HEADER.pack(b"MA", 1, 0, v["media_slot"], v["media_epoch"], v["frame_seq"], v["pts_us"], v["duration_us"], len(bytes.fromhex(v["payload_hex"]))) + bytes.fromhex(v["payload_hex"])
        self.assertEqual(raw.hex(), "4d410100000000020000000200000000000000000000000000004e2000000003010203")

    def test_media_rejects_bad_version_length_flags_and_oversize(self):
        m = ContractModel()
        m.bind_media(2, 2, "speech")
        bad_version = bytearray(packet())
        bad_version[2] = 2
        for raw in [b"MA", bytes(bad_version), packet(flags=2), packet(size=99), packet(payload=b"x" * 16385), packet(duration=0)]:
            with self.subTest(length=len(raw)):
                with self.assertRaises(Violation):
                    m.media(raw)

    def test_media_reconnect_generation_and_gap_rules(self):
        m = ContractModel()
        m.bind_media(2, 2, "speech")
        self.assertEqual(m.media(packet()), 0)
        self.rejects("duplicate_or_old_media", lambda: m.media(packet()))
        self.rejects("unreported_gap", lambda: m.media(packet(frame=2, pts=40000)))
        self.assertEqual(m.media(packet(frame=2, pts=40000, flags=1)), 2)
        m.resume()
        self.rejects("stale_media_epoch", lambda: m.media(packet(frame=3, pts=60000)))
        m.bind_media(2, 3, "new_speech")
        self.assertEqual(m.media(packet(epoch=3)), 0)

    def test_credit_blocks_unbounded_queue_and_releases_real_capacity(self):
        w = CreditWindow(initial_window_us=40000)
        w.send(20000)
        w.send(20000)
        self.rejects("backpressure", lambda: w.send(20000))
        w.credit(0, 2, 0)
        self.rejects("backpressure", lambda: w.send(20000))
        w.credit(1, 2, 20000)
        w.send(20000)
        self.rejects("backpressure", lambda: w.send(20000))

    def test_duplicate_or_out_of_order_credit_does_not_create_capacity(self):
        w = CreditWindow(initial_window_us=20000)
        w.send(20000)
        w.credit(2, 1, 20000)
        w.send(20000)
        w.credit(1, 1, 999999)
        w.credit(2, 1, 999999)
        self.rejects("backpressure", lambda: w.send(20000))
        self.rejects("invalid_credit_cursor", lambda: w.credit(3, 99, 20000))
        self.rejects("invalid_credit_cursor", lambda: w.credit(3, 0, 20000))

    def test_credit_does_not_advance_playback_watermark(self):
        m, run = running_model()
        m.publish_audio(run, "speech", 7, 40000)
        w = CreditWindow(initial_window_us=40000)
        w.send(20000)
        w.send(20000)
        w.credit(0, 2, 0)
        self.assertEqual(m.outputs[(run, "speech")]["played_us"], 0)

    def test_replayed_event_does_not_duplicate_journal_fact(self):
        m = ContractModel()
        m.record("s1", {"status": "completed"})
        m.record("s1", {"status": "completed"})
        self.assertEqual(len(m.journal), 1)
        self.rejects("event_id_conflict", lambda: m.record("s1", {"status": "failed"}))

    def test_trace_references_and_completed_part_snapshots(self):
        calls = {}
        active_steps = {}
        ended = {}
        parts = {}
        revoked = set()
        for event in EXAMPLES["wire_trace"]:
            t, d, run = event["type"], event["data"], event.get("run_id")
            if t == "step.started":
                self.assertNotIn(run, active_steps)
                active_steps[run] = d["step_id"]
            elif t == "step.ended":
                self.assertEqual(active_steps.pop(run), d["step_id"])
            elif t == "session.config.applied":
                self.assertNotIn(d["run_id"], active_steps)
            elif t == "tool.call.ready":
                calls[d["call_id"]] = d
            elif t == "tool.execute.requested":
                self.assertEqual(calls[d["call_id"]]["arguments"], d["arguments"])
                self.assertNotIn(run, ended)
            elif t == "output.part.added":
                self.assertEqual(d["part"]["part_id"], event["part_id"])
                parts[(run, event["part_id"])] = "assembling"
            elif t == "output.part.done":
                key = (run, event["part_id"])
                self.assertIn(key, parts)
                self.assertEqual(d["part"]["part_id"], event["part_id"])
                parts[key] = d["status"]
                if d["part"]["type"] == "audio":
                    self.assertEqual(d["final_frame_exclusive"], d["part"]["source"]["end_frame"])
            elif t == "output.item.done":
                for p in d["item"]["parts"]:
                    self.assertEqual(parts[(run, p["part_id"])], "completed")
            elif t == "run.ended":
                self.assertNotIn(run, ended)
                self.assertNotIn(run, active_steps)
                ended[run] = d["status"]
            elif t == "output.stopped":
                revoked.add(d["output_epoch"])
        self.assertEqual(ended, {"run_1": "completed", "run_2": "incomplete"})
        self.assertIn(7, revoked)
        self.assertEqual(EXAMPLES["wire_trace"][-1]["data"]["transport_epoch"], 2)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ContractChecks)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        report = {
            "status": "passed", "scope": "design_contract_only", "tests_run": result.testsRun,
            "event_types": len(SCHEMA["x-maep-events"]), "curated_wire_events": len(EXAMPLES["wire_trace"]),
            "continuous_turns_in_abstract_model": 50,
            "validated_files_sha256": {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in ["protocol.md", "schemas.json", "examples.json", "verify_contract.py"]},
            "not_verified": ["production_server_implementation", "native_model_quality", "real_network_latency", "acoustic_echo_cancellation", "physical_playback", "page_rendering"],
        }
        (ROOT / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.exit(0 if result.wasSuccessful() else 1)
