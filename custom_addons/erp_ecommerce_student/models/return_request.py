# -*- coding: utf-8 -*-
import hashlib
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError


class EcommerceReturnRequest(models.Model):
    _name = 'erp.ecommerce.return.request'
    _description = 'Ecommerce Return & Refund Request (ECM-MF-05)'
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Reference', default='New', readonly=True, copy=False)
    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    order_line_id = fields.Many2one('sale.order.line', required=True, ondelete='cascade', domain="[('order_id', '=', order_id)]")
    company_id = fields.Many2one('res.company', related='order_id.company_id', store=True, readonly=True)
    owner_id = fields.Many2one('res.users', string='Owner', default=lambda self: self.env.user, required=True, index=True)
    partner_id = fields.Many2one('res.partner', related='order_id.partner_id', store=True, readonly=True)
    currency_id = fields.Many2one('res.currency', related='order_id.currency_id', store=True, readonly=True)
    requested_qty = fields.Float(string='Requested Return Qty', required=True, default=1.0)
    eligible_qty = fields.Float(string='Eligible Qty', compute='_compute_eligibility', store=True)
    requested_refund_amount = fields.Monetary(string='Requested Refund Amount', currency_field='currency_id', required=True)
    eligible_refund_amount = fields.Monetary(string='Eligible Refund Amount', currency_field='currency_id', compute='_compute_eligibility', store=True)
    reason = fields.Text(string='Return Reason', required=True)
    decision_note = fields.Text(string='Decision / Reconciliation Note')
    return_state = fields.Selection(
        [('draft', 'Submitted'), ('approved', 'Return Approved'), ('received', 'Goods Received'), ('rejected', 'Rejected')],
        string='Return Status', default='draft', required=True, index=True,
    )
    refund_state = fields.Selection(
        [('none', 'Not Requested'), ('pending', 'Pending Reconciliation'), ('refunded', 'Refunded'), ('failed', 'Failed')],
        string='Refund Status', default='none', required=True, index=True,
    )
    refund_idempotency_key = fields.Char(string='Refund Idempotency Key', readonly=True, copy=False, index=True)
    refund_reference = fields.Char(string='Verified Refund Reference', readonly=True)

    _refund_idempotency_key_unique = models.Constraint(
        'UNIQUE(refund_idempotency_key)',
        'Refund idempotency key must be unique.',
    )

    @api.depends(
        'order_line_id.qty_delivered', 'order_line_id.price_total', 'order_line_id.product_uom_qty',
        'order_id.ecm_return_request_ids.return_state', 'order_id.ecm_return_request_ids.requested_qty',
    )
    def _compute_eligibility(self):
        for rec in self:
            line = rec.order_line_id
            if not line:
                rec.eligible_qty = 0.0
                rec.eligible_refund_amount = 0.0
                continue
            other_used = sum(
                rec.order_id.ecm_return_request_ids.filtered(
                    lambda r: r.id != rec.id and r.order_line_id == line and r.return_state in ('approved', 'received')
                ).mapped('requested_qty')
            )
            eligible_q = max(0.0, float(line.qty_delivered) - float(other_used))
            rec.eligible_qty = eligible_q
            unit_total = float(line.price_total) / float(line.product_uom_qty) if line.product_uom_qty > 0 else float(line.price_unit)
            raw_amount = unit_total * eligible_q
            rec.eligible_refund_amount = rec.currency_id.round(raw_amount) if rec.currency_id else round(raw_amount, 2)

    @api.constrains('order_id', 'order_line_id', 'requested_qty', 'requested_refund_amount', 'return_state')
    def _check_return_eligibility(self):
        for rec in self:
            if rec.order_line_id.order_id != rec.order_id:
                raise ValidationError(_('Order line must belong to the selected sales order.'))
            if rec.requested_qty <= 0.0:
                raise ValidationError(_('Requested return quantity must be greater than 0.'))
            if rec.requested_refund_amount < 0.0:
                raise ValidationError(_('Requested refund amount cannot be negative.'))
            if rec.return_state != 'rejected':
                if rec.requested_qty > rec.eligible_qty + 1e-6:
                    raise ValidationError(_('Requested return quantity (%.2f) exceeds eligible delivered quantity (%.2f).') % (rec.requested_qty, rec.eligible_qty))
                if rec.requested_refund_amount > rec.eligible_refund_amount + 0.01:
                    raise ValidationError(_('Requested refund amount (%.2f) exceeds eligible refund amount (%.2f).') % (rec.requested_refund_amount, rec.eligible_refund_amount))

    def _ecm_is_manager(self):
        return (
            self.env.is_superuser()
            or self.env.user.has_group('erp_ecommerce_student.group_ecm_student_manager')
            or self.env.user.has_group('sales_team.group_sale_manager')
        )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('ecm_allow_return_transition'):
            for vals in vals_list:
                if vals.get('return_state') not in (None, 'draft') or vals.get('refund_state') not in (None, 'none'):
                    raise UserError(_('Initial return/refund state is system-managed.'))
        records = super().create(vals_list)
        for rec in records:
            if rec.name == 'New':
                rec.with_context(ecm_allow_return_transition=True).write({'name': f'RET-{rec.order_id.name or rec.order_id.id}-{rec.id}'})
        return records

    def write(self, vals):
        protected = {'return_state', 'refund_state', 'refund_idempotency_key', 'refund_reference', 'owner_id', 'order_id', 'order_line_id'}
        if not self.env.context.get('ecm_allow_return_transition') and any(k in vals for k in protected):
            raise UserError(_('Cannot modify return/refund status directly. Use workflow actions.'))
        return super().write(vals)

    def action_approve_return(self):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can approve return requests.'))
        for rec in self:
            if rec.return_state != 'draft':
                raise UserError(_('Only submitted return requests can be approved.'))
            rec._check_return_eligibility()
        return self.with_context(ecm_allow_return_transition=True).write({'return_state': 'approved'})

    def action_reject_return(self, note=None):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can reject return requests.'))
        for rec in self:
            if rec.return_state not in ('draft', 'approved'):
                raise UserError(_('Only draft or approved return requests can be rejected.'))
            if rec.refund_state in ('pending', 'refunded'):
                raise UserError(_('Cannot reject a return request that already has an active refund.'))
        vals = {'return_state': 'rejected'}
        if note:
            vals['decision_note'] = note
        return self.with_context(ecm_allow_return_transition=True).write(vals)

    def action_mark_received(self):
        for rec in self:
            if rec.return_state != 'approved':
                raise UserError(_('Goods can only be marked received after return approval.'))
        return self.with_context(ecm_allow_return_transition=True).write({'return_state': 'received'})

    def action_request_refund(self, idempotency_key=None, provider_confirmed=False, provider_ref=None):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can initiate refunds.'))
        results = []
        for rec in self:
            if rec.return_state != 'received':
                raise UserError(_('Refund can only be requested after returned goods are received.'))
            raw_key = (idempotency_key or f'REFUND-{rec.id}-{rec.order_id.id}').strip()
            digest = hashlib.sha256(raw_key.encode('utf-8')).hexdigest()
            if rec.refund_state == 'refunded':
                results.append({'status': 'already_refunded', 'return_id': rec.id})
                continue
            if rec.refund_state == 'pending' and rec.refund_idempotency_key == digest:
                results.append({'status': 'already_pending', 'return_id': rec.id})
                continue
            dup = self.sudo().search([('refund_idempotency_key', '=', digest), ('id', '!=', rec.id)], limit=1)
            if dup:
                raise ValidationError(_('Duplicate refund idempotency key detected.'))
            if provider_confirmed and provider_ref:
                rec.with_context(ecm_allow_return_transition=True).write({
                    'refund_idempotency_key': digest, 'refund_reference': provider_ref, 'refund_state': 'refunded',
                })
                results.append({'status': 'refunded', 'return_id': rec.id})
            else:
                rec.with_context(ecm_allow_return_transition=True).write({
                    'refund_idempotency_key': digest, 'refund_state': 'pending',
                })
                results.append({'status': 'pending_reconciliation', 'return_id': rec.id})
        return results[0] if len(results) == 1 else results

    def action_confirm_refund_reconciliation(self, provider_ref=None):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can confirm refund reconciliation.'))
        for rec in self:
            if rec.refund_state != 'pending':
                raise UserError(_('Only pending refunds can be reconciled.'))
            ref_val = (provider_ref or rec.refund_reference or '').strip()
            if not ref_val:
                raise UserError(_('A verified provider reference is required to complete refund reconciliation.'))
            rec.with_context(ecm_allow_return_transition=True).write({
                'refund_reference': ref_val, 'refund_state': 'refunded',
            })
        return True