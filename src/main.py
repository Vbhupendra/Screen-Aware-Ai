import os
import sys

# Add the project root to sys.path so compiled binaries recognize the 'src'
# package layout regardless of the working directory at launch time.
root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if root_dir not in sys.path:
    sys.path.insert(0, root_dir)

# Also insert the src/ directory itself so bare module names resolve inside
# PyInstaller's extracted temp tree (belt-and-suspenders for packed .exe).
_src_dir = os.path.dirname(os.path.abspath(__file__))
if _src_dir not in sys.path:
    sys.path.insert(0, _src_dir)

import time
import threading
from typing import Optional

from src.config import (
    VOSK_MODEL_PATH, 
    DEFAULT_VISION_SOURCE, 
    VISION_DEVICE_INDEX, 
    GOOGLE_API_KEY, 
    WAKE_WORD,
    APP_NAME,
    MODEL_NAME
)
from src.core.hal.audio import AudioProvider
from src.core.hal.vision import get_vision_provider
from src.core.reasoning.vlm import ReasoningEngine
from src.core.actions.voice_output import VoiceOutput
from src.core.hal.tray import TrayManager
from src.core.hal.overlay import OverlayWindow

from src.core.hal.audio_worker import AudioWorker, has_wake_word, strip_wake_word
from src.core.hal.keyboard_worker import KeyboardWorker
from src.core.config_manager import load_hotkeys
from src.core.reasoning.intent_classifier import IntentClassifier, Intent

# ---------------------------------------------------------------------------
# Module-level constants – built once, reused on every command
# ---------------------------------------------------------------------------
_INTENT_PROMPTS = {
    Intent.UNDERSTAND: "Analyze and describe what is currently visible on my screen.",
    Intent.DIAGNOSE:   "Check the screen for any errors, bugs, or anomalies, and diagnose the issue.",
    Intent.SOLVE:      "Provide a complete, step-by-step solution or code fix to resolve the problem visible on the screen.",
    Intent.EXPLAIN:    "Explain the code, interface, or layout shown on my screen.",
    Intent.SUMMARIZE:  "Provide a concise summary of the content and structure on my screen."
}

# Short generic triggers whose full text should be REPLACED by the intent prompt
_GENERIC_TRIGGERS = {
    Intent.UNDERSTAND: {"what's this", "what is this", "what's on my screen", "what is on my screen",
                        "what do you see", "describe this", "describe the screen",
                        "look at this", "check this", "check that", "what am i looking at"},
    Intent.DIAGNOSE:   {"what's wrong", "what is wrong", "find the error", "find error",
                        "find the bug", "find the problem", "diagnose", "analyze the error",
                        "what's the bug", "what is the bug", "look for error",
                        "any error", "check for error", "check the error", "debug this"},
    Intent.SOLVE:      {"fix this", "solve this", "solve that", "fix the bug", "correct this",
                        "resolve this", "fix it", "solve it", "make it work"},
    Intent.EXPLAIN:    {"explain this", "explain that", "explain how", "explain why",
                        "what does this mean", "how does this work", "explain the code"},
    Intent.SUMMARIZE:  {"summarize this", "give me a summary", "what is the summary",
                        "summarize the screen", "summarize the text"}
}

# Single shared instance — avoids recreating on every voice command
_classifier = IntentClassifier()

