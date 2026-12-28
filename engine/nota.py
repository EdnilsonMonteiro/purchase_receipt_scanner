"""Palavras do OCR -> itens da nota, sem LLM.

A nota se confere sozinha: quantidade x unitário = total em cada linha, e a soma das linhas fecha com
o total. As leituras possíveis de cada número competem entre si e vence a mais barata que fecha a conta.
"""
import itertools
import re
from dataclasses import dataclass, field

import numpy as np
from rapidfuzz import fuzz

UNID = r"(?:CX|C[KX]|FD|FO|UN|UND|LND|TND|DZ|PCT?E?|PT|SC|MIL|PAC|EB|KG|LT|DSP|GCA)"
NUM = re.compile(r"(?<![A-Za-z0-9])\d{1,3}(?:[.:]\d{3})+[.,]\d{2,}(?!\d)|\d+[.,]\s?\d+|\d+")
FIM = re.compile(r"QT[DO]\.?\s*T[OA0]TA|VALOR TOTAL \$|C[AÁ]LCULO DO ISS|DADOS ADICIONAIS|FORMAS? DE PAGA|TOTAL PEDIDO|SUBTOTAL:|BUBTOTAL|TOTAL PARCIAL|\bPESO\b|^\W*TOTAL\b", re.I)
INI = re.compile(r"DESCRI|PRODUTO|QTDE|QUANT|ITEM NOME|DADOS DO", re.I)
TOTAL = re.compile(r"TOTAL DA NOTA|VALOR A PAGAR|TOTAL A PAGAR|TOTAL PAGO|A PAGAR|TOTAL PEDIDO|SER PAGO|TOTAL OR[CÇ]A|^TOTAL:?|VALOR TOTA[LI]|^\W*TOTAL", re.I)
LIXO = re.compile(r"PAUTA|PIS ?-|COFINS|DESCONTO|FCP|FECOP|FRCOP|RESOLU|NCM|CCLAS|IBS|CBS|ICMS|VBC", re.I)


@dataclass
class Tok:
    x0: float
    x1: float
    y: float
    h: float
    txt: str
    s: float
    nums: list = field(default_factory=list)


def _campo(B, lx=.16, ly=.07):
    """Inclinação local do papel (rad) em qualquer ponto, pela média das caixas compridas vizinhas."""
    C, A, W = [], [], []
    for b, t, s in B:
        v = b[1] - b[0]
        L, h = np.linalg.norm(v), np.linalg.norm(b[3] - b[0]) + 1e-6
        if L > 2.2 * h:
            C.append(b.mean(0)); A.append(np.arctan2(v[1], v[0])); W.append(L * L / h * s)
    if not C:
        return lambda P: np.zeros(len(P))
    C, A, W = np.array(C), np.array(A), np.array(W)
    med = np.median(A); ok = abs(A - med) < .2
    C, A, W = C[ok], A[ok], W[ok]
    dim = np.ptp(np.concatenate([b for b, _, _ in B]), 0).max()

    def f(P):
        d = ((P[:, None] - C[None]) / (np.array([lx, ly]) * dim)) ** 2
        k = np.exp(-.5 * d.sum(-1)) * W + 1e-6 * W
        return (k * A).sum(1) / k.sum(1)
    return f


def tokens(w, lx=.16, ly=.07, extra=0.):
    """Endireita as linhas curvas: anda na horizontal acompanhando a inclinação local."""
    B = [(np.asarray(b, float), t.strip(), s) for b, t, s in w if t.strip() and s > .45]
    if not B:
        return []
    f = _campo(B, lx, ly)
    xr = np.median([b[:, 0].mean() for b, _, _ in B])
    n = 24
    q = np.array([b.mean(0) for b, _, _ in B]); dx = (xr - q[:, 0]) / n
    for _ in range(n):
        q = q + np.stack([dx, np.tan(f(q) + extra) * dx], 1)
    return [Tok(b[:, 0].min(), b[:, 0].max(), y, np.linalg.norm(b[3] - b[0]), t, s) for (b, t, s), y in zip(B, q[:, 1])]


