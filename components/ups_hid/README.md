# UPS HID Component for ESPHome

A ESPHome component for monitoring UPS devices via USB connection on ESP32-S3. Direct USB HID communication with support for APC, CyberPower, Eaton, and generic HID UPS devices.

> **APC/Eaton safety change:** delay-setting writes and beeper tests are unsupported.
> Writing a HID shutdown delay starts a real power-off countdown, not a stored setting.
> Existing delay number entities therefore cannot change APC/Eaton delays; remove the
> delay configuration package for these protocols. Read-only timer sensors remain available.

## Features

- 🔋 **Real-time UPS monitoring**: Battery level, voltages, load, runtime, status
- 🧪 **UPS self-test control**: Battery tests (quick/deep), panel tests, with real-time result monitoring
- 🔊 **Beeper control**: Enable/disable/mute when reported by the UPS; test is protocol-dependent
- ⏱️ **Delay configuration**: CyberPower/generic only; APC/Eaton countdowns are read-only
- 🌈 **Visual status indicator**: RGB LED with customizable status colors
- 🏠 **Home Assistant integration**: Automatic entity discovery via ESPHome API
- 🔌 **Multi-protocol support**: APC HID, CyberPower HID, Eaton HID, Generic HID
- 🎯 **Auto-detection**: Intelligent protocol detection based on USB vendor IDs
- 🔧 **Robust USB handling**: ESP-IDF v5.4 compatible with 3-tier reconnection recovery
- 🧪 **Simulation mode**: Test integration without physical UPS device

## Quick Start

### Hardware Requirements

- **ESP32-S3-DevKitC-1 v1.1** with USB OTG support
- **UPS device** with USB monitoring port
- **USB cable** (UPS to ESP32-S3)

### Minimal Configuration

```yaml
# Quick start example - see configs/README.md for complete modular configurations
external_components:
  - source: github://bullshit/esphome-components
    components: [ ups_hid ]  # Add more components as needed

# Use modular configuration packages for maintainable setup
packages:
  base_ups: !include configs/base_ups.yaml           # Hardware, network, LED
  essential: !include configs/essential_sensors.yaml  # Core 7 sensors
  
# Optional: Add more features
# controls: !include configs/ups_controls.yaml        # Beeper/test buttons  
# extended: !include configs/extended_sensors.yaml    # 17+ additional sensors
# device: !include configs/device_types/apc_backups_es.yaml  # Device-specific optimizations
```

> **📦 For complete configuration options, examples, and device-specific setups, see [`configs/README.md`](../../configs/README.md)**

## Hardware Setup

### ESP32-S3 USB OTG Connection

```
UPS USB Port (Type-B)  ←→  USB Cable  ←→  ESP32-S3 USB OTG Port
```

### LED Status Indicators (Optional RGB LED on GPIO48)

- 🟢 **Green Breathing**: UPS online, normal operation
- 🟠 **Orange Fade**: UPS running on battery power  
- 🟡 **Yellow Double-Blink**: Battery charging
- 🔴 **Red Strobe**: Critical conditions - low battery, fault, overload
- 🔵 **Blue Fade**: System offline/unknown

## Supported UPS Devices

### Tested Compatible Models

| Vendor | Models | Protocol | Vendor ID | Beeper Control |
|--------|--------|----------|-----------|----------------|
| **APC** | Back-UPS, Back-UPS Pro, Smart-UPS (USB HID) | APC HID | 0x051D | 🔧 Model dependent |
| **CyberPower** | CP1500EPFCLCD, CP1000PFCLCD | CyberPower HID | 0x0764 | ✅ Confirmed |
| **Eaton/MGE** | Ellipse, 3S, 5E, 5S, 5SC, 5P/5PX, 9E/9SX/9PX | Eaton HID | 0x0463 | 🔧 Model dependent |
| **Tripp Lite** | SMART1500LCDT, UPS series | Generic HID | 0x09AE | ⚠️ Limited |
| **Belkin** | Older USB UPS models | Generic HID | 0x050D | ⚠️ Limited |

**Beeper Control Legend:**
- ✅ **Confirmed**: Full beeper control tested and working (enable/disable/mute/test)
- 🔧 **Model dependent**: enable/disable/mute when the UPS exposes the control (no beeper test)
- ⚠️ **Limited**: Basic support via generic HID (device-dependent functionality)

