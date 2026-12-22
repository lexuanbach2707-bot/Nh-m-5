# -*- coding: utf-8 -*-
from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    ecm_ai_consent = fields.Boolean(
        string='AI Personalization Consent',
        default=False,
        help='Customer opt-in consent for personalized recommendations (ECM-AI-02).',
    )
    ecm_ai_consent_updated_at = fields.Datetime(string='Consent Updated At', readonly=True)

    def write(self, vals):
        consent_changed = 'ecm_ai_consent' in vals
        if consent_changed:
            vals = dict(vals, ecm_ai_consent_updated_at=fields.Datetime.now())
        res = super().write(vals)
        if consent_changed and not vals.get('ecm_ai_consent'):
            proposals = self.env['erp.ecommerce.ai.proposal'].sudo().search([
                ('partner_id', 'in', self.ids),
                ('task_code', '=', 'ECM-AI-02'),
                ('state', '=', 'proposed'),
            ])
            if proposals:
                proposals.action_expire(reason='Customer opted out of AI personalization.')
            runs = self.env['erp.ecommerce.ai.run'].sudo().search([
                ('partner_id', 'in', self.ids),
                ('task_code', '=', 'ECM-AI-02'),
                ('state', 'in', ('queued', 'running')),
            ])
            if runs:
                runs.with_context(ecm_allow_run_transition=True).write({
                    'state': 'expired',
                    'last_error': 'Customer opted out of AI personalization.',
                })
        return res