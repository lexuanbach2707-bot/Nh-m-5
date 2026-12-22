import math
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    student_note = fields.Char(string='Customer Note / Proposal', copy=False)
    ai_recommendation_score = fields.Float(string='AI Score', readonly=True, copy=False)

    # ECM-MF-04: Field ecm_fulfillment_status và ecm_snapshot_version được khai báo duy nhất tại sale_order_ext.py
    ecm_tracking_code = fields.Char(string='Mã vận đơn', copy=False)

    # RQ-CORE: Idempotency key & snapshot status
    ecm_business_key = fields.Char(string='Business Key', copy=False, index=True)
    ecm_snapshot_status = fields.Selection(
        [
            ('draft', 'Nháp'),
            ('valid', 'Hợp lệ'),
            ('expired', 'Hết hạn (có bản mới)'),
            ('rejected', 'Từ chối'),
        ],
        string='Trạng thái snapshot',
        default='draft',
        copy=False,
    )
    ecm_source_version = fields.Char(string='Source / Model Version', default='odoo-19.0', copy=False)

    _ecm_business_key_uniq = models.Constraint(
        'unique(ecm_business_key)',
        'Business key đã tồn tại, không thể tạo chứng từ trùng lặp.',
    )

    @api.constrains('order_line')
    def _check_order_lines_valid(self):
        for order in self:
            for line in order.order_line:
                if line.display_type or not line.product_id:
                    continue
                qty = float(line.product_uom_qty)
                if not math.isfinite(qty) or qty <= 0:
                    raise ValidationError('Số lượng sản phẩm trong đơn phải lớn hơn 0.')

    def action_mark_ecm_delivered(self):
        self.check_access('write')
        for order in self:
            if order.state == 'cancel':
                raise UserError('Không thể đánh dấu đã giao cho đơn hàng đã hủy.')
            if order.ecm_fulfillment_status != 'delivered':
                order.ecm_fulfillment_status = 'delivered'

    def action_ecm_supersede_snapshot(self):
        """RQ-CORE: Đánh dấu snapshot hiện tại (v1) hết hạn khi nâng lên bản v2 hợp lệ."""
        self.check_access('write')
        for order in self:
            order.write({'ecm_snapshot_status': 'expired'})


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    is_ai_suggested = fields.Boolean(string='AI Suggested', default=False, copy=False)

    @api.constrains('product_uom_qty')
    def _check_positive_qty(self):
        for line in self:
            if line.display_type or not line.product_id:
                continue
            qty = float(line.product_uom_qty)
            if not math.isfinite(qty) or qty <= 0:
                raise ValidationError('Số lượng sản phẩm trong đơn phải lớn hơn 0.')

    @api.constrains('product_id', 'order_id')
    def _check_published_for_website_order(self):
        for line in self:
            if line.display_type or not line.product_id:
                continue
            order = line.order_id
            if order.website_id and line.product_id:
                product = line.product_id
                tmpl = product.product_tmpl_id
                if order.company_id and product.company_id and product.company_id != order.company_id:
                    raise ValidationError('Sản phẩm không thuộc công ty của đơn hàng.')
                if (not product.active or not tmpl.active or not tmpl.is_published) and not self.env.user.has_group('sales_team.group_sale_salesman'):
                    raise ValidationError('Sản phẩm chưa được công bố trên website, không thể đặt hàng.')
                if not line.is_delivery:
                    if not product.sale_ok and not self.env.user.has_group('sales_team.group_sale_salesman'):
                        raise ValidationError('Sản phẩm hiện không được phép bán.')
                    price_val = float(product.lst_price if product.lst_price is not None else 0.0)
                    if not math.isfinite(price_val) or price_val <= 0:
                        raise ValidationError('Sản phẩm thiếu giá hợp lệ, không thể đặt hàng.')
               
 