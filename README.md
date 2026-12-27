<div align="center">
  <img src="assets/screen-aware-ai-pic.jpeg" alt="Screen Aware AI Banner" width="100%" />
  <h1>Screen Aware AI (SAAi)</h1>
  <p><strong>Privacy-first desktop AI screen overlay with instant BYOK Gemini responses and zero background bloat.</strong></p>
</div>

<p align="center">
  <img src="https://img.shields.io/badge/Version%20-v2.0-blue?style=for-the-badge&logo=git&logoColor=white" alt="Version" />
  <img src="https://img.shields.io/badge/BYOK-Gemini_API-purple?style=for-the-badge&logo=googlegemini&logoColor=white" alt="BYOK Gemini" />
  <img src="https://img.shields.io/badge/Privacy-Zero_Keylogging-brightgreen?style=for-the-badge&logo=shield&logoColor=white" alt="Privacy" />
</p>

![Screen Aware AI Demo](assets/screen-awareai.gif)

---

<div align="center">

| ⚡ `0.90s` TTFT | 📦 `-83%` Payload Size | 💤 `0%` Idle CPU | 🛡️ Zero Keylogging |
| :---: | :---: | :---: | :---: |
| *Streamed HUD answers* | *Optimized capture pipeline* | *Event-driven execution* | *Native `RegisterHotKey` API* |

</div>

---

## 🚀 60-Second Quickstart

Run Screen Aware AI locally in 3 commands using your own free Google Gemini API key:

```bash
# 1. Clone the repository
git clone https://github.com && cd Screen-Aware-Ai

# 2. Install dependencies & configure your free BYOK Gemini API key
pip install -r requirements.txt

# 3. Launch the HUD overlay
python main.py
```

> [!TIP]
> Grab a free API key from [Google AI Studio](https://google.com) — no credit card or middleman subscription required.

---

## ⚙️ How It Works

```text
[Global Hotkey] ──▶ [Smart Screen Capture] ──▶ [Local Router] ──▶ [Your BYOK Gemini API] ──▶ [Streamed HUD Overlay]
```

* **Zero Background Spying:** Uses the OS-native `RegisterHotKey` API—nothing is recorded or transmitted until you explicitly trigger your hotkey.
* **Direct BYOK Routing:** Requests go straight from your machine to Google's API using your own key, keeping your screen context private.
* **Lightweight State Machine:** Visual HUD states (`idle`, `thinking`, `speaking`) keep you informed without stealing window focus.

---

## 📊 Why SAAi?

| Feature | **Screen Aware AI (SAAi)** | Manual Copy-Paste | Heavy AI Overlays |
| :--- | :---: | :---: | :---: |
| **Time-to-First-Token** | **`0.90s` (Streamed)** | ~10–15s (Context switching) | ~2.5s+ |
| **Idle CPU Footprint** | **`0%` (Event-driven)** | `0%` | 5–15% background polling |
| **Keystroke Logging** | **None (`RegisterHotKey`)** | None | Often hooks global input |
| **Pricing Model** | **100% Free (BYOK)** | Free / Paid | $20+/month subscription markup |
| **Multi-Provider BYOK** | 🚧 *On v2.1 Roadmap* | N/A | Locked to vendor |

---

## 🗺️ Roadmap, Pricing & Team

* **Community Edition (Current):** 100% free and open-source with full BYOK Gemini support.
* **Upcoming (v2.1+):** Multi-provider BYOK (OpenAI, Anthropic, local Ollama) and Pro/Team shared prompt presets.
* **Built by Team Resilience:** Engineered by [@Vbhupendra](https://github.com) and contributors.

<div align="center">
  <sub>If Screen Aware AI saves you time, consider giving the repo a ⭐!</sub>
</div>
