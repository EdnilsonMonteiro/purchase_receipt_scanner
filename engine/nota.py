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
NUM = re.compile(r"(?<![A-Za-z0-9])\d{1,3}(?:[.:]\d{3})+[.,]\d{2,}(?!\d)|(?<![A-Za-z0-9.,])\d{1,3}(?:,\d{3})+\.\d\d(?!\d)|\d+[.,]\s?\d+|\d+")
FIM = re.compile(r"QT[DO]\.?\s*T[OA0]TA|VALOR TOTAL \$|C[AÁ]LCULO DO ISS|DADOS ADICIONAIS|FORMAS? DE PAGA|TOTAL PEDIDO|SUBTOTAL:|BUBTOTAL|TOTAL PARCIAL|\bPESO\b|^\W*TOTAL\b", re.I)
INI = re.compile(r"DESCRI|PRODUTO|QTDE|QUANT|ITEM NOME|DADOS DO", re.I)
TOTAL = re.compile(r"TOTAL DA NOTA|VALOR A PAGAR|TOTAL A PAGAR|TOTAL PAGO|A PAGAR|VALOR DA (?:FATURA|NOTA)|TOTAL PEDIDO|SER PAGO|TOTAL OR[CÇ]A|^TOTAL:?|VALOR TOTA[LI]|^\W*TOTAL", re.I)
LIXO = re.compile(r"PAUTA|PIS ?-|COFINS|DESCONTO|FCP|FECOP|FRCOP|RESOLU|NCM|CCLAS|IBS|CBS|ICMS|VBC", re.I)

IMPOSTO = re.compile(r"\b[FPRE][A-Z]{0,2}C[OC][PF]\w?\b|ST BC|A[LI][QO]\s?:|\bVL\s?:|[PF]INAL\W*\d|PRE[CÇ]\w* UN|^\W*VL\W*$|PERCENTU|AL[IÍ]QUOTA|BASE DE C|ST\s?=", re.I)      # linhas de imposto dentro do item
UNIT_FINAL = re.compile(r"[PF]\s?[IT]\w{2,3}\s?[;:.]{0,2}\s?(\d{1,4}[.,]\s?\d{2,4})(?!\d)", re.I)                                      # "Preço Unitário Final": já com imposto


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
        txt = re.sub(r"([.,]\d{4})(\d{8})(?!\d)", r"\1 \2", txt)                                   # preço colado no NCM da coluna vizinha
        txt = re.sub(r"(?<![\d.,])(\d+([.,])\d\d)(\d{2,3}\2\d\d)(?!\d)", r"\1 \3", txt)              # dois valores colados: 0,2712,00
        larg = (t.x1 - t.x0) / max(len(txt), 1)
        # "51 54" -> 51,54 quando o OCR perdeu a vírgula
        txt = re.sub(r"(?<![\d.,])(\d{1,4}) (\d\d)(?![\d.,])", r"\1,\2", txt)
        letras = len(re.findall(r"[A-Za-zÀ-ú]", re.sub(UNID + r"\b|R\$", "", txt, flags=re.I))); imp = bool(IMPOSTO.search(txt))
        for m in NUM.finditer(txt):
            v = valor(m.group())
            if v is None: continue
            dep = txt[m.end():m.end() + 6].strip().upper()
            ant = txt[max(0, m.start() - 2):m.start()]
            so = bool(re.fullmatch(r"\s*(?:R\$|RS|R5)?\s*[\d.,]+\s*" + UNID + r"?\s*", txt, re.I))
            unid = bool(re.match(UNID + r"\b", dep))
            junto = bool(re.match(r"[A-Za-z]", txt[m.end():m.end() + 1])) and not unid or bool(re.search(r"[A-Za-z]$", ant))
            R.append(dict(v=v, raw=m.group(), x=t.x0 + larg * m.start(), so=so, unid=unid, junto=junto,
                          dec=bool(re.search(r"[.,]\d{2,}$", m.group())), s=t.s, cab=m.start() == 0, xd=t.x0 + larg * m.end(), y=t.y, h=t.h, texto=letras, imp=imp))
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




