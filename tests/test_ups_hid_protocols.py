"""Host tests compiling the real descriptor-driven protocols with fake USB I/O."""

import pathlib
import shutil
import subprocess
import tempfile
import unittest

from test_ups_hid_host import COMPONENT, ROOT, function_body


STUBS = {
    "esphome/core/component.h": """
#pragma once
namespace esphome {
namespace setup_priority { constexpr float DATA = 1; }
class PollingComponent {
 public:
  virtual ~PollingComponent() = default;
  virtual void setup() {}
  virtual void update() {}
  virtual void dump_config() {}
  virtual float get_setup_priority() const { return 0; }
};
}
""",
    "esphome/core/defines.h": "#pragma once\n",
    "esphome/core/helpers.h": "#pragma once\n",
    "esphome/core/log.h": """
#pragma once
template<typename... Args> void host_log(const Args &...) {}
#define ESP_LOGV(...) host_log(__VA_ARGS__)
#define ESP_LOGD(...) host_log(__VA_ARGS__)
#define ESP_LOGI(...) host_log(__VA_ARGS__)
#define ESP_LOGW(...) host_log(__VA_ARGS__)
#define ESP_LOGE(...) host_log(__VA_ARGS__)
""",
    "freertos/FreeRTOS.h": "#pragma once\n#define pdMS_TO_TICKS(x) (x)\n",
    "freertos/task.h": "#pragma once\ninline void vTaskDelay(unsigned) {}\n",
    "esp_err.h": """
#pragma once
using esp_err_t = int;
constexpr int ESP_OK = 0;
constexpr int ESP_FAIL = -1;
constexpr int ESP_ERR_INVALID_STATE = 1;
constexpr int ESP_ERR_NOT_SUPPORTED = 2;
constexpr int ESP_ERR_INVALID_ARG = 3;
constexpr int ESP_ERR_NOT_FOUND = 4;
constexpr int ESP_ERR_INVALID_SIZE = 5;
inline const char *esp_err_to_name(int) { return "host"; }
""",
}

PREAMBLE = r"""
#include <cassert>
#include <cmath>
#include <cstring>
#include <algorithm>
#include "protocol_eaton.h"
using namespace esphome::ups_hid;
namespace esphome { namespace ups_hid {
void UpsHidComponent::setup() {}
void UpsHidComponent::update() {}
void UpsHidComponent::dump_config() {}
void ProtocolFactory::register_protocol_for_vendor(uint16_t, const ProtocolInfo &) {}
class HostComponent : public UpsHidComponent {
 public:
  void install(std::unique_ptr<IUsbTransport> transport) { transport_ = std::move(transport); }
};
}}
class FakeTransport : public IUsbTransport {
 public:
  bool fail_status = false;
  uint8_t flags = 0x0e;
  int reads = 0;
  esp_err_t initialize() override { return ESP_OK; }
  esp_err_t deinitialize() override { return ESP_OK; }
  bool is_connected() const override { return true; }
  uint16_t get_vendor_id() const override { return 0x0463; }
  uint16_t get_product_id() const override { return 1; }
  esp_err_t get_string_descriptor(uint8_t, std::string &) override { return ESP_ERR_NOT_SUPPORTED; }
  std::string get_last_error() const override { return ""; }
  esp_err_t hid_set_report(uint8_t, uint8_t, const uint8_t *, size_t, uint32_t) override {
    return ESP_ERR_NOT_SUPPORTED;
  }
  esp_err_t get_hid_report_descriptor(uint8_t, std::vector<uint8_t> &out) override {
    out = {
      0x05,0x84,0x09,0x04,0xa1,0x01,0x09,0x24,0xa1,0x01,
      0x85,3,0x15,0,0x25,100,0x75,8,0x95,1,0x05,0x85,0x09,0x66,0xb1,2,
      0x05,0x84,0x09,2,0xa1,1,0x85,4,0x15,0,0x25,1,0x75,1,0x95,1,
      0x05,0x85,0x09,0xd0,0xb1,2,0x09,0x45,0xb1,2,
      0x05,0x84,0x09,0x65,0xb1,2,0x05,0x85,0x09,0x4b,0xb1,2,
      0x75,4,0xb1,1,0xc0,0xc0,0xc0
    };
    return ESP_OK;
  }
  esp_err_t hid_get_report(uint8_t, uint8_t id, uint8_t *out, size_t *length, uint32_t) override {
    reads++;
    if ((id != 3 && id != 4) || (id == 4 && fail_status)) return ESP_FAIL;
    if (*length < 2) return ESP_ERR_INVALID_ARG;
    out[0] = id; out[1] = id == 3 ? 80 : flags; *length = 2;
    return ESP_OK;
  }
};
"""

