"""Host regression tests: python3 -m unittest discover -s tests -p test_beeper_host.py.

Compile production headers, switch/button sources and selected component methods
against minimal ESPHome stubs. No ESPHome installation or hardware is required.
"""

from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "components" / "ups_hid"


def method(source, signature):
    """Copy a complete production method without replacing its implementation."""
    start = source.index(signature)
    opening = source.index("{", start)
    depth = 1
    end = opening + 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[start:end]


STUBS = {
    "esp_err.h": "#pragma once\nusing esp_err_t = int;\n#define ESP_ERR_NOT_SUPPORTED 0x106\n",
    "esphome/core/defines.h": "#pragma once\n",
    "esphome/core/helpers.h": "#pragma once\n#include <cmath>\n",
    "esphome/core/component.h": r"""
#pragma once
#include <cstdint>
namespace esphome {
namespace setup_priority { constexpr float DATA = 600; }
inline uint32_t millis() { return 100; }
class Component {
 public:
  virtual ~Component() = default;
  virtual void setup() {}
  virtual void dump_config() {}
  virtual float get_setup_priority() const { return 0; }
  void mark_failed() {}
};
class PollingComponent : public Component {
 public:
  virtual void update() {}
};
}
""",
    "esphome/core/log.h": r"""
#pragma once
#include <string>
#include <vector>
inline std::vector<std::string> host_logs;
#define ESP_LOGW(tag, format, ...) host_logs.emplace_back(format)
#define ESP_LOGI(tag, format, ...) host_logs.emplace_back(format)
#define ESP_LOGD(tag, format, ...) host_logs.emplace_back(format)
#define ESP_LOGE(tag, format, ...) host_logs.emplace_back(format)
#define ESP_LOGV(tag, format, ...) host_logs.emplace_back(format)
#define ESP_LOGCONFIG(...) ((void)0)
#define LOG_SWITCH(...) ((void)0)
""",
    "esphome/components/switch/switch.h": r"""
#pragma once
#include <optional>
#include <functional>
namespace esphome { namespace switch_ {
class Switch {
 public:
  bool state = false;
  std::optional<bool> restored = true;
  std::function<void()> callback;
  std::optional<bool> get_initial_state_with_restore_mode() { return restored; }
  void publish_state(bool value) { state = value; if (callback) callback(); }
 protected:
  virtual void write_state(bool) = 0;
};
}}
""",
    "esphome/components/button/button.h": r"""
#pragma once
namespace esphome { namespace button {
class Button {
 public:
  void press() { press_action(); }
 protected:
  virtual void press_action() = 0;
};
}}
""",
}


