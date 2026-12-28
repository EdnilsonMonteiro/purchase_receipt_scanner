from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    receipt_scanner_threads = fields.Integer(
        "Núcleos usados na leitura", config_parameter="purchase_receipt_scanner.threads",
        help="Quantos núcleos do processador do servidor a leitura pode usar. Zero escolhe sozinho (até 4).",
    )
