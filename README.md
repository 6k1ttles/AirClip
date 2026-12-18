<div align="center">

<img src="assets/icon.png" alt="AirClip Logo" width="96" height="96" />

# AirClip

**AirClip — Zero-cloud, instant Universal Clipboard between macOS and Windows.**  
*Hit a shortcut to pull and paste text or images directly into your focused field.*

<p>
  <a href="https://github.com/6k1ttles/AirClip/releases"><img src="https://img.shields.io/github/v/release/6k1ttles/AirClip?include_prereleases&style=for-the-badge&logo=github&color=397ef4" alt="GitHub Release" /></a>
  <a href="https://github.com/6k1ttles/AirClip/actions/workflows/release.yml"><img src="https://img.shields.io/github/actions/workflow/status/6k1ttles/AirClip/release.yml?style=for-the-badge&logo=githubactions&logoColor=white&label=Build" alt="Build Status" /></a>
  <img src="https://img.shields.io/badge/Platforms-macOS%20%7C%20Windows-555555?style=for-the-badge&logo=apple&logoColor=white" alt="Platforms: macOS & Windows" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2ea44f?style=for-the-badge" alt="License: MIT" /></a>
</p>

<p>
  <a href="#-why-airclip">Features</a> •
  <a href="#-comparison">Comparison</a> •
  <a href="#-how-it-works">Architecture</a> •
  <a href="#-installation">Download</a> •
  <a href="#-building-from-source">Build</a> •
  <a href="#-troubleshooting">Troubleshooting</a>
</p>

<br />

<img src="docs/settings.png" alt="AirClip Desktop Settings UI" width="380" />

</div>

---

## ✨ Why AirClip?

Most cross-platform sharing tools force you to switch windows, pick a target device, accept a transfer prompt, and then manually paste. **AirClip** flips the workflow: copy text or a screenshot on one computer, click inside Discord, Telegram, Notion, a terminal, or any input field on the other, and press **`Ctrl+Alt+V`** (Windows) or **`Cmd+Option+V`** (macOS). AirClip pulls the remote clipboard on demand and injects it straight into your active cursor.

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>⚡ On-Demand Pull & Auto-Paste</h3>
      No popup dialogs, no file-picker windows, and no background clipboard pollution. Press one global shortcut to fetch and paste immediately via native <code>SendInput</code> (Windows) or <code>CGEvent</code> (macOS).
    </td>
    <td width="50%" valign="top">
      <h3>🖼️ Native Text & Lossless Screenshots</h3>
      Transfers UTF-8 text and lossless PNG images seamlessly. Reads native <code>NSPasteboard</code> / Windows PNG directly with sequence caching and <code>zlib</code> payload compression for minimal paste latency.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🔒 Defense-in-Depth LAN Security</h3>
      Protected by <b>mTLS</b> (per-device P-256 certificates verified via a 12-digit code), <code>Authorization: Bearer &lt;PIN&gt;</code> verification (<code>401</code> on mismatch), and <b>AES-256-GCM</b> payload encryption via <b>HKDF-SHA256</b>.
    </td>
    <td width="50%" valign="top">
      <h3>📜 In-Memory Transfer Journal</h3>
      View recent incoming & outgoing transfers with image thumbnails and one-click re-copy inside the Settings window. Stored strictly in RAM — cleared on exit or with one click.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <h3>🚀 Automatic Update Notifications</h3>
      Checks GitHub Releases for newer versions and surfaces a native notification plus an in-app <b>Update</b> button to download and install the latest build.
    </td>
    <td width="50%" valign="top">
      <h3>🪶 Zero-Cloud & Minimal Footprint</h3>
      100% local LAN over mDNS (<code>_airclip._tcp.local.</code>). No accounts, no cloud servers, and zero clipboard history stored on disk. Runs quietly in the Windows tray or macOS menu bar.
    </td>
  </tr>
</table>

---

## 📊 Comparison

