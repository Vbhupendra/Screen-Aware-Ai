import re
import threading
import time
from typing import Callable
from src.config import WAKE_WORD
from src.core.reasoning.intent_classifier import IntentClassifier, Intent

# Matches common STT transcriptions of "BlackBox" (e.g. "black box", "blockbox", "black boks", "blackbucks", "backbox")
_WAKE_WORD_PATTERN = re.compile(
    r"\b(?:black|block|back)\s*(?:box|boks|bucks|bugs|backs)\b",
    re.IGNORECASE,
)

def has_wake_word(text: str, wake_word: str = WAKE_WORD) -> bool:
    """Returns True if text contains the wake word or a close STT phonetic variant."""
    if not text:
        return False
    low = text.lower()
    base = wake_word.lower()
    if base in low or base.replace("box", " box") in low:
        return True
    if base == "blackbox" and _WAKE_WORD_PATTERN.search(low):
        return True
    return False

def strip_wake_word(text: str, wake_word: str = WAKE_WORD) -> str:
    """Removes leading greeting + wake word (and trailing punctuation) from a command."""
    if not text:
        return ""
    cleaned = text
    base = re.escape(wake_word.lower())
    cleaned = re.sub(rf"\b(?:hey|hi|ok|okay)\s+{base}\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(rf"\b{base}\b", "", cleaned, flags=re.IGNORECASE)
    if wake_word.lower() == "blackbox":
        cleaned = _WAKE_WORD_PATTERN.sub("", cleaned)
    # Remove leftover leading greetings/punctuation like "hey, " or ", "
    cleaned = re.sub(r"^\s*(?:hey|hi|ok|okay)?[\s,.:;!?-]+", "", cleaned, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", cleaned).strip()

class AudioWorker(threading.Thread):
    def __init__(self, ear_provider, callback: Callable[[str, str], None]):
        super().__init__(daemon=True, name="AudioWorker")
        self.ear = ear_provider
        self.callback = callback
        self.stop_event = threading.Event()
        self._is_listening = True
        self.intent_classifier = IntentClassifier()

    def stop(self):
        self.stop_event.set()
        self._is_listening = False

    def run(self):
        print(f">> AudioWorker: Monitoring for '{WAKE_WORD}'...")
        while not self.stop_event.is_set():
            if not self._is_listening:
                time.sleep(0.1)
                continue

            text = self.ear.get_command(timeout=0.25)
            if not text:
                continue

            intent = self.intent_classifier.classify(text)
            wake_hit = has_wake_word(text, WAKE_WORD)

            # Strict Wake-Word Protocol: trigger on wake-word (incl. phonetic variants) or CANCEL
            if wake_hit or (intent == Intent.CANCEL):
                print(f">> AudioWorker: Triggered! Wake={wake_hit} | Intent={intent} | Text='{text}'")
                # Pause BEFORE dispatching so follow-up speech stays in self.ear.q
                # for _process_command instead of being stolen and ignored here!
                if intent != Intent.CANCEL:
                    self._is_listening = False
                try:
                    self.callback(text, intent)
                except Exception as e:
                    print(f">> AudioWorker callback error: {e}")
                    self._is_listening = True
            else:
                print(f"Heard (ignored — say '{WAKE_WORD}' first): '{text}'")

    def pause_listening(self):
        self._is_listening = False

    def resume_listening(self):
        # Clear any backlog of audio accumulated while paused (like its own voice)
        if hasattr(self.ear, 'clear_queue'):
            self.ear.clear_queue()
        self._is_listening = True
