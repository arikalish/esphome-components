"""NUT argument and credential regressions using production parsing/dispatch."""

import os
from pathlib import Path
import shutil
import subprocess
import unittest
import uuid


ROOT = Path(__file__).resolve().parent.parent


def method(source, name):
    start = source.rfind("\n", 0, source.index(name)) + 1
    return source[start:source.index("\n}", start) + 2]


PRELUDE = r"""
#include <algorithm>
#include <cassert>
#include <cctype>
#include <sstream>
#include "components/nut_server/nut_server.h"
using namespace esphome::nut_server;
static std::string response;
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
  using NutServerComponent::split_args;
};
static void request(TestServer &server, NutClient &client, const std::string &wire) {
  response.clear();
  server.process_command(client, wire);
}
"""


CASES = r"""
int main(int argc, char **argv) {
  assert(argc == 2);
  std::string name = argv[1];
  TestServer server;
  server.set_username("monuser");
  server.set_password("secret");
  NutClient client;
  client.socket_fd = 7;
  client.state = ClientState::CONNECTED;
  if (name == "equivalent") {
    for (const auto &username : {"monuser", "\"monuser\""}) {
      for (const auto &password : {"secret", "\"secret\""}) {
        client.state = ClientState::CONNECTED;
        request(server, client, std::string("USERNAME ") + username);
        assert(response == "OK\n" && client.temp_username == "monuser");
        request(server, client, std::string("PASSWORD ") + password);
        assert(response == "OK\n" && client.is_authenticated());
        assert(client.username == "monuser");
        assert(client.temp_username.empty() && client.temp_password.empty());
      }
    }
  } else if (name == "quoted_escapes") {
    server.set_username(R"(mon" \ user)");
    server.set_password(R"(sec" \ #= ret)");
    request(server, client, R"(USERNAME "mon\" \\ user")");
    assert(response == "OK\n" && client.temp_username == R"(mon" \ user)");
    request(server, client, R"(PASSWORD "sec\" \\ #= ret")");
    assert(response == "OK\n" && client.is_authenticated());
    assert(client.username == R"(mon" \ user)");
  } else if (name == "unquoted_escapes") {
    server.set_username("mon user");
    server.set_password(R"(sec"ret\path#x=y)");
    request(server, client, R"(USERNAME mon\ user)");
    assert(response == "OK\n" && client.temp_username == "mon user");
    request(server, client, R"(PASSWORD sec\"ret\\path\#x\=y)");
    assert(response == "OK\n" && client.is_authenticated());
    server.set_username("monuser");
    server.set_password("n");
    request(server, client, "USERNAME monuser");
    request(server, client, R"(PASSWORD \n)");
    assert(response == "OK\n" && client.is_authenticated());
  } else if (name == "invalid") {
    for (const auto &args : {"", " \t ", "\"unterminated", "dangling\\",
                            "\"dangling\\", "one two", "\"one\"two"}) {
      for (const auto &verb : {"USERNAME ", "PASSWORD "}) {
        request(server, client, std::string(verb) + args);
        assert(response == "ERR INVALID-ARGUMENT\n");
        assert(!client.is_authenticated() && client.login_attempts == 0);
        assert(client.temp_username.empty() && client.temp_password.empty());
      }
    }
  } else if (name == "invalid_comments") {
    for (char forbidden : {'\r', '\n', '\0'}) {
      for (const std::string verb : {"USERNAME ", "PASSWORD "}) {
        client.reset();
        client.socket_fd = 7;
        client.state = ClientState::CONNECTED;
        if (verb == "PASSWORD ") {
          request(server, client, "USERNAME monuser");
          assert(response == "OK\n");
        }
        std::string args = (verb == "USERNAME " ? "monuser" : "secret");
        args += " # comment";
        args += forbidden;
        args += "tail";
        request(server, client, verb + args);
        assert(response == "ERR INVALID-ARGUMENT\n");
        assert(server.split_args(args).empty());
        assert(!client.is_authenticated() && client.login_attempts == 0);
        assert(client.temp_password.empty());
        assert(client.temp_username == (verb == "PASSWORD " ? "monuser" : ""));
      }
    }
  } else if (name == "syntax") {
    assert((server.split_args(R"(ups "battery charge")") ==
            std::vector<std::string>{"ups", "battery charge"}));
    assert((server.split_args(R"("one"two)") ==
            std::vector<std::string>{"one", "two"}));
    assert((server.split_args(R"(one"two)") ==
            std::vector<std::string>{"one\"two"}));
    assert((server.split_args("monuser # comment") ==
            std::vector<std::string>{"monuser"}));
    assert((server.split_args(R"("hash#value")") ==
            std::vector<std::string>{"hash#value"}));
    assert((server.split_args("one=two") ==
            std::vector<std::string>{"one", "=", "two"}));
    assert((server.split_args("'one two'") ==
            std::vector<std::string>{"'one", "two'"}));
    assert((server.split_args("\"\"") == std::vector<std::string>{""}));
    assert(server.split_args(std::string("secret\0tail", 11)).empty());
    request(server, client, "USERNAME \t \"monuser\"  ");
    assert(response == "OK\n" && client.temp_username == "monuser");
    request(server, client, "PASSWORD \"secret\" # comment");
    assert(response == "OK\n" && client.is_authenticated());
  } else if (name == "denied") {
    for (int attempt = 1; attempt <= MAX_LOGIN_ATTEMPTS; ++attempt) {
      request(server, client, "USERNAME \"monuser\"");
      assert(response == "OK\n");
      request(server, client, "PASSWORD \"wrong\"");
      assert(!client.is_authenticated());
      assert(client.temp_username.empty() && client.temp_password.empty());
      if (attempt < MAX_LOGIN_ATTEMPTS) {
        assert(response == "ERR ACCESS-DENIED\n");
        assert(client.login_attempts == attempt);
      } else {
        assert(client.state == ClientState::DISCONNECTED);
      }
    }
  } else {
    assert(false);
  }
}
"""


class NutCredentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("g++"):
            raise unittest.SkipTest("g++ is required for NUT host tests")
        build = ROOT / "tests" / (".nut-credentials-" + uuid.uuid4().hex)
        core = build / "esphome" / "core"
        core.mkdir(parents=True)
        cls.addClassCleanup(shutil.rmtree, build)
        (core / "component.h").write_text("""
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
""")
        (core / "log.h").write_text(
            "#pragma once\n" + "\n".join(
                f"#define ESP_LOG{level}(tag, ...) ((void)(tag))"
                for level in ("D", "W", "I")
            )
        )
        source = (ROOT / "components" / "nut_server" / "nut_server.cpp").read_text()
        names = ["process_command", "authenticate", "handle_username",
                 "handle_password", "send_error", "split_args"]
        if "bool NutServerComponent::is_readonly_command(" in source:
            names.append("is_readonly_command")
        methods = "\n".join(
            method(source, f"NutServerComponent::{name}(") for name in names
        )
        stubs = []
        for name in ("help", "version", "netver", "starttls", "upsdver", "logout",
                     "login", "list_ups", "list_var", "list_cmd", "list_clients",
                     "list_rwvar", "list_enum", "list_range", "get_var",
                     "legacy_list_vars", "set_var", "instcmd", "fsd"):
            declaration = method(source, f"NutServerComponent::handle_{name}(")
            declaration = declaration[:declaration.index("{")]
            declaration = declaration.replace("const std::string &args", "const std::string &")
            declaration = declaration.replace("const std::string &ups_name", "const std::string &")
            stubs.append(declaration + '{ send_response(client, "other\\n"); }')
        harness = build / "credentials.cpp"
        harness.write_text(PRELUDE + methods + "\n".join(stubs) + CASES)
        cls.binary = build / ("credentials.exe" if os.name == "nt" else "credentials")
        subprocess.run(
            ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
             "-I", str(build), "-I", str(ROOT), str(harness), "-o", str(cls.binary)],
            check=True,
        )

    def run_case(self, name):
        subprocess.run([str(self.binary), name], check=True)

    def test_quoted_and_unquoted_credentials_are_equivalent(self):
        self.run_case("equivalent")

    def test_quoted_quotes_backslashes_and_whitespace(self):
        self.run_case("quoted_escapes")

    def test_unquoted_escapes_are_decoded_once(self):
        self.run_case("unquoted_escapes")

    def test_missing_malformed_and_multiple_arguments_are_rejected(self):
        self.run_case("invalid")

    def test_forbidden_bytes_in_comments_are_rejected_before_authentication(self):
        self.run_case("invalid_comments")

    def test_nut_argument_boundaries_comments_and_empty_values(self):
        self.run_case("syntax")

    def test_wrong_credentials_keep_retry_limit_and_clear_temporary_values(self):
        self.run_case("denied")


if __name__ == "__main__":
    unittest.main()
