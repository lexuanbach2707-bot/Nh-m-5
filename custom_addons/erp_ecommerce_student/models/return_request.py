# -*- coding: utf-8 -*-
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import math
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

_ALLOW_RETURN_TRANSITION = ContextVar('ecm_allow_return_transition', default=False)


@contextmanager
def _ecm_allow_return_transition():
    token = _ALLOW_RETURN_TRANSITION.set(True)
    try:
        yield
    finally:
        _ALLOW_RETURN_TRANSITION.reset(token)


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
    return_picking_id = fields.Many2one('stock.picking', string='Return Picking', readonly=True, copy=False)
    credit_note_id = fields.Many2one('account.move', string='Credit Note', readonly=True, copy=False)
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
                rec.order_id.sudo().ecm_return_request_ids.filtered(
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
            if not math.isfinite(rec.requested_qty) or rec.requested_qty <= 0.0:
                raise ValidationError(_('Requested return quantity must be a finite number greater than 0.'))
            if not math.isfinite(rec.requested_refund_amount) or rec.requested_refund_amount < 0.0:
                raise ValidationError(_('Requested refund amount must be a finite non-negative number.'))
            if rec.return_state != 'rejected':
                if rec.requested_qty > rec.eligible_qty + 1e-6:
                    raise ValidationError(_('Requested return quantity (%.2f) exceeds eligible delivered quantity (%.2f).') % (rec.requested_qty, rec.eligible_qty))
                if rec.requested_refund_amount > rec.eligible_refund_amount + 0.01:
                    raise ValidationError(_('Requested refund amount (%.2f) exceeds eligible refund amount (%.2f).') % (rec.requested_refund_amount, rec.eligible_refund_amount))
                line = rec.order_line_id
                unit_total = float(line.price_total) / float(line.product_uom_qty) if line.product_uom_qty > 0 else float(line.price_unit)
                raw_req_max = unit_total * float(rec.requested_qty)
                req_max = rec.currency_id.round(raw_req_max) if rec.currency_id else round(raw_req_max, 2)
                if rec.requested_refund_amount > req_max + 0.01:
                    raise ValidationError(_('Requested refund amount (%.2f) exceeds proportional value for requested quantity (%.2f).') % (rec.requested_refund_amount, req_max))

    def _ecm_is_manager(self):
        return (
            self.env.is_superuser()
            or self.env.user.has_group('erp_ecommerce_student.group_ecm_student_manager')
            or self.env.user.has_group('sales_team.group_sale_manager')
        )

    def _ecm_is_internal_user(self):
        return (
            self.env.is_superuser()
            or self._ecm_is_manager()
            or self.env.user.has_group('erp_ecommerce_student.group_ecm_student_user')
            or self.env.user.has_group('sales_team.group_sale_salesman')
        )

    def _ecm_lock_rows(self):
        if self.ids:
            self.flush_recordset()
            self.env.cr.execute(
                f'SELECT id FROM {self._table} WHERE id IN %s ORDER BY id FOR NO KEY UPDATE',
                (tuple(self.ids),),
            )
            self.invalidate_recordset(['return_state', 'refund_state', 'refund_idempotency_key', 'refund_reference'])

    @staticmethod
    def _ecm_validate_finite_numeric_vals(vals):
        for fname in ('requested_qty', 'requested_refund_amount'):
            if fname not in vals:
                continue
            raw = vals[fname]
            if raw is None or raw is False:
                continue
            if isinstance(raw, bool):
                raise ValidationError(_('Field %s must be a finite numeric value.') % fname)
            try:
                num = float(raw)
            except (TypeError, ValueError) as exc:
                raise ValidationError(_('Field %s must be a finite numeric value.') % fname) from exc
            if not math.isfinite(num):
                raise ValidationError(_('Field %s must be a finite numeric value.') % fname)

    @api.model_create_multi
    def create(self, vals_list):
        if not _ALLOW_RETURN_TRANSITION.get():
            is_mgr = self._ecm_is_manager()
            for vals in vals_list:
                if vals.get('return_state') not in (None, 'draft') or vals.get('refund_state') not in (None, 'none'):
                    raise UserError(_('Initial return/refund state is system-managed.'))
                if vals.get('refund_idempotency_key') or vals.get('refund_reference'):
                    raise UserError(_('Refund reconciliation fields are system-managed.'))
                if vals.get('name') not in (None, False, 'New'):
                    raise UserError(_('Return request reference is system-managed.'))
                if vals.get('owner_id') and vals.get('owner_id') != self.env.user.id and not is_mgr:
                    raise AccessError(_('Only managers can create return requests on behalf of another user.'))
        for vals in vals_list:
            self._ecm_validate_finite_numeric_vals(vals)
        order_ids = [vals['order_id'] for vals in vals_list if vals.get('order_id')]
        if order_ids:
            if any(not isinstance(oid, int) or isinstance(oid, bool) for oid in order_ids):
                raise ValidationError(_('Invalid sales order ID.'))
            orders = self.env['sale.order'].browse(order_ids).exists()
            if len(orders) != len(set(order_ids)):
                raise ValidationError(_('Referenced sales order does not exist.'))
            orders.check_access('read')
        line_ids = [vals['order_line_id'] for vals in vals_list if vals.get('order_line_id')]
        if line_ids:
            if any(not isinstance(lid, int) or isinstance(lid, bool) for lid in line_ids):
                raise ValidationError(_('Invalid sales order line ID.'))
            lines = self.env['sale.order.line'].browse(line_ids).exists()
            if len(lines) != len(set(line_ids)):
                raise ValidationError(_('Referenced sales order line does not exist.'))
            lines.check_access('read')
        records = super().create(vals_list)
        with _ecm_allow_return_transition():
            for rec in records:
                if rec.name == 'New':
                    rec.write({'name': f'RET-{rec.order_id.name or rec.order_id.id}-{rec.id}'})
        return records

    def write(self, vals):
        allowed = _ALLOW_RETURN_TRANSITION.get()
        protected = {
            'return_state', 'refund_state', 'refund_idempotency_key', 'refund_reference',
            'owner_id', 'order_id', 'order_line_id', 'name',
        }
        if not allowed and any(k in vals for k in protected):
            raise UserError(_('Cannot modify return/refund status directly. Use workflow actions.'))
        if not allowed and 'decision_note' in vals and not self._ecm_is_manager():
            raise AccessError(_('Only managers can modify decision notes.'))
        request_fields = {'requested_qty', 'requested_refund_amount', 'reason'}
        if not allowed and any(k in vals for k in request_fields):
            if any(r.return_state != 'draft' or r.refund_state != 'none' for r in self):
                raise UserError(_('Return request details cannot be modified after leaving draft state.'))
        self._ecm_validate_finite_numeric_vals(vals)
        return super().write(vals)

    def action_approve_return(self):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can approve return requests.'))
        self.check_access('write')
        self._ecm_lock_rows()
        with _ecm_allow_return_transition():
            for rec in self:
                if rec.return_state != 'draft':
                    raise UserError(_('Only submitted return requests can be approved.'))
                rec._compute_eligibility()
                rec._check_return_eligibility()
                rec.write({'return_state': 'approved'})
        return True

    def action_reject_return(self, note=None):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can reject return requests.'))
        clean_note = ''
        if note is not None:
            if not isinstance(note, str):
                raise ValidationError(_('Rejection note must be a string.'))
            clean_note = note.strip()
        self.check_access('write')
        self._ecm_lock_rows()
        for rec in self:
            if rec.return_state not in ('draft', 'approved'):
                raise UserError(_('Only draft or approved return requests can be rejected.'))
            if rec.refund_state in ('pending', 'refunded'):
                raise UserError(_('Cannot reject a return request that already has an active refund.'))
        vals = {'return_state': 'rejected'}
        if clean_note:
            vals['decision_note'] = clean_note
        with _ecm_allow_return_transition():
            return self.write(vals)

    def action_mark_received(self):
        self._ecm_link_return_documents()
        if not self._ecm_is_internal_user():
            raise AccessError(_('Only internal ecommerce/sales users can mark goods received.'))
        self.check_access('write')
        self._ecm_lock_rows()
        for rec in self:
            if rec.return_state != 'approved':
                raise UserError(_('Goods can only be marked received after return approval.'))
        with _ecm_allow_return_transition():
            return self.write({'return_state': 'received'})

    def action_request_refund(self, idempotency_key=None, provider_confirmed=False, provider_ref=None):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can initiate refunds.'))
        self.check_access('write')
        clean_key = None
        if idempotency_key is not None:
            if not isinstance(idempotency_key, str):
                raise ValidationError(_('Idempotency key must be a string.'))
            clean_key = idempotency_key.strip()
            if not clean_key:
                raise ValidationError(_('Idempotency key must not be empty or whitespace.'))
            if len(self) > 1:
                raise ValidationError(_('A single idempotency key cannot be reused across multiple return requests.'))
        clean_ref = ''
        if provider_ref is not None:
            if not isinstance(provider_ref, str):
                raise ValidationError(_('Provider reference must be a string.'))
            clean_ref = provider_ref.strip()
        self._ecm_lock_rows()
        results = []
        with _ecm_allow_return_transition():
            for rec in self:
                if rec.return_state != 'received':
                    raise UserError(_('Refund can only be requested after returned goods are received.'))
                raw_key = clean_key if clean_key is not None else f'REFUND-{rec.id}-{rec.order_id.id}'
                digest = hashlib.sha256(raw_key.encode('utf-8')).hexdigest()
                if rec.refund_state == 'refunded':
                    results.append({'status': 'already_refunded', 'return_id': rec.id})
                    continue
                if rec.refund_state == 'pending':
                    if rec.refund_idempotency_key == digest:
                        results.append({'status': 'already_pending', 'return_id': rec.id})
                        continue
                    raise UserError(_('Refund is already pending reconciliation with a different idempotency key.'))
                dup = self.sudo().search([('refund_idempotency_key', '=', digest), ('id', '!=', rec.id)], limit=1)
                if dup:
                    raise ValidationError(_('Duplicate refund idempotency key detected.'))
                if provider_confirmed and clean_ref:
                    rec.write({
                        'refund_idempotency_key': digest, 'refund_reference': clean_ref, 'refund_state': 'refunded',
                    })
                    results.append({'status': 'refunded', 'return_id': rec.id})
                else:
                    rec.write({
                        'refund_idempotency_key': digest, 'refund_state': 'pending',
                    })
                    results.append({'status': 'pending_reconciliation', 'return_id': rec.id})
        return results[0] if len(results) == 1 else results


    def _ecm_link_return_documents(self):
        for rec in self:
            if not rec.order_id:
                continue
            if not rec.return_picking_id and hasattr(rec.order_id, 'picking_ids'):
                pk=rec.order_id.picking_ids.filtered(lambda x: x.picking_type_code=='incoming' and x.state!='cancel')[:1]
                if pk: rec.write({'return_picking_id': pk.id})
            if not rec.credit_note_id and hasattr(rec.order_id, 'invoice_ids'):
                cn=rec.order_id.invoice_ids.filtered(lambda x: x.move_type=='out_refund' and x.state!='cancel')[:1]
                if cn: rec.write({'credit_note_id': cn.id})

    def action_confirm_refund_reconciliation(self, provider_ref=None):
        if not self._ecm_is_manager():
            raise AccessError(_('Only managers can confirm refund reconciliation.'))
        clean_arg_ref = ''
        if provider_ref is not None:
            if not isinstance(provider_ref, str):
                raise ValidationError(_('Provider reference must be a string.'))
            clean_arg_ref = provider_ref.strip()
        self.check_access('write')
        self._ecm_lock_rows()
        with _ecm_allow_return_transition():
            for rec in self:
                if rec.return_state != 'received':
                    raise UserError(_('Refund reconciliation requires received goods.'))
                if rec.refund_state != 'pending':
                    raise UserError(_('Only pending refunds can be reconciled.'))
                ref_val = clean_arg_ref or (rec.refund_reference or '').strip()
                if not ref_val:
                    raise UserError(_('A verified provider reference is required to complete refund reconciliation.'))
                rec.write({
                    'refund_reference': ref_val, 'refund_state': 'refunded',
                })
        return True
