"""Host regression tests for the production NUT transport methods.

Run with pytest or `python3 -m unittest discover -s tests -p test_nut_stream.py`.
Only the selected production methods are compiled, with scripted socket I/O and
command dispatch; this is not a substitute for an ESPHome firmware build.
"""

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
    end = source.index("\n}", start) + 2
    return source[start:end]


HARNESS = r"""
#include <algorithm>
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <deque>
#include <string>
#include <vector>
#define USE_ESP32
#define ESP_LOGW(...) ((void)0)
#define ESP_LOGD(...) ((void)0)
static uint32_t millis() { return 123; }
static std::string input, output;
static std::deque<int> sends;
static int receive_error = EAGAIN;
static int closed = 0, send_calls = 0;
static int recv(int, char *data, size_t size, int) {
  if (input.empty()) { errno = receive_error; return receive_error == 0 ? 0 : -1; }
  size_t count = std::min(size, input.size());
  memcpy(data, input.data(), count);
  input.erase(0, count);
  return static_cast<int>(count);
}
static int send(int, const char *data, size_t size, int) {
  ++send_calls;
  int result = static_cast<int>(size);
  if (!sends.empty()) { result = sends.front(); sends.pop_front(); }
  if (result < 0) { errno = -result; return -1; }
  result = std::min(result, static_cast<int>(size));
  output.append(data, result);
  return result;
}
static int close(int) { ++closed; return 0; }
"""


CLASS = r"""
class NutServerComponent {
 public:
  std::vector<std::string> commands;
  void handle_client(NutClient &client);
  void flush_response(NutClient &client, size_t &bytes_left, size_t &calls_left);
  void disconnect_client(NutClient &client);
  bool send_response(NutClient &client, const std::string &response);
  void handle_logout(NutClient &client);
  void process_command(NutClient &client, const std::string &command) {
    if (command.empty()) return;
    commands.push_back(command);
    if (command == "LOGOUT") handle_logout(client);
    else send_response(client, command + "\n");
  }
};
"""


