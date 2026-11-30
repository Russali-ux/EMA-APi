# EMA/AEMPS ePI Monitor

> **Nuevo (29/11/2026): monitor de Información de Producto desde los JSON data files de la EMA**
> (`scripts/ema_pi_monitor.py`, ver sección al final). Cubre los ~1 500 medicamentos
> centralizados autorizados y no depende de la API ePI.

Monitorea cambios de contenido en documentos ePI (Ficha Técnica/SPC, Anexo II,
rotulado, Prospecto/PL) publicados a través de la **EMA.EPI.Consuming API**
(https://epi.developer.ema.europa.eu/api-details) para:

- **EMA (procedimiento centralizado)** — `ORG-100013412`
- **AEMPS, España** — `ORG-100003943`

Complementa (no reemplaza todavía) a la skill `cima-ft-prospecto`, que cubre
AEMPS vía scraping HTML de CIMA. Este repo usa la API FHIR oficial de la EMA,
que además cubre el procedimiento centralizado europeo.

## ✅ Fase 0 completada (15/09/2026) — hallazgos reales de la API

Se confirmó la base URL real contra la API en vivo (no solo la
documentación del portal, que es imprecisa en varios puntos):

- **Base URL:** `https://epi.ema.europa.eu/consuming/api/fhir`
- **Sin API key**: acceso público de lectura confirmado.
- **Rutas reales** (distintas de los nombres de operación del portal):
  `GET /Bundle/{id}` (no `/BundleById/{id}`), `GET /List/{id}`, `GET /List`,
  `GET /Bundle` para búsquedas.
- **El piloto es pequeño**: 23 PI Lists publicadas en total a la fecha
  (11 de ellas EMA + AEMPS). Con ese volumen, un cron diario es perfectamente
  viable sin riesgo de saturar la API.

Limitaciones de datos descubiertas (el scraper ya las maneja):

- El parámetro `regulatoryAgency` **no filtra server-side** — la API devuelve
  un `OperationOutcome` de warning y de todas formas retorna todas las Lists.
  El filtrado por agencia se hace client-side leyendo
  `List.subject.extension` (`regulatoryAgency`).
- `resourceType`, `language` y `status` del documento dentro del Bundle
  llegan **serializados como enteros (0)** en vez de strings — no se usan;
  el tipo real sale de `extension[documentType]` (con fallback a
  `type.coding[].display`) y el idioma del sufijo entre paréntesis de ese
  mismo display (ej. `"... (English)"`), con fallback al `item.display` de
  la PI List padre.
- Las secciones son **recursivas** (`section[].section[]...`), no una lista
  plana — el scraper las aplana con `aplanar_secciones()`.
- ~20% de los documentos de Lists más antiguas (formato pre-2025) no traen
  el idioma en ningún campo accesible de la API; quedan marcados como
  `"Desconocido"` — es una limitación real de esos datos, no del parser.

Todo esto ya está implementado y **probado en vivo**: la corrida de prueba
trajo 61 documentos reales (42 EMA + 19 AEMPS) sin errores.

## 📄 Hallazgos adicionales de la especificación oficial (EMA/286879/2021, v1.2)

El PDF "Electronic Product Information (ePI) Standard and API Specification v1"
aporta contexto que el portal `epi.developer.ema.europa.eu` no muestra, y se
verificó cada punto contra la API real:

- **Modelo de datos oficial**: cada ePI es un "Document Bundle" (Composition +
  Product List de `MedicinalProductDefinition` + Binaries), agrupado por una
  "PI List" (nuestro recurso `List`). Confirma que nuestro modelo
  List → Bundle → Composition es el correcto.
- **Extensiones documentadas mas NO pobladas en los datos actuales**: el spec
  define `documentType` y `language` como extensiones tipo `Coding` sobre
  `List.entry.item`, y `domain` sobre `List.subject`. Se probó contra la API
  real: `domain` **sí está poblado** (se usa, ver abajo), pero `documentType`
  y `language` sobre `item` **no están poblados** en ningún documento
  probado — de ahí que el scraper dependa del texto de `display`. El código
  ya intenta leer esas extensiones primero (por si EMA las empieza a poblar)
  y cae al parseo de texto si no están.
- **`domain` extension agregada**: cada documento ahora guarda `dominio`
  (hoy siempre `"Human Use"` — el piloto no tiene productos veterinarios
  todavía, pero si se agregan en el futuro ya quedan identificables sin
  reprocesar el histórico).
- **`_include=List:item` no funciona en este despliegue**: la especificación
  de FHIR search (hl7.org/fhir/search.html#content e `#include`) describe
  este mecanismo para traer los Bundles referenciados en la misma llamada
  que la List — se probó en vivo y el servidor lo ignora (devuelve solo las
  Lists). El scraper sigue haciendo un `GET /Bundle/{id}` por documento;
  no es un problema de rendimiento dado que el piloto tiene solo 23 Lists.
- **Convención de versionado `/v1/` no implementada**: el spec dice que
  cada endpoint debería llevar el prefijo `/v{version}` (ej. `GET /v1/Bundle`).
  El despliegue real no lo usa (`/consuming/api/fhir/Bundle/{id}` a secas) —
  vale la pena revisar este prefijo si EMA anuncia una v2 en el futuro.
- **Chained search y `_content`** (`GET /List?item:Bundle.composition.title:contains=...`,
  búsqueda de texto completo) existen en la spec pero no se usan en el
  scraper actual: no aportan nada sobre el flujo "traer todo y diffear por
  hash" que ya cubre el volumen completo del piloto en una sola pasada.

## Arquitectura

```
ListBySearchParameter(regulatoryAgency=ORG-XXX)  →  N PI Lists (uno por medicamento)
    ListById(list_id)                             →  M Bundle ids por medicamento
        BundleById(bundle_id)                      →  contenido íntegro (FHIR Bundle)
```

Cada `Bundle` es un `Composition` FHIR (uno por idioma) con `section[]` que
contiene el texto real (Ficha Técnica, Anexo II, rotulado o prospecto) más
imágenes embebidas como `Binary` en `contained[]`.

No existe endpoint de "cambios recientes": el scraper recorre todo el
catálogo de cada agencia periódicamente y detecta diferencias por hash de
contenido (mismo patrón que ya usa `cima-ft-prospecto` para AEMPS/CIMA).

## Estructura del repo

```
scripts/ema_epi_client.py        # cliente delgado de los 4 endpoints FHIR
scripts/scraper_ema_epi.py       # orquesta List → Bundle → extrae secciones → hash
scripts/ema_epi_sync_supabase.py # upsert a Supabase (ema_epi_documentos) + log de cambios (ema_epi_cambios)
sql/schema.sql                   # esquema Supabase (tablas + RLS)
.github/workflows/ema_epi_alertas.yml  # cron semanal (ajustar tras Fase 0)
ema-epi/index.html               # dashboard (mismo patrón que cima/pavs/aems/india)
```

## Supabase

Proyecto compartido con el resto de Alertas-analyzer:
`ggbnfdaxtsngsjssrwrl` (región `ca-central-1`).

Ejecutar `sql/schema.sql` en el SQL editor de Supabase antes del primer run.

## Variables de entorno / GitHub Secrets

| Variable | Descripción |
|---|---|
| `EMA_EPI_BASE_URL` | Base URL real del API (pendiente Fase 0) |
| `EMA_EPI_SUBSCRIPTION_KEY` | Opcional — solo si Azure APIM lo exige |
| `SUPABASE_URL` | `https://ggbnfdaxtsngsjssrwrl.supabase.co` |
| `SUPABASE_SERVICE_ROLE_KEY` | Service role key (solo en GitHub Secrets, nunca en el repo) |

## 🛡️ Resiliencia ante caídas de la EMA (22/10/2026)

El run #48 falló porque **la API de la EMA devolvía HTTP 500 en todas las
rutas** (`/List`, `/List/{id}`, `/Bundle/{id}`) con
`"The format of value ' ' is invalid."`, lanzado desde
`RetrievalBusiness.GetConsumerLists → HttpClientHelper.SendAsync`. Es un
fallo interno de la EMA al llamar a su propio backend; no del scraper.

Desde ahora:

- `ema_epi_client` reintenta 5xx/timeouts y, si persisten, lanza
  `EmaEpiFuenteCaida`. Los 4xx no se reintentan y sí fallan el job (son errores nuestros).
- El scraper captura la caída, **no sobrescribe** `data/ema_epi_data.json`,
  escribe `data/ema_epi_estado.json` (`ok` | `parcial` | `fuente_caida`),
  emite un `::warning::` y sale con código 0.
- El sync **siempre** registra la corrida en `ema_epi_corridas` (con el error
  de la EMA y el link al run), y solo actualiza documentos/cambios si hubo datos.
- `ema_epi_cambios.resumen_cambio` ahora lista las secciones modificadas /
  agregadas / eliminadas (p. ej. `Modificadas (1): 4.8 Reacciones adversas`).

## 🔗 Puente con CIMA (Alertas-analyzer)

Este repo sigue siendo **independiente**: solo escribe en tablas `ema_epi_*`
del Supabase compartido. No importa código de Alertas-analyzer ni modifica
filas de CIMA.

- `scripts/ema_epi_vincular_cima.py` propone vínculos ePI → `nregistro` de CIMA
  en `ema_epi_cima_vinculo` (estado `propuesto`; nunca pisa uno verificado/rechazado):
  - `numero_eu` (alta): `EU/1/16/1102/001` → `1161102001` (regla verificada en CIMA).
    Si solo hay número de producto, prueba presentaciones `001…`.
  - `identificador` (alta): `identifier.value` numérico del Bundle que existe en CIMA.
  - `nombre` (baja): última opción, requiere revisión.
- `sql/002_cima_puente.sql` crea `ema_epi_corridas`, `ema_epi_cima_vinculo`,
  la vista `v_ema_epi_cambios_cima` (cambio ePI + nregistro + último segmentado CIMA)
  y amplía `documentos_segmentados.origen` con `'ema_epi'` para que la UI de CIMA
  pueda segmentar un documento ePI con `segmentador.js` (las secciones ePI se
  guardan con `codigo` y `html`).

### Orden de aplicación en Supabase (`ggbnfdaxtsngsjssrwrl`)

1. `sql/schema.sql`
2. `sql/002_cima_puente.sql`

Hasta aplicarlas, el paso *Sincronizar con Supabase* fallará porque las tablas
`ema_epi_*` no existen.

### Tests

`pytest` corre `tests/test_offline.py` (sin red): caída de la fuente,
4xx sin reintento, hash estable, conversión EU → nregistro y resumen de cambios.


## 📑 Monitor de Información de Producto (JSON data files de la EMA) — 29/11/2026

Equivalente EMA del monitor CIMA de Alertas-analyzer. Usa los **JSON data files**
oficiales de la web de la EMA (se regeneran a las 06:00 y 18:00, hora de Ámsterdam):

| Archivo | Para qué |
|---|---|
| `medicines-output-medicines_json-report_en.json` | nombre, INN, principio activo, titular, ATC, estado, `revision_number`, `latest_procedure_affecting_product_information`, fecha de decisión CE |
| `documents-output-epar_documents_json-report_en.json` | PDF `product-information` (FT/SmPC + Anexo II + etiquetado + prospecto) con su `last_updated_date`, traducción al español y `product-information-tracked-changes` |

- **Cambio** = nueva `last_updated_date` del PDF de Información de Producto de un medicamento humano.
  Se guarda en `public.ema_pi_cambios` (`sql/003_ema_pi_cambios.sql`), único por
  (`ema_product_number`, `pi_actualizado_en`) → idempotente.
- El JSON solo trae la **última** versión de cada PDF: la primera carga (`--dias 400`) deja un
  cambio por medicamento; el historial se arma con las corridas siguientes.
- Workflow `ema_pi_monitor.yml`: una vez al día, 06:30 UTC (01:30 Lima), ventana de 30 días (manual: input `dias`).
- Alertas-analyzer lo muestra en CIMA → pestaña **“🇪🇺 Cambios EMA”** y lo usa para sugerir
  la actualización de FT en el seguimiento de señales PRAC.

```bash
python scripts/ema_pi_monitor.py --dias 400 --dry-run   # prueba sin Supabase
```