def _colunas(N):
    """Acha as colunas de preço e de total pela aritmética, sem depender do cabeçalho nem de tudo estar na mesma linha.

    Todo par (preço, total) próximo em que o total é um múltiplo do preço é um voto; vence o par de colunas que
    explica mais linhas do papel. Quando a nota repete a conta em outra unidade ou no imposto, vale a mais à esquerda.
    """
    D = [n for n in N if n["dec"] and n["v"] > 0 and not n["imp"]]; V = []
    for t in D:
        if not re.search(r"[.,]\d\d$", t["raw"]): continue
        for u in D:
            h = max(t["h"], u["h"])
            if u is t or u["xd"] > t["x"] + .3 * h or abs(u["y"] - t["y"]) > 1.8 * h: continue
            q = round(t["v"] / u["v"]); casas = len(u["raw"]) - max(u["raw"].rfind(","), u["raw"].rfind(".")) - 1
            fol = .0055 + max(q, 1) * .55 * 10 ** -casas if casas > 2 else .0105 + .002 * min(q, 6)
            exato = 1 <= q <= 2000 and abs(q * u["v"] - t["v"]) <= fol
            viz = [n for n in N if n is not t and n is not u and not n["junto"] and n["xd"] <= t["x"] and abs(n["y"] - u["y"]) < 1.3 * h and n["v"] > 0]
            tem = any(n["v"] == q for n in viz) if exato else False
            if not exato:                                            # quantidade quebrada: 0,4 x 473,38
                f = next((n for n in viz if n["dec"] and n["v"] != int(n["v"]) and n["v"] < 100 and n["x"] < u["x"] and abs(n["v"] * u["v"] - t["v"]) <= .0105), None)
                if not f: continue
                q, tem = f["v"], True
            peso = min(np.log10(max(u["v"] / (2 * fol), 1)), 4) / 2 + (.5 if tem else 0)                 # quanto menos provável a coincidência, mais vale
            V.append((u["xd"], t["xd"], u["y"], t["y"] - u["y"], h, peso * (.4 if max(u["texto"], t["texto"]) > 3 else 1), u, t, q))
    if not V: return None
    xu, xt, y, dy, h, p = (np.array([v[i] for v in V], float) for i in range(6)); alt = np.median(h); M = []
    iu = np.unique([id(v[6]) for v in V], return_inverse=True)[1]; it = np.unique([id(v[7]) for v in V], return_inverse=True)[1]
    pares = [(i, j) for i in range(len(V)) for j in range(i + 1, len(V)) if abs(y[i] - y[j]) > .6 * alt and iu[i] != iu[j] and it[i] != it[j] and abs(dy[i] - dy[j]) < .8 * alt]
    if len(pares) > 6000: pares = pares[::len(pares) // 6000 + 1]
    for i, j in pares or [(i, i) for i in range(len(V))]:
        bu, bt = ((xu[j] - xu[i]) / (y[j] - y[i]), (xt[j] - xt[i]) / (y[j] - y[i])) if i != j else (0., 0.)
        if max(abs(bu), abs(bt)) > .35: continue
        eu, et, ed = abs(xu - xu[i] - bu * (y - y[i])), abs(xt - xt[i] - bt * (y - y[i])), abs(dy - (dy[i] + dy[j]) / 2)
        k = np.flatnonzero((eu < .9 * alt) & (et < .9 * alt) & (ed < .6 * alt)); vu, vt, fica = set(), set(), []
        for a in k[np.argsort(eu[k] + et[k] + ed[k])]:
            if iu[a] not in vu and it[a] not in vt: vu.add(iu[a]); vt.add(it[a]); fica.append(a)
        M.append((p[fica].sum(), len(fica), np.mean(xu[fica]) + np.mean(xt[fica]), fica))
    if not M: return None
    top = max(M, key=lambda m: m[0]); yt = y[top[3]]                   # rivais: as mesmas linhas do papel, em outras colunas
    rival = [m for m in M if m[1] >= .8 * top[1] and np.mean([abs(yt - a).min() < .9 * alt for a in y[m[3]]]) > .7]
    m = min(rival, key=lambda m: (round(m[2] / (2 * alt)), -m[1], -m[0])); f = m[3]
    reta = lambda x: np.polyfit(y[f], x[f], 1) if len(f) > 2 and np.ptp(y[f]) > 3 * alt else np.array([0., np.median(x[f])]) if len(f) < 2 else np.polyfit(y[f], x[f], 1)
    return dict(u=reta(xu), t=reta(xt), dy=float(np.median(dy[f])), h=float(alt), votos=[V[a] for a in f])


def _itens_colunas(T, L):
    """Itens a partir das colunas de preço e total; o nome e o que mais pertence ao item vêm das linhas de texto ao lado."""
    N = numeros(T); C = _colunas(N)
    if not C: return [], 0
    h = C["h"]; certo = {id(v[6]): v for v in C["votos"]}; usados = {id(v[7]) for v in C["votos"]}; R = []
    na = lambda n, c: abs(n["xd"] - np.polyval(C[c], n["y"])) < 1.3 * h
    y0, y1 = min(v[2] for v in C["votos"]), max(v[2] for v in C["votos"])
    for u in sorted((n for n in N if (n["dec"] or len(n["raw"]) > 2) and (id(n) in certo or na(n, "u"))), key=lambda n: n["y"]):
        v = certo.get(id(u)); t = v[7] if v else None
        if not t:
            t = min((n for n in N if n is not u and id(n) not in usados and na(n, "t") and abs(n["y"] - u["y"] - C["dy"]) < .6 * h), key=lambda n: abs(n["y"] - u["y"] - C["dy"]), default=None)
            if not t or not (y0 - 8 * h < u["y"] < y1 + 8 * h): continue
            usados.add(id(t))
        viz = [n for n in N if n is not u and n is not t and n["xd"] <= t["x"] + .3 * h and abs(n["y"] - u["y"]) < .6 * h]
        op = {}
        for c, q, a, b in trios(sorted([*viz, u, t], key=lambda n: n["x"]), 8):
            k = (round(q, 3), round(b, 2)); c += 0 if abs(a - u["v"]) < .02 * u["v"] else .6
            if k not in op or c < op[k][0]: op[k] = (c, q, a, b)
        if v:
            q = v[8]; k = (round(q, 3), round(t["v"], 2)); op[k] = (min(0. if any(n["v"] == q for n in viz) else .2, op.get(k, (9,))[0]), q, u["v"], t["v"])
        if op: R.append(dict(op=sorted(op.values())[:6], num=[*viz, u, t], y=u["y"], h=h, xu=u["x"], certo=bool(v)))
    if not R: return [], 0
    X = []                                                            # linhas de texto só do lado do nome: a curva do papel não atrapalha
    for k in sorted((k for k in T if k.x0 < np.polyval(C["u"], k.y) - 2 * h and re.search(r"[A-Za-zÀ-ú]{2}|\d", k.txt) and not re.fullmatch(r"\W*[a-z]{2}\W*", k.txt)), key=lambda k: k.y):
        a = X and min(X[-3:], key=lambda l: abs(np.mean([z.y for z in l]) - k.y))
        if a and abs(np.mean([z.y for z in a]) - k.y) < .5 * h and all(min(z.x1, k.x1) - max(z.x0, k.x0) < .35 * min(z.x1 - z.x0, k.x1 - k.x0) for z in a): a.append(k)
        else: X.append([k])
    X = [(np.mean([z.y for z in l]), sorted(l, key=lambda z: z.x0)) for l in X]; X = sorted(((y, l, " ".join(z.txt for z in l)) for y, l in X), key=lambda z: z[0]); P, COD = [], []
    for y, l, s in X:
        d = "" if IMPOSTO.search(s) or LIXO.search(s) else re.sub(r"\s\d+,\d{3,4}\b", "", nome(s, l)); P.append(d if len(re.findall(r"[A-Za-zÀ-ú]", re.sub(r"[\d.,]*\W*(?:[LTU]?ND|" + UNID + r")\b\W*[xX]?\b", "", d, flags=re.I))) >= 3 and not _cabecalho(d) else "")
        COD.append(bool(re.match(r"\s*[\dOIl]{2,}[A-Z]{0,3}\b[ -]*[A-Za-z]", s)))
    SOLTOS = [{valor(z) for z in re.findall(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w.,])", s)} for _, _, s in X]; QTD = [min(r["op"])[1] for r in R]
    Y = np.array([r["y"] for r in R]); yx = np.array([x[0] for x in X] or [-9e9]); melhor = (-9, np.zeros(len(R)), [], None)
    bom = np.array([bool(x) for x in P] or [False]); cod = np.array(COD or [False]); tem = np.array([[q in z for z in SOLTOS] or [False] for q in QTD]); meio = (Y - Y.mean()) / max(np.ptp(Y), 1); I = np.arange(len(R))
    for d in np.arange(-1.4, 1.45, .1):                              # nome e valores podem estar desencontrados, e o desencontro muda ao longo do papel
        for e in np.arange(-1.5, 1.55, .25) if len(R) > 3 else (0.,):
            z = (d + e * meio) * h; D = abs(yx[None] - (Y + z)[:, None]) / h; k = D.argmin(1); m = D[I, k]; ok = m < .45; par = ok & bom[k]
            v = (np.sum(par * (1 + .3 * cod[k] - .4 * m)) + .3 * np.sum(ok & tem[I, k]) - .5 * (len(R) - len(set(k[par])))) / len(R) - .25 * abs(d) - .1 * abs(e)
            if v > melhor[0]: melhor = (v, z, k[par], None)
    H = np.flatnonzero(bom)                                          # um nome por linha: casa na ordem, mesmo com o papel amassado
    for j in range(len(H) - len(R) + 1) if len(R) > 1 else ():
        k = H[j:j + len(R)]; r = (yx[k] - Y) / h; c = np.polyfit(meio, r, 1) if len(R) > 3 else np.array([0., r.mean()]); m = abs(r - np.polyval(c, meio))
        if m.max() > 1.1 or abs(c[1]) > 1.6 or abs(c[0]) > 2: continue
        v = (np.sum(1 + .3 * cod[k] - .4 * m) + .3 * np.sum(tem[I, k])) / len(R) - .25 * abs(c[1]) - .1 * abs(c[0])
        if v > melhor[0]: melhor = (v, r * h, k, k)
    lado = len(melhor[2]) >= .5 * len(R); Y = Y + melhor[1] if lado else Y
    F = [(k.y, valor(m[1])) for k in T for m in [UNIT_FINAL.search(k.txt)] if m]
    for n, r in enumerate(R):
        a, b = Y[n], Y[n + 1] if n + 1 < len(R) else Y[n] + 6 * h
        if melhor[3] is not None: k = melhor[3]; B = list(range(k[n], k[n + 1] if n + 1 < len(k) else len(X)))
        elif lado: B = [i for i in range(len(X)) if a - .5 * h <= yx[i] < b - .5 * h]
        else: a0 = Y[n - 1] if n else a - 3.5 * h; B = [i for i in range(len(X)) if a0 + .5 * h < yx[i] <= a + .5 * h]
        ult, junto = None, []
        for i in B:
            if ult is not None and yx[i] - ult > 2.2 * h or FIM.search(X[i][2]) or _cabecalho(X[i][2]) or re.match(r"\W*(?:OBS|PESO|VOLUME|VALOR|TOTAL)", X[i][2], re.I):
                if lado: break
                junto = []; ult = None; continue
            if lado and COD[i] and any(COD[z] for z in junto): break                 # começou outro produto, cujos valores não apareceram
            ult = yx[i]; junto.append(i)
        u = min(r["op"])[2]; f = [v for y, v in F if v and .95 * u < v < 3 * u and a + .3 * h < y < b + .45 * h]; r["final"] = f[0] if f else None
        r["junto"] = junto
    uma = lado and len(R) > 3 and np.median([sum(bool(P[i]) for i in r["junto"]) for r in R]) <= 1      # tabela de uma linha por item: o que sobra é de outro
    for r in R:
        junto = r.pop("junto"); nomes = [P[i] for i in junto if P[i]][:1 if uma else None]; r["descricao"] = " ".join(nomes if lado else nomes[-2:]); r["dp"] = bool(r["descricao"]); r["cod"] = any(COD[i] for i in junto[:1])
        r["k"] = min(range(len(L)), key=lambda i: abs(np.mean([z.y for z in L[i]]) - r["y"])); r["texto"] = 1
    return R, len(C["votos"])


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


FOLHA = re.compile(r"F[O0]LHA\W*(\d{1,2})\s?[/|]\s?(\d{1,2})\b|F[O0]LHA\W*(\d)(\d)\b", re.I)


def _uma_via(it, tot):
    """A mesma nota impressa duas vezes no papel (1a e 2a via): fica só uma."""
    n = len(it) // 2; v = [round(min(i["op"])[3], 2) for i in it]
    igual = n and len(it) == 2 * n and v[:n] == v[n:] and sum(fuzz.token_sort_ratio(a["descricao"], b["descricao"]) > 70 for a, b in zip(it, it[n:])) >= .7 * n
    return it[:n] if igual and not any(abs(sum(v) - r) < .005 for r in tot) else it


def _prefere(c, m):
    """Entre os itens achados por coluna (c) e por linha (m): vence quem fecha a conta; sem isso, a coluna, se explica a tabela."""
    sem = lambda a: sum(not i["dp"] or not i["descricao"] for i, _ in a["fica"]); T = lambda a: sorted(round(o[3], 2) for _, o in a["fica"])
    if (c["total"] is None) != (m["total"] is None): return c["total"] is not None and sem(c) <= .34 * len(c["fica"])
    if T(c) == T(m) and not any(i.get("final") for i in c["it"]) and [o[1] for _, o in c["fica"]] == [o[1] for _, o in m["fica"]]: return sem(c) < sem(m)     # mesma tabela: na mesma linha, o nome é mais certo
    if c["total"] is not None: return sem(c) <= sem(m) or len(c["fica"]) > len(m["fica"])
    junta = lambda a: sum(not i["dp"] or bool(IMPOSTO.search(i["descricao"])) or min(i["op"])[0] >= .6 for i in a["it"])
    return c["votos"] >= max(2, .4 * len(m["it"])) and len(c["it"]) - 1.5 * junta(c) + .01 >= len(m["it"]) - 1.5 * junta(m) - .5 * max(len(m["it"]) - len(set(T(m))), 0) or c["votos"] >= 2 and any(i.get("final") for i in c["it"])


def analisar(w):
    """Melhor análise de uma leitura do OCR, tentando vários alinhamentos do papel e dois jeitos de achar os itens."""
    melhor = coluna = None
    for n, a in enumerate(ALINHAMENTOS):
        T = tokens(w, *a); L = linhas(T)
        txt = [" ".join(t.txt for t in l) for l in L]
        it = _itens(L, txt); tot = {}
        for r in achar_totais(L, txt):
            if r > 1: tot[r] = tot.get(r, 0) + 1
        ct = dict(tot)
        if len(it) > 1:                               # total solto depois dos itens (rótulo ilegível)
            for l in L[max(i["k"] for i in it) + 1:]:
                for x in numeros(l):
                    if x["dec"] and x["v"] > 20: tot.setdefault(x["v"], .5)
        r = _avaliar(_repetidos(it), tot, txt)
        if melhor is None or r["nota"] > melhor["nota"]: melhor = r
        if n in (0, 3, 4) and not (coluna and coluna["total"]):
            it, votos = _itens_colunas(T, L)
            if votos:
                for i in it: i["dp"] = i["dp"] or not any(x["dp"] for x in it)
                it = _uma_via(it, ct); soma = round(sum(min(i["op"])[3] for i in it), 2)
                usados = {id(x) for i in it for x in i["num"]}
                if len(it) > 1 and soma not in ct and any(x["dec"] and abs(x["v"] - soma) < .005 and id(x) not in usados for l in L for x in numeros(l)): ct[soma] = 1      # a soma exata está impressa em algum lugar
                r = _avaliar(it, ct, txt); r["votos"] = votos; r["nota"] += .3 * votos - .5 * (len(it) - votos) - .8 * sum(not i["dp"] for i in it)
                if coluna is None or r["nota"] > coluna["nota"]: coluna = r
    if coluna and _prefere(coluna, melhor): coluna["nota"] = max(coluna["nota"], melhor["nota"] + .5); melhor = coluna
    F = [[int(x) for x in m.groups() if x] for l in melhor["txt"] for m in FOLHA.finditer(l)]; F = [f for f in F if 1 <= f[0] <= f[1] <= 9]
    melhor["folha"] = F[0] if F else None; melhor["folhas"] = F       # um PDF pode trazer todas as folhas na mesma imagem
    melhor["valores"] = sorted({x["v"] for l in L for x in numeros(l) if x["dec"] and x["v"] > 20})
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
        i["texto"] = -1 if _cabecalho(i["descricao"]) or IMPOSTO.search(i["descricao"]) else len(re.findall(r"[A-Za-z]{3,}", i["descricao"])) + i["cod"]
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
        novo = [dict(i, nomes=[i["descricao"]], ops=[i["op"]], nums=[[dict(n, x=n["x"] / w) for n in i["num"]]], fins=[[i["final"]] if i.get("final") else []]) for i in a["it"]]
        if not U: U = novo; continue
        J = []
        for x, y in _alinhar(U, novo):
            if x and y: J.append(dict(x, nomes=x["nomes"] + y["nomes"], ops=x["ops"] + y["ops"], nums=x["nums"] + y["nums"], fins=x["fins"] + y["fins"], op=x["op"] + y["op"], dp=x["dp"] or y["dp"], cod=x["cod"] or y["cod"]))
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
        i["finais"] = [f for l in i["fins"] for f in l]
        i["pular"] = max(.35 * len(i["ops"]) - .3 * min(min(i["op"])[0], 1), .1)
    return _repetidos(U), tot


def _partes(analises):
    """Junta as fotos. Folhas diferentes (FOLHA 1/2 e 2/2) somam itens; o resto é alinhado pelos nomes, o que serve tanto
    para outra foto do mesmo papel quanto para a nota fotografada em pedaços."""
    G = {}
    for a in analises: G.setdefault(a.get("foto", 0), []).append(a)
    P = {}; soltas = []                                               # folha -> análises
    for A in G.values():
        f = [tuple(a["folha"]) for a in A if a.get("folha")]; f = max(f, key=f.count) if f else None
        if f: P.setdefault(f, []).extend(A)
        else: soltas.append(A)
    if len(P) < 2: U, tot = fundir(analises); return U, tot, 1
    U = {f: fundir(A)[0] for f, A in P.items()}
    for A in soltas:                                                  # foto sem número de folha legível: vai para a folha mais parecida
        V = fundir(A)[0]; f = max(U, key=lambda f: sum(bool(x and y) and _parecido(x, y) > .2 for x, y in _alinhar(U[f], V)) if U[f] and V else 0)
        P[f] += A; U[f] = fundir(P[f])[0]
    tot = {}
    for a in analises:
        for r, n in a["tot"].items(): tot[r] = tot.get(r, 0) + n
    T = [i for f in sorted(U) for i in U[f]]
    for i in T: i["pular"] = max(i["pular"], .9)
    for r in {round(sum(min(i["op"])[3] for i in T), 2)} & {x for a in analises for x in a.get("valores", ())}: tot.setdefault(r, 1)
    return T, tot, len(P)


def _preco_final(r):
    """Nota que traz o preço unitário já com imposto: é o que a compra custa. Vale quando a soma dá o total pago, ou quando todos os itens têm."""
    I = r["fica"]; F = []
    for i, o in I:
        f = [x for x in i.get("finais") or [i.get("final")] if x]; F.append(max(f, key=lambda x: (f.count(x), x)) if f else None)
    n = sum(x is not None for x in F)
    if not n or n < .6 * len(F): return None
    soma = sum(o[1] * x for (_, o), x in zip(I, F) if x); fol = .0055 * sum(o[1] for _, o in I) + .005
    T = [x for x in r["tot"] if x > soma - fol]; total = min((x for x in T if abs(x - soma) <= fol), key=lambda x: abs(x - soma), default=None) if n == len(F) else None
    if n == len(F) - 1:                                               # falta um só: sai da diferença
        k = F.index(None); o = I[k][1]; c = [(x - soma) / o[1] for x in sorted(T, key=lambda x: -r["tot"][x])]; c = [x for x in c if .98 * o[2] < x < 2 * o[2]]
        if c and r["total"]: F[k] = round(c[0], 2); total = round(soma + c[0] * o[1], 2)
    return (F, total) if None not in F else None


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


def _melhor_nome(D):
    """O nome mais parecido com os das outras leituras; no empate, o mais completo."""
    return max(D, key=lambda d: (round(sum(fuzz.ratio(d, e) for e in D) / len(D) / 4), len(d)))


def _resultado(r):
    itens = []; final = _preco_final(r)
    for i, o in r["fica"]:
        x = dict(descricao=_melhor_nome(i.get("nomes") or [i["descricao"]]), nomes=list(dict.fromkeys(i.get("nomes", [i["descricao"]]))),
                 qtd=o[1], unit=round(o[2], 6), total=round(o[3], 2), custo=round(o[0], 2))
        # a soma não distingue 1 x 74,00 de 74 x 1,00
        if x["unit"] == 1 and x["qtd"] > 1: x.update(qtd=1.0, unit=x["total"], custo=max(x["custo"], .6))
        elif 1 < x["qtd"] != int(x["qtd"]) and round(x["qtd"], 2) == x["qtd"] and x["unit"] == int(x["unit"]): x.update(qtd=x["unit"], unit=x["qtd"], custo=max(x["custo"], .6))   # 3,79 x 600; peso tem 3 casas
        elif x["unit"] <= 10 and x["unit"] == int(x["unit"]) and x["qtd"] > x["unit"]: x["custo"] = max(x["custo"], .6)
        itens.append(x)
    if final:
        for x, f in zip(itens, final[0]): x.update(unit_sem_imposto=x["unit"], unit=f, total=round(x["qtd"] * f, 2))
    tot = r["tot"]; pago = final and final[1]
    return dict(itens=itens, soma=round(sum(i["total"] for i in itens), 2), linhas=r["txt"],
                total_nota=pago or (not final and r["total"]) or (max((t for t in tot if not final or t >= .98 * sum(i["total"] for i in itens)), key=lambda t: (tot[t], t), default=None) if final else None) or (max(tot, key=lambda t: (tot[t], t)) if tot else None), totais=tot,
                com_imposto=bool(final), partes=r.get("partes", 1), folha=r.get("folha"),
                estado="CONFERE" if (pago or not final and r["total"]) and not r["fora"] else "REVISAR")


def ler_nota(analises, precos=None):
    """Itens da nota a partir de todas as leituras feitas até aqui. precos(nomes) devolve os preços habituais do produto."""
    r = max(analises, key=lambda a: a["nota"])
    if r["it"] and (len(analises) > 1 or precos and (r["total"] is None or r["fora"])):
        U, tot, partes = _partes(analises)
        if precos:
            for i in U:
                P = precos(i["nomes"])
                if P: _usar_precos(i, P)
        f = _avaliar(U, tot, r["txt"]); f.update(partes=partes, folha=r.get("folha"))
        fechou = r["total"] is not None and not r["fora"]                 # uma leitura que já fecha só perde para outra com mais itens
        if r["total"] is None or partes > 1 or f["total"] is not None and not f["fora"] and (not fechou or len(f["fica"]) > len(r["fica"])): r = f
    return _resultado(r)


def achar_totais(L, txt):
    R = []
    for i, (l, s) in enumerate(zip(L, txt)):
        if TOTAL.search(s) and not re.search(r"TRIBUT|ITENS", s, re.I):
            for k in (i, i + 1):
                if k < len(L): R += [n["v"] for n in numeros(L[k]) if n["dec"]]
    return R
