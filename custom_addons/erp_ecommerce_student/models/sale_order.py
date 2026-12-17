from odoo import api, fields, models
from odoo.exceptions import ValidationError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    student_note = fields.Char(string='Customer Note / Proposal', copy=False)
    ai_recommendation_score = fields.Float(string='AI Score', readonly=True, copy=False)
    ecm_fulfillment_status = fields.Selection(
        [
            ('pending', 'Chờ xử lý'),
            ('packed', 'Đã đóng gói'),
            ('shipping', 'Đang giao'),
            ('delivered', 'Đã giao'),
            ('failed', 'Giao thất bại'),
        ],
        string='Trạng thái giao nhận',
        default='pending',
        tracking=True,
        copy=False,
    )
    ecm_tracking_code = fields.Char(string='Mã vận đơn', copy=False)

    @api.constrains('order_line')
    def _check_order_lines_valid(self):
        for order in self:
            for line in order.order_line:
                if line.product_uom_qty <= 0:
                    raise ValidationError('Số lượng sản phẩm trong đơn phải lớn hơn 0.')

    def action_mark_ecm_delivered(self):
        self.check_access('write')
        for order in self:
            if order.ecm_fulfillment_status != 'delivered':
                order.ecm_fulfillment_status = 'delivered'


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    is_ai_suggested = fields.Boolean(string='AI Suggested', default=False, copy=False)

    @api.constrains('product_id', 'order_id')
    def _check_published_for_website_order(self):
        for line in self:
            order = line.order_id
            if order.website_id and line.product_id:
                tmpl = line.product_id.product_tmpl_id
                if not tmpl.is_published and not self.env.user.has_group('sales_team.group_sale_salesman'):
                    raise ValidationError('Sản phẩm chưa được công bố trên website, không thể đặt hàng.')
                if tmpl.list_price <= 0 and not line.is_delivery:
                    raise ValidationError('Sản phẩm thiếu giá hợp lệ, không thể đặt hàng.')
