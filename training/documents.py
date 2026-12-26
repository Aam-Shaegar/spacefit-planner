from io import BytesIO

from reportlab.pdfgen.canvas import Canvas

from training.corpus import Example


def pdf_bytes(example: Example) -> bytes:
    if example.source != "pdf" or example.rotation:
        raise ValueError("Нужен исходный векторный чертёж")
    output = BytesIO()
    height, width = example.image.shape
    pdf = Canvas(output, pagesize=(width, height), invariant=True)
    for left, top, right, bottom in example.bars:
        pdf.rect(left, height - top, right - left, top - bottom, stroke=0, fill=1)
    pdf.setFont("Helvetica", 16)
    pdf.drawCentredString(width / 2, 24, example.dimensions[0])
    pdf.translate(18, height - 55 - example.template.height / 2)
    pdf.rotate(90)
    pdf.drawCentredString(0, 0, example.dimensions[1])
    pdf.showPage()
    pdf.save()
    return output.getvalue()
