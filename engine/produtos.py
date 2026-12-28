"""Texto lido -> produto do Odoo: canal com ruído, P(produto | texto, preço, fornecedor).

    log P  =  semelhança do texto  +  hábito de compra com o fornecedor  +  distância do preço habitual

A semelhança aceita os erros típicos do OCR: letra trocada (0/O, 1/I, 8/B), vogal perdida (BRHM = BRAHMA) e
abreviação (CERV = CERVEJA). O hábito vem das compras confirmadas; o preço, das últimas compras do produto.
"""
import math
import re
import unicodedata
from collections import Counter, defaultdict

from rapidfuzz import fuzz

OCR = str.maketrans("0156872", "OISGBTZ")
TROCAS = {"REFRIGERANTE": "", "REFRI": "", "REF": "", "CERVEJA": "", "CERV": "", "CV": "", "NECTAR": "SUCO", "LN": "LONG NECK", "LTA": "LATA", "LT": "LATA", "SHOT": "",
          "PET": "", "UN": "", "UND": "", "CX": "", "FD": "", "PCT": "", "GFA": "", "DESC": "", "ANTARCTICA": "ANTARTICA", "GUAR": "GUARANA", "ENERG": "ENERGETICO",
          "SALG": "SALGADINHO", "BISC": "BISCOITO", "RECH": "RECHEADO", "CHOC": "CHOCOLATE", "DET": "DETERGENTE", "SAB": "SABAO", "AGUARD": "AGUARDENTE", "VDA": "VODKA"}
SABORES = set("LARANJA UVA MANGA GOIABA CAJU PESSEGO MARACUJA ABACAXI LIMAO MELANCIA MORANGO COLA GUARANA LIMONETO TROPICAL TROPICAIS VERMELHAS POMELO MACA PINK GREEN RED BLUE "
              "AZUL VERMELHO BACON PRESUNTO REQUEIJAO CHURRASCO CEBOLA CHOCOLATE BAUNILHA COCO QUEIJO MENTA CEREJA BANANA FRANGO CARNE ALHO ORIGINAL".split())
IGUAIS = {"BLUE": "AZUL", "RED": "VERMELHO", "TROPICAIS": "TROPICAL", "VM": "VERMELHAS"}


