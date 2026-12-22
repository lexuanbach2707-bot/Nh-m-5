import hashlib
import json
import math

from odoo import http
from odoo.fields import Domain
from odoo.http import request
from odoo.tools import html2plaintext

from ..models.search_run import fingerprint, load_model, rank


def _number(value):
    if value in (None, ""):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError
    return number


class AiSearch(http.Controller):

    def _search(self, query="", price_min=None, price_max=None, in_stock=False, limit=10):
        try:
            low, high = _number(price_min), _number(price_max)
            limit = max(1, min(int(limit), 20))
        except (TypeError, ValueError, OverflowError):
            return {"status": "invalid_input", "results": []}
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            return {"status": "invalid_input", "results": []}

        website = request.website
        Product = request.env["product.template"]  # KHÔNG sudo: giữ ACL/record rule
        if in_stock and "is_storable" not in Product._fields:
            return {"status": "stock_filter_unavailable", "results": []}
        domain = Domain(website.sale_product_domain()) & Domain("website_published", "=", True)
        items = []
        for product in Product.search(domain):
            # giá tính ở server, không nhận từ client
            price = product._get_combination_info()["price"]
            if (low is not None and price < low) or (high is not None and price > high):
                continue
            if in_stock and product.is_storable and not product.allow_out_of_stock_order:
                variants = product.sudo().product_variant_ids.with_context(warehouse_id=website.warehouse_id.id)
                if not any(v.free_qty > 0 for v in variants):
                    continue
            text = " ".join(filter(None, [
                product.name,
                html2plaintext(product.description_ecommerce or ""),
                product.description_sale,
                " ".join(product.attribute_line_ids.value_ids.mapped("name")),
            ]))
            items.append({"id": product.id, "name": product.name, "url": product.website_url,
                          "price": price, "text": text, "fingerprint": fingerprint(product)})

        try:
            results = rank(query, items, limit)
            version = load_model()["meta"]["data_sha256"][:12]
        except Exception:  # thiếu/hỏng model: báo rõ, không làm sập trang shop
            return {"status": "model_unavailable", "results": []}

        user = request.env.user
        if not user._is_public():
            payload = {"q": query.strip(), "items": items, "limit": limit, "model": version}
            key = hashlib.sha256(json.dumps(
                [user.id, website.id, payload], sort_keys=True).encode()).hexdigest()
            Run = request.env["erp.ecommerce.search.run"].sudo()
            if not Run.search_count([("business_key", "=", key)]):
                Run.create({"business_key": key, "query": query.strip(), "requester_id": user.id,
                            "website_id": website.id, "company_id": website.company_id.id,
                            "model_version": version, "snapshot": payload})
        return {"status": "ok" if results else "no_result", "results": results}

    @http.route("/shop/ai_search", type="jsonrpc", auth="public", website=True)
    def ai_search(self, query="", price_min=None, price_max=None, in_stock=False, limit=10):
        return self._search(query, price_min, price_max, in_stock, limit)

    @http.route("/shop/ai-search", type="http", auth="public", website=True, sitemap=False)
    def ai_search_page(self, q="", price_min="", price_max="", **kw):
        data = self._search(q, price_min, price_max) if q else {"status": "start", "results": []}
        return request.render("erp_ecommerce_student.ai_search_page", {
            "q": q, "price_min": price_min, "price_max": price_max,
            "status": data["status"], "results": data["results"],
            "currency": request.website.currency_id,
        })
