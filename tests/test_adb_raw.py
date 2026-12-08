import struct
import unittest

from azurplan.adb_input import decode_raw_screencap


class RawScreencapTests(unittest.TestCase):
    def test_rgba_with_color_space(self):
        data = struct.pack("<IIII", 2, 1, 1, 1) + bytes([255, 0, 0, 255, 0, 0, 255, 255])
        pixels = decode_raw_screencap(data)
        self.assertEqual(pixels.tolist(), [[[0, 0, 255], [255, 0, 0]]])
        self.assertTrue(pixels.flags.c_contiguous)

    def test_legacy_header(self):
        data = struct.pack("<III", 1, 1, 1) + bytes([1, 2, 3, 255])
        self.assertEqual(decode_raw_screencap(data).tolist(), [[[3, 2, 1]]])

    def test_rgb888(self):
        data = struct.pack("<IIII", 1, 1, 3, 1) + bytes([10, 20, 30])
        self.assertEqual(decode_raw_screencap(data).tolist(), [[[30, 20, 10]]])

    def test_invalid_data(self):
        for data in (b"", struct.pack("<IIII", 0, 1, 1, 1),
                     struct.pack("<IIII", 1, 1, 99, 1),
                     struct.pack("<IIII", 1280, 720, 1, 1) + b"bad"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                decode_raw_screencap(data)


if __name__ == "__main__":
    unittest.main()
