from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, tagged

@tagged("post_install", "-at_install")
class TestLabEquipment(TransactionCase):
    def setUp(self):
        super().setUp()
        self.category = self.env["lab.equipment.category"].create({"name": "Test Servers"})
        self.user_normal = self.env["res.users"].create({
            "name": "Normal Lab User",
            "login": "normal_lab_user@example.test",
            "email": "normal_lab_user@example.test",
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])],
        })

    def test_01_compute_total_value(self):
        eq = self.env["lab.equipment"].create({
            "name": "Rack Server",
            "code": "SRV-TEST-01",
            "category_id": self.category.id,
            "quantity": 4,
            "unit_price": 15000000,
        })
        self.assertEqual(eq.total_value, 60000000)

    def test_02_state_transitions(self):
        eq = self.env["lab.equipment"].create({
            "name": "Switch L3",
            "code": "SW-TEST-01",
            "category_id": self.category.id,
            "quantity": 1,
            "unit_price": 5000000,
        })
        self.assertEqual(eq.state, "available")
        eq.action_start_use()
        self.assertEqual(eq.state, "in_use")
        eq.action_maintenance()
        self.assertEqual(eq.state, "maintenance")

    def test_03_unlink_forbidden_for_normal_user(self):
        eq = self.env["lab.equipment"].create({
            "name": "Router Lab",
            "code": "RT-TEST-01",
            "category_id": self.category.id,
            "quantity": 1,
            "unit_price": 2000000,
        })
        with self.assertRaises(AccessError):
            eq.with_user(self.user_normal).unlink()
