# SAAi System: Architectural Overview, Recent Updates, Privacy & Encryption, and Performance Analysis

**Document Version:** 2.0  
**Classification:** Technical Architecture & System Assessment  
**System Designation:** SAAi (Screen-Aware Artificial Intelligence / Screen Task Assistant)  
**Target Environment:** Windows 10 / 11 (primary), Cross-Platform Desktop & Peripheral Deployment  

---

## Executive Summary

The **Screen-Aware Artificial Intelligence (SAAi) System** (integrated under the **BlackBox Pro** / **ScreenTaskAssistant** framework) is an ambient, multimodal desktop assistant that connects developer intent, live display context, and generative AI reasoning. By combining on-demand screen capture, dual-modality triggering (voice wake-word **and** native global keyboard shortcuts), localized regex-based intent routing, and cloud-hosted multimodal Vision-Language Models (VLMs), SAAi lets users query their workspace effortlessly with minimal context switching.

**Version 2.0** reflects major engineering upgrades implemented in the live codebase:
- **Dual-Modality Activation:** Added kernel-level Win32 global hotkeys (`RegisterHotKey`), a Spotlight-style Quick Command Bar (`Ctrl+Alt+B`), and CapsLock-safe in-overlay keyboard shortcuts alongside voice activation.
- **Voice Pipeline Hardening:** Fixed follow-up phrase race conditions, broadened phonetic wake-word matching, clamped ambient noise thresholds, enabled custom wake-word queries, and wired a lazy-loaded offline **Vosk** STT fallback.
- **Major Latency Reductions (15–20s $\rightarrow$ ~5–6s multimodal / ~0.9s text TTFT):** Migrated from timing-out `gemini-3.6-flash` to `gemini-2.5-flash` (`thinking_budget=0`) with fast failover (`gemini-3.5-flash-lite` $\rightarrow$ `gemini-flash-lite-latest`), eliminated a **6.1× PNG re-encode overhead** via raw `types.Part.from_bytes`, removed duplicate screen captures over the overlay, and added cooperative stream cancellation (`cancel_event`).
- **UI & Stability Improvements:** Fixed `CommandBarWindow` self-cancellation and Windows foreground focus, prevented `AUTO` layout collapse mid-stream, initialized Windows COM properly for in-process `SAPI.SpVoice` TTS, and added non-destructive concurrency guards.

This document details the updated architecture, implemented capabilities, privacy/security/encryption posture, remaining engineering gaps, and the roadmap toward sub-2-second responsiveness.

---

## 1. Overview of the SAAi System

### 1.1 Updated Dual-Modality Architecture

SAAi runs as a low-overhead background utility residing in the OS system tray. Unlike conventional chat tools that require manual cropping, file uploads, or copy-pasting logs, SAAi snapshots the active display strictly **on demand** at the moment the user activates a voice wake word or keyboard shortcut.

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                 SAAi HOST SYSTEM (v2.0)                                │
│                                                                                        │
│  ┌──────────────────────┐  Wake Word / Query    ┌────────────────────────────────┐     │
│  │   Audio Provider     │ ────────────────────> │          AudioWorker           │     │
│  │ (WebSpeech + Vosk    │                       │ (Phonetic Match & Safe Pause)  │     │
│  │  Offline Fallback)   │                       └───────────────┬────────────────┘     │
│  └──────────────────────┘                                       │                      │
│                                                                 │                      │
│  ┌──────────────────────┐  1-Touch Hotkey       ┌───────────────▼────────────────┐     │
│  │   KeyboardWorker     │ ────────────────────> │      Unified Dispatcher        │     │
│  │ (Win32 RegisterHotKey│                       │   (BlackBoxAgent / src/main.py)│     │
│  │  0% Idle CPU / No    │  Master (Ctrl+Alt+B)  │  • Single Capture BEFORE Show  │     │
│  │  Keylogger Hook)     │ ───> QuickCommandBar  │  • _proc_lock + _cancel_event  │     │
│  └──────────────────────┘                       └───────────────┬────────────────┘     │
│                                                                 │                      │
│  ┌──────────────────────┐     Single Grab       ┌───────────────▼────────────────┐     │
│  │   Vision Provider    │ ────────────────────> │        Intent Classifier       │     │
│  │  (MSS / OpenCV / HW) │                       │  (Local Regex & Pronoun Rules) │     │
│  └──────────────────────┘                       └───────────────┬────────────────┘     │
│                                                                 │ Raw JPEG/PNG Bytes   │
│                                                                 │ (Part.from_bytes)    │
│                                                                 ▼                      │
│  ┌──────────────────────┐    Streamed Markdown  ┌────────────────────────────────┐     │
│  │    Overlay Window    │ <──────────────────── │        Reasoning Engine        │     │
│  │  (Tkinter HUD Panel) │                       │ gemini-2.5-flash (no-think) -> │     │
│  │  Esc/Ctrl+C/R/S/1-4  │                       │ 3.5-flash-lite -> lite-latest  │     │
│  └──────────┬───────────┘                       └────────────────────────────────┘     │
│             │ Opt-In "Read Summary" / Ctrl+R                                           │
│             ▼                                                                          │
│  ┌──────────────────────┐                                                              │
│  │     Voice Output     │                                                              │
│  │ (In-Proc COM SAPI5)  │                                                              │
│  └──────────────────────┘                                                              │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### 1.2 Core Subsystems and Functionality

