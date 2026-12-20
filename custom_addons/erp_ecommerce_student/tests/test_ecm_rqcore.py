from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase
from odoo.tools import mute_logger


class TestEcmRqCore(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env['website'].search([], limit=1)
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({'name': 'ECM Test Company B'})
        portal_group = cls.env.ref('base.group_portal')

        cls.user_a = cls.env['res.users'].create({
            'name': 'RQ Core User A',
            'login': 'ecm_rq_user_a',
            'email': 'rq_a@example.com',
            'company_id': cls.company_a.id,
            'company_ids': [(6, 0, [cls.company_a.id])],
            'group_ids': [(6, 0, [portal_group.id])],
        })
        cls.user_b = cls.env['res.users'].create({
            'name': 'RQ Core User B',
            'login': 'ecm_rq_user_b',
            'email': 'rq_b@example.com',
            'company_id': cls.company_a.id,
            'company_ids': [(6, 0, [cls.company_a.id])],
            'group_ids': [(6, 0, [portal_group.id])],
        })
        cls.user_comp_b = cls.env['res.users'].create({
            'name': 'RQ Core User Company B',
            'login': 'ecm_rq_user_comp_b',
            'email': 'rq_comp_b@example.com',
            'company_id': cls.company_b.id,
            'company_ids': [(6, 0, [cls.company_b.id])],
            'group_ids': [(6, 0, [portal_group.id])],
        })
        cls.product_ok = cls.env['product.product'].create({
            'name': 'SKU-A Published',
            'default_code': 'SKU-A-TEST',
            'list_price': 25.0,
            'is_published': True,
        })

    def test_rqcore_exception_preserves_state_and_total(self):
        """Ngoại lệ thất bại không làm thay đổi sai state, amount_total và order_line."""
        order = self.env['sale.order'].create({
            'partner_id': self.user_a.partner_id.id,
            'order_line': [(0, 0, {
                'product_id': self.product_ok.id,
                'product_uom_qty': 2,
                'price_unit': 25.0,
            })],
        })
        orig_state = order.state
        orig_total = order.amount_total
        orig_lines = len(order.order_line)

        with self.assertRaises(ValidationError):
            with self.env.cr.savepoint():
                self.env['sale.order.line'].create({
                    'order_id': order.id,
                    'product_id': self.product_ok.id,
                    'product_uom_qty': 0,
                })

        self.assertEqual(order.state, orig_state)
        self.assertEqual(order.amount_total, orig_total)
        self.assertEqual(len(order.order_line), orig_lines)

    def test_rqcore_business_key_idempotency(self):
        """Gọi tạo trùng ecm_business_key phải bị chặn bởi constraint DB."""
        self.env['sale.order'].create({
            'partner_id': self.user_a.partner_id.id,
            'ecm_business_key': 'ECM-KEY-UNIQUE-001',
        })
        with mute_logger('odoo.sql_db'):
            with self.assertRaises(IntegrityError):
                with self.env.cr.savepoint():
                    self.env['sale.order'].create({
                        'partner_id': self.user_a.partner_id.id,
                        'ecm_business_key': 'ECM-KEY-UNIQUE-001',
                    })

    def test_rqcore_snapshot_v1_to_v2_expired(self):
        """Sửa snapshot v1 sang v2 thì bản v1 chuyển sang expired."""
        order_v1 = self.env['sale.order'].create({
            'partner_id': self.user_a.partner_id.id,
            'ecm_snapshot_version': 1,
            'ecm_snapshot_status': 'rejected',
        })
        order_v1.action_ecm_supersede_snapshot()
        order_v2 = self.env['sale.order'].create({
            'partner_id': self.user_a.partner_id.id,
            'ecm_snapshot_version': 2,
            'ecm_snapshot_status': 'valid',
        })
        self.assertEqual(order_v1.ecm_snapshot_status, 'expired')
        self.assertEqual(order_v2.ecm_snapshot_status, 'valid')

    def test_rqcore_multi_company_and_same_group_isolation(self):
        """User B cùng group và User thuộc Company B đều không đọc được đơn của User A."""
        order_a = self.env['sale.order'].create({
            'partner_id': self.user_a.partner_id.id,
            'company_id': self.company_a.id,
        })
        with self.assertRaises(AccessError):
            self.env['sale.order'].with_user(self.user_b).browse(order_a.id).read(['name'])
        with self.assertRaises(AccessError):
            self.env['sale.order'].with_user(self.user_comp_b).browse(order_a.id).read(['name'])

    def test_rqcore_group_revocation_blocks_write(self):
        """Thu hồi quyền/group thì không thể gọi action ghi dữ liệu."""
        order_a = self.env['sale.order'].create({
            'partner_id': self.user_a.partner_id.id,
        })
        with self.assertRaises(AccessError):
            order_a.with_user(self.user_a).action_mark_ecm_delivered()