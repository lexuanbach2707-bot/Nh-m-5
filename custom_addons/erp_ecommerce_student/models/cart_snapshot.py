# -*- coding: utf-8 -*-
from contextlib import contextmanager
from contextvars import ContextVar
import json
import math
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

_ALLOW_SNAPSHOT_LIFECYCLE = ContextVar('ecm_allow_snapshot_lifecycle', default=False)


@contextmanager
def _ecm_allow_snapshot_lifecycle():
    token = _ALLOW_SNAPSHOT_LIFECYCLE.set(True)
    try:
        yield
    finally:
        _ALLOW_SNAPSHOT_LIFECYCLE.reset(token)


class EcommerceCartSnapshot(models.Model):
    _name = 'erp.ecommerce.cart.snapshot'
    _description = 'Ecommerce Cart & Price Snapshot (ECM-MF-02)'
    _order = 'create_date desc, id desc'

    name = fields.Char(string='Reference', default='New', readonly=True, copy=False)
    order_id = fields.Many2one('sale.order', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one('res.company', related='order_id.company_id', store=True, readonly=True)
    owner_id = fields.Many2one('res.users', string='Owner', default=lambda self: self.env.user, required=True, index=True)
    currency_id = fields.Many2one('res.currency', related='order_id.currency_id', store=True, readonly=True)
    business_key = fields.Char(string='Business Key', required=True, index=True, copy=False)
    source_version = fields.Integer(string='Source Version', required=True, default=1)
    expected_version = fields.Integer(string='Expected Version', required=True, default=1)
    snapshot_amount_total = fields.Monetary(string='Cart Snapshot Total', currency_field='currency_id', readonly=True)
    server_amount_total = fields.Monetary(string='Server Revalidated Total', currency_field='currency_id', readonly=True)
    price_diff_amount = fields.Monetary(
        string='Price Difference',
        currency_field='currency_id',
        compute='_compute_price_diff_amount',
        store=True,
    )
    payload_json = fields.Text(string='Immutable Snapshot Payload (JSON)', readonly=True)
    issues_json = fields.Text(string='Validation Issues (JSON)', readonly=True)
    has_issues = fields.Boolean(string='Has Issues', compute='_compute_has_issues', store=True)
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('validated', 'Validated'),
            ('rejected', 'Rejected'),
            ('confirmed', 'Confirmed'),
            ('expired', 'Expired'),
        ],
        default='draft',
        required=True,
        index=True,
    )

    _business_key_unique = models.Constraint(
        'UNIQUE(business_key)',
        'Snapshot business_key must be unique.',
    )

    @api.depends('snapshot_amount_total', 'server_amount_total')
    def _compute_price_diff_amount(self):
        for rec in self:
            rec.price_diff_amount = rec.server_amount_total - rec.snapshot_amount_total

    @api.depends('issues_json')
    def _compute_has_issues(self):
        for rec in self:
            if not rec.issues_json:
                rec.has_issues = False
                continue
            try:
                rec.has_issues = bool(json.loads(rec.issues_json))
            except (TypeError, ValueError):
                rec.has_issues = True

    @api.constrains('source_version', 'expected_version')
    def _check_versions(self):
        for rec in self:
            if rec.source_version < 1 or rec.expected_version < 1:
                raise ValidationError(_('Snapshot versions must be positive integers.'))

    @api.constrains('business_key')
    def _check_business_key_unique(self):
        for rec in self:
            if not rec.business_key:
                raise ValidationError(_('Business key is required.'))
            dup = self.sudo().search_count([('business_key', '=', rec.business_key), ('id', '!=', rec.id)])
            if dup:
                raise ValidationError(_('Snapshot business_key must be unique.'))

    def _ecm_lock_rows(self):
        if self.ids:
            self.flush_recordset()
            self.env.cr.execute(
                f'SELECT id FROM {self._table} WHERE id IN %s ORDER BY id FOR NO KEY UPDATE',
                (tuple(self.ids),),
            )
            self.invalidate_recordset([
                'state', 'payload_json', 'issues_json', 'snapshot_amount_total', 'server_amount_total',
            ])

    @api.model_create_multi
    def create(self, vals_list):
        protected = {'state', 'payload_json', 'issues_json', 'snapshot_amount_total', 'server_amount_total'}
        if not _ALLOW_SNAPSHOT_LIFECYCLE.get():
            for vals in vals_list:
                if any(k in vals for k in protected):
                    raise UserError(_('Snapshot state and payload are system-managed.'))
                if vals.get('name') not in (None, False, 'New'):
                    raise UserError(_('Snapshot reference is system-managed.'))
        order_ids = [vals['order_id'] for vals in vals_list if vals.get('order_id')]
        if order_ids:
            if any(not isinstance(oid, int) or isinstance(oid, bool) for oid in order_ids):
                raise ValidationError(_('Invalid sales order ID.'))
            orders = self.env['sale.order'].browse(order_ids).exists()
            if len(orders) != len(set(order_ids)):
                raise ValidationError(_('Referenced sales order does not exist.'))
            orders.check_access('read')
        records = super().create(vals_list)
        with _ecm_allow_snapshot_lifecycle():
            for rec in records:
                if rec.name == 'New':
                    rec.write({
                        'name': f'SNAP-{rec.order_id.name or rec.order_id.id}-v{rec.source_version}-{rec.id}',
                    })
        return records

    def write(self, vals):
        protected = {
            'name', 'state', 'payload_json', 'issues_json', 'snapshot_amount_total',
            'server_amount_total', 'source_version', 'expected_version',
            'business_key', 'order_id', 'owner_id',
        }
        if not _ALLOW_SNAPSHOT_LIFECYCLE.get() and any(k in vals for k in protected):
            raise UserError(_('Snapshot is immutable; use workflow actions instead of direct write.'))
        return super().write(vals)

    def _ecm_check_feature_enabled(self):
        for rec in self:
            order = rec.order_id
            website = order.website_id.sudo()
            if website and website.company_id and order.company_id and website.company_id != order.company_id:
                raise UserError(_('Order website belongs to a different company.'))
            if not website:
                website = (
                    self.env['website'].sudo().search([('company_id', '=', order.company_id.id)], limit=1)
                    or self.env['website'].sudo().search([('company_id', '=', False)], limit=1)
                )
            if website and not website.ecm_feature_enabled:
                raise UserError(_('Ecommerce custom features are currently disabled by configuration.'))

    def _ecm_evaluate_order_lines(self, check_published=True):
        self.ensure_one()
        order = self.order_id
        issues = []
        lines_payload = []
        cart_total = 0.0
        server_total = 0.0

        if self.expected_version != order.ecm_snapshot_version or self.source_version != order.ecm_snapshot_version:
            issues.append({
                'code': 'VERSION_CONFLICT',
                'expected_version': self.expected_version,
                'source_version': self.source_version,
                'current_order_version': order.ecm_snapshot_version,
            })

        product_lines = order.order_line.filtered(lambda l: not l.display_type and l.product_id)
        if not product_lines:
            issues.append({'code': 'EMPTY_CART', 'message': 'Order has no product lines.'})

        qty_by_product = {}
        for l in product_lines:
            l_qty = float(l.product_uom_qty)
            if math.isfinite(l_qty):
                qty_by_product[l.product_id.id] = qty_by_product.get(l.product_id.id, 0.0) + l_qty
        for line in product_lines:
            product = line.product_id.with_company(order.company_id)
            tmpl = product.product_tmpl_id
            qty = float(line.product_uom_qty)
            cart_price = float(line.price_unit)
            server_price = float(order._ecm_get_product_server_price(product, qty=qty, uom=line.product_uom_id))
            is_storable = (
                bool(product.is_storable)
                if 'is_storable' in product._fields
                else (product.type == 'product')
            )
            available_qty = None
            if is_storable:
                available_qty = float(
                    product.free_qty if 'free_qty' in product._fields else product.virtual_available
                )

            if not math.isfinite(qty) or qty <= 0.0:
                issues.append({'code': 'INVALID_QTY', 'line_id': line.id, 'sku': product.default_code or product.name, 'quantity': qty})
            if not math.isfinite(cart_price) or cart_price < 0.0:
                issues.append({'code': 'INVALID_PRICE', 'line_id': line.id, 'sku': product.default_code or product.name, 'cart_price': cart_price})
            if not math.isfinite(server_price) or server_price < 0.0:
                issues.append({'code': 'INVALID_SERVER_PRICE', 'line_id': line.id, 'sku': product.default_code or product.name, 'current_price': server_price})
            if check_published and (not product.active or not tmpl.active or not product.sale_ok or not tmpl.is_published):
                issues.append({'code': 'UNPUBLISHED_PRODUCT', 'line_id': line.id, 'sku': product.default_code or product.name})
            requested_qty = qty_by_product.get(product.id, qty)
            if is_storable and available_qty is not None and (not math.isfinite(requested_qty) or requested_qty > available_qty + 1e-6):
                issues.append({'code': 'OUT_OF_STOCK', 'line_id': line.id, 'sku': product.default_code or product.name, 'quantity': requested_qty, 'available': available_qty})
            if math.isfinite(cart_price) and math.isfinite(server_price) and abs(cart_price - server_price) > 0.0001:
                issues.append({'code': 'PRICE_CHANGED', 'line_id': line.id, 'sku': product.default_code or product.name, 'cart_price': cart_price, 'current_price': server_price})

            cart_total += qty * cart_price
            server_total += qty * server_price
            lines_payload.append({
                'line_id': line.id,
                'product_id': product.id,
                'sku': product.default_code or product.name,
                'quantity': qty,
                'available': available_qty,
                'cart_price': cart_price,
                'current_price': server_price,
                'is_published': bool(tmpl.is_published),
            })

        payload = {
            'order_id': order.id,
            'order_name': order.name,
            'source_version': self.source_version,
            'currency': order.currency_id.name,
            'cart_total': cart_total,
            'server_total': server_total,
            'lines': lines_payload,
        }
        return payload, issues, cart_total, server_total

    def action_validate(self, check_published=True):
        self.check_access('write')
        self._ecm_check_feature_enabled()
        self._ecm_lock_rows()
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('Only draft snapshots can be validated.'))
            payload, issues, cart_total, server_total = rec._ecm_evaluate_order_lines(check_published=check_published)
            with _ecm_allow_snapshot_lifecycle():
                rec.write({
                    'payload_json': json.dumps(payload, ensure_ascii=True),
                    'issues_json': json.dumps(issues, ensure_ascii=True),
                    'snapshot_amount_total': cart_total,
                    'server_amount_total': server_total,
                    'state': 'rejected' if issues else 'validated',
                })
        return True

    def action_confirm_snapshot(self):
        self.check_access('write')
        self._ecm_check_feature_enabled()
        self._ecm_lock_rows()
        from .sale_order_ext import _ecm_allow_snapshot_write
        for rec in self:
            if rec.state == 'confirmed':
                continue
            if rec.state != 'validated':
                raise UserError(_('Only validated snapshots can confirm the order.'))
            if rec.order_id.ecm_snapshot_version != rec.source_version:
                with _ecm_allow_snapshot_lifecycle():
                    rec.write({'state': 'expired'})
                raise UserError(_('Snapshot expired because the order was modified. Re-validate a new snapshot.'))
            rec.order_id._ecm_lock_stock_products(check_stock=False)
            _payload, issues, _cart_total, _server_total = rec._ecm_evaluate_order_lines(check_published=True)
            if issues:
                with _ecm_allow_snapshot_lifecycle():
                    rec.write({
                        'issues_json': json.dumps(issues, ensure_ascii=True),
                        'state': 'rejected',
                    })
                raise UserError(_('Cart price or stock changed before confirmation. Please review and re-confirm.'))
            with _ecm_allow_snapshot_write():
                rec.order_id.write({'ecm_price_snapshot': rec.payload_json})
            rec.order_id.action_confirm()
            with _ecm_allow_snapshot_lifecycle():
                rec.write({'state': 'confirmed'})
        return True

    def action_expire(self):
        if not self:
            return True
        self.check_access('write')
        self._ecm_lock_rows()
        expirable = self.filtered(lambda r: r.state in ('draft', 'validated'))
        if expirable:
            with _ecm_allow_snapshot_lifecycle():
                expirable.write({'state': 'expired'})
        return True