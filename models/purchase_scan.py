import base64
import difflib
import hashlib
import os
import re
from datetime import timedelta

from odoo import _, api, fields, models, modules
from odoo.exceptions import AccessError, UserError
from odoo.tools import float_is_zero, float_round
from odoo.tools.mimetypes import guess_mimetype

from .. import reader

IMAGES = ("image/jpeg", "image/png", "image/webp")
MAX_BYTES = 25 * 1024 * 1024
MAX_PHOTOS = 6
HISTORY_DAYS = 730


class PurchaseScan(models.Model):
    _name = "purchase.scan"
    _description = "Nota de compra lida por foto"
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char("Nota", compute="_compute_name", store=True)
    state = fields.Selection(
        [("queued", "Na fila"), ("reading", "Lendo"), ("review", "Revisar"), ("done", "Lançada"), ("error", "Falhou")],
        "Situação", default="queued", required=True, readonly=True, index=True,
    )
    company_id = fields.Many2one("res.company", "Empresa", required=True, default=lambda s: s.env.company, readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    user_id = fields.Many2one("res.users", "Enviada por", default=lambda s: s.env.user, readonly=True)
    photo_ids = fields.One2many("purchase.scan.photo", "scan_id", "Fotos", readonly=True)
    line_ids = fields.One2many("purchase.scan.line", "scan_id", "Itens")
    order_id = fields.Many2one("purchase.order", "Pedido de compra", readonly=True, check_company=True, ondelete="set null", index=True)

    partner_id = fields.Many2one("res.partner", "Fornecedor", check_company=True)
    partner_read_id = fields.Many2one("res.partner", readonly=True)
    partner_reason = fields.Char("Como foi reconhecido", readonly=True)
    partner_suggestions = fields.Json(readonly=True)
    note_number = fields.Char("Número da nota")
    access_key = fields.Char("Chave de acesso", readonly=True, index=True)
    cnpj = fields.Char("CNPJ lido", readonly=True)
    header = fields.Char(readonly=True)

    amount_note = fields.Monetary("Total da nota", help="Total impresso na nota. Corrija se a leitura estiver errada.")
    amount_paid = fields.Monetary("Valor cobrado", help="Quando a nota soma impostos por fora, é o valor a pagar.")
    amount_lines = fields.Monetary("Soma dos itens", compute="_compute_amounts", store=True)
    difference = fields.Monetary("Diferença", compute="_compute_amounts", store=True)
    amount_extra = fields.Monetary("Impostos e acréscimos", compute="_compute_amounts", store=True)
    matches = fields.Boolean("A conta fecha", compute="_compute_amounts", store=True)
    spread_extra = fields.Boolean("Somar no preço dos itens", help="Distribui os impostos e acréscimos proporcionalmente no preço dos itens.")
    pending_count = fields.Integer(compute="_compute_pending")
    duplicate_id = fields.Many2one("purchase.scan", compute="_compute_duplicate")

    photo_warning = fields.Char(readonly=True)
    error = fields.Char("Erro", readonly=True)
    queued_at = fields.Datetime(readonly=True)
    started_at = fields.Datetime(readonly=True)
    seconds = fields.Float("Tempo de leitura (s)", readonly=True)

    @api.depends("partner_id", "note_number", "create_date")
    def _compute_name(self):
        for s in self:
            day = fields.Datetime.context_timestamp(s, s.create_date or fields.Datetime.now()).strftime("%d/%m/%Y")
            s.name = " - ".join(filter(None, [s.partner_id.name or _("Nota sem fornecedor"), s.note_number, day]))

    @api.depends("line_ids.price_total", "amount_note", "amount_paid")
    def _compute_amounts(self):
        for s in self:
            s.amount_lines = sum(s.line_ids.mapped("price_total"))
            s.difference = s.amount_note - s.amount_lines if s.amount_note else 0
            s.matches = bool(s.line_ids) and bool(s.amount_note) and abs(s.difference) < 0.06
            s.amount_extra = s.amount_paid - s.amount_lines if s.matches and s.amount_paid > s.amount_lines + 0.05 else 0

    @api.depends("line_ids.warning")
    def _compute_pending(self):
        for s in self:
            s.pending_count = len(s.line_ids.filtered("warning"))

    @api.depends("access_key", "photo_ids.checksum")
    def _compute_duplicate(self):
        for s in self:
            sums = s.photo_ids.mapped("checksum")
            s.duplicate_id = self.search([
                ("id", "!=", s._origin.id), ("state", "=", "done"), ("company_id", "=", s.company_id.id),
                "|", "&", ("access_key", "!=", False), ("access_key", "=", s.access_key), ("photo_ids.checksum", "in", sums),
            ], limit=1)

    # ---------------------------------------------------------------- leitor no servidor

    @api.model
    def reader_status(self):
        self.check_access("read")
        return dict(reader.status(), admin=self.env.user._is_system())

    def _check_reader_admin(self):
        if not self.env.user._is_system():
            raise AccessError(_("Só o administrador do sistema pode baixar ou remover o leitor de notas."))

    @api.model
    def reader_download(self):
        self._check_reader_admin()
        try:
            reader.download()
        except reader.ReaderError as e:
            raise UserError(str(e)) from e
        return self.reader_status()

    @api.model
    def reader_remove(self):
        self._check_reader_admin()
        if reader.status()["state"] == "downloading":
            raise UserError(_("Espere o download terminar."))
        reader.remove()
        return self.reader_status()

    # ---------------------------------------------------------------- envio e fila

    @api.model
    def send_photos(self, photos, scan_id=False, order_id=False):
        """Guarda as fotos e põe a nota na fila. Com scan_id, as fotos se somam às que a nota já tem."""
        self.check_access("create")
        if len(photos) > MAX_PHOTOS:
            raise UserError(_("Envie até %s fotos por vez.", MAX_PHOTOS))
        vals = []
        for p in photos:
            raw = base64.b64decode(p["data"])
            if len(raw) > MAX_BYTES:
                raise UserError(_("O arquivo passa de 25 MB. Envie um menor."))
            name, data, checksum = p.get("name") or "nota.jpg", p["data"], hashlib.sha1(raw).hexdigest()
            if guess_mimetype(raw) not in IMAGES:
                try:
                    data = base64.b64encode(reader.convert(raw))
                except reader.ReaderError as e:
                    raise UserError(str(e)) from e
                name = os.path.splitext(name)[0] + ".jpg"
            vals.append((0, 0, {"name": name, "image": data, "checksum": checksum}))
        if not vals:
            raise UserError(_("Nenhuma foto foi enviada."))
        if scan_id:
            scan = self.browse(scan_id)
            if scan.state in ("queued", "reading", "done"):
                raise UserError(_("Esta nota já está sendo lida ou já virou pedido."))
        else:
            order = self.env["purchase.order"].browse(order_id or [])
            if order and order.state not in ("draft", "sent"):
                raise UserError(_("Só dá para ler uma nota em um pedido que ainda não foi confirmado."))
            scan = self.create({"order_id": order.id, "partner_id": order.partner_id.id, "company_id": (order.company_id or self.env.company).id})
        scan.write({"photo_ids": vals})
        scan._enqueue()
        return scan.id

    def _enqueue(self):
        self.write({"state": "queued", "queued_at": fields.Datetime.now(), "error": False, "photo_warning": False})
        self.env.ref("purchase_receipt_scanner.cron_read").sudo()._trigger()

    def poll(self):
        """Situação para a janela do leitor. stalled avisa que as tarefas automáticas do servidor não estão rodando."""
        self.ensure_one()
        now = fields.Datetime.now()
        busy = self.sudo().search_count([("state", "=", "reading"), ("started_at", ">", now - timedelta(seconds=reader.TIMEOUT + 30))])
        return {
            "state": self.state, "error": self.error, "photo_warning": self.photo_warning, "matches": self.matches,
            "items": len(self.line_ids), "photos": len(self.photo_ids),
            "ahead": self.sudo().search_count([("state", "=", "queued"), ("queued_at", "<", self.queued_at)]) + busy if self.state == "queued" else 0,
            "stalled": self.state == "queued" and not busy and self.queued_at < now - timedelta(seconds=10),
        }

    def _commit(self):
        if not modules.module.current_test:
            self.env.cr.commit()

    @api.model
    def _cron_read(self):
        """Lê uma nota por vez, para nunca disputar o processador com o resto do Odoo."""
        dead = self.search([("state", "=", "reading"), ("started_at", "<", fields.Datetime.now() - timedelta(seconds=reader.TIMEOUT + 60))])
        dead.write({"state": "error", "error": _("A leitura foi interrompida. Tente de novo.")})
        self.env.flush_all()
        self.env.cr.execute("SELECT id FROM purchase_scan WHERE state = 'queued' ORDER BY queued_at, id LIMIT 1 FOR UPDATE SKIP LOCKED")
        row = self.env.cr.fetchone()
        if row:
            self.browse(row[0])._read_photos()
            if self.search_count([("state", "=", "queued")], limit=1):
                self.env.ref("purchase_receipt_scanner.cron_read").sudo()._trigger()

    def read_now(self):
        """Usado quando as tarefas automáticas estão desligadas: lê dentro do próprio pedido do navegador."""
        self.ensure_one()
        self.check_access("write")
        self.env.cr.execute("SELECT id FROM purchase_scan WHERE id = %s AND state = 'queued' FOR UPDATE SKIP LOCKED", [self.id])
        if self.env.cr.fetchone():
            self._read_photos()
        return self.poll()

    def _read_photos(self):
        self.ensure_one()
        self.write({"state": "reading", "started_at": fields.Datetime.now()})
        self._commit()
        me = self.with_user(self.user_id).with_company(self.company_id).with_context(lang=self.user_id.lang, tz=self.user_id.tz)
        try:
            me._run_reader()
        except Exception as e:  # noqa: BLE001 - a fila não pode parar por causa de uma nota
            self.env.cr.rollback() if not modules.module.current_test else None
            if not isinstance(e, reader.ReaderError):
                reader._logger.exception("Falha ao ler a nota %s", self.id)
            self.write({"state": "error", "error": str(e) if isinstance(e, reader.ReaderError) else _("Não consegui processar esta nota. O detalhe está no log do servidor.")})
        self._commit()

    # ---------------------------------------------------------------- leitura

    def _run_reader(self):
        new = self.photo_ids.filtered(lambda p: not p.reading)
        old = self.photo_ids - new
        threads = int(self.env["ir.config_parameter"].sudo().get_param("purchase_receipt_scanner.threads") or 0)
        payload = dict(self._reader_context(), leituras=[p.reading for p in old], partner_id=self.partner_id.id)
        result = reader.run(payload, [base64.b64decode(p.with_context(bin_size=False).image) for p in new], threads)
        for photo, reading in zip(old + new, result["leituras"]):
            if photo in new:
                photo.reading = reading
        self._apply_result(result)

    def _reader_context(self):
        """Cadastro, compras e correções anteriores: é com isso que o leitor adivinha o que ficou mal escrito."""
        env = self.env
        products = env["product.product"].search_fetch([("purchase_ok", "=", True)], ["name", "default_code", "barcode", "product_template_attribute_value_ids"])
        today = fields.Date.today()
        lines = env["purchase.order.line"].search([
            ("product_id", "!=", False), ("price_unit", ">", 0), ("state", "in", ("purchase", "done")), ("company_id", "=", self.company_id.id),
            ("date_order", ">", today - timedelta(days=HISTORY_DAYS)),
        ], order="id desc", limit=5000)
        history = sorted(({
            "partner_id": l.partner_id.id, "product_id": l.product_id.id, "qtd": l.product_qty, "preco": l.price_unit,
            "preco_un": l.price_unit * l.product_uom.factor, "uom_id": l.product_uom.id, "dias": max((today - l.date_order.date()).days, 0),
        } for l in lines), key=lambda h: h["dias"])
        done = self.search([("state", "=", "done"), ("partner_id", "!=", False), ("company_id", "=", self.company_id.id)], limit=500)
        memory = [{"partner_id": l.scan_id.partner_id.id, "texto": l.text, "product_id": l.product_id.id} for l in done.line_ids if l.text and l.product_id.active]
        for s in env["product.supplierinfo"].search([("product_name", "!=", False)]):
            product = s.product_id or s.product_tmpl_id.product_variant_ids[:1]
            if product:
                memory.append({"partner_id": s.partner_id.id, "texto": s.product_name, "product_id": product.id})
        vendors = env["res.partner"].search_fetch(["|", ("supplier_rank", ">", 0), ("id", "in", list({h["partner_id"] for h in history}))], ["name", "vat"])
        owners = {}
        for s in done.filtered("cnpj"):
            owners.setdefault(s.cnpj, set()).add(s.partner_id.id)
        return {
            "produtos": [{
                "id": p.id, "nome": " ".join([p.name] + p.product_template_attribute_value_ids.mapped("name")),
                "codigo": p.default_code or None, "barras": p.barcode or None,
            } for p in products],
            "compras": history, "memoria": memory,
            "parceiros": [{"id": p.id, "nome": p.name or "", "vat": p.vat or None} for p in vendors],
            "aprendidos": [{"partner_id": s.partner_id.id, "cabecalho": s.header or "", "cnpj": s.cnpj if s.cnpj and len(owners[s.cnpj]) == 1 else None} for s in done],
            "proprios": [d for d in (re.sub(r"\D", "", c.vat or "") for c in env["res.company"].sudo().search([])) if len(d) == 14],
        }

    def _apply_result(self, r):
        """Troca os itens pela nova leitura, preservando o que a pessoa já corrigiu à mão."""
        self.ensure_one()
        edited = list(self.line_ids.filtered("edited"))
        (self.line_ids - self.env["purchase.scan.line"].union(*edited)).unlink()
        partner = self.partner_id or self.env["res.partner"].browse(r.get("partner_id") or [])
        partners = {p.id: p for p in self.env["res.partner"].browse([f["partner_id"] for f in r["fornecedores"]]).exists()}
        reason = next((f["motivo"] for f in r["fornecedores"] if f["partner_id"] == partner.id), False)
        key = r["chave"]
        self.write({
            "state": "review", "partner_id": partner.id, "partner_read_id": partner.id,
            "partner_reason": reason if not self.partner_id else self.partner_reason,
            "partner_suggestions": [{"id": p.id, "name": p.display_name} for p in partners.values()][:3] if not partner else [],
            "access_key": key or self.access_key, "note_number": self.note_number or (key and key[25:34].lstrip("0")) or False,
            "cnpj": (r["cnpjs"] or [self.cnpj])[0], "header": r["cabecalho"],
            "amount_note": r["total_nota"] or 0, "amount_paid": r["total_pago"] or 0,
            "photo_warning": r["foto_ruim"], "error": False, "seconds": r["segundos"],
        })
        ids = {s["product_id"] for i in r["itens"] for s in i["sugestoes"]}
        products = {p.id: p for p in self.env["product.product"].browse(ids).exists()}
        create = []
        for n, item in enumerate(r["itens"], 1):
            same = next((l for l in edited if l.text and difflib.SequenceMatcher(None, l.text, item["descricao"]).ratio() > 0.8), None)
            if same:
                edited.remove(same)
                same.with_context(scan_reading=True).sequence = n
                continue
            found = [products[s["product_id"]] for s in item["sugestoes"] if s["product_id"] in products]
            fill = found[0] if found and (item["seguro"] or item["provavel"]) else self.env["product.product"]
            create.append({
                "scan_id": self.id, "sequence": n, "text": item["descricao"], "qty": item["qtd"], "price_unit": item["unit"], "doubt": item["duvida"],
                "product_id": fill.id, "product_guess": bool(fill) and not item["seguro"],
                "suggestions": [{"id": p.id, "name": p.display_name} for p in found if p != fill][:3] if not item["seguro"] else [],
            })
        self.env["purchase.scan.line"].create(create)

    # ---------------------------------------------------------------- botões da revisão

    def action_open(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.id, "views": [(False, "form")], "name": self.name, "target": "current"}

    def action_retry(self):
        self.ensure_one()
        self._enqueue()
        return self.action_add_photo()

    def action_add_photo(self):
        self.ensure_one()
        return {"type": "ir.actions.client", "tag": "purchase_receipt_scanner.scan", "params": {"scan_id": self.id}}

    def action_rematch(self):
        """Refaz a escolha dos produtos com o fornecedor informado, sem ler a foto de novo."""
        self.ensure_one()
        try:
            self._run_reader()
        except reader.ReaderError as e:
            raise UserError(str(e)) from e

    def action_create_order(self):
        """Lança os itens num pedido de compra comum, em rascunho."""
        self.ensure_one()
        if self.state != "review":
            raise UserError(_("Esta nota já foi lançada ou ainda está sendo lida."))
        if not self.partner_id:
            raise UserError(_("Escolha o fornecedor."))
        lines = self.line_ids
        if not lines:
            raise UserError(_("A nota não tem itens."))
        missing = lines.filtered(lambda l: not l.product_id)
        if missing:
            raise UserError(_("Escolha o produto destes itens, ou apague as linhas que não são produtos:\n%s", "\n".join("• %s" % (l.text or _("linha sem nome")) for l in missing)))
        if any(l.qty <= 0 for l in lines):
            raise UserError(_("Há itens com quantidade zerada."))
        order = self.order_id
        if order and order.state not in ("draft", "sent"):
            raise UserError(_("O pedido %s já foi confirmado.", order.name))
        if not order:
            order = self.env["purchase.order"].create({"partner_id": self.partner_id.id, "company_id": self.company_id.id})
        elif order.partner_id != self.partner_id:
            order.partner_id = self.partner_id
        if self.note_number and not order.partner_ref:
            order.partner_ref = self.note_number
        factor = self.amount_paid / self.amount_lines if self.spread_extra and self.amount_extra else 1
        digits = self.env["decimal.precision"].precision_get("Product Price")
        for l in lines:
            price = float_round(l.price_unit * factor, precision_digits=digits)
            line = self.env["purchase.order.line"].create({
                "order_id": order.id, "product_id": l.product_id.id, "product_qty": l.qty, "product_uom": l.uom_id.id, "price_unit": price,
            })
            if not float_is_zero(line.price_unit - price, precision_digits=digits):
                line.price_unit = price
        files = self.env["ir.attachment"].create([
            {"name": p.name, "datas": p.with_context(bin_size=False).image, "res_model": order._name, "res_id": order.id} for p in self.photo_ids
        ])
        order._message_log(body=_("Itens lançados a partir da foto da nota."), attachment_ids=files.ids)
        self.write({"state": "done", "order_id": order.id})
        return self.action_open_order()

    def action_open_order(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "purchase.order", "res_id": self.order_id.id, "views": [(False, "form")], "target": "current"}


class PurchaseScanPhoto(models.Model):
    _name = "purchase.scan.photo"
    _description = "Foto de nota de compra"
    _order = "id"

    scan_id = fields.Many2one("purchase.scan", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="scan_id.company_id", store=True)
    name = fields.Char("Arquivo")
    image = fields.Binary("Foto", attachment=True, required=True)
    checksum = fields.Char(index=True)
    reading = fields.Json(readonly=True)


class PurchaseScanLine(models.Model):
    _name = "purchase.scan.line"
    _description = "Item de nota de compra"
    _order = "scan_id, sequence, id"
    _check_company_auto = True

    scan_id = fields.Many2one("purchase.scan", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="scan_id.company_id", store=True)
    currency_id = fields.Many2one(related="scan_id.currency_id")
    scan_state = fields.Selection(related="scan_id.state")
    sequence = fields.Integer(default=1000)
    text = fields.Char("Escrito na nota", readonly=True)
    product_id = fields.Many2one("product.product", "Produto", domain=[("purchase_ok", "=", True)], check_company=True, ondelete="restrict")
    product_guess = fields.Boolean(readonly=True)
    suggestions = fields.Json("Sugestões", readonly=True)
    qty = fields.Float("Quantidade", digits="Product Unit of Measure", default=1)
    uom_category_id = fields.Many2one(related="product_id.uom_id.category_id")
    uom_id = fields.Many2one("uom.uom", "Medida", compute="_compute_uom", store=True, readonly=False, precompute=True, domain="[('category_id', '=', uom_category_id)]")
    price_unit = fields.Float("Preço", digits="Product Price")
    price_total = fields.Monetary("Total", compute="_compute_total", store=True)
    doubt = fields.Boolean(readonly=True)
    edited = fields.Boolean(readonly=True)
    warning = fields.Char("Confira", compute="_compute_warning")

    def _last_purchase(self):
        """Compra anterior cuja medida e preço mais se parecem com os da nota; de preferência, do mesmo fornecedor."""
        self.ensure_one()
        if not self.product_id or not self.price_unit:
            return self.env["purchase.order.line"]
        domain = [("product_id", "=", self.product_id._origin.id or self.product_id.id), ("state", "in", ("purchase", "done")), ("price_unit", ">", 0), ("company_id", "=", self.scan_id.company_id.id)]
        lines = self.env["purchase.order.line"]
        if self.scan_id.partner_id:
            lines = lines.search(domain + [("partner_id", "=", self.scan_id.partner_id.id)], order="id desc", limit=10)
        lines = lines or lines.search(domain, order="id desc", limit=10)
        return min(lines, key=lambda l: abs(self.price_unit / l.price_unit - 1), default=lines)

    @api.depends("product_id")
    def _compute_uom(self):
        for l in self:
            l.uom_id = l._last_purchase().product_uom or l.product_id.uom_po_id

    @api.depends("qty", "price_unit")
    def _compute_total(self):
        for l in self:
            l.price_total = l.qty * l.price_unit

    @api.depends("product_id", "product_guess", "doubt", "price_unit", "uom_id", "qty")
    def _compute_warning(self):
        for l in self:
            w = []
            if not l.product_id:
                w.append(_("Escolha o produto"))
            elif l.product_guess:
                w.append(_("Confirme o produto"))
            if l.doubt:
                w.append(_("Confira quantidade e preço"))
            last = l._last_purchase()
            if last and l.uom_id.category_id == last.product_uom.category_id:
                before = last.product_uom._compute_price(last.price_unit, l.uom_id)
                change = l.price_unit / before - 1 if before else 0
                if abs(change) > 0.4:
                    w.append(_("Preço bem diferente da última compra (%s): confira a medida", l.currency_id.format(before)))
                elif abs(change) > 0.2:
                    w.append(_("Preço %(sign)s%(pct)d%% em relação à última compra", sign="+" if change > 0 else "-", pct=round(abs(change) * 100)))
            elif l.product_id and l.price_unit and not last:
                w.append(_("Primeira compra deste produto: confira a medida"))
            l.warning = ". ".join(w)

    @api.onchange("product_id")
    def _onchange_product(self):
        self.product_guess = False

    @api.onchange("qty", "price_unit")
    def _onchange_values(self):
        self.doubt = False

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([v if v.get("text") else dict(v, edited=True) for v in vals_list])

    def write(self, vals):
        if not self.env.context.get("scan_reading"):
            if vals.keys() & {"product_id", "qty", "price_unit", "uom_id"}:
                vals = dict(vals, edited=True)
            if "product_id" in vals:
                vals["product_guess"] = False
            if vals.keys() & {"qty", "price_unit"}:
                vals["doubt"] = False
        return super().write(vals)
