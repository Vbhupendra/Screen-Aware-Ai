import os
import threading
import time
from typing import Callable, Optional, Dict, Tuple
from src.core.reasoning.intent_classifier import Intent

try:
    from pynput import keyboard
    HAS_PYNPUT = True
except ImportError:
    HAS_PYNPUT = False

# Win32 constants for kernel-level RegisterHotKey (zero per-keystroke overhead)
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000

_WIN32_MOD_MAP = {
    "<ctrl>": _MOD_CONTROL,
    "<control>": _MOD_CONTROL,
    "<alt>": _MOD_ALT,
    "<alt_l>": _MOD_ALT,
    "<alt_r>": _MOD_ALT,
    "<shift>": _MOD_SHIFT,
    "<cmd>": _MOD_WIN,
    "<win>": _MOD_WIN,
    "<super>": _MOD_WIN,
}

_WIN32_SPECIAL_VK = {
    "<space>": 0x20,
    "<enter>": 0x0D,
    "<return>": 0x0D,
    "<tab>": 0x09,
    "<esc>": 0x1B,
    "<escape>": 0x1B,
    "<backspace>": 0x08,
    "<delete>": 0x2E,
    "<home>": 0x24,
    "<end>": 0x23,
    "<up>": 0x26,
    "<down>": 0x28,
    "<left>": 0x25,
    "<right>": 0x27,
    **{f"<f{i}>": 0x6F + i for i in range(1, 25)},
}

DEFAULT_HOTKEYS = {
    "master": "<ctrl>+<alt>+b",
    "diagnose": "<ctrl>+<alt>+d",
    "solve": "<ctrl>+<alt>+s",
    "explain": "<ctrl>+<alt>+e",
    "understand": "<ctrl>+<alt>+u",
    "summarize": "<ctrl>+<alt>+m",
    "cancel": "<ctrl>+<alt>+x",
}