def limpa(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper().replace(",", ".")
    s = re.sub(r"[ODQ0][ .]{1,2}[0O] ?%", " 0.0 ", s)
    s = re.sub(r"\b(?=[SOIJLB\d]*\d|SOO)([SOIJLB\d]{3,4}) ?(ML|NL|MIL|HL)\b", lambda m: m[1].translate(str.maketrans("SOIJLB", "501118")) + "ML", s)
    s = re.sub(r"(\d)\s*(?:LTS?|LITROS?|L)\b", r"\1L ", s)
    s = re.sub(r"(\d)\s*(?:ML|M1|MI)\b", r"\1ML ", s)
    return re.sub(r"[^A-Z0-9.]+", " ", s).strip()


def tamanho(s):
    """Volume em ml ou peso em g; None se a descrição não diz."""
    s = limpa(s)
    for r, k in ((r"(\d+(?:\.\d+)?)ML", 1), (r"\b(0\.\d+) ?GFA", 1000), (r"(\d+(?:\.\d+)?)L\b", 1000), (r"(\d+(?:\.\d+)?) ?KG", 1000), (r"(\d+(?:\.\d+)?) ?GR?\b", 1)):
        m = re.search(r, s)
        if m: return round(float(m[1].strip(".")) * k)


def zero(s): return bool(re.search(r"\bZERO|\bCERO\b|\b0[ .]0\b|SEM ACUCAR|\bDIET\b", limpa(s)))


def sabores(s): return {IGUAIS.get(x, x) for x in limpa(s).replace(".", " ").split() if x in SABORES or x in IGUAIS}


def palavras(s):
    s = re.sub(r"\d+(?:\.\d+)?(?:ML|L)\b|\b\d[\d.X]*\b", " ", limpa(s)).replace(".", " ")
    return " ".join(TROCAS.get(w, w) for w in s.split()).split()


_par = {}


def parecidas(a, b):
    """0 a 1: chance de o OCR (ou o fornecedor, abreviando) ter escrito a no lugar de b."""
    if a == b: return 1.
    k = (a, b)
    if k in _par: return _par[k]
    r = 0.
    if len(a) > 2 and len(b) > 2:
        x, y = a.translate(OCR), b.translate(OCR)
        r = max(fuzz.ratio(a, b), fuzz.ratio(x, y)) / 100 if min(len(a), len(b)) > 3 else 0.
        curta, longa = sorted((x, y), key=len)
        if longa.startswith(curta): r = max(r, .92)
        else:
            u, v = (re.sub(r"[AEIOU]", "", w) for w in (curta, longa))
            if len(u) > 2 and u == v: r = max(r, .9)
            elif len(curta) > 3 and curta[0] == longa[0] and len(curta) >= .5 * len(longa):
                i = iter(longa)
                if all(c in i for c in curta): r = max(r, .85)          # letras na ordem: BRHMA, CHURRSC
    _par[k] = r if r >= .7 else 0.
    return _par[k]


class Casador:
    def __init__(self, produtos, compras=(), memoria=()):
        """produtos: {id, nome, codigo, barras}; compras: {partner_id, product_id, qtd, preco, preco_un, uom_id, dias}; memoria: {partner_id, texto, product_id}."""
        self.P = [dict(p, n=limpa(p["nome"]), b=palavras(p["nome"]), t=tamanho(p["nome"]), z=zero(p["nome"]), s=sabores(p["nome"])) for p in produtos]
        self.H = defaultdict(list); self.peso = defaultdict(Counter); self.total = Counter(); self.M = defaultdict(list)
        for c in compras:
            self.H[c["product_id"]].append(c)
            w = .5 ** (c.get("dias", 0) / 180)
            self.peso[c["partner_id"]][c["product_id"]] += w; self.total[c["product_id"]] += w
        for m in memoria: self.M[m["partner_id"]].append(m)
        n = Counter(w for p in self.P for w in set(p["b"]))
        self.raro = {w: (1 + c) ** -.35 for w, c in n.items()}
        self._sem = {}

    def _lado(self, a, c):
        t = o = 0.
        for w in a:
            k = self.raro.get(w, 1.); t += k; o += k * max((parecidas(w, x) for x in c), default=0)
        return o / t if t else 0.

    def _texto(self, nome):
        """{posição do produto: semelhança} só com o texto."""
        if nome in self._sem: return self._sem[nome]
        b, t, z, s, n = palavras(nome), tamanho(nome), zero(nome), sabores(nome), limpa(nome); R = {}
        for i, p in enumerate(self.P):
            v = .6 * self._lado(b, p["b"]) + .4 * self._lado(p["b"], b)
            if v < .2: continue
            if t and p["t"]:
                a, c = str(t), str(p["t"])
                v += .15 if abs(t - p["t"]) <= .03 * t else -.12 if len(a) == len(c) > 2 and sum(x != y for x, y in zip(a, c)) == 1 else -.45
            if z != p["z"]: v -= .3
            if s and p["s"]: v += .1 if s == p["s"] else 0 if s & p["s"] else -.4
            if p.get("codigo") and len(p["codigo"]) > 3 and p["codigo"].upper() in n.split(): v += .5
            R[i] = v
        self._sem[nome] = R
        return R

    def _lembra(self, partner, nomes):
        """Correção já feita para o fornecedor: aceita letra trocada, nunca outro tamanho, sabor ou versão zero."""
        melhor = (87, None)
        for m in self.M.get(partner, ()):
            for n in nomes:
                a, b = limpa(n), m["texto"]
                if (tamanho(a), zero(a), sabores(a)) != (tamanho(b), zero(b), sabores(b)) and a != b: continue
                r = fuzz.ratio(a, b)
                if r > melhor[0]: melhor = (r, m["product_id"])
        return melhor[1]

    def candidatos(self, nomes, unit=None, partner=None, n=4):
        """[(probabilidade, nota, product_id)] do mais provável para o menos."""
        T = defaultdict(float)
        for x in nomes:
            for i, v in self._texto(x).items(): T[i] = max(T[i], v)
        lembrado = self._lembra(partner, nomes); W = self.peso.get(partner, {}); soma = sum(W.values()); R = []
        for i, v in T.items():
            p = self.P[i]; h = self.H.get(p["id"], ())
            habito = math.log1p(20 * W.get(p["id"], 0) / soma) if soma else 0.
            v += min(.05 + .07 * habito, .22) if habito else 0.
            v += min(.04 + .01 * self.total[p["id"]], .08) if h else 0.
            if unit and h: d = self.distancia(p["id"], unit, partner); v += .14 if d < .05 else .1 if d < .12 else .04 if d < .25 else -.1 if d > .6 else 0.
            if p["id"] == lembrado: v += 5
            R.append((v, p["id"]))
        R.sort(reverse=True); R = R[:max(n, 8)]
        z = sum(math.exp(14 * (v - R[0][0])) for v, _ in R) if R else 1
        return [(round(math.exp(14 * (v - R[0][0])) / z * max(0., min(1., (v - .45) / .4)), 3), round(v, 3), p) for v, p in R[:n]]

    def precos(self, pid, partner=None):
        """Preços já pagos: do fornecedor, se houver; senão, de qualquer um."""
        h = self.H.get(pid, ()); meus = [c for c in h if c["partner_id"] == partner] or h
        return [c for c in meus if c["preco"]][:8]

    def distancia(self, pid, unit, partner=None):
        """Quanto o preço da nota difere do habitual, na mesma embalagem ou por unidade."""
        d = 9.
        for c in self.precos(pid, partner):
            d = min(d, abs(unit / c["preco"] - 1), *(abs(unit / k / c["preco_un"] - 1) + .02 for k in (6, 8, 12, 15, 24) if c["preco_un"]))
        return d

    def habituais(self, nomes, partner=None):
        """Preços por embalagem do produto provável, para desempatar um número mal lido."""
        r = self.candidatos(nomes, None, partner, 1)
        if not r or r[0][1] < .75: return []
        return [c["preco"] for c in self.precos(r[0][2], partner)]
