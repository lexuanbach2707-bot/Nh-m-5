# -*- coding: utf-8 -*-
import json
from unittest.mock import MagicMock, patch
import requests
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged


class TestEcmHardeningFixes(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({'name': 'ECM Hardening Co B'})
        cls.website_a = cls.env['website'].search([('company_id', '=', cls.company_a.id)], limit=1)
        if not cls.website_a:
            cls.website_a = cls.env['website'].create({'name': 'ECM Site A', 'company_id': cls.company_a.id})
        cls.website_b = cls.env['website'].create({
            'name': 'ECM Site B',
            'company_id': cls.company_b.id,
            'ecm_feature_enabled': True,
            'ecm_payment_webhook_secret': 'secret-b-only',
        })
        cls.sales_user = new_test_user(
            cls.env,
            login='ecm_hardening_sales',
            groups='sales_team.group_sale_salesman,erp_ecommerce_student.group_ecm_student_user',
            company_id=cls.company_a.id,
            company_ids=[(6, 0, [cls.company_a.id])],
        )
        cls.portal_user = new_test_user(
            cls.env,
            login='ecm_hardening_portal',
            groups='base.group_portal',
            company_id=cls.company_a.id,
            company_ids=[(6, 0, [cls.company_a.id])],
        )
        product_vals = {
            'name': 'Hardening Storable Item',
            'list_price': 100.0,
            'sale_ok': True,
            'is_published': True,
        }
        if 'is_storable' in cls.env['product.product']._fields:
            product_vals['is_storable'] = True
        else:
            product_vals['type'] = 'product'
        cls.product = cls.env['product.product'].create(product_vals)
        stock_loc = cls.env.ref('stock.stock_location_stock')
        cls.env['stock.quant'].sudo()._update_available_quantity(cls.product, stock_loc, 1.0)

    def _make_order(self, qty=1.0, partner=None, website=None, with_second_line=False):
        partner = partner or self.portal_user.partner_id
        lines = [(0, 0, {'product_id': self.product.id, 'product_uom_qty': qty, 'price_unit': 100.0})]
        if with_second_line:
            lines.append((0, 0, {'product_id': self.product.id, 'product_uom_qty': qty, 'price_unit': 100.0}))
        return self.env['sale.order'].with_company(self.company_a).create({
            'partner_id': partner.id,
            'website_id': (website or self.website_a).id,
            'order_line': lines,
        })

    def test_01_legacy_ai_review_guards_and_sanitized_errors(self):
        self.website_a.write({'ecm_feature_enabled': True})
        order = self._make_order(qty=1.0)

        with self.assertRaises(AccessError):
            order.with_user(self.portal_user).action_run_ecm_ai_review()

        self.env['ir.config_parameter'].sudo().set_param('erp_ecommerce_student.ai_enabled', '0')
        with self.assertRaises(UserError):
            order.with_user(self.sales_user).action_run_ecm_ai_review()

        self.env['ir.config_parameter'].sudo().set_param('erp_ecommerce_student.ai_enabled', '1')
        mismatched = self.env['sale.order'].sudo().create({
            'partner_id': self.portal_user.partner_id.id,
            'company_id': self.company_a.id,
            'website_id': self.website_a.id,
        })
        mismatched.flush_recordset(['website_id'])
        self.env.cr.execute(
            'UPDATE sale_order SET website_id = %s WHERE id = %s',
            (self.website_b.id, mismatched.id),
        )
        mismatched.invalidate_recordset(['website_id'])
        with self.assertRaises(UserError):
            mismatched.sudo().action_run_ecm_ai_review()

        partner_no_consent = self.env['res.partner'].create({'name': 'No Consent', 'ecm_ai_consent': False})
        order_nc = self._make_order(qty=1.0, partner=partner_no_consent)
        ok_resp = MagicMock(status_code=200)
        ok_resp.raise_for_status.return_value = None
        ok_resp.json.return_value = {
            'task_code': 'UNEXPECTED-CODE',
            'score': 0.5,
            'source_reference': 'ref-01',
            'proposal': 'Looks fine',
        }
        with patch.object(type(order_nc), '_ecm_get_ai_config', return_value=('http://ai-server:8000/', 0.7)):
            with patch('odoo.addons.erp_ecommerce_student.models.sale_order_ext.requests.post', return_value=ok_resp) as mock_post:
                order_nc.with_user(self.sales_user).action_run_ecm_ai_review()
        self.assertEqual(mock_post.call_count, 1)
        self.assertIn('/predict/ecm-ai-01', mock_post.call_args.args[0])
        self.assertFalse(mock_post.call_args.kwargs.get('allow_redirects'))
        self.assertEqual(order_nc.ecm_ai_review_ids.task_code, 'ECM-AI-01')

        bad_responses = [
            MagicMock(status_code=302),
            MagicMock(status_code=200, **{'raise_for_status.return_value': None, 'json.return_value': ['not-a-dict']}),
            MagicMock(status_code=200, **{'raise_for_status.return_value': None, 'json.return_value': {'score': None, 'source_reference': 'r', 'proposal': 'p'}}),
            MagicMock(status_code=200, **{'raise_for_status.return_value': None, 'json.return_value': {'score': float('nan'), 'source_reference': 'r', 'proposal': 'p'}}),
        ]
        for bad_resp in bad_responses:
            with patch.object(type(order_nc), '_ecm_get_ai_config', return_value=('http://ai-server:8000', 0.7)):
                with patch('odoo.addons.erp_ecommerce_student.models.sale_order_ext.requests.post', return_value=bad_resp):
                    order_nc.with_user(self.sales_user).action_run_ecm_ai_review()
        bodies = ' '.join(order_nc.message_ids.mapped('body'))
        self.assertIn('RequestException', bodies)
        self.assertIn('ValueError', bodies)
        self.assertIn('TypeError', bodies)
        self.assertNotIn('Redirects are not allowed', bodies)

    def test_02_webhook_fail_closed_and_non_finite_prices(self):
        self.website_a.write({'ecm_payment_webhook_secret': False})
        order = self._make_order(qty=1.0)
        self.assertFalse(order.ecm_verify_webhook_signature(b'{}', ''))
        mismatched = self.env['sale.order'].sudo().create({
            'partner_id': self.portal_user.partner_id.id,
            'company_id': self.company_a.id,
            'website_id': self.website_a.id,
        })
        mismatched.flush_recordset(['website_id'])
        self.env.cr.execute(
            'UPDATE sale_order SET website_id = %s WHERE id = %s',
            (self.website_b.id, mismatched.id),
        )
        mismatched.invalidate_recordset(['website_id'])
        self.assertFalse(mismatched.ecm_verify_webhook_signature(b'{}', 'anything'))

        self.env.flush_all()
        try:
            self.env.cr.execute(
                "UPDATE sale_order_line SET price_unit = 'NaN' WHERE id IN %s",
                (tuple(order.order_line.ids),),
            )
            order.order_line.invalidate_recordset(['price_unit'])
            with self.assertRaises(ValidationError):
                order.ecm_verify_server_prices()
        finally:
            self.env.cr.execute(
                "UPDATE sale_order_line SET price_unit = 100.0 WHERE id IN %s",
                (tuple(order.order_line.ids),),
            )
            order.order_line.invalidate_recordset(['price_unit'])

    def test_03_fulfillment_monotonic_and_cancel_guard(self):
        order = self._make_order(qty=1.0)
        order.action_mark_ecm_delivered()
        self.assertEqual(order.ecm_fulfillment_status, 'delivered')
        order._compute_ecm_order_statuses()
        self.assertEqual(order.ecm_fulfillment_status, 'delivered')

        cancelled = self._make_order(qty=1.0)
        cancelled.action_cancel()
        with self.assertRaises(UserError):
            cancelled.action_mark_ecm_delivered()

    def test_04_split_line_oversell_and_confirm_stock_lock(self):
        split_order = self._make_order(qty=1.0, with_second_line=True)
        snap = split_order.ecm_create_cart_snapshot('SPLIT-OVERSUB-001')
        snap.action_validate()
        self.assertEqual(snap.state, 'rejected')
        issues = json.loads(snap.issues_json)
        self.assertTrue(any(i['code'] == 'OUT_OF_STOCK' for i in issues))

        with self.assertRaises(UserError):
            split_order.action_confirm()


@tagged('post_install', '-at_install')
class TestEcmHardeningHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.portal = new_test_user(cls.env, login='ecm_h_http', password='ecm_h_password', groups='base.group_portal')
        cls.website = cls.env['website'].search([], limit=1)
        if cls.website:
            cls.website.write({'ecm_feature_enabled': True, 'ecm_payment_webhook_secret': False})
        cls.order = cls.env['sale.order'].create({'partner_id': cls.portal.partner_id.id})

    def test_http_04_malformed_json_headers_and_empty_secret(self):
        self.authenticate('ecm_h_http', 'ecm_h_password')
        resp_arr_add = self.url_open('/shop/ecm/add-guard', data=json.dumps([1, 2]), headers={'Content-Type': 'application/json'})
        self.assertEqual(resp_arr_add.status_code, 400)

        resp_arr_ord = self.url_open('/shop/ecm/order-guard', data=json.dumps(['bad']), headers={'Content-Type': 'application/json'})
        self.assertEqual(resp_arr_ord.status_code, 400)

        resp_int_key = self.url_open('/shop/ecm/order-guard', data=json.dumps({'order_id': self.order.id, 'idempotency_key': 123}), headers={'Content-Type': 'application/json'})
        self.assertEqual(resp_int_key.status_code, 400)

        resp_track = self.url_open(f'/shop/ecm/order/{self.order.id}')
        self.assertEqual(resp_track.status_code, 200)
        self.assertEqual(resp_track.headers.get('Cache-Control'), 'no-store')
        self.assertEqual(resp_track.headers.get('X-Content-Type-Options'), 'nosniff')

        if self.website:
            resp_cb = self.url_open(
                '/shop/ecm/payment-callback',
                data=json.dumps({'order_id': self.order.id, 'idempotency_key': 'CB-EMPTY-SEC'}),
                headers={'Content-Type': 'application/json', 'X-ECM-Signature': ''},
            )
            self.assertEqual(resp_cb.status_code, 403)