def parse_win32_hotkey(combo: str) -> Optional[Tuple[int, int]]:
    """Parse a hotkey string like '<ctrl>+<alt>+d' into Win32 (modifiers, vk_code)."""
    if not combo:
        return None
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    vk = None
    for part in parts:
        if part in _WIN32_MOD_MAP:
            mods |= _WIN32_MOD_MAP[part]
        elif part in _WIN32_SPECIAL_VK:
            vk = _WIN32_SPECIAL_VK[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            fnum = int(part[1:])
            if 1 <= fnum <= 24:
                vk = 0x6F + fnum
        else:
            return None

    if vk is None:
        return None
    return (mods | _MOD_NOREPEAT, vk)


class KeyboardWorker(threading.Thread):
    """Background listener for global keyboard triggers.

    On Windows: uses native Win32 RegisterHotKey + GetMessageW loop.
      - Zero per-keystroke global hook overhead (0% CPU when idle).
      - Immune to Ctrl+Alt control-char translation, AltGr, CapsLock, key-order,
        and stuck-modifier bugs that affect pynput GlobalHotKeys on Windows.
      - Reports exact conflict status for every registered shortcut.

    On macOS / Linux: falls back to pynput.keyboard.GlobalHotKeys.
    """

    def __init__(
        self,
        on_hotkey: Callable[[str], None],
        on_master_hotkey: Optional[Callable[[], None]] = None,
        on_cancel: Optional[Callable[[], None]] = None,
        hotkey_config: Optional[Dict[str, str]] = None
    ):
        super().__init__(daemon=True, name="KeyboardWorker")
        self.on_hotkey = on_hotkey
        self.on_master_hotkey = on_master_hotkey
        self.on_cancel = on_cancel

        # Merge defaults with custom config (ignore empty/None values)
        self.hotkeys = dict(DEFAULT_HOTKEYS)
        if hotkey_config:
            for k, v in hotkey_config.items():
                if v:
                    self.hotkeys[k] = v

        self.stop_event = threading.Event()
        self.listener = None
        self._is_active = False
        self._win32_thread_id: Optional[int] = None
        self.registered_hotkeys: Dict[str, bool] = {}

    def _build_hotkey_map(self) -> Dict[str, Callable]:
        """Constructs the mapping from key-combo strings to handler functions."""
        mapping = {}

        # Master trigger (Quick Command Bar)
        if self.on_master_hotkey and self.hotkeys.get("master"):
            mapping[self.hotkeys["master"]] = self._dispatch_master

        # Direct intent shortcuts
        intent_actions = [
            ("diagnose", Intent.DIAGNOSE),
            ("solve", Intent.SOLVE),
            ("explain", Intent.EXPLAIN),
            ("understand", Intent.UNDERSTAND),
            ("summarize", Intent.SUMMARIZE),
        ]
        for key_name, intent_val in intent_actions:
            combo = self.hotkeys.get(key_name)
            if combo:
                mapping[combo] = lambda iv=intent_val: self._dispatch_intent(iv)

        # Global emergency cancel
        if self.on_cancel:
            cancel_combo = self.hotkeys.get("cancel")
            if cancel_combo:
                mapping[cancel_combo] = self._dispatch_cancel
            # Also register secondary cancel combo <ctrl>+<alt>+c if not taken
            if "<ctrl>+<alt>+c" not in mapping:
                mapping["<ctrl>+<alt>+c"] = self._dispatch_cancel

        return mapping

    def _dispatch_master(self):
        """Dispatches master shortcut on a daemon thread to avoid blocking listener."""
        if not self._is_active:
            return
        print(">> KeyboardWorker: Master hotkey triggered!")
        if self.on_master_hotkey:
            threading.Thread(target=self.on_master_hotkey, daemon=True).start()

    def _dispatch_intent(self, intent: str):
        """Dispatches intent shortcut on a daemon thread."""
        if not self._is_active:
            return
        print(f">> KeyboardWorker: Direct intent triggered: {intent}")
        if self.on_hotkey:
            threading.Thread(target=self.on_hotkey, args=(intent,), daemon=True).start()

    def _dispatch_cancel(self):
        """Dispatches cancel shortcut on a daemon thread."""
        print(">> KeyboardWorker: Global cancel triggered!")
        if self.on_cancel:
            threading.Thread(target=self.on_cancel, daemon=True).start()

    def _run_win32(self, hotkey_map: Dict[str, Callable]) -> bool:
        """Register hotkeys via native Win32 RegisterHotKey and block on GetMessageW."""
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._win32_thread_id = kernel32.GetCurrentThreadId()

        id_to_callback: Dict[int, Tuple[str, Callable]] = {}
        self.registered_hotkeys = {}

        # Force message queue creation on this thread
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

        hotkey_id = 1
        print(f">> KeyboardWorker (Win32): Registering {len(hotkey_map)} global hotkeys:")
        for combo, callback in hotkey_map.items():
            parsed = parse_win32_hotkey(combo)
            if not parsed:
                print(f"   ✗ {combo} (could not parse combo)")
                self.registered_hotkeys[combo] = False
                continue
            mods, vk = parsed
            ok = bool(user32.RegisterHotKey(None, hotkey_id, mods, vk))
            self.registered_hotkeys[combo] = ok
            if ok:
                id_to_callback[hotkey_id] = (combo, callback)
                print(f"   ✓ {combo}")
                hotkey_id += 1
            else:
                err = ctypes.get_last_error()
                print(f"   ✗ {combo} (conflict / already claimed by another app, err={err})")

        if not id_to_callback:
            print(">> KeyboardWorker (Win32): No hotkeys could be registered.")
            return False

        self._is_active = True
        print(f">> KeyboardWorker (Win32): {len(id_to_callback)}/{len(hotkey_map)} hotkeys active (0% idle CPU).")

        try:
            while not self.stop_event.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:  # WM_QUIT (0) or error (-1)
                    break
                if msg.message == _WM_HOTKEY:
                    entry = id_to_callback.get(int(msg.wParam))
                    if entry:
                        _, cb = entry
                        cb()
        finally:
            self._is_active = False
            for hk_id in id_to_callback:
                try:
                    user32.UnregisterHotKey(None, hk_id)
                except Exception:
                    pass
            self._win32_thread_id = None
            print(">> KeyboardWorker (Win32): Stopped.")
        return True

    def _run_pynput(self, hotkey_map: Dict[str, Callable]):
        """Cross-platform fallback using pynput GlobalHotKeys."""
        if not HAS_PYNPUT:
            print(">> KeyboardWorker: pynput is not installed. Global hotkeys disabled.")
            return

        print(f">> KeyboardWorker (pynput): Registering {len(hotkey_map)} global hotkeys:")
        for combo in hotkey_map:
            print(f"   • {combo}")

        try:
            self.listener = keyboard.GlobalHotKeys(hotkey_map)
            self._is_active = True
            self.listener.start()
            print(">> KeyboardWorker (pynput): Hotkey listener active.")
            while not self.stop_event.is_set():
                time.sleep(0.25)
        except Exception as e:
            print(f">> KeyboardWorker Error during hotkey registration: {e}")
        finally:
            self._is_active = False
            if self.listener:
                try:
                    self.listener.stop()
                except Exception:
                    pass
            print(">> KeyboardWorker (pynput): Stopped.")

    def run(self):
        hotkey_map = self._build_hotkey_map()
        if os.name == 'nt':
            try:
                ok = self._run_win32(hotkey_map)
                if ok or self.stop_event.is_set():
                    return
            except Exception as e:
                print(f">> KeyboardWorker Win32 error ({e}); falling back to pynput...")
        self._run_pynput(hotkey_map)

    def stop(self):
        self._is_active = False
        self.stop_event.set()
        if os.name == 'nt' and self._win32_thread_id:
            try:
                import ctypes
                ctypes.windll.user32.PostThreadMessageW(self._win32_thread_id, _WM_QUIT, 0, 0)
            except Exception:
                pass
        if self.listener:
            try:
                self.listener.stop()
            except Exception:
                pass
