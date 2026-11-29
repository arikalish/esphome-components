"""Authorization regressions using the actual header and production dispatch.

Run with pytest or `python3 -m unittest discover -s tests -p test_nut_anonymous_read.py`.
Host tests stub ESPHome lifecycle, response transport and UPS handlers, not the
authorization gate or credential flow. Real schema tests require ESPHome.
"""

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import unittest
import uuid


ROOT = Path(__file__).resolve().parent.parent


def method(source, name):
    start = source.index(name)
    start = source.rfind("\n", 0, start) + 1
    return source[start:source.index("\n}", start) + 2]


COMPONENT_STUB = """
#pragma once
using TaskHandle_t = void *;
namespace esphome {
namespace setup_priority { constexpr float AFTER_CONNECTION = 0; }
class Component {
 public:
  virtual ~Component() = default;
  virtual void setup() {}
  virtual void loop() {}
  virtual void dump_config() {}
  virtual float get_setup_priority() const { return 0; }
};
}
"""


PRELUDE = r"""
#include <algorithm>
#include <cassert>
#include <cctype>
#include <sstream>
#include "components/nut_server/nut_server.h"
using namespace esphome::nut_server;
static std::string response;
static int reads = 0, controls = 0;
NutServerComponent::NutServerComponent() {}
NutServerComponent::~NutServerComponent() {}
void NutServerComponent::setup() {}
void NutServerComponent::loop() {}
void NutServerComponent::dump_config() {}
std::string NutServerComponent::get_ups_name() { return ups_name_; }
bool NutServerComponent::send_response(NutClient &, const std::string &value) {
  response = value;
  return true;
}
void NutServerComponent::disconnect_client(NutClient &client) { client.reset(); }
class TestServer : public NutServerComponent {
 public:
  using NutServerComponent::process_command;
};
"""


CASES = r"""
static const std::vector<std::string> queries = {
  "LIST UPS", "LIST VAR ups", "LIST CMD ups", "LIST CLIENTS", "LIST RW ups",
  "LIST ENUM ups var", "LIST RANGE ups var", "GET VAR ups ups.status"
};
static const std::vector<std::string> privileged = {
  "SET VAR ups var value", "INSTCMD ups beeper.disable", "FSD ups",
  "MASTER ups", "PRIMARY ups", "SLAVE ups", "SECONDARY ups", "UNKNOWN",
  "LIST FUTURE ups", "GET FUTURE ups", "LIST", "GET", "LEGACY"
};
static void request(TestServer &server, NutClient &client, const std::string &command) {
  response.clear();
  server.process_command(client, command);
}
int main(int argc, char **argv) {
  assert(argc == 2);
  std::string name = argv[1];
  TestServer server;
  server.set_username("test-user");
  server.set_password("test-password");
  server.set_ups_name("LEGACY");
  NutClient client;
  client.socket_fd = 7;
  client.state = ClientState::CONNECTED;
  if (name == "default") {
    for (const auto &command : queries) {
      request(server, client, command);
      assert(response == "ERR ACCESS-DENIED\n");
    }
    for (const auto &command : privileged) {
      request(server, client, command);
      assert(response == "ERR ACCESS-DENIED\n");
    }
    assert(reads == 0 && controls == 0 && !client.is_authenticated());
    request(server, client, "VERSION");
    assert(response == "public\n");
  } else if (name == "readonly") {
    server.set_allow_anonymous_read(true);
    for (const auto &command : queries) {
      request(server, client, command);
      assert(response == "read\n" && !client.is_authenticated());
    }
    request(server, client, "gEt vAr ups ups.status");
    assert(response == "read\n");
    for (const auto &command : privileged) {
      request(server, client, command);
      assert(response == "ERR ACCESS-DENIED\n");
    }
    assert(reads == 9 && controls == 0);
    // A configured legacy UPS name must not turn a control verb into a read.
    server.set_ups_name("SET");
    request(server, client, "SET VAR ups var value");
    assert(response == "ERR ACCESS-DENIED\n" && controls == 0);
    server.set_allow_anonymous_read(false);
    request(server, client, queries.front());
    assert(response == "ERR ACCESS-DENIED\n");
  } else if (name == "credentials") {
    server.set_allow_anonymous_read(true);
    request(server, client, "USERNAME test-user");
    request(server, client, "PASSWORD wrong-password");
    assert(response == "ERR ACCESS-DENIED\n" && !client.is_authenticated());
    request(server, client, queries.back());
    assert(response == "read\n" && !client.is_authenticated());
    request(server, client, "INSTCMD ups beeper.disable");
    assert(response == "ERR ACCESS-DENIED\n" && controls == 0);
    request(server, client, "USERNAME test-user");
    request(server, client, "PASSWORD test-password");
    assert(response == "OK\n" && client.is_authenticated());
    for (const auto &command : std::vector<std::string>{
      "SET VAR ups var value", "INSTCMD ups beeper.disable", "FSD ups"}) {
      request(server, client, command);
      assert(response == "control\n");
    }
    assert(controls == 3);
    server.set_allow_anonymous_read(false);
    request(server, client, queries.front());
    assert(response == "read\n");  // Authenticated reads ignore the opt-in.
  } else if (name == "no_password") {
    server.set_password("");
    for (bool enabled : {false, true}) {
      server.set_allow_anonymous_read(enabled);
      request(server, client, queries.front());
      assert(response == "read\n");
      request(server, client, "INSTCMD ups beeper.disable");
      assert(response == "control\n" && !client.is_authenticated());
    }
    assert(controls == 2);  // Preserve the preexisting no-auth configuration.
  } else {
    return 1;
  }
}
"""