> The donor reports comparison with a real Eaton 9PX descriptor and NUT's parser.
> This port has host parser/regression tests, not Eaton hardware validation.
> See [Eaton UPS Notes](#eaton-ups-notes).

### Protocol Compatibility Matrix

| Protocol | Communication | Auto-Detection | Read Features | Write Features |
|----------|---------------|----------------|---------------|----------------|
| **APC HID** | HID-PDC, paths from report descriptor | ✅ | Battery, voltages, status, ratings, dates, timers | ✅ Beeper, battery and panel test |
| **CyberPower HID** | Vendor-specific HID | ✅ | Extended sensors, config | ✅ Beeper control |
| **Eaton HID** | HID-PDC, paths from report descriptor | ✅ | Battery, voltages, status, ratings, timers | ✅ Beeper, battery test |
| **Generic HID** | Standard HID-PDC | ✅ | Basic monitoring | ⚠️ Limited writes |

## Configuration Reference

### Sensor Overview

| Sensor Package | Count | Description |
|----------------|-------|-------------|
| **Essential Monitoring** | 7 sensors | Basic UPS monitoring (battery, voltage, load, status) |
| **Extended Features** | 17+ sensors | Advanced metrics (timers, thresholds, device info) |
| **Status Indicators** | 6 binary sensors | Online, battery, fault, charging states |
| **Device Controls** | 10 buttons | Beeper control, battery/panel testing |
| **Configuration** | 3 number entities | UPS delay settings (shutdown/start/reboot) |

### Component Configuration

```yaml
ups_hid:
  id: ups_monitor                # Required component ID
  update_interval: 30s           # Polling interval (5s-60s)
  protocol: auto                 # Protocol: auto, apc, cyberpower, eaton, generic
  simulation_mode: false         # Testing without UPS hardware
```

### Platform Types

**Sensor Platform**: `battery_level`, `input_voltage`, `output_voltage`, `load_percent`, `runtime`, `frequency` + extended sensors

**Binary Sensor Platform**: `online`, `on_battery`, `low_battery`, `charging`, `fault`, `overload`, `replace_battery`

`overload` prefers the UPS's flag with APC and Eaton; other protocols retain the >95% load fallback.
`replace_battery` exposes the replacement flag reported by APC, Eaton and generic protocols.
It remains off when the UPS does not report that flag.

A sensor shows *unknown* when the UPS stops reporting its value. APC/Eaton online and
on-battery use the UPS's flags; their input voltage remains the measured value, including
small outage voltages and brownouts. When the UPS is unplugged, sensors and binary sensors
become *unknown*, `status` reads `Disconnected`, changing text sensors are cleared, and the
last model, manufacturer and firmware stay. They update again after detection.

**Text Sensor Platform**: `manufacturer`, `model`, `status`, `protocol`, `serial_number`, `firmware_version`

**Button Platform**: Beeper control (`enable`, `disable`, `mute`, `test`) + UPS testing (`battery_quick`, `battery_deep`, `ups_test`)

**Number Platform**: Delay configuration (`shutdown`, `start`, `reboot`)

**Switch Platform**: `beeper` saves the desired enabled/disabled setting in flash and
reapplies it when a successful poll reports the opposite, including after reconnects.
The default `RESTORE_DEFAULT_ON` restores the saved setting or starts enabled.
`DISABLED` adopts the first known, non-muted UPS setting at startup instead of restoring
from flash. Unknown and muted readbacks are left alone.

```yaml
switch:
  - platform: ups_hid
    ups_hid_id: ups_monitor
    type: beeper
    name: "UPS Beeper"
    # restore_mode: RESTORE_DEFAULT_ON
```

The switch shows the **desired** state, not proof that the UPS applied it. Failed or
disconnected writes retain that setting and log that it was not applied; successful
commands await readback confirmation. Beeper enable/disable buttons and NUT commands
also update the desired setting, so polling does not undo them. NUT commands still
report failure if the immediate write fails. Without a beeper switch, behavior is
unchanged. Support depends on the existing protocol's beeper writes and readback;
this does not add protocols or new device support.

> **📦 Complete configuration examples with all platforms are available in [`configs/README.md`](../../configs/README.md)**

## Advanced Configuration

### Protocol Selection

You can now manually select which UPS protocol to use instead of relying on auto-detection:

```yaml
ups_hid:
  protocol: auto                 # Default: automatic selection based on USB vendor ID
  # protocol: apc                # Force APC HID protocol
  # protocol: cyberpower         # Force CyberPower HID protocol  
  # protocol: eaton              # Force Eaton HID protocol
  # protocol: generic            # Force Generic HID protocol
```

**Protocol Options:**

- **`auto`** (default): Automatically select protocol based on USB vendor ID
  - APC devices (0x051D): Uses APC HID Protocol
  - CyberPower (0x0764): Uses CyberPower HID Protocol
  - Eaton (0x0463): Uses Eaton HID Protocol
  - Unknown devices: Falls back to Generic HID Protocol

- **`apc`**: Force APC HID Protocol
  - Use for APC USB HID devices: Back-UPS, Back-UPS Pro, Smart-UPS
  - Finds values through the UPS's HID report descriptor, adapting to each model
  - Battery and panel tests only when the descriptor exposes the controls

- **`cyberpower`**: Force CyberPower HID Protocol
  - Use for CyberPower CP series devices
  - Enhanced sensor support with 12+ additional sensors
  - Runtime scaling and advanced thresholds

- **`eaton`**: Force Eaton HID Protocol
  - Use for Eaton and MGE devices: Ellipse, 3S, 5E, 5S, 5SC, 5P/5PX, 9E/9SX/9PX
  - Finds values through the UPS's HID report descriptor, so it adapts to each model
  - Also worth trying for Eaton OEM units (Dell, HP, IBM) that report a different vendor ID

- **`generic`**: Force Generic HID Protocol
  - Universal fallback for unknown UPS brands
  - Basic 5-sensor support with intelligent detection
  - Limited beeper/testing functionality

**When to use manual selection:**
- Testing different protocols on the same device
- Troubleshooting protocol detection issues
- Using non-standard USB vendor/product IDs
- Forcing generic protocol for maximum compatibility

### APC UPS Notes

APC uses the shared HID parser/data-point layer with NUT's `apc-hid` usage paths.

- **Device strings:** manufacturer, product and serial are read using the USB device
  descriptor's string indices. Product strings are split into model, firmware and USB
  firmware: `Back-UPS ES 700G FW:871.O2 .I USB FW:O2` produces model `Back-UPS ES 700G`,
  firmware `871.O2 .I` and auxiliary firmware `O2`.
- **No fabricated measurements:** missing output voltage/frequency remain unknown.
  HID runtime/remaining-time values are converted from seconds to the existing minute
  sensor units; battery voltage respects the descriptor scaling (including 24 V models).
- **Online/on-battery and overload:** authoritative reported flags take precedence.
  Replacement and status flags are cleared each reading and on reconnect.
- **Controls:** beeper enable/disable/mute, battery tests and panel tests require a
  supported Feature field and successful read-modify-write. Missing/read-only controls
  fail explicitly. Incomplete descriptors are read-only to avoid overwriting unparsed
  neighboring fields. Beeper test and delay-setting writes are intentionally unsupported.
- **Countdowns:** `ups_timer_*` sensors read real countdowns; they are not stored delays.
- **APC product ID 0x0002 quirk:** the NUT fix widens misdeclared input/nominal voltage
  ranges when reports 0x30/0x31/0x33 require it, without changing other vendors.

The donor reports hardware validation on Back-UPS BX2200MI (reported measurements,
battery transition and beeper enable/disable). The BX has no output voltage/frequency
or panel test. This port validates the real parser/protocol with fake descriptors and a
generated simulation descriptor; **no hardware testing was performed here**.

For diagnostics, use `ups_hid.apc_hid: DEBUG` for mapped values or `VERBOSE` for all
paths. Review and redact identifying device strings before sharing logs.

### Eaton UPS Notes

Eaton models place the same data in different HID reports. The Eaton protocol reads the
UPS's HID report descriptor at startup and looks each value up by its usage path, using
the paths and model quirks of NUT's `mge-hid` driver. A model works without code changes
as long as it uses these paths.

Descriptor-driven protocols use the shared `HidDataPoints` layer: each report is cached
for one poll, fields are scaled to SI units, and supported Feature controls use
read-modify-write to preserve neighboring fields. Successful writes invalidate the cache;
missing, read-only, out-of-range or truncated controls fail rather than report success.

- **Missing sensors are normal.** Offline models (Ellipse, 3S, Protection Station) do not
  measure input or output voltage; those sensors remain unknown. Online/on-battery and
  overload prefer the UPS's reported flags, with legacy inference only when unavailable.
- **Beeper and battery test** buttons work when the model exposes those controls; otherwise
  the log says the action is not supported. Beeper test and UPS (panel) test are not available.
- **Delay settings (`number` entities) are not supported.** Eaton UPSes have no stored
  shutdown/start delay over USB: writing `UPS.PowerSummary.DelayBeforeShutdown` starts a real
  countdown that switches the load off. The `ups_timer_*` sensors show running countdowns.
- **Firmware 2.02 units** (e.g. 9PX, 9SX) have a reduced and a full report descriptor; the
  full one is used, as in NUT.

To check what your UPS provides, set `ups_hid.eaton: DEBUG`. At detection, the log lists which
HID path feeds each value. For a full listing of every path (same format as NUT
`usbhid-ups -DD`), set the logger level to `VERBOSE`. Review and redact identifying device strings before sharing diagnostic logs.

### Performance Tuning

```yaml
ups_hid:
  id: ups_monitor
  update_interval: 10s           # Faster polling (minimum 5s recommended)
  protocol_timeout: 5s           # Faster timeout for responsive networks
  
# Individual sensor update intervals are controlled by the component
```

### Simulation Mode

For testing without physical UPS:

```yaml
ups_hid:
  id: ups_monitor
  simulation_mode: true          # Enables realistic simulated data
  update_interval: 5s            # Faster updates to see simulation changes
  
logger:
  level: DEBUG                   # See simulation data changes
```

Simulation emulates an APC Back-UPS ES with a generated descriptor and matching Feature
reports, not hard-coded protocol assumptions. Mains fails for the last 30 seconds of every
5 minutes. Beeper/battery/panel controls update reports, while unsupported requests fail.
The existing manufacturer/model/serial/firmware fixture strings and public sensor units
are retained; missing output voltage and frequency stay unknown.

## Troubleshooting

### Common Issues

#### 1. No UPS devices found
- Verify USB cable connection (UPS ↔ ESP32-S3)
- Ensure UPS is powered on and USB monitoring enabled
- Try different USB cable

#### 2. Protocol detection failed
- Check if your UPS model is supported (see device compatibility table)
- Enable debug logging: `logger: level: DEBUG`
- Try manual protocol: `protocol: generic`

#### 3. USB communication errors
- Increase timeout: `protocol_timeout: 15s`
- Restart ESP32-S3 device
- Verify stable power supply

#### 4. Beeper control not working
- Verify UPS model supports write operations (check compatibility table)
- Test during actual power outage for mute functionality
- Some UPS models have hardware beeper disable switches

### Debug Logging

```yaml
logger:
  level: DEBUG
  logs:
    ups_hid: DEBUG
    ups_hid.apc: DEBUG
    ups_hid.cyberpower: DEBUG
```

**Normal Operation**: Protocol detection < 500ms, consistent update intervals
**USB Disconnection**: System automatically recovers, sensors show "unavailable" until reconnected  
**Rate Limiting**: Normal protection behavior, waits 5s between retry attempts


## FAQ

**Q: Can I monitor multiple UPS devices?**  
A: Each ESP32-S3 supports one UPS via USB OTG. Use multiple ESP32-S3 devices for multiple UPS units.

**Q: Does this work with network-attached UPS devices?**  
A: No, this component requires direct USB connection. For network UPS monitoring, use different ESPHome components.

**Q: Can I use other ESP32 variants?**  
A: Only ESP32-S3 supports USB OTG required for direct UPS communication.

**Q: Why doesn't the beeper test make sound?**  
A: UPS beepers only sound during actual alarms. Test button verifies write operations work correctly.

**Q: Do beeper settings persist after restart?**  
A: Yes, beeper settings are stored in UPS NVRAM and persist across reboots.

## Development

Use `simulation_mode: true` for testing without UPS hardware. For custom protocols, inherit from `UpsProtocolBase` and implement required methods.