def linhas(T):
    L = []
    for t in sorted(T, key=lambda t: t.y):
        m = None
        for l in L[-4:]:
            yl = np.mean([a.y for a in l]); h = np.median([a.h for a in l])
            livre = all(min(a.x1, t.x1) - max(a.x0, t.x0) < .35 * min(a.x1 - a.x0, t.x1 - t.x0) for a in l)
            d = abs(yl - t.y)
            if livre and d < .55 * min(h, t.h) + .1 * h and (m is None or d < m[0]):
                m = (d, l)
        if m: m[1].append(t)
        else: L.append([t])
    L = [sorted(l, key=lambda t: t.x0) for l in L]
    return sorted(L, key=lambda l: np.mean([t.y for t in l]))


def valor(s):
    s = s.replace(" ", "").replace(":", ".")
    if "," in s and "." in s:
        s = s.replace(".", "") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif s.count(".") > 1:
        p = s.split("."); s = "".join(p[:-1]) + "." + p[-1]
    s = s.replace(",", ".")
    try: return float(s)
    except ValueError: return None


TROCA = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "€": "6", "S": "5", "B": "8", "°": "", "‚": ","})


def numeros(l):
    """Números da linha com posição e o custo de cada leitura alternativa."""
    R = []
    for t in l:
        txt = t.txt
        if re.fullmatch(r"[\dOolI€SB.,° ]+", txt) and re.search(r"\d", txt): txt = txt.translate(TROCA)
        txt = re.sub(r"(\d)[xX×](?=\s*R)", r"\1 ", txt)
        larg = (t.x1 - t.x0) / max(len(txt), 1)
        # "51 54" -> 51,54 quando o OCR perdeu a vírgula
        txt = re.sub(r"(?<![\d.,])(\d{1,4}) (\d\d)(?![\d.,])", r"\1,\2", txt)
        for m in NUM.finditer(txt):
            v = valor(m.group())
            if v is None: continue
            dep = txt[m.end():m.end() + 6].strip().upper()
            ant = txt[max(0, m.start() - 2):m.start()]
            so = bool(re.fullmatch(r"\s*(?:R\$|RS|R5)?\s*[\d.,]+\s*" + UNID + r"?\s*", txt, re.I))
            unid = bool(re.match(UNID + r"\b", dep))
            junto = bool(re.match(r"[A-Za-z]", txt[m.end():m.end() + 1])) and not unid or bool(re.search(r"[A-Za-z]$", ant))
            R.append(dict(v=v, raw=m.group(), x=t.x0 + larg * m.start(), so=so, unid=unid, junto=junto,
                          dec=bool(re.search(r"[.,]\d{2,}$", m.group())), s=t.s, cab=m.start() == 0))
    return sorted(R, key=lambda r: r["x"])


def _variantes(n, dinheiro):
    """Leituras possíveis de um número: como está, sem vírgula perdida, com um dígito trocado."""
    v, raw = n["v"], re.sub(r"\D", "", n["raw"])
    if len(raw) > 14: return                          # sequência repetida, não é valor
    yield v, 0.
    if dinheiro and not n["dec"] and len(raw) >= 3:
        yield int(raw) / 100, .25
    if not n["dec"] and not dinheiro: return
    base = raw; casas = len(n["raw"]) - max(n["raw"].rfind(","), n["raw"].rfind(".")) - 1 if n["dec"] else 2
    pares = {"0": "689", "1": "74", "2": "7", "3": "859", "4": "19", "5": "6389", "6": "580", "7": "12", "8": "63059", "9": "8054"}
    for i, c in enumerate(base):
        for d in "0123456789":
            if d != c: yield int(base[:i] + d + base[i + 1:]) / 10 ** casas, (.8 if d in pares[c] else 1.3)


_memo = {}


def trios(N, n=6):
    k = tuple((x["raw"], x["so"], x["unid"], x["junto"], x["cab"]) for x in N)
    if k not in _memo:
        if len(_memo) > 20000: _memo.clear()
        _memo[k] = _trios(N, n)
    return _memo[k]


