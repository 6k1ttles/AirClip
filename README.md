<div align="center">

# AirClip

**AirClip — Zero-cloud, instant Universal Clipboard between macOS and Windows. Hit a shortcut to pull and paste text or images directly into your focused field.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/6k1ttles/AirClip?include_prereleases&label=Release)](https://github.com/6k1ttles/AirClip/releases)
[![Platforms](https://img.shields.io/badge/Platforms-macOS%20%7C%20Windows-6c757d.svg)](#installation)

![AirClip Settings](docs/settings.png)

</div>

---

## Why AirClip?

Most cross-platform sharing tools force you to switch windows, pick a receiver, accept a prompt, and then manually copy/paste. **AirClip** works the other way around: copy text or an image on one computer, click into Discord, Telegram, Notion, a terminal, or any text field on the other computer, and press **`Ctrl+Alt+V`** (Windows) or **`Cmd+Option+V`** (macOS). AirClip pulls the remote clipboard on demand and pastes it straight into your active cursor.

### Comparison

| Feature | **AirClip** | LocalSend | KDE Connect | Apple Universal Clipboard |
| --- | :---: | :---: | :---: | :---: |
| **On-demand pull (no windows to open)** | ✅ | ❌ (manual send/accept UI) | ⚠️ (auto-sync / menu) | ⚠️ (background sync) |
| **Direct paste into focused field** | ✅ (`SendInput` / `CGEvent`) | ❌ | ❌ | ❌ (manual `Cmd+V`) |
| **Text + Native Images** | ✅ (UTF-8 + PNG / `CF_DIB` / `NSPasteboard`) | ✅ | ⚠️ (text reliable; images vary) | ✅ |
| **macOS ↔ Windows** | ✅ | ✅ | ⚠️ (unofficial / heavy daemon) | ❌ (Apple-only) |
| **Zero-cloud & Local LAN only** | ✅ | ✅ | ✅ | ❌ (requires iCloud + Bluetooth + Handoff) |
| **mTLS + PIN Bearer + AES-256-GCM** | ✅ | TLS | TLS | Apple ID |

---

## How It Works

```text
+--------------------+         1. mDNS Discovery (_airclip._tcp.local.)         +--------------------+
|   Sender Machine   | <-------------------------------------------------------> |  Receiver Machine  |
|  (macOS / Windows) |                                                           |  (Windows / macOS) |
+--------------------+                                                           +--------------------+
          |                                                                                 |
          |  2. User presses Ctrl+Alt+V / Cmd+Option+V on Receiver                          |
          | <------------------------------------------------------------------------------ |
          |     HTTPS (mTLS) GET /clipboard + Authorization: Bearer <PIN>                   |
          |                                                                                 |
          |  3. Read Clipboard (PIL ImageGrab -> PNG+Base64  OR  pyperclip -> UTF-8 Text)   |
          |     Encrypt JSON payload with AES-256-GCM (Key derived from PIN via HKDF-SHA256)|
          | ------------------------------------------------------------------------------> |
          |     Encrypted LAN Sync (application/octet-stream)                               |
          |                                                                                 |
          |                                         4. Decrypt & Write Native Clipboard     |
          |                                            (CF_DIB + PNG / NSPasteboard PNG+TIFF)|
          |                                         5. Native Keystroke Injection           |
          |                                            (SendInput Ctrl+V / CGEvent Cmd+V)   |
          v                                                                                 v
```

---

## Key Features

- **Text & Images Out of the Box:** Copies plain UTF-8 text and screenshots/images seamlessly. Images are transferred losslessly as PNG and written natively (`CF_DIB` + `PNG` on Windows; `NSPasteboardTypePNG` + `NSPasteboardTypeTIFF` on macOS) so they paste directly into Discord, Telegram, Slack, Notion, browsers, and editors.
- **Zero-History Privacy:** Nothing is ever uploaded to the cloud or logged. Clipboard contents are read *only* at the exact moment you press the pull shortcut.
- **Defense-in-Depth LAN Security:**
  - **Mutual TLS (mTLS):** Each machine generates a local P-256 certificate and verifies a 12-digit pairing code before trusting a peer.
  - **Secret PIN / Pairing Key:** Every `/clipboard` request requires `Authorization: Bearer <PIN>` (verified in constant time; mismatches return `401 Unauthorized`). A random 6-digit PIN is generated on first launch and can be customized in settings.
  - **AES-256-GCM Payload Encryption:** Clipboard JSON payloads are encrypted end-to-end with AES-256-GCM using a per-response random salt and HKDF-SHA256 key derivation from the shared PIN.
- **Lightweight Background Daemon:** Runs quietly in the Windows system tray or macOS menu bar (`LSUIElement`), with optional launch-at-login and confirmation sound.

---

## Installation

Download the latest prebuilt release from the [**Releases**](../../releases) page:

- **macOS:** Open `AirClip.dmg`, drag **AirClip.app** into **Applications**, and launch it.
- **Windows:** Run **`AirClip.exe`** (requires [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/), preinstalled on Windows 10/11).

### Quick Setup

1. Launch AirClip on both your Mac and Windows PC on the same local network (Wi-Fi or Ethernet).
2. Open **Devices** in both apps, select the other computer, verify the **12-digit pairing code** matches on both screens, and click confirm.
3. Make sure the **Secret PIN / Pairing Key** in the main settings window matches on both computers.
4. Copy any text or screenshot on one machine, focus a text/chat field on the other, and press **`Ctrl+Alt+V`** (Windows) or **`Cmd+Option+V`** (macOS).

---

## Building from Source

Requires **Python 3.11–3.14**.

### Windows (PowerShell)

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build.py
```

Output: `dist\AirClip.exe`

### macOS (Terminal)

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-build.txt
.venv/bin/python build.py
```

Output: `dist/AirClip.app`

### Running Tests

```bash
python -m unittest discover -s tests -v
```

---

## Troubleshooting

### macOS: Global shortcut or auto-paste does not work (Accessibility Permissions)

macOS blocks global hotkeys and synthetic `Cmd+V` keystrokes until **Accessibility** (and **Input Monitoring**, if prompted) permissions are granted:

1. Move `AirClip.app` to `/Applications` and launch it once.
2. Open **System Settings → Privacy & Security → Accessibility**.
3. Click **`+`**, select **`/Applications/AirClip.app`**, and enable the toggle.
4. If prompted, also allow **Local Network** access and **Input Monitoring** under **Privacy & Security**.
5. Quit AirClip completely from the menu bar icon and reopen it.

> **Note:** When updating or replacing an unsigned build of `AirClip.app`, macOS may invalidate the previous signature entry. Remove the old `AirClip` entry from **Accessibility** (`-`) and re-add the new bundle (`+`).

### Devices cannot discover each other

- Ensure both devices are on the same subnet and not isolated by **Guest Wi-Fi**, **AP Client Isolation**, or a strict **VPN**.
- AirClip uses mDNS (`_airclip._tcp.local.` over UDP port `5353`) and an ephemeral local HTTPS port. Allow AirClip through Windows Defender Firewall on **Private networks**.

### `401 Unauthorized` or decryption error

- Verify that the **Secret PIN / Pairing Key** in the Settings window is identical on both devices.

### Pasting into elevated windows on Windows

- Windows UIPI blocks `SendInput` from standard-privilege apps into Administrator windows (e.g., an elevated Terminal or Task Manager). AirClip still copies the payload to your clipboard so you can paste manually with `Ctrl+V`.

---

## License

Released under the [MIT License](LICENSE).