1. **Hardware Abstraction Layer (HAL) — Vision (`src/core/hal/vision.py`)**:
   - **Software Screen Capture**: Platform-independent `mss` using thread-local instances to prevent race conditions.
   - **Hardware Peripheral Ingestion**: OpenCV-backed `PeripheralCapture` for external UVC capture cards, USB webcams, or dual-machine setups (e.g., HDMI capture via Raspberry Pi Zero 2W USB gadget mode).
   - **Dynamic Downsampled Diffing**: Compares consecutive 64×64 frames against a 5% delta threshold when `force=False`.
   - **Resolution Normalization**: Auto-clamps images to a maximum 1024×1024 bounding box and encodes to **JPEG (quality 75, ~88 KB typical)** purely in memory.

2. **Hardware Abstraction Layer (HAL) — Audio & Speech Recognition (`src/core/hal/audio.py`, `src/core/hal/audio_worker.py`)**:
   - **Acoustic Ingestion**: Background listener via `speech_recognition` with tuned endpointing (`pause_threshold = 0.55`, `non_speaking_duration = 0.35`, `phrase_threshold = 0.25`, `phrase_time_limit = 10s`).
   - **Safe Ambient Calibration**: `adjust_for_ambient_noise(duration=0.6)` clamped to `[120, 1500]` so noisy startup spikes can never deafen the microphone.
   - **Dual-Mode STT (Online + Offline Fallback)**: Uses Google Web Speech API when online for maximum accuracy, and lazily loads the bundled offline **Vosk** model (`model/vosk-model-small-en-us-0.15`, ~0.46s load) automatically on `RequestError`.
   - **Strict Wake-Word Protocol with Phonetic Resilience**: Requires `"BlackBox"` (or close STT variants via regex: `black/block/back` + `box/boks/bucks/bugs/backs`) or an explicit `CANCEL` word (`stop`, `cancel`, `abort`, `quit`, `nevermind`). Ambient conversation without the wake word is ignored.
   - **Race-Free Follow-Up Capture**: `AudioWorker` pauses immediately upon wake-word detection so follow-up speech stays queued for `_process_command()` instead of being swallowed and discarded.