class TestNutAnonymousAuthorization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("g++"):
            raise unittest.SkipTest("g++ is required for NUT host tests")
        cls.build = ROOT / "tests" / (".nut-host-build-" + uuid.uuid4().hex)
        core = cls.build / "esphome/core"
        core.mkdir(parents=True)
        cls.addClassCleanup(shutil.rmtree, cls.build)
        (core / "component.h").write_text(COMPONENT_STUB)
        (core / "log.h").write_text(
            "#pragma once\n" + "\n".join(
                f"#define ESP_LOG{level}(tag, ...) ((void)(tag))"
                for level in ("D", "W", "I")
            )
        )
        source = (ROOT / "components/nut_server/nut_server.cpp").read_text()
        methods = "\n".join(method(source, name) for name in (
            "NutServerComponent::process_command(",
            "NutServerComponent::is_readonly_command(",
            "NutServerComponent::authenticate(",
            "NutServerComponent::handle_username(",
            "NutServerComponent::handle_password(",
            "NutServerComponent::handle_login(",
            "NutServerComponent::send_error(",
            "NutServerComponent::split_args(",
        ))
        handlers = {
            "public": ("help", "version", "netver", "starttls", "upsdver", "logout"),
            "read": ("list_ups", "list_var", "list_cmd", "list_clients",
                     "list_rwvar", "list_enum", "list_range", "get_var",
                     "legacy_list_vars"),
            "control": ("set_var", "instcmd", "fsd"),
        }
        stubs = []
        for result, names in handlers.items():
            for name in names:
                declaration = method(source, f"NutServerComponent::handle_{name}(")
                declaration = declaration[:declaration.index("{")]
                # Do not name unused handler arguments in this host stub.
                declaration = declaration.replace("const std::string &args", "const std::string &")
                declaration = declaration.replace("const std::string &ups_name", "const std::string &")
                counter = {"read": "++reads;", "control": "++controls;"}.get(result, "")
                stubs.append(declaration + '{' + counter +
                             f'send_response(client, "{result}\\n");' + '}')
        harness = cls.build / "authorization.cpp"
        harness.write_text(PRELUDE + methods + "\n".join(stubs) + CASES)
        cls.binary = cls.build / ("authorization.exe" if os.name == "nt" else "authorization")
        subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                        "-I", str(cls.build), "-I", str(ROOT),
                        str(harness), "-o", str(cls.binary)], check=True)

    def test_default_denies_anonymous_data_and_control(self):
        subprocess.run([str(self.binary), "default"], check=True)

    def test_opt_in_only_admits_current_readonly_allowlist(self):
        subprocess.run([str(self.binary), "readonly"], check=True)

    def test_anonymous_reads_do_not_grant_control_credentials(self):
        subprocess.run([str(self.binary), "credentials"], check=True)

    def test_empty_password_retains_existing_no_auth_behavior(self):
        subprocess.run([str(self.binary), "no_password"], check=True)


class TestNutAnonymousSchema(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import esphome.config_validation as cv
        except ModuleNotFoundError:
            raise unittest.SkipTest("ESPHome is required for real schema validation")
        cls.cv = cv
        spec = importlib.util.spec_from_file_location(
            "nut_schema", ROOT / "components/nut_server/__init__.py"
        )
        cls.component = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.component)

    def test_omitted_option_denies_anonymous_read_by_default(self):
        config = self.component.CONFIG_SCHEMA({"ups_hid_id": "ups"})
        self.assertIs(config["allow_anonymous_read"], False)

    def test_explicit_boolean_opt_in_and_invalid_value(self):
        config = self.component.CONFIG_SCHEMA(
            {"ups_hid_id": "ups", "allow_anonymous_read": True}
        )
        self.assertIs(config["allow_anonymous_read"], True)
        with self.assertRaises(self.cv.Invalid):
            self.component.CONFIG_SCHEMA(
                {"ups_hid_id": "ups", "allow_anonymous_read": "not-a-boolean"}
            )


if __name__ == "__main__":
    unittest.main()
