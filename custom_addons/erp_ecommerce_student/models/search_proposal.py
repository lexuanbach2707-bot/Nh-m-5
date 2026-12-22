from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

class EcommerceAiProposal(models.Model):
    _name = "erp.ecommerce.search.proposal"
    _description = "Ecommerce AI search proposal"
    _order = "id desc"

    task = fields.Selection([("ECM-AI-01", "Semantic search")], required=True, readonly=True)
    query = fields.Char(required=True, readonly=True)
    requester_id = fields.Many2one("res.users", required=True, readonly=True)
    website_id = fields.Many2one("website", required=True, readonly=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True)
    model_version = fields.Char(readonly=True)
    result = fields.Json(readonly=True)  # snapshot: id, write_date, price, score, reason
    result_text = fields.Text(compute="_compute_result_text")
    state = fields.Selection([("draft", "Draft"), ("accepted", "Accepted"), ("rejected", "Rejected")],
                             default="draft", required=True, readonly=True)
    reviewer_id = fields.Many2one("res.users", readonly=True)

    @api.depends("result")
    def _compute_result_text(self):
        for rec in self:
            rec.result_text = "\n".join(
                "%(id)s | %(name)s | %(price)s | %(score)s | %(reason)s" % r for r in rec.result or [])

    def _review(self, state):
        if not self.env.user.has_group("erp_ecommerce_student.group_search_reviewer"):
            raise AccessError("Bạn không có quyền review.")
        self.check_access("read")
        if any(rec.state != "draft" for rec in self):
            raise UserError("Đề xuất đã được review.")
        self.sudo().write({"state": state, "reviewer_id": self.env.uid})

    def action_accept(self):
        self._review("accepted")

    def action_reject(self):
        self._review("rejected")
