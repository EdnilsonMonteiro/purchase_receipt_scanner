"""Mede se a foto dá para ler: nitidez e altura das letras, só nas regiões com texto."""
import cv2, numpy as np
def medir(im, caixas):
    """im = foto em pé; caixas = saída do OCR [(4 pontos, texto, confiança)]."""
    g = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY); N, A, P, C = [], [], [], []
    for b, t, s in caixas:
        b = np.asarray(b, float); h = min(np.linalg.norm(b[3] - b[0]), np.linalg.norm(b[1] - b[0])); x0, y0 = np.maximum(b.min(0), 0).astype(int); x1, y1 = b.max(0).astype(int)
        r = g[y0:y1, x0:x1].astype("float32")
        if r.size < 80 or len(t) < 2: continue
        c = np.percentile(r, 95) - np.percentile(r, 5) + 1e-3
        d = np.hypot(cv2.Sobel(r, cv2.CV_32F, 1, 0, ksize=3) / 8, cv2.Sobel(r, cv2.CV_32F, 0, 1, ksize=3) / 8)
        N.append(np.percentile(d, 95) / c); A.append(h); P.append(len(t)); C.append(s)      # borda mais forte ÷ contraste: cai com o borrão, não com a sombra
    if not N: return dict(nitidez=0., altura=0., confianca=0., fracas=1., textos=0)
    med = lambda v: float(np.median(np.repeat(v, P)))
    return dict(nitidez=round(med(N), 3), altura=round(med(A), 1), confianca=round(float(np.average(C, weights=P)), 3), fracas=round(float(np.average(np.array(C) < .8, weights=P)), 3), textos=len(N))

BORRADA, FRACAS, LETRA = .32, .25, 11      # calibrados em calibrar.py com fotos reais e fotos borradas de propósito
def pedir_outra(m):
    """Mensagem para o usuário, ou None se a foto serve. Só é usada quando a conta da nota não fechou."""
    if not m["textos"]: return "Não encontrei texto na foto. Fotografe a nota inteira, de frente e com boa luz."
    if m["nitidez"] < BORRADA: return "A foto está borrada. Apoie o celular, toque na tela para focar e tire outra."
    if m["altura"] < LETRA: return "As letras ficaram pequenas demais. Chegue mais perto, até a nota ocupar a tela toda."
    if m["fracas"] >= FRACAS: return "Boa parte do texto está apagada ou coberta. Estique o papel, tire o que estiver por cima e fotografe mais perto e com mais luz; se a nota for grande, envie só a parte dos itens."
