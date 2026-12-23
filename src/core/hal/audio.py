import json
import os
import queue
import threading
import time
from typing import Optional
import speech_recognition as sr

class AudioProvider:
    """Handles audio input and STT using Google Web Speech API with offline Vosk fallback."""

    def __init__(self, model_path=None, device_index: Optional[int] = None):
        self.model_path = model_path
        self.device_index = device_index
        self.recognizer = sr.Recognizer()

        # Tuned for fast, reliable wake-word + command capture
        self.recognizer.energy_threshold = 300
        self.recognizer.dynamic_energy_threshold = True
        self.recognizer.pause_threshold = 0.55
        self.recognizer.non_speaking_duration = 0.35
        self.recognizer.phrase_threshold = 0.25

        self.mic = sr.Microphone(device_index=self.device_index)
        self.q = queue.Queue()
        self.running = False
        self.stop_listening_func = None

        # Lazy-loaded offline Vosk model (only initialized if online STT fails)
        self._vosk_model = None
        self._vosk_lock = threading.Lock()
        self._vosk_unavailable = False

    def start_listening(self):
        """Starts background listening thread."""
        if self.running:
            return

        try:
            print(">> Audio Provider: Calibrating for ambient noise... Please wait.")
            with self.mic as source:
                self.recognizer.adjust_for_ambient_noise(source, duration=0.6)
            # Clamp threshold so a noisy calibration spike can never deafen the mic
            clamped = max(120, min(1500, self.recognizer.energy_threshold))
            if clamped != self.recognizer.energy_threshold:
                print(f">> Audio Provider: Clamped energy_threshold {self.recognizer.energy_threshold:.0f} -> {clamped}")
            self.recognizer.energy_threshold = clamped

            print(f">> Audio Provider: Listening (energy_threshold={self.recognizer.energy_threshold:.0f})...")
            self.running = True

            # listen_in_background spawns a daemon thread and manages audio capture automatically
            self.stop_listening_func = self.recognizer.listen_in_background(
                self.mic, self._audio_callback, phrase_time_limit=10
            )
        except Exception as e:
            print(f">> Audio Provider Warning: Microphone initialization failed ({e}). Running without mic.")
            self.running = False

    def _recognize_vosk_fallback(self, audio) -> Optional[str]:
        """Offline fallback using the bundled Vosk model (loaded lazily on demand)."""
        if self._vosk_unavailable or not self.model_path or not os.path.isdir(self.model_path):
            return None

        with self._vosk_lock:
            if self._vosk_model is None:
                try:
                    import vosk
                    vosk.SetLogLevel(-1)
                    print(f">> Audio Provider: Loading offline Vosk fallback from '{self.model_path}'...")
                    self._vosk_model = vosk.Model(self.model_path)
                except Exception as e:
                    print(f">> Audio Provider: Vosk fallback unavailable ({e}).")
                    self._vosk_unavailable = True
                    return None

        try:
            import vosk
            pcm_data = audio.get_raw_data(convert_rate=16000, convert_width=2)
            rec = vosk.KaldiRecognizer(self._vosk_model, 16000)
            rec.AcceptWaveform(pcm_data)
            result = json.loads(rec.FinalResult())
            return result.get("text", "").strip() or None
        except Exception as e:
            print(f">> Audio Provider: Vosk decode error ({e}).")
            return None

    def _audio_callback(self, recognizer, audio):
        """Called automatically on a background thread when a phrase is spoken."""
        if not self.running:
            return

        text = None
        try:
            # Primary: Google Web Speech API (fast & accurate when online)
            text = recognizer.recognize_google(audio)
        except sr.UnknownValueError:
            # Speech was unintelligible / ambient noise
            return
        except sr.RequestError as e:
            print(f"STT Network Error ({e}) — trying offline Vosk fallback...")
            text = self._recognize_vosk_fallback(audio)
        except Exception as e:
            print(f"STT Error: {e}")
            return

        if text:
            print(f"  [STT Heard]: '{text}'")
            self.q.put(text)

    def get_command(self, timeout: float = 0.05) -> Optional[str]:
        """Polls the queue for recognized text."""
        if not self.running:
            time.sleep(timeout)
            return None

        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def clear_queue(self):
        """Empties the text queue to discard old phrases."""
        with self.q.mutex:
            self.q.queue.clear()

    def stop(self):
        self.running = False
        if self.stop_listening_func:
            self.stop_listening_func(wait_for_stop=False)
