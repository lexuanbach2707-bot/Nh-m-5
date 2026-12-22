# -*- coding: utf-8 -*-
import json
from unittest.mock import MagicMock, patch
import requests
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestEcommerceStudentCore(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({'name': 'ECM Test Company B'})
        cls.partner = cls.env['res.partner'].create({'name': 'Test ECM Customer A'})
        cls.basic_user = new_test_user(cls.env, login='ecm_basic_user_test', groups='base.group_user')
        cls.user_a = new_test_user(cls.env, login='ecm_staff_a_test', groups='erp_ecommerce_student.group_ecm_student_user,sales_team.group_sale_salesman')
        cls.user_b = new_test_user(cls.env, login='ecm_staff_b_test', groups='erp_ecommerce_student.group_ecm_student_user,sales_team.group_sale_salesman')
        cls.manager = new_test_user(cls.env, login='ecm_manager_test', groups='erp_ecommerce_student.group_ecm_student_manager,sales_team.group_sale_manager')
        cls.user_company_b = new_test_user(
            cls.env, login='ecm_company_b_manager_test',
            groups='erp_ecommerce_student.group_ecm_student_manager,sales_team.group_sale_manager',
            company_id=cls.company_b.id, company_ids=[(6, 0, [cls.company_b.id])],
        )
        cls.website = cls.env['website'].search([], limit=1)
        if cls.website:
            cls.website.write({'ecm_feature_enabled': True, 'ecm_ai_model_endpoint': 'http://ai-server:8000', 'ecm_ai_risk_threshold': 0.7})

    def _create_storable_product(self, sku='SKU-A', price=25.0, stock_qty=5.0, published=True):
        vals = {'name': f'Product {sku}', 'default_code': sku, 'list_price': price, 'sale_ok': True, 'is_published': published}
        if 'is_storable' in self.env['product.product']._fields:
            vals['type'] = 'consu'
            vals['is_storable'] = True
        else:
            vals['type'] = 'product'
        product = self.env['product.product'].create(vals)
        if stock_qty > 0:
            warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.company_a.id)], limit=1)
            if warehouse:
                self.env['stock.quant']._update_available_quantity(product, warehouse.lot_stock_id, stock_qty)
                product.invalidate_recordset()
        return product

    def _create_order(self, product, qty=2.0, price_unit=25.0, user=None, partner=None, pricelist=None):
        target_partner = partner or self.partner
        if pricelist is None:
            company = self.env.company
            pricelist = self.env['product.pricelist'].sudo().search([
                ('name', '=', 'ECM Test Base Pricelist'),
                ('currency_id', '=', company.currency_id.id),
                ('company_id', '=', company.id),
            ], limit=1)
            if not pricelist:
                pricelist = self.env['product.pricelist'].sudo().create({
                    'name': 'ECM Test Base Pricelist',
                    'currency_id': company.currency_id.id,
                    'company_id': company.id,
                })
        vals = {
            'partner_id': target_partner.id,
            'pricelist_id': pricelist.id,
            'order_line': [(0, 0, {'product_id': product.id, 'product_uom_qty': qty, 'price_unit': price_unit})],
        }
        if user:
            vals['user_id'] = user.id
        return self.env['sale.order'].create(vals)

    def _deliver_partial(self, order, deliver_qty):
        picking = order.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel'))[:1]
        self.assertTrue(picking)
        picking.action_assign()
        for move in picking.move_ids:
            move.quantity = deliver_qty
            if 'picked' in move._fields:
                move.picked = True
        res = picking.with_context(skip_backorder=True).button_validate()
        if isinstance(res, dict) and res.get('res_model') == 'stock.backorder.confirmation':
            wizard = self.env['stock.backorder.confirmation'].with_context(**res.get('context', {})).create({'pick_ids': [(4, picking.id)]})
            wizard.process()
        order.invalidate_recordset()

    def test_01_examples_happy_path_snapshot_and_confirm(self):
        product = self._create_storable_product('SKU-A-OK', price=25.0, stock_qty=5.0, published=True)
        order = self._create_order(product, qty=2.0, price_unit=25.0, user=self.user_a)
        snap = order.with_user(self.user_a).ecm_create_cart_snapshot('SNAP-HAPPY-01')
        snap.with_user(self.user_a).action_validate()
        self.assertEqual(snap.state, 'validated')
        self.assertFalse(snap.has_issues)
        self.assertAlmostEqual(snap.snapshot_amount_total, 50.0)
        self.assertAlmostEqual(snap.server_amount_total, 50.0)
        self.assertAlmostEqual(snap.price_diff_amount, 0.0)
        snap.with_user(self.user_a).action_confirm_snapshot()
        self.assertEqual(snap.state, 'confirmed')
        self.assertEqual(order.state, 'sale')
        self.assertTrue(order.ecm_price_snapshot)

    def test_02_examples_exception_stock_and_price_drift_preserves_order(self):
        product = self._create_storable_product('SKU-A-EX', price=26.0, stock_qty=1.0, published=True)
        order = self._create_order(product, qty=2.0, price_unit=25.0, user=self.user_a)
        orig_state, orig_total = order.state, order.amount_total
        orig_line_ids, orig_partner_id = order.order_line.ids, order.partner_id.id
        snap_v1 = order.with_user(self.user_a).ecm_create_cart_snapshot('SNAP-EX-V1')
        snap_v1.with_user(self.user_a).action_validate()
        self.assertEqual(snap_v1.state, 'rejected')
        issue_codes = {item['code'] for item in json.loads(snap_v1.issues_json)}
        self.assertIn('OUT_OF_STOCK', issue_codes)
        self.assertIn('PRICE_CHANGED', issue_codes)
        with self.assertRaises(UserError):
            snap_v1.with_user(self.user_a).action_confirm_snapshot()
        self.assertEqual(order.state, orig_state)
        self.assertEqual(order.amount_total, orig_total)
        self.assertEqual(order.order_line.ids, orig_line_ids)
        self.assertEqual(order.partner_id.id, orig_partner_id)
        self.assertEqual(snap_v1.order_id.id, order.id)
        self.assertFalse(order.picking_ids)
        self.assertFalse(order.invoice_ids)

    def test_03_examples_version_v1_to_v2_expires_stale_snapshot(self):
        product = self._create_storable_product('SKU-A-VER', price=26.0, stock_qty=3.0, published=True)
        order = self._create_order(product, qty=2.0, price_unit=26.0, user=self.user_a)
        snap_v1 = order.with_user(self.user_a).ecm_create_cart_snapshot('SNAP-VER-V1')
        snap_v1.with_user(self.user_a).action_validate()
        order.order_line[0].write({'product_uom_qty': 1.0})
        self.assertEqual(order.ecm_snapshot_version, 2)
        self.assertEqual(snap_v1.state, 'expired')
        with self.assertRaises(UserError):
            snap_v1.with_user(self.user_a).action_confirm_snapshot()
        snap_v2 = order.with_user(self.user_a).ecm_create_cart_snapshot('SNAP-VER-V2')
        snap_v2_same = order.with_user(self.user_a).ecm_create_cart_snapshot('SNAP-VER-V2')
        self.assertEqual(snap_v2.id, snap_v2_same.id)
        snap_v2.with_user(self.user_a).action_validate()
        snap_v2.with_user(self.user_a).action_confirm_snapshot()
        self.assertEqual(order.state, 'sale')

    def test_04_partial_delivery_and_return_refund_limits(self):
        product = self._create_storable_product('SKU-RET-01', price=100.0, stock_qty=5.0, published=True)
        order = self._create_order(product, qty=3.0, price_unit=100.0, user=self.user_a)
        order.action_confirm()
        self._deliver_partial(order, deliver_qty=2.0)
        self.assertEqual(order.ecm_fulfillment_status, 'partial')
        line = order.order_line[0]
        with self.assertRaises(ValidationError):
            self.env['erp.ecommerce.return.request'].with_user(self.user_a).create({'order_id': order.id, 'order_line_id': line.id, 'requested_qty': 3.0, 'requested_refund_amount': 300.0, 'reason': 'Over-return'})
        with self.assertRaises(ValidationError):
            self.env['erp.ecommerce.return.request'].with_user(self.user_a).create({'order_id': order.id, 'order_line_id': line.id, 'requested_qty': 1.0, 'requested_refund_amount': 999.0, 'reason': 'Over-refund'})
        ret = self.env['erp.ecommerce.return.request'].with_user(self.user_a).create({'order_id': order.id, 'order_line_id': line.id, 'requested_qty': 1.0, 'requested_refund_amount': 100.0, 'reason': 'Damaged'})
        with self.assertRaises(AccessError):
            ret.with_user(self.user_a).action_approve_return()
        ret.with_user(self.manager).action_approve_return()
        self.assertEqual(ret.return_state, 'approved')
        self.assertEqual(ret.refund_state, 'none')
        with self.assertRaises(UserError):
            ret.with_user(self.manager).action_request_refund(idempotency_key='RF-001')
        ret.with_user(self.user_a).action_mark_received()
        res1 = ret.with_user(self.manager).action_request_refund(idempotency_key='RF-001', provider_confirmed=False)
        self.assertEqual(res1['status'], 'pending_reconciliation')
        res2 = ret.with_user(self.manager).action_request_refund(idempotency_key='RF-001', provider_confirmed=False)
        self.assertEqual(res2['status'], 'already_pending')
        ret.with_user(self.manager).action_confirm_refund_reconciliation(provider_ref='GATEWAY-REF-99')
        self.assertEqual(ret.refund_state, 'refunded')
        self.assertEqual(order.ecm_payment_status, 'refunded')

    def test_05_multi_user_multi_company_and_rpc_tampering(self):
        product = self._create_storable_product('SKU-SEC-01', price=40.0, stock_qty=5.0, published=True)
        order_a = self._create_order(product, qty=1.0, price_unit=40.0, user=self.user_a)
        snap_a = order_a.with_user(self.user_a).ecm_create_cart_snapshot('SNAP-SEC-A')
        with self.assertRaises(AccessError):
            self.env['erp.ecommerce.cart.snapshot'].with_user(self.basic_user).search([])
        with self.assertRaises(AccessError):
            snap_a.with_user(self.user_b).read(['business_key'])
        with self.assertRaises(AccessError):
            snap_a.with_user(self.user_company_b).read(['business_key'])
        with self.assertRaises(UserError):
            snap_a.with_user(self.user_a).write({'state': 'confirmed'})
        with self.assertRaises(UserError):
            order_a.with_user(self.user_a).write({'ecm_price_snapshot': '{"amount_total": 0}'})
        with self.assertRaises(UserError):
            order_a.with_user(self.user_a).write({'ecm_snapshot_version': 99})

    def test_06_ai_run_allowlist_timeout_permission_revocation_and_optout(self):
        with self.assertRaises(ValidationError):
            self.env['website']._ecm_validate_internal_endpoint('https://api.openai.com/v1')
        product = self._create_storable_product('SKU-AI-01', price=50.0, stock_qty=5.0, published=True)
        partner_opt = self.env['res.partner'].create({'name': 'Consent Customer', 'ecm_ai_consent': True})
        order = self._create_order(product, qty=1.0, price_unit=50.0, user=self.user_a, partner=partner_opt)
        run_down = self.env['erp.ecommerce.ai.run'].with_user(self.user_a).create_or_get_run('ECM-AI-01', 'RUN-DOWN-01', {'query': 'laptop'}, order=order, partner=partner_opt)
        run_down.write({'max_retries': 1})
        with patch('requests.post', side_effect=requests.Timeout('AI timeout')):
            run_down.action_execute_run()
        self.assertEqual(run_down.state, 'failed')
        run_reco = self.env['erp.ecommerce.ai.run'].with_user(self.user_a).create_or_get_run('ECM-AI-02', 'RUN-RECO-01', {'partner_id': partner_opt.id}, order=order, partner=partner_opt)
        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = {'score': 0.88, 'model_version': 'reco-seq-v1', 'model_checksum': 'sha256:abc123', 'proposal': 'Top-10 personalized products'}
        with patch('requests.post', return_value=mock_resp):
            run_reco.action_execute_run()
        self.assertEqual(run_reco.state, 'done')
        proposal = run_reco.proposal_ids[:1]
        partner_opt.write({'ecm_ai_consent': False})
        self.assertEqual(proposal.state, 'expired')
        with self.assertRaises(UserError):
            proposal.with_user(self.user_a).action_accept()
        temp_user = new_test_user(self.env, login='ecm_temp_revoked_user', groups='erp_ecommerce_student.group_ecm_student_user,sales_team.group_sale_salesman')
        order_temp = self._create_order(product, qty=1.0, price_unit=50.0, user=temp_user, partner=partner_opt)
        run_revoked = self.env['erp.ecommerce.ai.run'].with_user(temp_user).create_or_get_run('ECM-AI-01', 'RUN-REVOKED-01', {'query': 'desk'}, order=order_temp)
        ecm_groups = (
            self.env.ref('erp_ecommerce_student.group_ecm_student_user')
            | self.env.ref('erp_ecommerce_student.group_ecm_student_manager')
            | self.env.ref('sales_team.group_sale_salesman')
            | self.env.ref('sales_team.group_sale_manager')
        )
        field_name = 'group_ids' if 'group_ids' in temp_user._fields else 'groups_id'
        temp_user.sudo().write({field_name: [(3, g.id) for g in ecm_groups]})
        with patch('requests.post', return_value=mock_resp):
            run_revoked.sudo().action_execute_run()
        self.assertEqual(run_revoked.sudo().state, 'expired')
        self.assertFalse(run_revoked.sudo().proposal_ids)

    def test_07_feature_kill_switch_without_uninstall(self):
        if not self.website:
            return
        product = self._create_storable_product('SKU-OFF-01', price=30.0, stock_qty=5.0, published=True)
        order = self._create_order(product, qty=1.0, price_unit=30.0, user=self.user_a)
        snap = order.with_user(self.user_a).ecm_create_cart_snapshot('SNAP-OFF-01')
        self.website.write({'ecm_feature_enabled': False})
        with self.assertRaises(UserError):
            snap.with_user(self.user_a).action_validate()
        with self.assertRaises(UserError):
            self.env['erp.ecommerce.ai.run'].with_user(self.user_a).create_or_get_run('ECM-AI-01', 'RUN-OFF-01', {'query': 'test'}, order=order)
        self.website.write({'ecm_feature_enabled': True})

    def test_08_legacy_ai_review_workflow_and_manual_confirm_guard(self):
        product = self._create_storable_product('SKU-LEG-01', price=75.0, stock_qty=5.0, published=True)
        order = self._create_order(product, qty=2.0, price_unit=75.0, user=self.user_a)
        with self.assertRaises(UserError):
            self.env['ecommerce.ai.review'].with_user(self.user_a).create({
                'order_id': order.id, 'task_code': 'ECM-AI-01', 'status': 'approved', 'proposal_summary': 'Bypass',
            })
        with self.assertRaises(AccessError):
            self.env['ecommerce.ai.review'].with_user(self.user_a).create({
                'order_id': order.id, 'task_code': 'ECM-AI-01', 'risk_score': 0.1, 'proposal_summary': 'Tamper score',
            })
        review = self.env['ecommerce.ai.review'].with_user(self.manager).create({
            'order_id': order.id, 'task_code': 'ECM-AI-01', 'risk_score': 0.9, 'proposal_summary': 'Flagged by legacy audit',
        })
        review.with_user(self.manager).action_flag()
        self.assertEqual(review.risk_level, 'high')
        self.assertEqual(review.order_amount_total, order.amount_total)
        with self.assertRaises(UserError):
            order.with_user(self.user_a).action_confirm()
        with self.assertRaises(AccessError):
            review.with_user(self.user_a).action_approve()
        review.with_user(self.manager).action_approve()
        self.assertFalse(order.ecm_requires_manual_review)
        order.with_user(self.user_a).action_confirm()
        self.assertEqual(order.state, 'sale')

    def test_09_sale_order_queue_ai_runs_payload_contract(self):
        product = self._create_storable_product('SKU-AI-Q-01', price=50.0, stock_qty=5.0, published=True)
        partner_q = self.env['res.partner'].create({'name': 'Queue Consent Customer', 'ecm_ai_consent': False})
        order = self._create_order(product, qty=2.0, price_unit=50.0, user=self.user_a, partner=partner_q)

        runs_first = order.with_user(self.user_a).ecm_queue_ai_runs()
        self.assertEqual(len(runs_first), 1)
        run_01 = runs_first[0]
        self.assertEqual(run_01.task_code, 'ECM-AI-01')
        payload_01 = json.loads(run_01.input_snapshot)
        self.assertEqual(
            set(payload_01.keys()),
            {'order_name', 'amount_total', 'line_count', 'total_qty', 'price_drift_ratio'},
        )
        self.assertEqual(payload_01['order_name'], order.name)
        self.assertEqual(payload_01['line_count'], 1)
        self.assertAlmostEqual(payload_01['total_qty'], 2.0)

        partner_q.write({'ecm_ai_consent': True})
        runs_second = order.with_user(self.user_a).ecm_queue_ai_runs()
        self.assertEqual(len(runs_second), 2)
        self.assertIn(run_01, runs_second)
        run_02 = runs_second.filtered(lambda r: r.task_code == 'ECM-AI-02')
        payload_02 = json.loads(run_02.input_snapshot)
        self.assertEqual(
            set(payload_02.keys()),
            {'order_name', 'amount_total', 'line_count', 'total_qty', 'is_new_customer'},
        )
        self.assertEqual(payload_02['is_new_customer'], 1)
        self.assertTrue(order.with_user(self.user_a).action_queue_ecm_ai_runs())

        mock_resp = MagicMock()
        mock_resp.raise_for_status.return_value = None
        mock_resp.json.return_value = {
            'task_code': 'ECM-AI-01',
            'score': 0.42,
            'model_version': 'v1.0',
            'model_checksum': 'sha256:testchecksum123',
            'abstained': False,
            'proposal': 'OK risk score',
        }
        with patch('requests.post', return_value=mock_resp):
            run_01.action_execute_run()
        self.assertEqual(run_01.state, 'done')
        self.assertEqual(run_01.model_checksum, 'sha256:testchecksum123')
        self.assertEqual(run_01.proposal_ids[:1].model_checksum, 'sha256:testchecksum123')

    def test_10_vnd_order_payload_normalized_to_usd(self):
        vnd = self.env.ref('base.VND', raise_if_not_found=False)
        if not vnd:
            self.skipTest('Currency VND not available in test database.')
        vnd = vnd.sudo()
        if not vnd.active:
            vnd.active = True
        order_company = self.user_a.company_id
        self.env['res.currency.rate'].sudo().search([
            ('currency_id', '=', vnd.id),
            ('company_id', 'in', [order_company.id, False]),
        ]).unlink()
        self.env['ir.config_parameter'].sudo().set_param(
            'erp_ecommerce_student.vnd_per_usd', '25000.0'
        )
        vnd_pricelist = self.env['product.pricelist'].sudo().create({
            'name': 'Test VND Pricelist',
            'currency_id': vnd.id,
            'company_id': order_company.id,
        })
        product = self._create_storable_product('SKU-AI-VND-01', price=500000.0, stock_qty=5.0, published=True)
        partner_v = self.env['res.partner'].create({'name': 'VND Customer', 'ecm_ai_consent': True})
        order = self.env['sale.order'].with_user(self.user_a).create({
            'partner_id': partner_v.id,
            'pricelist_id': vnd_pricelist.id,
            'order_line': [(0, 0, {
                'product_id': product.id,
                'product_uom_qty': 1.0,
                'price_unit': 500000.0,
            })],
        })
        self.assertEqual(order.currency_id, vnd)
        self.assertGreater(order.amount_total, 0.0)
        expected_usd = round(float(order.amount_total) / 25000.0, 2)
        payload_01 = order.with_user(self.user_a)._ecm_build_ai_payload('ECM-AI-01')
        payload_02 = order.with_user(self.user_a)._ecm_build_ai_payload('ECM-AI-02')
        self.assertAlmostEqual(payload_01['amount_total'], expected_usd, places=2)
        self.assertAlmostEqual(payload_02['amount_total'], expected_usd, places=2)
        self.assertLess(payload_01['amount_total'], 100.0)
