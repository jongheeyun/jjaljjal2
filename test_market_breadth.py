import os
import unittest
from quant.market_breadth import calculate_market_breadth

class TestMarketBreadth(unittest.TestCase):
    def test_calculate_market_breadth(self):
        print("Starting market breadth report test...")
        report_path = calculate_market_breadth()
        
        # Verify file is generated
        self.assertIsNotNone(report_path)
        self.assertTrue(os.path.exists(report_path))
        self.assertTrue(report_path.endswith('.html'))
        
        print(f"Test passed! Report generated at: {report_path}")

if __name__ == '__main__':
    unittest.main()
