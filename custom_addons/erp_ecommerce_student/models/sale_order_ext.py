# -*- coding: utf-8 -*-
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import hmac
import json
import math
import requests
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

_ALLOW_FULFILLMENT_RESET = ContextVar('ecm_allow_fulfillment_reset', default=False)
_ALLOW_VERSION_WRITE = ContextVar('ecm_allow_version_write', default=False)
_ALLOW_SNAPSHOT_WRITE = ContextVar('ecm_allow_snapshot_write', default=False)
_ALLOW_IDEMPOTENCY_WRITE = ContextVar('ecm_allow_idempotency_write', default=False)
_SKIP_VERSION_BUMP = ContextVar('ecm_skip_version_bump', default=False)


@contextmanager
def _ecm_allow_fulfillment_reset():
    token = _ALLOW_FULFILLMENT_RESET.set(True)
    try:
        yield
    finally:
        _ALLOW_FULFILLMENT_RESET.reset(token)


@contextmanager
def _ecm_allow_version_write():
    token = _ALLOW_VERSION_WRITE.set(True)
    try:
        yield
    finally:
        _ALLOW_VERSION_WRITE.reset(token)


@contextmanager
def _ecm_allow_snapshot_write():
    token = _ALLOW_SNAPSHOT_WRITE.set(True)
    try:
        yield
    finally:
        _ALLOW_SNAPSHOT_WRITE.reset(token)


@contextmanager
def _ecm_allow_idempotency_write():
    token = _ALLOW_IDEMPOTENCY_WRITE.set(True)
    try:
        yield
    finally:
        _ALLOW_IDEMPOTENCY_WRITE.reset(token)


