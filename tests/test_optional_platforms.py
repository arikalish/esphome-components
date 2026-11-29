"""Compile optional entity sources without loading their ESPHome platforms."""

import pathlib
import shutil
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("g++"), "host C++ compiler required")
class OptionalPlatformTests(unittest.TestCase):
    def test_disabled_platforms_need_no_platform_headers(self):
        with tempfile.TemporaryDirectory() as directory:
            includes = pathlib.Path(directory)
            core = includes / "esphome" / "core"
            core.mkdir(parents=True)
            (core / "defines.h").write_text("")
            sources = [
                ROOT / "components" / "ups_hid" / f"{name}.cpp"
                for name in (
                    "control_button", "control_number", "sensor_binary",
                    "sensor_numeric", "sensor_text",
                )
            ]
            subprocess.run(
                ["g++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                 "-fsyntax-only", "-I", str(includes),
                 *(str(source) for source in sources)],
                check=True,
            )


if __name__ == "__main__":
    unittest.main()
