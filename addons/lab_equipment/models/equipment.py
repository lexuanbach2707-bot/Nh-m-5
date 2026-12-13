from odoo import api, fields, models

class EquipmentCategory(models.Model):
    _name = "lab.equipment.category"
    _description = "Equipment Category"
    _order = "name"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    equipment_ids = fields.One2many("lab.equipment", "category_id", string="Equipment")

    _unique_name = models.Constraint("UNIQUE(name)", "Category name must be unique.")

class Equipment(models.Model):
    _name = "lab.equipment"
    _description = "Lab Equipment"
    _order = "code, id"

    name = fields.Char(required=True)
    code = fields.Char(required=True, copy=False, index=True)
    category_id = fields.Many2one("lab.equipment.category", required=True, ondelete="restrict")
    purchase_date = fields.Date(default=fields.Date.context_today)
    quantity = fields.Integer(required=True, default=1)
    currency_id = fields.Many2one(
        "res.currency", required=True,
        default=lambda self: self.env.ref("base.VND"), readonly=True
    )
    unit_price = fields.Monetary(required=True, default=0.0)
    total_value = fields.Monetary(compute="_compute_total_value", store=True)
    state = fields.Selection([
        ("available", "Available"),
        ("in_use", "In Use"),
        ("maintenance", "Maintenance"),
    ], default="available", required=True)
    note = fields.Text()
    active = fields.Boolean(default=True)

    _unique_code = models.Constraint("UNIQUE(code)", "Equipment code must be unique.")
    _positive_quantity = models.Constraint("CHECK(quantity > 0)", "Quantity must be positive.")
    _nonnegative_price = models.Constraint("CHECK(unit_price >= 0)", "Unit price cannot be negative.")

    @api.depends("quantity", "unit_price", "currency_id")
    def _compute_total_value(self):
        for record in self:
            amount = record.quantity * record.unit_price
            record.total_value = record.currency_id.round(amount) if record.currency_id else amount

    def action_start_use(self):
        self.write({"state": "in_use"})

    def action_maintenance(self):
        self.write({"state": "maintenance"})

    def action_available(self):
        self.write({"state": "available"})
