"""Processo de leitura, separado do Odoo: recebe um pedido JSON na entrada padrão e devolve o resultado JSON na saída.

Pedido: {modelos, threads, fotos: [caminho], leituras: [resultado "leitura" de fotos anteriores], produtos, compras,
         memoria, parceiros, aprendidos, proprios, partner_id}
"""
import json
import os
import sys
import time


def _limites():
    """O Odoo limita memória e CPU dos seus processos; a leitura precisa de mais do que um pedido comum."""
    try:
        import resource
        for r in (resource.RLIMIT_AS, resource.RLIMIT_CPU):
            resource.setrlimit(r, (resource.getrlimit(r)[1],) * 2)
        os.nice(5)
    except (ImportError, ValueError, OSError): pass


def _faltam(analises):
    """Nota de várias folhas em que alguma não foi fotografada."""
    F = [tuple(f) for a in analises for f in a.get("folhas") or ()]
    if not F: return None
    n = max(set(f[1] for f in F), key=lambda n: sum(f[1] == n for f in F)); tem = {f[0] for f in F if f[1] == n}; falta = [str(i) for i in range(1, n + 1) if i not in tem]
    if not falta: return None
    return "Esta nota tem %d folhas e falta a foto da folha %s." % (n, falta[0]) if len(falta) == 1 else "Esta nota tem %d folhas e faltam as fotos das folhas %s." % (n, ", ".join(falta))


def ler(q):
    import nota, fornecedor
    from produtos import Casador
    K = Casador(q["produtos"], q.get("compras", ()), q.get("memoria", ())); L = list(q.get("leituras", ()))
    for l in L:
        for a in l["analises"]: a["tot"] = {float(k): v for k, v in a["tot"].items()}

    def montar(prelim=None):
        for n, l in enumerate(L):
            for a in l["analises"]: a["foto"] = n
        A = [a for l in L for a in l["analises"]]
        if not A: return dict(itens=[], soma=0, total_nota=None, totais={}, estado="REVISAR"), [], []
        r = nota.ler_nota(A); cnpjs = list(dict.fromkeys(c for l in L for c in l["cnpjs"])); pid = q.get("partner_id"); F = []
        if not pid:
            F = fornecedor.identificar(max((l["cabecalho"] for l in L), key=len, default=[]), cnpjs, r["itens"], q.get("parceiros", ()), K, q.get("aprendidos", ()), q.get("proprios", ()))
            if F and F[0][0] >= 1 and F[0][0] - (F[1][0] if len(F) > 1 else 0) >= .3: pid = F[0][1]
        r = nota.ler_nota(A, lambda nomes: K.habituais(nomes, pid)); r["partner_id"] = pid
        return r, F, cnpjs
    if q.get("fotos"):
        import cv2
        import numpy as np
        import ocr, qualidade
        o = ocr.Ocr(q["modelos"], q.get("threads") or 4)
        for f in q["fotos"]:
            im = cv2.imdecode(np.fromfile(f, np.uint8), cv2.IMREAD_COLOR); l = dict(analises=[], cnpjs=[], chave=None, cabecalho=[], qualidade={}, legivel=im is not None); L.append(l)
            if im is None: l["qualidade"] = dict(textos=0); continue
            info = {}
            for w in ocr.leituras(im, o, info):
                if not w: break
                a = nota.analisar(w); l["analises"].append(a); c, chave = fornecedor.documentos([t for _, t, _ in w] + [" ".join(t for _, t, _ in w)])
                l["cnpjs"] = list(dict.fromkeys(l["cnpjs"] + c)); l["chave"] = l["chave"] or chave
                cab = fornecedor.cabecalho(w, nota._resultado(a)["itens"]); l["cabecalho"] = max(l["cabecalho"], cab, key=len)
                if nota.fecha(montar()[0]): break
            l["qualidade"] = qualidade.medir(info["foto"], info["caixas"])
    r, F, cnpjs = montar(); r["fornecedores"] = [dict(nota=v, partner_id=p, motivo=m) for v, p, m in F]; r["cnpjs"] = [c for c in cnpjs if c[:8] not in {p[:8] for p in q.get("proprios", ())}]
    r["chave"] = next((l["chave"] for l in L if l.get("chave")), None); r["cabecalho"] = " ".join(t for t, _ in max((l["cabecalho"] for l in L), key=len, default=[])[:12])
    for i in r["itens"]:
        c = K.candidatos(i["nomes"], i["unit"], r.get("partner_id")); i["sugestoes"] = [dict(product_id=p, prob=pr, nota=v) for pr, v, p in c]
        i["seguro"] = bool(c) and c[0][0] >= .8 and c[0][1] >= 1.02; i["provavel"] = bool(c) and c[0][0] >= .5 and c[0][1] >= .75; i["duvida"] = i["custo"] >= .6
    # imposto por fora: a nota cobra mais do que a soma dos itens
    maior = max((t for t, n in r.get("totais", {}).items() if n >= 1 and r["soma"] < t < 1.6 * r["soma"]), default=None)
    r["total_pago"] = maior if r["estado"] == "CONFERE" and not r.get("com_imposto") and maior and maior - r["soma"] > .05 else None
    from qualidade import pedir_outra
    r["foto_ruim"] = None
    if r["estado"] != "CONFERE" and L: r["foto_ruim"] = pedir_outra(L[-1]["qualidade"]) if L[-1].get("legivel", True) else "O arquivo não é uma imagem que eu consiga abrir."
    falta = _faltam([a for l in L for a in l["analises"]])
    if falta and r["estado"] != "CONFERE": r["foto_ruim"] = falta
    r["leituras"] = L; r.pop("totais", None)
    return r


if __name__ == "__main__":
    _limites(); t = time.time()
    entrada = json.load(sys.stdin.buffer) if hasattr(sys.stdin, "buffer") else json.load(sys.stdin)
    for p in reversed(entrada.get("caminhos", ())): sys.path.insert(1, p)
    saida = os.fdopen(os.dup(1), "w", encoding="utf-8"); os.dup2(2, 1)          # nada além do resultado sai na saída padrão
    r = ler(entrada); r["segundos"] = round(time.time() - t, 1)
    json.dump(r, saida, default=float, ensure_ascii=False); saida.close()
