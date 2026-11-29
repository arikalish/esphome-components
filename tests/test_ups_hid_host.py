"""Host regressions using the component's publishing code and real data types."""

import pathlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "components" / "ups_hid"


def function_body(source, signature):
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


@unittest.skipUnless(shutil.which("g++"), "host C++ compiler required")
class UpsPublishingTests(unittest.TestCase):
    def run_cpp(self, assertions):
        source = (COMPONENT / "ups_hid.cpp").read_text()
        helpers = "\n".join(
            function_body(source, f"bool {name}(")
            for name in ("ups_online", "ups_on_battery", "ups_charging", "ups_fault")
        )
        methods = [
            "void UpsHidComponent::update_sensors(",
            "void UpsHidComponent::publish_unknown_states(",
        ]
        methods += [
            f"bool UpsHidComponent::{name}("
            for name in (
                "is_online", "is_on_battery", "is_low_battery",
                "is_charging", "has_fault", "is_overloaded",
                "needs_battery_replacement",
            )
        ]
        implementations = "\n".join(function_body(source, name) for name in methods)
        program = r"""
#include <cassert>
#include <functional>
#include <mutex>
#include <unordered_map>
#include <vector>
#include "data_composite.h"
#include "constants_ups.h"
#define USE_SENSOR
#define USE_BINARY_SENSOR
#define USE_TEXT_SENSOR
#define ESP_LOGVV(...) ((void) 0)
template<typename... Args> void host_log(const Args &...) {}
#define ESP_LOGV(...) host_log(__VA_ARGS__)
namespace esphome {
namespace sensor {
struct Sensor {
  float state = NAN;
  bool known = false;
  bool has_state() const { return known; }
  void publish_state(float value) { state = value; known = true; }
};
}
namespace binary_sensor {
struct BinarySensor {
  bool state = false;
  bool known = false;
  void invalidate_state() { known = false; }
  std::function<void()> callback;
  void publish_state(bool value) {
    state = value; known = true;
    if (callback) callback();
  }
};
}
namespace text_sensor {
struct TextSensor {
  std::string state;
  bool known = false;
  bool has_state() const { return known; }
  void publish_state(const std::string &value) { state = value; known = true; }
};
}
namespace ups_hid {
static const char *const TAG = "ups_hid";
class UpsHidComponent {
 public:
  UpsData ups_data_;
  mutable std::mutex data_mutex_;
  std::unordered_map<std::string, sensor::Sensor *> sensors_;
  std::unordered_map<std::string, binary_sensor::BinarySensor *> binary_sensors_;
  std::unordered_map<std::string, text_sensor::TextSensor *> text_sensors_;
  std::vector<void *> delay_numbers_;
  void update_sensors();
  void publish_unknown_states(const char *);
  bool is_online() const;
  bool is_on_battery() const;
  bool is_low_battery() const;
  bool is_charging() const;
  bool has_fault() const;
  bool is_overloaded() const;
  bool needs_battery_replacement() const;
  std::string get_protocol_name() const { return "Test"; }
};
"""
        program += helpers + "\n" + implementations
        program += "\n}}\nusing namespace esphome;\nusing namespace esphome::ups_hid;\n"
        program += "int main() {\n" + assertions + "\n}\n"
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            path = pathlib.Path(directory)
            cpp = path / "publishing.cpp"
            exe = path / "publishing"
            cpp.write_text(program)
            subprocess.run(
                ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                 "-I", str(COMPONENT), str(cpp), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True, timeout=5)

    def test_entities_follow_getters_and_battery_transition(self):
        self.run_cpp(r"""
UpsHidComponent component;
binary_sensor::BinarySensor online, battery, low, charging, fault, overload;
component.binary_sensors_ = {
  {"online", &online}, {"on_battery", &battery}, {"low_battery", &low},
  {"charging", &charging}, {"fault", &fault}, {"overload", &overload}
};
component.ups_data_.power.input_voltage = 230;
component.ups_data_.power.input_transfer_low = 200;
component.ups_data_.battery.level = 50;
component.ups_data_.battery.charge_low = 20;
component.ups_data_.power.load_percent = 99;
component.update_sensors();
assert(online.state && !battery.state && charging.state && overload.state);
assert(online.state == component.is_online());
assert(charging.state == component.is_charging());
assert(overload.state == component.is_overloaded());
component.ups_data_.power.input_voltage = NAN;
component.ups_data_.battery.level = 10;
component.update_sensors();
assert(!online.state && battery.state && low.state && !charging.state);
assert(battery.state == component.is_on_battery());
assert(low.state == component.is_low_battery());
component.ups_data_.power.input_voltage = 180;
component.update_sensors();
assert(fault.state && fault.state == component.has_fault());
component.ups_data_.power.input_voltage = 230;
component.ups_data_.battery.level = 100;
component.ups_data_.power.load_percent = 20;
component.update_sensors();
assert(online.state && !battery.state && !charging.state && !overload.state);
""")

    def test_callback_can_read_getter_without_locking_publisher(self):
        self.run_cpp(r"""
UpsHidComponent component;
binary_sensor::BinarySensor online;
component.binary_sensors_["online"] = &online;
component.ups_data_.power.input_voltage = 230;
bool called = false;
online.callback = [&] { assert(component.is_online()); called = true; };
component.update_sensors();
assert(called);
""")

    def test_missing_measurement_and_disconnect_clear_live_states(self):
        self.run_cpp(r"""
UpsHidComponent component;
sensor::Sensor voltage;
binary_sensor::BinarySensor online;
text_sensor::TextSensor model, status, beeper;
component.sensors_["input_voltage"] = &voltage;
component.binary_sensors_["online"] = &online;
component.text_sensors_ = {
  {"model", &model}, {"status", &status}, {"ups_beeper_status", &beeper}
};
component.ups_data_.power.input_voltage = 230;
component.ups_data_.power.status = "Online";
component.ups_data_.device.model = "Test UPS";
component.ups_data_.config.beeper_status = "Enabled";
component.update_sensors();
assert(voltage.state == 230 && online.known && !beeper.state.empty());
component.ups_data_.power.input_voltage = NAN;
component.update_sensors();
assert(std::isnan(voltage.state));
component.publish_unknown_states("Disconnected");
assert(!online.known && status.state == "Disconnected");
assert(model.state == "Test UPS" && beeper.state.empty());
""")

    def test_replacement_flag_is_published_and_clears_on_next_sample(self):
        self.run_cpp(r"""
UpsHidComponent component;
binary_sensor::BinarySensor replace;
component.binary_sensors_["replace_battery"] = &replace;
component.ups_data_.battery.needs_replacement = true;
component.update_sensors();
assert(replace.state && component.needs_battery_replacement());
component.ups_data_.reset();
component.update_sensors();
assert(!replace.state && !component.needs_battery_replacement());
""")

    def test_authoritative_flags_override_voltage_and_load_and_reset(self):
        self.run_cpp(r"""
UpsHidComponent component;
component.ups_data_.power.input_voltage = 230;
component.ups_data_.power.load_percent = 99;
component.ups_data_.power.on_battery_reported = true;
component.ups_data_.power.on_battery = true;
component.ups_data_.power.overload_reported = true;
component.ups_data_.power.overload = false;
assert(component.is_on_battery() && !component.is_online());
assert(!component.is_overloaded());
component.ups_data_.reset();
assert(!component.is_on_battery() && !component.is_online());
component.ups_data_.power.load_percent = 99;
assert(component.is_overloaded());
""")


