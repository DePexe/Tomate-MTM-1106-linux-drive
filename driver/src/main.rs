mod config;
mod virtual_device;
mod physical_device;

use rusb::Error as RusbError;
use signal_hook::consts::signal::*;
use signal_hook::flag::register;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

use config::ConfigWatcher;
use physical_device::PhysicalDevice;
use virtual_device::{DeviceDispatcher, RawDataReader};

const VID: u16 = 0x08f2;
const PID: u16 = 0x6811;

fn main() {
    let mut data_reader = RawDataReader::new();
    let mut device_dispatcher = DeviceDispatcher::new();
    let mut config_watcher = ConfigWatcher::new();
    let mut physical_device: Option<PhysicalDevice> = None;
    let mut waiting_logged = false;

    println!("Driver is running.");
    main_loop(|| {
        if let Some(new_cfg) = config_watcher.poll_reload() {
            device_dispatcher.apply_config(new_cfg);
        }

        if physical_device.is_none() {
            match PhysicalDevice::connect(VID, PID) {
                Ok(dev) => {
                    println!("Tablet connected.");
                    physical_device = Some(dev);
                    waiting_logged = false;
                }
                Err(e) => {
                    if !waiting_logged {
                        eprintln!("Waiting for tablet ({:?})...", e);
                        waiting_logged = true;
                    }
                    thread::sleep(Duration::from_millis(500));
                    return;
                }
            }
        }

        if let Some(ref dev) = physical_device {
            match dev.read_device_responses(&mut data_reader.data) {
                Ok(_) => {
                    device_dispatcher.dispatch(&data_reader);
                    if device_dispatcher.syn().is_err() {
                        eprintln!("Error emitting SYN.");
                    }
                }
                Err(RusbError::Timeout) | Err(RusbError::Interrupted) => {}
                Err(e) => {
                    eprintln!("USB read error ({:?}), reconnecting...", e);
                    device_dispatcher.release_all();
                    physical_device = None;
                    waiting_logged = false;
                    thread::sleep(Duration::from_millis(500));
                }
            }
        }
    });
}

fn main_loop(mut f: impl FnMut()) {
    let signals: Vec<i32> = vec![SIGINT, SIGTERM, SIGQUIT];
    let flag = Arc::new(AtomicBool::new(false));

    for signal in signals {
        register(signal, Arc::clone(&flag)).expect("Error registering interrupt signals.");
    }

    while !flag.load(Ordering::Relaxed) {
        f();
    }
    println!();
    println!("The driver has exited.")
}