CASES = r"""
static NutClient connected() {
  NutClient client;
  client.socket_fd = 7;
  client.state = ClientState::CONNECTED;
  return client;
}
int main(int argc, char **argv) {
  assert(argc == 2);
  std::string name = argv[1];
  NutServerComponent server;
  NutClient client = connected();
  if (name == "framing") {
    input = "GET VA";
    server.handle_client(client);
    assert(server.commands.empty() && output.empty());
    input = "R ups battery.charge\r";
    server.handle_client(client);
    assert(server.commands.empty());
    input = "\n\nVERSION\nNETVER\r\npartial";
    server.handle_client(client);
    assert((server.commands == std::vector<std::string>{
      "GET VAR ups battery.charge", "VERSION", "NETVER"}));
    assert(output == "GET VAR ups battery.charge\nVERSION\nNETVER\n");
    assert(client.rx_buffer == "partial");
  } else if (name == "overflow") {
    input = std::string(MAX_COMMAND_LENGTH, 'A') + "\r\n";
    server.handle_client(client);
    assert(server.commands.empty());
    server.handle_client(client);
    assert(client.is_active() && server.commands.size() == 1);
    input = std::string(MAX_COMMAND_LENGTH + 1, 'B') + "\nVERSION\n";
    server.handle_client(client);
    server.handle_client(client);
    assert(!client.is_active() && server.commands.size() == 1);
    assert(client.rx_buffer.empty() && client.tx_buffer.empty() && closed == 1);
    client = connected();
    input = std::string("VERSION\0\nNETVER\n", 16);
    server.handle_client(client);
    assert(!client.is_active() && server.commands.size() == 1);
    client = connected();
    input = std::string(MAX_COMMAND_LENGTH + 1, 'C');
    server.handle_client(client);
    server.handle_client(client);
    assert(!client.is_active());  // No newline is required to enforce the limit.
  } else if (name == "writes") {
    assert(server.send_response(client, "first\n"));
    assert(server.send_response(client, "second\n"));
    sends = {2, -EAGAIN};
    server.handle_client(client);
    assert(output == "fi" && client.is_active());
    assert(client.tx_offset == 2);
    assert(server.send_response(client, "third\n"));
    sends = {-EINTR, 1, 2, 3};
    server.handle_client(client);
    assert(output == "first\nsecond\nthird\n");
    assert(client.tx_buffer.empty() && client.tx_offset == 0);
    assert(server.send_response(client, "pending\n"));
    sends = {-EPIPE};
    server.handle_client(client);
    assert(!client.is_active() && closed == 1);
    client = connected();
    assert(server.send_response(client, "pending\n"));
    sends = {0};
    server.handle_client(client);
    assert(!client.is_active() && closed == 2);
    client = connected();
    receive_error = ECONNRESET;
    server.handle_client(client);
    assert(!client.is_active() && closed == 3);
    client = connected();
    receive_error = 0;
    server.handle_client(client);
    assert(!client.is_active() && closed == 4);
  } else if (name == "budgets") {
    assert(server.send_response(client, std::string(MAX_PENDING_RESPONSE_LENGTH, 'A')));
    server.handle_client(client);
    assert(output.size() == CLIENT_TX_BUDGET);
    assert(client.tx_buffer.size() - client.tx_offset ==
           MAX_PENDING_RESPONSE_LENGTH - CLIENT_TX_BUDGET);
    output.clear();
    sends = std::deque<int>(20, 1);
    send_calls = 0;
    server.handle_client(client);
    assert(send_calls == static_cast<int>(CLIENT_SEND_CALL_BUDGET));
    assert(output.size() == CLIENT_SEND_CALL_BUDGET);
    assert(!server.send_response(client, std::string(MAX_PENDING_RESPONSE_LENGTH, 'B')));
    assert(!client.is_active() && closed == 1);
    client = connected();
    input = std::string(CLIENT_RX_BUDGET + 10, '\n');
    server.handle_client(client);
    assert(input.size() == 10 && server.commands.empty());
    server.handle_client(client);
    assert(input.empty());
  } else if (name == "logout") {
    input = "VERSION\nLOGOUT\nNETVER\n";
    sends = {2, -EAGAIN};
    server.handle_client(client);
    assert((server.commands == std::vector<std::string>{"VERSION", "LOGOUT"}));
    assert(client.is_active() && client.close_after_write && output == "VE");
    assert(!server.send_response(client, "late\n"));
    input = "NETVER\n";
    sends = {-EAGAIN};
    server.handle_client(client);
    assert(client.is_active() && server.commands.size() == 2);
    server.handle_client(client);
    assert(output == "VERSION\nOK Goodbye\n");
    assert(!client.is_active() && closed == 1 && input == "NETVER\n");
    assert(!client.close_after_write && client.tx_offset == 0);
  } else {
    return 1;
  }
  return 0;
}
"""


class TestNutStream(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("g++"):
            raise unittest.SkipTest("g++ is required for NUT host tests")
        cls.build = ROOT / "tests" / (".nut-host-build-" + uuid.uuid4().hex)
        cls.build.mkdir()
        cls.addClassCleanup(shutil.rmtree, cls.build)
        header = (ROOT / "components/nut_server/nut_server.h").read_text()
        types = header[header.index("// NUT protocol constants"):
                       header.index("// NUT Server Component")]
        source = (ROOT / "components/nut_server/nut_server.cpp").read_text()
        methods = "\n".join(method(source, name) for name in (
            "NutServerComponent::handle_client(",
            "NutServerComponent::flush_response(",
            "NutServerComponent::disconnect_client(",
            "NutServerComponent::send_response(",
            "NutServerComponent::handle_logout(",
        ))
        harness = cls.build / "transport.cpp"
        harness.write_text(HARNESS + types + CLASS + methods + CASES)
        cls.binary = cls.build / ("transport.exe" if os.name == "nt" else "transport")
        subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                        str(harness), "-o", str(cls.binary)], check=True)

    def test_split_and_pipelined_frames(self):
        subprocess.run([str(self.binary), "framing"], check=True)

    def test_invalid_frames_disconnect_without_resync(self):
        subprocess.run([str(self.binary), "overflow"], check=True)

    def test_partial_writes_backpressure_and_socket_errors(self):
        subprocess.run([str(self.binary), "writes"], check=True)

    def test_io_budgets_and_queue_overflow(self):
        subprocess.run([str(self.binary), "budgets"], check=True)

    def test_logout_drains_before_close(self):
        subprocess.run([str(self.binary), "logout"], check=True)


if __name__ == "__main__":
    unittest.main()
