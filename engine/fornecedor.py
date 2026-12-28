"""Quem vendeu: CNPJ impresso ou da chave de acesso, nome no cabeçalho, notas já confirmadas e o que se costuma comprar de cada um."""
import re
from collections import Counter, defaultdict

from rapidfuzz import fuzz

from produtos import limpa, parecidas

COMUNS = set("FORNECEDOR DISTRIBUIDORA DISTRIBUIDOR DISTRIBUICAO COMERCIO COMERCIAL BEBIDAS BEBIDA ALIMENTOS ATACADO ATACADISTA ATACAREJO LTDA EIRELI EPP MEI CIA SA S.A DE DA DO DAS DOS E EM NOME SEM "
             "MERCEARIA MERCADO SUPERMERCADO SACOLAO DEPOSITO GRUPO INDUSTRIA BRASIL AGUA GELO DOCES CARVAO COCO VERDE FOGUETE CACHACA PRODUTOS LOJA CASA CENTRAL NOTA FISCAL".split())
FORMULARIO = set("RAZAO SOCIAL FATURA FATURAMENTO NOTA FISCAL VALOR DATA EMISSAO ENDERECO BAIRRO DISTRITO MUNICIPIO CLIENTE VENDEDOR PEDIDO ORCAMENTO DESTINATARIO REMETENTE CNPJ CPF INSCRICAO ESTADUAL "
                 "TELEFONE FONE SERIE FOLHA ENTRADA SAIDA CHAVE ACESSO NATUREZA OPERACAO PROTOCOLO CONSUMIDOR FINAL TOTAL DOCUMENTO AUXILIAR ELETRONICA PRODUTO PRODUTOS DESCRICAO CIDADE".split())
DIG = str.maketrans("OoQDIlSsBZ", "0000115582")


def _dv(d, pesos): r = sum(int(a) * b for a, b in zip(d, pesos)) % 11; return "0" if r < 2 else str(11 - r)


def cnpj_ok(d):
    p = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    return len(d) == 14 and len(set(d)) > 2 and d[12] == _dv(d, p) and d[13] == _dv(d, [6] + p)


def chave_ok(d): return len(d) == 44 and d[20:22] in ("55", "65", "59") and cnpj_ok(d[6:20]) and d[43] == _dv(d, [4, 3, 2] + [9, 8, 7, 6, 5, 4, 3, 2] * 5)


def documentos(textos):
    """(CNPJs, chave de acesso) que passam nos dígitos verificadores."""
    C, chave = [], None
    for t in textos:
        t = re.sub(r"[OoQDIlSsBZ](?=[\d./ -]*\d)|(?<=\d)[OoQDIlSsBZ]", lambda m: m[0].translate(DIG), t)
        for m in re.finditer(r"\d(?:[ .]?\d){43}", t):
            d = re.sub(r"\D", "", m[0])
            if chave_ok(d): chave = chave or d; C.insert(0, d[6:20])
        for m in re.finditer(r"(?<!\d)\d{2}[ .,]?\d{3}[ .,]?\d{3} ?[/1I|7 ]? ?\d{4} ?[-. ]? ?\d{2}(?!\d)", t):
            d = re.sub(r"\D", "", m[0])
            for x in (d, d[:8] + d[9:] if len(d) == 15 else ""):
                if cnpj_ok(x): C.append(x)
    return list(dict.fromkeys(C)), chave


def cabecalho(caixas, itens):
    """Textos acima do primeiro item, com o tamanho relativo da letra."""
    if not caixas: return []
    h = sorted(abs(b[3][1] - b[0][1]) for b, _, _ in caixas)[len(caixas) // 2] or 1
    nomes = [limpa(n) for i in itens for n in i["nomes"][:2]]; fim = min((b[0][1] for b, t, _ in caixas if len(t) > 7 and any(fuzz.partial_ratio(limpa(t), n) > 85 for n in nomes)), default=1e9)
    topo = max(b[2][1] for b, _, _ in caixas) * .45
    return [(limpa(t), min(abs(b[3][1] - b[0][1]) / h, 3)) for b, t, _ in caixas if b[0][1] <= min(fim, topo) and len(limpa(t)) > 2]


def identificar(cab, cnpjs, itens, parceiros, casador, aprendidos=(), proprios=()):
    """[(nota, partner_id, motivo)]; nota >= 1 e folgada do segundo é segura para preencher sozinho."""
    cnpjs = [c for c in cnpjs if c[:8] not in {p[:8] for p in proprios}]; N, porque = defaultdict(float), {}

    def soma(p, v, m):
        if v > .3 and p not in porque or v >= 1: porque[p] = m
        N[p] += v
    cont = Counter(w for p in parceiros for w in set(limpa(p["nome"]).replace(".", " ").split()))
    letras = [(w, tam) for t, tam in cab for w in t.replace(".", " ").split() if len(w) > 1 and not any(fuzz.ratio(w, f) > 88 for f in FORMULARIO)]
    for p in parceiros:
        doc = re.sub(r"\D", "", p.get("vat") or "")
        if len(doc) == 14 and any(c[:8] == doc[:8] for c in cnpjs): soma(p["id"], 3, "CNPJ")
        b = [w for w in limpa(p["nome"]).replace(".", " ").split() if len(w) > 1]; raras = [w for w in b if w not in COMUNS and cont[w] < 4]
        alvo = raras or ([] if len(b) < 2 else b)
        if not alvo: continue
        v = [max(((parecidas(w, x) if len(w) > 3 else float(w == x)) * min(1, .6 + .3 * tam) for x, tam in letras), default=0) for w in alvo]
        v = sum(x if x >= .72 else 0 for x in v) / len(alvo)
        if raras and len(raras) < len(b): v *= .8 + .2 * max((fuzz.token_set_ratio(limpa(p["nome"]), t) for t, _ in cab), default=0) / 100
        if v >= .5: soma(p["id"], 1.2 * v if raras else .7 * v, "nome na nota")
    texto = " ".join(t for t, _ in cab[:12])
    for a in aprendidos:
        if a.get("cnpj") and any(c == a["cnpj"] for c in cnpjs): soma(a["partner_id"], 3, "CNPJ de nota anterior")
    melhor = {}
    for a in aprendidos:
        if a.get("cabecalho") and texto:
            r = fuzz.token_sort_ratio(a["cabecalho"], texto) / 100
            if r > .55: melhor[a["partner_id"]] = max(melhor.get(a["partner_id"], 0), min(1.3, 2.2 * (r - .3)))
    for p, v in melhor.items(): soma(p, v, "nota parecida já confirmada")
    ativos = {p["id"] for p in parceiros}; votos = Counter(); n = 0                        # cada item vota em quem costuma vendê-lo
    for i in itens:
        c = casador.candidatos(i["nomes"], i["unit"], None, 1)
        if not c or c[0][1] < .75: continue
        w = {q: casador.peso[q][c[0][2]] for q in casador.peso if q in ativos and casador.peso[q][c[0][2]] > 0}; s = sum(w.values()); n += 1
        for q, x in w.items(): votos[q] += x / s * (1 if any(casador.distancia(c[0][2], i["unit"], q) < .15 for _ in (0,)) else .6)
    for q, x in votos.items(): soma(q, .9 * x / max(n, 2), "produtos que costuma vender")
    return sorted(((round(v, 3), p, porque.get(p, "nome parecido")) for p, v in N.items()), reverse=True)[:5]