3. **Hardware Abstraction Layer (HAL) — Keyboard Activation (`src/core/hal/keyboard_worker.py`, `src/core/hal/command_bar.py`)**:
   - **Native Win32 Kernel Hotkeys**: On Windows, registers global chords via `RegisterHotKey` + `GetMessageW` with `MOD_NOREPEAT` (0% idle CPU, immune to `AltGr`, `Ctrl+Alt` control-char translation, CapsLock, and stuck modifier state). Logs `✓`/`✗` registration status for every shortcut and detects conflicts immediately.
   - **Cross-Platform Fallback**: Uses `pynput.keyboard.GlobalHotKeys` automatically on macOS and Linux.
   - **Quick Command Bar (`Ctrl+Alt+B`)**: Spotlight-style floating input pill that freezes the screen buffer **before** appearing, enforces Windows foreground focus (`SetWindowPos` + `SetForegroundWindow`), clears placeholder text on first keystroke, and supports `Tab` cycling through slash intent chips (`/diagnose`, `/solve`, `/explain`, `/summarize`, `/understand`).
   - **Custom Persistence**: Key mappings are stored and loaded via `load_hotkeys()` / `save_hotkeys()` in `src/core/config_manager.py`.

   | Global / Overlay Shortcut | Action / Mode | Behavior |
   | :--- | :--- | :--- |
   | **`Ctrl + Alt + B`** | Quick Command Bar | Snaps screen first, opens Omnibar for free-form queries or `/intent` chips |
   | **`Ctrl + Alt + D`** | `DIAGNOSE` (1-Touch) | Instant scan for errors, stack traces, and compiler bugs |
   | **`Ctrl + Alt + S`** | `SOLVE` (1-Touch) | Synthesizes targeted code fixes and terminal commands |
   | **`Ctrl + Alt + E`** | `EXPLAIN` (1-Touch) | Explains visible code, schemas, or UI layout |
   | **`Ctrl + Alt + U`** | `UNDERSTAND` (1-Touch) | Maps and describes visible windows, controls, and content |
   | **`Ctrl + Alt + M`** | `SUMMARIZE` (1-Touch) | Condenses visible documentation, logs, or text |
   | **`Ctrl + Alt + X` / `C`** | Global Cancel | Sets `_cancel_event`, halts active streaming and TTS, resets to idle |
   | **`Esc`** *(overlay)* | Dismiss / Cancel | Closes overlay & Command Bar; cancels silently if idle |
   | **`Ctrl + C`** *(overlay)* | Smart Copy | Copies selection, extracted `ACTION` block, or full response (CapsLock-safe) |
   | **`Ctrl + R`** *(overlay)* | Read Summary | Triggers opt-in TTS readout (CapsLock-safe) |
   | **`Ctrl + S`** *(overlay)* | Save Report | Opens native Save Dialog to export Markdown report (CapsLock-safe) |
   | **`Ctrl + 1`..`4`** *(overlay)* | Viewport Size | Switches `COMPACT`, `AUTO`, `STANDARD`, `EXPANDED` layouts |

4. **Deterministic Intent Classifier & Pronoun Resolution (`src/core/reasoning/intent_classifier.py`)**:
   - **Local Regex Engine (< 5 ms)**: Routes commands into `UNDERSTAND`, `DIAGNOSE`, `SOLVE`, `EXPLAIN`, `SUMMARIZE`, and `CANCEL` without cloud round-trips.
   - **Custom Query Passthrough**: Any non-empty phrase spoken *with the wake word* or entered via the **Quick Command Bar** executes cleanly even if outside predefined regex rules (falling back to `UNDERSTAND` intent), while direct non-wake-word phrases remain strictly ignored.
   - **Deictic Pronoun Grounding**: Instructs the VLM to resolve *"this"*, *"that"*, *"here"*, and *"it"* against the captured screen context.

5. **Cognitive Multimodal Reasoning Engine (`src/core/reasoning/vlm.py`)**:
   - **Active Model & Fallback Chain**: `gemini-2.5-flash` (primary, `thinking_budget=0`) $\rightarrow$ `gemini-3.5-flash-lite` $\rightarrow$ `gemini-flash-lite-latest`.
   - **Fail-Fast Timeout & Circuit Breaker**: Configured with a **15-second per-request HTTP timeout**, `retry_options.attempts=1`, and a **300-second cooldown quarantine** triggered on HTTP `429`, `500`, `503`, `404`, `ReadTimeout`, `ConnectTimeout`, `DEADLINE_EXCEEDED`, and connection errors — including mid-stream `503` interruptions.
   - **Direct Binary Image Transmission**: Sends raw compressed image bytes via `types.Part.from_bytes(data=image_bytes, mime_type=mime)` with header magic-byte detection (`JPEG`/`PNG`/`WEBP`/`GIF`), eliminating PIL decoding and the SDK's **6.1× larger PNG re-encode**.
   - **Cooperative Cancellation**: Checks `_cancel_event` inside the streaming iterator (backwards-compatible with existing `analyze_stream(image_bytes, prompt)` callers).
   - **Structured Response Standard**: Enforces `ANSWER:`, `REASON:`, and `ACTION:` anchors in clean Markdown.