class ScreenAwareAiAgent:
    def __init__(self):
        self.running = True
        self.context_frame = None  # Pre-initialize to prevent AttributeError before first wake-word
        self._is_processing = False
        self._proc_lock = threading.Lock()
        self._cancel_event = threading.Event()
        
        # 1. Initialize Non-blocking Components
        print(f">> Initializing {APP_NAME}...")
        self.speaker = VoiceOutput()
        self.overlay = OverlayWindow()
        self.vision = get_vision_provider(DEFAULT_VISION_SOURCE, VISION_DEVICE_INDEX)
        
        # Resolve API key storage lifecycle
        from src.core.config_manager import load_api_key, save_api_key
        
        key = load_api_key()
        if not key and GOOGLE_API_KEY:
            print(">> API Key found in env/.env. Syncing to config.json...")
            save_api_key(GOOGLE_API_KEY)
            key = GOOGLE_API_KEY
            
        if key:
            self._init_brain_and_audio(key)
        else:
            self.brain = None
            self.ear = None
            self.audio_worker = None
            
        # Initialize Tray with callbacks
        self.tray = TrayManager(
            on_exit_callback=self.stop,
            on_restart_callback=self.restart,
            on_show_callback=self.overlay.show,
            on_hide_callback=self.overlay.hide
        )

        # Register overlay action-button callbacks (including cancel)
        self.overlay.set_callbacks(
            on_read=self._handle_read_aloud,
            on_save_report=self._handle_save_report,
            on_cancel=self._handle_cancel
        )

        # Initialize Keyboard Worker for zero-latency hotkeys
        self.keyboard_worker = KeyboardWorker(
            on_hotkey=self._on_keyboard_trigger,
            on_master_hotkey=self._on_master_hotkey,
            on_cancel=self._handle_cancel,
            hotkey_config=load_hotkeys()
        )

    def _init_brain_and_audio(self, key):
        """Initializes components requiring a valid API key."""
        print(">> Initializing AI and Audio engines...")
        self.brain = ReasoningEngine(api_key=key)
        self.ear = AudioProvider(model_path=VOSK_MODEL_PATH)
        self.audio_worker = AudioWorker(
            ear_provider=self.ear, 
            callback=self._on_wake_word
        )

    def start(self):
        # Start system tray in background thread
        self.tray.run()

        # Start global keyboard listener
        if hasattr(self, 'keyboard_worker') and self.keyboard_worker:
            self.keyboard_worker.start()
        
        from src.core.config_manager import load_api_key, save_api_key
        key = load_api_key()
        
        if key:
            self.ear.start_listening()
            self.audio_worker.start()
            self.speaker.speak(f"{APP_NAME} Pro is active.")
            self.tray.notify(APP_NAME, "Assistant is online and listening.")
        else:
            print(">> Intercepting startup: No API key found. Requesting key via overlay UI...")
            
            def _on_key_saved(entered_key):
                if save_api_key(entered_key):
                    self._init_brain_and_audio(entered_key)
                    self.ear.start_listening()
                    self.audio_worker.start()
                    self.speaker.speak(f"{APP_NAME} Pro is active.")
                    self.tray.notify(APP_NAME, "Assistant is online and listening.")
                    return True
                return False
                
            self.overlay.show_key_input(_on_key_saved)
            
        # Start Tkinter event loop (Blocks main thread)
        self.overlay.run()

    def stop(self):
        print(f">> Stopping {APP_NAME}...")
        self.running = False
        if hasattr(self, 'keyboard_worker') and self.keyboard_worker:
            self.keyboard_worker.stop()
        if hasattr(self, 'audio_worker') and self.audio_worker:
            self.audio_worker.stop()
        if hasattr(self, 'ear') and self.ear:
            self.ear.stop()
        self.vision.cleanup()
        self.speaker.stop()
        print(">> Shutdown Complete.")
        
        # Stop Tkinter event loop to allow main thread to exit cleanly
        if hasattr(self, 'overlay') and self.overlay.root:
            try:
                self.overlay.root.quit()
            except Exception:
                pass
                
        # Only exit if not restarting
        if not getattr(self, '_restarting', False):
            sys.exit(0)

    # ── Overlay Action Button Handlers ────────────────────────────────────────

    def _handle_read_aloud(self, text: str):
        """Called by overlay Read Summary button.
        Receives clean, code-stripped text and speaks it aloud.
        Runs on a daemon thread so Tkinter is never blocked.
        """
        if not text:
            return
        print(">> Read Summary requested. Speaking clean text...")
        self.speaker.stop_speaking()
        self.speaker.speak(text)

    def _handle_save_report(self, markdown_text: str):
        """Called by overlay Save Report button.
        Opens a native save-file dialog (on the Tkinter main thread via after())
        and writes the full markdown content to the chosen location.
        """
        import datetime
        from tkinter import filedialog, messagebox

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        default_name = f"ScreenAwareAi_Report_{timestamp}.md"

        def _do_save():
            path = filedialog.asksaveasfilename(
                title="Save Report",
                initialfile=default_name,
                defaultextension=".md",
                filetypes=[
                    ("Markdown files", "*.md"),
                    ("Text files", "*.txt"),
                    ("All files", "*.*")
                ]
            )
            if not path:
                return  # User cancelled
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write("# Screen Aware Ai — Analysis Report\n")
                    f.write(f"*Generated: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*\n\n")
                    f.write("---\n\n")
                    f.write(markdown_text)
                print(f">> Report saved to: {path}")
                messagebox.showinfo("Report Saved", f"Report saved to:\n{path}")
            except Exception as e:
                print(f">> Error saving report: {e}")
                messagebox.showerror("Save Error", f"Could not save report:\n{e}")

        # Schedule on Tkinter's main thread — required for file dialogs
        if hasattr(self, 'overlay') and self.overlay.root:
            self.overlay.root.after(0, _do_save)

    # ──────────────────────────────────────────────────────────────────────────

    def restart(self):
        print(f">> Restarting {APP_NAME}...")
        self._restarting = True
        self.stop()
        
        # Re-initialize and start
        # In a real scenario, we might want to use os.execv to truly restart the process
        # but for this architecture, we'll try a clean re-init
        python = sys.executable
        os.execl(python, python, *sys.argv)

    def _on_wake_word(self, raw_text: str, intent: str = Intent.UNKNOWN):
        """Callback triggered by AudioWorker when wake-word or CANCEL is detected."""
        if intent == Intent.CANCEL:
            self._handle_cancel()
            return

        with self._proc_lock:
            if self._is_processing:
                print(">> Already processing a command. Ignoring duplicate voice trigger.")
                return

        # 1. Context Injection FIRST: Snap screen BEFORE showing overlay!
        print(">> Context Trigger (voice): Snapping screen...")
        self.context_frame = self.vision.capture(force=True)

        # 2. Immediate Visual Feedback (Red status on Tray and Overlay)
        self.tray.update_state('listening')
        self.overlay.clear()
        self.overlay.show()
        self.overlay.update_status('listening')
        self.overlay.append("🎙️ **Listening for command...**\n")
        
        # 3. Process the full command asynchronously so AudioWorker thread is not blocked
        threading.Thread(
            target=self._process_command,
            args=(raw_text, intent, "voice"),
            daemon=True
        ).start()

    def _on_keyboard_trigger(self, intent: str):
        """Direct 1-touch hotkey trigger (Ctrl+Alt+D/S/E/U/M). Bypasses STT latency."""
        if intent == Intent.CANCEL:
            self._handle_cancel()
            return

        with self._proc_lock:
            if self._is_processing:
                print(f">> Already processing a command. Ignoring hotkey {intent} (press Ctrl+Alt+X to cancel).")
                return

        print(f">> Keyboard Trigger received: Intent={intent}")
        # 1. Context Injection FIRST: Snap screen BEFORE showing overlay so Screen Aware Ai never captures itself!
        self.context_frame = self.vision.capture(force=True)

        # 2. Immediate visual feedback
        self.tray.update_state('thinking')
        self.overlay.clear()
        self.overlay.show()
        self.overlay.update_status('analyzing_screen')
        self.overlay.append(f"⚡ **[Hotkey: {intent}] Analyzing screen...**\n")

        # 3. Dispatch to reasoning on a background thread so listener thread never blocks
        prompt = _INTENT_PROMPTS.get(intent, f"Analyze screen for {intent}.")
        threading.Thread(
            target=self._process_command,
            args=(prompt, intent, "keyboard"),
            daemon=True
        ).start()

    def _on_master_hotkey(self):
        """Master shortcut (Ctrl+Alt+B): Snaps screen FIRST, then opens Quick Command Bar."""
        print(">> Master Hotkey Triggered: Freezing screen context and opening Command Bar...")
        self.context_frame = self.vision.capture(force=True)
        self.overlay.show_command_bar(self._on_command_bar_submit)

    def _on_command_bar_submit(self, raw_text: str, intent: Optional[str] = None):
        """Callback when user submits query from Quick Command Bar."""
        print(f">> Quick Command Bar submit: '{raw_text}' (Intent: {intent})")
        with self._proc_lock:
            if self._is_processing:
                print(">> Already processing a command. Ignoring Command Bar submit.")
                return

        if not intent or intent == Intent.UNKNOWN:
            intent = _classifier.classify(raw_text)

        self.tray.update_state('thinking')
        self.overlay.clear()
        self.overlay.show()
        self.overlay.update_status('analyzing_screen')
        self.overlay.append(f"⚡ **Command:** {raw_text}\n\n")

        threading.Thread(
            target=self._process_command,
            args=(raw_text, intent, "command_bar"),
            daemon=True
        ).start()

    def _handle_cancel(self):
        """Cancels any ongoing streaming/speech and resets the application state."""
        print(">> Cancel command received. Stopping current actions...")
        was_active = self._is_processing or self.speaker.is_speaking()
        self._cancel_event.set()
        self.speaker.stop_speaking()
        self.overlay.clear()
        self.overlay.hide_command_bar()
        self.overlay.update_status('cancelled')
        self.tray.update_state('idle')
        if hasattr(self, 'audio_worker') and self.audio_worker:
            self.audio_worker.resume_listening()
        if was_active:
            self.speaker.speak("Action cancelled.")

    def _process_command(self, raw_text: str, intent: str = Intent.UNKNOWN, source: str = "voice"):
        """Handle the vision + reasoning pipeline."""
        with self._proc_lock:
            if self._is_processing:
                print(">> Already processing another command. Skipping redundant concurrent trigger.")
                return
            self._is_processing = True
            self._cancel_event.clear()

        try:
            # Check if the raw utterance explicitly contained the wake word
            had_wake = has_wake_word(raw_text, WAKE_WORD)

            # Clean up command (remove wake-word & leading greeting/punctuation)
            clean_command = strip_wake_word(raw_text, WAKE_WORD)

            # For voice queries with only the wake-word, wait up to 3.0s for follow-up speech
            if not clean_command and source == "voice":
                print(">> Waiting for follow-up command...")
                wait_time = 3.0
                start_time = time.time()
                
                while time.time() - start_time < wait_time:
                    if self._cancel_event.is_set():
                        return
                    if hasattr(self, 'ear') and self.ear:
                        text = self.ear.get_command(timeout=0.1)
                        if text:
                            clean_command = strip_wake_word(text, WAKE_WORD) or text.strip()
                            intent = _classifier.classify(clean_command)
                            break
                    else:
                        time.sleep(0.05)
                
                if not clean_command:
                    clean_command = "Analyze current screen."
                    intent = Intent.UNDERSTAND
            elif not clean_command:
                clean_command = "Analyze current screen."
                intent = Intent.UNDERSTAND
            
            if intent == Intent.UNKNOWN and clean_command:
                intent = _classifier.classify(clean_command)

            if intent == Intent.CANCEL:
                self._handle_cancel()
                return

            # If the user explicitly spoke the wake word or typed in the Command Bar,
            # accept ANY screen query instead of rejecting phrases outside regex rules.
            if intent == Intent.UNKNOWN and (had_wake or source in ("command_bar", "keyboard")):
                print(f">> Custom query accepted ({source}): '{clean_command}'")
                intent = Intent.UNDERSTAND

            icon = "⚡" if source != "voice" else "🔍"

            if intent == Intent.UNKNOWN:
                print(f">> Unknown intent for command: {clean_command}. Skipping task pipeline.")
                self.overlay.clear()
                self.overlay.append(f"{icon} **Command:** {clean_command}\n\n")
                self.overlay.append("❌ **Command not recognized.**\n")
                self.overlay.append("Please use a screen-related command (describe, diagnose, fix, explain, summarize).\n")
                self.overlay.update_status('idle')
                self.tray.update_state('idle')
                if hasattr(self, 'audio_worker') and self.audio_worker:
                    self.audio_worker.resume_listening()
                return

            # Normalize command based on detected intent (avoid double-wrapping keyboard prompts)
            if source == "keyboard":
                clean_command = _INTENT_PROMPTS.get(intent, clean_command)
            elif source == "command_bar" or (had_wake and intent == Intent.UNDERSTAND):
                # Keep custom phrasing clear without overwriting specific questions
                if len(clean_command.split()) <= 3 and any(t in clean_command.lower() for t in _GENERIC_TRIGGERS.get(intent, set())):
                    clean_command = _INTENT_PROMPTS[intent]
            else:
                clean_command = self._normalize_command_with_intent(clean_command, intent)
            
            print(f">> Triggered! Source: {source} | Intent: {intent} | Command: {clean_command}")
            
            # Pause listening to avoid feedback or duplicate triggers
            if hasattr(self, 'audio_worker') and self.audio_worker:
                self.audio_worker.pause_listening()
            
            # Step 1: ANALYZING SCREEN
            self.overlay.clear()
            self.overlay.append(f"{icon} **Command:** {clean_command}\n\n")
            self.overlay.append("📸 **Analyzing the screen...**\n")
            self.overlay.update_status('analyzing_screen')
            self.tray.update_state('thinking')
            
            # Reuse the freshly captured context frame so we NEVER double-capture over our own overlay!
            frame = self.context_frame if self.context_frame is not None else self.vision.capture(force=True)
            
            if not frame:
                print(">> Warning: No image frame captured. Proceeding with text-only.")

            if self._cancel_event.is_set():
                return
            
            # Step 2: UNDERSTANDING CONTEXT
            self.overlay.append("🧠 **Understanding the context...**\n")
            self.overlay.update_status('understanding_context')
            
            # Stream AI response to overlay only — NO auto-speech.
            print(f">> Thinking ({MODEL_NAME})...")
            if not self.brain:
                from src.core.config_manager import load_api_key
                k = load_api_key()
                if k:
                    self._init_brain_and_audio(k)
                else:
                    raise ValueError("No Google GenAI API key configured.")

            self.brain._cancel_event = self._cancel_event
            stream = self.brain.analyze_stream(
                image_bytes=frame,
                prompt=clean_command,
            )
            
            # Prepare overlay before streaming: clear the progress messages and keep Query
            self.overlay.clear()
            self.overlay.append(f"{icon} **Command:** {clean_command}\n")
            self.overlay.append("─" * 40 + "\n\n")
            
            # Display only — no auto TTS. User controls speech via the 'Read Summary' button.
            self.speaker.stream_to_overlay(stream, overlay=self.overlay, cancel_event=self._cancel_event)

            if self._cancel_event.is_set():
                return
            
            # Step 5: COMPLETED state
            self.overlay.update_status('completed')
            self.tray.update_state('idle')
            
        except Exception as e:
            print(f"Error processing command: {e}")
            self.overlay.append(f"\n\n❌ **Error:** {e}\n")
            self.overlay.append("Please verify your API key or network connection.\n")
            self.overlay.update_status('error')
            try:
                self.speaker.speak("I encountered a system error.")
            except Exception as tts_err:
                print(f">> TTS error during error handler: {tts_err}")
            self.tray.update_state('idle')
        finally:
            self.context_frame = None
            with self._proc_lock:
                self._is_processing = False
            if hasattr(self, 'audio_worker') and self.audio_worker:
                self.audio_worker.resume_listening()

    def _normalize_command_with_intent(self, text: str, intent: str) -> str:
        """Standardizes user commands using the classified intent.
        
        Generic/short trigger phrases are replaced with a full optimized prompt.
        Longer, specific user sentences are kept verbatim with the intent appended.
        Uses module-level _INTENT_PROMPTS and _GENERIC_TRIGGERS constants.
        """
        if intent not in _INTENT_PROMPTS:
            return text
        
        cleaned_text = text.lower().strip()
        triggers = _GENERIC_TRIGGERS.get(intent, set())
        
        # Replace with the optimized prompt if the command is a known generic trigger
        # or is too short to carry useful context (<=3 words).
        is_generic = any(trigger in cleaned_text for trigger in triggers) or len(cleaned_text.split()) <= 3
        
        if is_generic:
            return _INTENT_PROMPTS[intent]
        else:
            return f"{text} (Instruction: {_INTENT_PROMPTS[intent]})"

    def _is_urgent(self, text: str) -> bool:
        """Determines if the command requires a fresh/forced capture."""
        keywords = ["look", "read", "error", "see", "describe", "what is", "analyze", "help"]
        return any(keyword in text.lower() for keyword in keywords)

if __name__ == "__main__":
    agent = ScreenAwareAiAgent()
    agent.start()
