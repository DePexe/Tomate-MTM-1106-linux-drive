use rusb::{
    devices, ConfigDescriptor, Device, DeviceHandle, Error as RusbError, GlobalContext,
    InterfaceDescriptor, TransferType,
};

use std::time::Duration;

pub struct PhysicalDevice {
    device: Device<GlobalContext>,
    device_handle: DeviceHandle<GlobalContext>,
    endpoint_address: u8,
}

impl PhysicalDevice {
    pub fn new(vid: u16, pid: u16) -> Result<Self, RusbError> {
        let device = Self::get_target_device(vid, pid)?;
        let device_handle = device.open()?;

        Ok(PhysicalDevice {
            endpoint_address: 0,
            device_handle,
            device,
        })
    }

    pub fn connect(vid: u16, pid: u16) -> Result<Self, RusbError> {
        let mut device = Self::new(vid, pid)?;
        device.init()?.set_full_mode()?;
        Ok(device)
    }

    pub fn init(&mut self) -> Result<&mut Self, RusbError> {
        self.device_handle.set_auto_detach_kernel_driver(true)?;

        let configurations = Self::get_configurations(&self.device);
        let interface_descriptors = Self::get_hid_interface_descriptors(&configurations);

        for interface_descriptor in interface_descriptors {
            self.device_handle
                .claim_interface(interface_descriptor.interface_number())?;
            for endpoint_descriptor in interface_descriptor.endpoint_descriptors() {
                if endpoint_descriptor.transfer_type() == TransferType::Interrupt
                    && endpoint_descriptor.max_packet_size() == 64
                {
                    self.endpoint_address = endpoint_descriptor.address();
                }
            }
        }
        if self.endpoint_address == 0 {
            return Err(RusbError::NotFound);
        }
        self.reset()?;
        Ok(self)
    }

    pub fn reset(&mut self) -> Result<(), RusbError> {
        self.device_handle.reset()
    }

    pub fn read_device_responses(&self, buffer: &mut [u8]) -> Result<usize, RusbError> {
        self.device_handle
            .read_interrupt(self.endpoint_address, buffer, Duration::from_millis(250))
    }

    pub fn set_full_mode(&mut self) -> Result<&mut Self, RusbError> {
        const REPORTS: [[u8; 8]; 1] = [[0x08, 0x03, 0x00, 0xff, 0xf0, 0x00, 0xff, 0xf0]];
        let reports_as_slices: Vec<&[u8]> = REPORTS.iter().map(|r| &r[..]).collect();
        self.set_report(&reports_as_slices)?;
        Ok(self)
    }

    pub fn set_report(&mut self, reports: &[&[u8]]) -> Result<(), RusbError> {
        for report in reports.iter() {
            self.device_handle.write_control(
                0x21,
                0x9,
                0x0308,
                2,
                report,
                Duration::from_millis(250),
            )?;
        }

        Ok(())
    }

    fn is_target_device(vid: u16, pid: u16, device: &Device<GlobalContext>) -> bool {
        match device.device_descriptor() {
            Ok(desc) => desc.vendor_id() == vid && desc.product_id() == pid,
            Err(_) => false,
        }
    }

    fn get_target_device(vid: u16, pid: u16) -> Result<Device<GlobalContext>, RusbError> {
        match devices()?
            .iter()
            .find(|device| Self::is_target_device(vid, pid, device))
        {
            Some(device) => Ok(device),
            None => Err(RusbError::NoDevice),
        }
    }

    fn get_hid_interface_descriptors<'a>(
        config_descriptors: &'a [ConfigDescriptor],
    ) -> Vec<InterfaceDescriptor<'a>> {
        config_descriptors
            .iter()
            .flat_map(|config_descriptor| config_descriptor.interfaces())
            .flat_map(|interface| interface.descriptors())
            .filter(|interface_descriptor| {
                interface_descriptor.class_code() == rusb::constants::LIBUSB_CLASS_HID
            })
            .collect()
    }

    fn get_configurations(device: &Device<GlobalContext>) -> Vec<ConfigDescriptor> {
        let Ok(device_descriptor) = device.device_descriptor() else {
            return Vec::new();
        };
        (0..device_descriptor.num_configurations())
            .filter_map(|n| device.config_descriptor(n).ok())
            .collect()
    }
}
