"""Ponte entre o Odoo e o leitor: tudo o que é pesado roda em outro processo, com bibliotecas numa pasta própria do servidor."""
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time

from odoo.tools import config

from .engine.baixar import VERSAO

_logger = logging.getLogger(__name__)
ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "engine")
TIMEOUT = 300
SEM_JANELA = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


class ReaderError(Exception):
    pass


def folder():
    return os.path.join(config["data_dir"], "purchase_receipt_scanner")


def _write_status(**vals):
    os.makedirs(folder(), exist_ok=True)
    with open(os.path.join(folder(), "status.json"), "w", encoding="utf-8") as f:
        json.dump(dict(etapa="", pct=0, erro="", versao=VERSAO, hora=time.time(), **vals), f)


def status():
    """{state: missing | downloading | ready | error, step, percent, error}"""
    try:
        with open(os.path.join(folder(), "status.json"), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return {"state": "missing", "step": "", "percent": 0, "error": "", "outdated": False}
    state = {"pronto": "ready", "baixando": "downloading"}.get(s["estado"], "error")
    error = s["erro"]
    if state == "downloading" and time.time() - s["hora"] > 60:
        state, error = "error", "O download foi interrompido. Tente de novo."
    outdated = state == "ready" and s["versao"] != VERSAO
    if outdated:
        state = "missing"
    return {"state": state, "step": s["etapa"], "percent": s["pct"], "error": error, "outdated": outdated}


def download():
    if status()["state"] == "downloading":
        return
    try:
        _write_status(estado="baixando")
        with open(os.path.join(folder(), "download.log"), "wb") as log:
            subprocess.Popen(
                [sys.executable, os.path.join(ENGINE, "baixar.py"), folder()],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log, close_fds=True, start_new_session=True, **SEM_JANELA,
            )
    except OSError as e:
        raise ReaderError("O Odoo não conseguiu gravar em %s: %s" % (folder(), e)) from e


def remove():
    for name in ("lib", "lib.novo", "modelos"):
        shutil.rmtree(os.path.join(folder(), name), ignore_errors=True)
    for name in ("status.json", "download.log"):
        if os.path.exists(os.path.join(folder(), name)):
            os.remove(os.path.join(folder(), name))


def convert(raw):
    """JPEG a partir de HEIC, PDF e outros formatos que o navegador não mostra."""
    if status()["state"] != "ready":
        raise ReaderError("O leitor de notas ainda não foi baixado neste servidor.")
    with tempfile.TemporaryDirectory(prefix="nota_") as tmp:
        source, target = os.path.join(tmp, "original"), os.path.join(tmp, "foto.jpg")
        with open(source, "wb") as f:
            f.write(raw)
        try:
            p = subprocess.run(
                [sys.executable, os.path.join(ENGINE, "converter.py"), source, target, os.path.join(folder(), "lib")],
                capture_output=True, timeout=60, cwd=tmp, check=False, **SEM_JANELA,
            )
        except subprocess.TimeoutExpired as e:
            raise ReaderError("O arquivo é grande demais para converter.") from e
        if p.returncode or not os.path.exists(target):
            message = p.stderr.decode(errors="replace").strip() if p.returncode == 2 else ""
            raise ReaderError(message or "Este arquivo não abre como foto. Envie JPG, PNG, WEBP, HEIC, TIFF ou PDF.")
        with open(target, "rb") as f:
            return f.read()


def run(payload, photos=(), threads=0):
    """Lê as fotos (bytes) e devolve o resultado do engine/ler.py."""
    if status()["state"] != "ready":
        raise ReaderError("O leitor de notas ainda não foi baixado neste servidor.")
    with tempfile.TemporaryDirectory(prefix="nota_") as tmp:
        paths = []
        for n, raw in enumerate(photos):
            paths.append(os.path.join(tmp, str(n)))
            with open(paths[-1], "wb") as f:
                f.write(raw)
        payload = dict(
            payload, fotos=paths, modelos=os.path.join(folder(), "modelos"), caminhos=[os.path.join(folder(), "lib")],
            threads=threads or min(4, os.cpu_count() or 1),
        )
        try:
            p = subprocess.run(
                [sys.executable, os.path.join(ENGINE, "ler.py")], input=json.dumps(payload).encode(),
                capture_output=True, timeout=TIMEOUT, cwd=tmp, check=False, **SEM_JANELA,
            )
        except subprocess.TimeoutExpired as e:
            raise ReaderError("A leitura demorou demais e foi interrompida.") from e
    if p.returncode or not p.stdout:
        _logger.error("Leitor de notas saiu com %s: %s", p.returncode, p.stderr.decode(errors="replace")[-3000:])
        raise ReaderError("O leitor falhou ao processar a foto. O detalhe está no log do servidor.")
    return json.loads(p.stdout)
