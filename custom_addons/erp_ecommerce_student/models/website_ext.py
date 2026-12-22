# -*- coding: utf-8 -*-
from urllib.parse import urlparse
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

ALLOWED_INTERNAL_AI_HOSTS = {'ai-server', 'localhost', '127.0.0.1'}


class Website(models.Model):
    _inherit = 'website'

    ecm_ai_model_endpoint = fields.Char(string='Internal AI Model Endpoint')
    ecm_ai_risk_threshold = fields.Float(string='AI Risk Threshold', default=0.7)
    ecm_feature_enabled = fields.Boolean(string='Enable ECM Custom Features', default=True)
    ecm_payment_webhook_secret = fields.Char(
        string='Payment Webhook Secret',
        groups='erp_ecommerce_student.group_ecm_student_manager,sales_team.group_sale_manager',
    )

    @api.constrains('ecm_ai_risk_threshold')
    def _check_ecm_ai_risk_threshold(self):
        for website in self:
            if website.ecm_ai_risk_threshold < 0.0 or website.ecm_ai_risk_threshold > 1.0:
                raise ValidationError(_('AI risk threshold must be between 0.0 and 1.0.'))

    @api.constrains('ecm_ai_model_endpoint')
    def _check_ecm_ai_model_endpoint(self):
        for website in self:
            if website.ecm_ai_model_endpoint:
                self._ecm_validate_internal_endpoint(website.ecm_ai_model_endpoint)

    @api.model
    def _ecm_validate_internal_endpoint(self, endpoint):
        url = (endpoint or '').strip()
        if any(ch in url for ch in ('\r', '\n', ' ', '\t')):
            raise ValidationError(_('AI endpoint must not contain whitespace or control characters.'))
        parsed = urlparse(url)
        try:
            parsed.port
        except ValueError as exc:
            raise ValidationError(_('AI endpoint has an invalid port.')) from exc
        if (
            parsed.scheme not in ('http', 'https')
            or parsed.hostname not in ALLOWED_INTERNAL_AI_HOSTS
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValidationError(
                _('AI endpoint must target an approved local/internal host (%s) without credentials, query, or fragment. External cloud APIs are prohibited.')
                % ', '.join(sorted(ALLOWED_INTERNAL_AI_HOSTS))
            )
        return url.rstrip('/')