@contextmanager
def _ecm_skip_version_bump():
    token = _SKIP_VERSION_BUMP.set(True)
    try:
        yield
    finally:
        _SKIP_VERSION_BUMP.reset(token)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    ecm_snapshot_version = fields.Integer(string='Snapshot Version', default=1, copy=False, readonly=True)
    ecm_price_snapshot = fields.Text(string='Price Snapshot (JSON)', copy=False, readonly=True)
    ecm_payment_idempotency_key = fields.Char(string='Payment Idempotency Key', copy=False, readonly=True, index=True)
    ecm_ai_review_ids = fields.One2many('ecommerce.ai.review', 'order_id', string='Legacy AI Reviews')
    ecm_snapshot_ids = fields.One2many('erp.ecommerce.cart.snapshot', 'order_id', string='Cart & Price Snapshots')
    ecm_return_request_ids = fields.One2many('erp.ecommerce.return.request', 'order_id', string='Return & Refund Requests')
    ecm_ai_run_ids = fields.One2many('erp.ecommerce.ai.run', 'order_id', string='AI Runs')
    ecm_ai_proposal_ids = fields.One2many('erp.ecommerce.ai.proposal', 'order_id', string='AI Proposals')
    ecm_requires_manual_review = fields.Boolean(string='Requires Manual Review', compute='_compute_ecm_review', store=True)
    ecm_payment_status = fields.Selection(
        [('unpaid', 'Unpaid'), ('pending', 'Pending'), ('paid', 'Paid'), ('refunded', 'Refunded')],
        string='ECM Payment Status', compute='_compute_ecm_order_statuses', store=True,
    )
    ecm_fulfillment_status = fields.Selection(
        [
            ('not_started', 'Not Started'),
            ('reserved', 'Reserved'),
            ('partial', 'Partially Delivered'),
            ('delivered', 'Delivered'),
            ('pending', 'Pending'),
            ('packed', 'Packed'),
            ('shipping', 'Shipping'),
            ('failed', 'Failed'),
        ],
        string='ECM Fulfillment Status',
        compute='_compute_ecm_order_statuses',
        store=True,
        readonly=False,
        tracking=True,
        copy=False,
        default='not_started',
    )

    _ecm_payment_idempotency_key_unique = models.Constraint(
        'UNIQUE(ecm_payment_idempotency_key)',
        'Payment idempotency key must be unique across orders.',
    )

    def _ecm_get_ai_config(self):
        self.ensure_one()
        website = self.website_id.sudo()
        if website and website.company_id and self.company_id and website.company_id != self.company_id:
            website = self.env['website']
        if not website:
            website = (
                self.env['website'].sudo().search([('company_id', '=', self.company_id.id)], limit=1)
                or self.env['website'].sudo().search([('company_id', '=', False)], limit=1)
            )
        endpoint = (website.ecm_ai_model_endpoint or '').rstrip('/') if website else ''
        threshold = website.ecm_ai_risk_threshold if website and website.ecm_ai_risk_threshold > 0 else 0.7
        return endpoint, threshold

    @api.depends('ecm_ai_review_ids.status', 'ecm_ai_review_ids.risk_score')
    def _compute_ecm_review(self):
        for order in self:
            _, threshold = order._ecm_get_ai_config()
            flagged = order.ecm_ai_review_ids.filtered(
                lambda r: r.status != 'approved' and (r.status == 'flagged' or r.risk_score >= threshold)
            )
            order.ecm_requires_manual_review = bool(flagged)

    @api.depends(
        'transaction_ids.state', 'invoice_ids.state', 'invoice_ids.payment_state',
        'picking_ids.state', 'order_line.product_uom_qty', 'order_line.qty_delivered',
        'ecm_payment_idempotency_key', 'ecm_return_request_ids.refund_state',
    )
    def _compute_ecm_order_statuses(self):
        for order in self:
            if order.ecm_return_request_ids.filtered(lambda r: r.refund_state == 'refunded'):
                order.ecm_payment_status = 'refunded'
            elif order.transaction_ids.filtered(lambda t: t.state == 'done') or order.invoice_ids.filtered(
                lambda i: i.state == 'posted' and i.payment_state in ('paid', 'in_payment')
            ):
                order.ecm_payment_status = 'paid'
            elif order.transaction_ids.filtered(lambda t: t.state in ('pending', 'authorized')) or order.ecm_payment_idempotency_key:
                order.ecm_payment_status = 'pending'
            else:
                order.ecm_payment_status = 'unpaid'

            prev_status = order.ecm_fulfillment_status
            if prev_status == 'delivered' and not _ALLOW_FULFILLMENT_RESET.get():
                order.ecm_fulfillment_status = 'delivered'
                continue
            product_lines = order.order_line.filtered(lambda l: not l.display_type and l.product_id)
            total_ordered = sum(product_lines.mapped('product_uom_qty'))
            total_delivered = sum(product_lines.mapped('qty_delivered'))
            if total_ordered > 0.0 and total_delivered >= total_ordered - 1e-6:
                order.ecm_fulfillment_status = 'delivered'
            elif total_delivered > 0.0:
                order.ecm_fulfillment_status = 'partial'
            elif order.picking_ids.filtered(lambda p: p.state == 'assigned'):
                order.ecm_fulfillment_status = 'reserved'
            elif prev_status in ('packed', 'shipping', 'failed') and not _ALLOW_FULFILLMENT_RESET.get():
                order.ecm_fulfillment_status = prev_status
            else:
                order.ecm_fulfillment_status = 'not_started'

    @api.constrains('ecm_payment_idempotency_key')
    def _check_ecm_payment_idempotency_key(self):
        for order in self:
            if not order.ecm_payment_idempotency_key:
                continue
            dup = self.sudo().search_count([('ecm_payment_idempotency_key', '=', order.ecm_payment_idempotency_key), ('id', '!=', order.id)])
            if dup:
                raise ValidationError(_('Payment idempotency key must be unique across orders.'))

    def _ecm_bump_snapshot_version(self):
        for order in self.filtered(lambda o: o.state in ('draft', 'sent')):
            with _ecm_allow_version_write(), _ecm_skip_version_bump():
                order.write({
                    'ecm_snapshot_version': order.ecm_snapshot_version + 1,
                })
            stale_snaps = order.ecm_snapshot_ids.sudo().filtered(lambda s: s.state in ('draft', 'validated'))
            if stale_snaps:
                stale_snaps.action_expire()
            stale_props = order.ecm_ai_proposal_ids.sudo().filtered(lambda p: p.state == 'proposed')
            if stale_props:
                stale_props.action_expire(reason='Order lines modified; source version bumped.')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('ecm_price_snapshot') and not _ALLOW_SNAPSHOT_WRITE.get():
                raise UserError(_('Price snapshot is system-managed and cannot be set manually.'))
            if vals.get('ecm_payment_idempotency_key') and not _ALLOW_IDEMPOTENCY_WRITE.get():
                raise UserError(_('Payment idempotency key is system-managed and cannot be set manually.'))
            if 'ecm_snapshot_version' in vals and vals['ecm_snapshot_version'] != 1 and not (self.env.su or _ALLOW_VERSION_WRITE.get()):
                raise UserError(_('Snapshot version is system-managed.'))
        return super().create(vals_list)

    def write(self, vals):
        if 'ecm_price_snapshot' in vals and not _ALLOW_SNAPSHOT_WRITE.get():
            raise UserError(_('Price snapshot is system-managed and cannot be modified directly.'))
        if 'ecm_payment_idempotency_key' in vals and not _ALLOW_IDEMPOTENCY_WRITE.get():
            raise UserError(_('Payment idempotency key is system-managed and cannot be modified directly.'))
        if 'ecm_snapshot_version' in vals and not _ALLOW_VERSION_WRITE.get():
            raise UserError(_('Snapshot version is system-managed and cannot be modified directly.'))
        res = super().write(vals)
        if 'order_line' in vals and not _SKIP_VERSION_BUMP.get():
            self._ecm_bump_snapshot_version()
        return res

    def _ecm_get_product_server_price(self, product, qty=1.0, uom=None):
        self.ensure_one()
        company = self.company_id or self.env.company
        product = product.with_company(company)
        try:
            safe_qty = float(qty)
            if isinstance(qty, bool) or not math.isfinite(safe_qty) or safe_qty <= 0.0:
                safe_qty = 1.0
        except (TypeError, ValueError):
            safe_qty = 1.0
        if self.pricelist_id:
            try:
                kwargs = {
                    'uom': uom or product.uom_id,
                    'date': self.date_order or fields.Date.context_today(self),
                }
                if self.currency_id:
                    kwargs['currency'] = self.currency_id
                return float(self.pricelist_id.with_company(company)._get_product_price(
                    product, safe_qty, **kwargs
                ))
            except (AttributeError, KeyError, TypeError, ValueError):
                pass
        if hasattr(product, '_get_combination_info_variant'):
            try:
                return float(product._get_combination_info_variant()['price'])
            except (RuntimeError, AttributeError):
                pass
        base_price = float(product.lst_price)
        if self.currency_id and product.currency_id and product.currency_id != self.currency_id:
            base_price = float(product.currency_id._convert(
                base_price,
                self.currency_id,
                company,
                self.date_order or fields.Date.context_today(self),
            ))
        return base_price

    def _ecm_build_price_snapshot(self):
        self.ensure_one()
        lines = []
        for line in self.order_line.filtered(lambda l: not l.display_type and l.product_id):
            lines.append({
                'line_id': line.id,
                'product_id': line.product_id.id,
                'qty': line.product_uom_qty,
                'price_unit': line.price_unit,
                'server_price': self._ecm_get_product_server_price(line.product_id, qty=line.product_uom_qty, uom=line.product_uom_id),
            })
        return json.dumps({
            'version': self.ecm_snapshot_version,
            'currency': self.currency_id.name,
            'amount_total': self.amount_total,
            'lines': lines,
        }, ensure_ascii=True)

    def ecm_verify_server_prices(self):
        for order in self:
            for line in order.order_line.filtered(lambda l: not l.display_type and l.product_id):
                qty = float(line.product_uom_qty)
                price = float(line.price_unit)
                if not math.isfinite(qty) or qty <= 0:
                    raise ValidationError(_('Product quantity must be greater than 0.'))
                if not math.isfinite(price) or price < 0:
                    raise ValidationError(_('Unit price cannot be negative.'))

    def _ecm_lock_stock_products(self, check_stock=False):
        for order in self:
            product_lines = order.order_line.filtered(lambda l: not l.display_type and l.product_id)
            if not product_lines:
                continue
            qty_by_product = {}
            for line in product_lines:
                product = line.product_id.with_company(order.company_id)
                is_storable = (
                    bool(product.is_storable)
                    if 'is_storable' in product._fields
                    else (product.type == 'product')
                )
                if is_storable:
                    qty_by_product[product.id] = qty_by_product.get(product.id, 0.0) + float(line.product_uom_qty)
            if not qty_by_product:
                continue
            product_ids = sorted(qty_by_product.keys())
            self.env.flush_all()
            self.env.cr.execute(
                'SELECT id FROM product_product WHERE id = ANY(%s) ORDER BY id FOR NO KEY UPDATE',
                (product_ids,),
            )
            locked = self.env['product.product'].sudo().with_company(order.company_id).browse(product_ids)
            locked.invalidate_recordset(['free_qty', 'virtual_available'])
            if check_stock:
                for product in locked:
                    available = float(product.free_qty if 'free_qty' in product._fields else product.virtual_available)
                    needed = qty_by_product[product.id]
                    if not math.isfinite(needed) or needed > available + 1e-6:
                        raise UserError(
                            _('Insufficient available stock for %s (requested %.2f, available %.2f).')
                            % (product.display_name, needed, available)
                        )

    def ecm_create_cart_snapshot(self, business_key, expected_version=None):
        self.ensure_one()
        existing = self.env['erp.ecommerce.cart.snapshot'].search([('business_key', '=', business_key)], limit=1)
        if existing:
            return existing
        return self.env['erp.ecommerce.cart.snapshot'].create({
            'order_id': self.id,
            'business_key': business_key,
            'source_version': self.ecm_snapshot_version,
            'expected_version': expected_version if expected_version is not None else self.ecm_snapshot_version,
        })

    def action_confirm(self):
        self.ecm_verify_server_prices()
        is_manager = (
            self.env.is_superuser()
            or self.env.user.has_group('erp_ecommerce_student.group_ecm_student_manager')
            or self.env.user.has_group('sales_team.group_sale_manager')
        )
        for order in self:
            if order.ecm_requires_manual_review and not is_manager:
                raise UserError(_('Order %s requires manual AI review approval before confirmation.') % (order.name,))
            if order.website_id or order.ecm_snapshot_ids or self.env.context.get('ecm_enforce_stock_lock'):
                order._ecm_lock_stock_products(check_stock=True)
            if not order.ecm_price_snapshot:
                with _ecm_allow_snapshot_write():
                    order.write({'ecm_price_snapshot': order._ecm_build_price_snapshot()})
        return super().action_confirm()

    def ecm_verify_webhook_signature(self, payload_bytes, signature):
        self.ensure_one()
        website = self.website_id.sudo()
        if website and website.company_id and self.company_id and website.company_id != self.company_id:
            return False
        if not website:
            website = (
                self.env['website'].sudo().search([('company_id', '=', self.company_id.id)], limit=1)
                or self.env['website'].sudo().search([('company_id', '=', False)], limit=1)
            )
        secret = (website.ecm_payment_webhook_secret or '').strip() if website else ''
        if not secret:
            return False
        if not signature:
            return False
        expected = hmac.new(secret.encode('utf-8'), payload_bytes, hashlib.sha256).hexdigest()
        sig = str(signature or '').strip()
        if sig.lower().startswith('sha256='):
            sig = sig.split('=', 1)[1].strip()
        if not sig:
            return False
        return hmac.compare_digest(expected.lower(), sig.lower())

    def ecm_register_payment_idempotency(self, idempotency_key):
        self.ensure_one()
        if idempotency_key is None or isinstance(idempotency_key, bool) or not str(idempotency_key).strip():
            raise UserError(_('Missing payment idempotency key.'))
        digest = hashlib.sha256(str(idempotency_key).strip().encode('utf-8')).hexdigest()
        existing = self.env['sale.order'].sudo().search(
            [('ecm_payment_idempotency_key', '=', digest), ('id', '!=', self.id)], limit=1
        )
        if existing:
            can_view_existing = (
                (not existing.company_id or existing.company_id in self.env.user.company_ids)
                and existing.with_user(self.env.user).has_access('read')
            )
            return {'status': 'duplicate', 'order_id': existing.id if can_view_existing else False}
        if self.ecm_payment_idempotency_key == digest:
            return {'status': 'already_processed', 'order_id': self.id}
        with _ecm_allow_idempotency_write():
            self.write({'ecm_payment_idempotency_key': digest})
        return {'status': 'accepted', 'order_id': self.id}

    def _ecm_calc_price_drift_ratio(self):
        self.ensure_one()
        if not self.ecm_price_snapshot:
            return 0.0
        try:
            snap = json.loads(self.ecm_price_snapshot)
            snap_total = float(snap.get('amount_total', self.amount_total))
            if snap_total <= 0:
                return 0.0
            return abs(float(self.amount_total) - snap_total) / snap_total
        except (ValueError, TypeError):
            return 0.0

    def action_run_ecm_ai_review(self):
        self.check_access('write')
        for order in self:
            website = order.website_id.sudo()
            if website and website.company_id and website.company_id != order.company_id:
                raise UserError(_('Order website belongs to a different company.'))
            if not website:
                website = (
                    self.env['website'].sudo().search([('company_id', '=', order.company_id.id)], limit=1)
                    or self.env['website'].sudo().search([('company_id', '=', False)], limit=1)
                )
            if website and not website.ecm_feature_enabled:
                raise UserError(_('Ecommerce custom features are currently disabled by configuration.'))
            ai_enabled = self.env['ir.config_parameter'].sudo().get_param('erp_ecommerce_student.ai_enabled', '0')
            if str(ai_enabled).strip().lower() not in ('1', 'true'):
                raise UserError(_('AI features are disabled. Enable erp_ecommerce_student.ai_enabled before running AI review.'))
            endpoint, threshold = order._ecm_get_ai_config()
            if not endpoint:
                order.message_post(body=_('Missing ecm_ai_model_endpoint configuration on Website.'))
                continue
            self.env['website']._ecm_validate_internal_endpoint(endpoint)

            product_lines = order.order_line.filtered(lambda l: not l.display_type and l.product_id)
            line_count = len(product_lines)
            total_qty = sum(product_lines.mapped('product_uom_qty'))
            tasks = [
                ('ECM-AI-01', '/predict/ecm-ai-01', {
                    'order_name': order.name or '', 'amount_total': order._ecm_amount_to_usd(),
                    'line_count': int(line_count), 'total_qty': float(total_qty),
                    'price_drift_ratio': float(order._ecm_calc_price_drift_ratio()),
                }),
            ]
            if order.partner_id and order.partner_id.ecm_ai_consent:
                past_orders = self.env['sale.order'].search_count([
                    ('id', '!=', order.id),
                    ('partner_id', '=', order.partner_id.id),
                    ('company_id', '=', order.company_id.id),
                    ('state', 'in', ['sale', 'done']),
                ])
                is_new_customer = 1 if past_orders == 0 else 0
                tasks.append(('ECM-AI-02', '/predict/ecm-ai-02', {
                    'order_name': order.name or '', 'amount_total': order._ecm_amount_to_usd(),
                    'line_count': int(line_count), 'total_qty': float(total_qty),
                    'is_new_customer': int(is_new_customer),
                }))
            else:
                order.message_post(body=_('Skipped ECM-AI-02 review: customer has not consented to AI personalization.'))
            for default_task, path, payload in tasks:
                try:
                    resp = requests.post(
                        f"{endpoint.rstrip('/')}{path}",
                        json=payload,
                        timeout=5,
                        allow_redirects=False,
                    )
                    if 300 <= resp.status_code < 400:
                        raise requests.RequestException('Redirects are not allowed for internal AI endpoints.')
                    resp.raise_for_status()
                    data = resp.json()
                    if not isinstance(data, dict):
                        raise ValueError('Invalid JSON payload from AI endpoint.')
                    raw_score = float(data.get('score', 0.0))
                    if raw_score != raw_score or raw_score in (float('inf'), float('-inf')):
                        raise ValueError('Invalid non-finite score from AI endpoint.')
                    score = max(0.0, min(1.0, raw_score))
                    task_code = data.get('task_code', default_task)
                    if task_code not in ('ECM-AI-01', 'ECM-AI-02'):
                        task_code = default_task
                    from .ecommerce_ai_review import _ecm_allow_review_transition
                    with _ecm_allow_review_transition():
                        self.env['ecommerce.ai.review'].create({
                            'order_id': order.id,
                            'task_code': task_code,
                            'risk_score': score,
                            'status': 'flagged' if score >= threshold else 'pending',
                            'source_ref': data['source_reference'],
                            'proposal_summary': data['proposal'],
                        })
                except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
                    order.message_post(body=_('AI review error (%s): %s') % (path, type(exc).__name__))


    def _ecm_amount_to_usd(self):
        self.ensure_one()
        amount = float(self.amount_total)
        currency = self.currency_id
        if not currency or currency.name == 'USD' or amount == 0.0:
            return round(amount, 2)
        usd = self.env['res.currency'].sudo().with_context(active_test=False).search([('name', '=', 'USD')], limit=1)
        date = self.date_order.date() if self.date_order else fields.Date.context_today(self)
        company = self.company_id or self.env.company
        converted = currency._convert(amount, usd, company, date, round=False) if usd else amount
        if currency.name == 'VND' and abs(converted - amount) < 1e-6:
            raw_rate = self.env['ir.config_parameter'].sudo().get_param(
                'erp_ecommerce_student.vnd_per_usd', '25000.0'
            )
            try:
                vnd_per_usd = float(raw_rate)
            except (TypeError, ValueError):
                vnd_per_usd = 25000.0
            if vnd_per_usd > 0:
                return round(amount / vnd_per_usd, 2)
        return round(float(converted), 2)

    def _ecm_build_ai_payload(self, task_code):
        self.ensure_one()
        product_lines = self.order_line.filtered(lambda l: not l.display_type and l.product_id)
        payload = {
            'order_name': self.name or '',
            'amount_total': self._ecm_amount_to_usd(),
            'line_count': int(len(product_lines)),
            'total_qty': float(sum(product_lines.mapped('product_uom_qty'))),
        }
        if task_code == 'ECM-AI-01':
            payload['price_drift_ratio'] = float(self._ecm_calc_price_drift_ratio())
        else:
            is_new_customer = 1
            if self.partner_id:
                past_orders = self.env['sale.order'].sudo().search_count([
                    ('id', '!=', self.id),
                    ('company_id', '=', self.company_id.id),
                    ('partner_id', '=', self.partner_id.id),
                    ('state', 'in', ['sale', 'done']),
                ])
                is_new_customer = 1 if past_orders == 0 else 0
            payload['is_new_customer'] = int(is_new_customer)
        return payload

    def ecm_queue_ai_runs(self):
        queued_runs = self.env['erp.ecommerce.ai.run']
        for order in self:
            website = (order.website_id or self.env['website'].sudo().search([], limit=1)).sudo()
            if website and not website.ecm_feature_enabled:
                raise UserError(_('Ecommerce custom features are currently disabled by configuration.'))
            order_runs = self.env['erp.ecommerce.ai.run']
            key_01 = f'SO-{order.id}-v{order.ecm_snapshot_version}-ECM-AI-01'
            order_runs |= self.env['erp.ecommerce.ai.run'].create_or_get_run(
                'ECM-AI-01', key_01, order._ecm_build_ai_payload('ECM-AI-01'), order=order, partner=order.partner_id
            )
            if order.partner_id and order.partner_id.ecm_ai_consent:
                key_02 = f'SO-{order.id}-v{order.ecm_snapshot_version}-ECM-AI-02'
                order_runs |= self.env['erp.ecommerce.ai.run'].create_or_get_run(
                    'ECM-AI-02', key_02, order._ecm_build_ai_payload('ECM-AI-02'), order=order, partner=order.partner_id
                )
            else:
                order.message_post(body=_('Skipped ECM-AI-02 queue: customer has not granted AI consent.'))
            order.message_post(body=_('Queued AI run(s): %s') % ', '.join(order_runs.mapped('name')))
            queued_runs |= order_runs
        return queued_runs

    def action_queue_ecm_ai_runs(self):
        self.ecm_queue_ai_runs()
        return True


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def write(self, vals):
        res = super().write(vals)
        watched = {'product_id', 'product_uom_qty', 'price_unit', 'discount'}
        if any(k in vals for k in watched) and not _SKIP_VERSION_BUMP.get():
            orders = self.mapped('order_id').filtered(lambda o: o.exists() and o.state in ('draft', 'sent'))
            if orders:
                orders._ecm_bump_snapshot_version()
        return res