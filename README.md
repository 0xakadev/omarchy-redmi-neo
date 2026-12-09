# REDMI Headphones Neo — Omarchy Shell Plugin

[![Release](https://img.shields.io/github/v/release/0xakadev/omarchy-redmi-neo?style=flat-square&color=d8a657&labelColor=161819)](https://github.com/0xakadev/omarchy-redmi-neo/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-7daea3?style=flat-square&labelColor=161819)](LICENSE)
[![Device](https://img.shields.io/badge/Device-M2546E1%20%7C%202717%3A50F0-a9b665?style=flat-square&labelColor=161819)](#supported-hardware-features)
[![Languages](https://img.shields.io/badge/i18n-EN%20%C2%B7%20AR%20(RTL)-d3869b?style=flat-square&labelColor=161819)](#architecture--security)

A native [Omarchy](https://omarchy.org) bar widget, control panel, background daemon (`redmid`), and CLI (`redmictl`) built specifically for **REDMI Headphones Neo** (`miwear.headphone.o70cg` / `M2546E1`, `VID 0x2717`, `PID 0x50F0`).

---

## Previews

<table>
  <tr>
    <th align="center">Bluetooth RCSP Live Mode</th>
    <th align="center">USB-C Wired Cable Mode</th>
  </tr>
  <tr>
    <td align="center" valign="top">
      <img src="preview.png" alt="REDMI Headphones Neo — Bluetooth RCSP Live Mode" width="353" />
    </td>
    <td align="center" valign="top">
      <img src="preview-usb.png" alt="REDMI Headphones Neo — USB-C Wired Cable Mode" width="353" />
    </td>
  </tr>
  <tr>
    <td align="center"><sub>Real-time ANC, EQ, battery, codec, and device toggles over SAFER+ authenticated RFCOMM</sub></td>
    <td align="center"><sub>Instant USB-C detection, PipeWire output switching, PCM telemetry, volume slider, and charging state</sub></td>
  </tr>
</table>

---

## Installation & Updating

Install and enable the plugin directly with the Omarchy CLI:

```bash
omarchy plugin add https://github.com/0xakadev/omarchy-redmi-neo.git --enable
```

To update an existing installation:

```bash
omarchy plugin update 0xakadev.redmi-neo
```

> **Note:** `redmid` automatically detects updated plugin files on disk and restarts cleanly on the next IPC request.

---

## Supported Hardware Features

### Bluetooth RCSP Control
- **Active Noise Cancellation (ANC)**:
  - Modes: `Off`, `ANC`, `Transparency`
  - **3 ANC Strength Levels**: `Light`, `Balanced`, `Deep`
  - **Adaptive ANC**: Real-time toggle and live strength sync (`0x25` & `0x0B`)
  - **3 Transparency Sub-Modes**: `Regular`, `Enhance Voice`, `Ambient`
- **Equalizer**:
  - **5 Hardware Presets**: `Balanced`, `Bass`, `Treble`, `Voice`, `Custom`
  - **10-Band Custom EQ**: `62 Hz` – `16 kHz`, `-6 dB` to `+6 dB` per band with NVRAM persistence and instant `0 dB` reset
- **Device Features & MFB Controls**:
  - **Dual-Device Connection** (Multipoint), **Low-Latency Game Mode**, **Auto-Answer Calls**, and **In-Ear Detection**
  - **Find My Headphones** audio alert (`Ring Headphones` / `Stop Ringing`)
  - **MFB Button Mapping**: Customize `Single press`, `Double press`, `Triple press`, `Long press`, and the `Long-press ANC cycle` mask (`ANC / Trans / Off`, `ANC / Transparency`, `ANC / Off`, `Transparency / Off`)
  - One-click **Connect / Disconnect** via BlueZ D-Bus
- **Battery & Telemetry**:
  - Live headset battery percentage and charging state via Xiaomi RCSP (`0x02` / `0x0E`)
  - BlueZ `org.bluez.Battery1` and `0xFFFF` BLE advertisement beacon fallback (shows last-seen battery even while disconnected)
  - Active Bluetooth codec (`AAC`, `SBC`, `SBC-XQ`), profile (`A2DP` / `HFP`), and firmware version

### USB-C Wired Cable Mode
- **Zero-Delay Hotplug Detection**: Kernel `NETLINK_KOBJECT_UEVENT` monitoring detects `2717:50F0` plug/unplug events immediately
- **Audio Stream Telemetry**: Reads active ALSA `/proc/asound` and PipeWire (`pactl`) format, profile (`USB-C Duplex` / `USB-C Audio`), and USB `bMaxPower`
- **Integrated Output Controls**: Switch the default PipeWire sink (`Set Output` / `Active Output`), drag the USB-C volume slider (`0–100%`), or toggle mute directly in the panel
- **Clean State Preservation**: Displays charging status over USB-C and preserves your Bluetooth ANC, EQ, and last-known battery settings across wired sessions (with seamless `USB-C + Bluetooth` hybrid support)
- **4-Tier USB-C Battery Detection**: The headset powers down its Bluetooth radio on a data cable and exposes no battery over USB, so the daemon resolves the level in priority order: (1) live RCSP over Bluetooth, (2) a kernel `power_supply` / UPower peripheral battery matched strictly to `2717:50F0` / serial / MAC (never the laptop battery), (3) BlueZ `Battery1` or the companion BLE advertisement beacon (matched by the MAC tail in the `0x1727` data), and (4) a 600 mAh / 300 mA CC/CV charge estimator driven by the kernel's `power/connected_duration` and anchored to the last live reading. Estimated values are shown with a `~` prefix plus an ETA to full, and sessions persist across daemon restarts without double counting.
- **Manual calibration**: `redmictl usb-battery <0..100>` re-anchors the estimator at the current moment.

---

## Architecture & Security

- **Zero-Polling Persistent IPC**: `Panel.qml` subscribes to `redmid` over a persistent NDJSON Unix domain socket (`$XDG_RUNTIME_DIR/redmi-neo.sock`, `0600` permissions, `SO_PEERCRED` same-UID verification) and registers `0xakadev.redmi-neo.anc` on `ShellIpc` for fast keybinding dispatch.
- **SAFER+ Mutual Authentication & Device Binding**: Every RCSP RFCOMM session completes 128-bit 8-round SAFER+ mutual challenge/confirm (`0x50` / `0x51`) with constant-time digest verification before accepting state packets or sending hardware controls. Sessions are strictly bound to the selected supported REDMI Headphones Neo headset and session epoch.
- **Locale-Safe & Localized UI**: Subprocess `pactl` and `bluetoothctl` calls run under `LC_ALL=C`, untrusted device strings are sanitized before QML rendering, and full UI translations ship in **English** (`en`) and **Arabic** (`ar`, with RTL layout mirroring).

---

## CLI (`redmictl`) & Hyprland Keybindings

Control the headset from scripts, terminals, or `~/.config/hypr/bindings.lua`:

```bash
# Toggle / cycle ANC modes via Omarchy Shell IPC (~5ms) or redmictl
omarchy-shell 0xakadev.redmi-neo.anc set cycle
~/.config/omarchy/plugins/0xakadev.redmi-neo/bin/redmictl anc cycle

# Stream live NDJSON state updates
~/.config/omarchy/plugins/0xakadev.redmi-neo/bin/redmictl watch

# Query current state JSON
~/.config/omarchy/plugins/0xakadev.redmi-neo/bin/redmictl state
```

<details>
<summary><strong>Full <code>redmictl</code> Command Reference</strong></summary>

| Category | Command | Description |
| --- | --- | --- |
| **State & Discovery** | `state` / `poll` / `watch` | Read cached state, force hardware poll, or stream live NDJSON updates |
| | `scan` / `use <MAC>` | List known Bluetooth devices or bind to a supported headset MAC |
| **Connection** | `connect [MAC]` / `disconnect [MAC]` | Connect or disconnect the headset via BlueZ D-Bus |
| **Noise Control** | `anc <off\|anc\|transparency\|cycle>` | Set or cycle active noise control mode |
| | `anc-level <light\|balanced\|deep>` | Set manual ANC strength level |
| | `trans-level <regular\|voice\|ambient>` | Set Transparency sub-mode |
| | `adaptive-anc <on\|off>` | Toggle Adaptive ANC |
| **Equalizer** | `eq <balanced\|bass\|treble\|voice\|custom>` | Switch hardware EQ preset |
| | `eq-bands <b0,...,b9>` / `eq-reset` | Set 10-band custom EQ gains (`-6..6` dB) or reset to `0 dB` |
| **USB-C Audio** | `usb-volume <0..100>` / `usb-mute [on\|off]` | Control wired USB-C PipeWire sink volume and mute state |
| | `usb-set-default` | Set the wired USB-C headset as the default PipeWire output sink |
| | `usb-battery <0..100>` | Calibrate the USB-C charge estimator to a known battery percentage |
| **Features & MFB** | `multipoint <on\|off>` / `game-mode <on\|off>` | Toggle dual-device connection or low-latency game mode |
| | `auto-answer <on\|off>` / `ear-detection <on\|off>` | Toggle auto-answer calls or in-ear detection |
| | `find <on\|off>` | Ring or stop ringing the headphones |
| | `gesture <single\|double\|triple\|long> <action>` | Remap MFB button actions |
| | `anc-cycle <all\|anc_trans\|anc_off\|trans_off>` | Configure which modes the long-press ANC cycle toggles through |

</details>

---

## Development & Testing

Run the unit and regression test suite from the repository root:

```bash
python3 -m unittest discover -s tests -v
```