DATA_POINT_FIXTURE = r"""
#include "hid_data_points.h"
class FeatureTransport : public FakeTransport {
 public:
  uint8_t state = 0xa9;
  bool short_report = false, wrong_id = false, read_only = false, malformed = false;
  int writes = 0;
  esp_err_t get_hid_report_descriptor(uint8_t, std::vector<uint8_t> &out) override {
    out = {0x05,0x84,0x09,4,0xa1,1,0x85,8,0x15,0,0x25,2,
           0x75,3,0x95,1,0x09,0x59,0xb1,2,0x25,31,0x75,5,0x09,0x35,0xb1,2,0xc0};
    if (read_only) { out[18] = 0x81; out[26] = 0x81; }
    if (malformed) { out.push_back(0x27); out.push_back(1); }
    return ESP_OK;
  }
  esp_err_t hid_get_report(uint8_t, uint8_t id, uint8_t *out, size_t *length, uint32_t) override {
    reads++;
    if (id != 8 || *length < 2) return ESP_FAIL;
    out[0] = wrong_id ? 9 : 8; out[1] = state; *length = short_report ? 1 : 2;
    return ESP_OK;
  }
  esp_err_t hid_set_report(uint8_t type, uint8_t id, const uint8_t *out, size_t length, uint32_t) override {
    assert(type == HID_REPORT_TYPE_FEATURE && id == 8 && length == 2 && out[0] == 8);
    writes++; state = out[1]; return ESP_OK;
  }
};
"""

APC_FIXTURE = r"""
#include "protocol_apc.h"
#include "transport_simulation.h"
class ApcTransport : public FakeTransport {
 public:
  uint16_t get_vendor_id() const override { return 0x051d; }
  uint16_t get_product_id() const override { return 2; }
  uint8_t get_device_string_index(UsbDeviceString which) const override {
    return 7 + static_cast<uint8_t>(which);
  }
  esp_err_t get_string_descriptor(uint8_t index, std::string &out) override {
    if (index == 7) out = " APC ";
    else if (index == 8) out = "Test UPS FW:123 USB FW:abc";
    else if (index == 9) out = "serial";
    else return ESP_FAIL;
    return ESP_OK;
  }
  esp_err_t get_hid_report_descriptor(uint8_t index, std::vector<uint8_t> &out) override {
    FakeTransport::get_hid_report_descriptor(index,out);
    out.pop_back();
    const uint8_t extra[] = {
      0x05,0x84,0x09,0x12,0xa1,1,
      0x85,0x26,0x15,0,0x27,0xff,0xff,0,0,0x75,16,0x95,1,
      0x67,0x21,0xd1,0xf0,0,0x55,5,0x09,0x30,0xb1,2,
      0x85,0x0c,0x67,0x01,0x10,0,0,0x55,0,0x05,0x85,0x09,0x68,0xb1,2,0xc0,
      0x05,0x84,0x09,0x1a,0xa1,1,0x67,0x21,0xd1,0xf0,0,0x55,7,
      0x85,0x30,0x25,127,0x75,8,0x09,0x40,0xb1,2,
      0x85,0x31,0x75,16,0x09,0x30,0xb1,2,
      0x85,0x33,0x26,0xff,0,0x75,8,0x09,0x54,0xb1,2,0xc0,0xc0
    };
    out.insert(out.end(),std::begin(extra),std::end(extra));
    return ESP_OK;
  }
  esp_err_t hid_get_report(uint8_t type, uint8_t id, uint8_t *out, size_t *length, uint32_t timeout) override {
    if (id == 0x30 || id == 0x31 || id == 0x33 || id == 0x26 || id == 0x0c) {
      const size_t needed = id == 0x30 || id == 0x33 ? 2 : 3;
      if (*length < needed) return ESP_FAIL;
      const unsigned value = id == 0x26 ? 2720 : id == 0x0c ? 3600 : id == 0x33 ? 250 : 230;
      out[0] = id; out[1] = value & 255;
      if (needed == 3) out[2] = value >> 8;
      *length = needed; return ESP_OK;
    }
    return FakeTransport::hid_get_report(type,id,out,length,timeout);
  }
};
"""


