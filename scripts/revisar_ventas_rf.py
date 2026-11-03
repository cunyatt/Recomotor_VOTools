"""Revisa ventes RecambioFacil (RF, plataforma_id=3 al CRM) a partir del CSV
"pedidosrecibidos" de RF, comparant-les amb el CRM (VO). Només llegeix: mai
escriu res al CRM. La lògica i la llista d'avisos són a src/flujos/ventas_rf.py.

Ús:  python scripts/revisar_ventas_rf.py <csv> [--out informe.csv] [--limit N]
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

import src.crm.vo_client as vc  # noqa: E402
from src.flujos.ventas_rf import leer_csv, revisar  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", type=Path)
    ap.add_argument("--out", type=Path, default=Path("informe_ventas_rf.csv"))
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    pedidos = list(leer_csv(a.csv).values())
    if a.limit:
        pedidos = pedidos[:a.limit]
    print(f"{len(pedidos)} comandes úniques al CSV.", flush=True)

    sesion = vc.SesionVO()
    res: list[dict] = []
    with httpx.Client(timeout=60.0) as cli:
        sesion.token(cli)  # escalfa el token abans dels fils
        with ThreadPoolExecutor(max_workers=4) as ex:
            for i, r in enumerate(ex.map(lambda p: revisar(sesion, cli, p), pedidos), 1):
                res.append(r)
                if i % 100 == 0 or i == len(pedidos):
                    print(f"  {i}/{len(pedidos)}", flush=True)

    # DIF_IMPORTE amb devolució de RF (codi al CSV) i venda ja rectificada: probablement
    # una devolució real de RF, no una venda mal facturada -> es revisa a mà i el lot
    # de correcció les ignora (queda anotat a `correccion`).
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for r in res:
        r.setdefault("correccion", "")
        r.setdefault("correccion_fecha", "")
        if r["estado"] == "DIF_IMPORTE" and r.get("devolucion") and r.get("rectificada"):
            r["correccion"], r["correccion_fecha"] = "REVISAR_DEVOLUCION_RF", ahora

    campos = ["codigo", "fecha", "estado", "detalle", "total", "pago", "vat",
              "anulado", "devolucion", "rectificada", "vo_id", "vo_numero", "vo_total",
              "vo_subtotal", "vo_total_iva", "correccion", "correccion_fecha"]
    with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=campos, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(res)

    n_rev = sum(r["correccion"] == "REVISAR_DEVOLUCION_RF" for r in res)
    if n_rev:
        print(f"\nMarcades REVISAR_DEVOLUCION_RF: {n_rev} (DIF_IMPORTE amb devolució de RF i venda ja rectificada)")
    print("\nResum:")
    cont = Counter(c for r in res for c in (r["estado"].split("+") if r["estado"] else []))
    for k, n in cont.most_common():
        print(f"  {k:<24} {n}")
    print(f"\nInforme: {a.out.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
