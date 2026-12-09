#!/usr/bin/python3
"""Unit and regression test suite for Omarchy REDMI Headphones Neo plugin (`0xakadev.redmi-neo`)."""

from __future__ import annotations

import ctypes
import importlib.machinery
import importlib.util
import io
import json
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import unittest

sys.dont_write_bytecode = True

ROOT_DIR = Path(__file__).resolve().parent.parent
BIN_DIR = ROOT_DIR / "bin"
if str(BIN_DIR) not in sys.path:
    sys.path.insert(0, str(BIN_DIR))

import protocol  # noqa: E402


def _load_redmid():
    loader = importlib.machinery.SourceFileLoader("redmid", str(BIN_DIR / "redmid"))
    spec = importlib.util.spec_from_loader("redmid", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    # Python 3.12 dataclasses(slots=True) resolve the class module via sys.modules.
    sys.modules["redmid"] = mod
    try:
        loader.exec_module(mod)
    except BaseException:
        sys.modules.pop("redmid", None)
        raise
    return mod


redmid = _load_redmid()


def _bind_mock_rcsp_session(daemon, mac: str = "A0:90:B5:F8:E2:A7"):
    from unittest import mock

    sent_frames: list[bytes] = []
    fake_sock = mock.Mock()
    fake_sock.sendall.side_effect = lambda data: sent_frames.append(data)
    with daemon._lock:
        epoch = daemon._session_epoch
        daemon.state["mac"] = mac
        daemon.state["bluetooth_connected"] = True
        daemon.state["connected"] = True
        daemon.state["rcsp_connected"] = True
        daemon._rfcomm_sock = fake_sock
        daemon._rfcomm_mac = mac
        daemon._rfcomm_epoch = epoch
        daemon._rfcomm_authenticated = True
    auth = protocol.CommandAuthSession(daemon._next_seq)
    auth.peer_verified = True
    auth.peer_challenged = True
    auth.authenticated = True
    session = redmid._BoundSession(sock=fake_sock, mac=mac, epoch=epoch)
    return session, auth, sent_frames, fake_sock


class TestSaferPlusAndAuth(unittest.TestCase):
    def test_safer_plus_encryption_deterministic(self) -> None:
        challenge = bytes(range(16))
        enc1 = protocol.safer_encrypt(challenge)
        enc2 = protocol.safer_encrypt(challenge)
        self.assertEqual(len(enc1), 16)
        self.assertEqual(enc1, enc2)
        self.assertNotEqual(enc1, challenge)

        resp = protocol.safer_challenge_response(challenge)
        self.assertEqual(len(resp), 16)
        self.assertNotEqual(resp, enc1)

        # Verify against real Redmi hardware capture vector
        hw_challenge = bytes.fromhex("9762e8a1836d32cc4b7b8605c553545f")
        hw_expected = bytes.fromhex("f7fe2d0211bab715efe4c33ac740574d")
        self.assertEqual(protocol.safer_challenge_response(hw_challenge), hw_expected)

    def test_mutual_auth_handshake_state_machine(self) -> None:
        seq_counter = 0

        def next_seq() -> int:
            nonlocal seq_counter
            seq_counter += 1
            return seq_counter

        challenge = bytes([0xAA] * 16)
        session = protocol.CommandAuthSession(next_seq, challenge_bytes=challenge)

        # Step 1: Host sends 0x50 challenge
        step1_raw = session.start()
        pkt1 = protocol.parse_frame(step1_raw)
        self.assertIsNotNone(pkt1)
        assert pkt1 is not None
        self.assertEqual(pkt1.flags, protocol.FLAG_REQUEST)
        self.assertEqual(pkt1.opcode, protocol.OP_AUTH_CHALLENGE)
        self.assertEqual(pkt1.payload, b"\x01" + challenge)
        self.assertEqual(session.stage, "wait_50_resp")

        # Step 2: Headset responds 0x04 0x50 -> Host sends 0xC4 0x51 (01 00)
        headset_50_resp = protocol.build_response(
            protocol.OP_AUTH_CHALLENGE,
            1,
            b"\x01" + protocol.safer_challenge_response(challenge),
        )
        pkt_resp = protocol.parse_frame(headset_50_resp)
        assert pkt_resp is not None
        replies = session.feed_packet(pkt_resp)
        self.assertEqual(len(replies), 1)
        pkt_51_req = protocol.parse_frame(replies[0])
        assert pkt_51_req is not None
        self.assertEqual(pkt_51_req.opcode, protocol.OP_AUTH_CONFIRM)
        self.assertEqual(pkt_51_req.payload, b"\x01\x00")
        self.assertEqual(session.stage, "wait_peer_50")

        # Step 3: Headset sends its own 0x50 challenge -> Host replies 0x04 0x50 with SAFER+ response
        peer_challenge = bytes([0x55] * 16)
        peer_50_req = protocol.build_request(protocol.OP_AUTH_CHALLENGE, 9, b"\x01" + peer_challenge, flags=0xC0)
        pkt_peer_50 = protocol.parse_frame(peer_50_req)
        assert pkt_peer_50 is not None
        replies = session.feed_packet(pkt_peer_50)
        self.assertEqual(len(replies), 1)
        pkt_host_50_resp = protocol.parse_frame(replies[0])
        assert pkt_host_50_resp is not None
        self.assertTrue(pkt_host_50_resp.is_response)
        self.assertEqual(pkt_host_50_resp.seq, 9)
        self.assertEqual(pkt_host_50_resp.payload, b"\x01" + protocol.safer_challenge_response(peer_challenge))

        # Step 4: Headset sends 0x51 pass (01 00) -> Host replies 0x04 0x51 (01) and marks authenticated
        peer_51_req = protocol.build_request(protocol.OP_AUTH_CONFIRM, 10, b"\x01\x00", flags=0xC0)
        pkt_peer_51 = protocol.parse_frame(peer_51_req)
        assert pkt_peer_51 is not None
        replies = session.feed_packet(pkt_peer_51)
        self.assertEqual(len(replies), 1)
        self.assertTrue(session.authenticated)
        self.assertEqual(session.stage, "done")


class TestRcspProtocolAndCommands(unittest.TestCase):
    def test_stream_parser_chunked_and_concatenated(self) -> None:
        f1 = protocol.build_set_anc_mode(1, "anc")
        f2 = protocol.build_set_eq_preset(2, "bass")
        stream = b"\x00\x99" + f1 + b"\xFF" + f2

        parser = protocol.RcspStreamParser()
        out = []
        for i in range(0, len(stream), 3):
            out.extend(parser.feed(stream[i : i + 3]))

        self.assertEqual(len(out), 2)
        self.assertEqual(out[0].opcode, protocol.OP_ANC)
        self.assertEqual(out[0].payload, b"\x02\x04\x01")
        self.assertEqual(out[1].opcode, protocol.OP_SET_CONFIG)
        self.assertEqual(out[1].payload, b"\x03\x00\x07\x05")

    def test_anc_and_config_roundtrips(self) -> None:
        # ANC strength level (Light = 1, Balanced = 0, Deep = 2)
        frame_deep = protocol.build_set_anc_level(5, "deep")
        pkt = protocol.parse_frame(frame_deep)
        assert pkt is not None
        parsed = protocol.parse_config_records(pkt.payload)
        self.assertEqual(parsed.get("anc_level"), "deep")

        # Transparency level (Enhance Voice = 1)
        frame_voice = protocol.build_set_trans_level(6, "voice")
        pkt_v = protocol.parse_frame(frame_voice)
        assert pkt_v is not None
        parsed_v = protocol.parse_config_records(pkt_v.payload)
        self.assertEqual(parsed_v.get("trans_level"), "voice")

        # Adaptive ANC (0x25)
        frame_adap = protocol.build_set_adaptive_anc(7, True)
        pkt_a = protocol.parse_frame(frame_adap)
        assert pkt_a is not None
        self.assertTrue(protocol.parse_config_records(pkt_a.payload).get("adaptive_anc"))

        # Multipoint (0x04) & Game Mode (0x2F)
        pkt_mp = protocol.parse_frame(protocol.build_set_multipoint(8, True))
        assert pkt_mp is not None
        self.assertTrue(protocol.parse_config_records(pkt_mp.payload).get("multipoint"))

        pkt_gm = protocol.parse_frame(protocol.build_set_game_mode(9, True))
        assert pkt_gm is not None
        self.assertTrue(protocol.parse_config_records(pkt_gm.payload).get("game_mode"))

        # 10-Band Custom EQ Curve (0x37) with negative & positive dB values
        bands = [-6, -3, -1, 0, 1, 2, 4, 6, -2, 3]
        pkt_eq = protocol.parse_frame(protocol.build_set_eq_curve(10, bands))
        assert pkt_eq is not None
        parsed_eq = protocol.parse_config_records(pkt_eq.payload)
        self.assertEqual(parsed_eq.get("eq_bands"), bands)

        # MFB Gesture (0x02) & ANC Cycle Mask (0x0A)
        pkt_gest = protocol.parse_frame(protocol.build_set_gesture(11, "double", "next"))
        assert pkt_gest is not None
        parsed_gest = protocol.parse_config_records(pkt_gest.payload)
        self.assertEqual(parsed_gest.get("gestures"), {"double": "next"})

        # Hardware 20-byte (4 x 5-byte) gesture response from REDMI Headphones Neo (0x50F0)
        hw_gest_payload = bytes.fromhex("160002000101000100010200050001030004000104000f")
        parsed_hw_gest = protocol.parse_config_records(hw_gest_payload)
        self.assertEqual(
            parsed_hw_gest.get("gestures"),
            {
                "single": "play_pause",
                "double": "next",
                "triple": "previous",
                "long": "anc_cycle",
            },
        )

        pkt_cycle = protocol.parse_frame(protocol.build_set_anc_cycle(12, "anc_trans"))
        assert pkt_cycle is not None
        parsed_cycle = protocol.parse_config_records(pkt_cycle.payload)
        self.assertEqual(parsed_cycle.get("anc_cycle"), "anc_trans")

    def test_device_info_and_report_status_parsing(self) -> None:
        # Device info: TLV 0x01 firmware (0x10, 0x24 -> 1.0.2.4), TLV 0x03 VID/PID (2717:50f0), TLV 0x07 battery (65% charging, 0x7f, 0x7f)
        tlvs = (
            b"\x03\x01\x10\x24"
            b"\x05\x03\x27\x17\x50\xF0"
            + bytes([0x04, 0x07, 65 | 0x80, 0x7F, 0x7F])
        )
        info = protocol.parse_device_info_tlvs(tlvs)
        self.assertEqual(info["firmware"], "1.0.2.4")
        self.assertEqual(info["vid"], "2717")
        self.assertEqual(info["pid"], "50f0")
        self.assertEqual(info["battery"], 65)
        self.assertTrue(info["charging"])

        # Report status (0x0E): TLV 0x00 battery (50%), TLV 0x04 ANC mode (0x01=ANC, 0x02=Deep)
        status_tlvs = bytes([0x04, 0x00, 50, 0x7F, 0x7F, 0x03, 0x04, 0x01, 0x02])
        status = protocol.parse_report_status_tlvs(status_tlvs)
        self.assertEqual(status["battery"], 50)
        self.assertFalse(status["charging"])
        self.assertEqual(status["anc"], "anc")
        self.assertEqual(status["anc_level"], "deep")

    def test_rcsp_zero_flag_response_and_bitmask_device_info(self) -> None:
        # Hardware responses with flags=0x00 must be recognized as responses (bit 7 == 0)
        raw_f3_resp = bytes.fromhex("fedcba00f30007000104000b0102ef")
        pkt = protocol.parse_frame(raw_f3_resp)
        self.assertIsNotNone(pkt)
        assert pkt is not None
        self.assertTrue(pkt.is_response)
        self.assertFalse(pkt.is_request_or_notify)
        self.assertEqual(pkt.status, 0x00)
        self.assertEqual(pkt.seq, 0x01)
        self.assertEqual(pkt.payload, bytes.fromhex("04000b0102"))
        cfg = protocol.parse_config_records(pkt.payload)
        self.assertEqual(cfg["anc"], "anc")
        self.assertEqual(cfg["anc_level"], "deep")
        self.assertNotIn("adaptive_anc", cfg)

        # Bitmask query for battery (bit 7 = 0x80) and ANC (bit 4 = 0x10)
        mask_batt = protocol.parse_frame(protocol.build_get_device_info_mask(3, protocol.DEV_INFO_BIT_BATTERY))
        assert mask_batt is not None
        self.assertEqual(mask_batt.payload, b"\x00\x00\x00\x80")

        # Hardware response for mask 4 (TLV 0x04 = constant ANC capability flag, NOT live mode)
        # and mask 7 (Battery 90% in slot 1)
        dev_anc = protocol.parse_device_info_tlvs(bytes.fromhex("020401"))
        self.assertTrue(dev_anc["anc_available"])
        self.assertNotIn("anc", dev_anc)
        dev_batt = protocol.parse_device_info_tlvs(bytes.fromhex("0407ff5aff"))
        self.assertEqual(dev_batt["battery"], 90)
        self.assertFalse(dev_batt["charging"])

    def test_hardware_eq_curve_and_transparency_mode_regressions(self) -> None:
        # Exact 0x37 custom EQ response captured from REDMI Headphones Neo (preset=0x0A, curve_idx=0x00, 2000Hz band 6)
        hw_custom_eq = bytes.fromhex(
            "270037010a060600000a003e01007d0200fa0301f40003e88107d0820fa0001f40012ee0023e8003"
        )
        parsed_custom = protocol.parse_config_records(hw_custom_eq)
        self.assertEqual(parsed_custom.get("eq_bands"), [1, 2, 3, 0, -1, -2, 0, 1, 2, 3])

        # Non-custom preset curve (e.g. Voice preset=0x01) must NOT overwrite custom eq_bands
        hw_voice_eq = bytes.fromhex(
            "2700370101060600000a003e06007d0600fa0601f40603e80607d0060fa0061f40062ee0063e8086"
        )
        parsed_voice = protocol.parse_config_records(hw_voice_eq)
        self.assertNotIn("eq_bands", parsed_voice)

        # CFG_EFFECT_STRENGTH (0x0B) in Transparency (02 00 or transient 02 02) must NOT clobber trans_level;
        # CFG_TRANS_MODE (0x23) is the authoritative Transparency sub-mode register.
        eff_trans_00 = protocol.parse_config_records(bytes.fromhex("04000b0200"))
        self.assertEqual(eff_trans_00, {"anc": "transparency"})
        eff_trans_02 = protocol.parse_config_records(bytes.fromhex("04000b0202"))
        self.assertEqual(eff_trans_02, {"anc": "transparency"})
        self.assertEqual(protocol.parse_config_records(bytes.fromhex("03002300")), {"trans_level": "regular"})
        self.assertEqual(protocol.parse_config_records(bytes.fromhex("03002301")), {"trans_level": "voice"})
        self.assertEqual(protocol.parse_config_records(bytes.fromhex("03002302")), {"trans_level": "ambient"})

    def test_stream_parsers_bound_memory_on_malformed_input(self) -> None:
        rcsp_parser = protocol.RcspStreamParser()
        # Feed 32 KiB of unframed header-like bytes without tail; internal buffer must stay bounded
        for _ in range(32):
            rcsp_parser.feed(protocol.FRAME_HEAD + b"\x04\xf3\x07\xd0" + (b"\xAA" * 1017))
        self.assertLessEqual(len(rcsp_parser._buf), protocol.RcspStreamParser.MAX_BUFFER_BYTES)

        fp_parser = protocol.FastPairStreamParser()
        for _ in range(32):
            fp_parser.feed(b"\x03\x03\x02\x00" + (b"\xBB" * 250))
        self.assertLessEqual(len(fp_parser._buf), protocol.FastPairStreamParser.MAX_BUFFER_BYTES)

    def test_live_redmi_neo_manufacturer_data_parsing(self) -> None:
        # Exact ManufacturerData captured from user's REDMI Headphones Neo (A0:90:B5:F8:E2:A7)
        mfg = {
            0x1727: bytes.fromhex("08030250f0b5f8e2a708"),
            0xFFFF: bytes.fromhex("16013a880e04327f7fd2e390a0b5a7e2f8d58c7ef46ad263e6c289"),
        }
        parsed = protocol.parse_manufacturer_data(mfg)
        self.assertEqual(parsed["vid"], "2717")
        self.assertEqual(parsed["pid"], "50f0")
        self.assertEqual(parsed["battery"], 50)
        self.assertFalse(parsed["charging"])
        self.assertTrue(parsed["battery_from_beacon"])

        # Exact Fast Pair Message Stream captured from user's REDMI Headphones Neo on RFCOMM Ch 5
        fp_stream = bytes.fromhex("030100034c298003020006639c00ddbd6f030300015a")
        fp_parsed = protocol.FastPairStreamParser().feed(fp_stream)
        self.assertEqual(fp_parsed["fastpair_model"], "4c2980")
        self.assertEqual(fp_parsed["ble_mac"], "63:9C:00:DD:BD:6F")
        self.assertEqual(fp_parsed["battery"], 90)
        self.assertFalse(fp_parsed["charging"])
        self.assertEqual(fp_parsed["battery_source"], "fastpair")


class TestUiSafetyAndQmlConventions(unittest.TestCase):
    def test_every_qml_text_sets_plaintext_format(self) -> None:
        panel_qml = (ROOT_DIR / "Panel.qml").read_text(encoding="utf-8")
        # Find every `Text {` block and ensure `textFormat: Text.PlainText` appears right inside it
        matches = list(re.finditer(r"\bText\s*\{", panel_qml))
        self.assertGreater(len(matches), 5)
        for m in matches:
            snippet = panel_qml[m.start() : m.start() + 260]
            self.assertIn(
                "textFormat: Text.PlainText",
                snippet,
                f"Text block at offset {m.start()} is missing textFormat: Text.PlainText:\n{snippet}",
            )

    def test_no_unwrapped_animation_durations_in_qml(self) -> None:
        panel_qml = (ROOT_DIR / "Panel.qml").read_text(encoding="utf-8")
        for m in re.finditer(r"duration\s*:\s*([^\n;}]+)", panel_qml):
            expr = m.group(1).strip()
            self.assertTrue(
                expr.startswith("Style.duration("),
                f"Animation duration must use Style.duration(ms), found: {expr}",
            )

    def test_model_js_neutralize_markup_regression(self) -> None:
        model_js = (ROOT_DIR / "Model.js").read_text(encoding="utf-8")
        self.assertIn("function neutralizeMarkup", model_js)
        self.assertIn("\\uFF1C", model_js)
        self.assertIn("\\uFF1E", model_js)
        self.assertIn("\\uFF06", model_js)

        # Simulate the exact JS replacement in Python to verify hostile strings are neutralized
        def py_neutralize(val: str) -> str:
            val = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", val)
            return val.replace("&", "\uFF06").replace("<", "\uFF1C").replace(">", "\uFF1E")

        hostile = '<img src="https://evil.example/track.png"><a href="http://x">REDMI & Neo\x07</a>'
        safe = py_neutralize(hostile)
        self.assertNotIn("<", safe)
        self.assertNotIn(">", safe)
        self.assertNotIn("&", safe)
        self.assertNotIn("\x07", safe)

    def test_shell_ipc_and_persistent_socket_in_qml(self) -> None:
        panel_qml = (ROOT_DIR / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("ShellIpc {", panel_qml)
        self.assertNotIn("IpcHandler {", panel_qml)
        self.assertIn("Socket {", panel_qml)
        self.assertIn("SplitParser {", panel_qml)

    def test_panel_carries_displayed_device_identity_in_ipc_and_cli_fallback(self) -> None:
        panel_qml = (ROOT_DIR / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("property string targetMac:", panel_qml)
        self.assertIn("property string rawUsbSinkName:", panel_qml)
        self.assertIn("payload.expected_mac = curMac", panel_qml)
        self.assertIn("payload.expected_sink = curSink", panel_qml)
        self.assertIn('prefixArgs.push("--device", curMac)', panel_qml)
        self.assertIn('prefixArgs.push("--sink", curSink)', panel_qml)
        self.assertIn("(a.expected_mac || \"\") !== (b.expected_mac || \"\")", panel_qml)
        self.assertIn("(a.expected_sink || \"\") !== (b.expected_sink || \"\")", panel_qml)
        self.assertIn("(a.expectedMac || \"\") !== (b.expectedMac || \"\")", panel_qml)
        self.assertIn("(a.expectedSink || \"\") !== (b.expectedSink || \"\")", panel_qml)
        self.assertIn("if (needsMac && curMac === \"\")", panel_qml)
        self.assertIn("if (isUsb && curSink === \"\")", panel_qml)

    def test_slider_gestures_bind_target_at_drag_start_and_cancel_on_switch(self) -> None:
        panel_qml = (ROOT_DIR / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("function captureTarget()", panel_qml)
        self.assertIn("function isTargetCurrent(boundTarget, cmd)", panel_qml)
        self.assertIn("function sendCtl(reqObj, cliArgs, isWrite, boundTarget)", panel_qml)
        self.assertIn("if (!panel.isTargetCurrent(boundTarget, cmd)) return;", panel_qml)
        self.assertIn("function setUsbVolume(pct, boundTarget)", panel_qml)
        self.assertIn("function setEqBand(index, gainDb, boundTarget)", panel_qml)

        def slider_block(slider_id: str) -> str:
            start = panel_qml.index(f"id: {slider_id}")
            end = panel_qml.index("Text {", start)
            return panel_qml[start:end]

        for slider_id, signal, call in (
            ("usbVolSlider", "onRawUsbSinkNameChanged", "panel.setUsbVolume(v, bound)"),
            ("bandSlider", "onTargetMacChanged", "panel.setEqBand(parent.index, v, bound)"),
        ):
            block = slider_block(slider_id)
            # Target captured when the drag starts, not at release
            self.assertIn("onDraggingChanged", block)
            self.assertIn("gestureTarget = panel.captureTarget()", block)
            # Target switch during an active drag cancels the gesture
            self.assertIn(f"function {signal}()", block)
            self.assertIn(f"if ({slider_id}.dragging) {slider_id}.gestureCancelled = true", block)
            self.assertIn("if (cancelled) return;", block)
            self.assertIn(call, block)

    def test_i18n_catalogs_have_matching_keys(self) -> None:
        en = json.loads((ROOT_DIR / "i18n" / "en.json").read_text(encoding="utf-8"))
        ar = json.loads((ROOT_DIR / "i18n" / "ar.json").read_text(encoding="utf-8"))
        self.assertEqual(set(en.keys()), set(ar.keys()))
        for k in en:
            self.assertIsInstance(en[k], str)
            self.assertIsInstance(ar[k], str)
            self.assertTrue(len(en[k]) > 0, f"Empty en.json value for {k}")
            self.assertTrue(len(ar[k]) > 0, f"Empty ar.json value for {k}")


class _FakeCFunc:
    def __init__(self, fn):
        self._fn = fn
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self._fn(*args)


class _FakeLibBluetooth:
    """Fake libbluetooth.so.3 harness tracking every SDP list, record, and session allocation."""

    def __init__(self, records_ports: list[int], search_err: int = 0, raise_on_port: bool = False):
        self._records_ports = records_ports
        self._search_err = search_err
        self._raise_on_port = raise_on_port
        self._keepalive: list[object] = []
        self._next_list_id = 1
        self._ptr_to_list_id: dict[int, int] = {}

        self.active_lists: set[int] = set()
        self.freed_lists: list[int] = []
        self.active_records: set[int] = set()
        self.freed_records: list[int] = []
        self.access_proto_queries: list[int] = []
        self.requested_attr_ranges: list[int] = []
        self.closed_sessions: list[int] = []

        self.sdp_connect = _FakeCFunc(self._sdp_connect)
        self.sdp_close = _FakeCFunc(self._sdp_close)
        self.sdp_uuid128_create = _FakeCFunc(self._sdp_uuid128_create)
        self.sdp_uuid16_create = _FakeCFunc(self._sdp_uuid16_create)
        self.sdp_list_append = _FakeCFunc(self._sdp_list_append)
        self.sdp_list_free = _FakeCFunc(self._sdp_list_free)
        self.sdp_service_search_attr_req = _FakeCFunc(self._sdp_service_search_attr_req)
        self.sdp_get_access_protos = _FakeCFunc(self._sdp_get_access_protos)
        self.sdp_get_proto_port = _FakeCFunc(self._sdp_get_proto_port)
        self.sdp_record_free = _FakeCFunc(self._sdp_record_free)

    def _alloc_chain(self, values: list[int]) -> ctypes.POINTER(redmid._sdp_list_t):
        head = ctypes.POINTER(redmid._sdp_list_t)()
        prev = None
        nodes = []
        for val in values:
            node = redmid._sdp_list_t()
            node.data = ctypes.c_void_p(val)
            node.next = ctypes.POINTER(redmid._sdp_list_t)()
            ptr = ctypes.pointer(node)
            if prev is None:
                head = ptr
            else:
                prev.contents.next = ptr
            prev = ptr
            nodes.append(node)
        self._keepalive.extend(nodes)
        addr = ctypes.cast(head, ctypes.c_void_p).value or 0
        lid = self._next_list_id
        self._next_list_id += 1
        self._ptr_to_list_id[addr] = lid
        self.active_lists.add(lid)
        return head

    def _sdp_connect(self, _src, _dst, _flags):
        return 0x5E5510

    def _sdp_close(self, session):
        self.closed_sessions.append(int(session))

    def _sdp_uuid128_create(self, _u, _raw):
        return None

    def _sdp_uuid16_create(self, _u, _val):
        return None

    def _sdp_list_append(self, existing, data_ptr):
        assert not existing
        raw_addr = ctypes.cast(data_ptr, ctypes.c_void_p).value or 0
        return self._alloc_chain([raw_addr])

    def _sdp_list_free(self, lst, _free_fn):
        if not lst:
            return
        addr = ctypes.cast(lst, ctypes.c_void_p).value or 0
        lid = self._ptr_to_list_id.get(addr)
        assert lid is not None, f"Unknown or unallocated sdp_list_t freed: {addr:#x}"
        assert lid in self.active_lists, f"Double free of sdp_list_t id={lid}"
        self.active_lists.remove(lid)
        self.freed_lists.append(lid)

    def _sdp_service_search_attr_req(self, _sess, _search, _reqtype, attrid_list, rsp_out):
        val_ptr = ctypes.cast(attrid_list.contents.data, ctypes.POINTER(ctypes.c_uint32))
        self.requested_attr_ranges.append(int(val_ptr.contents.value))
        rec_handles = []
        for idx, _port in enumerate(self._records_ports, start=1):
            handle = 0x1000 + idx
            self.active_records.add(handle)
            rec_handles.append(handle)
        if rec_handles:
            chain = self._alloc_chain(rec_handles)
            ctypes.memmove(ctypes.addressof(rsp_out._obj), ctypes.addressof(chain), ctypes.sizeof(chain))  # type: ignore[attr-defined]
        return self._search_err

    def _sdp_get_access_protos(self, rec_handle, proto_out):
        rec_id = int(rec_handle)
        self.access_proto_queries.append(rec_id)
        idx = rec_id - 0x1001
        port = self._records_ports[idx]
        # Allocate two inner protocol descriptor sub-lists (e.g., L2CAP + RFCOMM)
        inner_l2cap = self._alloc_chain([0x0100])
        inner_rfcomm = self._alloc_chain([0x0003, port])
        outer = self._alloc_chain(
            [
                ctypes.cast(inner_l2cap, ctypes.c_void_p).value or 0,
                ctypes.cast(inner_rfcomm, ctypes.c_void_p).value or 0,
            ]
        )
        self._port_by_list_addr = getattr(self, "_port_by_list_addr", {})
        self._port_by_list_addr[ctypes.cast(outer, ctypes.c_void_p).value or 0] = port
        ctypes.memmove(ctypes.addressof(proto_out._obj), ctypes.addressof(outer), ctypes.sizeof(outer))  # type: ignore[attr-defined]
        return 0

    def _sdp_get_proto_port(self, proto_list, proto_uuid):
        assert proto_uuid == redmid.RFCOMM_UUID
        if self._raise_on_port:
            raise RuntimeError("simulated ctypes failure")
        addr = ctypes.cast(proto_list, ctypes.c_void_p).value or 0
        return self._port_by_list_addr[addr]

    def _sdp_record_free(self, rec_handle):
        rec_id = int(rec_handle)
        assert rec_id in self.active_records, f"Double or invalid free of sdp_record_t {rec_id:#x}"
        self.active_records.remove(rec_id)
        self.freed_records.append(rec_id)


class TestSdpRecordCleanup(unittest.TestCase):
    def test_frees_all_trailing_sdp_records_after_first_usable_channel(self) -> None:
        # First record already has RFCOMM channel 6; peer also returns 3 trailing records
        fake_bt = _FakeLibBluetooth(records_ports=[6, 9, 12, 0])
        ch = redmid.sdp_find_rfcomm_channel("A0:90:B5:F8:E2:A7", protocol.UUID_MIUI_SPP, libbt=fake_bt)
        self.assertEqual(ch, 6)
        # Every single returned record (0x1001..0x1004) MUST be freed
        self.assertEqual(fake_bt.freed_records, [0x1001, 0x1002, 0x1003, 0x1004])
        self.assertEqual(len(fake_bt.active_records), 0)
        # Trailing records should not even have access_protos allocated once channel is found
        self.assertEqual(fake_bt.access_proto_queries, [0x1001])
        # Every sdp_list_t (search_list, attrid_list, seq_list, outer + 2 inner proto_lists) MUST be freed
        self.assertEqual(len(fake_bt.active_lists), 0)
        self.assertEqual(fake_bt.closed_sessions, [0x5E5510])
        # Only attribute 0x0004 (ProtocolDescriptorList) is requested
        self.assertEqual(fake_bt.requested_attr_ranges, [0x00040004])

    def test_frees_all_sdp_records_on_exception_or_search_error(self) -> None:
        fake_exc = _FakeLibBluetooth(records_ports=[6, 8, 10], raise_on_port=True)
        ch = redmid.sdp_find_rfcomm_channel("A0:90:B5:F8:E2:A7", protocol.UUID_MIUI_SPP, libbt=fake_exc)
        self.assertIsNone(ch)
        self.assertEqual(fake_exc.freed_records, [0x1001, 0x1002, 0x1003])
        self.assertEqual(len(fake_exc.active_records), 0)
        self.assertEqual(len(fake_exc.active_lists), 0)
        self.assertEqual(fake_exc.closed_sessions, [0x5E5510])

        fake_err = _FakeLibBluetooth(records_ports=[6, 8], search_err=-1)
        ch_err = redmid.sdp_find_rfcomm_channel("A0:90:B5:F8:E2:A7", protocol.UUID_MIUI_SPP, libbt=fake_err)
        self.assertIsNone(ch_err)
        self.assertEqual(fake_err.freed_records, [0x1001, 0x1002])
        self.assertEqual(len(fake_err.active_records), 0)
        self.assertEqual(len(fake_err.active_lists), 0)
        self.assertEqual(fake_err.closed_sessions, [0x5E5510])


class TestDaemonStateSyncAndPipewireCodec(unittest.TestCase):
    def test_pipewire_a2dp_sink_aac_codec_parsing(self) -> None:
        from unittest import mock

        sample_pactl = (
            "Card #64\n"
            "\tName: bluez_card.A0_90_B5_F8_E2_A7\n"
            "\tProperties:\n"
            '\t\tapi.bluez5.address = "A0:90:B5:F8_E2:A7"\n'
            "\tProfiles:\n"
            "\t\toff: Off (sinks: 0, sources: 0, priority: 0, available: yes)\n"
            "\t\ta2dp-sink-sbc: High Fidelity Playback (A2DP Sink, codec SBC) (sinks: 1, sources: 0, priority: 131, available: yes)\n"
            "\t\ta2dp-sink: High Fidelity Playback (A2DP Sink, codec AAC) (sinks: 1, sources: 0, priority: 132, available: yes)\n"
            "\tActive Profile: a2dp-sink\n"
        )
        fake_proc = mock.Mock(returncode=0, stdout=sample_pactl)
        with mock.patch.object(redmid.subprocess, "run", return_value=fake_proc):
            info = redmid.query_audio_codec("A0:90:B5:F8:E2:A7")
        self.assertEqual(info, {"codec": "AAC", "profile": "A2DP"})

    def test_stale_read_rejection_and_dsp_settle_guard(self) -> None:
        from unittest import mock

        with mock.patch.object(redmid, "load_config", return_value={}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()
            session, auth, _sent_frames, _fake_sock = _bind_mock_rcsp_session(daemon)

            # Simulate a background read sent BEFORE a user write
            daemon._pending_reads[(session.epoch, 7)] = 100.0
            daemon._last_write_ts = 100.5
            daemon.state["anc"] = "off"

            stale_pkt = protocol.parse_frame(
                protocol.build_response(protocol.OP_GET_CONFIG, 7, bytes.fromhex("04000b0100"))
            )
            assert stale_pkt is not None
            daemon._handle_rcsp_packet(stale_pkt, auth, session)
            # Stale pre-write read must NOT revert "off" back to "anc"
            self.assertEqual(daemon.state["anc"], "off")

            # Simulate a read sent AFTER the user write across 256-seq wraparound
            now = redmid.time.monotonic()
            daemon._last_write_ts = now - 3.0
            daemon._pending_reads[(session.epoch, 7)] = now - 0.1
            fresh_pkt = protocol.parse_frame(
                protocol.build_response(protocol.OP_GET_CONFIG, 7, bytes.fromhex("04000b0200"))
            )
            assert fresh_pkt is not None
            daemon._handle_rcsp_packet(fresh_pkt, auth, session)
            self.assertEqual(daemon.state["anc"], "transparency")

            # During DSP_SETTLE_SEC right after a write, transitional ANC push notifications are ignored
            # while battery notifications still update in real time
            daemon._begin_write()
            daemon.state["anc"] = "off"
            ntf_pkt = protocol.parse_frame(
                protocol.build_request(
                    protocol.OP_REPORT_STATUS,
                    12,
                    bytes([0x04, 0x00, 77, 0x7F, 0x7F, 0x02, 0x04, 0x01]),
                    flags=0x80,
                )
            )
            assert ntf_pkt is not None
            daemon._handle_rcsp_packet(ntf_pkt, auth, session)
            self.assertEqual(daemon.state["anc"], "off")
            self.assertEqual(daemon.state["battery"], 77)

    def test_adaptive_anc_persists_across_live_strength_updates(self) -> None:
        from unittest import mock

        with mock.patch.object(redmid, "load_config", return_value={}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()
            session, auth, sent_frames, _fake_sock = _bind_mock_rcsp_session(daemon)

            # 1. Headset reports CFG_ADAPTIVE_ANC (0x25) = 0x01
            adap_on_pkt = protocol.parse_frame(
                protocol.build_response(protocol.OP_GET_CONFIG, daemon._next_seq(), bytes.fromhex("03002501"))
            )
            assert adap_on_pkt is not None
            daemon._handle_rcsp_packet(adap_on_pkt, auth, session)
            self.assertTrue(daemon.state["adaptive_anc"])

            # 2. Headset adapts in real time and reports CFG_EFFECT_STRENGTH (0x0B) = 0x01 (light)
            #    via poll response (0xF3) AND push notify (0xF4); adaptive_anc must stay True while anc_level updates
            daemon._last_write_ts = redmid.time.monotonic() - 3.0
            eff_light_pkt = protocol.parse_frame(
                protocol.build_response(protocol.OP_GET_CONFIG, daemon._next_seq(), bytes.fromhex("04000b0101"))
            )
            assert eff_light_pkt is not None
            daemon._handle_rcsp_packet(eff_light_pkt, auth, session)
            self.assertTrue(daemon.state["adaptive_anc"])
            self.assertEqual(daemon.state["anc"], "anc")
            self.assertEqual(daemon.state["anc_level"], "light")

            # Unsolicited 0xF4 notify changing adapted level to deep also triggers a 0x25 verification read
            ntf_deep = protocol.parse_frame(
                protocol.build_request(protocol.OP_NOTIFY_CONFIG, 42, bytes.fromhex("04000b0102"), flags=0x80)
            )
            assert ntf_deep is not None
            daemon._handle_rcsp_packet(ntf_deep, auth, session)
            self.assertTrue(daemon.state["adaptive_anc"])
            self.assertEqual(daemon.state["anc_level"], "deep")
            self.assertTrue(
                any(
                    (p := protocol.parse_frame(f)) is not None
                    and p.opcode == protocol.OP_GET_CONFIG
                    and p.payload == b"\x00\x25"
                    for f in sent_frames
                )
            )

            # 3. OP_REPORT_STATUS (0x0E) with TLV 0x04 = 0x01 0x00 (balanced) does not clear adaptive_anc
            ntf_status = protocol.parse_frame(
                protocol.build_request(protocol.OP_REPORT_STATUS, 43, bytes.fromhex("03040100"), flags=0x80)
            )
            assert ntf_status is not None
            daemon._handle_rcsp_packet(ntf_status, auth, session)
            self.assertTrue(daemon.state["adaptive_anc"])
            self.assertEqual(daemon.state["anc_level"], "balanced")

            # 4. Headset reports CFG_ADAPTIVE_ANC (0x25) = 0x00 -> adaptive_anc turns False in real time
            adap_off_pkt = protocol.parse_frame(
                protocol.build_response(protocol.OP_GET_CONFIG, daemon._next_seq(), bytes.fromhex("03002500"))
            )
            assert adap_off_pkt is not None
            daemon._handle_rcsp_packet(adap_off_pkt, auth, session)
            self.assertFalse(daemon.state["adaptive_anc"])

            # 5. _query_live_status includes CFG_ADAPTIVE_ANC (0x25)
            sent_frames.clear()
            daemon._query_live_status(session, full=False)
            op_cfg_ids = [
                p.payload
                for f in sent_frames
                if (p := protocol.parse_frame(f)) is not None and p.opcode == protocol.OP_GET_CONFIG
            ]
            self.assertIn(b"\x00\x25", op_cfg_ids)
            self.assertIn(b"\x00\x0b", op_cfg_ids)

            # 6. Manual anc-level write always sends CFG_ADAPTIVE_ANC=0 even if cached adaptive_anc was False
            sent_frames.clear()
            daemon.state["adaptive_anc"] = False
            daemon.handle_command({"cmd": "anc-level", "level": "deep"})
            set_payloads = [
                p.payload
                for f in sent_frames
                if (p := protocol.parse_frame(f)) is not None and p.opcode == protocol.OP_SET_CONFIG
            ]
            self.assertIn(b"\x03\x00\x25\x00", set_payloads)
            self.assertIn(b"\x04\x00\x0b\x01\x02", set_payloads)


class TestUsbCableMode(unittest.TestCase):
    def test_sysfs_usb_detection_and_alsa_stream0_parsing(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Interface dir (with ':') must be ignored even if it had vendor/product files
            iface_dir = root / "1-5:1.0"
            iface_dir.mkdir()
            (iface_dir / "idVendor").write_text("2717\n", encoding="utf-8")
            (iface_dir / "idProduct").write_text("50f0\n", encoding="utf-8")

            # Other unrelated USB device
            other = root / "1-1"
            other.mkdir()
            (other / "idVendor").write_text("062a\n", encoding="utf-8")
            (other / "idProduct").write_text("5918\n", encoding="utf-8")

            # Actual REDMI Headphones Neo USB device
            dev = root / "1-5"
            dev.mkdir()
            (dev / "idVendor").write_text("2717\n", encoding="utf-8")
            (dev / "idProduct").write_text("50f0\n", encoding="utf-8")
            (dev / "authorized").write_text("1\n", encoding="utf-8")
            (dev / "product").write_text("REDMI Headphones Neo\n", encoding="utf-8")
            (dev / "manufacturer").write_text("Generic\n", encoding="utf-8")
            (dev / "serial").write_text("73670/CEAGDF6QT0\n", encoding="utf-8")
            (dev / "bcdDevice").write_text("2681\n", encoding="utf-8")
            (dev / "bMaxPower").write_text("300mA\n", encoding="utf-8")
            (dev / "power").mkdir()
            (dev / "power" / "connected_duration").write_text("1001761\n", encoding="utf-8")

            found = redmid.query_usb_redmi_neo(sysfs_usb_root=root)
            self.assertIsNotNone(found)
            assert found is not None
            self.assertEqual(found["vid"], "2717")
            self.assertEqual(found["pid"], "50f0")
            self.assertEqual(found["product"], "REDMI Headphones Neo")
            self.assertEqual(found["serial"], "73670/CEAGDF6QT0")
            self.assertEqual(found["max_power"], "300mA")
            self.assertEqual(found["connected_duration_ms"], 1001761)

            # Unauthorized USB device must be ignored
            (dev / "authorized").write_text("0\n", encoding="utf-8")
            self.assertIsNone(redmid.query_usb_redmi_neo(sysfs_usb_root=root))

        stream0 = (
            "Generic REDMI Headphones Neo at usb-0000:00:14.0-5, full speed : USB Audio\n\n"
            "Playback:\n"
            "  Status: Running\n"
            "    Interface = 1\n"
            "    Altset = 1\n"
            "    Packet Size = 432\n"
            "    Momentary freq = 48000 Hz (0x30.0000)\n"
            "  Interface 1\n"
            "    Altset 1\n"
            "    Format: S24_3LE\n"
            "    Channels: 2\n"
            "    Rates: 44100, 48000, 96000\n"
            "    Bits: 24\n"
            "  Interface 1\n"
            "    Altset 2\n"
            "    Format: S16_LE\n"
            "    Channels: 2\n"
            "    Rates: 44100, 48000, 96000\n"
            "    Bits: 16\n"
        )
        parsed = redmid._parse_alsa_stream0(stream0)
        self.assertEqual(parsed["status"], "Running")
        self.assertEqual(parsed["codec"], "PCM 24-bit/48kHz")

        pactl_sinks = (
            "Sink #56\n"
            "\tName: alsa_output.usb-Generic_REDMI_Headphones_Neo_73670_CEAGDF6QT0-00.analog-stereo\n"
            "\tSample Specification: s24le 2ch 48000Hz\n"
            "\tMute: no\n"
            "\tVolume: front-left: 29488 /  45% / -20.81 dB,   front-right: 29488 /  45% / -20.81 dB\n"
            "\tProperties:\n"
            '\t\tdevice.vendor.id = "0x2717"\n'
            '\t\tdevice.product.id = "0x50f0"\n'
        )
        pactl_cards = (
            "Card #57\n"
            "\tName: alsa_card.usb-Generic_REDMI_Headphones_Neo_73670_CEAGDF6QT0-00\n"
            "\tProperties:\n"
            '\t\tdevice.vendor.id = "0x2717"\n'
            '\t\tdevice.product.id = "0x50f0"\n'
            "\tActive Profile: output:analog-stereo+input:analog-stereo\n"
        )
        pw = redmid._parse_pactl_usb_audio(
            pactl_sinks,
            pactl_cards,
            "alsa_output.usb-Generic_REDMI_Headphones_Neo_73670_CEAGDF6QT0-00.analog-stereo",
        )
        self.assertEqual(
            pw,
            {
                "codec": "PCM 24-bit/48kHz",
                "profile": "USB-C Duplex",
                "sink_name": "alsa_output.usb-Generic_REDMI_Headphones_Neo_73670_CEAGDF6QT0-00.analog-stereo",
                "volume": 45,
                "muted": False,
                "is_default": True,
            },
        )

    def test_daemon_usb_cable_state_charging_and_unplug(self) -> None:
        from unittest import mock

        usb_info = {
            "vid": "2717",
            "pid": "50f0",
            "product": "REDMI Headphones Neo",
            "manufacturer": "Generic",
            "serial": "73670/CEAGDF6QT0",
            "bcd_device": "2681",
            "max_power": "300mA",
            "sysfs_path": "/nonexistent/sys/bus/usb/devices/1-5",
            "connected_duration_ms": 0,
        }
        bt_dev = {
            "path": "/org/bluez/hci0/dev_A0_90_B5_F8_E2_A7",
            "mac": "A0:90:B5:F8:E2:A7",
            "name": "REDMI Headphones Neo",
            "alias": "REDMI Headphones Neo",
            "connected": False,
            "paired": True,
            "uuids": [],
            "bluez_battery": None,
            "beacon_battery": None,
            "beacon_charging": False,
            "vid": None,
            "pid": None,
            "is_redmi_neo": True,
        }

        saved_cfg: dict[str, object] = {}
        with mock.patch.object(
            redmid,
            "load_config",
            return_value={
                "last_battery": 10,
                "anc": "anc",
                "anc_level": "deep",
                "adaptive_anc": True,
                "eq": "voice",
            },
        ), mock.patch.object(
            redmid, "save_config", side_effect=lambda d: saved_cfg.update(d)
        ), mock.patch.object(redmid, "query_sysfs_usb_battery", return_value=None), mock.patch.object(
            redmid, "query_upower_usb_battery", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()

            with mock.patch.object(redmid, "query_usb_redmi_neo", return_value=usb_info), mock.patch.object(
                redmid, "query_bluez_devices", return_value=[bt_dev]
            ), mock.patch.object(
                redmid,
                "query_usb_audio_info",
                return_value={
                    "codec": "PCM 24-bit/48kHz",
                    "profile": "USB-C Duplex",
                    "sink_name": "alsa_output.usb-Generic_REDMI_Headphones_Neo_73670_CEAGDF6QT0-00.analog-stereo",
                    "volume": 45,
                    "muted": False,
                    "is_default": True,
                },
            ):
                daemon.refresh_bluez(force_codec=True)

            snap = daemon._snapshot_state()
            self.assertTrue(snap["connected"])
            self.assertTrue(snap["usb_connected"])
            self.assertFalse(snap["bluetooth_connected"])
            self.assertEqual(snap["connection_type"], "usb")
            self.assertTrue(snap["charging"])
            self.assertTrue(snap["usb_charging"])
            # No live source exists on the cable: the CC/CV estimator anchors to the pre-cable 10%
            self.assertEqual(snap["battery"], 10)
            self.assertTrue(snap["battery_estimated"])
            self.assertEqual(snap["battery_source"], "usb_estimated")
            self.assertEqual(snap["usb_charge_anchor"], 10)
            self.assertEqual(snap["usb_charge_eta_minutes"], 110)
            self.assertEqual(snap["codec"], "PCM 24-bit/48kHz")
            self.assertEqual(snap["profile"], "USB-C Duplex")
            self.assertEqual(snap["usb_volume"], 45)
            self.assertTrue(snap["usb_default_audio"])
            # Default mode on cable must be Off (ANC) and Balanced (EQ), and neither can be used
            self.assertEqual(snap["anc"], "off")
            self.assertFalse(snap["anc_available"])
            self.assertFalse(snap["adaptive_anc"])
            self.assertEqual(snap["eq"], "balanced")
            self.assertFalse(snap["eq_available"])
            # Persisted BT ANC / EQ / battery preferences must not be clobbered by USB-only mode
            self.assertEqual(saved_cfg.get("anc"), "anc")
            self.assertEqual(saved_cfg.get("anc_level"), "deep")
            self.assertEqual(saved_cfg.get("eq"), "voice")
            self.assertEqual(saved_cfg.get("last_battery"), 10)

            # 30 minutes later on the cable (kernel connected_duration) the estimate has advanced to 40%
            usb_info["connected_duration_ms"] = 30 * 60 * 1000
            with mock.patch.object(redmid, "query_usb_redmi_neo", return_value=usb_info), mock.patch.object(
                redmid, "query_bluez_devices", return_value=[bt_dev]
            ), mock.patch.object(
                redmid,
                "query_usb_audio_info",
                return_value={
                    "codec": "PCM 24-bit/48kHz",
                    "profile": "USB-C Duplex",
                    "sink_name": "alsa_output.usb-Generic_REDMI_Headphones_Neo_73670_CEAGDF6QT0-00.analog-stereo",
                    "volume": 45,
                    "muted": False,
                    "is_default": True,
                },
            ):
                daemon.refresh_bluez(force_codec=True)
            snap_later = daemon._snapshot_state()
            self.assertEqual(snap_later["battery"], 40)
            self.assertEqual(snap_later["usb_charge_gain"], 30)
            self.assertEqual(snap_later["usb_charge_eta_minutes"], 80)

            # Hardware write without Bluetooth RCSP must keep ANC off and report a clear error
            res = daemon.handle_command({"cmd": "anc", "mode": "anc"})
            self.assertEqual(res["anc"], "off")
            self.assertIn("USB-C cable", res["error"])

            # Disconnect over USB-only must not invoke bluez_connect_device
            with mock.patch.object(redmid, "query_usb_redmi_neo", return_value=usb_info), mock.patch.object(
                redmid, "query_bluez_devices", return_value=[bt_dev]
            ), mock.patch.object(redmid, "bluez_connect_device") as mock_bt_conn:
                res_disc = daemon.handle_command({"cmd": "disconnect"})
                mock_bt_conn.assert_not_called()
                self.assertIn("USB-C", res_disc["error"])

            # Unplugging cable clears connected, charging, and codec, and restores BT ANC/EQ/battery cache
            with mock.patch.object(redmid, "query_usb_redmi_neo", return_value=None), mock.patch.object(
                redmid, "query_bluez_devices", return_value=[bt_dev]
            ):
                daemon.refresh_bluez(force_codec=False)

            snap_after = daemon._snapshot_state()
            self.assertFalse(snap_after["connected"])
            self.assertFalse(snap_after["usb_connected"])
            self.assertEqual(snap_after["connection_type"], "none")
            self.assertFalse(snap_after["charging"])
            self.assertFalse(snap_after["usb_charging"])
            self.assertIsNone(snap_after["codec"])
            self.assertEqual(snap_after["battery"], 40)
            self.assertTrue(snap_after["battery_estimated"])
            self.assertEqual(snap_after["battery_source"], "cached")
            self.assertTrue(snap_after["anc_available"])
            self.assertEqual(snap_after["anc"], "anc")
            self.assertTrue(snap_after["eq_available"])
            self.assertEqual(snap_after["eq"], "voice")


class TestIpcSubscribeAndBroadcast(unittest.TestCase):
    def test_subscribe_bidirectional_commands_and_deduped_broadcasts(self) -> None:
        from unittest import mock

        bt_dev = {
            "path": "/org/bluez/hci0/dev_A0_90_B5_F8_E2_A7",
            "mac": "A0:90:B5:F8:E2:A7",
            "name": "REDMI Headphones Neo",
            "alias": "REDMI Headphones Neo",
            "connected": True,
            "paired": True,
            "uuids": [protocol.UUID_MIUI_SPP],
            "bluez_battery": None,
            "beacon_battery": None,
            "beacon_charging": False,
            "vid": "2717",
            "pid": "50f0",
            "is_redmi_neo": True,
        }

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            redmid, "load_config", return_value={}
        ), mock.patch.object(redmid, "save_config", return_value=None), mock.patch.object(
            redmid, "query_usb_redmi_neo", return_value=None
        ), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[bt_dev]
        ), mock.patch.object(
            redmid, "query_audio_codec", return_value={"codec": "AAC", "profile": "A2DP"}
        ):
            daemon = redmid.RedmiNeoDaemon()
            daemon._rfcomm_sock = mock.Mock()
            daemon._rfcomm_mac = "A0:90:B5:F8:E2:A7"
            daemon._rfcomm_authenticated = True
            daemon.state["mac"] = "A0:90:B5:F8:E2:A7"
            daemon.state["bluetooth_connected"] = True
            daemon.state["connected"] = True
            daemon.state["rcsp_connected"] = True

            sock_path = Path(tmp) / "test-redmi.sock"
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(2)

            def _accept_once() -> None:
                conn, _ = srv.accept()
                redmid._handle_client(conn, daemon)

            t = threading.Thread(target=_accept_once, daemon=True)
            t.start()

            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(3.0)
            client.connect(str(sock_path))
            reader = client.makefile("r", encoding="utf-8")
            try:
                # 1. Subscribe and verify initial snapshot echoes gen=1
                client.sendall(b'{"cmd":"subscribe","gen":1}\n')
                init_line = json.loads(reader.readline())
                self.assertEqual(init_line["gen"], 1)
                self.assertTrue(init_line["connected"])
                self.assertFalse(init_line["multipoint"])

                # 2. Send mutating command over same persistent socket and verify gen=2 reply
                client.sendall(b'{"cmd":"multipoint","enabled":true,"gen":2}\n')
                reply_line = json.loads(reader.readline())
                self.assertEqual(reply_line["gen"], 2)
                self.assertTrue(reply_line["multipoint"])

                # 3. Real-time push update from RCSP parser reaches subscriber immediately
                bound_sess = redmid._BoundSession(
                    sock=daemon._rfcomm_sock,
                    mac="A0:90:B5:F8:E2:A7",
                    epoch=daemon._rfcomm_epoch,
                )
                daemon._apply_parsed_updates({"battery": 88}, bound_sess)
                push_line = json.loads(reader.readline())
                self.assertEqual(push_line["battery"], 88)
                self.assertNotIn("gen", push_line)

                # 4. Duplicate identical state broadcast is suppressed
                daemon._notify_subscribers()
                client.settimeout(0.15)
                with self.assertRaises((TimeoutError, socket.timeout)):
                    reader.readline()
            finally:
                daemon._stop_event.set()
                try:
                    reader.close()
                except Exception:
                    pass
                client.close()
                srv.close()
                t.join(timeout=2.0)


class TestLocaleAndQueryCompleteness(unittest.TestCase):
    def test_run_cmd_forces_c_locale(self) -> None:
        from unittest import mock

        fake_proc = mock.Mock(returncode=0, stdout="")
        with mock.patch.object(redmid.subprocess, "run", return_value=fake_proc) as mock_run:
            redmid._run_cmd(["pactl", "list", "cards"], timeout=1.5)
        mock_run.assert_called_once()
        env = mock_run.call_args.kwargs["env"]
        self.assertEqual(env["LC_ALL"], "C")
        self.assertEqual(env["LANG"], "C")

    def test_auto_answer_is_queried_in_initial_and_full_live_sync(self) -> None:
        from unittest import mock

        with mock.patch.object(redmid, "load_config", return_value={}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()
            session, _auth, sent_frames, _fake_sock = _bind_mock_rcsp_session(daemon)

            daemon._query_initial_device_state(session)
            init_cfg_ids = [
                p.payload
                for f in sent_frames
                if (p := protocol.parse_frame(f)) is not None and p.opcode == protocol.OP_GET_CONFIG
            ]
            self.assertIn(b"\x00\x03", init_cfg_ids)

            sent_frames.clear()
            daemon._query_live_status(session, full=True)
            live_cfg_ids = [
                p.payload
                for f in sent_frames
                if (p := protocol.parse_frame(f)) is not None and p.opcode == protocol.OP_GET_CONFIG
            ]
            self.assertIn(b"\x00\x03", live_cfg_ids)


class TestRedmictlCliValidation(unittest.TestCase):
    def test_cli_help_and_validation(self) -> None:
        from contextlib import redirect_stdout

        loader = importlib.machinery.SourceFileLoader("redmictl", str(BIN_DIR / "redmictl"))
        spec = importlib.util.spec_from_loader("redmictl", loader)
        assert spec is not None
        redmictl = importlib.util.module_from_spec(spec)
        loader.exec_module(redmictl)

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = redmictl.main(["--help"])
        self.assertEqual(rc, 0)
        self.assertIn("redmictl watch", buf.getvalue())

        self.assertEqual(redmictl.build_command_from_argv(["anc", "cycle"]), {"cmd": "anc", "mode": "cycle"})
        self.assertEqual(redmictl.build_command_from_argv(["usb-volume", "42"]), {"cmd": "usb-volume", "volume": 42})
        self.assertEqual(
            redmictl.build_command_from_argv(["eq-bands", "1,-2,3"]),
            {"cmd": "eq-bands", "bands": [1, -2, 3, 0, 0, 0, 0, 0, 0, 0]},
        )
        self.assertEqual(
            redmictl.build_command_from_argv(["--device", "a0:90:b5:f8:e2:a7", "anc", "anc"]),
            {"cmd": "anc", "mode": "anc", "expected_mac": "A0:90:B5:F8:E2:A7"},
        )
        self.assertEqual(
            redmictl.build_command_from_argv(["--device=a0:90:b5:f8:e2:a7", "disconnect"]),
            {
                "cmd": "disconnect",
                "mac": "A0:90:B5:F8:E2:A7",
                "expected_mac": "A0:90:B5:F8:E2:A7",
            },
        )
        self.assertEqual(
            redmictl.build_command_from_argv(["--device", "A0:90:B5:F8:E2:A7", "eq-bands", "-6,-3,0"]),
            {
                "cmd": "eq-bands",
                "bands": [-6, -3, 0, 0, 0, 0, 0, 0, 0, 0],
                "expected_mac": "A0:90:B5:F8:E2:A7",
            },
        )
        self.assertEqual(
            redmictl.build_command_from_argv(["--sink", "alsa_output.usb-Redmi-00.analog-stereo", "usb-volume", "55"]),
            {
                "cmd": "usb-volume",
                "volume": 55,
                "expected_sink": "alsa_output.usb-Redmi-00.analog-stereo",
            },
        )

        bad_mac_buf = io.StringIO()
        with redirect_stdout(bad_mac_buf):
            rc_bad_mac = redmictl.main(["--device", "bad-mac", "anc", "anc"])
        self.assertEqual(rc_bad_mac, 2)
        self.assertIn("Invalid Bluetooth MAC", json.loads(bad_mac_buf.getvalue())["error"])

        err_buf = io.StringIO()
        with redirect_stdout(err_buf):
            rc_bad_num = redmictl.main(["usb-volume", "nope"])
        self.assertEqual(rc_bad_num, 2)
        self.assertIn("error", json.loads(err_buf.getvalue()))

        unk_buf = io.StringIO()
        with redirect_stdout(unk_buf):
            rc_unk = redmictl.main(["bogus"])
        self.assertEqual(rc_unk, 2)
        self.assertIn("Unknown command", json.loads(unk_buf.getvalue())["error"])


class TestSessionBindingAndAuthEnforcement(unittest.TestCase):
    @staticmethod
    def _bt_device(
        mac: str,
        name: str,
        *,
        connected: bool,
        paired: bool = True,
        is_redmi_neo: bool,
        uuids: list[str] | None = None,
    ) -> dict[str, object]:
        return {
            "path": f"/org/bluez/hci0/dev_{mac.replace(':', '_')}",
            "mac": mac,
            "name": name,
            "alias": name,
            "connected": connected,
            "paired": paired,
            "uuids": uuids if uuids is not None else ([protocol.UUID_MIUI_SPP] if is_redmi_neo else []),
            "bluez_battery": None,
            "beacon_battery": None,
            "beacon_charging": False,
            "vid": "2717" if is_redmi_neo else None,
            "pid": "50f0" if is_redmi_neo else None,
            "is_redmi_neo": is_redmi_neo,
        }

    def test_ignores_unrelated_connected_bluez_devices_and_rejects_unsupported_use_connect(self) -> None:
        from unittest import mock

        mouse = self._bt_device("11:22:33:44:55:66", "MX Master 3S", connected=True, is_redmi_neo=False)
        neo = self._bt_device("A0:90:B5:F8:E2:A7", "REDMI Headphones Neo", connected=False, is_redmi_neo=True)

        # Case 1: Only unrelated connected device exists -> must not select it or start RFCOMM
        with mock.patch.object(
            redmid, "load_config", return_value={"mac": mouse["mac"]}
        ), mock.patch.object(redmid, "save_config", return_value=None), mock.patch.object(
            redmid, "query_usb_redmi_neo", return_value=None
        ), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[mouse]
        ), mock.patch.object(
            redmid, "query_audio_codec"
        ) as mock_codec, mock.patch.object(
            redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"
        ) as mock_worker, mock.patch.object(
            redmid, "bluez_connect_device"
        ) as mock_bt_conn:
            daemon = redmid.RedmiNeoDaemon()
            daemon.refresh_bluez(force_codec=True)
            snap = daemon._snapshot_state()
            self.assertEqual(snap["mac"], "")
            self.assertFalse(snap["bluetooth_connected"])
            self.assertFalse(snap["connected"])
            mock_codec.assert_not_called()
            mock_worker.assert_not_called()

            # Reject unsupported MAC in `use` and `connect`
            res_use = daemon.handle_command({"cmd": "use", "mac": mouse["mac"]})
            self.assertEqual(res_use["mac"], "")
            self.assertIn("not a supported", res_use["error"])

            res_conn = daemon.handle_command({"cmd": "connect", "mac": mouse["mac"]})
            self.assertIn("Unsupported", res_conn["error"])
            mock_bt_conn.assert_not_called()

            res_bad = daemon.handle_command({"cmd": "use", "mac": "not-a-mac"})
            self.assertIn("Invalid Bluetooth MAC", res_bad["error"])

        # Case 2: Unrelated device is connected while supported headset is paired/disconnected -> selects Neo only
        with mock.patch.object(
            redmid, "load_config", return_value={"mac": mouse["mac"]}
        ), mock.patch.object(redmid, "save_config", return_value=None), mock.patch.object(
            redmid, "query_usb_redmi_neo", return_value=None
        ), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[mouse, neo]
        ), mock.patch.object(
            redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"
        ) as mock_worker:
            daemon = redmid.RedmiNeoDaemon()
            daemon.refresh_bluez(force_codec=True)
            snap = daemon._snapshot_state()
            self.assertEqual(snap["mac"], neo["mac"])
            self.assertFalse(snap["bluetooth_connected"])
            mock_worker.assert_not_called()

    def test_discards_in_flight_and_active_rfcomm_sessions_on_device_switch(self) -> None:
        from unittest import mock

        mac_a = "A0:90:B5:F8:E2:A7"
        mac_b = "A0:90:B5:F8:E2:B8"
        dev_a = self._bt_device(mac_a, "REDMI Neo A", connected=True, is_redmi_neo=True)
        dev_b = self._bt_device(mac_b, "REDMI Neo B", connected=True, is_redmi_neo=True)

        with mock.patch.object(redmid, "load_config", return_value={"mac": mac_a}), mock.patch.object(
            redmid, "save_config", return_value=None
        ), mock.patch.object(redmid, "query_usb_redmi_neo", return_value=None), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[dev_a, dev_b]
        ), mock.patch.object(
            redmid, "query_audio_codec", return_value={"codec": "AAC", "profile": "A2DP"}
        ):
            daemon = redmid.RedmiNeoDaemon()
            with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                daemon.refresh_bluez(force_codec=True)
                self.assertEqual(daemon.state["mac"], mac_a)
                epoch_a = daemon._session_epoch

            # 1. In-flight RFCOMM connect started for Headset A before switching to Headset B
            started_connect = threading.Event()
            release_connect = threading.Event()
            fake_sock_a = mock.Mock()

            def _slow_connect(_addr):
                started_connect.set()
                release_connect.wait(timeout=2.0)

            fake_sock_a.connect.side_effect = _slow_connect

            with mock.patch.object(redmid, "socket", wraps=socket) as mock_sock_mod, mock.patch.object(
                daemon, "_resolve_rfcomm_candidates", return_value=([6], None)
            ):
                mock_sock_mod.AF_BLUETOOTH = 31
                mock_sock_mod.BTPROTO_RFCOMM = 3
                mock_sock_mod.socket.return_value = fake_sock_a

                worker = threading.Thread(
                    target=daemon._connect_rfcomm_worker,
                    args=(mac_a, epoch_a),
                    daemon=True,
                )
                worker.start()
                self.assertTrue(started_connect.wait(timeout=2.0))

                # User switches to Headset B while Headset A's socket.connect() is still in flight
                with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                    daemon.handle_command({"cmd": "use", "mac": mac_b})
                    self.assertEqual(daemon.state["mac"], mac_b)
                    self.assertNotEqual(daemon._session_epoch, epoch_a)

                release_connect.set()
                worker.join(timeout=2.0)

            # Stale socket for Headset A must be closed and never installed on daemon
            self.assertIsNone(daemon._rfcomm_sock)
            self.assertNotEqual(daemon._rfcomm_mac, mac_a)
            fake_sock_a.close.assert_called()

            # 2. Active session bound to Headset A is detached immediately on switch to Headset B
            sock_active_a, peer_a = socket.socketpair()
            try:
                with daemon._lock:
                    daemon.state["mac"] = mac_a
                    daemon.state["bluetooth_connected"] = True
                    daemon._rfcomm_sock = sock_active_a
                    daemon._rfcomm_mac = mac_a
                    daemon._rfcomm_epoch = daemon._session_epoch
                    daemon._rfcomm_authenticated = True
                    daemon.state["rcsp_connected"] = True

                epoch_before_switch = daemon._rfcomm_epoch
                with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                    daemon.handle_command({"cmd": "use", "mac": mac_b})

                self.assertIsNone(daemon._rfcomm_sock)
                self.assertFalse(daemon._rfcomm_authenticated)
                self.assertFalse(daemon.state["rcsp_connected"])
                self.assertEqual(daemon.state["mac"], mac_b)

                # Late packet arriving on Headset A's detached socket must be ignored
                auth = protocol.CommandAuthSession(daemon._next_seq)
                auth.peer_verified = True
                auth.authenticated = True
                late_pkt = protocol.parse_frame(
                    protocol.build_request(protocol.OP_NOTIFY_CONFIG, 9, bytes.fromhex("04000b0102"), flags=0x80)
                )
                assert late_pkt is not None
                daemon.state["anc"] = "off"
                late_session = redmid._BoundSession(
                    sock=sock_active_a,
                    mac=mac_a,
                    epoch=epoch_before_switch,
                )
                daemon._handle_rcsp_packet(late_pkt, auth, late_session)
                self.assertEqual(daemon.state["anc"], "off")
            finally:
                try:
                    sock_active_a.close()
                except Exception:
                    pass
                try:
                    peer_a.close()
                except Exception:
                    pass

    def test_blocks_writes_and_data_until_safer_handshake_succeeds(self) -> None:
        from unittest import mock

        mac = "A0:90:B5:F8:E2:A7"
        dev = self._bt_device(mac, "REDMI Headphones Neo", connected=True, is_redmi_neo=True)
        daemon_sock, peer_sock = socket.socketpair()
        saved_cfg: dict[str, object] = {}

        with mock.patch.object(redmid, "load_config", return_value={"mac": mac}), mock.patch.object(
            redmid, "save_config", side_effect=lambda d: saved_cfg.update(d)
        ), mock.patch.object(redmid, "query_usb_redmi_neo", return_value=None), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[dev]
        ), mock.patch.object(
            redmid, "query_audio_codec", return_value={"codec": "AAC", "profile": "A2DP"}
        ):
            daemon = redmid.RedmiNeoDaemon()
            with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                daemon.refresh_bluez(force_codec=True)
            saved_cfg.clear()

            with daemon._lock:
                epoch = daemon._session_epoch
                daemon._rfcomm_sock = daemon_sock
                daemon._rfcomm_mac = mac
                daemon._rfcomm_epoch = epoch
                daemon._rfcomm_authenticated = False
                daemon.state["rcsp_connected"] = False

            sess_thread = threading.Thread(
                target=daemon._run_rcsp_session,
                args=(daemon_sock, mac, epoch),
                daemon=True,
            )
            sess_thread.start()

            try:
                peer_sock.settimeout(2.0)
                parser = protocol.RcspStreamParser()

                # Read host's initial 0x50 challenge
                pkt_host_50 = None
                while pkt_host_50 is None:
                    for p in parser.feed(peer_sock.recv(512)):
                        pkt_host_50 = p
                        break
                self.assertEqual(pkt_host_50.opcode, protocol.OP_AUTH_CHALLENGE)
                host_challenge = pkt_host_50.payload[1:17]

                # Before handshake finishes: send unauthenticated 0x0E status + 0xF4 notify (with ACK requested)
                unauth_status = protocol.build_request(
                    protocol.OP_REPORT_STATUS,
                    21,
                    bytes([0x04, 0x00, 42, 0x7F, 0x7F, 0x03, 0x04, 0x01, 0x02]),
                    flags=0xC0,
                )
                unauth_cfg = protocol.build_request(
                    protocol.OP_NOTIFY_CONFIG,
                    22,
                    bytes.fromhex("03000401"),
                    flags=0xC0,
                )
                peer_sock.sendall(unauth_status + unauth_cfg)

                # Control write before auth must fail cleanly without transmitting any control frame
                res_unauth = daemon.handle_command({"cmd": "multipoint", "enabled": True})
                self.assertFalse(res_unauth["multipoint"])
                self.assertFalse(res_unauth["rcsp_connected"])
                self.assertIn("not ready", res_unauth["error"])
                self.assertNotIn("multipoint", saved_cfg)

                # Peer must have received neither ACKs nor control writes while unauthenticated
                peer_sock.settimeout(0.15)
                with self.assertRaises((TimeoutError, socket.timeout)):
                    peer_sock.recv(512)
                self.assertIsNone(daemon.state["battery"])
                self.assertEqual(daemon.state["anc"], "off")
                self.assertFalse(daemon.state["rcsp_connected"])

                # Now complete the 4-way SAFER+ mutual authentication handshake
                peer_sock.settimeout(2.0)
                peer_sock.sendall(
                    protocol.build_response(
                        protocol.OP_AUTH_CHALLENGE,
                        pkt_host_50.seq or 0,
                        b"\x01" + protocol.safer_challenge_response(host_challenge),
                    )
                )
                pkt_host_51 = None
                while pkt_host_51 is None:
                    for p in parser.feed(peer_sock.recv(512)):
                        pkt_host_51 = p
                        break
                self.assertEqual(pkt_host_51.opcode, protocol.OP_AUTH_CONFIRM)

                peer_challenge = bytes([0x3C] * 16)
                peer_sock.sendall(
                    protocol.build_request(protocol.OP_AUTH_CHALLENGE, 30, b"\x01" + peer_challenge, flags=0xC0)
                )
                pkt_peer_50_resp = None
                while pkt_peer_50_resp is None:
                    for p in parser.feed(peer_sock.recv(512)):
                        pkt_peer_50_resp = p
                        break
                self.assertEqual(pkt_peer_50_resp.opcode, protocol.OP_AUTH_CHALLENGE)
                self.assertTrue(pkt_peer_50_resp.is_response)

                peer_sock.sendall(
                    protocol.build_request(protocol.OP_AUTH_CONFIRM, 31, b"\x01\x00", flags=0xC0)
                )

                # Wait for host 0x51 ACK and initial RCSP queries after auth completes
                seen_opcodes: list[int] = []
                deadline = redmid.time.monotonic() + 2.0
                while redmid.time.monotonic() < deadline and not daemon._rfcomm_authenticated:
                    try:
                        for p in parser.feed(peer_sock.recv(512)):
                            seen_opcodes.append(p.opcode)
                    except (TimeoutError, socket.timeout):
                        pass

                self.assertTrue(daemon._rfcomm_authenticated)
                self.assertTrue(daemon.state["rcsp_connected"])

                # Authenticated status notification & control write now succeed
                peer_sock.sendall(
                    protocol.build_request(
                        protocol.OP_REPORT_STATUS,
                        32,
                        bytes([0x04, 0x00, 81, 0x7F, 0x7F]),
                        flags=0x80,
                    )
                )
                deadline = redmid.time.monotonic() + 2.0
                while redmid.time.monotonic() < deadline and daemon.state["battery"] != 81:
                    redmid.time.sleep(0.02)
                self.assertEqual(daemon.state["battery"], 81)

                res_auth = daemon.handle_command({"cmd": "multipoint", "enabled": True})
                self.assertTrue(res_auth["multipoint"])
                self.assertIsNone(res_auth["error"])

                written_frames: list[protocol.RcspPacket] = []
                deadline = redmid.time.monotonic() + 2.0
                while redmid.time.monotonic() < deadline:
                    try:
                        written_frames.extend(parser.feed(peer_sock.recv(512)))
                        if any(
                            p.opcode == protocol.OP_SET_CONFIG and p.payload == b"\x03\x00\x04\x01"
                            for p in written_frames
                        ):
                            break
                    except (TimeoutError, socket.timeout):
                        pass
                self.assertTrue(
                    any(
                        p.opcode == protocol.OP_SET_CONFIG and p.payload == b"\x03\x00\x04\x01"
                        for p in written_frames
                    )
                )
            finally:
                daemon._stop_event.set()
                try:
                    peer_sock.close()
                except Exception:
                    pass
                try:
                    daemon_sock.close()
                except Exception:
                    pass
                sess_thread.join(timeout=2.0)

    def test_auth_rejects_bad_challenge_digest_and_premature_confirm(self) -> None:
        from unittest import mock

        # 1. Protocol unit check: wrong 0x50 digest and premature 0x51 confirm must both fail
        seq_counter = 0

        def next_seq() -> int:
            nonlocal seq_counter
            seq_counter += 1
            return seq_counter

        auth_bad = protocol.CommandAuthSession(next_seq, challenge_bytes=b"\xAA" * 16)
        auth_bad.start()
        bad_resp = protocol.parse_frame(
            protocol.build_response(protocol.OP_AUTH_CHALLENGE, 1, b"\x01" + (b"\x00" * 16))
        )
        assert bad_resp is not None
        self.assertEqual(auth_bad.feed_packet(bad_resp), [])
        self.assertFalse(auth_bad.peer_verified)
        self.assertFalse(auth_bad.authenticated)
        self.assertIsNotNone(auth_bad.failed_reason)

        auth_premature = protocol.CommandAuthSession(next_seq, challenge_bytes=b"\xBB" * 16)
        auth_premature.start()
        premature_51 = protocol.parse_frame(
            protocol.build_request(protocol.OP_AUTH_CONFIRM, 2, b"\x01\x00", flags=0xC0)
        )
        assert premature_51 is not None
        self.assertEqual(auth_premature.feed_packet(premature_51), [])
        self.assertFalse(auth_premature.authenticated)
        self.assertIsNotNone(auth_premature.failed_reason)

        # 2. Daemon integration check: premature 0x51 closes socket and never marks authenticated
        mac = "A0:90:B5:F8:E2:A7"
        dev = self._bt_device(mac, "REDMI Headphones Neo", connected=True, is_redmi_neo=True)
        daemon_sock, peer_sock = socket.socketpair()
        with mock.patch.object(redmid, "load_config", return_value={"mac": mac}), mock.patch.object(
            redmid, "save_config", return_value=None
        ), mock.patch.object(redmid, "query_usb_redmi_neo", return_value=None), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[dev]
        ), mock.patch.object(
            redmid, "query_audio_codec", return_value={"codec": "AAC", "profile": "A2DP"}
        ):
            daemon = redmid.RedmiNeoDaemon()
            with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                daemon.refresh_bluez(force_codec=True)
            with daemon._lock:
                epoch = daemon._session_epoch
                daemon._rfcomm_sock = daemon_sock
                daemon._rfcomm_mac = mac
                daemon._rfcomm_epoch = epoch

            sess_thread = threading.Thread(
                target=daemon._run_rcsp_session,
                args=(daemon_sock, mac, epoch),
                daemon=True,
            )
            sess_thread.start()
            try:
                peer_sock.settimeout(2.0)
                peer_sock.recv(512)  # consume initial 0x50 challenge
                peer_sock.sendall(
                    protocol.build_request(protocol.OP_AUTH_CONFIRM, 5, b"\x01\x00", flags=0xC0)
                )
                sess_thread.join(timeout=2.0)
                self.assertFalse(sess_thread.is_alive())
                self.assertFalse(daemon._rfcomm_authenticated)
                self.assertFalse(daemon.state["rcsp_connected"])
                self.assertIsNone(daemon._rfcomm_sock)
            finally:
                daemon._stop_event.set()
                try:
                    peer_sock.close()
                except Exception:
                    pass
                try:
                    daemon_sock.close()
                except Exception:
                    pass

    def test_queued_write_aborts_when_user_switches_to_another_authenticated_headset(self) -> None:
        from unittest import mock

        mac_a = "A0:90:B5:F8:E2:A7"
        mac_b = "A0:90:B5:F8:E2:B8"
        dev_a = self._bt_device(mac_a, "REDMI Neo A", connected=True, is_redmi_neo=True)
        dev_b = self._bt_device(mac_b, "REDMI Neo B", connected=True, is_redmi_neo=True)

        with mock.patch.object(redmid, "load_config", return_value={"mac": mac_a}), mock.patch.object(
            redmid, "save_config", return_value=None
        ), mock.patch.object(redmid, "query_usb_redmi_neo", return_value=None), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[dev_a, dev_b]
        ), mock.patch.object(
            redmid, "query_audio_codec", return_value={"codec": "AAC", "profile": "A2DP"}
        ):
            daemon = redmid.RedmiNeoDaemon()
            with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                daemon.refresh_bluez(force_codec=True)

            send_started = threading.Event()
            release_send = threading.Event()
            sock_a = mock.Mock()

            def _slow_send_a(_data: bytes) -> None:
                send_started.set()
                release_send.wait(timeout=2.0)

            sock_a.sendall.side_effect = _slow_send_a
            sock_b = mock.Mock()

            with daemon._lock:
                epoch_a = daemon._session_epoch
                daemon._rfcomm_sock = sock_a
                daemon._rfcomm_mac = mac_a
                daemon._rfcomm_epoch = epoch_a
                daemon._rfcomm_authenticated = True
                daemon.state["rcsp_connected"] = True

            res_holder: dict[str, dict[str, object]] = {}

            def _write_first() -> None:
                res_holder["first"] = daemon.handle_command({"cmd": "eq", "preset": "bass"})

            def _write_queued() -> None:
                res_holder["queued"] = daemon.handle_command({"cmd": "multipoint", "enabled": True})

            t1 = threading.Thread(target=_write_first, daemon=True)
            t1.start()
            self.assertTrue(send_started.wait(timeout=2.0))

            # Queued write is admitted while MAC A is selected, then blocks on _write_lock
            t2 = threading.Thread(target=_write_queued, daemon=True)
            t2.start()
            redmid.time.sleep(0.05)

            # User switches to MAC B and MAC B authenticates before t2 runs
            with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                daemon.handle_command({"cmd": "use", "mac": mac_b})
            with daemon._lock:
                epoch_b = daemon._session_epoch
                daemon._rfcomm_sock = sock_b
                daemon._rfcomm_mac = mac_b
                daemon._rfcomm_epoch = epoch_b
                daemon._rfcomm_authenticated = True
                daemon.state["rcsp_connected"] = True
                daemon.state["error"] = None

            release_send.set()
            t1.join(timeout=2.0)
            t2.join(timeout=2.0)

            sock_b.sendall.assert_not_called()
            self.assertEqual(daemon.state["mac"], mac_b)
            self.assertEqual(daemon.state["eq"], "balanced")
            self.assertFalse(daemon.state["multipoint"])
            self.assertIsNone(daemon.state["error"])
            self.assertIn("Selected headset changed", str(res_holder["queued"].get("error") or ""))

    def test_multi_frame_write_sends_only_on_bound_socket_and_drops_commit_on_mid_burst_switch(self) -> None:
        from unittest import mock

        mac_a = "A0:90:B5:F8:E2:A7"
        mac_b = "A0:90:B5:F8:E2:B8"
        dev_a = self._bt_device(mac_a, "REDMI Neo A", connected=True, is_redmi_neo=True)
        dev_b = self._bt_device(mac_b, "REDMI Neo B", connected=True, is_redmi_neo=True)

        with mock.patch.object(redmid, "load_config", return_value={"mac": mac_a}), mock.patch.object(
            redmid, "save_config", return_value=None
        ), mock.patch.object(redmid, "query_usb_redmi_neo", return_value=None), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[dev_a, dev_b]
        ), mock.patch.object(
            redmid, "query_audio_codec", return_value={"codec": "AAC", "profile": "A2DP"}
        ):
            daemon = redmid.RedmiNeoDaemon()
            with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                daemon.refresh_bluez(force_codec=True)

            sock_a = mock.Mock()
            sock_b = mock.Mock()

            def _switch_during_first_frame(_data: bytes) -> None:
                with daemon._lock:
                    daemon._detach_rfcomm_locked()
                    daemon._reset_headset_state_on_switch_locked()
                    daemon.state["mac"] = mac_b
                    daemon._rfcomm_sock = sock_b
                    daemon._rfcomm_mac = mac_b
                    daemon._rfcomm_epoch = daemon._session_epoch
                    daemon._rfcomm_authenticated = True
                    daemon.state["rcsp_connected"] = True
                    daemon.state["error"] = None

            sock_a.sendall.side_effect = _switch_during_first_frame

            with daemon._lock:
                epoch_a = daemon._session_epoch
                daemon._rfcomm_sock = sock_a
                daemon._rfcomm_mac = mac_a
                daemon._rfcomm_epoch = epoch_a
                daemon._rfcomm_authenticated = True
                daemon.state["rcsp_connected"] = True

            res = daemon.handle_command({"cmd": "anc", "mode": "anc"})

            # Only frame 1 of the 3-frame ANC burst reached sock_a; sock_b received nothing and state stayed off
            self.assertEqual(sock_a.sendall.call_count, 1)
            sock_b.sendall.assert_not_called()
            self.assertEqual(daemon.state["mac"], mac_b)
            self.assertEqual(daemon.state["anc"], "off")
            self.assertIsNone(daemon.state["error"])
            self.assertIn("Selected headset changed", str(res.get("error") or ""))

    def test_rejects_mismatched_expected_device_at_admission_across_ipc_and_cli(self) -> None:
        from unittest import mock

        mac_a = "A0:90:B5:F8:E2:A7"
        mac_b = "A0:90:B5:F8:E2:B8"
        dev_a = self._bt_device(mac_a, "REDMI Neo A", connected=True, is_redmi_neo=True)
        dev_b = self._bt_device(mac_b, "REDMI Neo B", connected=True, is_redmi_neo=True)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            redmid, "load_config", return_value={"mac": mac_b}
        ), mock.patch.object(redmid, "save_config", return_value=None), mock.patch.object(
            redmid, "query_usb_redmi_neo", return_value=None
        ), mock.patch.object(
            redmid, "query_bluez_devices", return_value=[dev_a, dev_b]
        ), mock.patch.object(
            redmid, "query_audio_codec", return_value={"codec": "AAC", "profile": "A2DP"}
        ), mock.patch.object(
            redmid, "bluez_connect_device"
        ) as mock_bt_conn, mock.patch.object(
            redmid, "_run_cmd"
        ) as mock_run_cmd:
            daemon = redmid.RedmiNeoDaemon()
            with mock.patch.object(redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"):
                daemon.refresh_bluez(force_codec=True)

            sock_b = mock.Mock()
            sent_b: list[bytes] = []
            sock_b.sendall.side_effect = lambda data: sent_b.append(data)
            with daemon._lock:
                daemon._rfcomm_sock = sock_b
                daemon._rfcomm_mac = mac_b
                daemon._rfcomm_epoch = daemon._session_epoch
                daemon._rfcomm_authenticated = True
                daemon.state["rcsp_connected"] = True
                daemon.state["usb_connected"] = True
                daemon.state["usb_sink_name"] = "alsa_output.usb-Redmi-B"
                daemon.state["usb_volume"] = 50
                daemon.state["error"] = None

            # Direct admission rejections for stale/empty/invalid expected_mac and stale expected_sink
            for req in (
                {"cmd": "anc", "mode": "anc", "expected_mac": mac_a},
                {"cmd": "multipoint", "enabled": True, "expected_mac": mac_a},
                {"cmd": "disconnect", "mac": mac_a, "expected_mac": mac_a},
                {"cmd": "poll", "expected_mac": mac_a},
                {"cmd": "anc", "mode": "anc", "expected_mac": ""},
                {"cmd": "anc", "mode": "anc", "expected_mac": "not-a-mac"},
            ):
                res = daemon.handle_command(req)
                self.assertEqual(res["mac"], mac_b)
                self.assertTrue(res["error"])

            res_usb = daemon.handle_command(
                {"cmd": "usb-volume", "volume": 90, "expected_sink": "alsa_output.usb-Redmi-A"}
            )
            self.assertEqual(res_usb["usb_volume"], 50)
            self.assertIn("USB audio device changed", res_usb["error"])

            sock_b.sendall.assert_not_called()
            mock_bt_conn.assert_not_called()
            mock_run_cmd.assert_not_called()
            self.assertEqual(daemon.state["anc"], "off")
            self.assertFalse(daemon.state["multipoint"])
            self.assertIsNone(daemon.state["error"])

            # Persistent socket reconnect burst: subscribe + delayed stale command for mac_a, then valid mac_b
            sock_path = Path(tmp) / "test-identity.sock"
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(2)

            def _accept_once() -> None:
                conn, _ = srv.accept()
                redmid._handle_client(conn, daemon)

            t = threading.Thread(target=_accept_once, daemon=True)
            t.start()

            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(3.0)
            client.connect(str(sock_path))
            reader = client.makefile("r", encoding="utf-8")
            try:
                client.sendall(
                    (
                        json.dumps({"cmd": "subscribe", "gen": 1})
                        + "\n"
                        + json.dumps({"cmd": "multipoint", "enabled": True, "expected_mac": mac_a, "gen": 2})
                        + "\n"
                    ).encode("utf-8")
                )
                init_line = json.loads(reader.readline())
                self.assertEqual(init_line["mac"], mac_b)

                stale_reply = json.loads(reader.readline())
                self.assertEqual(stale_reply["gen"], 2)
                self.assertEqual(stale_reply["mac"], mac_b)
                self.assertFalse(stale_reply["multipoint"])
                self.assertIn("no longer matches", stale_reply["error"])
                self.assertEqual(len(sent_b), 0)

                # Matching expected_mac=mac_b succeeds
                client.sendall(
                    (json.dumps({"cmd": "multipoint", "enabled": True, "expected_mac": mac_b, "gen": 3}) + "\n").encode("utf-8")
                )
                ok_reply = json.loads(reader.readline())
                self.assertEqual(ok_reply["gen"], 3)
                self.assertTrue(ok_reply["multipoint"])
                self.assertIsNone(ok_reply["error"])
                self.assertEqual(len(sent_b), 1)
            finally:
                daemon._stop_event.set()
                try:
                    reader.close()
                except Exception:
                    pass
                client.close()
                srv.close()
                t.join(timeout=2.0)


class TestUsbBatteryDetectionAndChargingEngine(unittest.TestCase):
    MAC = "A0:90:B5:F8:E2:A7"
    SINK = "alsa_output.usb-Generic_REDMI_Headphones_Neo_73670_CEAGDF6QT0-00.analog-stereo"

    @staticmethod
    def _usb_info(duration_ms: int | None = 0) -> dict[str, object]:
        return {
            "vid": "2717",
            "pid": "50f0",
            "product": "REDMI Headphones Neo",
            "manufacturer": "Generic",
            "serial": "73670/CEAGDF6QT0",
            "bcd_device": "2681",
            "max_power": "300mA",
            "connected_duration_ms": duration_ms,
            # Deliberately non-existent so the daemon never reads the host's real USB tree
            "sysfs_path": "/nonexistent/sys/bus/usb/devices/1-5",
        }

    @classmethod
    def _bt_dev(cls, **overrides: object) -> dict[str, object]:
        dev: dict[str, object] = {
            "path": "/org/bluez/hci0/dev_A0_90_B5_F8_E2_A7",
            "mac": cls.MAC,
            "name": "REDMI Headphones Neo",
            "alias": "REDMI Headphones Neo",
            "connected": False,
            "paired": True,
            "uuids": [],
            "bluez_battery": None,
            "beacon_battery": None,
            "beacon_charging": False,
            "vid": None,
            "pid": None,
            "mac_tail": None,
            "is_redmi_neo": True,
        }
        dev.update(overrides)
        return dev

    def _refresh(self, daemon, usb_info, devices, kernel=None) -> None:
        from unittest import mock

        with mock.patch.object(redmid, "query_usb_redmi_neo", return_value=usb_info), mock.patch.object(
            redmid, "query_bluez_devices", return_value=devices
        ), mock.patch.object(
            redmid,
            "query_usb_audio_info",
            return_value={
                "codec": "PCM 24-bit/48kHz",
                "profile": "USB-C Duplex",
                "sink_name": self.SINK,
                "volume": 45,
                "muted": False,
                "is_default": True,
            },
        ), mock.patch.object(
            redmid, "query_audio_codec", return_value={"codec": "AAC", "profile": "A2DP"}
        ), mock.patch.object(
            redmid, "query_sysfs_usb_battery", return_value=kernel
        ), mock.patch.object(
            redmid, "query_upower_usb_battery", return_value=None
        ), mock.patch.object(
            redmid.RedmiNeoDaemon, "_connect_rfcomm_worker"
        ):
            daemon.refresh_bluez(force_codec=True)

    def test_cc_cv_curve_bijection_continuity_and_power_scaling(self) -> None:
        for soc in range(0, 101):
            minutes = protocol.soc_to_charge_minutes(soc)
            self.assertAlmostEqual(protocol.charge_minutes_to_soc(minutes), float(soc), places=6)

        # C1 continuity at the CC -> CV knee (80%): slope is 1 %/min on both sides
        eps = 0.01
        left = (protocol.charge_minutes_to_soc(80.0) - protocol.charge_minutes_to_soc(80.0 - eps)) / eps
        right = (protocol.charge_minutes_to_soc(80.0 + eps) - protocol.charge_minutes_to_soc(80.0)) / eps
        self.assertAlmostEqual(left, 1.0, places=2)
        self.assertAlmostEqual(right, 1.0, places=1)
        self.assertEqual(protocol.charge_minutes_to_soc(120.0), 100.0)
        self.assertEqual(protocol.charge_minutes_to_soc(-5.0), 0.0)

        # Never claim 100% before the full 120 equivalent minutes have elapsed
        almost = protocol.estimate_usb_charging(95, 19 * 60_000, "300mA")
        self.assertEqual(almost["battery"], 99)
        self.assertLessEqual(almost["battery_precise"], 99.9)
        self.assertEqual(almost["usb_charge_seconds"], 19 * 60)
        self.assertFalse(almost["usb_charge_full"])
        self.assertGreaterEqual(almost["usb_charge_eta_minutes"], 1)
        done = protocol.estimate_usb_charging(95, 25 * 60_000, "300mA")
        self.assertEqual(done["battery"], 100)
        self.assertEqual(done["battery_precise"], 100.0)
        self.assertEqual(done["usb_charge_gain_precise"], 5.0)
        self.assertTrue(done["usb_charge_full"])
        self.assertEqual(done["usb_charge_eta_minutes"], 0)

        # bMaxPower scaling: weaker ports charge slower, stronger ports are capped at the 0.5C rate
        self.assertEqual(protocol.estimate_usb_charging(0, 30 * 60_000, "300mA")["battery"], 30)
        self.assertEqual(protocol.estimate_usb_charging(0, 30 * 60_000, "100mA")["battery"], 10)
        self.assertEqual(protocol.estimate_usb_charging(0, 30 * 60_000, "500mA")["battery"], 30)
        self.assertEqual(protocol.parse_usb_max_power_ma("300mA"), 300)
        self.assertIsNone(protocol.parse_usb_max_power_ma("garbage"))
        self.assertIsNone(protocol.parse_usb_max_power_ma(None))

        # Unknown baseline: no fabricated percentage, only gain + ETA until the full cycle completes
        unknown = protocol.estimate_usb_charging(None, 60 * 60_000, "300mA")
        self.assertIsNone(unknown["battery"])
        self.assertFalse(unknown["battery_estimated"])
        self.assertEqual(unknown["battery_source"], "usb")
        self.assertEqual(unknown["usb_charge_gain"], 60)
        full_unknown = protocol.estimate_usb_charging(None, 125 * 60_000, "300mA")
        self.assertEqual(full_unknown["battery"], 100)
        self.assertTrue(full_unknown["usb_charge_full"])

    def test_retroactive_boot_recovery_and_restart_idempotence(self) -> None:
        import os
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "omarchy-redmi-neo"
            cfg_dir.mkdir()
            (cfg_dir / "config.json").write_text(
                json.dumps({"last_battery": 5, "mac": self.MAC}), encoding="utf-8"
            )
            usb_info = self._usb_info(1_001_761)  # headset already plugged in for ~16.7 minutes at boot

            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                daemon1 = redmid.RedmiNeoDaemon()
                self._refresh(daemon1, usb_info, [self._bt_dev()])
                snap1 = daemon1._snapshot_state()
                self.assertEqual(snap1["battery"], 22)
                self.assertAlmostEqual(snap1["battery_precise"], 21.7, places=1)
                self.assertEqual(snap1["usb_charge_seconds"], 1002)
                self.assertAlmostEqual(snap1["usb_charge_gain_precise"], 16.7, places=1)
                self.assertTrue(snap1["battery_estimated"])
                self.assertEqual(snap1["usb_charge_anchor"], 5)
                self.assertEqual(snap1["usb_charge_gain"], 17)
                self.assertEqual(snap1["usb_charge_eta_minutes"], 99)

                # live_charge state command refreshes sub-percent SoC & elapsed seconds cleanly
                usb_info["connected_duration_ms"] = 1_007_761  # +6s -> +0.1%
                with mock.patch.object(redmid, "query_usb_redmi_neo", return_value=usb_info), mock.patch.object(
                    redmid, "query_sysfs_usb_battery", return_value=None
                ), mock.patch.object(redmid, "query_upower_usb_battery", return_value=None):
                    live_snap = daemon1.handle_command({"cmd": "state", "live_charge": True})
                self.assertEqual(live_snap["usb_charge_seconds"], 1008)
                self.assertAlmostEqual(live_snap["battery_precise"], 21.8, places=1)

                usb_info["connected_duration_ms"] = 1_001_761

                saved = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
                self.assertIn("usb_charge_session", saved)
                self.assertEqual(saved["usb_charge_session"]["anchor_battery"], 5)

                # A restarted daemon at the same cable uptime must NOT count the same minutes twice
                daemon2 = redmid.RedmiNeoDaemon()
                self._refresh(daemon2, usb_info, [self._bt_dev()])
                snap2 = daemon2._snapshot_state()
                self.assertEqual(snap2["battery"], 22)
                self.assertEqual(snap2["usb_charge_anchor"], 5)
                self.assertEqual(snap2["usb_charge_gain"], 17)

    def test_sysfs_power_supply_matching_ignores_laptop_and_daemon_prefers_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def make(name: str, **files: str) -> None:
                d = root / name
                d.mkdir()
                for fname, content in files.items():
                    (d / fname).write_text(content + "\n", encoding="utf-8")

            make("AC", type="Mains", online="1")
            make(
                "BAT0",
                type="Battery",
                capacity="100",
                status="Full",
                model_name="Primary",
                uevent="POWER_SUPPLY_NAME=BAT0\nPOWER_SUPPLY_MANUFACTURER=Hewlett-Packard",
            )
            usb = self._usb_info(0)

            # Only laptop supplies exist -> nothing matches
            self.assertIsNone(redmid.query_sysfs_usb_battery(usb, mac=self.MAC, power_supply_root=root))

            make(
                "hid-2717:50f0-battery",
                type="Battery",
                capacity="73",
                status="Charging",
                uevent="POWER_SUPPLY_NAME=hid-2717:50f0-battery",
            )
            found = redmid.query_sysfs_usb_battery(usb, mac=self.MAC, power_supply_root=root)
            assert found is not None
            self.assertEqual(found["battery"], 73)
            self.assertEqual(found["source"], "sysfs")
            self.assertTrue(found["charging"])
            self.assertFalse(found["full"])

            (root / "hid-2717:50f0-battery" / "status").write_text("Full\n", encoding="utf-8")
            full = redmid.query_sysfs_usb_battery(usb, mac=self.MAC, power_supply_root=root)
            assert full is not None
            self.assertTrue(full["full"])

            # Empty / non-existent root is handled gracefully
            self.assertIsNone(redmid.query_sysfs_usb_battery(usb, mac=self.MAC, power_supply_root=root / "missing"))

        from unittest import mock

        with mock.patch.object(redmid, "load_config", return_value={"last_battery": 10, "mac": self.MAC}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()
            self._refresh(
                daemon,
                self._usb_info(5 * 60_000),
                [self._bt_dev()],
                kernel={"battery": 73, "charging": True, "full": False, "source": "sysfs"},
            )
            snap = daemon._snapshot_state()
            self.assertEqual(snap["battery"], 73)
            self.assertFalse(snap["battery_estimated"])
            self.assertEqual(snap["battery_source"], "sysfs")
            self.assertTrue(snap["charging"])
            self.assertEqual(snap["usb_charge_anchor"], 73)
            self.assertEqual(snap["usb_charge_gain"], 0)
            self.assertFalse(snap["usb_charge_full"])

            # Kernel reports "Full" -> full flag and zero ETA
            self._refresh(
                daemon,
                self._usb_info(6 * 60_000),
                [self._bt_dev()],
                kernel={"battery": 100, "charging": True, "full": True, "source": "sysfs"},
            )
            snap_full = daemon._snapshot_state()
            self.assertEqual(snap_full["battery"], 100)
            self.assertTrue(snap_full["usb_charge_full"])
            self.assertEqual(snap_full["usb_charge_eta_minutes"], 0)

        # Without a peripheral supply the estimator takes over
        with mock.patch.object(redmid, "load_config", return_value={"last_battery": 10, "mac": self.MAC}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon2 = redmid.RedmiNeoDaemon()
            self._refresh(daemon2, self._usb_info(0), [self._bt_dev()], kernel=None)
            snap2 = daemon2._snapshot_state()
            self.assertTrue(snap2["battery_estimated"])
            self.assertEqual(snap2["battery_source"], "usb_estimated")

    def test_upower_matching_ignores_laptop_and_matches_by_identity(self) -> None:
        from unittest import mock

        def make_bus(headset_props: dict[str, object]):
            paths = [
                "/org/freedesktop/UPower/devices/line_power_AC",
                "/org/freedesktop/UPower/devices/battery_BAT0",
                "/org/freedesktop/UPower/devices/DisplayDevice",
                "/org/freedesktop/UPower/devices/headset_x",
            ]
            props_by_path = {
                paths[1]: {
                    "Type": 2,
                    "NativePath": "BAT0",
                    "Model": "Primary",
                    "Serial": "02193",
                    "Percentage": 100.0,
                    "State": 4,
                },
                paths[3]: headset_props,
            }
            bus = mock.Mock()

            def call_blocking(service, path, iface, method, sig, args, timeout=None):
                if method == "EnumerateDevices":
                    return paths
                if method == "GetAll":
                    return props_by_path.get(str(path), {})
                raise AssertionError(f"unexpected call {method}")

            bus.call_blocking.side_effect = call_blocking
            return bus

        usb = self._usb_info(0)
        by_native = make_bus(
            {"Type": 2, "NativePath": "hid-2717:50f0-battery", "Model": "x", "Serial": "", "Percentage": 64.0, "State": 1}
        )
        with mock.patch.object(redmid, "dbus", object()), mock.patch.object(
            redmid, "_get_system_bus", return_value=by_native
        ):
            res = redmid.query_upower_usb_battery(usb, mac=self.MAC)
        self.assertEqual(res, {"battery": 64, "charging": True, "full": False, "source": "upower"})

        by_serial = make_bus(
            {"Type": 2, "NativePath": "zzz", "Model": "Headset", "Serial": "73670/CEAGDF6QT0", "Percentage": 40.0, "State": 4}
        )
        with mock.patch.object(redmid, "dbus", object()), mock.patch.object(
            redmid, "_get_system_bus", return_value=by_serial
        ):
            res_serial = redmid.query_upower_usb_battery(usb, mac="")
        assert res_serial is not None
        self.assertEqual(res_serial["battery"], 40)
        self.assertTrue(res_serial["full"])

        by_mac = make_bus(
            {"Type": 2, "NativePath": "dev_A0_90_B5_F8_E2_A7", "Model": "", "Serial": "", "Percentage": 55.0, "State": 2}
        )
        with mock.patch.object(redmid, "dbus", object()), mock.patch.object(
            redmid, "_get_system_bus", return_value=by_mac
        ):
            res_mac = redmid.query_upower_usb_battery({"serial": ""}, mac=self.MAC)
        assert res_mac is not None
        self.assertEqual(res_mac["battery"], 55)
        self.assertFalse(res_mac["charging"])  # discharging and no USB cable present

        unrelated = make_bus(
            {"Type": 5, "NativePath": "mouse", "Model": "MX Master", "Serial": "123", "Percentage": 90.0, "State": 2}
        )
        with mock.patch.object(redmid, "dbus", object()), mock.patch.object(
            redmid, "_get_system_bus", return_value=unrelated
        ):
            self.assertIsNone(redmid.query_upower_usb_battery(usb, mac=self.MAC))

        with mock.patch.object(redmid, "dbus", None):
            self.assertIsNone(redmid.query_upower_usb_battery(usb, mac=self.MAC))

    def test_companion_ble_rpa_charging_beacon_and_bluez_charging_flag(self) -> None:
        from unittest import mock

        parsed = protocol.parse_manufacturer_data(
            {
                0x1727: bytes.fromhex("08030250f0b5f8e2a708"),
                0xFFFF: bytes.fromhex("16013a880e04") + bytes([65 | 0x80, 0x7F, 0x7F]) + b"\x00" * 8,
            }
        )
        self.assertEqual(parsed["mac_tail"], "B5:F8:E2:A7")
        self.assertEqual(parsed["battery"], 65)
        self.assertTrue(parsed["charging"])

        companion = self._bt_dev(
            path="/org/bluez/hci0/dev_63_9C_00_DD_BD_6F",
            mac="63:9C:00:DD:BD:6F",
            name="63-9C-00-DD-BD-6F",
            alias="63-9C-00-DD-BD-6F",
            beacon_battery=65,
            beacon_charging=True,
            vid="2717",
            pid="50f0",
            mac_tail="B5:F8:E2:A7",
            paired=False,
        )
        with mock.patch.object(redmid, "load_config", return_value={"last_battery": 5, "mac": self.MAC}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()
            self._refresh(daemon, self._usb_info(2 * 60_000), [self._bt_dev(), companion])
            snap = daemon._snapshot_state()
            self.assertEqual(snap["mac"], self.MAC)
            self.assertEqual(snap["battery"], 65)
            self.assertFalse(snap["battery_estimated"])
            self.assertEqual(snap["battery_source"], "beacon")
            self.assertTrue(snap["charging"])

        # BlueZ Battery1 while connected on a power-only charger keeps the charging flag from the beacon
        with mock.patch.object(redmid, "load_config", return_value={"mac": self.MAC}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon2 = redmid.RedmiNeoDaemon()
            self._refresh(
                daemon2,
                None,
                [self._bt_dev(connected=True, bluez_battery=80, beacon_battery=80, beacon_charging=True)],
            )
            snap2 = daemon2._snapshot_state()
            self.assertEqual(snap2["battery"], 80)
            self.assertEqual(snap2["battery_source"], "bluez")
            self.assertTrue(snap2["charging"])
            self.assertFalse(snap2["usb_connected"])
            self.assertIsNone(snap2["usb_charge_anchor"])

    def test_usb_battery_manual_calibration_cli_and_daemon(self) -> None:
        from unittest import mock

        loader = importlib.machinery.SourceFileLoader("redmictl_batt", str(BIN_DIR / "redmictl"))
        spec = importlib.util.spec_from_loader("redmictl_batt", loader)
        assert spec is not None
        redmictl = importlib.util.module_from_spec(spec)
        loader.exec_module(redmictl)

        self.assertEqual(
            redmictl.build_command_from_argv(["usb-battery", "55"]), {"cmd": "usb-battery", "battery": 55}
        )
        self.assertEqual(
            redmictl.build_command_from_argv(["usb-battery", "54.6"]), {"cmd": "usb-battery", "battery": 55}
        )
        for bad in (["usb-battery"], ["usb-battery", "-1"], ["usb-battery", "105"], ["usb-battery", "abc"]):
            with self.assertRaises(ValueError):
                redmictl.build_command_from_argv(bad)

        usb_info = self._usb_info(0)
        with mock.patch.object(redmid, "load_config", return_value={"last_battery": 10, "mac": self.MAC}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()
            self._refresh(daemon, usb_info, [self._bt_dev()])
            usb_info["connected_duration_ms"] = 20 * 60_000
            self._refresh(daemon, usb_info, [self._bt_dev()])
            self.assertEqual(daemon._snapshot_state()["battery"], 30)

            # Out-of-range / malformed calibration is rejected and leaves the estimate untouched
            for bad_req in (
                {"cmd": "usb-battery", "battery": 140},
                {"cmd": "usb-battery", "battery": "abc"},
                {"cmd": "usb-battery"},
                {"cmd": "usb-battery", "battery": True},
            ):
                res_bad = daemon.handle_command(bad_req)
                self.assertIn("between 0 and 100", res_bad["error"])
                self.assertEqual(res_bad["battery"], 30)

            # Calibrate to the real 55% at 20 minutes of cable time -> new anchor
            res = daemon.handle_command({"cmd": "usb-battery", "battery": 55})
            self.assertEqual(res["battery"], 55)
            self.assertTrue(res["battery_estimated"])
            self.assertEqual(res["usb_charge_anchor"], 55)
            self.assertEqual(res["usb_charge_gain"], 0)
            self.assertIsNone(res["error"])

            # 10 more minutes of cable time advance the estimate from 55% (not from the old anchor)
            usb_info["connected_duration_ms"] = 30 * 60_000
            self._refresh(daemon, usb_info, [self._bt_dev()])
            snap = daemon._snapshot_state()
            self.assertEqual(snap["battery"], 65)
            self.assertEqual(snap["usb_charge_anchor"], 55)
            self.assertEqual(snap["usb_charge_gain"], 10)
            self.assertEqual(snap["usb_charge_eta_minutes"], 55)

    def test_model_js_battery_helpers_and_i18n_placeholders(self) -> None:
        model_js = (ROOT_DIR / "Model.js").read_text(encoding="utf-8")
        for fn in (
            "function fmt(",
            "function formatBattery(pct, estimated)",
            "function barChargingLabel(",
            "function formatLiveBattery(",
            "function formatElapsedDuration(",
            "function formatChargeEta(",
            "function batteryProgressRatio(",
        ):
            self.assertIn(fn, model_js)
        en = json.loads((ROOT_DIR / "i18n" / "en.json").read_text(encoding="utf-8"))
        ar = json.loads((ROOT_DIR / "i18n" / "ar.json").read_text(encoding="utf-8"))
        for key in (
            "status.usb_estimated",
            "status.usb_live",
            "battery.full",
            "battery.eta_min",
            "battery.eta_hours",
            "battery.eta_hm",
            "battery.usb_est_detail",
            "battery.usb_full_hint",
            "battery.usb_gain_detail",
        ):
            self.assertIn(key, en)
            self.assertIn(key, ar)
            # Translations must keep the same %N placeholders so Model.fmt() can fill them
            self.assertEqual(sorted(re.findall(r"%\d", en[key])), sorted(re.findall(r"%\d", ar[key])), key)
        panel_qml = (ROOT_DIR / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('cmd !== "usb-battery"', panel_qml)
        self.assertIn("Model.barChargingLabel(", panel_qml)
        self.assertIn("Model.formatLiveBattery(", panel_qml)
        self.assertIn("Model.batteryProgressRatio(", panel_qml)
        self.assertIn("id: liveChargeTimer", panel_qml)
        self.assertIn(
            "running: panel.opened && panel.usbConnected && panel.charging && !panel.usbChargeFull && daemonSock.connected",
            panel_qml,
        )
        self.assertIn("!macChanged && !s.error && (Date.now() - panel.lastWriteMs) < 950", panel_qml)
        self.assertEqual(
            re.findall(r"^[^\n/]*\bproperty\s+\w+\s+\w+[^\n]*\bproperty\s+\w+", panel_qml, re.MULTILINE),
            [],
        )


class TestSecurityAndResourceLeakHardening(unittest.TestCase):
    @staticmethod
    def _load_redmictl():
        loader = importlib.machinery.SourceFileLoader("redmictl_sec", str(BIN_DIR / "redmictl"))
        spec = importlib.util.spec_from_loader("redmictl_sec", loader)
        assert spec is not None
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        return mod

    def test_runtime_socket_path_rejects_untrusted_xdg_runtime_dir(self) -> None:
        import os
        from unittest import mock

        redmictl = self._load_redmictl()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_dir = root / "good"
            good_dir.mkdir(mode=0o700)
            os.chmod(good_dir, 0o700)

            wide_dir = root / "wide"
            wide_dir.mkdir(mode=0o755)
            os.chmod(wide_dir, 0o777)

            link_dir = root / "link"
            os.symlink(good_dir, link_dir)

            for mod in (redmid, redmictl):
                with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(good_dir)}):
                    self.assertEqual(mod.runtime_socket_path(), good_dir / "redmi-neo.sock")

                for untrusted in (str(wide_dir), str(link_dir), "./relative-dir", "/tmp"):
                    with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": untrusted}):
                        resolved = mod.runtime_socket_path()
                        self.assertNotEqual(resolved.parent, Path(untrusted))
                        self.assertEqual(resolved.name, "redmi-neo.sock")

    def test_config_hardening_rejects_dangling_symlink_fifo_oversized_and_corrupt_types(self) -> None:
        import os
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp) / "omarchy-redmi-neo"
            cfg_dir.mkdir(mode=0o700)
            cfg_path = cfg_dir / "config.json"

            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}):
                # 1. Dangling symlink must not be followed or overwritten
                victim = Path(tmp) / "victim-target.json"
                os.symlink(victim, cfg_path)
                redmid.save_config({"anc": "anc"})
                self.assertTrue(cfg_path.is_symlink())
                self.assertFalse(victim.exists())
                self.assertEqual(redmid.load_config(), {})
                cfg_path.unlink()

                # 2. FIFO must not block load_config()
                os.mkfifo(cfg_path, 0o600)
                self.assertEqual(redmid.load_config(), {})
                cfg_path.unlink()

                # 3. Oversized config file is rejected
                cfg_path.write_bytes(b" " * (redmid.MAX_CONFIG_BYTES + 1024))
                self.assertEqual(redmid.load_config(), {})
                cfg_path.unlink()

                # 4. Corrupt types and ANSI escapes in config never crash RedmiNeoDaemon.__init__
                cfg_path.write_text(
                    json.dumps(
                        {
                            "mac": "not-a-mac",
                            "name": "\x1b[31mEvil\x9b0m\x07Headset",
                            "anc": 99,
                            "anc_level": ["deep"],
                            "eq": {"bad": 1},
                            "eq_bands": 123,
                            "gestures": ["bad"],
                            "last_battery": True,
                            "usb_charge_session": {
                                "serial": "abc\x1b[2J",
                                "anchor_battery": True,
                                "anchor_connected_ms": "bad",
                                "anchor_wall": -10,
                            },
                        }
                    ),
                    encoding="utf-8",
                )
                daemon = redmid.RedmiNeoDaemon()
                snap = daemon._snapshot_state()
                self.assertEqual(snap["mac"], "")
                self.assertEqual(snap["anc"], "off")
                self.assertEqual(snap["eq"], "balanced")
                self.assertEqual(snap["eq_bands"], [0] * 10)
                self.assertEqual(snap["gestures"], redmid.DEFAULT_GESTURES)
                self.assertIsNone(snap["battery"])
                self.assertNotIn("\x1b", snap["name"])
                self.assertNotIn("\x9b", snap["name"])
                self.assertNotIn("\x07", snap["name"])

    def test_pactl_sink_option_injection_and_device_ansi_stripping(self) -> None:
        from unittest import mock

        # C0, DEL, and C1 control sequences are stripped cleanly
        cleaned = protocol.clean_device_string("REDMI\x1b[31m\x07 Neo\x7f\x9b2J\x9d", max_len=64)
        self.assertEqual(cleaned, "REDMI[31m Neo2J")

        # Malicious sink names starting with '-' or containing shell metachars are rejected
        evil_sinks = (
            "Sink #99\n"
            "\tName: --server=unix:/tmp/evil\n"
            "\tSample Specification: s24le 2ch 48000Hz\n"
            "\tProperties:\n"
            '\t\tdevice.vendor.id = "0x2717"\n'
            '\t\tdevice.product.id = "0x50f0"\n'
        )
        parsed_evil = redmid._parse_pactl_usb_audio(evil_sinks)
        self.assertIsNone(parsed_evil["sink_name"])

        with mock.patch.object(redmid, "load_config", return_value={}), mock.patch.object(
            redmid, "save_config", return_value=None
        ), mock.patch.object(redmid, "_run_cmd", return_value=mock.Mock(returncode=0)) as mock_cmd:
            daemon = redmid.RedmiNeoDaemon()
            with daemon._lock:
                daemon.state["usb_connected"] = True
                daemon.state["usb_sink_name"] = "--server=evil"
            daemon.handle_command({"cmd": "usb-volume", "volume": 50})
            daemon.handle_command({"cmd": "usb-mute", "muted": True})
            daemon.handle_command({"cmd": "usb-set-default"})
            mock_cmd.assert_not_called()

            # Valid sink name invokes pactl with explicit '--' separator before subcommand
            valid_sink = "alsa_output.usb-Generic_REDMI_Headphones_Neo-00.analog-stereo"
            with daemon._lock:
                daemon.state["usb_sink_name"] = valid_sink
            daemon.handle_command({"cmd": "usb-volume", "volume": 50})
            daemon.handle_command({"cmd": "usb-mute", "muted": True})
            daemon.handle_command({"cmd": "usb-set-default"})
            called_argvs = [c.args[0] for c in mock_cmd.call_args_list]
            self.assertEqual(
                called_argvs,
                [
                    ["pactl", "--", "set-sink-volume", valid_sink, "50%"],
                    ["pactl", "--", "set-sink-mute", valid_sink, "1"],
                    ["pactl", "--", "set-default-sink", valid_sink],
                ],
            )

        # USB sysfs & BlueZ device strings are sanitized and out-of-range Battery1 values ignored
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp) / "1-5"
            dev.mkdir()
            (dev / "idVendor").write_text("2717\n", encoding="utf-8")
            (dev / "idProduct").write_text("50f0\n", encoding="utf-8")
            (dev / "authorized").write_text("1\n", encoding="utf-8")
            (dev / "product").write_text("REDMI\x1b[2J\x9bNeo\x07\n", encoding="utf-8")
            (dev / "serial").write_text("SER\x00123\x7f\n", encoding="utf-8")
            usb = redmid.query_usb_redmi_neo(sysfs_usb_root=Path(tmp))
            assert usb is not None
            self.assertNotIn("\x1b", usb["product"])
            self.assertNotIn("\x9b", usb["product"])
            self.assertNotIn("\x07", usb["product"])
            self.assertEqual(usb["serial"], "SER123")

        fake_bus = mock.Mock()
        fake_bus.call_blocking.return_value = {
            "/org/bluez/hci0/dev_bad": {
                "org.bluez.Device1": {"Address": "NOT-A-MAC", "Name": "Bad"},
            },
            "/org/bluez/hci0/dev_good": {
                "org.bluez.Device1": {
                    "Address": "A0:90:B5:F8:E2:A7",
                    "Name": "REDMI\x1b[31m Neo\x9b0m",
                    "Alias": "Alias\x07\x7f",
                    "Connected": True,
                    "Paired": True,
                    "UUIDs": [],
                },
                "org.bluez.Battery1": {"Percentage": 250},
            },
        }
        with mock.patch.object(redmid, "dbus", object()), mock.patch.object(
            redmid, "_get_system_bus", return_value=fake_bus
        ):
            devs = redmid.query_bluez_devices()
        self.assertEqual(len(devs), 1)
        self.assertEqual(devs[0]["mac"], "A0:90:B5:F8:E2:A7")
        self.assertNotIn("\x1b", devs[0]["name"])
        self.assertNotIn("\x9b", devs[0]["name"])
        self.assertNotIn("\x07", devs[0]["alias"])
        self.assertIsNone(devs[0]["bluez_battery"])

    def test_ipc_rejects_nan_infinity_bool_oversized_lines_and_invalid_gen(self) -> None:
        from unittest import mock

        redmictl = self._load_redmictl()

        # Protocol math rejects bool / NaN / Infinity
        est_bool = protocol.estimate_usb_charging(True, 60_000, "300mA")  # type: ignore[arg-type]
        self.assertIsNone(est_bool["battery"])
        self.assertIsNone(est_bool["usb_charge_anchor"])
        for bad in (float("nan"), float("inf"), float("-inf"), True):
            with self.assertRaises(ValueError):
                protocol.soc_to_charge_minutes(bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                protocol.charge_minutes_to_soc(bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                protocol.encode_eq_gain_byte(bad)  # type: ignore[arg-type]

        # CLI rejects non-finite numbers and malicious --sink
        for bad_argv in (
            ["usb-volume", "nan"],
            ["usb-volume", "inf"],
            ["usb-battery", "nan"],
            ["eq-bands", "1,nan,0"],
            ["--sink", "--evil", "usb-mute"],
        ):
            with self.assertRaises(ValueError):
                redmictl.build_command_from_argv(bad_argv)

        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            redmid, "load_config", return_value={}
        ), mock.patch.object(redmid, "save_config", return_value=None), mock.patch.object(
            redmid, "_run_cmd"
        ) as mock_cmd:
            daemon = redmid.RedmiNeoDaemon()
            _session, _auth, sent_frames, _fake_sock = _bind_mock_rcsp_session(daemon)
            with daemon._lock:
                daemon.state["usb_connected"] = True
                daemon.state["usb_sink_name"] = "alsa_output.usb-Redmi-00"

            # Direct handle_command rejects NaN/Inf/bool cleanly
            for bad_vol in (float("nan"), float("inf"), True, None, "nope"):
                r = daemon.handle_command({"cmd": "usb-volume", "volume": bad_vol})
                self.assertIn("finite number", str(r.get("error") or ""))
            for bad_band in (float("nan"), float("-inf"), True, "x"):
                r = daemon.handle_command({"cmd": "eq-bands", "bands": [bad_band] + [0] * 9})
                self.assertIn("finite numbers", str(r.get("error") or ""))
            mock_cmd.assert_not_called()
            self.assertEqual(len(sent_frames), 0)

            # Over real Unix socket: NaN JSON, oversized unterminated line, and invalid/valid gen
            sock_path = Path(tmp) / "ipc-sec.sock"
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_path))
            srv.listen(8)

            def _roundtrip(raw_bytes: bytes) -> dict[str, object]:
                def _serve() -> None:
                    c, _ = srv.accept()
                    redmid._handle_client(c, daemon)

                t = threading.Thread(target=_serve, daemon=True)
                t.start()
                cli = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                cli.settimeout(3.0)
                cli.connect(str(sock_path))
                try:
                    cli.sendall(raw_bytes)
                    cli.shutdown(socket.SHUT_WR)
                    data = b""
                    while True:
                        chunk = cli.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    return json.loads(data.decode("utf-8").splitlines()[0])
                finally:
                    cli.close()
                    t.join(timeout=2.0)

            try:
                with mock.patch.object(daemon, "refresh_bluez"):
                    # Non-RFC-8259 NaN rejected at JSON parse layer
                    res_nan = _roundtrip(b'{"cmd":"usb-volume","volume":NaN}\n')
                    self.assertIn("error", res_nan)

                    # Oversized unterminated request rejected cleanly
                    res_big = _roundtrip(b" " * redmid.MAX_IPC_LINE_BYTES)
                    self.assertIn("maximum line size", str(res_big.get("error") or ""))

                    # Invalid gen values are NOT echoed
                    for bad_gen in ("evil", True, -1, 10**20):
                        res_bad_gen = _roundtrip(
                            (json.dumps({"cmd": "state", "gen": bad_gen}) + "\n").encode("utf-8")
                        )
                        self.assertNotIn("gen", res_bad_gen)

                    # Valid integer gen IS echoed
                    res_ok_gen = _roundtrip(b'{"cmd":"state","gen":42}\n')
                    self.assertEqual(res_ok_gen.get("gen"), 42)
            finally:
                srv.close()

    def test_stalled_subscriber_eviction_closes_socket_and_shutdown_closes_all(self) -> None:
        from unittest import mock

        with mock.patch.object(redmid, "load_config", return_value={}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()

            # 1. Stalled subscriber whose peer never drains its recv buffer gets evicted and closed
            srv_sock, peer_sock = socket.socketpair()
            try:
                srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
                peer_sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
                sub = redmid._ClientSubscriber(srv_sock)
                sub.SEND_DEADLINE_SEC = 0.08
                daemon.add_subscriber(sub)

                # Fill the socket buffers until non-blocking send hits EAGAIN
                msg_dontwait = getattr(socket, "MSG_DONTWAIT", 0)
                filler = b"X" * 4096
                for _ in range(256):
                    try:
                        srv_sock.send(filler, msg_dontwait)
                    except BlockingIOError:
                        break

                t0 = redmid.time.monotonic()
                daemon._notify_subscribers(force=True)
                elapsed = redmid.time.monotonic() - t0
                self.assertLess(elapsed, 1.0)
                self.assertFalse(daemon.has_subscribers())
                self.assertEqual(srv_sock.fileno(), -1)
            finally:
                try:
                    peer_sock.close()
                except Exception:
                    pass
                try:
                    srv_sock.close()
                except Exception:
                    pass

            # 2. close_all_subscribers() closes every active subscriber socket on daemon shutdown
            pairs = [socket.socketpair(), socket.socketpair()]
            try:
                for s_srv, _s_peer in pairs:
                    daemon.add_subscriber(redmid._ClientSubscriber(s_srv))
                self.assertTrue(daemon.has_subscribers())
                daemon.close_all_subscribers()
                self.assertFalse(daemon.has_subscribers())
                for s_srv, _s_peer in pairs:
                    self.assertEqual(s_srv.fileno(), -1)
            finally:
                for s_srv, s_peer in pairs:
                    for s in (s_srv, s_peer):
                        try:
                            s.close()
                        except Exception:
                            pass

    def test_sdp_rejects_short_uuid_invalid_mac_and_pending_reads_hard_cap(self) -> None:
        from unittest import mock

        # Invalid MAC and non-16-byte UUID never invoke libbt C functions
        fake_bt = mock.Mock()
        self.assertIsNone(redmid.sdp_find_rfcomm_channel("not-a-mac", protocol.UUID_MIUI_SPP, libbt=fake_bt))
        self.assertIsNone(redmid.sdp_find_rfcomm_channel("A0:90:B5:F8:E2:A7", "0011", libbt=fake_bt))
        self.assertIsNone(redmid.sdp_find_rfcomm_channel("A0:90:B5:F8:E2:A7", "zzzz", libbt=fake_bt))
        fake_bt.sdp_connect.assert_not_called()
        fake_bt.sdp_uuid128_create.assert_not_called()

        # bluez_connect_device rejects invalid MAC before invoking D-Bus or bluetoothctl
        with mock.patch.object(redmid, "_run_cmd") as mock_cmd:
            ok, err = redmid.bluez_connect_device("--evil", True)
            self.assertFalse(ok)
            self.assertIn("Invalid Bluetooth MAC", str(err))
            mock_cmd.assert_not_called()

        # Stream parsers cap massive single chunks before extending internal buffer
        rcsp_p = protocol.RcspStreamParser()
        rcsp_p.feed(b"\xAA" * 100_000)
        self.assertLessEqual(len(rcsp_p._buf), protocol.RcspStreamParser.MAX_BUFFER_BYTES)

        fp_p = protocol.FastPairStreamParser()
        fp_p.feed(b"\xBB" * 100_000)
        self.assertLessEqual(len(fp_p._buf), protocol.FastPairStreamParser.MAX_BUFFER_BYTES)

        # _pending_reads stays hard-capped at 64 and _mark_write_seq clears recycled seq entries
        with mock.patch.object(redmid, "load_config", return_value={}), mock.patch.object(
            redmid, "save_config", return_value=None
        ):
            daemon = redmid.RedmiNeoDaemon()
            session, _auth, _sent, _sock = _bind_mock_rcsp_session(daemon)
            for _ in range(100):
                self.assertTrue(daemon._send_read(session, protocol.build_get_config, protocol.CFG_ADAPTIVE_ANC))
            self.assertLessEqual(len(daemon._pending_reads), 64)

            next_seq = daemon._seq
            daemon._pending_reads[(session.epoch, next_seq)] = redmid.time.monotonic()
            written_seq = daemon._mark_write_seq()
            self.assertEqual(written_seq, next_seq)
            self.assertNotIn((session.epoch, next_seq), daemon._pending_reads)


if __name__ == "__main__":
    unittest.main()
