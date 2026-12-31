import base64
import os
import time
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from .. import reader

DATA = os.path.join(os.path.dirname(__file__), "data")


def photo(name):
    with open(os.path.join(DATA, name), "rb") as f:
        return {"name": name, "data": base64.b64encode(f.read()).decode()}


def item(text, qty, price, product=None, sure=True, doubt=False):
    return {
        "descricao": text, "nomes": [text], "qtd": qty, "unit": price, "total": round(qty * price, 2), "custo": 0, "duvida": doubt,
        "sugestoes": [{"product_id": product.id, "prob": 0.9, "nota": 1.1}] if product else [], "seguro": bool(product) and sure, "provavel": bool(product),
    }


def result(items, **extra):
    total = round(sum(i["total"] for i in items), 2)
    return dict({
        "itens": items, "soma": total, "total_nota": total, "total_pago": None, "estado": "CONFERE", "partner_id": None, "fornecedores": [], "cnpjs": [],
        "chave": None, "cabecalho": "DISTRIBUIDORA EXEMPLO", "foto_ruim": None, "segundos": 1, "leituras": [{"analises": []}],
    }, **extra)


class ScanCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.vat = False
        cls.env["purchase.scan"].search([]).unlink()
        cls.env["res.partner"].search([("name", "=", "Distribuidora Planalto Exemplo")]).active = False
        cls.buyer = new_test_user(cls.env, "scan_buyer", groups="purchase.group_purchase_user")
        cls.manager = new_test_user(cls.env, "scan_manager", groups="purchase.group_purchase_manager")
        cls.admin = new_test_user(cls.env, "scan_admin", groups="purchase.group_purchase_manager,base.group_system")
        cls.dozen = cls.env.ref("uom.product_uom_dozen")
        cls.unit = cls.env.ref("uom.product_uom_unit")
        cls.vendor = cls.env["res.partner"].create({"name": "Distribuidora Planalto Exemplo", "supplier_rank": 1})
        cls.beer, cls.cola, cls.water, cls.ice = cls.env["product.product"].create([
            {"name": n, "purchase_ok": True, "supplier_taxes_id": False}
            for n in ("Cerveja Brahma Duplo Malte 350ml", "Refrigerante Coca Cola 2L", "Água Mineral Cristalina Sem Gás 500ml", "Gelo em cubos 5kg")
        ])
        order = cls.env["purchase.order"].create({"partner_id": cls.vendor.id, "order_line": [
            (0, 0, {"product_id": cls.beer.id, "product_qty": 5, "product_uom": cls.dozen.id, "price_unit": 38.0}),
            (0, 0, {"product_id": cls.ice.id, "product_qty": 5, "product_uom": cls.unit.id, "price_unit": 7.9}),
        ]})
        order.button_confirm()
        cls.Scan = cls.env["purchase.scan"].with_user(cls.buyer)

    def scan(self, res, **kw):
        res["leituras"] = [{"analises": []}] * (1 + (len(self.Scan.browse(kw["scan_id"]).photo_ids) if kw.get("scan_id") else 0))
        scan = self.Scan.browse(self.Scan.send_photos([photo("nota_exemplo.jpg")], **kw))
        with patch.object(reader, "run", return_value=res) as run:
            scan.sudo()._read_photos()
        self.payload = run.call_args[0][0]
        return scan