| Capability | **AirClip** | LocalSend | KDE Connect | Apple Universal Clipboard |
| :--- | :---: | :---: | :---: | :---: |
| **On-demand pull (zero windows to open)** | ✅ | ❌ *(manual send/accept UI)* | ⚠️ *(auto-sync / menu)* | ⚠️ *(background sync)* |
| **Direct paste into focused field** | ✅ *(`SendInput` / `CGEvent`)* | ❌ | ❌ | ❌ *(manual `Cmd+V`)* |
| **Text + Native Images** | ✅ *(UTF-8 + PNG / `CF_DIB` / `NSPasteboard`)* | ✅ | ⚠️ *(images inconsistent)* | ✅ |
| **macOS ↔ Windows** | ✅ | ✅ | ⚠️ *(unofficial / heavy)* | ❌ *(Apple ecosystem only)* |
| **Zero-cloud & Local LAN only** | ✅ | ✅ | ✅ | ❌ *(iCloud + Bluetooth + Handoff)* |
| **Auth & Encryption** | ✅ *(mTLS + Bearer PIN + AES-256-GCM)* | TLS | TLS | Apple ID |

---

## 🧭 How It Works

### Data & Keystroke Flow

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

### Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    participant S as Sender (macOS / Windows)
    participant N as LAN (mDNS + mTLS)
    participant R as Receiver (Windows / macOS)

    S-->>N: Advertise _airclip._tcp.local.
    R-->>N: Discover & verify 12-digit peer code
    Note over R: User presses Ctrl+Alt+V / Cmd+Option+V
    R->>S: GET /clipboard (mTLS + Authorization: Bearer <PIN>)
    alt Invalid or missing PIN
        S-->>R: 401 Unauthorized
    else Valid mTLS + PIN
        S->>S: Read Image (PIL ImageGrab) or Text (pyperclip)
        S->>S: Encrypt JSON with AES-256-GCM (HKDF-SHA256)
        S-->>R: 200 OK (Encrypted binary envelope)
        R->>R: Decrypt & write native clipboard (CF_DIB/PNG or NSPasteboard)
        R->>R: Inject Ctrl+V / Cmd+V into focused field
    end
```

<details>
<summary><b>🔐 Cryptographic & Protocol Details</b></summary>

1. **Identity & Mutual TLS (`identity.py`):** Each installation generates an ECDSA `SECP256R1` self-signed certificate on first launch. Pairing requires mutual verification of a deterministic 12-digit SHA-256 pairing code. Every HTTP request re-verifies the peer's TLS client certificate.
2. **Bearer PIN Gate (`config.py`, `network.py`):** On first run, a random 6-digit PIN is generated via `secrets.randbelow` (customizable from 4 to 64 chars in Settings). Every `GET /clipboard` request must present `Authorization: Bearer <PIN>`, checked in constant time via `hmac.compare_digest`.
3. **AES-256-GCM Payload Encryption (`crypto.py`):** Clipboard JSON payloads (`{"type": "text" | "image" | "empty", "data": "..."}`) are encrypted with a fresh 16-byte random salt, 12-byte random nonce, `HKDF-SHA256` key derivation from the shared PIN, and `AESGCM` authenticated encryption.

</details>

---

## 📦 Installation

Download the latest binaries built automatically via GitHub Actions from [**Releases**](https://github.com/6k1ttles/AirClip/releases):

| Platform | Package | Requirements |
| :--- | :--- | :--- |
| **macOS** | `AirClip.dmg` | macOS 12+ · Grant Accessibility & Local Network permissions |
| **Windows** | `AirClip.exe` | Windows 10/11 · [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) *(preinstalled on most systems)* |

### Package Managers

<details>
<summary><b>macOS — Homebrew Cask</b></summary>

```bash
brew tap 6k1ttles/airclip https://github.com/6k1ttles/AirClip.git
brew install --cask 6k1ttles/airclip/airclip
```

Manifest: [`Casks/airclip.rb`](Casks/airclip.rb)

</details>

<details>
<summary><b>Windows — Winget Manifest</b></summary>

Ready-to-validate manifests are located in [`packaging/winget/`](packaging/winget/), and each GitHub Release attaches an updated `6k1ttles.AirClip.installer.yaml` with the verified SHA-256 checksum (`checksums.txt`).

```powershell
# Install locally from the release manifest folder (with winget local manifest enabled)
winget install --manifest packaging\winget
```

</details>

### Quick Start

1. **Launch** AirClip on both your Mac and Windows PC on the same local network (Wi-Fi or Ethernet).
2. **Grant Accessibility on macOS:** If prompted in the Settings window, click **Open Settings** directly inside AirClip and flip the **Accessibility** toggle on.
3. **Pair devices & match your PIN:** Open **Devices** on both computers and select each other.
   - **12-digit pairing code:** Verify the 12 digits match on both screens (proves mTLS identity).
   - **Secret PIN (6 digits by default):** Shown right in the pairing card. Each device starts with its own random PIN — type the **same PIN** on both computers (e.g., copy the PIN from your first PC into the second) before clicking **Confirm** (`Коды совпадают`).
4. **Paste anywhere:** Copy any text or screenshot on one device, focus an input field on the other, and hit **`Ctrl+Alt+V`** (Windows) or **`Cmd+Option+V`** (macOS).

> [!TIP]
> Why are there two codes? The **12-digit code** pairs the two machines once via TLS certificates. The **Secret PIN** acts as your shared clipboard access key (`Authorization: Bearer <PIN>` + AES-256-GCM key derivation) so even on untrusted/shared Wi-Fi networks only someone with the matching PIN can pull your clipboard. You can change the PIN anytime without re-pairing.

> [!TIP]
> You can disable **Auto-paste** in Settings if you prefer AirClip to only update your local clipboard without simulating `Ctrl+V` / `Cmd+V`.

---

## 🛠️ Building from Source

Requires **Python 3.11–3.14**.

<details>
<summary><b>Windows (PowerShell)</b></summary>

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build.py
```

