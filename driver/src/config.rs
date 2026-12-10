use std::env;
use std::fs;
use std::os::unix::net::UnixDatagram;
use std::path::PathBuf;
use std::time::{Duration, Instant, SystemTime};

#[derive(Clone, Debug)]
pub struct DriverConfig {
    pub mouse_mode: bool,
    pub tablet_threshold: i32,
    pub tablet_max_delta: i32,
    pub tablet_gamma: f32,
    pub tablet_smoothing: f32,
    pub mouse_threshold: i32,
    pub mouse_max_delta: i32,
    pub mouse_gamma: f32,
    pub mouse_smoothing: f32,
    pub mouse_area_scale: f32,
}

impl Default for DriverConfig {
    fn default() -> Self {
        DriverConfig {
            mouse_mode: false,
            tablet_threshold: 510,
            tablet_max_delta: 2000,
            tablet_gamma: 1.4,
            tablet_smoothing: 0.7,
            mouse_threshold: 800,
            mouse_max_delta: 2000,
            mouse_gamma: 1.0,
            mouse_smoothing: 0.5,
            mouse_area_scale: 0.3,
        }
    }
}

impl DriverConfig {
    pub fn config_path() -> PathBuf {
        if let Ok(xdg) = env::var("XDG_CONFIG_HOME") {
            if !xdg.is_empty() {
                return PathBuf::from(xdg).join("tomate-tablet").join("config.conf");
            }
        }
        let home = env::var("HOME").unwrap_or_else(|_| ".".to_string());
        PathBuf::from(home)
            .join(".config")
            .join("tomate-tablet")
            .join("config.conf")
    }

    pub fn load_or_create() -> Self {
        let path = Self::config_path();
        if let Ok(content) = fs::read_to_string(&path) {
            Self::parse(&content)
        } else {
            let default = Self::default();
            let _ = default.save(&path);
            default
        }
    }

    pub fn save(&self, path: &PathBuf) -> std::io::Result<()> {
        if let Some(parent) = path.parent() {
            fs::create_dir_all(parent)?;
        }
        let content = format!(
            "mode={}\n\
             tablet_threshold={}\n\
             tablet_max_delta={}\n\
             tablet_gamma={:.2}\n\
             tablet_smoothing={:.2}\n\
             mouse_threshold={}\n\
             mouse_max_delta={}\n\
             mouse_gamma={:.2}\n\
             mouse_smoothing={:.2}\n\
             mouse_area_scale={:.2}\n",
            if self.mouse_mode { "mouse" } else { "tablet" },
            self.tablet_threshold,
            self.tablet_max_delta,
            self.tablet_gamma,
            self.tablet_smoothing,
            self.mouse_threshold,
            self.mouse_max_delta,
            self.mouse_gamma,
            self.mouse_smoothing,
            self.mouse_area_scale,
        );
        fs::write(path, content)
    }

    pub fn parse(content: &str) -> Self {
        let mut cfg = Self::default();
        for line in content.lines() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            if let Some((key, value)) = line.split_once('=') {
                let key = key.trim();
                let value = value.trim();
                match key {
                    "mode" => {
                        cfg.mouse_mode = value.eq_ignore_ascii_case("mouse");
                    }
                    "tablet_threshold" => {
                        if let Ok(v) = value.parse::<i32>() {
                            cfg.tablet_threshold = v.clamp(0, 1900);
                        }
                    }
                    "tablet_max_delta" => {
                        if let Ok(v) = value.parse::<i32>() {
                            cfg.tablet_max_delta = v.clamp(200, 2048);
                        }
                    }
                    "tablet_gamma" => {
                        if let Ok(v) = value.parse::<f32>() {
                            cfg.tablet_gamma = v.clamp(0.2, 4.0);
                        }
                    }
                    "tablet_smoothing" => {
                        if let Ok(v) = value.parse::<f32>() {
                            cfg.tablet_smoothing = v.clamp(0.05, 1.0);
                        }
                    }
                    "mouse_threshold" => {
                        if let Ok(v) = value.parse::<i32>() {
                            cfg.mouse_threshold = v.clamp(0, 1900);
                        }
                    }
                    "mouse_max_delta" => {
                        if let Ok(v) = value.parse::<i32>() {
                            cfg.mouse_max_delta = v.clamp(200, 2048);
                        }
                    }
                    "mouse_gamma" => {
                        if let Ok(v) = value.parse::<f32>() {
                            cfg.mouse_gamma = v.clamp(0.2, 4.0);
                        }
                    }
                    "mouse_smoothing" => {
                        if let Ok(v) = value.parse::<f32>() {
                            cfg.mouse_smoothing = v.clamp(0.05, 1.0);
                        }
                    }
                    "mouse_area_scale" => {
                        if let Ok(v) = value.parse::<f32>() {
                            cfg.mouse_area_scale = v.clamp(0.1, 1.0);
                        }
                    }
                    _ => {}
                }
            }
        }
        if cfg.tablet_max_delta <= cfg.tablet_threshold + 50 {
            cfg.tablet_max_delta = (cfg.tablet_threshold + 50).min(2048);
        }
        if cfg.mouse_max_delta <= cfg.mouse_threshold + 50 {
            cfg.mouse_max_delta = (cfg.mouse_threshold + 50).min(2048);
        }
        cfg
    }
}

