"""Foto -> palavras com posição, só com numpy, OpenCV e onnxruntime.

Detecção (DBNet) e reconhecimento (CTC) seguem o RapidOCR 3.10 (Apache-2.0), com os modelos PP-OCRv6 small.
"""
import math
import os

import cv2
import numpy as np
import onnxruntime as ort

DET, REC = "PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx"


def _sessao(caminho, threads):
    o = ort.SessionOptions()
    o.intra_op_num_threads = threads
    o.enable_cpu_mem_arena = False
    o.log_severity_level = 4
    return ort.InferenceSession(caminho, o, providers=["CPUExecutionProvider"])


class Ocr:
    def __init__(self, pasta, threads=4):
        self.det = _sessao(os.path.join(pasta, DET), threads)
        self.rec = _sessao(os.path.join(pasta, REC), threads)
        self.letras = ["", *self.rec.get_modelmeta().custom_metadata_map["character"].splitlines(), " "]

    @staticmethod
    def _ordem(q, W, H):
        q = q[np.argsort(q[:, 0])]
        e, r = q[:2][np.argsort(q[:2, 1])], q[2:][np.argsort(q[2:, 1])]
        return np.clip(np.round([e[0], r[0], r[1], e[1]]), 0, [W - 1, H - 1])

    def caixas(self, im, lado=2400, corte=.3, minimo=.5, folga=1.6, curvas=None):
        """Retângulos de texto: superior esquerdo, superior direito, inferior direito, inferior esquerdo."""
        H, W = im.shape[:2]
        if W / H > 8 or H <= 30:
            p = int(abs(max(int(W / 8), 30) * 2 - H) / 2)
            return [np.clip(b - [0, p], 0, [W, H]) for b in self.caixas(cv2.copyMakeBorder(im, p, p, 0, 0, cv2.BORDER_CONSTANT), lado, corte, minimo, folga)] if p else []
        f = min(1., lado / max(H, W))
        h, w = (max(32, round(int(v * f) / 32) * 32) for v in (H, W))
        x = (cv2.resize(im, (w, h)).astype(np.float32) / 255 - .5) / .5
        mapa = self.det.run(None, {self.det.get_inputs()[0].name: x.transpose(2, 0, 1)[None]})[0][0, 0]
        mascara = cv2.dilate((mapa > corte).astype(np.uint8), np.ones((2, 2), np.uint8)) * 255
        R = []
        for c in cv2.findContours(mascara, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[-2][:1000]:
            centro, (a, b), ang = cv2.minAreaRect(c)
            if min(a, b) < 3: continue
            q = cv2.boxPoints((centro, (a, b), ang))
            x0, y0 = np.clip(np.floor(q.min(0)), 0, [w - 1, h - 1]).astype(int); x1, y1 = np.clip(np.ceil(q.max(0)), 0, [w - 1, h - 1]).astype(int)
            m = np.zeros((y1 - y0 + 1, x1 - x0 + 1), np.uint8); cv2.fillPoly(m, (q - [x0, y0]).astype(np.int32)[None], 1)
            area = cv2.contourArea(c); curva = max(a, b) > 6 * min(a, b) and area < .72 * a * b      # linha comprida em papel curvo: o retângulo pega muito fundo
            if curva: m[:] = 0; cv2.fillPoly(m, [c - [x0, y0]], 1)
            if cv2.mean(mapa[y0:y1 + 1, x0:x1 + 1], m)[0] < minimo: continue
            d = a * b * folga / (2 * (a + b))                    # a rede marca o miolo do texto; devolve a borda
            q = self._ordem(cv2.boxPoints((centro, (a + 2 * d, b + 2 * d), ang)) / [w, h] * [W, H], W, H)
            if np.linalg.norm(q[0] - q[1]) > 3 and np.linalg.norm(q[0] - q[3]) > 3:
                R.append(q)
                if curva and curvas is not None: curvas[q.tobytes()] = c.reshape(-1, 2) / [w, h] * [W, H]
        return sorted(R, key=lambda q: (q[0][1], q[0][0]))

    @staticmethod
    def _recorte(im, q):
        w = int(max(np.linalg.norm(q[0] - q[1]), np.linalg.norm(q[2] - q[3]))); h = int(max(np.linalg.norm(q[0] - q[3]), np.linalg.norm(q[1] - q[2])))
        M = cv2.getPerspectiveTransform(q.astype(np.float32), np.float32([[0, 0], [w, 0], [w, h], [0, h]]))
        c = cv2.warpPerspective(im, M, (w, h), borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_CUBIC)
        return np.rot90(c) if h / w >= 1.5 else c

    @staticmethod
    def _endireitar(im, q, c):
        """Recorte de uma linha curva acompanhando o meio do texto, e a caixa justa correspondente."""
        w = int(np.linalg.norm(q[1] - q[0])); u = (q[1] - q[0]) / w; v = np.array([-u[1], u[0]]); p = c - q[0]
        m = np.zeros((int(np.linalg.norm(q[3] - q[0])) + 2, w + 1), np.uint8); cv2.fillPoly(m, [np.stack([p @ u, p @ v], 1).round().astype(np.int32)], 1)
        n = m.sum(0); X = np.flatnonzero(n)
        if len(X) < 20: return None
        f = np.polyfit(X, (m * np.arange(len(m))[:, None]).sum(0)[X] / n[X], 3, w=np.sqrt(n[X])); h = np.median(n[X]) * 2.1     # a rede marca pouco menos da metade da altura
        x = np.arange(w + 1, dtype=np.float32); y = np.polyval(f, np.clip(x, X[0], X[-1])).astype(np.float32)
        d = np.linspace(-h / 2, h / 2, max(int(h), 8), dtype=np.float32)[:, None]
        mx, my = q[0][0] + x * u[0] + (y + d) * v[0], q[0][1] + x * u[1] + (y + d) * v[1]
        ponta = [q[0] + x[i] * u + (y[i] + s * h / 2) * v for i, s in ((0, -1), (-1, -1), (-1, 1), (0, 1))]
        return cv2.remap(im, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE), np.array(ponta)

    def ler(self, im, minimo=.5):
        """[(caixa, texto, confiança)] de cima para baixo."""
        K = {}; C = self.caixas(im, curvas=K); T = [self._recorte(im, q) for q in C]; R = [None] * len(C)
        for i, q in enumerate(C):
            r = self._endireitar(im, q, K[q.tobytes()]) if q.tobytes() in K else None
            if r: T[i], C[i] = r
        ordem = sorted(range(len(C)), key=lambda i: T[i].shape[1] / T[i].shape[0])
        for g in (ordem[i:i + 6] for i in range(0, len(ordem), 6)):
            razao = max([320 / 48] + [T[i].shape[1] / T[i].shape[0] for i in g]); larg = int(48 * razao)
            x = np.zeros((len(g), 3, 48, larg), np.float32)
            for k, i in enumerate(g):
                w = min(larg, math.ceil(48 * T[i].shape[1] / T[i].shape[0]))
                x[k, :, :, :w] = (cv2.resize(T[i], (w, 48)).astype(np.float32).transpose(2, 0, 1) / 255 - .5) / .5
            P = self.rec.run(None, {self.rec.get_inputs()[0].name: x})[0]
            for i, idx, pr in zip(g, P.argmax(2), P.max(2)):
                s = idx != 0; s[1:] &= idx[1:] != idx[:-1]
                R[i] = (C[i], "".join(self.letras[j] for j in idx[s]), float(pr[s].mean()) if s.any() else 0.)
        return [r for r in R if r and r[2] >= minimo]


def _forca(w):
    return sum(s * s * len(t) for _, t, s in w if s > .75)


def orientar(im, o):
    """Põe a foto em pé: a forma das caixas diz se está deitada e a leitura desempata os dois sentidos."""
    f = min(1, 1300 / max(im.shape[:2]))
    p = cv2.resize(im, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    C = o.caixas(p)
    if not C: return im
    em_pe = sum(np.sign(np.linalg.norm(b[1] - b[0]) - np.linalg.norm(b[3] - b[0])) * cv2.contourArea(b.astype(np.float32)) ** .5 for b in C) > 0
    ops = [None, cv2.ROTATE_180] if em_pe else [cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE]
    P = np.concatenate(C); (x0, y0), (x1, y1) = P.min(0).astype(int), P.max(0).astype(int)
    c = p[max(y0, 0):y1, max(x0, 0):x1]; h, w = c.shape[:2]
    c = c[h // 5:h // 5 * 4] if em_pe else c[:, w // 5:w // 5 * 4]
    r = max(ops, key=lambda r: _forca(o.ler(c if r is None else cv2.rotate(c, r))))
    return im if r is None else cv2.rotate(im, r)


def realcar(im):
    """Tira sombra e reforça impressão apagada."""
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    fundo = cv2.medianBlur(cv2.dilate(g, np.ones((9, 9), np.uint8)), 41)
    n = np.clip(g.astype(np.float32) / np.maximum(fundo, 30) * 255, 0, 255)
    n = np.clip((n - 110) / (250 - 110), 0, 1) ** 1.4 * 255
    return cv2.cvtColor(n.astype(np.uint8), cv2.COLOR_GRAY2BGR)


def leituras(im, o, info, alvo=2300):
    """Leituras da foto, da mais barata para a mais cara; quem chama para quando a conta fechar."""
    f = 4000 / max(im.shape[:2])
    if f < 1: im = cv2.resize(im, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    im = orientar(im, o); w = o.ler(im); info.update(foto=im, caixas=w)
    yield w
    if not w: return
    P = np.concatenate([b for b, t, s in w if s > .6 and len(t) > 2] or [w[0][0]])
    x0, y0 = np.maximum(P.min(0) - 25, 0).astype(int); x1, y1 = (P.max(0) + 25).astype(int)
    c = im[y0:y1, x0:x1]; f = min(2.5, alvo / max(c.shape[:2]))
    if f > 1.1: c = cv2.resize(c, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC)
    yield o.ler(c)
    yield o.ler(realcar(c))
