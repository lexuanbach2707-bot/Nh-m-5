from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from .search_run import fingerprint


class EcommerceSearchProposal(models.Model):
    _name = "erp.ecommerce.search.proposal"
    _description = "Ecommerce AI search proposal"
    _order = "id desc"

    run_id = fields.Many2one("erp.ecommerce.search.run", readonly=True, ondelete="restrict")
    task = fields.Selection([("ECM-AI-01", "Semantic search")], required=True, readonly=True)
    query = fields.Char(required=True, readonly=True)
    requester_id = fields.Many2one("res.users", required=True, readonly=True)
    website_id = fields.Many2one("website", required=True, readonly=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True)
    model_version = fields.Char(readonly=True)
    result = fields.Json(readonly=True)
    result_text = fields.Text(compute="_compute_result_text")
    state = fields.Selection([("draft", "Draft"), ("abstained", "No result"), ("accepted", "Accepted"),
                              ("rejected", "Rejected"), ("expired", "Expired")],
                             default="draft", required=True, readonly=True)
    decision_reason = fields.Char()
    reviewer_id = fields.Many2one("res.users", readonly=True)

    @api.depends("result")
    def _compute_result_text(self):
        for rec in self:
            rec.result_text = "\n".join(
                "%(id)s | %(name)s | %(price)s | %(score)s | %(reason)s" % r for r in rec.result or [])

    def write(self, vals):
        # người review chỉ được sửa lý do; mọi thứ khác là snapshot bất biến
        if not self.env.su and (set(vals) - {"decision_reason"} or any(r.state not in ("draft", "abstained") for r in self)):
            raise AccessError("Không được sửa đề xuất.")
        return super().write(vals)

    def _check_reviewer(self):
        if not self.env.user.has_group("erp_ecommerce_student.group_search_reviewer"):
            raise AccessError("Bạn không có quyền review.")
        self.check_access("read")

    def action_accept(self):
        self._check_reviewer()
        for rec in self:
            if rec.state != "draft":
                raise UserError("Đề xuất không còn ở trạng thái chờ duyệt.")
            ids = [r["id"] for r in rec.result or []]
            products = {p.id: p for p in self.env["product.template"].sudo().browse(ids).exists()}
            fresh = all(r["id"] in products and fingerprint(products[r["id"]]) == r["fingerprint"]
                        for r in rec.result or [])
            rec.sudo().write({"state": "accepted" if fresh else "expired", "reviewer_id": self.env.uid})

    def action_reject(self):
        self._check_reviewer()
        for rec in self:
            if rec.state not in ("draft", "abstained"):
                raise UserError("Đề xuất đã được xử lý.")
            if not (rec.decision_reason or "").strip():
                raise UserError("Hãy ghi lý do trước khi từ chối.")
            rec.sudo().write({"state": "rejected", "reviewer_id": self.env.uid})