pub struct ConfigWatcher {
    path: PathBuf,
    last_modified: Option<SystemTime>,
    last_check: Instant,
}

impl ConfigWatcher {
    pub fn new() -> Self {
        let path = DriverConfig::config_path();
        let last_modified = fs::metadata(&path).and_then(|m| m.modified()).ok();
        ConfigWatcher {
            path,
            last_modified,
            last_check: Instant::now(),
        }
    }

    pub fn poll_reload(&mut self) -> Option<DriverConfig> {
        if self.last_check.elapsed() < Duration::from_millis(200) {
            return None;
        }
        self.last_check = Instant::now();

        let modified = fs::metadata(&self.path).and_then(|m| m.modified()).ok()?;
        if self.last_modified.map_or(true, |prev| modified > prev) {
            self.last_modified = Some(modified);
            if let Ok(content) = fs::read_to_string(&self.path) {
                return Some(DriverConfig::parse(&content));
            }
        }
        None
    }
}

pub struct TelemetrySender {
    socket: Option<UnixDatagram>,
    target_path: PathBuf,
    last_send: Instant,
    ui_present: bool,
    last_probe: Instant,
}

impl TelemetrySender {
    pub fn new() -> Self {
        let target_path = if let Ok(runtime_dir) = env::var("XDG_RUNTIME_DIR") {
            if !runtime_dir.is_empty() {
                PathBuf::from(runtime_dir).join("tomate-tablet-ui.sock")
            } else {
                PathBuf::from("/tmp/tomate-tablet-ui.sock")
            }
        } else {
            PathBuf::from("/tmp/tomate-tablet-ui.sock")
        };

        let socket = UnixDatagram::unbound().ok().and_then(|s| {
            s.set_nonblocking(true).ok()?;
            Some(s)
        });

        let now = Instant::now();
        TelemetrySender {
            socket,
            target_path,
            last_send: now,
            ui_present: false,
            last_probe: now - Duration::from_secs(1),
        }
    }

    pub fn send(
        &mut self,
        raw_pressure: i32,
        delta: i32,
        normalized_pressure: i32,
        x: i32,
        y: i32,
        touching: bool,
        mouse_mode: bool,
    ) {
        let Some(ref sock) = self.socket else {
            return;
        };

        if !self.ui_present {
            if self.last_probe.elapsed() < Duration::from_millis(300) {
                return;
            }
            self.last_probe = Instant::now();
            if !self.target_path.exists() {
                return;
            }
            self.ui_present = true;
        }

        if self.last_send.elapsed() < Duration::from_millis(8) {
            return;
        }
        self.last_send = Instant::now();

        let payload = format!(
            "{} {} {} {} {} {} {}\n",
            raw_pressure,
            delta,
            normalized_pressure,
            x,
            y,
            if touching { 1 } else { 0 },
            if mouse_mode { "mouse" } else { "tablet" }
        );

        if sock.send_to(payload.as_bytes(), &self.target_path).is_err() {
            self.ui_present = false;
            self.last_probe = Instant::now();
        }
    }
}
