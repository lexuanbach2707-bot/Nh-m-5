# -*- coding: utf-8 -*-
from contextlib import contextmanager
from contextvars import ContextVar
import math
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

_ALLOW_REVIEW_TRANSITION = ContextVar('ecm_allow_review_transition', default=False)


@contextmanager
def _ecm_allow_review_transition():
    token = _ALLOW_REVIEW_TRANSITION.set(True)
    try:
        yield
    finally:
        _ALLOW_REVIEW_TRANSITION.reset(token)


class EcommerceAiReview(models.Model):
    _name = 'ecommerce.ai.review'
    _description = 'Ecommerce AI Task Review (Legacy Audit)'
    _order = 'create_date desc'

    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', related='order_id.company_id', store=True, readonly=True)
    currency_id = fields.Many2one('res.currency', related='order_id.currency_id', store=True, readonly=True)
    order_amount_total = fields.Monetary(
        string='Order Total',
        related='order_id.amount_total',
        currency_field='currency_id',
        store=True,
        readonly=True,
    )
    task_code = fields.Selection(
        [('ECM-AI-01', 'ECM-AI-01'), ('ECM-AI-02', 'ECM-AI-02')],
        required=True,
    )
    proposal_summary = fields.Text(string='Proposal / Findings')
    source_ref = fields.Char(string='Source / Dataset Reference')
    risk_score = fields.Float(string='Risk / Confidence Score', default=0.0)
    risk_level = fields.Selection(
        [('low', 'Low'), ('medium', 'Medium'), ('high', 'High')],
        string='Risk Level',
        compute='_compute_risk_level',
        store=True,
    )
    status = fields.Selection(
        [('pending', 'Pending Review'), ('approved', 'Approved'), ('flagged', 'Flagged')],
        default='pending',
        required=True,
    )

    @api.depends('risk_score')
    def _compute_risk_level(self):
        for rec in self:
            if rec.risk_score >= 0.7:
                rec.risk_level = 'high'
            elif rec.risk_score >= 0.4:
                rec.risk_level = 'medium'
            else:
                rec.risk_level = 'low'

    @api.constrains('risk_score')
    def _check_risk_score(self):
        for rec in self:
            if not math.isfinite(rec.risk_score) or rec.risk_score < 0.0 or rec.risk_score > 1.0:
                raise ValidationError(_('Risk score must be between 0.0 and 1.0.'))

    def _ecm_lock_rows(self):
        if self.ids:
            self.flush_recordset()
            self.env.cr.execute(
                f'SELECT id FROM {self._table} WHERE id IN %s ORDER BY id FOR NO KEY UPDATE',
                (tuple(self.ids),),
            )
            self.invalidate_recordset(['status'])

    def _ecm_is_manager(self):
        return (
            self.env.is_superuser()
            or self.env.user.has_group('erp_ecommerce_student.group_ecm_student_manager')
            or self.env.user.has_group('sales_team.group_sale_manager')
        )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser() and not _ALLOW_REVIEW_TRANSITION.get():
            is_mgr = self._ecm_is_manager()
            for vals in vals_list:
                if vals.get('status') not in (None, 'pending'):
                    raise UserError(_('Initial review status must be pending; use workflow actions.'))
                if 'risk_score' in vals and not is_mgr:
                    raise AccessError(_('Only Ecommerce AI Managers or Sales Managers can set risk score manually.'))
        order_ids = [vals['order_id'] for vals in vals_list if vals.get('order_id')]
        if order_ids:
            if any(not isinstance(oid, int) or isinstance(oid, bool) for oid in order_ids):
                raise ValidationError(_('Invalid sales order ID.'))
            orders = self.env['sale.order'].browse(order_ids).exists()
            if len(orders) != len(set(order_ids)):
                raise ValidationError(_('Referenced sales order does not exist.'))
            orders.check_access('read')
        return super().create(vals_list)

    def write(self, vals):
        allowed = _ALLOW_REVIEW_TRANSITION.get()
        if 'status' in vals and not allowed:
            raise UserError(_('Cannot modify review status directly. Use workflow actions (Flag, Approve, Reset).'))
        if 'order_id' in vals and not allowed:
            raise UserError(_('Cannot change the linked sales order of an AI review.'))
        if ('risk_score' in vals or 'task_code' in vals) and not self._ecm_is_manager():
            raise AccessError(_('Only Ecommerce AI Managers or Sales Managers can modify risk score or task code.'))
        immutable_after_approval = {'proposal_summary', 'source_ref', 'risk_score', 'task_code'}
        if not allowed and any(k in vals for k in immutable_after_approval) and any(r.status == 'approved' for r in self):
            raise UserError(_('Approved AI reviews are immutable; reset to pending first.'))
        return super().write(vals)

    def action_flag(self):
        self.check_access('write')
        self._ecm_lock_rows()
        for rec in self:
            if rec.status != 'pending':
                raise UserError(_('Only pending reviews can be flagged.'))
        with _ecm_allow_review_transition():
            return self.write({'status': 'flagged'})

    def action_approve(self):
        self.check_access('write')
        self._ecm_lock_rows()
        for rec in self:
            if rec.status not in ('pending', 'flagged'):
                raise UserError(_('Only pending or flagged reviews can be approved.'))
            if rec.status == 'flagged' and not self._ecm_is_manager():
                raise AccessError(_('Only managers can approve flagged AI reviews.'))
            if not (rec.proposal_summary or '').strip():
                raise UserError(_('Proposal / Findings must be filled before approving a review.'))
        with _ecm_allow_review_transition():
            return self.write({'status': 'approved'})

    def action_reset_pending(self):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can reset a review back to pending.'))
        self.check_access('write')
        self._ecm_lock_rows()
        for rec in self:
            if rec.status == 'pending':
                raise UserError(_('Review is already in pending status.'))
        with _ecm_allow_review_transition():
            return self.write({'status': 'pending'})