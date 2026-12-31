import unittest

from plan_entitlements import get_limit, get_plan_definition, has_feature, normalize_plan_key


class PlanEntitlementsTests(unittest.TestCase):
    def test_starter_does_not_include_shopify_or_mercadolibre(self):
        self.assertFalse(has_feature("starter", "shopify"))
        self.assertFalse(has_feature("starter_web", "mercadolibre"))

    def test_ecommerce_includes_commerce_integrations(self):
        self.assertTrue(has_feature("ecommerce", "shopify"))
        self.assertTrue(has_feature("ecommerce", "mercadolibre"))
        self.assertTrue(has_feature("ecommerce", "google_sheets_sync"))

    def test_monthly_quotas_are_shared_plan_limits(self):
        self.assertEqual(get_limit("starter", "tokens_total_monthly"), 1_000_000)
        self.assertEqual(get_limit("starter", "tokens_input_monthly"), 900_000)
        self.assertEqual(get_limit("starter", "tokens_output_monthly"), 100_000)
        self.assertEqual(get_limit("starter", "whatsapp_utility_monthly"), 200)
        self.assertEqual(get_limit("ecommerce", "whatsapp_utility_monthly"), 300)

    def test_prices_and_one_time_setup_fees(self):
        starter = get_plan_definition("starter")
        ecommerce = get_plan_definition("ecommerce")
        self.assertEqual(starter["billing"]["monthly_price_mxn_cents"], 250_000)
        self.assertEqual(starter["billing"]["setup_fee_mxn_cents"], 200_000)
        self.assertEqual(ecommerce["billing"]["monthly_price_mxn_cents"], 400_000)
        self.assertEqual(ecommerce["billing"]["setup_fee_mxn_cents"], 300_000)

    def test_unknown_plan_fails_closed(self):
        self.assertIsNone(normalize_plan_key("unknown"))
        self.assertFalse(has_feature("unknown", "shopify"))
        self.assertEqual(get_limit("unknown", "tokens_total_monthly"), 0)

    def test_definitions_are_returned_as_copies(self):
        definition = get_plan_definition("starter")
        definition["features"]["shopify"] = True
        self.assertFalse(has_feature("starter", "shopify"))


if __name__ == "__main__":
    unittest.main()