The standalone executable is output to `dist\AirClip.exe`.

</details>

<details>
<summary><b>macOS (Terminal)</b></summary>

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-build.txt
.venv/bin/python build.py
```

The app bundle is output to `dist/AirClip.app`.

</details>

<details>
<summary><b>Running Unit Tests</b></summary>

```bash
python -m unittest discover -s tests -v
```

To also run the opt-in loopback mDNS integration test:

```bash
AIRCLIP_TEST_MDNS=1 python -m unittest discover -s tests -v
```

</details>

---

## 🩺 Troubleshooting

### macOS: Shortcut or auto-paste does not work (Accessibility Permissions)

> [!IMPORTANT]
> macOS blocks global hotkey interception and synthetic `Cmd+V` keystrokes until **Accessibility** permission is granted to `AirClip.app`.

1. Move `AirClip.app` to **`/Applications`** and open it once.
2. Click **"Reset & Open" (`Сбросить и открыть`)** in the AirClip warning banner — it runs `tccutil reset Accessibility local.airclip.desktop` to clear any stale unsigned entry and triggers the single native macOS prompt so the new `AirClip.app` is added automatically. (You can also click **"Open manually"** to jump straight to **System Settings → Privacy & Security → Accessibility**.)
3. Flip the toggle next to **AirClip** to enable it.
4. If prompted, also allow **Local Network** and **Input Monitoring** under **Privacy & Security**.
5. AirClip detects the granted permission automatically on window return or after a successful paste; restart it only if the shortcut does not activate immediately.

> [!NOTE]
> When replacing an unsigned build of `AirClip.app`, macOS may invalidate the previous TCC entry. Remove the old `AirClip` item (`-`) in **Accessibility** and re-add the new bundle (`+`).

### Devices do not appear in Nearby list

- Confirm both computers are on the same subnet and not isolated by **Guest Wi-Fi**, **AP Client Isolation**, or a strict **VPN**.
- AirClip uses mDNS (`_airclip._tcp.local.` over UDP `5353`) and a random local HTTPS port. Allow AirClip through **Windows Defender Firewall** on Private networks.

### `401 Unauthorized` or decryption error

- Make sure the **Secret PIN / Pairing Key** in Settings is identical on both machines.

### Pasting into elevated windows on Windows

> [!WARNING]
> Windows UIPI prevents standard-privilege apps from injecting `SendInput` keystrokes into Administrator windows (such as an elevated Terminal or Task Manager). AirClip still copies the text or image into your clipboard so you can paste manually with `Ctrl+V`.

---

## 📄 License

Distributed under the [MIT License](LICENSE).