6. **User Interface & Feedback (`src/core/hal/overlay.py`, `src/core/hal/tray.py`, `src/core/actions/voice_output.py`)**:
   - **Borderless Dark-Mode HUD**: Topmost Tkinter overlay using Win32 `SetWindowPos(HWND_TOPMOST)` so it reliably appears above fullscreen IDEs/browsers, displaying a 5-stage pipeline indicator (*Screen $\rightarrow$ Context $\rightarrow$ Problems $\rightarrow$ Solution $\rightarrow$ Complete*).
   - **Stable Adaptive Sizing**: `AUTO` mode locks to `STANDARD` (500×400) across **all** active reasoning/streaming states so the text area never collapses mid-stream, then transitions cleanly to `COMPACT` (360×130), `STANDARD`, or `EXPANDED` (680×540) on completion.
   - **In-Process COM Speech Synthesis**: Uses `pythoncom.CoInitialize()` + `win32com.client.Dispatch("SAPI.SpVoice")` on a dedicated daemon worker thread (zero PowerShell spawn spikes, PowerShell fallback kept only if COM fails). TTS is **strictly opt-in** via the Read Summary button or `Ctrl+R`.
   - **Concurrency Protection**: `_proc_lock` and `_is_processing` guard against overlapping triggers without wiping an active answer.

---

## 2. Recent Engineering Updates Completed (v1.0 $\rightarrow$ v2.0)

| Area | Issue Identified in v1.0 | Solution Implemented in v2.0 | Verified Impact |
| :--- | :--- | :--- | :--- |
| **Keyboard Activation** | Voice-only workflow blocked silent/noisy environments; `pynput` on Windows failed on `Ctrl+Alt` control chars, `AltGr`, and stuck keys | Implemented native Win32 `RegisterHotKey` + `QuickCommandBar` + CapsLock-safe in-overlay bindings | **8/8** global hotkeys registered cleanly, **0%** idle CPU |
| **Voice Follow-Up Race** | `AudioWorker` read and discarded follow-up speech before `_process_command()` could consume it | Paused `AudioWorker` immediately on wake-word match; kept queue open for follow-up polling | Follow-up phrases preserved cleanly in unit test |
| **Wake-Word & Custom Queries** | Minor STT typos (`"block box"`) and non-regex phrases (`"read the first paragraph"`) were silently dropped | Added phonetic regex matcher + greeting stripping + passthrough for wake-word / Command Bar queries | Custom queries like `"Hey BlackBox, what file name is visible?"` answer accurately |
| **Offline STT Resilience** | Network errors caused complete speech failure despite bundled Vosk model | Wired lazy-loaded offline Vosk fallback (`model/vosk-model-small-en-us-0.15`, ~0.46s load) on `RequestError` | Voice commands remain functional during transient STT outages |
| **VLM Model Availability** | `gemini-3.6-flash`, `gemini-3.5-flash`, and `gemini-3.1-flash-lite` all hit `>10s` `ReadTimeout` with no timeout set | Updated chain to `gemini-2.5-flash` (`thinking_budget=0`) $\rightarrow$ `gemini-3.5-flash-lite` $\rightarrow$ `gemini-flash-lite-latest` with 15s timeout & mid-stream cooldown | Text TTFT dropped to **0.90s** (`gemini-2.5-flash`) / **1.24s** (`gemini-3.5-flash-lite`) |
| **Image Upload Overhead** | Passing `PIL.Image` caused `google-genai` to re-encode 88 KB JPEG into **536 KB PNG (6.1× larger)** | Sent raw bytes via `types.Part.from_bytes()` with header magic-byte MIME detection | **83% reduction** in image payload size; zero PIL re-encode cost |
| **Double Capture & Self-Capture** | `overlay.show()` ran before `capture()`, and `_is_urgent()` triggered a second screenshot over the overlay | Snapped screen **once, before** showing overlay or Command Bar; reused `self.context_frame` | **1 capture** per command (verified); overlay never obscures context |
| **Prompt Duplication** | Hotkey triggers passed `_INTENT_PROMPTS[intent]` and got `(Instruction: ...)` appended a second time | Short-circuited normalization for `source == "keyboard"` | Cleaner UI header & fewer wasted input tokens |
| **UI Stability & Load** | Command Bar `hide()` triggered `_handle_cancel()`; `AUTO` collapsed mid-stream; `SAPI5` lacked `CoInitialize()`; empty audio polling spun CPU | Separated `hide(canceled=...)`, extended `active_phases`, added `pythoncom.CoInitialize()`, and yielded on idle loops | Stable HUD rendering, zero busy-wait CPU spin, fast in-process TTS |
| **Stream Cancellation** | Cancel stopped TTS only; active Gemini streams kept running and overwriting the UI | Added cooperative `_cancel_event` checked inside `ReasoningEngine.analyze_stream()` & `VoiceOutput.stream_to_overlay()` | Instant stop on `Ctrl+Alt+X` / `Ctrl+Alt+C` / `Esc` |