HARNESS = r"""
#include <cassert>
#include <cmath>
#include <string>
#include "ups_hid.h"
#include "constants_ups.h"
#include "control_switch.h"
#include "control_button.h"
using namespace esphome;
using namespace esphome::ups_hid;

class Transport : public IUsbTransport {
 public:
  bool connected = true;
  uint32_t generation = 1;
  esp_err_t initialize() override { return 0; }
  esp_err_t deinitialize() override { return 0; }
  bool is_connected() const override { return connected; }
  uint32_t get_connection_id() const override { return generation; }
  uint16_t get_vendor_id() const override { return 0; }
  uint16_t get_product_id() const override { return 0; }
  std::string get_last_error() const override { return ""; }
  esp_err_t get_string_descriptor(uint8_t, std::string&) override { return 0; }
  esp_err_t hid_get_report(uint8_t, uint8_t, uint8_t*, size_t*, uint32_t) override { return 0; }
  esp_err_t hid_set_report(uint8_t, uint8_t, const uint8_t*, size_t, uint32_t) override { return 0; }
};

class Protocol : public UpsProtocolBase {
 public:
  explicit Protocol(UpsHidComponent* p) : UpsProtocolBase(p) {}
  int writes = 0;
  bool ok = true;
  bool read_ok = true;
  bool last_enabled = true;
  std::string actual = "enabled";
  bool detect() override { return true; }
  bool initialize() override { return true; }
  bool read_data(UpsData& data) override {
    data.config.beeper_status = actual;
    return read_ok;
  }
  DeviceInfo::DetectedProtocol get_protocol_type() const override { return DeviceInfo::PROTOCOL_APC_HID; }
  std::string get_protocol_name() const override { return "host"; }
  bool beeper_enable() override { ++writes; last_enabled = true; return ok; }
  bool beeper_disable() override { ++writes; last_enabled = false; return ok; }
};

class Host : public UpsHidComponent {
 public:
  Transport* transport;
  Protocol* protocol;
  Host() {
    transport = new Transport;
    transport_.reset(transport);
    attach();
  }
  void attach() {
    protocol = new Protocol(this);
    active_protocol_.reset(protocol);
    protocol_connection_id_ = transport->generation;
  }
  void poll() { update(); }
};

#ifdef USE_SWITCH
class Beeper : public UpsBeeperSwitch {
 public:
  using UpsBeeperSwitch::write_state;
};
#endif

namespace esphome { namespace ups_hid {
void UpsHidComponent::setup() {}
void UpsHidComponent::dump_config() {}
bool UpsHidComponent::detect_protocol() { static_cast<Host*>(this)->attach(); return true; }
void UpsHidComponent::update_sensors() {}
void UpsHidComponent::check_and_update_timers() {}
void UpsHidComponent::set_fast_polling_mode(bool enabled) { fast_polling_mode_ = enabled; }
// PRODUCTION_METHODS
}}

class NutServerComponent {
 public:
  UpsHidComponent* ups_hid_;
  bool execute_command(const std::string &command);
};
// NUT_METHOD

bool logged(const std::string& text) {
  for (const auto& log : host_logs) if (log.find(text) != std::string::npos) return true;
  return false;
}

int main(int argc, char** argv) {
  assert(argc == 2);
  std::string scenario = argv[1];
  Host host;
  NutServerComponent nut{&host};
#ifdef USE_SWITCH
  Beeper sw;
  sw.set_parent(&host);
  host.set_beeper_switch(&sw);
  sw.callback = [&] { host.get_ups_data(); };  // Publishing must not hold the data mutex.
  if (scenario == "restore") {
    sw.setup();
    assert(sw.has_wanted() && sw.state && host.protocol->writes == 0);
    sw.restored = false;
    sw.setup();
    host.poll();
    assert(host.protocol->writes == 1 && !host.protocol->last_enabled);
    assert(logged("awaiting UPS readback"));
    host.poll();  // A successful write is not readback confirmation.
    assert(host.protocol->writes == 2 && logged("still differs"));
    host.protocol->actual = "disabled";
    host.poll();
    assert(host.protocol->writes == 2 && logged("readback confirms"));
    host.transport->connected = false;
    host.poll();
    host.transport->connected = true;
    host.poll();
    assert(!sw.state && host.protocol->writes == 1);
    ++host.transport->generation;  // Reconnect entirely between polls.
    host.poll();
    assert(!sw.state && host.protocol->writes == 1);
  } else if (scenario == "disabled") {
    sw.restored = std::nullopt;
    sw.setup();
    for (const auto* value : {"unknown", "muted", "mute", ""}) {
      host.protocol->actual = value;
      host.poll();
      assert(!sw.has_wanted() && host.protocol->writes == 0);
    }
    host.protocol->actual = "disable";  // Existing CyberPower readback spelling.
    host.poll();
    assert(sw.has_wanted() && !sw.state && host.protocol->writes == 0);
    host.protocol->actual = "enabled";
    host.poll();
    assert(host.protocol->writes == 1 && !host.protocol->last_enabled);
    for (const auto* value : {"unknown", "muted", "mute", ""}) {
      host.protocol->actual = value;
      host.poll();
      assert(host.protocol->writes == 1);
    }
  } else if (scenario == "failed") {
    sw.restored = false;
    sw.setup();
    host.protocol->ok = false;
    host.poll();
    assert(!sw.state && host.protocol->writes == 1 && logged("command failed"));
    host.poll();
    assert(host.protocol->writes == 2);
    host.protocol->read_ok = false;
    host.poll();
    assert(host.protocol->writes == 2);  // Never enforce a failed poll's partial data.
    host.protocol->read_ok = true;
    host.protocol->ok = true;
    host.poll();
    assert(host.protocol->writes == 3 && logged("awaiting UPS readback"));
    host.protocol->actual = "disabled";
    host.poll();
    assert(host.protocol->writes == 3 && logged("readback confirms"));
  } else if (scenario == "controls") {
    sw.setup();
    host.transport->connected = false;  // Protocol is still present until next poll.
    sw.write_state(false);
    assert(!sw.state && host.protocol->writes == 0 && logged("not applied"));
    UpsHidButton button;
    button.set_ups_hid_parent(&host);
    button.set_beeper_action(beeper::ACTION_ENABLE);
    button.press();
    assert(sw.state && host.protocol->writes == 0);
    assert(!nut.execute_command("beeper.disable") && !sw.state);
    host.poll();  // No protocol remaining.
    assert(!nut.execute_command("beeper.enable") && sw.state);
    host.transport->connected = true;
    host.poll();
    host.protocol->ok = false;
    assert(!nut.execute_command("beeper.disable") && !sw.state);
    host.protocol->ok = true;
    button.press();
    assert(sw.state && host.protocol->last_enabled);
    host.protocol->actual = "enabled";
    int writes = host.protocol->writes;
    host.poll();
    assert(host.protocol->writes == writes);
    Beeper orphan;
    orphan.write_state(false);
    assert(orphan.has_wanted() && !orphan.state && logged("no parent"));
  } else if (scenario == "unconfigured") {
    host.set_beeper_switch(nullptr);
    host.poll();
    assert(host.protocol->writes == 0);
    assert(nut.execute_command("beeper.disable") && host.protocol->writes == 1);
    host.poll();
    assert(host.protocol->writes == 1);
  } else { assert(false); }
#else
  assert(scenario == "unconfigured");
  host.poll();
  assert(host.protocol->writes == 0);
  assert(nut.execute_command("beeper.disable") && host.protocol->writes == 1);
  host.poll();
  assert(host.protocol->writes == 1);
#endif
}
"""


class BeeperHostTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("g++"):
            raise RuntimeError("g++ is required for the beeper host regressions")
        cls.build = ROOT / "tests" / ".beeper-host-build"
        cls.build.mkdir(exist_ok=False)
        cls.addClassCleanup(shutil.rmtree, cls.build)
        for name, contents in STUBS.items():
            path = cls.build / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents)
        source = (COMPONENT / "ups_hid.cpp").read_text()
        names = [
            "void UpsHidComponent::update()",
            "void UpsHidComponent::reset_protocol()",
            "bool UpsHidComponent::read_ups_data()",
            "bool UpsHidComponent::is_connected()",
            "bool UpsHidComponent::beeper_enable()",
            "bool UpsHidComponent::beeper_disable()",
            "bool UpsHidComponent::set_beeper_enabled(",
            "bool UpsHidComponent::beeper_mute()",
            "bool UpsHidComponent::beeper_test()",
            "bool UpsHidComponent::start_battery_test_quick()",
            "bool UpsHidComponent::start_battery_test_deep()",
            "bool UpsHidComponent::stop_battery_test()",
            "bool UpsHidComponent::start_ups_test()",
            "bool UpsHidComponent::stop_ups_test()",
        ]
        methods = "\n".join(method(source, name) for name in names)
        methods += "\n#ifdef USE_SWITCH\n"
        methods += method(source, "void UpsHidComponent::keep_beeper_setting()")
        methods += "\n#endif\n"
        component_header = (COMPONENT / "ups_hid.h").read_text()
        if "publish_unknown_states" in component_header:
            methods += "\nvoid UpsHidComponent::publish_unknown_states(const char *) {}\n"
        nut = (ROOT / "components" / "nut_server" / "nut_server.cpp").read_text()
        harness = HARNESS.replace("// PRODUCTION_METHODS", methods).replace(
            "// NUT_METHOD", method(nut, "bool NutServerComponent::execute_command(")
        )
        (cls.build / "host.cpp").write_text(harness)
        for enabled in (True, False):
            command = [
                "g++", "-std=c++17", "-pthread", "-include", "cmath",
                "-I", str(cls.build), "-I", str(COMPONENT),
                str(cls.build / "host.cpp"),
                str(COMPONENT / "control_switch.cpp"),
                str(COMPONENT / "control_button.cpp"),
                "-o", str(cls.build / ("switch" if enabled else "no-switch")),
            ]
            if enabled:
                command[1:1] = ["-DUSE_SWITCH", "-DUSE_BUTTON"]
            result = subprocess.run(command, capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(result.stdout + result.stderr)

    def run_scenario(self, scenario, binary="switch"):
        result = subprocess.run(
            [str(self.build / binary), scenario], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_restoration_confirmation_and_reconnect(self):
        self.run_scenario("restore")

    def test_disabled_adopts_valid_readback_and_ignores_muted_unknown(self):
        self.run_scenario("disabled")

    def test_failed_writes_retry_without_claiming_application(self):
        self.run_scenario("failed")

    def test_switch_buttons_and_nut_coordinate_detached_and_failed_writes(self):
        self.run_scenario("controls")

    def test_without_configured_switch_preserves_original_behavior(self):
        self.run_scenario("unconfigured")
        self.run_scenario("unconfigured", "no-switch")


if __name__ == "__main__":
    unittest.main()
