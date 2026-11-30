"""
ema_pi_monitor.py — Cambios de Información de Producto (FT/SmPC, Anexo II,
etiquetado y prospecto) de medicamentos de autorización CENTRALIZADA,
a partir de los JSON data files oficiales de la web de la EMA
(https://www.ema.europa.eu/en/about-us/about-website/download-website-data-json-data-format,
actualizados 2 veces al día, 06:00 y 18:00 hora de Ámsterdam).

Es el equivalente EMA del monitor CIMA de Alertas-analyzer y NO depende de la
API ePI (FHIR), que lleva semanas caída.

Fuentes:
  - Medicine pages  (medicines-output-medicines_json-report_en.json)
      nombre, INN, principio activo, titular, ATC, estado, número de revisión,
      "latest_procedure_affecting_product_information", fecha de decisión CE.
  - EPAR documents  (documents-output-epar_documents_json-report_en.json)
      documento "product-information" (el PDF único con Anexos I-IV) con su
      last_updated_date, traducciones (es) y "product-information-tracked-changes".

Un "cambio" = (ema_product_number, last_updated_date del PDF de Información de
Producto). Cada fila es idempotente (UNIQUE en Supabase), así que el script se
puede correr cuantas veces se quiera. Con --dias N solo se suben los PDF
actualizados en los últimos N días (la primera vez conviene --dias 400 para
cubrir 2025-2026). El JSON solo trae la ÚLTIMA versión de cada PDF: el
historial se va formando con las corridas diarias.

Uso:
    python scripts/ema_pi_monitor.py --dias 30            # sube a Supabase
    python scripts/ema_pi_monitor.py --dias 400 --dry-run # solo muestra
    python scripts/ema_pi_monitor.py --medicamentos med.json --documentos docs.json --dry-run
"""

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import requests

URL_MEDICAMENTOS = "https://www.ema.europa.eu/en/documents/report/medicines-output-medicines_json-report_en.json"
URL_DOCUMENTOS = "https://www.ema.europa.eu/en/documents/report/documents-output-epar_documents_json-report_en.json"

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
TABLA = "ema_pi_cambios"
LOTE = 500

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")


def descargar(url: str) -> dict:
    for intento in range(4):
        try:
            r = requests.get(url, timeout=300, headers={"User-Agent": "EMA-APi monitor (ConkoSafe IA)"})
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as exc:
            print(f"  intento {intento + 1}: {exc}", file=sys.stderr)
            time.sleep(10 * (intento + 1))
    sys.exit(f"No se pudo descargar {url}")


def cargar(ruta: str | None, url: str) -> dict:
    if ruta:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    print(f"→ Descargando {url.rsplit('/', 1)[-1]} …")
    return descargar(url)


