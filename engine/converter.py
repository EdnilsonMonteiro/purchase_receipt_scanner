"""Transforma em JPEG o que o navegador não abre: HEIC/HEIF (iPhone), AVIF, TIFF, BMP, GIF e PDF.  uso: converter.py arquivo saida.jpg biblioteca"""
import sys

LADO, PAGINAS = 4000, 4


def _pdf(caminho):
    """Páginas empilhadas numa imagem só, sem as margens em branco de cima e de baixo."""
    import pypdfium2
    from PIL import Image, ImageOps
    pdf = pypdfium2.PdfDocument(caminho)
    if len(pdf) > PAGINAS: raise ValueError("O PDF tem %d páginas. Envie só as da nota, até %d." % (len(pdf), PAGINAS))
    P = []
    for i in range(len(pdf)):
        w, h = pdf[i].get_size(); im = pdf[i].render(scale=min(1650 / w, LADO / h)).to_pil().convert("RGB")
        c = ImageOps.invert(im.convert("L")).point(lambda v: 255 if v > 40 else 0).getbbox()
        if c: P.append(im.crop((0, max(c[1] - 25, 0), im.width, min(c[3] + 25, im.height))))
    if not P: raise ValueError("O PDF está em branco.")
    T = Image.new("RGB", (max(p.width for p in P), sum(p.height for p in P)), "white"); y = 0
    for p in P: T.paste(p, (0, y)); y += p.height
    return T


def abrir(caminho):
    with open(caminho, "rb") as f: pdf = b"%PDF-" in f.read(1024)
    if pdf: return _pdf(caminho)
    from PIL import Image, ImageOps
    import pillow_heif
    pillow_heif.register_heif_opener()
    im = Image.open(caminho); im.draft("RGB", (LADO, LADO))
    return ImageOps.exif_transpose(im).convert("RGB")


if __name__ == "__main__":
    from ler import _limites
    _limites(); sys.path.insert(1, sys.argv[3])
    try:
        im = abrir(sys.argv[1]); im.thumbnail((LADO, LADO)); im.save(sys.argv[2], "JPEG", quality=92)
    except Exception as e:
        print(e if type(e) is ValueError else "", file=sys.stderr); sys.exit(2)