def _trios(N, n):
    """Leituras (custo, qtd, unit, total) da linha, da mais provável para a menos."""
    R = {}
    din = [k for k in N if k["dec"] or len(re.sub(r"\D", "", k["raw"])) >= 3]
    qs = [k for k in N if not k["junto"] and 0 < k["v"] <= 5000]
    var = {id(k): list(_variantes(k, True)) for k in din}

    def por(c, q, u, t):
        k = (round(q, 3), round(t, 2))
        if k not in R or c < R[k][0]: R[k] = (c, q, u, t)
    for t in din:
        if not t["v"]: continue
        for u in din:
            if u is t or not u["v"] or u["unid"] or t["unid"]: continue
            fora = 0 if u["x"] < t["x"] else .5
            Q = []
            for q in qs:
                if q is t or q is u: continue
                pq = (0 if q["unid"] else .15) + (0 if q["so"] else .1) + (.3 if q["x"] > u["x"] else 0)
                if q["dec"] and q["v"] != int(q["v"]) and not (q["v"] < 60 and re.search(r"[.,]\d{3}$", q["raw"])): pq += .9
                if q["cab"] and q["v"] > 200 and not q["dec"]: pq += .8
                if fora + pq < 1.7: Q.append((q["v"], pq))
            tab = {}
            for tv, tc in var[id(t)]:
                k = round(tv * 100)
                if tv > 0 and (k not in tab or tc < tab[k][1]): tab[k] = (tv, tc)
            for uv, uc in var[id(u)]:
                if uv <= 0: continue
                for qv, pq in Q:
                    fol = .0105 + (.006 * qv if qv < 6 and uc == 0 else 0) + (.00006 * qv if len(u["raw"]) > 8 else 0)
                    alvo = qv * uv
                    for k in {round(alvo * 100) + d for d in (-1, 0, 1)}:
                        if k not in tab: continue
                        tv, tc = tab[k]
                        if uc and tc and uc + tc > .6 or abs(alvo - tv) > fol: continue
                        por(fora + uc + tc + pq, qv, uv, tv)
                if not (u["dec"] and t["dec"]): continue
                for tv, tc in (tab.values() if uc == 0 else [(t["v"], 0.)]):     # quantidade ilegível: total / unitário
                    r = tv / uv
                    if .99 < r < 400 and abs(r - round(r)) * uv < .0105:
                        por(fora + uc + tc + (.45 if uc + tc == 0 else .7) + (.4 if uv < 2.5 and r > 3 and not any(n["unid"] for n in N) else 0), float(round(r)), uv, tv)
        for q in qs:                                   # unitário ilegível: total / quantidade, se sai em centavos
            if q is not t and t["dec"] and q["unid"] and q["x"] < t["x"] and q["v"] == int(q["v"]) and t["v"] > q["v"]:
                r = t["v"] / q["v"]
                if abs(r * 100 - round(r * 100)) < 1e-6 and not any(k["dec"] and k["x"] > q["x"] and k is not t and len(k["raw"]) > 3 for k in din): por(1.0, q["v"], round(r, 2), t["v"])
    # "26 x 1" e "1 x 26" fecham igual: quantidade é o número da esquerda, sem centavos
    return sorted(R.values())[:n]


TAM = re.compile(r"\s*[123IlT](?:[.,]\d{1,3})?\s?(?:LTS?|L|KG)\s*", re.I)      # "2LT" no fim do nome é tamanho, não quantidade


def nome(s, l):
    """Só o texto do produto: tira código, quantidade, unidade e valores."""
    P = [t.txt for t in l if re.search(r"[A-Za-zÀ-ú]{2}", t.txt) and (TAM.fullmatch(t.txt) or not re.fullmatch(r"[\dOoIlJBSG., ]*" + UNID + r"\d*[\s.]*", t.txt, re.I))]
    d = " ".join(p for p in P if p[:6] in s)
    d = re.sub(r"^\s*(?:\d{3}\s+)?[\dOIl.]{2,}(?:[A-Z]{1,3}\d*)?\s*[- ]*\s*(?=[A-Za-zÀ-ú])", "", d)
    d = re.sub(r"\s*R[$S5]\s*[\d.,]*|\s\d+[.,]?\d*\s?" + UNID + r"$", lambda m: m[0] if TAM.fullmatch(m[0]) else " ", d)
    return re.sub(r"\s+", " ", d).strip(" |-_.[")


