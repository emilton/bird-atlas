"""Regression cases for fallback activation when the station radio disappears."""
import unittest
from unittest.mock import Mock

import dbus
from network import NM, Radio


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.radio = Radio.__new__(Radio)
        self.radio.device = "/device"
        self.radio.property = Mock()
        self.radio.manager = Mock()
        self.profile = Mock(object_path="/profile")

    def test_disabled_radio_waits(self):
        self.radio.property.return_value = 20
        self.assertFalse(self.radio.activate(self.profile, 1))
        self.radio.manager.ActivateConnection.assert_not_called()

    def test_disabled_during_activation_waits(self):
        self.radio.property.side_effect = [30, 20]
        self.radio.manager.ActivateConnection.side_effect = dbus.DBusException(name=NM + ".UnknownConnection")
        self.assertFalse(self.radio.activate(self.profile, 1))

    def test_missing_profile_on_available_radio_is_reported(self):
        self.radio.property.return_value = 30
        self.radio.manager.ActivateConnection.side_effect = dbus.DBusException(name=NM + ".UnknownConnection")
        with self.assertRaises(dbus.DBusException):
            self.radio.activate(self.profile, 1)

    def test_available_radio_activates(self):
        self.radio.property.side_effect = [30, 2]
        self.radio.address = Mock(return_value="192.168.4.1")
        self.assertTrue(self.radio.activate(self.profile, 1))
        self.radio.manager.ActivateConnection.assert_called_once_with("/profile", "/device", "/")


if __name__ == "__main__":
    unittest.main()
