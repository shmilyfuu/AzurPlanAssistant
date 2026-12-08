import unittest

from azurplan.adb_input import parse_display_mapping


class DisplayMappingTests(unittest.TestCase):
    def test_mumu_multiple_displays(self):
        surface = '''Display 4619827820427265280 (HWC display 0): port=0 pnpId=GGL displayName="mumuscreen000"
Display 4619827203584079877 (HWC display 5): port=5 pnpId=GGL displayName="mumuscreen005"
Display 4619826948029188612 (HWC display 4): port=4 pnpId=GGL displayName="mumuscreen004"'''
        display = '''mBaseDisplayInfo=DisplayInfo{"内置屏幕", displayId 0, uniqueId "local:4619827820427265280"}
mOverrideDisplayInfo=DisplayInfo{"内置屏幕", displayId 0, uniqueId "local:4619827820427265280"}
mBaseDisplayInfo=DisplayInfo{"mumuscreen004", displayId 5, uniqueId "local:4619826948029188612"}
mBaseDisplayInfo=DisplayInfo{"mumuscreen005", displayId 6, uniqueId "local:4619827203584079877"}'''
        result = parse_display_mapping(surface, display)
        self.assertEqual([(d.physical_id, d.logical_id) for d in result],
                         [("4619827820427265280", 0),
                          ("4619826948029188612", 5),
                          ("4619827203584079877", 6)])

    def test_unmatched_physical_display(self):
        self.assertEqual(parse_display_mapping(
            'Display 123 (HWC display 0): displayName="test"',
            'mBaseDisplayInfo=DisplayInfo{"test", displayId 0, uniqueId "local:456"}'), [])


if __name__ == "__main__":
    unittest.main()
