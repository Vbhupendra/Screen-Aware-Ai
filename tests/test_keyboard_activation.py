import sys
import os
import unittest
import json
from unittest.mock import MagicMock, patch

# Add project root to sys.path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.core.reasoning.intent_classifier import Intent
from src.core.hal.keyboard_worker import KeyboardWorker, DEFAULT_HOTKEYS
from src.core.config_manager import get_config_path, load_hotkeys, save_hotkeys

class TestKeyboardActivation(unittest.TestCase):

    def setUp(self):
        self.config_path = get_config_path()
        self.backup_path = self.config_path + ".test_bak"
        if os.path.exists(self.config_path):
            with open(self.config_path, "r", encoding="utf-8") as f:
                self.orig_config = f.read()
        else:
            self.orig_config = None

    def tearDown(self):
        if self.orig_config is not None:
            with open(self.config_path, "w", encoding="utf-8") as f:
                f.write(self.orig_config)
        elif os.path.exists(self.config_path):
            os.remove(self.config_path)

    def test_hotkey_config_persistence(self):
        """Test saving and loading custom hotkey mappings."""
        custom = {
            "master": "<ctrl>+<shift>+b",
            "diagnose": "<ctrl>+<shift>+d",
            "solve": "<ctrl>+<shift>+s"
        }
        saved = save_hotkeys(custom)
        self.assertTrue(saved)

        loaded = load_hotkeys()
        self.assertEqual(loaded.get("master"), "<ctrl>+<shift>+b")
        self.assertEqual(loaded.get("diagnose"), "<ctrl>+<shift>+d")
        self.assertEqual(loaded.get("solve"), "<ctrl>+<shift>+s")

    def test_keyboard_worker_mapping_defaults(self):
        """Test that KeyboardWorker builds the expected default hotkey map."""
        on_hotkey_mock = MagicMock()
        on_master_mock = MagicMock()
        on_cancel_mock = MagicMock()

        worker = KeyboardWorker(
            on_hotkey=on_hotkey_mock,
            on_master_hotkey=on_master_mock,
            on_cancel=on_cancel_mock
        )

        hotkey_map = worker._build_hotkey_map()
        self.assertIn(DEFAULT_HOTKEYS["master"], hotkey_map)
        self.assertIn(DEFAULT_HOTKEYS["diagnose"], hotkey_map)
        self.assertIn(DEFAULT_HOTKEYS["solve"], hotkey_map)
        self.assertIn(DEFAULT_HOTKEYS["explain"], hotkey_map)
        self.assertIn(DEFAULT_HOTKEYS["understand"], hotkey_map)
        self.assertIn(DEFAULT_HOTKEYS["summarize"], hotkey_map)
        self.assertIn(DEFAULT_HOTKEYS["cancel"], hotkey_map)

    def test_keyboard_worker_dispatching(self):
        """Test dispatching of master, intent, and cancel events."""
        events_received = []

        def on_hotkey(intent):
            events_received.append(("intent", intent))

        def on_master():
            events_received.append(("master", None))

        def on_cancel():
            events_received.append(("cancel", None))

        worker = KeyboardWorker(
            on_hotkey=on_hotkey,
            on_master_hotkey=on_master,
            on_cancel=on_cancel
        )
        worker._is_active = True

        # Test intent dispatch
        worker._dispatch_intent(Intent.DIAGNOSE)
        import time
        time.sleep(0.05)
        self.assertIn(("intent", Intent.DIAGNOSE), events_received)

        # Test master dispatch
        worker._dispatch_master()
        time.sleep(0.05)
        self.assertIn(("master", None), events_received)

        # Test cancel dispatch
        worker._dispatch_cancel()
        time.sleep(0.05)
        self.assertIn(("cancel", None), events_received)

    def test_command_bar_chip_parsing(self):
        """Test parsing of chip prefixes in command bar."""
        from src.core.hal.command_bar import CHIP_INTENTS

        prefix_map = {prefix: intent for prefix, intent, _ in CHIP_INTENTS}
        self.assertEqual(prefix_map["/diagnose"], Intent.DIAGNOSE)
        self.assertEqual(prefix_map["/solve"], Intent.SOLVE)
        self.assertEqual(prefix_map["/explain"], Intent.EXPLAIN)
        self.assertEqual(prefix_map["/summarize"], Intent.SUMMARIZE)
        self.assertEqual(prefix_map["/understand"], Intent.UNDERSTAND)

    def test_win32_hotkey_parser(self):
        """Test Win32 RegisterHotKey combo parsing."""
        from src.core.hal.keyboard_worker import parse_win32_hotkey, _MOD_CONTROL, _MOD_ALT, _MOD_NOREPEAT

        mods, vk = parse_win32_hotkey("<ctrl>+<alt>+d")
        self.assertEqual(mods, _MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT)
        self.assertEqual(vk, ord("D"))

        self.assertIsNotNone(parse_win32_hotkey("<ctrl>+<shift>+<space>"))
        self.assertIsNotNone(parse_win32_hotkey("<win>+<shift>+f9"))
        self.assertIsNone(parse_win32_hotkey(""))
        self.assertIsNone(parse_win32_hotkey("<ctrl>+<alt>+"))

    def test_win32_live_registration_and_shutdown(self):
        """Verify all default hotkeys register cleanly via Win32 and stop cleanly."""
        if os.name != "nt":
            self.skipTest("Win32 only")
        import time
        worker = KeyboardWorker(
            on_hotkey=lambda i: None,
            on_master_hotkey=lambda: None,
            on_cancel=lambda: None,
        )
        worker.start()
        time.sleep(0.3)
        try:
            self.assertTrue(worker._is_active, "Win32 hotkey worker should be active")
            self.assertGreaterEqual(sum(worker.registered_hotkeys.values()), 1)
            for combo, ok in worker.registered_hotkeys.items():
                self.assertTrue(ok, f"Hotkey failed to register: {combo}")
        finally:
            worker.stop()
            worker.join(timeout=2.0)
        self.assertFalse(worker.is_alive(), "KeyboardWorker should shut down cleanly")

    def test_wake_word_variants_and_stripping(self):
        """Verify robust wake-word matching and clean command extraction."""
        from src.core.hal.audio_worker import has_wake_word, strip_wake_word

        for phrase in [
            "blackbox what is this",
            "Black Box, fix this error",
            "hey black box read the first paragraph",
            "block box explain this",
            "backbox diagnose",
        ]:
            self.assertTrue(has_wake_word(phrase), f"Should detect wake word in: {phrase!r}")

        self.assertFalse(has_wake_word("hello world how are you"))
        self.assertEqual(strip_wake_word("Hey Black Box, read the first paragraph"), "read the first paragraph")
        self.assertEqual(strip_wake_word("blackbox"), "")
        self.assertEqual(strip_wake_word("BlackBox, what is on line 10?"), "what is on line 10?")

    def test_audio_worker_pauses_before_followup(self):
        """Verify AudioWorker pauses immediately on wake word so follow-up phrases aren't stolen."""
        import time
        from src.core.hal.audio_worker import AudioWorker

        phrases = ["blackbox", "explain this code"]
        calls = []

        class FakeEar:
            def __init__(self):
                self.items = list(phrases)
            def get_command(self, timeout=0.25):
                if self.items:
                    return self.items.pop(0)
                time.sleep(0.05)
                return None
            def clear_queue(self):
                pass

        ear = FakeEar()
        worker = AudioWorker(ear_provider=ear, callback=lambda txt, intent: calls.append((txt, intent)))
        worker.start()
        time.sleep(0.25)
        worker.stop()
        worker.join(timeout=1.0)

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "blackbox")
        # Follow-up phrase MUST still be sitting in ear queue for _process_command!
        self.assertEqual(ear.items, ["explain this code"])

    def test_vlm_mime_detection_and_cancel(self):
        """Verify raw byte MIME detection avoids PIL re-encoding and respects cancel_event."""
        import threading
        from src.core.reasoning.vlm import _detect_image_mime, ReasoningEngine

        self.assertEqual(_detect_image_mime(b"\x89PNG\r\n\x1a\nxxxx"), "image/png")
        self.assertEqual(_detect_image_mime(b"\xff\xd8\xff\xe0xxxx"), "image/jpeg")

        ev = threading.Event()
        ev.set()
        with patch("src.core.reasoning.vlm.genai.Client"):
            eng = ReasoningEngine(api_key="DUMMY")
            self.assertEqual(list(eng.analyze_stream(None, "test", cancel_event=ev)), [])

if __name__ == "__main__":
    unittest.main()
