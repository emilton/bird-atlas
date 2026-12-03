"""Exercise radio transitions using iw output, without a wireless adapter."""
import unittest
from unittest.mock import patch

from wifi import WifiStatus, read_wifi


CLIENT = b"phy#0\n\tInterface wlan0\n\t\tssid Oak Lane\n\t\ttype managed\n"
HOTSPOT = b"\tInterface ap0\n\t\tssid BirdAtlas\n\t\ttype AP\n"
LINK = b"Connected to 00:00:00:00:00:01 (on wlan0)\n"


class WifiTests(unittest.TestCase):
    def test_client_ssid_and_strength(self):
        link = LINK + b"\tSSID: Caf\\xc3\\xa9_2:5G\n\tsignal: -64 dBm\n"
        with patch("wifi.iw", side_effect=[CLIENT, link]):
            status = read_wifi()
        self.assertEqual((status.label, status.bars), ("Café_2:5G", 3))

    def test_connection_without_signal_stats(self):
        with patch("wifi.iw", side_effect=[CLIENT, LINK]):
            self.assertEqual(read_wifi(), WifiStatus("client", "Oak Lane"))

    def test_hosting_takes_priority_even_with_another_interface(self):
        with patch("wifi.iw", side_effect=[CLIENT + HOTSPOT]):
            status = read_wifi()
            self.assertEqual((status.label, status.bars), ("Local", 4))

    def test_disconnected_or_unstarted_ap_is_not_local(self):
        inactive = b"\tInterface ap0\n\t\ttype AP\n"
        unnamed = b"\tUnnamed/non-netdev interface\n\t\tssid Other\n\t\ttype P2P-device\n"
        with patch("wifi.iw", side_effect=[CLIENT + inactive + unnamed, b"Not connected.\n"]):
            self.assertEqual(read_wifi().label, "No WiFI")

    def test_unavailable_tool(self):
        with patch("wifi.iw", return_value=None):
            self.assertEqual(read_wifi().mode, "unknown")

    def test_levels(self):
        levels = [WifiStatus("client", "Oak Lane", n).bars for n in (None, -90, -80, -70, -60)]
        self.assertEqual(levels, [0, 1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