def _itens(L, txt):
    itens, pend = [], ""
    dados = [i for i, s in enumerate(txt) if re.search(r"DADOS D.{1,3} PROD", s, re.I)]
    ini = dados[0] if dados else next((i for i, s in enumerate(txt) if INI.search(s) and len(numeros(L[i])) <= 3), -1)
    for k in range(ini + 1, len(L)):
        l, s = L[k], txt[k]
        if itens and FIM.search(s) and not re.search(r"\d{3,}\s+\D{6,}", s): break
        if INI.search(s) and len(numeros(l)) <= 2 and not itens: pend = ""; continue
        if re.search(r"PAUTA|PIS ?-|COFINS|VBC|RESOLU|NCM|FCP ?S[T7]|IBS MUN|DESCO\w*:|PERCENTU|^\W*(?:CBS|IBS|IPI)\b|\[UN\]|AL[IÍ]QUOTA|TRANSPORTE|TPV", s, re.I): continue
        d = nome(re.sub(r"(CST|[I1]CMS|[IT]BS|CFOP|NCM)\b.*", "", s) if dados else s, l)
        letras = len(re.findall(r"[A-Za-zÀ-ú]", re.sub(r"[\d.,]+\W*(?:[LTU]ND|" + UNID + r")\b\s*[xX]?\b", "", d)))
        N = numeros(l); C = trios(N); prox = False
        if letras >= 6 and (not C or C[0][0] > .4) and k + 1 < len(L) and dados:
            N2 = [n for n in numeros(L[k + 1]) if n["dec"]]
            C2 = trios(N + N2)
            if C2 and (not C or C2[0][0] < C[0][0] - .1): C = [(c + .1, *r) for c, *r in C2]
        y, h = np.mean([t.y for t in l]), np.median([t.h for t in l])
        cod = bool(re.match(r"\s*[\dOIl]{2,}[A-Z]{0,3}\b[ -]*[A-Za-z]", s))
        if C and C[0][0] < 1.6 and (letras >= 4 or pend):
            itens.append(dict(descricao=d if letras >= 4 else pend, op=C, num=N, y=y, h=h, dp=letras >= 4, cod=cod, k=k)); pend = ""
        elif letras >= 4 and not LIXO.search(s) and not FIM.search(s):
            if itens and itens[-1]["dp"] and y - itens[-1]["y"] < 1.6 * itens[-1]["h"] and not cod and len(d) < 40: itens[-1]["descricao"] += " " + d; pend = ""
            else: pend = (pend + " " + d).strip() if pend and not cod else d
        elif re.fullmatch(r"\s*[\dIl]{1,4}\s?(ML|LT?|G|KG)\s*", s, re.I) and itens: itens[-1]["descricao"] += " " + s.strip()
    return itens


def fechar(itens, totais):
    """Escolhe uma leitura por linha para a soma dar o total da nota, mexendo o mínimo (programação dinâmica).

    Linha com "pular" pode ficar de fora, pagando esse custo: serve para descartar o que só parece item.
    """
    base = [min(i["op"]) for i in itens]
    soma = round(sum(o[3] for o in base) * 100)
    c0 = sum(o[0] for o in base)
    melhor = (c0 + 9, base, None)
    for tot, ct in totais:
        alvo = round(tot * 100)
        if soma == alvo: cand = (c0 + ct, base, tot)
        elif itens and abs(alvo - soma) < .6 * alvo or any("pular" in i for i in itens):
            E = {0: (0., None)}
            for i in itens:
                m = min(i["op"])[0]; F = {}
                ops = [(round(o[3] * 100), o[0] - m, o) for o in i["op"]] + ([(0, i["pular"], None)] if "pular" in i else [])
                for s, (c, r) in E.items():
                    for v, n, o in ops:
                        k = s + v; n += c
                        if k <= alvo and n <= 1.7 and (k not in F or n < F[k][0]): F[k] = (n, (r, o))
                E = dict(sorted(F.items(), key=lambda z: z[1][0])[:4000])
            if alvo not in E: continue
            c, r = E[alvo]; esc = []
            while r: esc.append(r[1]); r = r[0]
            cand = (c0 + ct + c + .3, esc[::-1], tot)
        else: continue
        if cand[0] < melhor[0]: melhor = cand
    return melhor


