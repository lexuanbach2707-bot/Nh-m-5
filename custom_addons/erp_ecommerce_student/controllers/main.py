# -*- coding: utf-8 -*-
import json
import math
from odoo import http
from odoo.exceptions import AccessError, MissingError, UserError, ValidationError
from odoo.http import request
from odoo.addons.sale.controllers.portal import CustomerPortal
from odoo.addons.website_sale.controllers.main import WebsiteSale


class EcommerceOrderGuardController(http.Controller):

    def _json_response(self, payload, status=200):
        return request.make_response(
            json.dumps(payload, ensure_ascii=True),
            headers=[
                ('Content-Type', 'application/json'),
                ('Cache-Control', 'no-store'),
                ('X-Content-Type-Options', 'nosniff'),
            ],
            status=status,
        )

    def _resolve_website_for_company(self, company):
        req_website = getattr(request, 'website', False)
        if req_website:
            ws = req_website.sudo()
            if not ws.company_id or not company or ws.company_id == company:
                return ws
        if company:
            ws = request.env['website'].sudo().search([('company_id', '=', company.id)], limit=1)
            if ws:
                return ws
        return request.env['website'].sudo().search([('company_id', '=', False)], limit=1)

    def _is_feature_enabled(self, order=None):
        if order:
            website = order.website_id.sudo()
            if website and website.company_id and order.company_id and website.company_id != order.company_id:
                return False
            if not website:
                website = self._resolve_website_for_company(order.company_id)
        else:
            website = self._resolve_website_for_company(request.env.user.company_id)
        return bool(website.ecm_feature_enabled) if website else True

    def _can_access_order(self, user, order):
        if order.company_id and order.company_id not in user.company_ids:
            return False
        if user.has_group('sales_team.group_sale_salesman'):
            return order.with_user(user).with_context(
                allowed_company_ids=user.company_ids.ids
            ).has_access('read')
        return order.partner_id == user.partner_id

    @http.route('/shop/ecm/add-guard', type='http', auth='public', methods=['POST'], csrf=False)
    def add_guard(self, **kwargs):
        if request.env.user._is_public():
            return self._json_response({'error': 'Authentication required'}, status=403)
        if not self._is_feature_enabled():
            return self._json_response({'error': 'Feature disabled'}, status=503)
        payload = request.httprequest.get_json(silent=True)
        if payload is None:
            payload = kwargs
        if not isinstance(payload, dict):
            return self._json_response({'error': 'Invalid payload'}, status=400)
        try:
            product_id = int(payload.get('product_id'))
            qty = float(payload.get('quantity', 1.0))
            if product_id <= 0 or not math.isfinite(qty) or qty <= 0:
                raise ValueError('Invalid product_id or quantity')
        except (TypeError, ValueError):
            return self._json_response({'error': 'Invalid product_id or quantity'}, status=400)
        product = request.env['product.product'].sudo().browse(product_id).exists()
        if not product:
            return self._json_response({'error': 'Product not found'}, status=404)
        if not product.active or not product.product_tmpl_id.active or not product.sale_ok or not product.product_tmpl_id.is_published:
            return self._json_response({'error': 'Unpublished product cannot be ordered'}, status=403)
        user = request.env.user
        raw_order_id = payload.get('order_id')
        created_new_order = False
        if raw_order_id not in (None, False, ''):
            try:
                order_id = int(raw_order_id)
                if order_id <= 0:
                    raise ValueError('order_id must be positive')
            except (TypeError, ValueError):
                return self._json_response({'error': 'Invalid order_id'}, status=400)
            order = request.env['sale.order'].sudo().browse(order_id).exists()
            if not order:
                return self._json_response({'error': 'Order not found'}, status=404)
            if not self._is_feature_enabled(order):
                return self._json_response({'error': 'Feature disabled'}, status=503)
            if not self._can_access_order(user, order):
                return self._json_response({'error': 'Forbidden'}, status=403)
            if order.state not in ('draft', 'sent'):
                return self._json_response({'error': 'Order cannot be modified in current state'}, status=409)
            if order.company_id and product.company_id and product.company_id != order.company_id:
                return self._json_response({'error': 'Product does not belong to order company'}, status=403)
        else:
            target_company = user.company_id
            if target_company and product.company_id and product.company_id != target_company:
                return self._json_response({'error': 'Product does not belong to order company'}, status=403)
            pre_price = float(product.with_company(target_company).lst_price or 0.0)
            if not math.isfinite(pre_price) or pre_price <= 0:
                return self._json_response({'error': 'Invalid server price'}, status=400)
            website = self._resolve_website_for_company(target_company)
            order_vals = {'partner_id': user.partner_id.id, 'company_id': target_company.id}
            if website and (not website.company_id or website.company_id in user.company_ids):
                order_vals['website_id'] = website.id
            order = request.env['sale.order'].sudo().with_company(target_company).create(order_vals)
            created_new_order = True
        server_price = float(order._ecm_get_product_server_price(product.with_company(order.company_id), qty=qty))
        if not math.isfinite(server_price) or server_price <= 0:
            if created_new_order:
                order.unlink()
            return self._json_response({'error': 'Invalid server price'}, status=400)
        line = request.env['sale.order.line'].sudo().with_company(order.company_id).create({
            'order_id': order.id, 'product_id': product.id, 'product_uom_qty': qty, 'price_unit': server_price,
        })
        return self._json_response({
            'order_id': order.id, 'line_id': line.id, 'server_price': server_price,
            'amount_total': float(order.amount_total), 'snapshot_version': order.ecm_snapshot_version,
        }, status=200)

    @http.route('/shop/ecm/order-guard', type='http', auth='public', methods=['POST'], csrf=False)
    def order_guard(self, **kwargs):
        if request.env.user._is_public():
            return self._json_response({'error': 'Authentication required'}, status=403)
        payload = request.httprequest.get_json(silent=True)
        if payload is None:
            payload = kwargs
        if not isinstance(payload, dict):
            return self._json_response({'error': 'Invalid payload'}, status=400)
        try:
            order_id = int(payload.get('order_id'))
            if order_id <= 0:
                raise ValueError('order_id must be positive')
        except (TypeError, ValueError):
            return self._json_response({'error': 'Invalid order_id'}, status=400)
        raw_key = payload.get('idempotency_key')
        idempotency_key = raw_key.strip() if isinstance(raw_key, str) else ''
        if not idempotency_key:
            return self._json_response({'error': 'Missing idempotency_key'}, status=400)
        order = request.env['sale.order'].sudo().browse(order_id).exists()
        if not order:
            return self._json_response({'error': 'Order not found'}, status=404)
        if not self._is_feature_enabled(order):
            return self._json_response({'error': 'Feature disabled'}, status=503)
        user = request.env.user
        if not self._can_access_order(user, order):
            return self._json_response({'error': 'Forbidden'}, status=403)
        try:
            order.ecm_verify_server_prices()
            result = order.ecm_register_payment_idempotency(idempotency_key)
        except (UserError, ValidationError) as exc:
            return self._json_response({'error': str(exc)}, status=400)
        return self._json_response(result, status=200)

    @http.route('/shop/ecm/payment-callback', type='http', auth='public', methods=['POST'], csrf=False)
    def payment_callback(self, **kwargs):
        raw_body = request.httprequest.get_data() or b''
        signature = request.httprequest.headers.get('X-ECM-Signature', '')
        payload = request.httprequest.get_json(silent=True)
        if payload is None:
            payload = kwargs
        if not isinstance(payload, dict):
            return self._json_response({'error': 'Invalid payload'}, status=400)
        try:
            order_id = int(payload.get('order_id'))
            if order_id <= 0:
                raise ValueError('Invalid order_id')
        except (TypeError, ValueError):
            return self._json_response({'error': 'Invalid order_id'}, status=400)
        raw_key = payload.get('idempotency_key')
        idempotency_key = raw_key.strip() if isinstance(raw_key, str) else ''
        if not idempotency_key:
            return self._json_response({'error': 'Missing idempotency_key'}, status=400)
        order = request.env['sale.order'].sudo().browse(order_id).exists()
        if not order:
            return self._json_response({'error': 'Order not found'}, status=404)
        if not self._is_feature_enabled(order):
            return self._json_response({'error': 'Feature disabled'}, status=503)
        if not order.ecm_verify_webhook_signature(raw_body, signature):
            return self._json_response({'error': 'Invalid callback signature'}, status=403)
        try:
            result = order.ecm_register_payment_idempotency(idempotency_key)
        except (UserError, ValidationError) as exc:
            return self._json_response({'error': str(exc)}, status=400)
        return self._json_response(result, status=200)

    @http.route('/shop/ecm/order/<int:order_id>', type='http', auth='public', methods=['GET'], csrf=False)
    def order_tracking(self, order_id, **kwargs):
        if request.env.user._is_public():
            return self._json_response({'error': 'Authentication required'}, status=403)
        order = request.env['sale.order'].sudo().browse(order_id).exists()
        if not order:
            return self._json_response({'error': 'Order not found'}, status=404)
        user = request.env.user
        if not self._can_access_order(user, order):
            return self._json_response({'error': 'Forbidden'}, status=403)
        lines = [
            {
                'line_id': l.id, 'sku': l.product_id.default_code or l.product_id.name,
                'ordered_qty': float(l.product_uom_qty), 'delivered_qty': float(l.qty_delivered),
                'remaining_qty': max(0.0, float(l.product_uom_qty) - float(l.qty_delivered)),
            }
            for l in order.order_line.filtered(lambda x: not x.display_type and x.product_id)
        ]
        return self._json_response({
            'order_id': order.id, 'name': order.name, 'state': order.state,
            'payment_status': order.ecm_payment_status, 'fulfillment_status': order.ecm_fulfillment_status,
            'snapshot_version': order.ecm_snapshot_version, 'lines': lines,
        }, status=200)