@unittest.skipUnless(shutil.which("g++"), "host C++ compiler required")
class HidDescriptorTests(unittest.TestCase):
    def test_parser_paths_bounds_and_units(self):
        program = r"""
#include <cassert>
#include <cmath>
#include <vector>
#include "hid_report_descriptor.h"
#include "constants_hid.h"
using namespace esphome::ups_hid;
int main() {
  const uint8_t descriptor[] = {
    0x05,0x84, 0x09,0x04, 0xa1,0x01,
    0x09,0x1a, 0xa1,0x81, 0x85,0x03,
    0x15,0x00, 0x26,0xff,0x00, 0x75,0x08, 0x95,0x01,
    0x09,0x30, 0xb1,0x02, 0xc0,0xc0
  };
  HidReportDescriptor parser;
  std::vector<HidField> fields;
  assert(parser.parse(descriptor, sizeof(descriptor), [&](const HidField &f){fields.push_back(f);}));
  assert(fields.size() == 1);
  HidField field = fields[0];
  const uint32_t path[] = {0x00840004,0x0084001a,HID_PATH_INDEX_BASE|1,0x00840030};
  assert(field.matches(path,4));
  assert(HidReportDescriptor::path_to_string(field) == "UPS.Input.[1].Voltage");
  assert(parser.report_size(3,HID_REPORT_TYPE_FEATURE) == 2);
  uint8_t report[] = {3,230};
  int64_t value;
  assert(field.extract(report,2,value) && value == 230);
  assert(!field.extract(report,1,value));
  report[0] = 4;
  assert(!field.extract(report,2,value));
  report[0] = 3;
  assert(field.insert(report,2,120) && report[0] == 3 && report[1] == 120);
  field.unit = 0x00f0d121; field.unit_exponent = 6;
  assert(std::abs(field.to_physical(230) - 23.0) < 1e-9);
  assert(field.to_logical(23.0) == 230);
  field.unit = 0; field.unit_exponent = -2;
  assert(std::abs(field.to_physical(230) - 2.3) < 1e-9);
  const uint8_t truncated[] = {0x27,0x01};
  assert(!parser.parse(truncated,sizeof(truncated),[](const HidField &){}));
  const uint8_t oversized[] = {0x75,32,0x97,0xff,0xff,0xff,0xff,0xb1,2};
  assert(!parser.parse(oversized,sizeof(oversized),[](const HidField &){}));
  const uint8_t constant[] = {0x05,0x84,0x09,0x30,0x75,8,0x95,1,0xb1,1};
  size_t named = 0;
  assert(parser.parse(constant,sizeof(constant),[&](const HidField &){named++;}));
  assert(named == 0 && parser.report_size(0,HID_REPORT_TYPE_FEATURE) == 1);
}
"""
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            path = pathlib.Path(directory)
            cpp, exe = path / "descriptor.cpp", path / "descriptor"
            cpp.write_text(program)
            subprocess.run(
                ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                 "-I", str(COMPONENT), str(cpp),
                 str(COMPONENT / "hid_report_descriptor.cpp"), "-o", str(exe)],
                check=True,
            )
            subprocess.run([str(exe)], check=True, timeout=5)


if __name__ == "__main__":
    unittest.main()