ALINHAMENTOS = [(.16, .07, 0), (.09, .05, 0), (.3, .15, 0), (.16, .07, .02), (.16, .07, -.02), (.16, .07, .04), (.16, .07, -.04)]


def _avaliar(it, tot, txt):
    """Escolhe os valores de cada linha e dá uma nota à análise: fechar a conta vale mais que tudo."""
    totais = [(r, {.5: .8, 1: .3}.get(n, 0.)) for r, n in sorted(tot.items(), key=lambda z: -z[1])]
    c, esc, total = fechar(it, totais)
    fica = [(i, o) for i, o in zip(it, esc) if o]
    if total and sum(o[0] for _, o in fica) > .6 * len(fica) + .6: total = None      # fecha, mas com remendo demais
    if total and len(fica) == 1 and sum("%.2f" % total in l.replace(",", ".") for l in txt) < 2: total = None      # o "total" era a própria linha do item
    if total is None: fica = [(i, min(i["op"])) for i in it]
    fora = sum(not i["dp"] for i, _ in fica); fora = 0 if fora == len(fica) else fora      # nome na linha de cima; se todas são assim, é o formato do cupom
    n = len(fica); cod = sum(i["cod"] for i, _ in fica)
    nota = (total is not None) * 6 + n - .8 * fora + .5 * cod - .5 * sum(min(i["op"])[0] for i, _ in fica) - (.5 * (c - 9) if total is None else .5 * c) * .5
    return dict(nota=nota, it=it, fica=fica, total=total, tot=tot, txt=txt, fora=fora)


def analisar(w):
    """Melhor análise de uma leitura do OCR, tentando vários alinhamentos do papel."""
    melhor = None
    for a in ALINHAMENTOS:
        L = linhas(tokens(w, *a))
        txt = [" ".join(t.txt for t in l) for l in L]
        it = _itens(L, txt); tot = {}
        for r in achar_totais(L, txt):
            if r > 1: tot[r] = tot.get(r, 0) + 1
        if len(it) > 1:                               # total solto depois dos itens (rótulo ilegível)
            for l in L[max(i["k"] for i in it) + 1:]:
                for n in numeros(l):
                    if n["dec"] and n["v"] > 20: tot.setdefault(n["v"], .5)
        r = _avaliar(_repetidos(it), tot, txt)
        if melhor is None or r["nota"] > melhor["nota"]: melhor = r
    return melhor


CABECALHO = ("PRODUTO", "DESCRICAO", "SERVICOS", "NCM", "NCMSH", "CFOP", "UNID", "QTD", "UNIT", "VALOR", "TOTAL", "ICMS", "BCICMS", "CST", "CODIGO", "ALIQ", "PRECO", "UNITARIO", "FINAL", "FECOP", "FCP")


def _cabecalho(d):
    """Título de coluna ou linha de imposto, mesmo com letras trocadas."""
    P = re.findall(r"[A-Z0-9]{2,}", d.upper().translate(str.maketrans("ÇÃÁÉÊÍÓÕÚ", "CAAEEIOOU")))
    return sum(any(fuzz.ratio(p, c) >= (75 if len(c) > 3 else 100) for c in CABECALHO) for p in P if not p.isdigit()) >= max(2, .4 * len(P))