### Verification Status
All automated test suites pass:
- `tests/test_keyboard_activation.py` — **9/9 PASS** (config persistence, Win32 parser, live 8/8 hotkey registration & shutdown, wake-word variants, follow-up queue preservation, MIME detection, `cancel_event`)
- `tests/test_progress_flow.py` — **4/4 PASS**
- `tests/test_intent_classifier.py` — **1/1 PASS**
- `tests/test_voice_commands.py` — **68/68 PASS**
- `tests/test_fast_fallback.py` — **PASS**
- `tests/test_size_modes.py` — **5/5 PASS**
- `tests/test_progress_visual_states.py` — **10/10 PASS**
- `tests/test_config_manager.py` — **PASS**
- `tests/test_reasoning_integration.py` — **4/4 PASS** (live multimodal streaming)

---

## 3. Benefits and Remaining Limitations

### 3.1 Key Benefits

| Advantage Domain | Technical Implementation | Operational Effectiveness |
| :--- | :--- | :--- |
| **Dual-Modality Access** | Parallel `AudioWorker` (voice) + native Win32 `KeyboardWorker` (hotkeys) + `QuickCommandBar` | Works seamlessly hands-free at a private desk **and** silently in offices, libraries, or meetings. |
| **Zero-Friction Context Awareness** | Single screen buffer snapshot taken immediately at trigger time, before HUD renders | Eliminates manual cropping, copy-pasting, and uploading of errors or terminal logs. |
| **100% Deterministic Hotkey Routing** | Direct 1-touch shortcuts (`Ctrl+Alt+D/S/E/U/M`) bypass STT & regex ambiguity | Instantaneous intent activation with zero transcription errors. |
| **Deictic Grounding** | Local pronoun instructions ground *"this"*, *"that"*, *"here"* on the active frame | Natural phrasing without reciting file paths or UI coordinates. |
| **Resilient Tri-Tier Failover** | `gemini-2.5-flash` $\rightarrow$ `gemini-3.5-flash-lite` $\rightarrow$ `gemini-flash-lite-latest` + 5-min cooldown + 15s timeout | Self-heals automatically during `503` spikes, rate limits, or timeouts. |
| **Offline STT Safety Net** | Lazy-loaded local Vosk model on `RequestError` | Preserves speech transcription locally if Web Speech API is unreachable. |
| **Low Ambient Overhead** | Kernel-level `RegisterHotKey` + idle queue blocking + in-process COM SAPI5 | Near-zero idle CPU usage and no per-keystroke global hooks. |
| **Hardware Extensibility** | Modular vision factory (`mss` software / OpenCV UVC hardware) | Supports air-gapped or dual-machine HDMI capture setups (e.g., Raspberry Pi Zero 2W). |
| **Structured Developer Output** | Enforced `ANSWER` $\rightarrow$ `REASON` $\rightarrow$ `ACTION` schema + smart `Ctrl+C` copy | Puts actionable commands and patches front and center. |

### 3.2 Remaining Limitations

1. **Cloud VLM Round-Trip Latency (~5–6s Multimodal)**:
   - While text TTFT is under 1s (`0.90s`) and keyboard triggers eliminate 3.5–5.5s of STT delay, full-screen multimodal reasoning still relies on WAN upload and cloud vision tokenization (~5–6s end-to-end).
2. **Full-Screen Context Scope**:
   - Capturing the entire primary monitor may include unrelated open windows (email, chat, browser tabs) alongside the active IDE/terminal.
3. **Plaintext API Key at Rest**:
   - `%APPDATA%\ScreenTaskAssistant\config.json` currently stores the Gemini API key in plaintext JSON (see Section 4.3).
4. **Cloud Dependency for Reasoning**:
   - Although intent routing and Vosk STT fallback run locally, visual reasoning itself still requires internet access to Google Gemini endpoints.

---

## 4. Privacy, Security, and Encryption Architecture