@unittest.skipUnless(shutil.which("g++"), "host C++ compiler required")
class DescriptorProtocolTests(unittest.TestCase):
    def run_protocol(self, assertions, extra_sources=(), extra_includes=""):
        source = (COMPONENT / "ups_hid.cpp").read_text()
        wrappers = "\n".join(
            function_body(source, f"{result} UpsHidComponent::{name}(")
            for result, name in (
                ("esp_err_t", "hid_get_report"), ("esp_err_t", "hid_set_report"),
                ("esp_err_t", "get_string_descriptor"),
                ("esp_err_t", "get_hid_report_descriptor"),
                ("bool", "is_connected"), ("uint16_t", "get_vendor_id"),
                ("uint16_t", "get_product_id"), ("uint16_t", "get_device_release"),
                ("uint8_t", "get_device_string_index"),
            )
        )
        program = PREAMBLE + extra_includes
        program += "\nnamespace esphome { namespace ups_hid {\n" + wrappers + "\n}}\n"
        program += "int main() {\n" + assertions + "\n}\n"
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            path = pathlib.Path(directory)
            for name, content in STUBS.items():
                stub = path / name
                stub.parent.mkdir(parents=True, exist_ok=True)
                stub.write_text(content)
            cpp, exe = path / "protocol.cpp", path / "protocol"
            cpp.write_text(program)
            sources = ["protocol_eaton.cpp", "hid_report_descriptor.cpp", *extra_sources]
            if (COMPONENT / "hid_data_points.cpp").exists():
                sources.append("hid_data_points.cpp")
            subprocess.run(
                ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                 "-Wno-unused-parameter", "-I", str(path), "-I", str(COMPONENT),
                 str(cpp), *(str(COMPONENT / name) for name in sources), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True, timeout=5)

    def test_eaton_descriptor_flags_cache_and_failed_status_reset(self):
        self.run_protocol(r"""
HostComponent component;
auto transport = std::make_unique<FakeTransport>();
auto *fake = transport.get();
component.install(std::move(transport));
EatonHidProtocol protocol(&component);
assert(protocol.detect() && protocol.initialize());
UpsData data;
fake->reads = 0;
assert(protocol.read_data(data));
assert(fake->reads == 2);
assert(data.battery.level == 80 && data.battery.needs_replacement);
assert(data.power.on_battery_reported && data.power.on_battery);
assert(data.power.overload_reported && data.power.overload);
assert(std::isnan(data.power.input_voltage));
assert(std::isnan(data.power.frequency));
assert(!protocol.set_shutdown_delay(30));
assert(!protocol.beeper_test());
fake->fail_status = true;
assert(protocol.read_data(data));
assert(!data.battery.needs_replacement);
assert(!data.power.overload_reported && !data.power.on_battery_reported);
fake->fail_status = false;
fake->flags = 1;
assert(protocol.read_data(data));
assert(data.power.on_battery_reported && !data.power.on_battery);
assert(!data.power.overload && !data.battery.needs_replacement);
""")

    @unittest.skipUnless((COMPONENT / "hid_data_points.cpp").exists(), "shared layer required")
    def test_shared_cache_read_modify_write_and_control_failures(self):
        self.run_protocol(r"""
HostComponent component;
auto transport = std::make_unique<FeatureTransport>();
auto *fake = transport.get();
component.install(std::move(transport));
const HidPathDefinition paths[] = {
  {0,"beeper",2,{0x00840004,0x00840059}},
  {1,"load",2,{0x00840004,0x00840035}}
};
HidDataPoints points(&component,"test",paths,2,2);
assert(points.load(0) == ESP_OK);
assert(points.can_write(0) && points.can_write(1));
int64_t value;
assert(points.read_raw(0,value) && value == 1);
assert(points.read_raw(1,value) && value == 21 && fake->reads == 1);
assert(points.write_value(0,2,"beeper") && fake->writes == 1 && fake->state == 0xaa);
assert(points.read_raw(0,value) && value == 2 && fake->reads == 3);
assert(!points.write_value(0,3,"unsupported value") && fake->writes == 1);
assert(!points.has(250) && !points.write_value(250,1,"absent"));
fake->short_report = true;
assert(!points.write_value(0,1,"short") && fake->writes == 1);
points.begin_poll();
assert(!points.read_raw(0,value));
fake->short_report = false; fake->wrong_id = true;
points.begin_poll();
assert(!points.read_raw(0,value));
assert(!points.write_value(0,1,"wrong ID") && fake->writes == 1);
fake->wrong_id = false; fake->read_only = true;
assert(points.load(0) == ESP_OK);
assert(!points.write_value(0,1,"read only") && fake->writes == 1);
assert(!points.can_write(0));
fake->read_only = false; fake->malformed = true;
assert(points.load(0) == ESP_OK);
assert(points.read_raw(0,value) && value == 2);
assert(!points.can_write(0));
assert(!points.write_value(0,1,"incomplete descriptor") && fake->writes == 1);
""", extra_includes=DATA_POINT_FIXTURE)

    @unittest.skipUnless("HidDataPoints" in (COMPONENT / "protocol_apc.h").read_text(),
                         "descriptor APC protocol required")
    def test_apc_voltage_quirk_device_strings_flags_and_missing_controls(self):
        self.run_protocol(r"""
HostComponent component;
auto transport = std::make_unique<ApcTransport>();
auto *fake = transport.get();
component.install(std::move(transport));
ApcHidProtocol protocol(&component);
assert(protocol.detect() && protocol.initialize());
UpsData data;
assert(protocol.read_data(data));
assert(data.device.manufacturer == "APC" && data.device.model == "Test UPS");
assert(data.device.serial_number == "serial" && data.device.firmware_version == "123");
assert(data.device.firmware_aux == "abc");
assert(data.power.input_voltage == 230 && data.power.input_voltage_nominal == 230);
assert(std::abs(data.battery.voltage - 27.2f) < 0.01f);
assert(data.battery.runtime_minutes == 60);
assert(data.power.on_battery_reported && data.power.on_battery);
assert(data.battery.needs_replacement && data.power.overload);
assert(std::isnan(data.power.output_voltage) && std::isnan(data.power.frequency));
assert(!data.device.capabilities.supports_ups_test);
assert(!data.device.capabilities.supports_beeper_control);
assert(!protocol.start_ups_test() && !protocol.beeper_enable() && !protocol.beeper_test());
assert(!protocol.set_shutdown_delay(30) && !protocol.set_start_delay(30));
fake->fail_status = true;
assert(protocol.read_data(data));
assert(!data.power.on_battery_reported && !data.power.overload_reported);
assert(!data.battery.needs_replacement && data.power.status == "Unknown");
""", extra_sources=("protocol_apc.cpp", "transport_simulation.cpp"), extra_includes=APC_FIXTURE)

    @unittest.skipUnless("HidDataPoints" in (COMPONENT / "protocol_apc.h").read_text(),
                         "descriptor APC protocol required")
    def test_simulation_descriptor_protocol_units_controls_and_transport_bounds(self):
        self.run_protocol(r"""
HostComponent component;
auto transport = std::make_unique<SimulatedTransport>();
auto *sim = transport.get();
assert(sim->initialize() == ESP_OK);
component.install(std::move(transport));
ApcHidProtocol protocol(&component);
assert(protocol.detect() && protocol.initialize());
UpsData data;
assert(protocol.read_data(data));
assert(data.battery.level >= 85 && data.battery.level <= 86);
assert(data.battery.runtime_minutes >= 51 && data.battery.runtime_minutes <= 52);
assert(std::abs(data.battery.voltage - 27.2f) < 0.01f);
assert(data.battery.voltage_nominal == 24);
assert(data.battery.runtime_low == 2);
assert(data.device.model == "Back-UPS ES 700" && data.device.firmware_version == "866.L4.I");
std::string legacy;
assert(sim->get_string_descriptor(4,legacy) == ESP_OK && legacy == "866.L4.I");
assert(data.battery.type == "PbAc");
assert(data.power.on_battery_reported && !data.power.on_battery);
assert(std::isnan(data.power.output_voltage) && std::isnan(data.power.frequency));
assert(data.device.capabilities.supports_beeper_control && data.device.capabilities.supports_ups_test);
assert(protocol.beeper_disable() && protocol.read_data(data));
assert(data.config.beeper_status == "disabled");
assert(protocol.beeper_enable() && protocol.read_data(data));
assert(data.config.beeper_status == "enabled");
assert(protocol.start_battery_test_quick() && protocol.read_data(data));
assert(data.test.ups_test_result == test::RESULT_IN_PROGRESS);
assert(protocol.stop_battery_test() && protocol.read_data(data));
assert(data.test.ups_test_result == test::RESULT_ABORTED);
assert(protocol.start_ups_test() && protocol.stop_ups_test());
assert(!protocol.beeper_test() && !protocol.set_shutdown_delay(30));
uint8_t report[] = {0xff,0};
size_t length = sizeof(report);
assert(sim->hid_get_report(HID_REPORT_TYPE_FEATURE,0xff,report,&length) != ESP_OK);
assert(sim->hid_set_report(HID_REPORT_TYPE_FEATURE,0xff,report,sizeof(report)) != ESP_OK);
assert(sim->hid_get_report(HID_REPORT_TYPE_INPUT,0x0c,report,&length) == ESP_ERR_NOT_SUPPORTED);
assert(sim->hid_get_report(HID_REPORT_TYPE_FEATURE,0x0c,report,nullptr) == ESP_ERR_INVALID_ARG);
length = 1;
assert(sim->hid_get_report(HID_REPORT_TYPE_FEATURE,0x0c,report,&length) == ESP_OK && length == 1);
assert(sim->hid_set_report(HID_REPORT_TYPE_FEATURE,0x0c,report,1) != ESP_OK);
report[0] = 0x18; report[1] = 4;
assert(sim->hid_set_report(HID_REPORT_TYPE_FEATURE,0x18,report,2) == ESP_ERR_INVALID_ARG);
""", extra_sources=("protocol_apc.cpp", "transport_simulation.cpp"), extra_includes=APC_FIXTURE)


if __name__ == "__main__":
    unittest.main()
