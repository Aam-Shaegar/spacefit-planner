import argparse
from pathlib import Path

import cv2 as cv

from training.corpus import Template, render
from training.documents import pdf_bytes


def write_examples(directory: Path) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for i, source in enumerate(("pdf", "scan", "photo")):
        template = Template(450, 340, 50, i == 2, 2)
        drawing = render(template, source, int(i == 2), 91 if i == 0 else 99)
        name = ("plan.pdf", "plan.png", "rooms.jpg")[i]
        data = (
            pdf_bytes(drawing)
            if i == 0
            else cv.imencode(Path(name).suffix, drawing.image)[1].tobytes()
        )
        path = directory / name
        if path.exists() and path.read_bytes() != data:
            raise FileExistsError("Выберите пустой каталог")
        path.write_bytes(data)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("out", type=Path)
    write_examples(cli.parse_args().out)
