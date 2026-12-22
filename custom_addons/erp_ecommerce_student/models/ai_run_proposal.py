# -*- coding: utf-8 -*-
from contextlib import contextmanager
from contextvars import ContextVar
import json
import logging
import math
import requests
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)
_ALLOW_RUN_TRANSITION = ContextVar('ecm_allow_run_transition', default=False)
_ALLOW_PROPOSAL_LIFECYCLE = ContextVar('ecm_allow_proposal_lifecycle', default=False)


@contextmanager
def _ecm_allow_run_transition():
    token = _ALLOW_RUN_TRANSITION.set(True)
    try:
        yield
    finally:
        _ALLOW_RUN_TRANSITION.reset(token)


@contextmanager
def _ecm_allow_proposal_lifecycle():
    token = _ALLOW_PROPOSAL_LIFECYCLE.set(True)
    try:
        yield
    finally:
        _ALLOW_PROPOSAL_LIFECYCLE.reset(token)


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

    @staticmethod
    def _ecm_reject_json_constant(value):
        raise ValueError(f'Non-standard JSON constant is prohibited: {value}')

    def _ecm_lock_rows(self):
        if self.ids:
            self.flush_recordset()
            self.env.cr.execute(
                f'SELECT id FROM {self._table} WHERE id IN %s ORDER BY id FOR NO KEY UPDATE',
                (tuple(self.ids),),
            )
            self.invalidate_recordset(['state', 'attempt_count', 'last_error', 'proposal_ids'])

    @api.constrains('max_retries', 'source_version')
    def _check_positive_config(self):
        for rec in self:
            if rec.max_retries < 1 or rec.max_retries > 20:
                raise ValidationError(_('Max retries must be between 1 and 20.'))
            if rec.source_version < 1:
                raise ValidationError(_('Source version must be at least 1.'))

    @api.constrains('input_snapshot')
    def _check_input_snapshot_json(self):
        for rec in self:
            try:
                json.loads(rec.input_snapshot or '', parse_constant=self._ecm_reject_json_constant)
            except (TypeError, ValueError) as exc:
                raise ValidationError(_('Input snapshot must be valid strict JSON without NaN/Infinity.')) from exc

    @api.model_create_multi
    def create(self, vals_list):
        if not _ALLOW_RUN_TRANSITION.get():
            for vals in vals_list:
                if vals.get('state') not in (None, 'queued'):
                    raise UserError(_('Initial AI run state must be queued.'))
                if (
                    vals.get('attempt_count', 0) != 0
                    or vals.get('model_version')
                    or vals.get('model_checksum')
                    or vals.get('last_error')
                ):
                    raise UserError(_('AI run execution fields are system-managed.'))
                if vals.get('owner_id') and vals.get('owner_id') != self.env.user.id and not self.env.is_superuser():
                    raise AccessError(_('Cannot create an AI run on behalf of another user.'))
        order_ids = [vals['order_id'] for vals in vals_list if vals.get('order_id')]
        if order_ids:
            if any(not isinstance(oid, int) or isinstance(oid, bool) for oid in order_ids):
                raise ValidationError(_('Invalid sales order ID.'))
            orders = self.env['sale.order'].browse(order_ids).exists()
            if len(orders) != len(set(order_ids)):
                raise ValidationError(_('Referenced sales order does not exist.'))
            orders.check_access('read')
        partner_ids = [vals['partner_id'] for vals in vals_list if vals.get('partner_id')]
        if partner_ids:
            if any(not isinstance(pid, int) or isinstance(pid, bool) for pid in partner_ids):
                raise ValidationError(_('Invalid partner ID.'))
            partners = self.env['res.partner'].browse(partner_ids).exists()
            if len(partners) != len(set(partner_ids)):
                raise ValidationError(_('Referenced partner does not exist.'))
            partners.check_access('read')
        records = super().create(vals_list)
        with _ecm_allow_run_transition():
            for rec in records:
                if rec.name == 'New':
                    rec.write({'name': f'RUN-{rec.task_code}-{rec.id}'})
        return records

    def write(self, vals):
        protected = {
            'name', 'state', 'attempt_count', 'model_version', 'model_checksum', 'last_error',
            'business_key', 'input_snapshot', 'source_version', 'cutoff_at',
            'task_code', 'company_id', 'owner_id', 'order_id', 'partner_id',
        }
        if not _ALLOW_RUN_TRANSITION.get() and any(k in vals for k in protected):
            raise UserError(_('AI run lifecycle and provenance fields are system-managed.'))
        return super().write(vals)

    @api.model
    def create_or_get_run(self, task_code, business_key, input_payload, order=None, partner=None):
        if task_code not in ('ECM-AI-01', 'ECM-AI-02'):
            raise ValidationError(_('Unsupported AI task code.'))
        if not isinstance(business_key, str) or not business_key.strip():
            raise ValidationError(_('AI run business_key must be a non-empty string.'))
        business_key = business_key.strip()
        if order:
            order.check_access('read')
        if partner:
            partner.check_access('read')
        if order and partner and partner.company_id and order.company_id and partner.company_id != order.company_id:
            raise ValidationError(_('Partner company must match sales order company.'))
        company = order.company_id if order else self.env.company
        website = (
            (order.website_id if order else False)
            or self.env['website'].sudo().search([('company_id', '=', company.id)], limit=1)
        )
        if website and not website.sudo().ecm_feature_enabled:
            raise UserError(_('Ecommerce custom features are currently disabled by configuration.'))
        existing = self.search([('business_key', '=', business_key)], limit=1)
        if existing:
            return existing
        try:
            snapshot_json = json.dumps(input_payload, ensure_ascii=True, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ValidationError(_('AI input payload must be valid strict JSON without NaN/Infinity.')) from exc
        source_version = order.ecm_snapshot_version if order else 1
        return self.create({
            'task_code': task_code,
            'business_key': business_key,
            'company_id': company.id,
            'owner_id': self.env.user.id,
            'order_id': order.id if order else False,
            'partner_id': (partner.id if partner else (order.partner_id.id if order else False)),
            'source_version': source_version,
            'cutoff_at': fields.Datetime.now(),
            'input_snapshot': snapshot_json,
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
        self._ecm_lock_rows()
        for run in self:
            if run.state in ('done', 'expired', 'running'):
                continue
            if run.proposal_ids:
                with _ecm_allow_run_transition():
                    run.write({'state': 'done', 'last_error': False})
                continue
            ok, reason = run._ecm_verify_runtime_preconditions()
            if not ok:
                with _ecm_allow_run_transition():
                    run.write({'state': 'expired', 'last_error': reason})
                continue
            website = (
                (run.order_id.sudo().website_id if run.order_id else False)
                or self.env['website'].sudo().search([('company_id', '=', run.company_id.id)], limit=1)
            )
            if website:
                website = website.sudo()
            if website and not website.ecm_feature_enabled:
                with _ecm_allow_run_transition():
                    run.write({'state': 'failed', 'last_error': 'Feature disabled by configuration.'})
                continue
            endpoint = (website.ecm_ai_model_endpoint or '').strip() if website else ''
            if not endpoint:
                with _ecm_allow_run_transition():
                    run.write({'state': 'failed', 'attempt_count': run.attempt_count + 1, 'last_error': 'Missing internal AI model endpoint on Website.'})
                continue
            try:
                base_url = self.env['website']._ecm_validate_internal_endpoint(endpoint)
            except ValidationError as exc:
                with _ecm_allow_run_transition():
                    run.write({'state': 'failed', 'attempt_count': run.attempt_count + 1, 'last_error': str(exc)})
                continue

            with _ecm_allow_run_transition():
                run.write({'state': 'running', 'attempt_count': run.attempt_count + 1})
            path = '/predict/ecm-ai-01' if run.task_code == 'ECM-AI-01' else '/predict/ecm-ai-02'
            try:
                payload = json.loads(run.input_snapshot or '{}', parse_constant=self._ecm_reject_json_constant)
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
                if not isinstance(data, dict):
                    raise ValueError('AI endpoint response must be a JSON object.')
                raw_score_val = data.get('score', data.get('confidence', 0.0))
                if isinstance(raw_score_val, bool):
                    raise ValueError('Boolean is not a valid numeric AI score.')
                raw_score = float(raw_score_val)
                if not math.isfinite(raw_score):
                    raise ValueError('Non-finite score from internal AI endpoint.')
                score = max(0.0, min(1.0, raw_score))
                abstained = bool(data.get('abstained', False))
                model_version = str(data.get('model_version') or data.get('source_reference') or 'local-v1')
                model_checksum = str(data.get('model_checksum') or 'unverified-local')
                output_json = json.dumps(data, ensure_ascii=True, allow_nan=False)
                reason_text = str(data.get('proposal') or data.get('reason') or '')
            except (requests.RequestException, ValueError, TypeError) as exc:
                next_state = 'failed' if run.attempt_count >= run.max_retries else 'queued'
                with _ecm_allow_run_transition():
                    run.write({'state': next_state, 'last_error': str(exc)})
                continue

            ok_after, reason_after = run._ecm_verify_runtime_preconditions()
            if not ok_after:
                with _ecm_allow_run_transition():
                    run.write({'state': 'expired', 'last_error': reason_after})
                continue

            with _ecm_allow_proposal_lifecycle():
                self.env['erp.ecommerce.ai.proposal'].with_user(run.owner_id).with_company(run.company_id).create({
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
                    'output_json': output_json,
                    'reason_text': reason_text,
                    'state': 'abstained' if abstained else 'proposed',
                })
            with _ecm_allow_run_transition():
                run.write({
                    'state': 'done', 'model_version': model_version, 'model_checksum': model_checksum, 'last_error': False,
                })
        return True

    @api.model
    def _cron_process_ai_runs(self):
        queued = self.sudo().search([('state', '=', 'queued')], limit=20)
        for run in queued:
            try:
                with self.env.cr.savepoint():
                    run.action_execute_run()
            except Exception:
                _logger.exception('Unexpected error while executing AI run %s', run.id)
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

    def _ecm_lock_rows(self):
        if self.ids:
            self.flush_recordset()
            self.env.cr.execute(
                f'SELECT id FROM {self._table} WHERE id IN %s ORDER BY id FOR NO KEY UPDATE',
                (tuple(self.ids),),
            )
            self.invalidate_recordset(['state', 'decision_reason'])

    @api.constrains('confidence_score')
    def _check_confidence_score(self):
        for rec in self:
            if not math.isfinite(rec.confidence_score) or rec.confidence_score < 0.0 or rec.confidence_score > 1.0:
                raise ValidationError(_('Confidence score must be between 0.0 and 1.0.'))

    @api.model_create_multi
    def create(self, vals_list):
        if not _ALLOW_PROPOSAL_LIFECYCLE.get():
            raise UserError(_('AI proposals are system-generated and cannot be created manually.'))
        return super().create(vals_list)

    def write(self, vals):
        allowed = _ALLOW_PROPOSAL_LIFECYCLE.get()
        protected = {
            'state', 'output_json', 'input_snapshot', 'model_version', 'model_checksum',
            'source_version', 'run_id', 'task_code', 'company_id', 'owner_id',
            'order_id', 'partner_id', 'cutoff_at', 'confidence_score', 'reason_text',
        }
        if not allowed and any(k in vals for k in protected):
            raise UserError(_('Proposal state and provenance are immutable; use workflow actions.'))
        if not allowed and 'decision_reason' in vals and any(r.state not in ('proposed', 'abstained') for r in self):
            raise UserError(_('Decision reason cannot be modified after a proposal is finalized.'))
        return super().write(vals)

    def action_accept(self, reason=None):
        clean_reason = ''
        if reason is not None:
            if not isinstance(reason, str):
                raise ValidationError(_('Decision reason must be a string.'))
            clean_reason = reason.strip()
        self.check_access('write')
        self._ecm_lock_rows()
        for rec in self:
            if rec.state != 'proposed':
                raise UserError(_('Only proposed results can be accepted (current state: %s).') % rec.state)
            if rec.order_id and rec.order_id.sudo().ecm_snapshot_version != rec.source_version:
                rec.action_expire(reason='Source order version changed before acceptance.')
                raise UserError(_('Proposal expired because source record changed.'))
            if rec.task_code == 'ECM-AI-02' and rec.partner_id and not rec.partner_id.sudo().ecm_ai_consent:
                rec.action_expire(reason='Customer opted out before acceptance.')
                raise UserError(_('Proposal expired because customer opted out of personalization.'))
            vals = {'state': 'accepted'}
            if clean_reason:
                vals['decision_reason'] = clean_reason
            with _ecm_allow_proposal_lifecycle():
                rec.write(vals)
        return True

    def action_reject(self, reason=None):
        clean_reason = ''
        if reason is not None:
            if not isinstance(reason, str):
                raise ValidationError(_('Decision reason must be a string.'))
            clean_reason = reason.strip()
        self.check_access('write')
        self._ecm_lock_rows()
        with _ecm_allow_proposal_lifecycle():
            for rec in self:
                if rec.state not in ('proposed', 'abstained'):
                    raise UserError(_('Only proposed or abstained results can be rejected.'))
                vals = {'state': 'rejected'}
                if clean_reason:
                    vals['decision_reason'] = clean_reason
                rec.write(vals)
        return True

    def action_expire(self, reason=None):
        if not self:
            return True
        clean_reason = ''
        if reason is not None:
            if not isinstance(reason, str):
                raise ValidationError(_('Decision reason must be a string.'))
            clean_reason = reason.strip()
        self.check_access('write')
        self._ecm_lock_rows()
        expirable = self.filtered(lambda r: r.state in ('proposed', 'abstained'))
        if expirable:
            vals = {'state': 'expired'}
            if clean_reason:
                vals['decision_reason'] = clean_reason
            with _ecm_allow_proposal_lifecycle():
                expirable.write(vals)
        return True