from odoo import fields, models


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    scan_ids = fields.One2many("purchase.scan", "order_id", "Notas lidas")
    scan_count = fields.Integer(compute="_compute_scan_count")

    def _compute_scan_count(self):
        for order in self:
            order.scan_count = len(order.scan_ids)

    def action_open_scans(self):
        self.ensure_one()
        if len(self.scan_ids) == 1:
            return self.scan_ids.action_open()
        return dict(self.env["ir.actions.act_window"]._for_xml_id("purchase_receipt_scanner.action_scans"), domain=[("order_id", "=", self.id)])
