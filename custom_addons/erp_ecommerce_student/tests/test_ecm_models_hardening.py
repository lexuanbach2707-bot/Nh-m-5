# -*- coding: utf-8 -*-
from unittest.mock import MagicMock, patch
import requests
from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user, tagged
from ..models.ai_run_proposal import (
    _ecm_allow_proposal_lifecycle,
    _ecm_allow_run_transition,
)
from ..models.return_request import _ecm_allow_return_transition


@tagged('post_install', '-at_install')
class TestEcmModelsHardening(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company_a = cls.env.company
        cls.company_b = cls.env['res.company'].create({'name': 'ECM Audit Co B'})

        cls.website_a = cls.env['website'].search([('company_id', '=', cls.company_a.id)], limit=1)
        if not cls.website_a:
            cls.website_a = cls.env['website'].create({
                'name': 'ECM Audit Site A',
                'company_id': cls.company_a.id,
            })
        cls.website_a.write({
            'ecm_feature_enabled': True,
            'ecm_ai_model_endpoint': False,
        })

        cls.website_b = cls.env['website'].create({
            'name': 'ECM Audit Site B',
            'company_id': cls.company_b.id,
            'ecm_feature_enabled': True,
            'ecm_ai_model_endpoint': False,
        })

        cls.sales_user = new_test_user(
            cls.env,
            login='ecm_audit_sales',
            groups='sales_team.group_sale_salesman,erp_ecommerce_student.group_ecm_student_user',
            company_id=cls.company_a.id,
            company_ids=[Command.set([cls.company_a.id])],
        )
        cls.manager = new_test_user(
            cls.env,
            login='ecm_audit_mgr',
            groups='sales_team.group_sale_manager,erp_ecommerce_student.group_ecm_student_manager',
            company_id=cls.company_a.id,
            company_ids=[Command.set([cls.company_a.id])],
        )
        cls.portal_user = new_test_user(
            cls.env,
            login='ecm_audit_portal',
            groups='base.group_portal',
            company_id=cls.company_a.id,
            company_ids=[Command.set([cls.company_a.id])],
        )

        cls.partner_a = cls.env['res.partner'].create({
            'name': 'ECM Audit Customer A',
            'company_id': cls.company_a.id,
            'ecm_ai_consent': True,
        })
        cls.partner_b = cls.env['res.partner'].create({
            'name': 'ECM Audit Customer B',
            'company_id': cls.company_b.id,
            'ecm_ai_consent': True,
        })

        cls.product_a = cls.env['product.product'].with_company(cls.company_a).create({
            'name': 'ECM Audit Service A',
            'type': 'service',
            'list_price': 100.0,
        })
        cls.product_b = cls.env['product.product'].with_company(cls.company_b).create({
            'name': 'ECM Audit Service B',
            'type': 'service',
            'list_price': 100.0,
        })

        cls.order_a = cls.env['sale.order'].with_company(cls.company_a).create({
            'partner_id': cls.partner_a.id,
            'company_id': cls.company_a.id,
            'website_id': cls.website_a.id,
            'user_id': cls.sales_user.id,
            'order_line': [Command.create({
                'product_id': cls.product_a.id,
                'product_uom_qty': 2.0,
            })],
        })
        cls.order_b = cls.env['sale.order'].with_company(cls.company_b).create({
            'partner_id': cls.partner_b.id,
            'company_id': cls.company_b.id,
            'website_id': cls.website_b.id,
            'order_line': [Command.create({
                'product_id': cls.product_b.id,
                'product_uom_qty': 2.0,
            })],
        })

    def test_01_website_ssrf_and_non_finite_threshold(self):
        for bad_val in (float('nan'), float('inf'), float('-inf')):
            with self.assertRaises(ValidationError):
                self.website_a.write({'ecm_ai_risk_threshold': bad_val})

        self.website_a.write({'ecm_ai_risk_threshold': 0.5})
        self.assertEqual(self.website_a.ecm_ai_risk_threshold, 0.5)

        validator = self.env['website']._ecm_validate_internal_endpoint
        bad_urls = (
            None,
            123,
            '',
            '   ',
            'http://localhost:8000\x00',
            'http://localhost:8000\x0b',
            'http://localhost\\@evil.com',
            'http://@localhost:8000',
            'http://user:pass@localhost:8000',
            'http://localhost:8000/predict;x=1',
            'http://localhost:8000?a=1',
            'http://localhost:8000#frag',
            'http://localhost:0',
            'http://localhost:70000',
            'https://api.openai.com/v1',
        )
        for url in bad_urls:
            with self.assertRaises(ValidationError, msg=f'Should reject {url!r}'):
                validator(url)

        self.assertEqual(validator('http://127.0.0.1:8000/'), 'http://127.0.0.1:8000')

    def test_02_partner_consent_timestamp_and_opt_out(self):
        partner_mgr = self.env['res.partner'].with_user(self.manager).with_context(
            allowed_company_ids=[self.company_a.id]
        )
        with self.assertRaises(UserError):
            partner_mgr.create({
                'name': 'Forged TS Partner',
                'ecm_ai_consent': True,
                'ecm_ai_consent_updated_at': '2020-01-01 00:00:00',
            })

        partner = partner_mgr.create({
            'name': 'ECM OptOut Partner',
            'company_id': self.company_a.id,
            'ecm_ai_consent': True,
        })
        self.assertTrue(partner.ecm_ai_consent_updated_at)

        copied = partner.copy()
        self.assertFalse(copied.ecm_ai_consent)
        self.assertFalse(copied.ecm_ai_consent_updated_at)

        with self.assertRaises(UserError):
            partner.write({'ecm_ai_consent_updated_at': '2020-01-01 00:00:00'})

        run = self.env['erp.ecommerce.ai.run'].with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        ).create_or_get_run(
            'ECM-AI-02',
            'MOD-OPT-OUT-01',
            {'partner_id': partner.id},
            partner=partner,
        )
        with _ecm_allow_proposal_lifecycle():
            prop = self.env['erp.ecommerce.ai.proposal'].create({
                'run_id': run.id,
                'task_code': 'ECM-AI-02',
                'company_id': self.company_a.id,
                'owner_id': self.sales_user.id,
                'partner_id': partner.id,
                'source_version': 1,
                'cutoff_at': run.cutoff_at,
                'input_snapshot': run.input_snapshot,
                'model_version': 'local-v1',
                'model_checksum': 'chk-1',
                'confidence_score': 0.6,
                'output_json': '{"score": 0.6}',
                'reason_text': 'reco',
                'state': 'proposed',
            })

        partner.write({'ecm_ai_consent': False})
        self.assertEqual(run.state, 'expired')
        self.assertEqual(prop.state, 'expired')

    def test_03_ai_review_rpc_bypass_idor_and_immutability(self):
        review_sales = self.env['ecommerce.ai.review'].with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        )
        review_mgr = self.env['ecommerce.ai.review'].with_user(self.manager).with_context(
            allowed_company_ids=[self.company_a.id]
        )

        with self.assertRaises(UserError):
            review_sales.with_context(ecm_allow_status_transition=True).create({
                'order_id': self.order_a.id,
                'task_code': 'ECM-AI-01',
                'status': 'approved',
                'proposal_summary': 'spoof',
            })

        with self.assertRaises(AccessError):
            review_sales.create({
                'order_id': self.order_b.id,
                'task_code': 'ECM-AI-01',
                'proposal_summary': 'idor',
            })

        with self.assertRaises(ValidationError):
            review_mgr.create({
                'order_id': self.order_a.id,
                'task_code': 'ECM-AI-01',
                'risk_score': float('nan'),
                'proposal_summary': 'nan',
            })

        review = review_mgr.create({
            'order_id': self.order_a.id,
            'task_code': 'ECM-AI-01',
            'risk_score': 0.3,
            'proposal_summary': 'Valid finding',
        })
        with self.assertRaises(UserError):
            review.with_context(ecm_allow_status_transition=True).write({'status': 'approved'})
        with self.assertRaises(UserError):
            review.with_context(ecm_allow_status_transition=True).write({'order_id': self.order_b.id})

        review.action_approve()
        self.assertEqual(review.status, 'approved')
        with self.assertRaises(UserError):
            review.write({'proposal_summary': 'tampered'})

        review.action_reset_pending()
        self.assertEqual(review.status, 'pending')
        review.write({'proposal_summary': 'updated finding'})
        self.assertEqual(review.proposal_summary, 'updated finding')

    def test_04_return_request_security_and_refund_idempotency(self):
        self.order_a.action_confirm()
        self.order_b.action_confirm()
        line_a = self.order_a.order_line[0]
        line_b = self.order_b.order_line[0]
        line_a.sudo().write({'qty_delivered': 2.0})
        unit_total = float(line_a.price_total) / float(line_a.product_uom_qty)

        rr_sales = self.env['erp.ecommerce.return.request'].with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        )
        rr_mgr_env = self.env['erp.ecommerce.return.request'].with_user(self.manager).with_context(
            allowed_company_ids=[self.company_a.id]
        )

        with self.assertRaises(UserError):
            rr_sales.with_context(ecm_allow_return_transition=True).create({
                'order_id': self.order_a.id,
                'order_line_id': line_a.id,
                'requested_qty': 1.0,
                'requested_refund_amount': unit_total,
                'reason': 'spoof state',
                'return_state': 'approved',
            })
        with self.assertRaises(UserError):
            rr_sales.create({
                'order_id': self.order_a.id,
                'order_line_id': line_a.id,
                'requested_qty': 1.0,
                'requested_refund_amount': unit_total,
                'reason': 'spoof key',
                'refund_idempotency_key': 'FAKE-KEY',
            })
        with self.assertRaises(UserError):
            rr_sales.create({
                'order_id': self.order_a.id,
                'order_line_id': line_a.id,
                'requested_qty': 1.0,
                'requested_refund_amount': unit_total,
                'reason': 'spoof name',
                'name': 'RET-FAKE-1',
            })
        with self.assertRaises(AccessError):
            rr_sales.create({
                'order_id': self.order_a.id,
                'order_line_id': line_a.id,
                'requested_qty': 1.0,
                'requested_refund_amount': unit_total,
                'reason': 'spoof owner',
                'owner_id': self.manager.id,
            })
        with self.assertRaises(AccessError):
            rr_sales.create({
                'order_id': self.order_b.id,
                'order_line_id': line_b.id,
                'requested_qty': 1.0,
                'requested_refund_amount': unit_total,
                'reason': 'idor order_b',
            })
        with self.assertRaises(ValidationError):
            rr_sales.create({
                'order_id': self.order_a.id,
                'order_line_id': line_a.id,
                'requested_qty': float('nan'),
                'requested_refund_amount': unit_total,
                'reason': 'nan qty',
            })
        with self.assertRaises(ValidationError):
            rr_sales.create({
                'order_id': self.order_a.id,
                'order_line_id': line_a.id,
                'requested_qty': 1.0,
                'requested_refund_amount': float('inf'),
                'reason': 'inf amount',
            })
        with self.assertRaises(ValidationError):
            rr_sales.create({
                'order_id': self.order_a.id,
                'order_line_id': line_a.id,
                'requested_qty': 1.0,
                'requested_refund_amount': unit_total * 2.0,
                'reason': 'over proportional refund',
            })

        ret1 = rr_sales.create({
            'order_id': self.order_a.id,
            'order_line_id': line_a.id,
            'requested_qty': 1.0,
            'requested_refund_amount': unit_total,
            'reason': 'Damaged item 1',
        })
        ret1_mgr = ret1.with_user(self.manager).with_context(allowed_company_ids=[self.company_a.id])
        ret1_mgr.action_approve_return()

        with self.assertRaises(UserError):
            ret1.write({'reason': 'tampered after approval'})
        with self.assertRaises(AccessError):
            ret1.write({'decision_note': 'non-manager note'})
        with self.assertRaises(AccessError):
            ret1.with_user(self.portal_user).action_mark_received()

        ret1.action_mark_received()
        self.assertEqual(ret1.return_state, 'received')

        ret2 = rr_mgr_env.create({
            'order_id': self.order_a.id,
            'order_line_id': line_a.id,
            'requested_qty': 1.0,
            'requested_refund_amount': unit_total,
            'reason': 'Damaged item 2',
        })
        self.assertAlmostEqual(ret2.eligible_qty, 1.0, places=2)
        ret2.action_approve_return()

        with self.assertRaises(ValidationError):
            (ret1_mgr | ret2).action_request_refund(idempotency_key='SHARED-KEY')
        with self.assertRaises(ValidationError):
            ret1_mgr.action_request_refund(idempotency_key='   ')
        with self.assertRaises(ValidationError):
            ret1_mgr.action_request_refund(idempotency_key=123)
        with self.assertRaises(ValidationError):
            ret1_mgr.action_request_refund(idempotency_key='KEY-001', provider_ref=123)

        self.assertEqual(
            ret1_mgr.action_request_refund(idempotency_key='KEY-001')['status'],
            'pending_reconciliation',
        )
        self.assertEqual(
            ret1_mgr.action_request_refund(idempotency_key='KEY-001')['status'],
            'already_pending',
        )
        with self.assertRaises(UserError):
            ret1_mgr.action_request_refund(idempotency_key='KEY-DIFFERENT')

        with self.assertRaises(UserError):
            ret1_mgr.action_confirm_refund_reconciliation(provider_ref='   ')
        with self.assertRaises(ValidationError):
            ret1_mgr.action_confirm_refund_reconciliation(provider_ref=123)

        self.assertTrue(ret1_mgr.action_confirm_refund_reconciliation(provider_ref='REF-OK-001'))
        self.assertEqual(ret1.refund_state, 'refunded')
        self.assertEqual(ret1.refund_reference, 'REF-OK-001')
        self.assertEqual(
            ret1_mgr.action_request_refund(idempotency_key='KEY-001')['status'],
            'already_refunded',
        )

        with _ecm_allow_return_transition():
            ret2.write({'refund_state': 'pending'})
        with self.assertRaises(UserError):
            ret2.action_confirm_refund_reconciliation(provider_ref='REF-UNRECEIVED')

    def test_05_ai_run_and_proposal_hardening(self):
        self.website_a.write({'ecm_ai_model_endpoint': 'http://localhost:8000'})
        run_sales = self.env['erp.ecommerce.ai.run'].with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        )

        with self.assertRaises(ValidationError):
            run_sales.create_or_get_run('INVALID', 'MOD-BAD-TASK', {}, order=self.order_a)
        with self.assertRaises(ValidationError):
            run_sales.create_or_get_run('ECM-AI-01', '   ', {}, order=self.order_a)
        with self.assertRaises(ValidationError):
            run_sales.create_or_get_run('ECM-AI-01', 'MOD-NAN-IN', {'x': float('nan')}, order=self.order_a)
        with self.assertRaises(AccessError):
            run_sales.create_or_get_run('ECM-AI-01', 'MOD-IDOR', {}, order=self.order_b)
        with self.assertRaises(ValidationError):
            run_sales.create_or_get_run('ECM-AI-01', 'MOD-CROSS-CO', {}, order=self.order_a, partner=self.partner_b)

        with self.assertRaises(UserError):
            run_sales.with_context(ecm_allow_run_transition=True).create({
                'task_code': 'ECM-AI-01',
                'business_key': 'MOD-SPOOF-RUN',
                'input_snapshot': '{}',
                'state': 'done',
            })
        with self.assertRaises(ValidationError):
            run_sales.create({
                'task_code': 'ECM-AI-01',
                'business_key': 'MOD-MAX-RETRY',
                'input_snapshot': '{}',
                'max_retries': 25,
            })
        with self.assertRaises(ValidationError):
            run_sales.create({
                'task_code': 'ECM-AI-01',
                'business_key': 'MOD-BAD-JSON',
                'input_snapshot': '{"x": NaN}',
            })

        def _make_resp(payload):
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status.return_value = None
            resp.json.return_value = payload
            return resp

        patch_target = 'odoo.addons.erp_ecommerce_student.models.ai_run_proposal.requests.post'

        run_nan = run_sales.create_or_get_run('ECM-AI-01', 'MOD-SCORE-NAN', {'k': 1}, order=self.order_a)
        run_nan.write({'max_retries': 1})
        with patch(patch_target, return_value=_make_resp({'score': float('nan'), 'proposal': 'bad'})):
            run_nan.action_execute_run()
        self.assertEqual(run_nan.state, 'failed')
        self.assertFalse(run_nan.proposal_ids)

        run_bool = run_sales.create_or_get_run('ECM-AI-01', 'MOD-SCORE-BOOL', {'k': 2}, order=self.order_a)
        run_bool.write({'max_retries': 1})
        with patch(patch_target, return_value=_make_resp({'score': True, 'proposal': 'bool'})):
            run_bool.action_execute_run()
        self.assertEqual(run_bool.state, 'failed')
        self.assertFalse(run_bool.proposal_ids)

        run_ok = run_sales.create_or_get_run('ECM-AI-01', 'MOD-RUN-OK', {'k': 3}, order=self.order_a)
        with patch(
            patch_target,
            return_value=_make_resp({'score': 0.8, 'proposal': 'ok', 'model_version': 'v1', 'model_checksum': 'chk-ok'}),
        ):
            run_ok.action_execute_run()
        self.assertEqual(run_ok.state, 'done')
        self.assertEqual(len(run_ok.proposal_ids), 1)
        self.assertAlmostEqual(run_ok.proposal_ids[0].confidence_score, 0.8, places=4)

        with _ecm_allow_run_transition():
            run_ok.write({'state': 'queued'})
        with patch(patch_target) as mock_post:
            run_ok.action_execute_run()
            mock_post.assert_not_called()
        self.assertEqual(run_ok.state, 'done')
        self.assertEqual(len(run_ok.proposal_ids), 1)

        run_running = run_sales.create_or_get_run('ECM-AI-01', 'MOD-RUNNING', {'k': 4}, order=self.order_a)
        with _ecm_allow_run_transition():
            run_running.write({'state': 'running'})
        with patch(patch_target) as mock_post:
            run_running.action_execute_run()
            mock_post.assert_not_called()

        prop = run_ok.proposal_ids[0].with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        )
        with self.assertRaises(UserError):
            self.env['erp.ecommerce.ai.proposal'].with_user(self.sales_user).with_context(
                ecm_allow_proposal_lifecycle=True
            ).create({
                'run_id': run_ok.id,
                'task_code': 'ECM-AI-01',
                'company_id': self.company_a.id,
                'owner_id': self.sales_user.id,
                'cutoff_at': run_ok.cutoff_at,
            })
        with self.assertRaises(UserError):
            prop.with_context(ecm_allow_proposal_lifecycle=True).write({'state': 'accepted'})
        with self.assertRaises(ValidationError):
            prop.action_accept(reason=123)
        prop.action_accept(reason='Looks good')
        self.assertEqual(prop.state, 'accepted')
        self.assertEqual(prop.decision_reason, 'Looks good')
        with self.assertRaises(UserError):
            prop.write({'decision_reason': 'Edited after finalize'})

        run_cron_1 = run_sales.create_or_get_run('ECM-AI-01', 'MOD-CRON-1', {'k': 5}, order=self.order_a)
        run_cron_2 = run_sales.create_or_get_run('ECM-AI-01', 'MOD-CRON-2', {'k': 6}, order=self.order_a)
        with patch(
            patch_target,
            side_effect=[
                RuntimeError('unexpected boom'),
                _make_resp({'score': 0.4, 'proposal': 'cron ok', 'model_version': 'v1', 'model_checksum': 'chk-c'}),
            ],
        ):
            with self.assertLogs('odoo.addons.erp_ecommerce_student.models.ai_run_proposal', level='ERROR'):
                self.env['erp.ecommerce.ai.run']._cron_process_ai_runs()
        (run_cron_1 | run_cron_2).invalidate_recordset(['state'])
        self.assertEqual(sorted([run_cron_1.state, run_cron_2.state]), ['done', 'queued'])

    def test_06_cart_snapshot_and_sale_order_context_guards(self):
        snap_sales = self.env['erp.ecommerce.cart.snapshot'].with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        )
        so_sales = self.order_a.with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        )
        so_sales_env = self.env['sale.order'].with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        )

        # Cart snapshot: chan gia mao context RPC, gia mao name, IDOR cheo cong ty
        with self.assertRaises(UserError):
            snap_sales.with_context(ecm_allow_snapshot_lifecycle=True).create({
                'order_id': self.order_a.id,
                'business_key': 'MOD-SNAP-SPOOF',
                'state': 'confirmed',
            })
        with self.assertRaises(UserError):
            snap_sales.create({
                'order_id': self.order_a.id,
                'business_key': 'MOD-SNAP-NAME',
                'name': 'SNAP-FAKE-1',
            })
        with self.assertRaises(AccessError):
            snap_sales.create({
                'order_id': self.order_b.id,
                'business_key': 'MOD-SNAP-IDOR',
            })

        snap = snap_sales.create({
            'order_id': self.order_a.id,
            'business_key': 'MOD-SNAP-01',
            'source_version': so_sales.ecm_snapshot_version,
            'expected_version': so_sales.ecm_snapshot_version,
        })
        with self.assertRaises(UserError):
            snap.with_context(ecm_allow_snapshot_lifecycle=True).write({'state': 'confirmed'})
        with self.assertRaises(UserError):
            snap.write({'name': 'SNAP-EDITED'})

        snap.action_validate(check_published=False)
        self.assertEqual(snap.state, 'validated', msg=snap.issues_json)
        with self.assertRaises(AccessError):
            snap.with_user(self.portal_user).action_expire()
        snap.action_expire()
        self.assertEqual(snap.state, 'expired')

        # Sale order: chan gia mao 3 co ecm_allow_* tren create & write
        with self.assertRaises(UserError):
            so_sales_env.with_context(ecm_allow_snapshot_write=True).create({
                'partner_id': self.partner_a.id,
                'ecm_price_snapshot': '{}',
            })
        with self.assertRaises(UserError):
            so_sales_env.with_context(ecm_allow_idempotency_write=True).create({
                'partner_id': self.partner_a.id,
                'ecm_payment_idempotency_key': 'FAKE-KEY',
            })
        with self.assertRaises(UserError):
            so_sales_env.with_context(ecm_allow_version_write=True).create({
                'partner_id': self.partner_a.id,
                'ecm_snapshot_version': 9,
            })
        with self.assertRaises(UserError):
            so_sales.with_context(ecm_allow_snapshot_write=True).write({'ecm_price_snapshot': '{}'})
        with self.assertRaises(UserError):
            so_sales.with_context(ecm_allow_idempotency_write=True).write({'ecm_payment_idempotency_key': 'FAKE-KEY'})
        with self.assertRaises(UserError):
            so_sales.with_context(ecm_allow_version_write=True).write({'ecm_snapshot_version': 9})

        # Idempotency key rong/khoang trang phai bi chan
        with self.assertRaises(UserError):
            so_sales.ecm_register_payment_idempotency('   ')
        with self.assertRaises(UserError):
            so_sales.ecm_register_payment_idempotency(True)
        self.assertEqual(so_sales.ecm_register_payment_idempotency('KEY-SO-CTX-01')['status'], 'accepted')

        # ecm_skip_version_bump khong con bo qua duoc tang version (ca sale.order va sale.order.line)
        line = so_sales.order_line[0]
        v0 = so_sales.ecm_snapshot_version
        so_sales.with_context(ecm_skip_version_bump=True).write({
            'order_line': [Command.update(line.id, {'product_uom_qty': 3.0})],
        })
        self.assertGreater(so_sales.ecm_snapshot_version, v0)
        v1 = so_sales.ecm_snapshot_version
        line.with_context(ecm_skip_version_bump=True).write({'product_uom_qty': 4.0})
        self.assertGreater(so_sales.ecm_snapshot_version, v1)

        # Cross-file guard: action_confirm_snapshot ghi duoc ecm_price_snapshot qua ContextVar
        self.product_a.product_tmpl_id.sudo().write({'is_published': True})
        snap2 = snap_sales.create({
            'order_id': self.order_a.id,
            'business_key': 'MOD-SNAP-CONFIRM-01',
            'source_version': so_sales.ecm_snapshot_version,
            'expected_version': so_sales.ecm_snapshot_version,
        })
        snap2.action_validate(check_published=True)
        self.assertEqual(snap2.state, 'validated', msg=snap2.issues_json)
        snap2_mgr = snap2.with_user(self.manager).with_context(allowed_company_ids=[self.company_a.id])
        snap2_mgr.action_confirm_snapshot()
        self.assertEqual(snap2.state, 'confirmed')
        self.assertTrue(self.order_a.ecm_price_snapshot)

        # ecm_allow_fulfillment_reset khong con ha trang thai delivered qua RPC
        order_a_mgr = self.order_a.with_user(self.manager).with_context(allowed_company_ids=[self.company_a.id])
        order_a_mgr.order_line[0].sudo().write({'qty_delivered': 4.0})
        order_a_mgr.flush_recordset()
        self.assertEqual(order_a_mgr.ecm_fulfillment_status, 'delivered')
        order_a_mgr.order_line[0].sudo().with_context(ecm_allow_fulfillment_reset=True).write({'qty_delivered': 0.0})
        order_a_mgr.flush_recordset()
        self.assertEqual(order_a_mgr.ecm_fulfillment_status, 'delivered')

    def test_07_server_price_respects_pricelist(self):
        disc_pl = self.env['product.pricelist'].sudo().create({
            'name': 'ECM Test 10pct Discount',
            'currency_id': self.company_a.currency_id.id,
            'company_id': self.company_a.id,
            'item_ids': [Command.create({
                'applied_on': '3_global',
                'compute_price': 'percentage',
                'percent_price': 10.0,
            })],
        })
        disc_order = self.env['sale.order'].with_company(self.company_a).create({
            'partner_id': self.partner_a.id,
            'company_id': self.company_a.id,
            'website_id': self.website_a.id,
            'user_id': self.sales_user.id,
            'pricelist_id': disc_pl.id,
            'order_line': [Command.create({
                'product_id': self.product_a.id,
                'product_uom_qty': 1.0,
            })],
        })
        self.assertAlmostEqual(disc_order.order_line[0].price_unit, 90.0, places=2)
        snap_sales = self.env['erp.ecommerce.cart.snapshot'].with_user(self.sales_user).with_context(
            allowed_company_ids=[self.company_a.id]
        )
        ok_snap = snap_sales.create({
            'order_id': disc_order.id,
            'business_key': 'MOD-SNAP-PL-OK',
            'source_version': disc_order.ecm_snapshot_version,
            'expected_version': disc_order.ecm_snapshot_version,
        })
        ok_snap.action_validate(check_published=False)
        self.assertEqual(ok_snap.state, 'validated', msg=ok_snap.issues_json)
        self.assertAlmostEqual(ok_snap.server_amount_total, 90.0, places=2)

        disc_order.order_line[0].sudo().write({'price_unit': 80.0})
        bad_snap = snap_sales.create({
            'order_id': disc_order.id,
            'business_key': 'MOD-SNAP-PL-TAMPER',
            'source_version': disc_order.ecm_snapshot_version,
            'expected_version': disc_order.ecm_snapshot_version,
        })
        bad_snap.action_validate(check_published=False)
        self.assertEqual(bad_snap.state, 'rejected')
        self.assertIn('PRICE_CHANGED', bad_snap.issues_json or '')
        self.assertAlmostEqual(bad_snap.snapshot_amount_total, 80.0, places=2)
        self.assertAlmostEqual(bad_snap.server_amount_total, 90.0, places=2)
