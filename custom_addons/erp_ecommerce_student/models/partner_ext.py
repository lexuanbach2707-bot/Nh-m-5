# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class ResPartner(models.Model):
    _inherit = 'res.partner'

    ecm_ai_consent = fields.Boolean(
        string='AI Personalization Consent',
        default=False,
        copy=False,
        help='Customer opt-in consent for personalized recommendations (ECM-AI-02).',
    )
    ecm_ai_consent_updated_at = fields.Datetime(string='Consent Updated At', readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        now = fields.Datetime.now()
        cleaned = []
        for vals in vals_list:
            item = dict(vals)
            if 'ecm_ai_consent_updated_at' in item and not self.env.is_superuser():
                raise UserError(_('Consent timestamp is system-managed.'))
            if item.get('ecm_ai_consent'):
                item['ecm_ai_consent_updated_at'] = now
            cleaned.append(item)
        return super().create(cleaned)

    def write(self, vals):
        consent_changed = 'ecm_ai_consent' in vals
        if not consent_changed and 'ecm_ai_consent_updated_at' in vals and not self.env.is_superuser():
            raise UserError(_('Consent timestamp is system-managed.'))
        vals = dict(vals)
        if consent_changed:
            vals['ecm_ai_consent_updated_at'] = fields.Datetime.now()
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
                from .ai_run_proposal import _ecm_allow_run_transition
                with _ecm_allow_run_transition():
                    runs.write({
                        'state': 'expired',
                        'last_error': 'Customer opted out of AI personalization.',
                    })
        return res
