import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("pdfplumber")
pytest.importorskip("reportlab")

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    PageBreak,
    PageTemplate,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
)

sys.path.insert(0, str(Path(__file__).parent.parent / "pdf-a-markdown"))
import convertir  # noqa: E402

E = getSampleStyleSheet()
LARGO = (
    "La cimentación transmite las cargas al terreno de forma segura y uniforme. " * 6
)
DATOS = [["Sondeo", "Prof. (m)", "N-SPT"], ["B1", "2,0", "12"], ["B2", "4,5", "31"]]


def informe(ruta):
    def marco(c, doc):
        c.setFont("Helvetica", 9)
        c.drawString(72, A4[1] - 40, "Informe geotécnico ABC")
        c.drawCentredString(A4[0] / 2, 30, f"Página {doc.page}")

    rejilla = [("GRID", (0, 0), (-1, -1), 0.5, "black")]
    reglas = [
        ("LINEABOVE", (0, 0), (-1, 0), 1, "black"),
        ("LINEBELOW", (0, 0), (-1, 0), 0.5, "black"),
        ("LINEBELOW", (0, -1), (-1, -1), 1, "black"),
    ]
    largas = [["Id", "Valor"]] + [[f"M{i}", str(i * 10)] for i in range(60)]
    SimpleDocTemplate(str(ruta), pagesize=A4).build(
        [
            Paragraph("Estudio del terreno", E["Title"]),
            Paragraph("1 Introducción", E["Heading1"]),
            Paragraph(LARGO, E["Normal"]),
            Spacer(1, 10),
            Paragraph("Permeabilidad k = 10<super>-6</super> m/s.", E["Normal"]),
            Paragraph("1.1 Ensayos", E["Heading2"]),
            Table(DATOS, style=rejilla),
            Spacer(1, 20),
            Table(DATOS, style=reglas, colWidths=100),
            PageBreak(),
            Table(largas, style=rejilla, repeatRows=1),
            PageBreak(),
            Paragraph("Conclusiones", E["Heading1"]),
            Paragraph("Fin del informe.", E["Normal"]),
        ],
        onFirstPage=marco,
        onLaterPages=marco,
    )


def test_informe(tmp_path):
    informe(tmp_path / "a.pdf")
    md, paginas, avisos = convertir.convertir_pdf(tmp_path / "a.pdf")
    assert paginas == 4 and not avisos
    assert "# Estudio del terreno\n" in md
    assert "\n## 1 Introducción\n" in md
    assert "\n### 1.1 Ensayos\n" in md
    assert "\n## Conclusiones\n" in md
    assert LARGO.strip() in md  # el párrafo queda en una sola línea
    assert "10^-6 m/s" in md
    # Con bordes y solo con reglas horizontales
    assert md.count("|Sondeo|Prof. (m)|N-SPT|\n|-|-|-|\n|B1|2,0|12|\n|B2|4,5|31|") == 2
    # La tabla partida en dos páginas queda en una
    assert md.count("|Id|Valor|") == 1
    assert all(f"|M{i}|{i * 10}|" in md for i in range(60))
    # Encabezado una sola vez, sin números de página
    assert md.count("Informe geotécnico ABC") == 1
    assert "Página" not in md


def test_dos_columnas(tmp_path):
    ruta = tmp_path / "b.pdf"
    marcos = [Frame(50, 50, 235, 700), Frame(310, 50, 235, 700)]
    doc = BaseDocTemplate(str(ruta), pagesize=A4)
    doc.addPageTemplates(PageTemplate(frames=marcos))
    textos = [f"Parrafo{i} " + LARGO for i in range(14)]
    doc.build([Paragraph(t, E["Normal"]) for t in textos])
    md, _, _ = convertir.convertir_pdf(ruta)
    posiciones = [md.index(f"Parrafo{i} ") for i in range(14)]
    assert posiciones == sorted(posiciones)
    assert md.count(LARGO.strip()) >= 12


def test_unir_guiones():
    assert convertir.unir("cimen-", "tación") == "cimentación"
    assert convertir.unir("Boden-", "und Felsmechanik") == "Boden- und Felsmechanik"
    assert convertir.unir("Mohr-", "Coulomb") == "Mohr- Coulomb"


def test_carpeta(tmp_path, capsys):
    (tmp_path / "sub").mkdir()
    informe(tmp_path / "sub" / "a.pdf")
    (tmp_path / "roto.pdf").write_bytes(b"esto no es un PDF")
    c = canvas.Canvas(str(tmp_path / "escaneado.pdf"))
    c.drawImage(str(Path(__file__).parent / "test_files" / "test.jpg"), 0, 0, 595, 800)
    c.save()
    original = (tmp_path / "sub" / "a.pdf").read_bytes()

    assert convertir.convertir_carpeta(tmp_path) == 1
    salida = tmp_path / "markdown"
    indice = (salida / "_INDICE.md").read_text(encoding="utf-8")
    assert "sub/a.md" in indice and "Estudio del terreno" in indice
    assert "roto.pdf" in indice and "OCR" in indice
    assert (tmp_path / "sub" / "a.pdf").read_bytes() == original

    # Lo ya convertido no se toca, salvo que cambie el PDF
    md = salida / "sub" / "a.md"
    md.write_text(md.read_text(encoding="utf-8") + "nota mía", encoding="utf-8")
    convertir.convertir_carpeta(tmp_path)
    assert md.read_text(encoding="utf-8").endswith("nota mía")
    futuro = md.stat().st_mtime + 10
    os.utime(tmp_path / "sub" / "a.pdf", (futuro, futuro))
    convertir.convertir_carpeta(tmp_path)
    assert not md.read_text(encoding="utf-8").endswith("nota mía")


def test_filas_sin_linea_entre_ellas(tmp_path):
    ruta = tmp_path / "c.pdf"
    datos = [["Id", "A", "B"], ["x\ny", "1\n2", "3\n4"]]
    rejilla = [("GRID", (0, 0), (-1, -1), 0.5, "black")]
    SimpleDocTemplate(str(ruta), pagesize=A4).build([Table(datos, style=rejilla)])
    md, _, _ = convertir.convertir_pdf(ruta)
    assert "|x|1|3|\n|y|2|4|" in md