@tagged("post_install", "-at_install")
class TestScan(ScanCase):
    def test_only_system_admin_downloads(self):
        with patch.object(reader, "download") as download, patch.object(reader, "remove") as remove:
            for user in (self.buyer, self.manager):
                with self.assertRaises(AccessError):
                    self.Scan.with_user(user).reader_download()
                with self.assertRaises(AccessError):
                    self.Scan.with_user(user).reader_remove()
            self.assertFalse(download.called or remove.called)
            self.Scan.with_user(self.admin).reader_download()
            self.assertTrue(download.called)
        self.assertFalse(self.Scan.reader_status()["admin"])

    def test_needs_purchase_access(self):
        outsider = new_test_user(self.env, "scan_outsider", groups="base.group_user")
        with self.assertRaises(AccessError):
            self.Scan.with_user(outsider).send_photos([photo("nota_exemplo.jpg")])

    def test_converts_what_browsers_do_not_open(self):
        with open(os.path.join(DATA, "nota_exemplo.jpg"), "rb") as f, patch.object(reader, "convert", return_value=f.read()) as convert:
            scan = self.Scan.browse(self.Scan.send_photos([photo("nota_exemplo.heic")]))
            self.assertEqual((convert.call_count, scan.photo_ids.name), (1, "nota_exemplo.jpg"))
            self.Scan.send_photos([photo("nota_exemplo.jpg")])
            self.assertEqual(convert.call_count, 1, "JPG não passa pela conversão")

    def test_several_photos_at_once(self):
        scan = self.Scan.browse(self.Scan.send_photos([photo("nota_folha1.jpg"), photo("nota_folha2.jpg")]))
        self.assertEqual(scan.photo_ids.mapped("name"), ["nota_folha1.jpg", "nota_folha2.jpg"])
        with self.assertRaises(UserError):
            self.Scan.send_photos([photo("nota_borrada.jpg")] * 7)

    def test_rejects_other_files(self):
        with patch.object(reader, "convert", side_effect=reader.ReaderError("não abre")), self.assertRaises(UserError):
            self.Scan.send_photos([{"name": "x.docx", "data": base64.b64encode(b"PK nada").decode()}])

    def test_order_from_note(self):
        scan = self.scan(result([item("CERV BRHMA DUPLO", 10, 38.9, self.beer), item("GELO", 12, 7.9, self.ice)], partner_id=self.vendor.id, fornecedores=[{"nota": 1.5, "partner_id": self.vendor.id, "motivo": "nome na nota"}]))
        self.assertEqual((scan.state, scan.partner_id, scan.matches), ("review", self.vendor, True))
        self.assertEqual(scan.line_ids.uom_id, self.dozen + self.unit, "a medida vem da última compra com preço parecido")
        self.assertFalse(any(scan.line_ids.mapped("warning")))
        self.buyer.email = False
        action = scan.action_create_order()
        order = self.env["purchase.order"].browse(action["res_id"])
        self.assertEqual((order.state, order.partner_id, order.amount_untaxed), ("draft", self.vendor, 483.8))
        self.assertEqual(order.order_line.mapped("price_unit"), [38.9, 7.9])
        self.assertEqual(order.message_ids.attachment_ids.mapped("name"), ["nota_exemplo.jpg"])
        self.assertEqual((scan.state, order.scan_count), ("done", 1))
        with self.assertRaises(UserError):
            scan.action_create_order()

    def test_missing_product_blocks_order(self):
        scan = self.scan(result([item("CERV", 1, 38, self.beer), item("ITEM NOVO", 1, 5)], partner_id=self.vendor.id))
        self.assertIn("Escolha o produto", scan.line_ids[1].warning)
        with self.assertRaisesRegex(UserError, "ITEM NOVO"):
            scan.action_create_order()

    def test_fills_existing_order(self):
        order = self.env["purchase.order"].create({"partner_id": self.vendor.id})
        scan = self.scan(result([item("GELO", 3, 7.9, self.ice)]), order_id=order.id)
        self.assertEqual(self.payload["partner_id"], self.vendor.id, "o fornecedor do pedido orienta a leitura")
        scan.action_create_order()
        self.assertEqual(order.order_line.product_id, self.ice)
        order.button_confirm()
        with self.assertRaises(UserError):
            self.Scan.send_photos([photo("nota_exemplo.jpg")], order_id=order.id)

    def test_second_photo_keeps_corrections(self):
        scan = self.scan(result([item("CERV BRHMA", 1, 38), item("GELO", 3, 7.9, self.ice)], foto_ruim="A foto está borrada."))
        self.assertEqual(scan.poll()["photo_warning"], "A foto está borrada.")
        scan.line_ids[0].write({"product_id": self.beer.id, "qty": 7})
        self.scan(result([item("CERV BRAHMA", 9, 38, self.ice), item("GELO 5KG", 4, 7.9, self.ice), item("AGUA", 2, 13.5, self.water)]), scan_id=scan.id)
        self.assertEqual(len(scan.photo_ids), 2)
        self.assertEqual([(l.product_id, l.qty) for l in scan.line_ids], [(self.beer, 7), (self.ice, 4), (self.water, 2)])

    def test_learns_from_done_notes(self):
        cnpj = "11222333000181"
        scan = self.scan(result([item("ITEM ESTRANHO", 1, 5)], cnpjs=[cnpj]))
        scan.partner_id = self.vendor
        scan.line_ids.product_id = self.water
        scan.action_create_order()
        self.scan(result([item("GELO", 1, 7.9, self.ice)]))
        self.assertIn({"partner_id": self.vendor.id, "texto": "ITEM ESTRANHO", "product_id": self.water.id}, self.payload["memoria"])
        self.assertIn(cnpj, [a["cnpj"] for a in self.payload["aprendidos"]])

    def test_taxes_outside_items(self):
        scan = self.scan(result([item("CERV", 2, 26.35, self.beer)], total_pago=68.18, partner_id=self.vendor.id))
        self.assertAlmostEqual(scan.amount_extra, 15.48)
        scan.spread_extra = True
        scan.action_create_order()
        self.assertAlmostEqual(scan.order_id.order_line.price_unit, 34.09)

    def test_duplicate_note(self):
        first = self.scan(result([item("GELO", 1, 7.9, self.ice)], partner_id=self.vendor.id))
        self.assertFalse(first.duplicate_id)
        first.action_create_order()
        self.assertEqual(self.scan(result([item("GELO", 1, 7.9, self.ice)])).duplicate_id, first)

    def test_price_warning(self):
        scan = self.scan(result([item("GELO", 1, 10.5, self.ice), item("CERV", 1, 3.2, self.beer), item("AGUA", 1, 13.5, self.water)], partner_id=self.vendor.id))
        self.assertIn("+33%", scan.line_ids[0].warning)
        self.assertIn("confira a medida", scan.line_ids[1].warning)
        self.assertIn("Primeira compra", scan.line_ids[2].warning)

    def test_reader_failure_does_not_block_queue(self):
        scan = self.Scan.browse(self.Scan.send_photos([photo("nota_exemplo.jpg")]))
        with patch.object(reader, "run", side_effect=reader.ReaderError("falhou")):
            self.env["purchase.scan"]._cron_read()
        self.assertEqual((scan.state, scan.error), ("error", "falhou"))

    def test_other_company_is_hidden(self):
        scan = self.scan(result([item("GELO", 1, 7.9, self.ice)]))
        other = self.env["res.company"].create({"name": "Outra"})
        user = new_test_user(self.env, "scan_other", groups="purchase.group_purchase_user", company_id=other.id, company_ids=[(6, 0, other.ids)])
        with self.assertRaises(AccessError):
            scan.with_user(user).read(["name"])