SAAi is designed around **data minimization**, **encrypted transport**, **user-initiated capture only**, and **zero keylogging**. The table and sections below distinguish clearly between controls that are **implemented today** and **planned hardenings**.

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                            SECURITY & ENCRYPTION POSTURE (v2.0)                        │
│                                                                                        │
│  USER INPUT PRIVACY:                                                                   │
│  ├── Keyboard: Win32 RegisterHotKey (kernel-filtered; NO keylogger / NO WH_KEYBOARD_LL)│
│  ├── Voice:    Strict Wake-Word Gate (ambient chatter ignored, never sent to VLM)      │
│  └── Capture:  On-Demand ONLY (no continuous screen recording or background streaming) │
│                                                                                        │
│  LOCAL PROCESSING & VOLATILE MEMORY:                                                   │
│  ├── Intent Classifier: 100% local regex (< 5ms, zero cloud call)                      │
│  ├── Frame Buffers:     In-memory NumPy/bytes only (never saved as PNG/JPG to disk)    │
│  ├── Offline STT:       Bundled Vosk fallback runs 100% on-device on network failure   │
│  ├── Lifecycle:         context_frame cleared in finally{} immediately after query     │
│  └── TTS Output:        Local Windows COM SAPI5, strictly opt-in (Read Summary/Ctrl+R) │
│                                                                                        │
│  LOCAL PERSISTENT STORAGE:                                                             │
│  ├── Reports:  Exported ONLY on explicit user click/Ctrl+S via native Save Dialog      │
│  └── Config:   %APPDATA%/ScreenTaskAssistant/config.json                               │
│                • UI prefs & hotkeys (non-sensitive JSON)                               │
│                • API key: ⚠️ Plaintext today -> 🔒 Target: Windows DPAPI / OS Keyring  │
│                                                                                        │
│  DATA-IN-TRANSIT (EXTERNAL NETWORK BOUNDARY):                                          │
│  ├── Gemini VLM:    generativelanguage.googleapis.com (TLS 1.2/1.3, Forward Secrecy)   │
│  └── Web Speech:    www.google.com/speech-api (HTTPS Encrypted Tunnel)                 │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### 4.1 Data-in-Transit Encryption
- **TLS 1.2 / TLS 1.3 Across All Cloud Calls**:
  - Every request to Google GenAI endpoints (`generativelanguage.googleapis.com`) and the Google Web Speech API travels strictly over encrypted HTTPS/TLS tunnels.
  - Modern cipher suites (**AES-128-GCM**, **AES-256-GCM**, **ChaCha20-Poly1305**) paired with ephemeral Diffie-Hellman key exchange (**ECDHE**) provide **cryptographic forward secrecy** — past captured traffic cannot be decrypted even if a long-term key is later exposed.
- **Tamper Protection & Integrity**:
  - Authenticated encryption tags (GCM / HMAC-SHA256) ensure screenshots, prompts, and streamed AI responses cannot be inspected, spoofed, or modified by Man-in-the-Middle (MITM) attackers on untrusted networks (e.g., public Wi-Fi).
- **Strict Timeout & Fail-Fast Behavior**:
  - Connections enforce a 15-second timeout with `attempts=1` retry, preventing hanging sockets or repeated unintended re-transmissions of sensitive screen payloads.

### 4.2 Implemented Privacy Safeguards (Privacy-by-Design)
- **Zero Keylogging Architecture (Kernel-Level `RegisterHotKey`)**:
  - Unlike global low-level hooks (`WH_KEYBOARD_LL`), Windows `RegisterHotKey` **never observes, intercepts, or logs arbitrary keystrokes**. Passwords, tokens, messages, and source code typed by the user are completely invisible to SAAi; the OS kernel only delivers a `WM_HOTKEY` event when an exact registered chord (e.g., `Ctrl+Alt+D`) is pressed.
- **Strictly On-Demand Screen Capture**:
  - SAAi does **not** continuously record, poll, buffer, or upload video of the desktop. A single frame is captured *only* when the user explicitly presses a hotkey or speaks the wake word.
- **Ephemeral In-Memory Frame Handling**:
  - Captured screen frames remain strictly in volatile RAM (`bytes` / NumPy arrays). Frames are **never written to disk** as temporary image files (eliminating forensic residue) and `self.context_frame` is explicitly reset to `None` inside the `finally` block as soon as the request completes, errors, or is cancelled.