class WebsiteSaleStudent(WebsiteSale):

    @http.route(['/shop/cart/update'], type='http', auth='public', methods=['POST'], website=True)
    def cart_update(
        self,
        product_id,
        add_qty=1,
        set_qty=0,
        product_custom_attribute_values=None,
        no_variant_attribute_values=None,
        **kwargs,
    ):
        for forbidden_key in ('price_unit', 'amount', 'price_total', 'price_subtotal'):
            kwargs.pop(forbidden_key, None)

        try:
            pid = int(product_id)
        except (TypeError, ValueError):
            return request.not_found()

        product = request.env['product.product'].sudo().browse(pid).exists()
        try:
            add_val = float(add_qty or 0)
            set_val = float(set_qty or 0)
            adding = (
                not math.isfinite(add_val)
                or not math.isfinite(set_val)
                or add_val > 0
                or set_val > 0
            )
        except (TypeError, ValueError):
            adding = True

        website = getattr(request, 'website', False)
        wrong_company = bool(
            product
            and website
            and website.company_id
            and product.company_id
            and product.company_id != website.company_id
        )
        if adding and (
            not product
            or not product.active
            or not product.product_tmpl_id.active
            or not product.sale_ok
            or not product.product_tmpl_id.is_published
            or wrong_company
        ):
            return request.not_found()
        if adding:
            scoped_product = product.with_company(website.company_id) if (website and website.company_id) else product
            variant_price = float(scoped_product.lst_price or 0.0)
            if not math.isfinite(variant_price) or variant_price <= 0:
                return request.not_found()

        return super().cart_update(
            pid,
            add_qty=add_qty,
            set_qty=set_qty,
            product_custom_attribute_values=product_custom_attribute_values,
            no_variant_attribute_values=no_variant_attribute_values,
            **kwargs,
        )


class CustomerPortalStudent(CustomerPortal):

    @http.route(['/my/orders/<int:order_id>'], type='http', auth='public', website=True)
    def portal_order_page(
        self, order_id, report_type=None, access_token=None, message=False, download=False, **kw
    ):
        if not request.env.user._is_public() and not access_token:
            order = request.env['sale.order'].browse(order_id)
            try:
                order.check_access('read')
            except (AccessError, MissingError):
                return request.redirect('/my')
        return super().portal_order_page(
            order_id,
            report_type=report_type,
            access_token=access_token,
            message=message,
            download=download,
            **kw,
        )