def _repetidos(U):
    """Tira a linha vizinha com os mesmos valores (nome numa linha, números na outra) e fica com o melhor nome."""
    R = []
    for i in U:
        i["texto"] = -1 if _cabecalho(i["descricao"]) else len(re.findall(r"[A-Za-z]{3,}", i["descricao"])) + i["cod"]
        o = min(i["op"]); a = R and min(R[-1]["op"])
        if a and o[0] < .6 and a[0] < .6 and round(o[3], 2) == round(a[3], 2) and round(o[1], 3) == round(a[1], 3) and min(i["texto"], R[-1]["texto"]) < 1:
            if i["texto"] > R[-1]["texto"]: R[-1] = i
        else: R.append(i)
    return [i for i in R if i["texto"] >= 0] or R


def _parecido(a, b):
    n = max(fuzz.token_sort_ratio(x, y) for x in a["nomes"] for y in b["nomes"]) / 100
    v = {(round(o[1], 2), round(o[3], 2)) for o in a["op"] if o[0] < 1} & {(round(o[1], 2), round(o[3], 2)) for o in b["op"] if o[0] < 1}
    return n + .35 * bool(v) - .72


def _alinhar(A, B):
    """Pareia as linhas de duas leituras da mesma nota mantendo a ordem do papel (Needleman-Wunsch)."""
    S = [[_parecido(a, b) for b in B] for a in A]
    M = np.zeros((len(A) + 1, len(B) + 1))
    for i in range(1, len(A) + 1):
        for j in range(1, len(B) + 1): M[i, j] = max(M[i - 1, j], M[i, j - 1], M[i - 1, j - 1] + S[i - 1][j - 1])
    i, j, R = len(A), len(B), []
    while i or j:
        if i and j and S[i - 1][j - 1] > 0 and abs(M[i, j] - M[i - 1, j - 1] - S[i - 1][j - 1]) < 1e-9: i -= 1; j -= 1; R.append((A[i], B[j]))
        elif i and (not j or abs(M[i, j] - M[i - 1, j]) < 1e-9): i -= 1; R.append((A[i], None))
        else: j -= 1; R.append((None, B[j]))
    return R[::-1]


def fundir(analises):
    """Junta várias leituras da mesma nota, da mesma foto ou de fotos diferentes.

    Cada linha guarda os valores vistos em todas elas; valor visto mais de uma vez fica mais barato, e linha
    vista numa leitura só pode ser descartada se assim a conta fechar.
    """
    analises = sorted((a for a in analises if a["it"]), key=lambda a: -a["nota"])
    U = []; larg = [max([n["x"] for i in a["it"] for n in i["num"]] or [1]) for a in analises]
    for a, w in zip(analises, larg):
        novo = [dict(i, nomes=[i["descricao"]], ops=[i["op"]], nums=[[dict(n, x=n["x"] / w) for n in i["num"]]]) for i in a["it"]]
        if not U: U = novo; continue
        J = []
        for x, y in _alinhar(U, novo):
            if x and y: J.append(dict(x, nomes=x["nomes"] + y["nomes"], ops=x["ops"] + y["ops"], nums=x["nums"] + y["nums"], op=x["op"] + y["op"], dp=x["dp"] or y["dp"], cod=x["cod"] or y["cod"]))
            else: J.append(x or y)
        U = J
    tot = {}
    for a in analises:
        for r, n in a["tot"].items(): tot[r] = tot.get(r, 0) + n
    for i in U:
        V = {}; N = {}
        for n in (n for l in i["nums"] for n in l):       # cada leitura acerta um pedaço: junta os números de todas
            k = re.sub(r"\D", "", n["raw"]); N.setdefault(k, n)
        if len(i["nums"]) > 1 and len(N) <= 14: i["ops"] = i["ops"] + [[(c + .1, *o) for c, *o in trios(sorted(N.values(), key=lambda n: n["x"]), 8)]]
        i["lidos"] = set(N)
        for O in i["ops"]:
            for c, q, u, t in O:
                k = (round(q, 3), round(t, 2)); V.setdefault(k, []).append((c, q, u, t))
        i["op"] = sorted((max(min(v)[0] - .2 * (len(v) - 1), 0) if min(v)[0] < 1 else min(v)[0] - .1 * (len(v) - 1), *min(v)[1:]) for v in V.values())[:8]
        i["pular"] = max(.35 * len(i["ops"]) - .3 * min(min(i["op"])[0], 1), .1)
    return _repetidos(U), tot


