# Tomate MTM-1106 Linux Driver

A user-space Linux driver and real-time pressure calibration GUI for the **Tomate MTM-1106** drawing tablet (also compatible with **VINSA 1060 Plus**, **10moons T501**, and other tablets using the **Gotop / SZ PENG YI `08f2:6811`** chipset).

This project is a fork of [feveal/Tablet-VINSA-1060-Plus-Linux-Driver](https://github.com/feveal/Tablet-VINSA-1060-Plus-Linux-Driver), enhanced with automatic USB reconnection, a smooth gamma-based pressure curve, floating-point coordinate smoothing, live configuration hot-reloading, and a native GTK3 calibration & drawing test GUI.

![Calibration and Pressure Test GUI](screenshots/calibration-gui.png)

---

## Features

### Driver (`v1060p` — Rust)
- **Automatic USB reconnection:** gracefully handles USB disconnects, cable glitches, or firmware resets without hanging or spinning at 100% CPU, while keeping the virtual `uinput` tablet alive and releasing any held inputs.
- **Smooth 8192-level pressure curve:** fixes the sudden pressure jump on light touches by subtracting the deadzone threshold before scaling and applying a configurable gamma curve (`0` to `8191`).
- **Floating-point coordinate smoothing:** eliminates integer-truncation stepping on slow movements and snaps immediately when lifting and placing the pen elsewhere.
- **Starts in Tablet mode by default:** full active drawing area and fine sensitivity out of the box (still toggleable to Mouse mode with the `B` button).
- **Live configuration hot-reload:** edits to `~/.config/tomate-tablet/config.conf` take effect immediately without recompiling or restarting the driver.
- **Real-time telemetry:** streams live raw/normalized pressure data over a local Unix datagram socket when the calibration GUI is open (zero overhead when closed).
- **No `sudo` required at runtime** (via `udev` rules).

### Calibration & Pressure Test GUI (`tablet_config_gui.py` — GTK3 + Cairo)
- **Interactive pressure curve graph** with a live moving indicator showing your exact pen input in real time.
- **Live raw & output pressure telemetry** (`Raw`, `Delta`, `Peak`, and `0–8191` output bar) with a one-click **Peak → Max** calibration button.
- **Real-time sliders & quick presets** for initial threshold, max pressure delta, gamma curve, cursor smoothing, and Mouse/Tablet mode switching.
- **Pressure-sensitive drawing test canvas** with adjustable brush size, optional pressure-color gradient (blue → green → red), and quick clear button (`Ctrl+L`, `Delete`, or `Backspace`).

---

## Button Mapping

![Tablet button layout](driver/launcher/help/v1060p.png)

| Tablet Button | Action |
| :--- | :--- |
| **`B`** | Toggle between **TABLET** (full area) and **MOUSE** mode |
| **`E`** | `Esc` |
| **`[`** / **`]`** | Decrease / Increase active area (in Mouse mode) |
| **`CTRL-`** / **`CTRL+`** | Zoom Out (`Ctrl + -`) / Zoom In (`Ctrl + +`) |
| **Mouse Up / Down** | `Page Up` / `Page Down` |
| **`TAB`**, **`SPACE`**, **`ALT`**, **`CTRL`** | Corresponding keyboard keys |
| **Pen Buttons** | `BTN_STYLUS` and `BTN_STYLUS2` |

*(The top multimedia strip is intentionally ignored to prevent accidental touches while drawing.)*

---

## Prerequisites

- **Rust & Cargo** (`rustc`, `cargo`) and `libusb` development headers (`libusb-1.0-0-dev` on Debian/Ubuntu/Pop!_OS)
- **Python 3** with **GTK 3** and **Cairo** bindings (for the calibration GUI)

On **Ubuntu / Pop!_OS / Debian**:
```bash
sudo apt update
sudo apt install cargo pkg-config libusb-1.0-0-dev python3-gi python3-gi-cairo gir1.2-gtk-3.0
```

---

## Installation

### 1. Clone and build the driver
```bash
git clone https://github.com/DePexe/Tomate-MTM-1106-linux-drive.git
cd Tomate-MTM-1106-linux-drive/driver
cargo build --release
```
The compiled binary will be at `driver/target/release/v1060p`.

### 2. Configure `udev` rules (no `sudo` needed to run the driver)
Create `/etc/udev/rules.d/99-vinsa-tablet.rules`:
```bash
sudo tee /etc/udev/rules.d/99-vinsa-tablet.rules >/dev/null <<'EOF'
SUBSYSTEM=="usb", ATTR{idVendor}=="08f2", ATTR{idProduct}=="6811", MODE="0666"
SUBSYSTEM=="input", GROUP="input", MODE="0666"
KERNEL=="uinput", GROUP="input", MODE="0666"
EOF

sudo udevadm control --reload-rules
sudo udevadm trigger
```
Make sure your user is in the `input` group (`sudo usermod -aG input "$USER"` and log out/in if needed), then unplug and replug the tablet.

### 3. Set up the `systemd` user service (auto-start on login)
Create `~/.config/systemd/user/tomate-tablet.service` (adjust the path if you cloned the repo elsewhere):
```ini
[Unit]
Description=Tomate MTM-1106 Linux Driver

[Service]
Type=simple
WorkingDirectory=%h/Tomate-MTM-1106-linux-drive/driver
ExecStart=%h/Tomate-MTM-1106-linux-drive/driver/target/release/v1060p
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
```

Enable and start the service:
```bash
systemctl --user daemon-reload
systemctl --user enable --now tomate-tablet.service
```

### 4. Run the Calibration & Pressure Test GUI
```bash
python3 tablet_config_gui.py
```

#### Optional: Add to your OS application menu
Create `~/.local/share/applications/tomate-tablet-config.desktop` (update `/path/to/repo` to your actual clone path):
```ini
[Desktop Entry]
Type=Application
Version=1.0
Name=Tomate MTM-1106 Linux Driver
GenericName=Drawing Tablet Calibration
Comment=Test and calibrate pen pressure and precision for the Tomate MTM-1106 tablet
Exec=/usr/bin/python3 /path/to/repo/tablet_config_gui.py
Icon=/path/to/repo/icon/iconlibretabletdrive.png
Terminal=false
Categories=Settings;HardwareSettings;
Keywords=tablet;drawing;tomate;vinsa;pressure;driver;mtm-1106;
StartupNotify=true
```
Then refresh the desktop database:
```bash
chmod +x ~/.local/share/applications/tomate-tablet-config.desktop
update-desktop-database ~/.local/share/applications/
```

---

## Configuration

The driver automatically creates and watches `~/.config/tomate-tablet/config.conf`:

```ini
mode=tablet
tablet_threshold=510
tablet_max_delta=2000
tablet_gamma=1.40
tablet_smoothing=0.70
mouse_threshold=800
mouse_max_delta=2000
mouse_gamma=1.00
mouse_smoothing=0.50
mouse_area_scale=0.30
```

- `tablet_threshold`: minimum raw delta (`2000 - raw_pressure`) required before a touch registers.
- `tablet_max_delta`: raw delta mapped to 100% (`8191`) output pressure. Lower this if you have to press too hard to reach full thickness.
- `tablet_gamma`: pressure curve exponent (`< 1.0` = softer/faster thick lines, `1.0` = linear, `> 1.0` = finer control on light strokes).
- `tablet_smoothing`: cursor EMA responsiveness (`1.0` = raw/no smoothing, lower = smoother).

---

## Credits & Acknowledgments

This project would not exist without the work of the following developers and open-source projects:

- **[feveal](https://github.com/feveal/Tablet-VINSA-1060-Plus-Linux-Driver)** (`feveal@hotmail.com`) — Author of the VINSA 1060 Plus Linux Driver (V2), which serves as the direct codebase for this fork (8192 pressure levels, button mapping, Mouse/Tablet mode switching, and multimedia area handling).
- **[marvinbelfort](https://github.com/marvinbelfort/mx002_linux_driver)** — Author of the original Rust `mx002_linux_driver` architecture and initial research that `feveal` adapted.
- **[DIGImend / 10moons-tools](https://github.com/DIGImend/10moons-tools)** — Reverse-engineering of the USB control report used to enable the tablet's full/expanded mode.
- **[alex-s-v / 10moons-driver](https://github.com/alex-s-v/10moons-driver)** — User-space driver approach using `libusb` and Linux `uinput`.
- **Open-source libraries used:** [`rusb`](https://crates.io/crates/rusb) (`libusb`), [`evdev`](https://crates.io/crates/evdev), [`signal-hook`](https://crates.io/crates/signal-hook), **GTK 3** (`PyGObject`), and **Cairo**.

---

## License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)** — see the [LICENSE](LICENSE) file for details.
