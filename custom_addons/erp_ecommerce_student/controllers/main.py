from odoo import http
from odoo.http import request
from odoo.exceptions import AccessError, MissingError
from odoo.addons.portal.controllers.portal import CustomerPortal
from odoo.addons.website_sale.controllers.main import WebsiteSale


class WebsiteSaleStudent(WebsiteSale):

    @http.route(['/shop/cart/update'], type='http', auth='public', methods=['POST'], website=True)
    def cart_update(self, product_id, add_qty=1, set_qty=0, product_custom_attribute_values=None, no_variant_attribute_values=None, **kwargs):
        product = request.env['product.product'].sudo().browse(int(product_id)).exists()
        if product and (not product.product_tmpl_id.is_published or product.list_price <= 0):
            return request.not_found()
        return super().cart_update(
            product_id,
            add_qty=add_qty,
            set_qty=set_qty,
            product_custom_attribute_values=product_custom_attribute_values,
            no_variant_attribute_values=no_variant_attribute_values,
            **kwargs,
        )


class CustomerPortalStudent(CustomerPortal):

    @http.route(['/my/orders/<int:order_id>'], type='http', auth='public', website=True)
    def portal_order_page(self, order_id, report_type=None, access_token=None, message=False, download=False, **kw):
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