def _um_digito(a, b):
    """Mesmo número, a não ser por um dígito trocado."""
    return len(a) == len(b) > 2 and sum(x != y for x, y in zip(a, b)) <= 1


def _usar_precos(i, P):
    """O preço habitual desempata as leituras e entra como candidata quando difere em um dígito do que foi lido."""
    q = min(i["op"])[1]; ops = list(i["op"])
    for p in dict.fromkeys(round(p, 2) for p in P):
        n = sum(_um_digito(str(round(p * 100)), l) for l in i["lidos"])
        if n and not any(abs(o[2] - p) < .005 for o in ops): ops.append((1.1 if n > 1 else 1.4, q, p, round(q * p, 2)))
    i["op"] = sorted((max(c - max((.4 if d < .04 else .25 if d < .12 else .1 if d < .25 else 0) for d in (abs(u / p - 1) for p in P)), .5 if c >= .8 else 0), q, u, t) for c, q, u, t in ops)


def fecha(r):
    """A conta fechou sem nenhum valor remendado: não precisa de outra leitura."""
    return r["estado"] == "CONFERE" and all(i["custo"] < .6 for i in r["itens"])


def _resultado(r):
    itens = []
    for i, o in r["fica"]:
        x = dict(descricao=max(i.get("nomes", [i["descricao"]]), key=lambda d: (i.get("nomes", [d]).count(d), len(d))), nomes=list(dict.fromkeys(i.get("nomes", [i["descricao"]]))),
                 qtd=o[1], unit=round(o[2], 6), total=round(o[3], 2), custo=round(o[0], 2))
        # a soma não distingue 1 x 74,00 de 74 x 1,00
        if x["unit"] == 1 and x["qtd"] > 1: x.update(qtd=1.0, unit=x["total"], custo=max(x["custo"], .6))
        elif 1 < x["qtd"] != int(x["qtd"]) and round(x["qtd"], 2) == x["qtd"] and x["unit"] == int(x["unit"]): x.update(qtd=x["unit"], unit=x["qtd"], custo=max(x["custo"], .6))   # 3,79 x 600; peso tem 3 casas
        elif x["unit"] <= 10 and x["unit"] == int(x["unit"]) and x["qtd"] > x["unit"]: x["custo"] = max(x["custo"], .6)
        itens.append(x)
    tot = r["tot"]
    return dict(itens=itens, soma=round(sum(i["total"] for i in itens), 2), linhas=r["txt"],
                total_nota=r["total"] or (max(tot, key=lambda t: (tot[t], t)) if tot else None), totais=tot,
                estado="CONFERE" if r["total"] and not r["fora"] else "REVISAR")


def ler_nota(analises, precos=None):
    """Itens da nota a partir de todas as leituras feitas até aqui. precos(nomes) devolve os preços habituais do produto."""
    r = max(analises, key=lambda a: a["nota"])
    if r["it"] and (len(analises) > 1 or precos and (r["total"] is None or r["fora"])):
        U, tot = fundir(analises)
        if precos:
            for i in U:
                P = precos(i["nomes"])
                if P: _usar_precos(i, P)
        f = _avaliar(U, tot, r["txt"])
        fechou = r["total"] is not None and not r["fora"]                 # uma leitura que já fecha só perde para outra com mais itens
        if r["total"] is None or f["total"] is not None and not f["fora"] and (not fechou or len(f["fica"]) > len(r["fica"])): r = f
    return _resultado(r)


def achar_totais(L, txt):
    R = []
    for i, (l, s) in enumerate(zip(L, txt)):
        if TOTAL.search(s) and not re.search(r"TRIBUT|ITENS", s, re.I):
            for k in (i, i + 1):
                if k < len(L): R += [n["v"] for n in numeros(L[k]) if n["dec"]]
    return R