- **Strict Wake-Word Gating & Local Intent Routing**:
  - Background chatter that does not contain the wake word (or a `CANCEL` command) is ignored locally and never triggers a screenshot or VLM upload. Intent classification runs 100% locally using compiled Python regular expressions.
- **Offline Speech Fallback & Local Opt-In TTS**:
  - When online STT fails or is blocked, SAAi falls back to the local **Vosk** model (`model/vosk-model-small-en-us-0.15`), keeping audio transcription strictly on-device. Speech output uses local Windows `SAPI.SpVoice` and only speaks when explicitly triggered by the user.
- **User-Controlled Exports & Instant Abort**:
  - No conversation history or screenshots are persisted in a hidden database. Markdown reports are saved only when the user clicks **Save Report** / presses `Ctrl+S` and selects a destination. Pressing `Ctrl+Alt+X`, `Ctrl+Alt+C`, or `Esc` immediately trips `_cancel_event` to abort streaming and discard the in-memory frame.

### 4.3 Known Security Gaps & Recommended Hardenings
- **Plaintext API Key Storage (`config.json`) — *Remediation Planned***:
  - `src/core/config_manager.py` currently stores the Gemini API key in plaintext JSON at `%APPDATA%\ScreenTaskAssistant\config.json` (accessible to any standard-user process running under the same account).
  - *Recommended Fix*: Encrypt credentials at rest using **Windows DPAPI** (`CryptProtectData` / `CryptUnprotectData`) or the OS **Keyring** (`keyring` library is already available in the Python environment), binding secrets to the user's Windows login profile.
- **Full-Screen Redaction & ROI Cropping — *Remediation Planned***:
  - Because `SoftwareCapture` grabs the entire monitor, sensitive data visible in background windows (e.g., `.env` files, Slack DMs, browser tokens) is included in the uploaded JPEG.
  - *Recommended Fix*: Implement Win32 active-window cropping (`GetForegroundWindow` + `GetWindowRect`) plus optional secret-pattern/blur masking before transmission.
- **Enterprise Offline Mode — *Roadmap***:
  - Organizations subject to strict SOC 2 / HIPAA / GDPR data-residency policies should pair local **Vosk** / **faster-whisper** STT with a self-hosted or on-device VLM (see Section 5) so zero visual data leaves the host network.

---

## 5. Performance Analysis & Comparison Matrix

### 5.1 Current Measured Latency (v2.0)

| Pipeline Stage | v1.0 Baseline | v2.0 Measured (Keyboard) | v2.0 Measured (Voice) |
| :--- | :--- | :--- | :--- |
| **Trigger & STT** | 3.5 – 5.5 s | **0.00 s** (eliminated) | 1.5 – 3.0 s *(tuned endpointing; no follow-up steal)* |
| **Screen Capture (Single)** | 0.4 – 1.0 s *(often doubled)* | **0.03 – 0.15 s** (30 ms warm) | **0.03 – 0.15 s** (30 ms warm) |
| **Image Payload Size** | ~536 KB *(PIL PNG re-encode)* | **~88 KB** (raw JPEG `Part.from_bytes`) | **~88 KB** (raw JPEG `Part.from_bytes`) |
| **VLM Reasoning & Stream** | 6.0 – 9.0 s *(or >10s timeout)* | **~5.0 – 6.0 s** (`0.90s` text TTFT) | **~5.0 – 6.0 s** (`0.90s` text TTFT) |
| **Total End-to-End** | **15.0 – 20.5 s** | **~5.4 s** *(verified live E2E)* | **~6.0 s** *(from wake trigger; verified live E2E)* |

### 5.2 Architectural Evolution Matrix (v1.0 $\rightarrow$ v2.0 $\rightarrow$ Next-Gen Target)

