"""Calibrador visual de ROIs.

    python tools/calibrate_rois.py encuesta_modelo.pdf --page 1

Teclas:  u = deshacer   s = imprimir JSON   q = salir
"""
import argparse
import json
import sys
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from src import config                      # noqa: E402
from src.pdf_reader import iter_pages       # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--page", type=int, default=1, help="Pagina 1-based")
    ap.add_argument("--dpi", type=int, default=config.RENDER_DPI)
    ap.add_argument("--ref-width", type=float, default=612.0)
    args = ap.parse_args()

    pages = list(iter_pages(args.pdf, dpi=args.dpi, only=[args.page - 1]))
    if not pages:
        print("La pagina no existe en el PDF")
        return 1
    page = pages[0]
    scale = page.bgr.shape[1] / args.ref_width  # px por punto de referencia

    view = page.bgr.copy()
    boxes = []
    print("Arrastra para marcar cada opcion. u=deshacer  s=JSON  q=salir")

    while True:
        roi = cv2.selectROI("Calibrador de ROIs", view, showCrosshair=False)
        if roi[2] > 0 and roi[3] > 0:
            x, y, w, h = roi
            boxes.append([round(x / scale, 1), round(y / scale, 1),
                          round(w / scale, 1), round(h / scale, 1)])
            cv2.rectangle(view, (x, y), (x + w, y + h), (0, 170, 0), 2)
            print("ROI " + str(len(boxes)) + ": " + str(boxes[-1]))
        key = cv2.waitKey(0) & 0xFF
        if key == ord("u") and boxes:
            boxes.pop()
            view = page.bgr.copy()
            for b in boxes:
                cv2.rectangle(view, (int(b[0] * scale), int(b[1] * scale)),
                              (int((b[0] + b[2]) * scale), int((b[1] + b[3]) * scale)),
                              (0, 170, 0), 2)
        elif key == ord("s"):
            print(json.dumps([{"label": "OPCION_" + str(i + 1), "roi": b}
                              for i, b in enumerate(boxes)], indent=2))
        elif key in (ord("q"), 27):
            break

    cv2.destroyAllWindows()
    print(json.dumps({"page": args.page - 1,
                      "options": [{"label": "OPCION_" + str(i + 1), "roi": b}
                                  for i, b in enumerate(boxes)]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
