"""Tests for the diagnostics collected outside the timed process."""

import tempfile
import unittest
from pathlib import Path

from benchmarks.performance import only_loopback_up


class NetworkObservationTests(unittest.TestCase):
    def test_inactive_linux_tunnels_and_metadata_are_not_network_links(self):
        with tempfile.TemporaryDirectory() as directory:
            interfaces = Path(directory)
            (interfaces / "bonding_masters").touch()
            for name, flags in {
                "lo": "0x9",
                "gre0": "0x80",
                "erspan0": "0x1002",
            }.items():
                (interfaces / name).mkdir()
                (interfaces / name / "flags").write_text(flags + "\n")
            self.assertTrue(only_loopback_up(interfaces))
            (interfaces / "gre0/flags").write_text("0x81\n")
            self.assertFalse(only_loopback_up(interfaces))

    def test_missing_or_unreadable_interface_data_never_confirms_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            interfaces = Path(directory)
            self.assertFalse(only_loopback_up(interfaces))
            (interfaces / "lo").mkdir()
            (interfaces / "lo/flags").write_text("0x9\n")
            (interfaces / "eth0").mkdir()
            self.assertFalse(only_loopback_up(interfaces))
            (interfaces / "eth0/flags").write_text("unknown\n")
            self.assertFalse(only_loopback_up(interfaces))
