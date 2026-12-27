import unittest

import gearpulse


class ReportedKindTests(unittest.TestCase):
    def test_classic_class_of_device(self):
        for value, expected in (
            (0x240404, "headset"), (0x240418, "headset"), (0x240414, "speaker"),
            (0x002580, "mouse"), (0x002540, "keyboard"), (0x0025C0, "keyboard"),
            (0x002508, "controller"), (0x5A020C, "phone"), (0, None), (0x240400, None),
        ):
            with self.subTest(value=hex(value)):
                self.assertEqual(gearpulse.kind_from_class(value), expected)

    def test_ble_appearance(self):
        for value, expected in (
            (0x03C1, "keyboard"), (0x03C2, "mouse"), (0x03C4, "controller"),
            (0x0040, "phone"), (0x0841, "speaker"), (0x0942, "headset"),
            (0x03C0, None), (0, None),
        ):
            with self.subTest(value=hex(value)):
                self.assertEqual(gearpulse.kind_from_appearance(value), expected)


if __name__ == "__main__":
    unittest.main()
