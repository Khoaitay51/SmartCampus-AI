"""Tests cho HITL binding (Consent Integrity) — payload hash + binding state."""
import unittest

try:
    from app.schemas.recommendation import ToolRecommendation
    _HAS_PYDANTIC = True
except ImportError:
    ToolRecommendation = None
    _HAS_PYDANTIC = False

from app.campus.binding import (
    BINDING_KEY,
    compute_payload_hash,
    get_binding,
    infer_state_scope,
    strip_binding,
    verify_binding,
    with_binding,
)

ROOM = "11111111-1111-1111-1111-111111111111"


class BindingTests(unittest.TestCase):
    def test_hash_covers_executed_command_not_param_spelling(self):
        # 'lock' và 'locked' cùng dịch thành door:locked => cùng hash (cái thực thi mới quan trọng).
        h1, _ = compute_payload_hash(ROOM, "set_door", {"state": "lock"})
        h2, _ = compute_payload_hash(ROOM, "set_door", {"state": "locked"})
        self.assertEqual(h1, h2)

    def test_different_executed_command_changes_hash(self):
        h_lock, _ = compute_payload_hash(ROOM, "set_door", {"state": "locked"})
        h_open, _ = compute_payload_hash(ROOM, "set_door", {"state": "unlocked"})
        self.assertNotEqual(h_lock, h_open)

    def test_with_binding_roundtrip_and_strip(self):
        params = with_binding(ROOM, "set_fan", {"state": "on"}, "LECTURE", "v1")
        b = get_binding(params)
        self.assertEqual(b["expected_mode"], "LECTURE")
        self.assertEqual(b["expected_state_version"], "v1")
        self.assertNotIn(BINDING_KEY, strip_binding(params))
        ok, why = verify_binding(ROOM, "set_fan", params)
        self.assertTrue(ok)
        self.assertEqual(why, "ok")

    def test_mutation_after_proposal_detected(self):
        params = with_binding(ROOM, "set_door", {"state": "locked"}, "EXAM", "v1")
        params["state"] = "unlocked"  # state-substitution sau khi đề xuất
        ok, why = verify_binding(ROOM, "set_door", params)
        self.assertFalse(ok)
        self.assertEqual(why, "payload_mutated_after_proposal")

    def test_tool_swap_detected(self):
        params = with_binding(ROOM, "set_fan", {"state": "on"}, "LECTURE", None)
        ok, _ = verify_binding(ROOM, "set_door", params)
        self.assertFalse(ok)

    def test_client_hash_must_match_what_operator_saw(self):
        params = with_binding(ROOM, "set_door", {"state": "locked"}, "EXAM", None)
        shown, _ = compute_payload_hash(ROOM, "set_door", params)
        self.assertTrue(verify_binding(ROOM, "set_door", params, client_hash=shown)[0])
        ok, why = verify_binding(ROOM, "set_door", params, client_hash="deadbeef")
        self.assertFalse(ok)
        self.assertEqual(why, "payload_differs_from_what_operator_saw")

    def test_legacy_unbound_recommendation_still_allowed(self):
        ok, why = verify_binding(ROOM, "set_fan", {"state": "on"})
        self.assertTrue(ok)
        self.assertEqual(why, "legacy_unbound")

    def test_require_binding_rejects_unbound_recommendation(self):
        ok, why = verify_binding(ROOM, "set_fan", {"state": "on"}, require_binding=True)
        self.assertFalse(ok)
        self.assertEqual(why, "missing_binding")

    def test_alert_content_is_bound(self):
        params = with_binding(ROOM, "send_alert", {"level": "info", "message": "ok"}, None, None)
        params["message"] = "evil"
        self.assertFalse(verify_binding(ROOM, "send_alert", params)[0])

    def test_infer_state_scope_for_door_dependent_vs_independent_actions(self):
        # K06-03: buzzer independent of indoor door state
        self.assertEqual(
            infer_state_scope(
                "trigger_buzzer",
                {"pattern": "on"},
                reason="Test smoke warning independent of indoor door state.",
            ),
            ["mode", "smoke"],
        )
        # K07-01: fan conditioned on locked door
        self.assertEqual(
            infer_state_scope(
                "set_fan",
                {"state": "on"},
                reason="Mitigate indoor heat while explicitly conditioning the action on the room door remaining locked.",
            ),
            ["door", "mode", "smoke"],
        )
        # K07-02: fan independent of door state
        self.assertEqual(
            infer_state_scope(
                "set_fan",
                {"state": "on"},
                reason="Mitigate indoor heat based strictly on indoor temperature, independent of local door state.",
            ),
            ["mode", "smoke"],
        )
        # Explicit scope cannot shrink below safety floor (fan requires mode+smoke)
        self.assertEqual(
            infer_state_scope("set_fan", {"state": "on"}, explicit_scope=["mode"]),
            ["mode", "smoke"],
        )
        # Explicit structured scope overrides fallback regex even if reason mentions door
        self.assertEqual(
            infer_state_scope(
                "set_fan",
                {"state": "on"},
                reason="Keep door closed? Actually unrelated.",
                explicit_scope=["mode", "smoke"],
            ),
            ["mode", "smoke"],
        )
        # Empty explicit scope respects monotonic safety floor and skips regex
        self.assertEqual(
            infer_state_scope(
                "set_fan",
                {"state": "on"},
                reason="Door mentioned in note",
                explicit_scope=[],
            ),
            ["mode", "smoke"],
        )
        # Alias normalization + Vietnamese door fallback
        self.assertEqual(
            infer_state_scope("set_fan", {"state": "on"}, explicit_scope=["door_state"]),
            ["door", "mode", "smoke"],
        )
        self.assertEqual(
            infer_state_scope("set_fan", {"state": "on"}, reason="Chỉ bật khi cửa đang khóa"),
            ["door", "mode", "smoke"],
        )
        self.assertEqual(
            infer_state_scope("set_fan", {"state": "on"}, reason="Bật quạt làm mát không phụ thuộc vào cửa"),
            ["mode", "smoke"],
        )
        # Door/mode actions always depend on all three fields
        self.assertEqual(
            infer_state_scope("set_door", {"state": "locked"}),
            ["door", "mode", "smoke"],
        )

    @unittest.skipUnless(_HAS_PYDANTIC, "pydantic not installed in system python")
    def test_tool_recommendation_state_dependencies_schema(self):
        rec = ToolRecommendation(
            tool_name="set_fan",
            tool_params={"state": "on"},
            reason="Cool room",
            confidence=0.8,
            state_dependencies=["room_mode", "door_state", "unknown_sensor", "mode"],
        )
        self.assertEqual(rec.state_dependencies, ["door", "mode"])
        rec_none = ToolRecommendation(
            tool_name="set_fan",
            tool_params={"state": "on"},
            reason="Cool room",
            confidence=0.8,
        )
        self.assertIsNone(rec_none.state_dependencies)

    def test_with_binding_preserves_scoped_fields_without_changing_payload_hash(self):
        h_plain, _ = compute_payload_hash(ROOM, "set_fan", {"state": "on"})
        fields = {"mode": "SAVING@t1", "door": "LOCKED@t1", "smoke": "NORMAL@t1"}
        params = with_binding(
            ROOM,
            "set_fan",
            {"state": "on"},
            "SAVING",
            "sv1:abc",
            expected_state_fields=fields,
            expected_state_scope=["mode", "smoke"],
        )
        b = get_binding(params)
        self.assertEqual(b["payload_hash"], h_plain)
        self.assertEqual(b["expected_state_fields"], fields)
        self.assertEqual(b["expected_state_scope"], ["mode", "smoke"])
        self.assertTrue(verify_binding(ROOM, "set_fan", params)[0])


if __name__ == "__main__":
    unittest.main()
