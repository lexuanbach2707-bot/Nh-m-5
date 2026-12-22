# -*- coding: utf-8 -*-
import hashlib
import hmac
import json
from odoo.tests.common import HttpCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestEcommerceStudentHttp(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.portal_a = new_test_user(cls.env, login='ecm_portal_a', password='ecm_password_a', groups='base.group_portal')
        cls.portal_b = new_test_user(cls.env, login='ecm_portal_b', password='ecm_password_b', groups='base.group_portal')
        cls.pub_product = cls.env['product.product'].create({'name': 'Published HTTP Product', 'type': 'service', 'list_price': 120.0, 'sale_ok': True, 'is_published': True})
        cls.hidden_product = cls.env['product.product'].create({'name': 'Hidden HTTP Product', 'type': 'service', 'list_price': 90.0, 'sale_ok': True, 'is_published': False})
        cls.order_b = cls.env['sale.order'].create({
            'partner_id': cls.portal_b.partner_id.id,
            'order_line': [(0, 0, {'product_id': cls.pub_product.id, 'product_uom_qty': 1.0, 'price_unit': 120.0})],
        })
        cls.website = cls.env['website'].search([], limit=1)
        if cls.website:
            cls.website.write({'ecm_feature_enabled': True, 'ecm_payment_webhook_secret': 'test-webhook-secret-123'})

    def test_http_01_unpublished_blocked_and_client_price_ignored(self):
        self.authenticate('ecm_portal_a', 'ecm_password_a')
        resp_hidden = self.url_open('/shop/ecm/add-guard', data=json.dumps({'product_id': self.hidden_product.id, 'quantity': 1}), headers={'Content-Type': 'application/json'})
        self.assertEqual(resp_hidden.status_code, 403)
        resp_ok = self.url_open('/shop/ecm/add-guard', data=json.dumps({'product_id': self.pub_product.id, 'quantity': 2, 'price_unit': 1.0}), headers={'Content-Type': 'application/json'})
        self.assertEqual(resp_ok.status_code, 200)
        body = resp_ok.json()
        order = self.env['sale.order'].sudo().browse(body['order_id'])
        self.assertTrue(order.exists())
        if order.pricelist_id:
            pl_kwargs = {'uom': self.pub_product.uom_id}
            if order.currency_id:
                pl_kwargs['currency'] = order.currency_id
            if order.date_order:
                pl_kwargs['date'] = order.date_order
            expected_price = float(order.pricelist_id.with_company(order.company_id)._get_product_price(
                self.pub_product.with_company(order.company_id),
                2.0,
                **pl_kwargs,
            ))
        else:
            expected_price = float(self.pub_product.with_company(order.company_id).lst_price)
        if not order.pricelist_id or not order.pricelist_id.item_ids:
            self.assertAlmostEqual(expected_price, 120.0, places=2)
        self.assertGreater(expected_price, 1.0)
        self.assertAlmostEqual(body['server_price'], expected_price, places=2, msg=f"pricelist={order.pricelist_id.display_name}")
        self.assertNotAlmostEqual(body['server_price'], 1.0, places=2)
        line = self.env['sale.order.line'].sudo().browse(body['line_id'])
        self.assertTrue(line.exists())
        self.assertAlmostEqual(line.price_unit, expected_price, places=2)
        self.assertGreaterEqual(body['amount_total'], round(expected_price * 2.0, 2))

    def test_http_02_idor_blocked_on_order_tracking(self):
        self.authenticate('ecm_portal_a', 'ecm_password_a')
        self.assertEqual(self.url_open(f'/shop/ecm/order/{self.order_b.id}').status_code, 403)
        self.authenticate('ecm_portal_b', 'ecm_password_b')
        resp_own = self.url_open(f'/shop/ecm/order/{self.order_b.id}')
        self.assertEqual(resp_own.status_code, 200)
        data = resp_own.json()
        self.assertEqual(data['order_id'], self.order_b.id)
        self.assertIn('payment_status', data)
        self.assertIn('fulfillment_status', data)

    def test_http_03_payment_callback_signature_and_idempotency(self):
        raw_payload = json.dumps({'order_id': self.order_b.id, 'idempotency_key': 'CALLBACK-KEY-001'}).encode('utf-8')
        resp_bad = self.url_open('/shop/ecm/payment-callback', data=raw_payload, headers={'Content-Type': 'application/json', 'X-ECM-Signature': 'invalid-signature'})
        self.assertEqual(resp_bad.status_code, 403)
        valid_sig = hmac.new(b'test-webhook-secret-123', raw_payload, hashlib.sha256).hexdigest()
        resp_first = self.url_open('/shop/ecm/payment-callback', data=raw_payload, headers={'Content-Type': 'application/json', 'X-ECM-Signature': valid_sig})
        self.assertEqual(resp_first.status_code, 200)
        self.assertEqual(resp_first.json()['status'], 'accepted')
        resp_repeat = self.url_open('/shop/ecm/payment-callback', data=raw_payload, headers={'Content-Type': 'application/json', 'X-ECM-Signature': valid_sig})
        self.assertEqual(resp_repeat.status_code, 200)
        self.assertEqual(resp_repeat.json()['status'], 'already_processed')
    def test_webhook_signature_sha256_prefix(self):
        payload = b'{"event":"paid"}'
        secret = 'test-webhook-secret-123'
        self.website.write({'ecm_feature_enabled': True, 'ecm_payment_webhook_secret': secret})
        digest = hmac.new(secret.encode('utf-8'), payload, hashlib.sha256).hexdigest()
        order = self.env['sale.order'].search([], limit=1)
        if order:
            self.assertTrue(order.ecm_verify_webhook_signature(payload, f'sha256={digest}'))
            self.assertFalse(order.ecm_verify_webhook_signature(payload, 'sha256=bad'))
