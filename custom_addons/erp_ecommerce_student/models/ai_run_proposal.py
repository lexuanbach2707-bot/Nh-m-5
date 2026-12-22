# -*- coding: utf-8 -*-
import json
import requests
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class EcommerceAiRun(models.Model):
    _name = 'erp.ecommerce.ai.run'
    _description = 'Ecommerce AI Async Run (ECM-AI-01/02)'
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Run Reference', default='New', readonly=True, copy=False)
    task_code = fields.Selection(
        [('ECM-AI-01', 'ECM-AI-01: Price Drift Risk'), ('ECM-AI-02', 'ECM-AI-02: New Customer Order Risk')],
        required=True, index=True,
    )
    business_key = fields.Char(string='Idempotency Business Key', required=True, index=True, copy=False)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True, index=True)
    owner_id = fields.Many2one('res.users', string='Requested By', default=lambda self: self.env.user, required=True, index=True)
    order_id = fields.Many2one('sale.order', ondelete='set null', index=True)
    partner_id = fields.Many2one('res.partner', ondelete='set null', index=True)
    source_version = fields.Integer(string='Source Version', required=True, default=1)
    cutoff_at = fields.Datetime(string='Feature Cutoff', default=fields.Datetime.now, required=True)
    input_snapshot = fields.Text(string='Input Snapshot (JSON)', required=True)
    model_version = fields.Char(string='Model Version', readonly=True)
    model_checksum = fields.Char(string='Model Checksum', readonly=True)
    attempt_count = fields.Integer(string='Attempts', default=0, readonly=True)
    max_retries = fields.Integer(string='Max Retries', default=3, required=True)
    last_error = fields.Text(string='Last Error', readonly=True)
    state = fields.Selection(
        [('queued', 'Queued'), ('running', 'Running'), ('done', 'Done'), ('failed', 'Failed'), ('expired', 'Expired')],
        default='queued', required=True, index=True,
    )
    proposal_ids = fields.One2many('erp.ecommerce.ai.proposal', 'run_id', string='Proposals')

    _business_key_unique = models.Constraint(
        'UNIQUE(business_key)',
        'AI run business_key must be unique.',
    )

    @api.constrains('business_key')
    def _check_unique_business_key(self):
        for rec in self:
            dup = self.sudo().search_count([('business_key', '=', rec.business_key), ('id', '!=', rec.id)])
            if dup:
                raise ValidationError(_('AI run business_key must be unique.'))

    @api.constrains('max_retries', 'source_version')
    def _check_positive_config(self):
        for rec in self:
            if rec.max_retries < 1:
                raise ValidationError(_('Max retries must be at least 1.'))
            if rec.source_version < 1:
                raise ValidationError(_('Source version must be at least 1.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('ecm_allow_run_transition'):
            for vals in vals_list:
                if vals.get('state') not in (None, 'queued'):
                    raise UserError(_('Initial AI run state must be queued.'))
                if vals.get('attempt_count', 0) != 0 or vals.get('model_version') or vals.get('model_checksum'):
                    raise UserError(_('AI run execution fields are system-managed.'))
        records = super().create(vals_list)
        for rec in records:
            if rec.name == 'New':
                rec.with_context(ecm_allow_run_transition=True).write({'name': f'RUN-{rec.task_code}-{rec.id}'})
        return records

    def write(self, vals):
        protected = {
            'state', 'attempt_count', 'model_version', 'model_checksum', 'last_error',
            'business_key', 'input_snapshot', 'source_version', 'cutoff_at',
            'task_code', 'company_id', 'owner_id', 'order_id', 'partner_id',
        }
        if not self.env.context.get('ecm_allow_run_transition') and any(k in vals for k in protected):
            raise UserError(_('AI run lifecycle and provenance fields are system-managed.'))
        return super().write(vals)

    @api.model
    def create_or_get_run(self, task_code, business_key, input_payload, order=None, partner=None):
        website = ((order.website_id if order else False) or self.env['website'].sudo().search([], limit=1)).sudo()
        if website and not website.ecm_feature_enabled:
            raise UserError(_('Ecommerce custom features are currently disabled by configuration.'))
        existing = self.search([('business_key', '=', business_key)], limit=1)
        if existing:
            return existing
        source_version = order.ecm_snapshot_version if order else 1
        return self.create({
            'task_code': task_code,
            'business_key': business_key,
            'company_id': (order.company_id.id if order else self.env.company.id),
            'owner_id': self.env.user.id,
            'order_id': order.id if order else False,
            'partner_id': (partner.id if partner else (order.partner_id.id if order else False)),
            'source_version': source_version,
            'cutoff_at': fields.Datetime.now(),
            'input_snapshot': json.dumps(input_payload, ensure_ascii=True),
        })

    def _ecm_verify_runtime_preconditions(self):
        self.ensure_one()
        owner = self.owner_id.sudo()
        has_group = owner.active and (
            owner.has_group('erp_ecommerce_student.group_ecm_student_user')
            or owner.has_group('erp_ecommerce_student.group_ecm_student_manager')
            or owner.has_group('sales_team.group_sale_salesman')
            or owner.has_group('sales_team.group_sale_manager')
        )
        if not has_group:
            return False, 'Owner permissions revoked before job execution.'
        if self.order_id:
            order_sudo = self.order_id.sudo()
            if order_sudo.company_id and order_sudo.company_id not in owner.company_ids:
                return False, 'Owner no longer belongs to source order company.'
            order_as_owner = self.order_id.with_user(owner).with_context(
                allowed_company_ids=owner.company_ids.ids
            )
            if not order_as_owner.has_access('read'):
                return False, 'Owner read access to source order was revoked.'
            if order_sudo.ecm_snapshot_version != self.source_version:
                return False, 'Source order version changed before job execution.'
        if self.task_code == 'ECM-AI-02' and self.partner_id and not self.partner_id.sudo().ecm_ai_consent:
            return False, 'Customer has not granted or revoked AI personalization consent.'
        return True, ''

    def action_execute_run(self):
        for run in self:
            if run.state in ('done', 'expired'):
                continue
            ok, reason = run._ecm_verify_runtime_preconditions()
            if not ok:
                run.with_context(ecm_allow_run_transition=True).write({'state': 'expired', 'last_error': reason})
                continue
            website = ((run.order_id.sudo().website_id if run.order_id else False) or self.env['website'].sudo().search([], limit=1)).sudo()
            if website and not website.ecm_feature_enabled:
                run.with_context(ecm_allow_run_transition=True).write({'state': 'failed', 'last_error': 'Feature disabled by configuration.'})
                continue
            endpoint = (website.ecm_ai_model_endpoint or '').strip() if website else ''
            if not endpoint:
                run.with_context(ecm_allow_run_transition=True).write({'state': 'failed', 'attempt_count': run.attempt_count + 1, 'last_error': 'Missing internal AI model endpoint on Website.'})
                continue
            try:
                base_url = self.env['website']._ecm_validate_internal_endpoint(endpoint)
            except ValidationError as exc:
                run.with_context(ecm_allow_run_transition=True).write({'state': 'failed', 'attempt_count': run.attempt_count + 1, 'last_error': str(exc)})
                continue

            run.with_context(ecm_allow_run_transition=True).write({'state': 'running', 'attempt_count': run.attempt_count + 1})
            path = '/predict/ecm-ai-01' if run.task_code == 'ECM-AI-01' else '/predict/ecm-ai-02'
            try:
                payload = json.loads(run.input_snapshot or '{}')
                resp = requests.post(
                    f'{base_url}{path}',
                    json=payload,
                    timeout=5,
                    allow_redirects=False,
                )
                status_code = getattr(resp, 'status_code', None)
                if isinstance(status_code, int) and 300 <= status_code < 400:
                    raise requests.RequestException('Redirects from internal AI endpoint are prohibited.')
                resp.raise_for_status()
                data = resp.json()
            except (requests.RequestException, ValueError) as exc:
                next_state = 'failed' if run.attempt_count >= run.max_retries else 'queued'
                run.with_context(ecm_allow_run_transition=True).write({'state': next_state, 'last_error': str(exc)})
                continue

            ok_after, reason_after = run._ecm_verify_runtime_preconditions()
            if not ok_after:
                run.with_context(ecm_allow_run_transition=True).write({'state': 'expired', 'last_error': reason_after})
                continue

            score = max(0.0, min(1.0, float(data.get('score', data.get('confidence', 0.0)))))
            abstained = bool(data.get('abstained', False))
            model_version = str(data.get('model_version') or data.get('source_reference') or 'local-v1')
            model_checksum = str(data.get('model_checksum') or 'unverified-local')

            self.env['erp.ecommerce.ai.proposal'].with_user(run.owner_id).with_company(run.company_id).with_context(ecm_allow_proposal_lifecycle=True).create({
                'run_id': run.id,
                'task_code': run.task_code,
                'company_id': run.company_id.id,
                'owner_id': run.owner_id.id,
                'order_id': run.order_id.id if run.order_id else False,
                'partner_id': run.partner_id.id if run.partner_id else False,
                'source_version': run.source_version,
                'cutoff_at': run.cutoff_at,
                'input_snapshot': run.input_snapshot,
                'model_version': model_version,
                'model_checksum': model_checksum,
                'confidence_score': score,
                'output_json': json.dumps(data, ensure_ascii=True),
                'reason_text': str(data.get('proposal') or data.get('reason') or ''),
                'state': 'abstained' if abstained else 'proposed',
            })
            run.with_context(ecm_allow_run_transition=True).write({
                'state': 'done', 'model_version': model_version, 'model_checksum': model_checksum, 'last_error': False,
            })
        return True

    @api.model
    def _cron_process_ai_runs(self):
        queued = self.sudo().search([('state', '=', 'queued')], limit=20)
        if queued:
            queued.action_execute_run()
        return True


class EcommerceAiProposal(models.Model):
    _name = 'erp.ecommerce.ai.proposal'
    _description = 'Ecommerce AI Proposal (ECM-AI-01/02)'
    _order = 'create_date desc, id desc'

    run_id = fields.Many2one('erp.ecommerce.ai.run', required=True, ondelete='cascade', index=True)
    task_code = fields.Selection(
        [('ECM-AI-01', 'ECM-AI-01: Price Drift Risk'), ('ECM-AI-02', 'ECM-AI-02: New Customer Order Risk')],
        required=True,
    )
    company_id = fields.Many2one('res.company', required=True, index=True)
    owner_id = fields.Many2one('res.users', string='Owner', required=True, index=True)
    order_id = fields.Many2one('sale.order', ondelete='set null', index=True)
    partner_id = fields.Many2one('res.partner', ondelete='set null', index=True)
    source_version = fields.Integer(string='Source Version', required=True, default=1)
    cutoff_at = fields.Datetime(string='Feature Cutoff', required=True)
    input_snapshot = fields.Text(string='Input Snapshot (JSON)', readonly=True)
    model_version = fields.Char(string='Model Version', readonly=True)
    model_checksum = fields.Char(string='Model Checksum', readonly=True)
    confidence_score = fields.Float(string='Confidence Score', default=0.0)
    output_json = fields.Text(string='Model Output (JSON)', readonly=True)
    reason_text = fields.Text(string='Reasoning / Summary')
    decision_reason = fields.Text(string='User Decision Reason')
    state = fields.Selection(
        [('proposed', 'Proposed'), ('abstained', 'Abstained'), ('accepted', 'Accepted'), ('rejected', 'Rejected'), ('expired', 'Expired')],
        default='proposed', required=True, index=True,
    )

    @api.constrains('confidence_score')
    def _check_confidence_score(self):
        for rec in self:
            if rec.confidence_score < 0.0 or rec.confidence_score > 1.0:
                raise ValidationError(_('Confidence score must be between 0.0 and 1.0.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('ecm_allow_proposal_lifecycle'):
            raise UserError(_('AI proposals are system-generated and cannot be created manually.'))
        return super().create(vals_list)

    def write(self, vals):
        protected = {
            'state', 'output_json', 'input_snapshot', 'model_version', 'model_checksum',
            'source_version', 'run_id', 'task_code', 'company_id', 'owner_id',
            'order_id', 'partner_id', 'cutoff_at', 'confidence_score', 'reason_text',
        }
        if not self.env.context.get('ecm_allow_proposal_lifecycle') and any(k in vals for k in protected):
            raise UserError(_('Proposal state and provenance are immutable; use workflow actions.'))
        return super().write(vals)

    def action_accept(self, reason=None):
        for rec in self:
            if rec.state != 'proposed':
                raise UserError(_('Only proposed results can be accepted (current state: %s).') % rec.state)
            if rec.order_id and rec.order_id.ecm_snapshot_version != rec.source_version:
                rec.action_expire(reason='Source order version changed before acceptance.')
                raise UserError(_('Proposal expired because source record changed.'))
            if rec.task_code == 'ECM-AI-02' and rec.partner_id and not rec.partner_id.ecm_ai_consent:
                rec.action_expire(reason='Customer opted out before acceptance.')
                raise UserError(_('Proposal expired because customer opted out of personalization.'))
            vals = {'state': 'accepted'}
            if reason:
                vals['decision_reason'] = reason
            rec.with_context(ecm_allow_proposal_lifecycle=True).write(vals)
        return True

    def action_reject(self, reason=None):
        for rec in self:
            if rec.state not in ('proposed', 'abstained'):
                raise UserError(_('Only proposed or abstained results can be rejected.'))
            vals = {'state': 'rejected'}
            if reason:
                vals['decision_reason'] = reason
            rec.with_context(ecm_allow_proposal_lifecycle=True).write(vals)
        return True

    def action_expire(self, reason=None):
        expirable = self.filtered(lambda r: r.state in ('proposed', 'abstained'))
        if expirable:
            vals = {'state': 'expired'}
            if reason:
                vals['decision_reason'] = reason
            expirable.with_context(ecm_allow_proposal_lifecycle=True).write(vals)
        return True