| Subsystem Component | v1.0 Baseline | **v2.0 Current (Implemented)** | Next-Gen Target (< 2s) |
| :--- | :--- | :--- | :--- |
| **Activation Modalities** | Voice only (`"BlackBox"`) | **Voice + Win32 Global Hotkeys + Quick Command Bar + Overlay Keys** | + Hold-to-talk `Alt+Space` hybrid |
| **Keyboard Hook Overhead** | N/A (`pynput` `WH_KEYBOARD_LL` draft) | **Win32 `RegisterHotKey` (0% idle CPU, no keylogger)** | Maintained |
| **Speech-to-Text (STT)** | Google Web Speech only | **Web Speech + clamped calibration + lazy offline Vosk fallback** | Local Faster-Whisper (INT8) + Silero VAD |
| **Screen Ingestion** | `mss` (double capture bug) | **Single pre-overlay `mss` capture (30 ms warm)** | DirectX DXGI (< 10 ms) + Active Window ROI Crop |
| **Image Transport** | `PIL.Image` (re-encoded 536 KB PNG) | **Raw JPEG `types.Part.from_bytes` (~88 KB, -83%)** | ROI-cropped JPEG/WebP (~20–30 KB) |
| **Reasoning Engine** | `gemini-3.6-flash` (no timeout, stalled) | **`gemini-2.5-flash` (`thinking_budget=0`) + `3.5-flash-lite` + `lite-latest` (15s timeout, mid-stream cooldown)** | Hybrid local Edge VLM (Moondream/Qwen2-VL) + Gemini Live API |
| **Cancellation** | TTS only | **Cooperative `_cancel_event` stops active stream + TTS + discards frame** | Maintained |
| **TTS Engine** | COM init bug $\rightarrow$ PowerShell spawns | **In-process COM `SAPI.SpVoice` (`CoInitialize`), opt-in** | Streaming interleaved sentence synthesis |
| **Local API Key Storage** | Plaintext JSON (`config.json`) | Plaintext JSON *(documented gap)* | **Windows DPAPI / OS Keyring encryption** |
| **Data-in-Transit** | TLS 1.2 / 1.3 | **TLS 1.2 / 1.3 (Forward Secrecy, GCM/HMAC integrity)** | Maintained + optional zero-egress local mode |
| **Overall Latency** | **15.0 – 20.5 s** | **~5.4 – 6.0 s** *(multimodal)* / **0.90 s** *(text TTFT)* | **1.5 – 2.5 s** *(multimodal)* |

### 5.3 Next Steps / Potential Future Work

1. **Encrypt API Keys at Rest (High Priority):** Migrate `src/core/config_manager.py` to Windows DPAPI / `keyring` with automatic one-time migration of existing plaintext keys.
2. **Active-Window ROI Cropping & Redaction:** Use Win32 `GetForegroundWindow()` / `GetWindowRect()` to crop only the focused IDE or terminal window — simultaneously cutting visual tokens/upload size by ~70% **and** reducing accidental exposure of background windows.
3. **Hold-to-Talk Hybrid (`Alt+Space`):** Optional push-to-talk mode that bypasses wake-word detection and ends capture immediately on key release.
4. **DirectX Desktop Duplication (DXGI):** Replace `mss` on Windows to drop frame grab time from ~30 ms to `< 10 ms`.
5. **Local Edge VLM & Gemini Live WebSockets:** Add optional on-device SLM routing (Moondream 2 / SmolVLM / Qwen2-VL-2B) for private offline `UNDERSTAND`/`EXPLAIN` queries and persistent WebSocket streaming for sub-2-second cloud pair-programming.
6. **PyInstaller Packaging Sync:** Include `keyboard_worker`, `command_bar`, and `intent_classifier` cleanly in `ScreenTaskAssistant.spec` (and wire `hidden_imports` into `Analysis`) so standalone `.exe` builds match source execution.

---

## 6. Conclusion

With **Version 2.0**, the **SAAi System** has evolved from a slow, voice-only prototype into a reliable, dual-modality desktop companion. Native Win32 kernel hotkeys (`RegisterHotKey`), a Spotlight-style Quick Command Bar, race-free voice triggering with offline Vosk fallback, raw binary image streaming, `thinking_budget=0` inference, and fast circuit-breaker failover together resolve the reliability bottlenecks and cut turnaround time from **15–20 seconds down to ~5–6 seconds** end-to-end (with `0.90s` text TTFT).

From a **privacy and security** perspective, all network traffic is protected by **TLS 1.2/1.3 with forward secrecy**, screen captures are **strictly on-demand and ephemeral in RAM**, intent classification and fallback STT run **locally**, and keyboard shortcuts use **non-keylogging kernel registration**. Completing **DPAPI/Keyring encryption for `config.json`**, **active-window ROI cropping**, and **optional local Edge VLM execution** will close the remaining compliance gaps and push SAAi into the sub-2-second, enterprise-ready tier.
