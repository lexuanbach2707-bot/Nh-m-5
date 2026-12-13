from odoo import fields, models

class SaleOrder(models.Model):
    _inherit = "sale.order"

    lab_project_code = fields.Char(
        string="Internal Project Code",
        copy=False,
        index=True,
        help="Internal reference linking this order to a project.",
    )