def fecha_dmy(s: str | None) -> str | None:
    """'15/01/2026' -> '2026-01-15'."""
    try:
        return datetime.strptime((s or "").strip(), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def ts(s: str | None) -> datetime | None:
    """'2026-03-03T09:14:00Z' -> datetime UTC."""
    try:
        return datetime.fromisoformat((s or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def si(v) -> bool:
    return str(v or "").strip().lower() == "yes"


def construir(medicamentos: list[dict], documentos: list[dict], desde: date) -> list[dict]:
    por_producto = {m.get("ema_product_number"): m for m in medicamentos
                    if m.get("category") == "Human" and m.get("ema_product_number")}

    # PDF de Información de Producto vigente y, si existe, la versión con control de cambios
    pi, cambios_marcados = {}, {}
    for d in documentos:
        n = d.get("ema_product_number")
        if not n or n not in por_producto:
            continue
        if d.get("type") == "product-information":
            # Si un producto tuviera más de uno, se queda el más reciente
            if n not in pi or (ts(d.get("last_updated_date")) or datetime.min.replace(tzinfo=timezone.utc)) > \
                    (ts(pi[n].get("last_updated_date")) or datetime.min.replace(tzinfo=timezone.utc)):
                pi[n] = d
        elif d.get("type") == "product-information-tracked-changes":
            cambios_marcados[n] = d

    filas = []
    for n, d in pi.items():
        actualizado = ts(d.get("last_updated_date"))
        if not actualizado or actualizado.date() < desde:
            continue
        m = por_producto[n]
        trad = d.get("translations") or {}
        tc = cambios_marcados.get(n)
        filas.append({
            "ema_product_number": n,
            "nombre_medicamento": (m.get("name_of_medicine") or d.get("medicine_name") or "").strip(),
            "inn": (m.get("international_non_proprietary_name_common_name") or "").strip() or None,
            "principio_activo": (m.get("active_substance") or "").strip() or None,
            "titular": (m.get("marketing_authorisation_developer_applicant_holder") or "").strip() or None,
            "atc": (m.get("atc_code_human") or "").strip() or None,
            "area_terapeutica": (m.get("therapeutic_area_mesh") or "").strip() or None,
            "estado_medicamento": (m.get("medicine_status") or "").strip() or None,
            "generico": si(m.get("generic")),
            "biosimilar": si(m.get("biosimilar")),
            "seguimiento_adicional": si(m.get("additional_monitoring")),
            "fecha_cambio": actualizado.date().isoformat(),
            "pi_actualizado_en": actualizado.isoformat(),
            "procedimiento": (m.get("latest_procedure_affecting_product_information") or "").strip() or None,
            "revision": (m.get("revision_number") or "").strip() or None,
            "fecha_decision_ce": fecha_dmy(m.get("european_commission_decision_date")),
            "url_pi_en": d.get("document_url"),
            "url_pi_es": trad.get("es") if isinstance(trad, dict) else None,
            "url_pi_cambios": tc.get("document_url") if tc else None,
            "url_medicamento": m.get("medicine_url"),
        })
    filas.sort(key=lambda f: f["pi_actualizado_en"], reverse=True)
    return filas


def upsert(filas: list[dict]) -> int:
    url = f"{SUPABASE_URL}/rest/v1/{TABLA}?on_conflict=ema_product_number,pi_actualizado_en"
    headers = {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "resolution=merge-duplicates,return=minimal",
    }
    for i in range(0, len(filas), LOTE):
        r = requests.post(url, headers=headers, json=filas[i:i + LOTE], timeout=120)
        if r.status_code >= 300:
            sys.exit(f"✗ Supabase {r.status_code}: {r.text[:400]}")
    return len(filas)


def main() -> None:
    ap = argparse.ArgumentParser(description="Cambios de Información de Producto EMA (JSON data files)")
    ap.add_argument("--dias", type=int, default=30, help="ventana hacia atrás (por defecto 30)")
    ap.add_argument("--medicamentos", help="JSON local de Medicine pages (pruebas)")
    ap.add_argument("--documentos", help="JSON local de EPAR documents (pruebas)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    med = cargar(args.medicamentos, URL_MEDICAMENTOS)
    docs = cargar(args.documentos, URL_DOCUMENTOS)
    print(f"  Medicine pages: {len(med.get('data', []))} ({med.get('meta', {}).get('timestamp')})")
    print(f"  EPAR documents: {len(docs.get('data', []))} ({docs.get('meta', {}).get('timestamp')})")

    desde = datetime.now(timezone.utc).date() - timedelta(days=args.dias)
    filas = construir(med.get("data", []), docs.get("data", []), desde)
    print(f"→ {len(filas)} medicamentos con Información de Producto actualizada desde {desde.isoformat()}")

    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, "ema_pi_cambios.json"), "w", encoding="utf-8") as f:
        json.dump({"generado": datetime.now(timezone.utc).isoformat(), "desde": desde.isoformat(),
                   "fuente_timestamp": docs.get("meta", {}).get("timestamp"), "cambios": filas},
                  f, ensure_ascii=False, indent=1)

    if args.dry_run:
        for x in filas[:10]:
            print(f"  {x['fecha_cambio']}  {x['nombre_medicamento'][:30]:30} {x['inn'] or '':30.30} {x['procedimiento'] or ''}")
        return
    if not (SUPABASE_URL and SUPABASE_KEY):
        sys.exit("Faltan SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY")
    print(f"✓ {TABLA}: {upsert(filas)} filas upsert")


if __name__ == "__main__":
    main()
