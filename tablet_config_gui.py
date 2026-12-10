#!/usr/bin/env python3
"""
Tomate MTM-1106 / VINSA 1060 Plus — Pressure Calibration & Test GUI (GTK3 + Cairo)
Integrates directly with the v1060p driver via ~/.config/tomate-tablet/config.conf
and real-time telemetry over a local Unix Datagram socket.
"""

import math
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk


def get_config_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "tomate-tablet" / "config.conf"
    return Path.home() / ".config" / "tomate-tablet" / "config.conf"


def get_socket_path() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        return Path(runtime) / "tomate-tablet-ui.sock"
    return Path("/tmp/tomate-tablet-ui.sock")


DEFAULT_CONFIG = {
    "mode": "tablet",
    "tablet_threshold": 510,
    "tablet_max_delta": 2000,
    "tablet_gamma": 1.40,
    "tablet_smoothing": 0.70,
    "mouse_threshold": 800,
    "mouse_max_delta": 2000,
    "mouse_gamma": 1.00,
    "mouse_smoothing": 0.50,
    "mouse_area_scale": 0.30,
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    path = get_config_path()
    if not path.exists():
        return cfg
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k, v = k.strip(), v.strip()
            if k == "mode":
                cfg[k] = "mouse" if v.lower() == "mouse" else "tablet"
            elif k in ("tablet_threshold", "tablet_max_delta", "mouse_threshold", "mouse_max_delta"):
                cfg[k] = int(float(v))
            elif k in ("tablet_gamma", "tablet_smoothing", "mouse_gamma", "mouse_smoothing", "mouse_area_scale"):
                cfg[k] = float(v)
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> None:
    path = get_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = (
        f"mode={cfg['mode']}\n"
        f"tablet_threshold={int(cfg['tablet_threshold'])}\n"
        f"tablet_max_delta={int(cfg['tablet_max_delta'])}\n"
        f"tablet_gamma={cfg['tablet_gamma']:.2f}\n"
        f"tablet_smoothing={cfg['tablet_smoothing']:.2f}\n"
        f"mouse_threshold={int(cfg['mouse_threshold'])}\n"
        f"mouse_max_delta={int(cfg['mouse_max_delta'])}\n"
        f"mouse_gamma={cfg['mouse_gamma']:.2f}\n"
        f"mouse_smoothing={cfg['mouse_smoothing']:.2f}\n"
        f"mouse_area_scale={cfg['mouse_area_scale']:.2f}\n"
    )
    tmp = path.with_suffix(".conf.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def compute_curve_output(delta: float, threshold: float, max_delta: float, gamma: float) -> float:
    if delta <= threshold:
        return 0.0
    rng = max(1.0, max_delta - threshold)
    norm = max(0.0, min(1.0, (delta - threshold) / rng))
    return norm ** gamma


def pressure_to_rgb(p: float):
    """Visual pressure gradient: blue (light) -> green (medium) -> orange/red (heavy)."""
    p = max(0.0, min(1.0, p))
    if p < 0.33:
        t = p / 0.33
        return (0.12, 0.45 + 0.35 * t, 0.92 - 0.15 * t)
    elif p < 0.66:
        t = (p - 0.33) / 0.33
        return (0.12 + 0.78 * t, 0.80 - 0.10 * t, 0.77 - 0.67 * t)
    else:
        t = (p - 0.66) / 0.34
        return (0.90 + 0.05 * t, 0.70 - 0.55 * t, 0.10)


class PressureCurveWidget(Gtk.DrawingArea):
    def __init__(self):
        super().__init__()
        self.set_size_request(320, 200)
        self.threshold = 510
        self.max_delta = 2000
        self.gamma = 1.40
        self.live_delta = 0
        self.live_norm = 0.0
        self.live_active = False
        self.connect("draw", self.on_draw)

    def update_params(self, threshold: int, max_delta: int, gamma: float):
        self.threshold = threshold
        self.max_delta = max_delta
        self.gamma = gamma
        self.queue_draw()

    def update_live(self, delta: int, normalized_pressure: int, active: bool):
        self.live_delta = delta
        self.live_norm = max(0.0, min(1.0, normalized_pressure / 8191.0))
        self.live_active = active
        self.queue_draw()

    def on_draw(self, _widget, cr: cairo.Context):
        alloc = self.get_allocation()
        w, h = alloc.width, alloc.height
        pad_l, pad_r, pad_t, pad_b = 42, 16, 14, 28
        gw = max(10, w - pad_l - pad_r)
        gh = max(10, h - pad_t - pad_b)

        # Dark background
        cr.set_source_rgb(0.11, 0.12, 0.14)
        cr.rectangle(0, 0, w, h)
        cr.fill()

        # Plot area
        cr.set_source_rgb(0.15, 0.16, 0.19)
        cr.rectangle(pad_l, pad_t, gw, gh)
        cr.fill()

        # Deadzone (threshold)
        max_x = 2048.0
        thr_x = pad_l + (min(self.threshold, max_x) / max_x) * gw
        cr.set_source_rgba(0.85, 0.28, 0.28, 0.14)
        cr.rectangle(pad_l, pad_t, max(0, thr_x - pad_l), gh)
        cr.fill()

        # Saturation zone (above max_delta)
        sat_x = pad_l + (min(self.max_delta, max_x) / max_x) * gw
        if sat_x < pad_l + gw:
            cr.set_source_rgba(0.25, 0.78, 0.45, 0.10)
            cr.rectangle(sat_x, pad_t, (pad_l + gw) - sat_x, gh)
            cr.fill()

        # Grid
        cr.set_line_width(1.0)
        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        cr.set_font_size(10)
        for i in range(5):
            frac = i / 4.0
            y = pad_t + gh * (1.0 - frac)
            cr.set_source_rgba(1, 1, 1, 0.08)
            cr.move_to(pad_l, y)
            cr.line_to(pad_l + gw, y)
            cr.stroke()

            cr.set_source_rgba(0.75, 0.78, 0.82, 0.85)
            label = f"{int(frac * 100)}%"
            cr.move_to(6, y + 3)
            cr.show_text(label)

        for val in (0, 500, 1000, 1500, 2000):
            x = pad_l + (val / max_x) * gw
            cr.set_source_rgba(1, 1, 1, 0.08)
            cr.move_to(x, pad_t)
            cr.line_to(x, pad_t + gh)
            cr.stroke()

            cr.set_source_rgba(0.75, 0.78, 0.82, 0.85)
            cr.move_to(x - 10, pad_t + gh + 16)
            cr.show_text(str(val))

        # Dashed threshold and max_delta markers
        cr.set_dash([4.0, 4.0])
        cr.set_line_width(1.2)
        cr.set_source_rgba(0.95, 0.42, 0.42, 0.75)
        cr.move_to(thr_x, pad_t)
        cr.line_to(thr_x, pad_t + gh)
        cr.stroke()

        cr.set_source_rgba(0.35, 0.88, 0.55, 0.75)
        cr.move_to(sat_x, pad_t)
        cr.line_to(sat_x, pad_t + gh)
        cr.stroke()
        cr.set_dash([])

        # Linear reference guide
        cr.set_source_rgba(1, 1, 1, 0.16)
        cr.set_line_width(1.0)
        cr.move_to(thr_x, pad_t + gh)
        cr.line_to(sat_x, pad_t)
        cr.stroke()

        # Active pressure curve
        cr.set_source_rgb(0.24, 0.74, 0.98)
        cr.set_line_width(2.5)
        steps = 160
        for i in range(steps + 1):
            delta = (i / steps) * max_x
            out = compute_curve_output(delta, self.threshold, self.max_delta, self.gamma)
            px = pad_l + (delta / max_x) * gw
            py = pad_t + gh * (1.0 - out)
            if i == 0:
                cr.move_to(px, py)
            else:
                cr.line_to(px, py)
        cr.stroke()

        # Live pen indicator
        if self.live_active:
            clamped_delta = max(0.0, min(max_x, float(self.live_delta)))
            lx = pad_l + (clamped_delta / max_x) * gw
            ly = pad_t + gh * (1.0 - self.live_norm)

            cr.set_source_rgba(1.0, 0.82, 0.25, 0.35)
            cr.set_line_width(1.0)
            cr.move_to(lx, pad_t)
            cr.line_to(lx, pad_t + gh)
            cr.move_to(pad_l, ly)
            cr.line_to(pad_l + gw, ly)
            cr.stroke()

            cr.set_source_rgb(1.0, 0.82, 0.25)
            cr.arc(lx, ly, 5.5, 0, 2 * math.pi)
            cr.fill()
            cr.set_source_rgb(0.1, 0.1, 0.1)
            cr.set_line_width(1.5)
            cr.arc(lx, ly, 5.5, 0, 2 * math.pi)
            cr.stroke()

        # Border
        cr.set_source_rgba(1, 1, 1, 0.18)
        cr.set_line_width(1.0)
        cr.rectangle(pad_l, pad_t, gw, gh)
        cr.stroke()


class DrawTestCanvas(Gtk.DrawingArea):
    def __init__(self, get_driver_pressure_cb):
        super().__init__()
        self.get_driver_pressure = get_driver_pressure_cb
        self.set_size_request(360, 300)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.PROXIMITY_IN_MASK
            | Gdk.EventMask.PROXIMITY_OUT_MASK
        )

        self.surface = None
        self.drawing = False
        self.last_pos = None
        self.last_pressure = 0.0
        self.max_brush_size = 18.0
        self.pressure_color_mode = True
        self.last_gdk_pressure = None
        self.last_used_pressure = 0.0

        self.connect("configure-event", self.on_configure)
        self.connect("draw", self.on_draw)
        self.connect("button-press-event", self.on_button_press)
        self.connect("button-release-event", self.on_button_release)
        self.connect("motion-notify-event", self.on_motion)

    def _ensure_surface(self, w: int, h: int):
        w = max(1, w)
        h = max(1, h)
        if self.surface is None:
            self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            self._fill_background()
            return
        if self.surface.get_width() != w or self.surface.get_height() != h:
            old = self.surface
            self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
            self._fill_background()
            cr = cairo.Context(self.surface)
            cr.set_source_surface(old, 0, 0)
            cr.paint()

    def _fill_background(self):
        if self.surface is None:
            return
        cr = cairo.Context(self.surface)
        cr.set_source_rgb(0.97, 0.97, 0.98)
        cr.paint()

        # Subtle guide grid
        w, h = self.surface.get_width(), self.surface.get_height()
        cr.set_source_rgba(0.0, 0.0, 0.0, 0.045)
        cr.set_line_width(1.0)
        step = 32
        for x in range(step, w, step):
            cr.move_to(x, 0)
            cr.line_to(x, h)
        for y in range(step, h, step):
            cr.move_to(0, y)
            cr.line_to(w, y)
        cr.stroke()

    def clear(self):
        self._fill_background()
        self.queue_draw()

    def on_configure(self, _widget, event):
        self._ensure_surface(event.width, event.height)
        return True

    def _extract_pressure(self, event) -> float:
        gdk_p = event.get_axis(Gdk.AxisUse.PRESSURE)
        driver_p, driver_recent = self.get_driver_pressure()
        if gdk_p is not None:
            self.last_gdk_pressure = float(gdk_p)
            p = float(gdk_p)
            if driver_recent and p <= 0.001 and driver_p > 0.001:
                p = driver_p
        else:
            self.last_gdk_pressure = None
            p = driver_p if driver_recent else 0.5
        self.last_used_pressure = max(0.0, min(1.0, p))
        return self.last_used_pressure

    def on_button_press(self, _widget, event):
        if event.button != 1:
            return False
        self.drawing = True
        p = self._extract_pressure(event)
        self.last_pos = (event.x, event.y)
        self.last_pressure = p
        self._draw_dot(event.x, event.y, p)
        self.queue_draw()
        return True

    def on_button_release(self, _widget, event):
        if event.button != 1:
            return False
        self.drawing = False
        self.last_pos = None
        self.queue_draw()
        return True

    def on_motion(self, _widget, event):
        if not self.drawing or self.surface is None:
            return False
        p = self._extract_pressure(event)
        if self.last_pos is not None:
            self._draw_segment(self.last_pos[0], self.last_pos[1], event.x, event.y, self.last_pressure, p)
        self.last_pos = (event.x, event.y)
        self.last_pressure = p
        self.queue_draw()
        return True

    def _draw_dot(self, x: float, y: float, p: float):
        if self.surface is None:
            return
        cr = cairo.Context(self.surface)
        radius = max(0.6, (p * self.max_brush_size) / 2.0)
        if self.pressure_color_mode:
            r, g, b = pressure_to_rgb(p)
            cr.set_source_rgba(r, g, b, 0.35 + 0.65 * p)
        else:
            cr.set_source_rgba(0.08, 0.09, 0.11, 0.25 + 0.75 * p)
        cr.arc(x, y, radius, 0, 2 * math.pi)
        cr.fill()

    def _draw_segment(self, x0: float, y0: float, x1: float, y1: float, p0: float, p1: float):
        if self.surface is None:
            return
        dist = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, int(dist / 2.0))
        cr = cairo.Context(self.surface)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        for i in range(steps):
            t0 = i / steps
            t1 = (i + 1) / steps
            sx0 = x0 + (x1 - x0) * t0
            sy0 = y0 + (y1 - y0) * t0
            sx1 = x0 + (x1 - x0) * t1
            sy1 = y0 + (y1 - y0) * t1
            pm = p0 + (p1 - p0) * ((t0 + t1) * 0.5)
            width = max(0.8, pm * self.max_brush_size)
            if self.pressure_color_mode:
                r, g, b = pressure_to_rgb(pm)
                cr.set_source_rgba(r, g, b, 0.35 + 0.65 * pm)
            else:
                cr.set_source_rgba(0.08, 0.09, 0.11, 0.25 + 0.75 * pm)
            cr.set_line_width(width)
            cr.move_to(sx0, sy0)
            cr.line_to(sx1, sy1)
            cr.stroke()

    def on_draw(self, _widget, cr: cairo.Context):
        alloc = self.get_allocation()
        self._ensure_surface(alloc.width, alloc.height)
        cr.set_source_surface(self.surface, 0, 0)
        cr.paint()

        # Status overlay badge in the top-left corner of the canvas
        driver_p, driver_recent = self.get_driver_pressure()
        gdk_str = f"{int(round(self.last_gdk_pressure * 100))}%" if self.last_gdk_pressure is not None else "--"
        drv_str = f"{int(round(driver_p * 100))}%" if driver_recent else "--"
        text = f"Test Canvas  |  App Pressure (GDK): {gdk_str}  •  Driver: {drv_str}"

        cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        cr.set_font_size(11)
        ext = cr.text_extents(text)
        bx, by = 10, 10
        bw, bh = ext.width + 18, 24
        cr.set_source_rgba(0.11, 0.12, 0.14, 0.80)
        cr.rectangle(bx, by, bw, bh)
        cr.fill()
        cr.set_source_rgb(0.95, 0.96, 0.98)
        cr.move_to(bx + 9, by + 16)
        cr.show_text(text)

        # Canvas border
        cr.set_source_rgba(0, 0, 0, 0.25)
        cr.set_line_width(1.0)
        cr.rectangle(0.5, 0.5, alloc.width - 1, alloc.height - 1)
        cr.stroke()


