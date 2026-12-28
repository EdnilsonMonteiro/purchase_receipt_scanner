"""Baixa as bibliotecas e o modelo de leitura para uma pasta do servidor.  uso: baixar.py pasta

Nada é instalado no Python do sistema: apagar a pasta desfaz tudo. O andamento fica em pasta/status.json.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

VERSAO = "2"
BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv6/"
MODELOS = {
    "PP-OCRv6_det_small.onnx": (BASE + "det/PP-OCRv6_det_small.onnx", "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f"),
    "PP-OCRv6_rec_small.onnx": (BASE + "rec/PP-OCRv6_rec_small.onnx", "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884"),
}
AQUI = os.path.dirname(os.path.abspath(__file__))


TRAVA, ULTIMO = threading.Lock(), {}


def status(pasta, estado, etapa="", pct=0, erro=""):
    with TRAVA:
        ULTIMO.update(pasta=pasta, estado=estado, etapa=etapa, pct=pct, erro=erro); _gravar(**ULTIMO)


def _vivo():
    """Renova a hora do status, para o Odoo perceber se o processo morrer no meio."""
    while True:
        time.sleep(5)
        with TRAVA:
            if ULTIMO.get("estado") == "baixando": _gravar(**ULTIMO)


def _gravar(pasta, estado, etapa, pct, erro):
    p = os.path.join(pasta, "status.json")
    with open(p + ".tmp", "w", encoding="utf-8") as f: json.dump(dict(estado=estado, etapa=etapa, pct=pct, erro=erro, versao=VERSAO, hora=time.time()), f, ensure_ascii=False)
    os.replace(p + ".tmp", p)


def sha(caminho):
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()


def bibliotecas(pasta):
    novo, lib = os.path.join(pasta, "lib.novo"), os.path.join(pasta, "lib")
    shutil.rmtree(novo, ignore_errors=True)
    p = subprocess.Popen([sys.executable, "-m", "pip", "install", "--target", novo, "--no-deps", "--only-binary", ":all:", "--require-hashes", "--no-cache-dir",
                          "--disable-pip-version-check", "--no-input", "-r", os.path.join(AQUI, "requirements.txt")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    n, instalando, ultimas = 0, False, []
    for l in p.stdout:
        ultimas = (ultimas + [l.strip()])[-6:]
        n += "Downloading" in l; instalando = instalando or "Installing" in l
        status(pasta, "baixando", "Instalando as bibliotecas" if instalando else "Baixando as bibliotecas", min(10 + 8 * n, 65))
    if p.wait():
        fim = " ".join(ultimas)
        if "No module named pip" in fim: raise RuntimeError("O servidor não tem o pip. Instale o pacote python3-pip no servidor e tente de novo.")
        raise RuntimeError("Não consegui instalar as bibliotecas: " + fim[-400:])
    shutil.rmtree(lib, ignore_errors=True); os.replace(novo, lib)


def modelos(pasta):
    d = os.path.join(pasta, "modelos"); os.makedirs(d, exist_ok=True)
    for k, (nome, (url, certo)) in enumerate(MODELOS.items()):
        f = os.path.join(d, nome)
        if os.path.exists(f) and sha(f) == certo: continue
        status(pasta, "baixando", "Baixando o modelo de leitura", 70 + 10 * k)
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "purchase-receipt-scanner"}), timeout=60) as r, open(f + ".tmp", "wb") as s: shutil.copyfileobj(r, s, 1 << 20)
        if sha(f + ".tmp") != certo:
            os.remove(f + ".tmp"); raise RuntimeError("O arquivo %s chegou diferente do esperado e foi descartado." % nome)
        os.replace(f + ".tmp", f)


def testar(pasta):
    status(pasta, "baixando", "Testando a leitura", 92)
    c = "import sys; sys.path[1:1]=sys.argv[1:3]; import cv2,numpy as np,ocr,rapidfuzz,PIL.Image,pillow_heif,pypdfium2; o=ocr.Ocr(sys.argv[3],2); im=np.full((200,900,3),255,np.uint8); cv2.putText(im,'TOTAL 123,45',(40,120),0,2.2,(0,0,0),5); assert '123' in ' '.join(t for _,t,_ in o.ler(im))"
    r = subprocess.run([sys.executable, "-c", c, AQUI, os.path.join(pasta, "lib"), os.path.join(pasta, "modelos")], capture_output=True, text=True, errors="replace", timeout=180)
    if r.returncode: raise RuntimeError("O leitor foi baixado, mas não funcionou neste servidor: " + r.stderr.strip()[-400:])


if __name__ == "__main__":
    sys.path.insert(1, AQUI); pasta = sys.argv[1]; os.makedirs(pasta, exist_ok=True)
    try:
        from ler import _limites
        _limites(); status(pasta, "baixando", "Preparando", 3); threading.Thread(target=_vivo, daemon=True).start()
        bibliotecas(pasta); modelos(pasta); testar(pasta)
        status(pasta, "pronto", "", 100)
    except Exception as e:
        status(pasta, "erro", erro=str(e) or type(e).__name__)
        sys.exit(1)