@tagged("post_install", "-at_install")
class TestReader(ScanCase):
    """Lê de verdade a nota fictícia; só roda onde o leitor já foi baixado."""

    def setUp(self):
        super().setUp()
        if reader.status()["state"] != "ready":
            self.skipTest("leitor não baixado neste servidor")

    def read(self, name, scan_id=False):
        scan = self.Scan.browse(self.Scan.send_photos([photo(name)], scan_id=scan_id))
        scan.sudo()._read_photos()
        self.assertEqual(scan.state, "review", scan.error)
        return scan

    def test_good_photo(self):
        start = time.time()
        scan = self.read("nota_exemplo.jpg")
        self.assertLess(time.time() - start, 60)
        self.assertEqual(scan.line_ids.mapped(lambda l: (l.qty, l.price_unit)), [(10, 38.9), (5, 52.74), (8, 13.5), (2, 148.8), (15, 4.35), (12, 7.9)])
        self.assertTrue(scan.matches)
        self.assertEqual(scan.partner_id.name, self.vendor.name)
        self.assertEqual(scan.line_ids[0].product_id.name, self.beer.name, "BRHMA deve virar Brahma")

    def test_note_in_two_parts(self):
        scan = self.read("nota_duas_partes.jpg")
        self.assertEqual(scan.line_ids.mapped(lambda l: (l.qty, l.price_unit)), [(2, 81.4), (6, 8.19), (6, 8.19), (12, 3.25), (5, 28.14), (1, 92.28), (3, 52.56)])
        self.assertEqual((scan.matches, scan.amount_note), (True, 690.74))

    def test_two_sheets_with_tax_per_item(self):
        """Várias linhas por item, valores repetidos em outras colunas e o preço com imposto numa linha à parte."""
        scan = self.read("nota_folha1.jpg")
        self.assertFalse(scan.matches)
        self.assertIn("falta a foto da folha 2", scan.photo_warning)
        self.read("nota_folha2.jpg", scan.id)
        self.assertEqual(scan.line_ids.mapped(lambda l: (l.qty, l.price_unit)), [(3, 18.92), (2, 30.76), (5, 52.8), (1, 40.9), (2, 57.02), (1, 42.69), (4, 42.12)])
        self.assertEqual((scan.matches, scan.amount_note, scan.amount_extra), (True, 748.39, 0))
        self.assertFalse(scan.photo_warning)
        self.assertIn("LIMAO SERRANO", scan.line_ids[0].text)

    def test_heic_and_pdf(self):
        for name in ("nota_exemplo.heic", "nota_exemplo.pdf"):
            with self.subTest(name):
                scan = self.read(name)
                self.assertTrue(scan.matches)
                self.assertEqual(len(scan.line_ids), 6)

    def test_convert_refuses_garbage(self):
        for raw in (b"PK\x03\x04 nada", b"%PDF-1.4 nada", b"<svg xmlns='http://www.w3.org/2000/svg'/>"):
            with self.assertRaises(reader.ReaderError):
                reader.convert(raw)

    def test_bad_photo_then_another(self):
        scan = self.read("nota_borrada.jpg")
        self.assertIn("borrada", scan.photo_warning)
        self.read("nota_exemplo.jpg", scan.id)
        self.assertTrue(scan.matches)
        self.assertFalse(scan.photo_warning)