class TabletConfigApp(Gtk.Window):
    def __init__(self):
        super().__init__(title="Tomate MTM-1106 Linux Driver")
        self.set_default_size(960, 600)
        self.set_border_width(0)

        repo_dir = Path(__file__).resolve().parent
        for icon_path in (
            repo_dir / "icon" / "iconlibretabletdrive.png",
            repo_dir / "driver" / "launcher" / "vinsa1060.png",
        ):
            if icon_path.exists():
                try:
                    self.set_icon_from_file(str(icon_path))
                    break
                except Exception:
                    pass

        self.cfg = load_config()
        self._suppress_save = False
        self._save_timer_id = None

        # Live telemetry from the driver
        self.live_raw = 2000
        self.live_delta = 0
        self.live_norm = 0
        self.live_touching = False
        self.live_mode = self.cfg["mode"]
        self.live_last_ts = 0.0
        self.peak_delta = 0

        self.sock = None
        self.sock_path = get_socket_path()
        self._setup_telemetry_socket()

        self._build_ui()
        self._sync_ui_from_config()
        self._refresh_driver_status()

        GLib.timeout_add(150, self._on_ui_tick)
        GLib.timeout_add(3000, self._refresh_driver_status)
        self.connect("destroy", self.on_destroy)

    def _setup_telemetry_socket(self):
        try:
            if self.sock_path.exists():
                self.sock_path.unlink()
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            self.sock.bind(str(self.sock_path))
            self.sock.setblocking(False)
            GLib.io_add_watch(self.sock.fileno(), GLib.IO_IN, self._on_telemetry_readable)
        except Exception as exc:
            print(f"Warning: live telemetry unavailable: {exc}", file=sys.stderr)
            self.sock = None

    def _on_telemetry_readable(self, _fd, _condition):
        if self.sock is None:
            return False
        last_line = None
        while True:
            try:
                data = self.sock.recv(256)
                if not data:
                    break
                last_line = data.decode("utf-8", errors="ignore").strip()
            except BlockingIOError:
                break
            except Exception:
                break

        if last_line:
            parts = last_line.split()
            if len(parts) >= 7:
                try:
                    self.live_raw = int(parts[0])
                    self.live_delta = int(parts[1])
                    self.live_norm = int(parts[2])
                    self.live_touching = parts[5] == "1"
                    self.live_mode = parts[6]
                    self.live_last_ts = time.monotonic()
                    if self.live_delta > self.peak_delta:
                        self.peak_delta = self.live_delta
                except ValueError:
                    pass
        return True

    def get_driver_pressure(self):
        recent = (time.monotonic() - self.live_last_ts) < 0.35
        return (max(0.0, min(1.0, self.live_norm / 8191.0)), recent)

    def _build_ui(self):
        # Native HeaderBar
        hb = Gtk.HeaderBar()
        hb.set_show_close_button(True)
        hb.props.title = "Tomate MTM-1106"
        hb.props.subtitle = "Real-Time Pressure & Precision Calibration"
        self.set_titlebar(hb)

        self.status_label = Gtk.Label(label="Checking driver...")
        self.status_label.set_margin_end(8)
        hb.pack_end(self.status_label)

        restart_btn = Gtk.Button(label="Restart Driver")
        restart_btn.set_tooltip_text("Restart the tomate-tablet.service systemd user service")
        restart_btn.connect("clicked", self.on_restart_driver)
        hb.pack_end(restart_btn)

        hb_clear_btn = Gtk.Button(label="Clear Canvas")
        hb_clear_btn.set_tooltip_text("Clear the test drawing canvas (shortcut: Ctrl+L or Delete)")
        hb_clear_btn.connect("clicked", lambda _b: self.canvas.clear())
        hb.pack_end(hb_clear_btn)

        self.connect("key-press-event", self.on_key_press)

        # Main 2-column layout
        main_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        main_box.set_border_width(14)
        self.add(main_box)

        # === LEFT COLUMN: Controls + Curve ===
        left_scroll = Gtk.ScrolledWindow()
        left_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        left_scroll.set_size_request(390, -1)
        main_box.pack_start(left_scroll, False, False, 0)

        left_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        left_box.set_margin_end(6)
        left_scroll.add(left_box)

        # Mode selector
        mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        mode_lbl = Gtk.Label(label="<b>Active Mode:</b>")
        mode_lbl.set_use_markup(True)
        mode_lbl.set_xalign(0)
        mode_box.pack_start(mode_lbl, True, True, 0)

        self.btn_mode_tablet = Gtk.RadioButton.new_with_label_from_widget(None, "TABLET (Drawing)")
        self.btn_mode_tablet.set_mode(False)
        self.btn_mode_mouse = Gtk.RadioButton.new_with_label_from_widget(self.btn_mode_tablet, "MOUSE")
        self.btn_mode_mouse.set_mode(False)
        self.btn_mode_tablet.connect("toggled", self.on_mode_toggled)
        mode_box.pack_start(self.btn_mode_tablet, False, False, 0)
        mode_box.pack_start(self.btn_mode_mouse, False, False, 0)
        left_box.pack_start(mode_box, False, False, 0)

        # Pressure curve graph
        self.curve_widget = PressureCurveWidget()
        left_box.pack_start(self.curve_widget, False, False, 0)

        # Live pressure bar + Telemetry
        self.pressure_bar = Gtk.ProgressBar()
        self.pressure_bar.set_show_text(True)
        self.pressure_bar.set_text("Touch the pen to the tablet to test")
        left_box.pack_start(self.pressure_bar, False, False, 0)

        telem_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.telemetry_label = Gtk.Label(label="Raw: --  |  Delta: --  |  Peak: --")
        self.telemetry_label.set_xalign(0)
        telem_box.pack_start(self.telemetry_label, True, True, 0)

        btn_use_peak = Gtk.Button(label="Peak → Max")
        btn_use_peak.set_tooltip_text(
            "Press the pen at your comfortable maximum force and click here to set 100% pressure."
        )
        btn_use_peak.connect("clicked", self.on_use_peak_as_max)
        telem_box.pack_start(btn_use_peak, False, False, 0)

        btn_reset_peak = Gtk.Button(label="Reset Peak")
        btn_reset_peak.connect("clicked", self.on_reset_peak)
        telem_box.pack_start(btn_reset_peak, False, False, 0)
        left_box.pack_start(telem_box, False, False, 0)

        left_box.pack_start(Gtk.Separator(), False, False, 2)

        # Quick presets
        presets_lbl = Gtk.Label(label="<b>Quick Presets:</b>")
        presets_lbl.set_use_markup(True)
        presets_lbl.set_xalign(0)
        left_box.pack_start(presets_lbl, False, False, 0)

        presets_grid = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for name, gamma, smooth in (
            ("Fine / Precise", 1.75, 0.80),
            ("Balanced", 1.40, 0.70),
            ("Linear", 1.00, 0.85),
            ("Soft", 0.75, 0.70),
        ):
            b = Gtk.Button(label=name)
            b.connect("clicked", self.on_preset_clicked, gamma, smooth)
            presets_grid.pack_start(b, True, True, 0)
        left_box.pack_start(presets_grid, False, False, 0)

        # Tuning sliders
        self.scale_threshold, self.val_threshold = self._add_slider(
            left_box,
            "Initial Threshold",
            "Minimum force to start a stroke (prevents marks while hovering)",
            0,
            1800,
            5,
            0,
            self.on_slider_changed,
        )
        self.scale_max_delta, self.val_max_delta = self._add_slider(
            left_box,
            "Max Pressure Force (Max Delta)",
            "Lower this if you have to press too hard to reach 100% thickness",
            600,
            2048,
            10,
            0,
            self.on_slider_changed,
        )
        self.scale_gamma, self.val_gamma = self._add_slider(
            left_box,
            "Pressure Curve (Gamma)",
            "< 1.0 thicker faster  |  1.0 linear  |  > 1.0 finer light-stroke control",
            0.30,
            3.00,
            0.05,
            2,
            self.on_slider_changed,
        )
        self.scale_smoothing, self.val_smoothing = self._add_slider(
            left_box,
            "Cursor Responsiveness (Smoothing)",
            "1.00 = raw/instant  |  lower = smoother",
            0.15,
            1.00,
            0.05,
            2,
            self.on_slider_changed,
        )

        # Mouse area scale (only visible in MOUSE mode)
        self.mouse_area_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.scale_mouse_area, self.val_mouse_area = self._add_slider(
            self.mouse_area_box,
            "Active Area (MOUSE Mode)",
            "Proportion of the tablet surface used in mouse mode",
            0.10,
            1.00,
            0.05,
            2,
            self.on_slider_changed,
        )
        left_box.pack_start(self.mouse_area_box, False, False, 0)

        # Left column footer
        footer_left = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_defaults = Gtk.Button(label="Restore Defaults")
        btn_defaults.connect("clicked", self.on_restore_defaults)
        footer_left.pack_start(btn_defaults, False, False, 0)

        self.saved_label = Gtk.Label(label="Applied automatically to driver")
        self.saved_label.set_xalign(1)
        self.saved_label.get_style_context().add_class("dim-label")
        footer_left.pack_start(self.saved_label, True, True, 0)
        left_box.pack_end(footer_left, False, False, 4)

        # === RIGHT COLUMN: Top Toolbar + Drawing Test Canvas ===
        right_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        main_box.pack_start(right_box, True, True, 0)

        self.canvas = DrawTestCanvas(self.get_driver_pressure)

        canvas_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn_clear = Gtk.Button(label="🗑 Clear Canvas")
        btn_clear.set_tooltip_text("Clear the test drawing canvas (shortcut: Ctrl+L or Delete)")
        btn_clear.get_style_context().add_class("destructive-action")
        btn_clear.connect("clicked", lambda _b: self.canvas.clear())
        canvas_bar.pack_start(btn_clear, False, False, 0)

        brush_lbl = Gtk.Label(label="Max brush:")
        canvas_bar.pack_start(brush_lbl, False, False, 0)

        brush_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 4, 40, 1)
        brush_scale.set_value(18)
        brush_scale.set_size_request(110, -1)
        brush_scale.set_value_pos(Gtk.PositionType.RIGHT)
        brush_scale.connect("value-changed", lambda s: setattr(self.canvas, "max_brush_size", s.get_value()))
        canvas_bar.pack_start(brush_scale, False, False, 0)

        color_check = Gtk.CheckButton(label="Pressure color")
        color_check.set_tooltip_text("Blue (light) → Green (medium) → Red (heavy)")
        color_check.set_active(True)
        color_check.connect("toggled", lambda c: setattr(self.canvas, "pressure_color_mode", c.get_active()))
        canvas_bar.pack_end(color_check, False, False, 0)

        right_box.pack_start(canvas_bar, False, False, 0)
        right_box.pack_start(self.canvas, True, True, 0)

    def _add_slider(self, parent, title, hint, lo, hi, step, digits, callback):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lbl = Gtk.Label(label=f"<b>{title}</b>")
        lbl.set_use_markup(True)
        lbl.set_xalign(0)
        top.pack_start(lbl, True, True, 0)

        val_lbl = Gtk.Label(label="")
        top.pack_end(val_lbl, False, False, 0)
        box.pack_start(top, False, False, 0)

        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        scale.set_digits(digits)
        scale.set_draw_value(False)
        scale.connect("value-changed", callback)
        box.pack_start(scale, False, False, 0)

        hint_lbl = Gtk.Label(label=f"<small>{GLib.markup_escape_text(hint)}</small>")
        hint_lbl.set_use_markup(True)
        hint_lbl.set_xalign(0)
        hint_lbl.get_style_context().add_class("dim-label")
        box.pack_start(hint_lbl, False, False, 0)

        parent.pack_start(box, False, False, 2)
        return scale, val_lbl

    def _prefix(self) -> str:
        return "mouse" if self.cfg["mode"] == "mouse" else "tablet"

    def _sync_ui_from_config(self):
        self._suppress_save = True
        is_mouse = self.cfg["mode"] == "mouse"
        self.btn_mode_mouse.set_active(is_mouse)
        self.btn_mode_tablet.set_active(not is_mouse)
        self.mouse_area_box.set_visible(is_mouse)

        p = self._prefix()
        thr = self.cfg[f"{p}_threshold"]
        mx = self.cfg[f"{p}_max_delta"]
        gm = self.cfg[f"{p}_gamma"]
        sm = self.cfg[f"{p}_smoothing"]

        self.scale_threshold.set_value(thr)
        self.scale_max_delta.set_value(mx)
        self.scale_gamma.set_value(gm)
        self.scale_smoothing.set_value(sm)
        self.scale_mouse_area.set_value(self.cfg["mouse_area_scale"])

        self._update_value_labels()
        self.curve_widget.update_params(thr, mx, gm)
        self._suppress_save = False

    def _update_value_labels(self):
        p = self._prefix()
        self.val_threshold.set_text(f"{int(self.cfg[f'{p}_threshold'])}")
        self.val_max_delta.set_text(f"{int(self.cfg[f'{p}_max_delta'])}")
        self.val_gamma.set_text(f"{self.cfg[f'{p}_gamma']:.2f}")
        sm = self.cfg[f"{p}_smoothing"]
        sm_tag = " (raw)" if sm >= 0.99 else ""
        self.val_smoothing.set_text(f"{sm:.2f}{sm_tag}")
        self.val_mouse_area.set_text(f"{int(round(self.cfg['mouse_area_scale'] * 100))}%")

    def _schedule_save(self):
        if self._save_timer_id is not None:
            GLib.source_remove(self._save_timer_id)
        self._save_timer_id = GLib.timeout_add(40, self._commit_save)

    def _commit_save(self):
        self._save_timer_id = None
        try:
            save_config(self.cfg)
            self.saved_label.set_text("Saved and applied to driver ✓")
        except Exception as exc:
            self.saved_label.set_text(f"Save error: {exc}")
        return False

    def on_mode_toggled(self, _btn):
        if self._suppress_save:
            return
        self.cfg["mode"] = "mouse" if self.btn_mode_mouse.get_active() else "tablet"
        self._sync_ui_from_config()
        self._schedule_save()

    def on_slider_changed(self, _scale):
        if self._suppress_save:
            return
        p = self._prefix()
        thr = int(round(self.scale_threshold.get_value()))
        mx = int(round(self.scale_max_delta.get_value()))
        if mx <= thr + 50:
            mx = min(2048, thr + 50)
            self._suppress_save = True
            self.scale_max_delta.set_value(mx)
            self._suppress_save = False
        gm = round(self.scale_gamma.get_value(), 2)
        sm = round(self.scale_smoothing.get_value(), 2)

        self.cfg[f"{p}_threshold"] = thr
        self.cfg[f"{p}_max_delta"] = mx
        self.cfg[f"{p}_gamma"] = gm
        self.cfg[f"{p}_smoothing"] = sm
        self.cfg["mouse_area_scale"] = round(self.scale_mouse_area.get_value(), 2)

        self._update_value_labels()
        self.curve_widget.update_params(thr, mx, gm)
        self.saved_label.set_text("Applying...")
        self._schedule_save()

    def on_preset_clicked(self, _btn, gamma: float, smoothing: float):
        p = self._prefix()
        self.cfg[f"{p}_gamma"] = gamma
        self.cfg[f"{p}_smoothing"] = smoothing
        self._sync_ui_from_config()
        self._schedule_save()

    def on_use_peak_as_max(self, _btn):
        p = self._prefix()
        if self.peak_delta > self.cfg[f"{p}_threshold"] + 80:
            self.cfg[f"{p}_max_delta"] = min(2048, self.peak_delta)
            self._sync_ui_from_config()
            self._schedule_save()

    def on_reset_peak(self, _btn):
        self.peak_delta = 0

    def on_key_press(self, _widget, event):
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if event.keyval in (Gdk.KEY_Delete, Gdk.KEY_BackSpace) or (ctrl and event.keyval in (Gdk.KEY_l, Gdk.KEY_L)):
            self.canvas.clear()
            return True
        return False

    def on_restore_defaults(self, _btn):
        self.cfg = dict(DEFAULT_CONFIG)
        self.peak_delta = 0
        self._sync_ui_from_config()
        self._schedule_save()

    def on_restart_driver(self, _btn):
        try:
            subprocess.Popen(["systemctl", "--user", "restart", "tomate-tablet.service"])
            self.status_label.set_markup("<span foreground='#f0c040'>Restarting...</span>")
            GLib.timeout_add(1500, self._refresh_driver_status)
        except Exception as exc:
            self.status_label.set_text(f"Error: {exc}")

    def _refresh_driver_status(self):
        try:
            res = subprocess.run(
                ["systemctl", "--user", "is-active", "tomate-tablet.service"],
                capture_output=True,
                text=True,
                timeout=1.5,
            )
            active = res.stdout.strip() == "active"
        except Exception:
            active = False

        if active:
            self.status_label.set_markup("<span foreground='#3dd68c'><b>● Driver active</b></span>")
        else:
            self.status_label.set_markup("<span foreground='#f26464'><b>● Driver stopped</b></span>")
        return True

    def _on_ui_tick(self):
        recent = (time.monotonic() - self.live_last_ts) < 0.4
        if recent:
            frac = max(0.0, min(1.0, self.live_norm / 8191.0))
            self.pressure_bar.set_fraction(frac)
            self.pressure_bar.set_text(f"Output pressure: {self.live_norm} / 8191  ({int(round(frac * 100))}%)")
            self.telemetry_label.set_text(
                f"Raw: {self.live_raw}  |  Delta: {self.live_delta}  |  Peak: {self.peak_delta}"
            )
            self.curve_widget.update_live(self.live_delta, self.live_norm, True)
        else:
            self.pressure_bar.set_fraction(0.0)
            self.pressure_bar.set_text("Touch or hover the pen over the tablet")
            self.telemetry_label.set_text(f"Raw: --  |  Delta: --  |  Peak: {self.peak_delta}")
            self.curve_widget.update_live(0, 0, False)
        return True

    def on_destroy(self, _widget):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
        try:
            if self.sock_path.exists():
                self.sock_path.unlink()
        except Exception:
            pass
        Gtk.main_quit()


def main():
    win = TabletConfigApp()
    win.show_all()
    win.mouse_area_box.set_visible(win.cfg["mode"] == "mouse")
    Gtk.main()


if __name__ == "__main__":
    main()
