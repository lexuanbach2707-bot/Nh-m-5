# -*- coding: utf-8 -*-
from unittest.mock import MagicMock, patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestEcmPr3Gaps(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env['res.company'].create({'name': 'ECM Gap Co A'})
        cls.company_b = cls.env['res.company'].create({'name': 'ECM Gap Co B'})
        cls.website = cls.env['website'].search([('company_id', '=', cls.company_a.id)], limit=1)
        if not cls.website:
            cls.website = cls.env['website'].create({
                'name': 'ECM Gap Website',
                'company_id': cls.company_a.id,
            })
        cls.website.sudo().write({
            'ecm_feature_enabled': True,
            'ecm_ai_model_endpoint': 'http://localhost:8000',
        })
        groups_sales = 'erp_ecommerce_student.group_ecm_student_user,sales_team.group_sale_salesman'
        cls.user_a = new_test_user(
            cls.env, login='ecm_gap_user_a', groups=groups_sales,
            company_id=cls.company_a.id, company_ids=[(6, 0, [cls.company_a.id])],
        )
        cls.user_b = new_test_user(
            cls.env, login='ecm_gap_user_b', groups=groups_sales,
            company_id=cls.company_a.id, company_ids=[(6, 0, [cls.company_a.id])],
        )
        cls.user_comp_b = new_test_user(
            cls.env, login='ecm_gap_user_comp_b', groups=groups_sales,
            company_id=cls.company_b.id, company_ids=[(6, 0, [cls.company_b.id])],
        )
        cls.product = cls.env['product.product'].create({
            'name': 'ECM Gap Product',
            'default_code': 'SKU-GAP-01',
            'list_price': 25.0,
            'sale_ok': True,
        })

    def _make_order(self, user, company):
        return self.env['sale.order'].with_company(company).create({
            'partner_id': user.partner_id.id,
            'user_id': user.id,
            'company_id': company.id,
            'website_id': self.website.id if company == self.company_a else False,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 1.0,
                'price_unit': 25.0,
            })],
        })

    def test_idempotency_does_not_leak_cross_company_or_other_owner(self):
        order_a = self._make_order(self.user_a, self.company_a)
        order_b_same_co = self._make_order(self.user_b, self.company_a)
        order_comp_b = self._make_order(self.user_comp_b, self.company_b)

        res_a = order_a.with_user(self.user_a).with_company(self.company_a).ecm_register_payment_idempotency('PAY-GAP-KEY-1')
        self.assertEqual(res_a['status'], 'accepted')

        res_b = order_b_same_co.with_user(self.user_b).with_company(self.company_a).ecm_register_payment_idempotency('PAY-GAP-KEY-1')
        self.assertEqual(res_b['status'], 'duplicate')
        self.assertFalse(res_b['order_id'])

        res_cb = order_comp_b.with_user(self.user_comp_b).with_company(self.company_b).ecm_register_payment_idempotency('PAY-GAP-KEY-1')
        self.assertEqual(res_cb['status'], 'duplicate')
        self.assertFalse(res_cb['order_id'])

    def test_endpoint_validation_blocks_bypass_vectors(self):
        website_model = self.env['website']
        for bad_url in (
            'http://user:pass@localhost:8000',
            'http://localhost:8000?next=https://evil.test',
            'http://localhost:8000#frag',
            'http://localhost:abc',
            'http://localhost:8000\nX-Test: 1',
            'https://api.openai.com/v1',
        ):
            with self.assertRaises(ValidationError):
                website_model._ecm_validate_internal_endpoint(bad_url)
        self.assertEqual(
            website_model._ecm_validate_internal_endpoint('http://localhost:8000/'),
            'http://localhost:8000',
        )

    def test_ai_run_blocks_redirect_and_skips_http_on_precheck_fail(self):
        order_a = self._make_order(self.user_a, self.company_a)
        run = self.env['erp.ecommerce.ai.run'].with_user(self.user_a).create_or_get_run(
            'ECM-AI-01', 'RUN-GAP-REDIR-01', {'query': 'chair'}, order=order_a,
        )
        run.sudo().write({'max_retries': 1})
        mock_redir = MagicMock()
        mock_redir.status_code = 302
        mock_redir.raise_for_status.return_value = None
        with patch('requests.post', return_value=mock_redir) as mock_post:
            run.sudo().action_execute_run()
        self.assertFalse(mock_post.call_args.kwargs.get('allow_redirects', True))
        self.assertEqual(run.sudo().state, 'failed')

        temp_user = new_test_user(
            self.env, login='ecm_gap_precheck_user',
            groups='erp_ecommerce_student.group_ecm_student_user,sales_team.group_sale_salesman',
            company_id=self.company_a.id, company_ids=[(6, 0, [self.company_a.id])],
        )
        order_temp = self._make_order(temp_user, self.company_a)
        run_pre = self.env['erp.ecommerce.ai.run'].with_user(temp_user).create_or_get_run(
            'ECM-AI-01', 'RUN-GAP-PRECHECK-01', {'query': 'desk'}, order=order_temp,
        )
        ecm_groups = (
            self.env.ref('erp_ecommerce_student.group_ecm_student_user')
            | self.env.ref('erp_ecommerce_student.group_ecm_student_manager')
            | self.env.ref('sales_team.group_sale_salesman')
            | self.env.ref('sales_team.group_sale_manager')
        )
        temp_user.sudo().write({'group_ids': [(3, g.id) for g in ecm_groups]})
        with patch('requests.post') as mock_post_pre:
            run_pre.sudo().action_execute_run()
        mock_post_pre.assert_not_called()
        self.assertEqual(run_pre.sudo().state, 'expired')
        self.assertFalse(run_pre.sudo().proposal_ids)

    def test_ai_run_mid_flight_revocation_and_company_mismatch(self):
        temp_user = new_test_user(
            self.env, login='ecm_gap_midflight_user',
            groups='erp_ecommerce_student.group_ecm_student_user,sales_team.group_sale_salesman',
            company_id=self.company_a.id, company_ids=[(6, 0, [self.company_a.id])],
        )
        order_temp = self._make_order(temp_user, self.company_a)
        run_mid = self.env['erp.ecommerce.ai.run'].with_user(temp_user).create_or_get_run(
            'ECM-AI-01', 'RUN-GAP-MID-01', {'query': 'lamp'}, order=order_temp,
        )
        ecm_groups = (
            self.env.ref('erp_ecommerce_student.group_ecm_student_user')
            | self.env.ref('erp_ecommerce_student.group_ecm_student_manager')
            | self.env.ref('sales_team.group_sale_salesman')
            | self.env.ref('sales_team.group_sale_manager')
        )

        def _revoke_during_http(*args, **kwargs):
            temp_user.sudo().write({'group_ids': [(3, g.id) for g in ecm_groups]})
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status.return_value = None
            resp.json.return_value = {
                'score': 0.9, 'model_version': 'v1', 'model_checksum': 'sha256:gap', 'proposal': 'test',
            }
            return resp

        with patch('requests.post', side_effect=_revoke_during_http):
            run_mid.sudo().action_execute_run()
        self.assertEqual(run_mid.sudo().state, 'expired')
        self.assertFalse(run_mid.sudo().proposal_ids)

        user_moved = new_test_user(
            self.env, login='ecm_gap_moved_user',
            groups='erp_ecommerce_student.group_ecm_student_user,sales_team.group_sale_salesman',
            company_id=self.company_a.id, company_ids=[(6, 0, [self.company_a.id])],
        )
        order_moved = self._make_order(user_moved, self.company_a)
        run_moved = self.env['erp.ecommerce.ai.run'].with_user(user_moved).create_or_get_run(
            'ECM-AI-01', 'RUN-GAP-MOVED-01', {'query': 'table'}, order=order_moved,
        )
        user_moved.sudo().write({
            'company_id': self.company_b.id,
            'company_ids': [(6, 0, [self.company_b.id])],
        })
        with patch('requests.post') as mock_post_moved:
            run_moved.sudo().action_execute_run()
        mock_post_moved.assert_not_called()
        self.assertEqual(run_moved.sudo().state, 'expired')

    def test_isolation_export_attachment_and_ai_models(self):
        order_a = self._make_order(self.user_a, self.company_a)
        snap_a = order_a.with_user(self.user_a).with_company(self.company_a).ecm_create_cart_snapshot('SNAP-GAP-A')
        att = self.env['ir.attachment'].with_user(self.user_a).create({
            'name': 'gap-secret.txt',
            'res_model': 'erp.ecommerce.cart.snapshot',
            'res_id': snap_a.id,
            'raw': b'secret-payload',
        })
        run_a = self.env['erp.ecommerce.ai.run'].with_user(self.user_a).create_or_get_run(
            'ECM-AI-01', 'RUN-GAP-ISO-01', {'query': 'sofa'}, order=order_a,
        )
        mock_ok = MagicMock()
        mock_ok.status_code = 200
        mock_ok.raise_for_status.return_value = None
        mock_ok.json.return_value = {
            'score': 0.85, 'model_version': 'v1', 'model_checksum': 'sha256:iso', 'proposal': 'Top match',
        }
        with patch('requests.post', return_value=mock_ok):
            run_a.sudo().action_execute_run()
        proposal_a = run_a.sudo().proposal_ids[:1]
        self.assertTrue(proposal_a)

        allow_export_group = self.env.ref('base.group_allow_export')
        for other in (self.user_b, self.user_comp_b):
            with self.assertRaises(UserError):
                snap_a.with_user(other).export_data(['business_key'])
            other.sudo().write({'group_ids': [(4, allow_export_group.id)]})
            with self.assertRaises(AccessError):
                snap_a.with_user(other).export_data(['business_key'])
            with self.assertRaises(AccessError):
                att.with_user(other).read(['name', 'raw'])
            with self.assertRaises(AccessError):
                run_a.with_user(other).read(['business_key'])
            with self.assertRaises(AccessError):
                run_a.with_user(other).export_data(['business_key'])
            with self.assertRaises(AccessError):
                proposal_a.with_user(other).read(['state'])
