from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase


class TestEcmMf01Mf04(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env['website'].search([], limit=1)
        portal_group = cls.env.ref('base.group_portal')

        cls.user_a = cls.env['res.users'].create({
            'name': 'Khach Mua A',
            'login': 'ecm_test_customer_a',
            'email': 'khach_a@example.com',
            'group_ids': [(6, 0, [portal_group.id])],
        })
        cls.user_b = cls.env['res.users'].create({
            'name': 'Khach Mua B',
            'login': 'ecm_test_customer_b',
            'email': 'khach_b@example.com',
            'group_ids': [(6, 0, [portal_group.id])],
        })
        cls.product_unpublished = cls.env['product.product'].create({
            'name': 'San pham an test',
            'list_price': 100000,
            'is_published': False,
        })
        cls.product_published = cls.env['product.product'].create({
            'name': 'San pham mo ban test',
            'list_price': 150000,
            'is_published': True,
        })

    def test_ecm_ac01_block_unpublished_product(self):
        order = self.env['sale.order'].create({
            'partner_id': self.user_a.partner_id.id,
            'website_id': self.website.id if self.website else False,
        })
        if self.website:
            with self.assertRaises(ValidationError):
                self.env['sale.order.line'].with_user(self.user_a).sudo().create({
                    'order_id': order.id,
                    'product_id': self.product_unpublished.id,
                    'product_uom_qty': 1,
                })

    def test_ecm_ac04_block_cross_customer_order_read(self):
        order_b = self.env['sale.order'].create({
            'partner_id': self.user_b.partner_id.id,
            'order_line': [(0, 0, {
                'product_id': self.product_published.id,
                'product_uom_qty': 1,
            })],
        })
        with self.assertRaises(AccessError):
            self.env['sale.order'].with_user(self.user_a).browse(order_b.id).read(['name'])

    def test_ecm_mf04_fulfillment_status_separate_from_state(self):
        order = self.env['sale.order'].create({
            'partner_id': self.user_a.partner_id.id,
            'ecm_tracking_code': 'VN123456',
        })
        original_state = order.state
        order.action_mark_ecm_delivered()
        self.assertEqual(order.ecm_fulfillment_status, 'delivered')
        self.assertEqual(order.state, original_state)
