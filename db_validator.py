"""
Validación en BD de las transacciones atrapadas.

Fuentes (cada una se intenta de forma aislada; si no hay red o credenciales
se marca como no disponible sin romper el flujo):

  - AS400 / DB2 (Central VE/SV)      -> jaydebeapi + jt400.jar
  - SQL Server (Stellar tienda/central) -> pyodbc

Devuelve, por país, una lista de "discrepancias" normalizadas listas para la
hoja de cálculo: Tienda, POS/Caja, TR EPA, StellarDocID, Origen, Observaciones.
"""
import datetime
import logging
import os

import config

log = logging.getLogger(__name__)


class SourceResult:
    """Resultado de una fuente de datos (una conexión/consulta)."""

    def __init__(self, name, country):
        self.name = name
        self.country = country
        self.rows = []
        self.ok = False
        self.error = ""
        self.note = ""

    @property
    def count(self):
        return len(self.rows)

    def __repr__(self):
        state = "OK" if self.ok else "N/D"
        return f"<{self.country}:{self.name} {state} rows={self.count}>"


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def date_range(days_back):
    today = datetime.date.today()
    return (today - datetime.timedelta(days=days_back)).isoformat(), today.isoformat()


def read_sql(filename):
    """Lee un archivo SQL. Devuelve None si no existe, es solo comentarios o es STUB."""
    path = os.path.join(config.SQL_DIR, filename)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        sql = fh.read().strip().rstrip(";").strip()
    lines = [l.strip() for l in sql.splitlines() if l.strip()]
    if not lines or all(l.startswith("--") for l in lines):
        return None
    if lines[0].startswith("-- STUB"):
        return None  # marcada como no configurada: no debe alimentar el reporte
    return sql


def _named_to_qmark(sql, names):
    """Convierte parámetros nombrados (ej. :Fi, :Ff) a marcadores posicionales."""
    for name in names:
        sql = sql.replace(name, "?")
    return sql


def _fetch(conn, sql, params=None):
    """Ejecuta una consulta y devuelve lista de dicts."""
    cur = conn.cursor()
    try:
        if params:
            cur.execute(sql, params)
        else:
            cur.execute(sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        return [dict(zip(cols, row)) for row in cur.fetchall()]
    finally:
        cur.close()


def _pick(row, *keys):
    for key in keys:
        for row_key in row:
            if row_key.lower() == key.lower() and row[row_key] is not None:
                return row[row_key]
    return ""


def _clean_obs(text):
    """Colapsa saltos/espacios del diagnóstico en una sola línea."""
    import re

    return re.sub(r"\s+", " ", str(text or "")).strip()


# Mapea el diagnóstico crudo del Cabtra al valor del desplegable del Excel.
# La documentación indica que las Observaciones son opciones fijas y que un
# caso nuevo se agrega a la lista. Mientras tanto se mapea a la más cercana.
_OBS_KEYS = {
    "Falta de Donación": "Falta de Donación por falta de Detalle Donación en el momento de su envío.",
    "Donacion": "Falta de Donación por falta de Detalle Donación en el momento de su envío.",
    "descuentos repetidos": "Artículos con descuentos repetidos en el detalle.",
    "Descuentos duplicados": "Artículos con descuentos repetidos en el detalle.",
    "VAD20": "Falta en VENTASSTORE pero si se encuentra en VAD20.",
    "CASHIER": "El campo CASHIER posee un valor no permitido.",
    "CUSTOMERID": "El campo CUSTOMERID posee un valor no permitido.",
    "porcentaje de descuento pero no guardaron rebaja":
        "Error Descuento Detalle - Existen artículos que tienen código o porcentaje de descuento pero no guardaron rebaja.",
    "codigo dcto pero sin rebaja":
        "Existen artículos que tienen codigo o porcentaje de descuento pero no guardaron rebaja.",
    "Total Artículo Incorrecto": "Error Cálculo Detalle - Total Artículo Incorrecto.",
    "TOTPRICE <>": "Error Cálculo Detalle - Total Artículo Incorrecto.",
    "Rebaja Incorrecta": "Error Cálculo Cabecera Detalle - Rebaja Incorrecta.",
    "Desc. cabecera <>": "Error Cálculo Cabecera Detalle - Rebaja Incorrecta.",
    "Venta/Nota de Crédito": "Error Relación Venta/Nota de Crédito.",
    "Documento_Relacion": "Error Relación Venta/Nota de Crédito.",
    "7 dígitos": "Existen códigos artículos que no tienen los 7 dígitos que les corresponden.",
    "7 digitos": "Existen códigos artículos que no tienen los 7 dígitos que les corresponden.",
    "codigo o porcentaje": "Existen artículos que tienen codigo o porcentaje de descuento pero no guardaron rebaja.",
    "No paso validaciones del extractor": "Sin observaciones.",
    "No paso validaciones del procesador": "Sin observaciones.",
}


def map_observacion(text, country):
    """Devuelve una observación válida del desplegable para el país dado."""
    clean = _clean_obs(text)
    options = config.OBSERVACIONES.get(country, [])
    # Coincidencia exacta
    for opt in options:
        if clean == opt or clean == opt.rstrip("."):
            return opt
    # Coincidencia por palabras clave
    if clean:
        for key, mapped in _OBS_KEYS.items():
            if key.lower() in clean.lower():
                return mapped
    return "Sin observaciones."


def normalize(row, origen, obs="", country=None):
    """Normaliza una fila cruda a las columnas de la hoja de cálculo."""
    raw_obs = obs or _pick(row, "Observaciones", "Motivo", "c_MotivoContingencia")
    if country:
        observar = map_observacion(raw_obs, country)
    else:
        observar = _clean_obs(raw_obs)
    data = {
        "Tienda": _pick(row, "Tienda", "STORE", "TDACMV", "c_Sucursal", "NUMTIENDA"),
        "POS/Caja": _pick(row, "Caja", "POS/Caja", "CAJCMV", "c_Caja", "CAJA", "NUMCAJA"),
        "TR EPA": _pick(row, "TR_EPA", "TR EPA", "TRSCMV", "c_Numero", "DOCUMENTUID"),
        "StellarDocID": _pick(row, "StellarDocID", "DocumentUID", "DOCUMENTUID"),
        "Origen": origen,
        "Observaciones": observar,
    }
    codcte = _pick(row, "CODCTE", "Cliente")
    if codcte:
        data["CODCTE"] = codcte
    fecha = _pick(row, "Fecha", "f_Fecha")
    if fecha != "":
        data["Fecha"] = fecha
    motivo = _pick(row, "Motivo Contingencia", "c_MotivoContingencia", "Motivo")
    if motivo != "":
        data["Motivo Contingencia"] = str(motivo)
    cliente = _pick(row, "Cliente", "c_Cliente")
    if cliente != "":
        data["Cliente"] = _clean_obs(cliente)
    return data


# ---------------------------------------------------------------------------
# Conexiones
# ---------------------------------------------------------------------------
def connect_mssql(cfg, database="master"):
    import pyodbc

    port = cfg.get("port", 1433)
    cs = (
        f"DRIVER={config.SQL_SERVER_DRIVER};SERVER={cfg['host']},{port};"
        f"DATABASE={database};UID={cfg['user']};PWD={cfg['pass']};"
        "TrustServerCertificate=yes;Connection Timeout=6;"
    )
    return pyodbc.connect(cs, timeout=6)


def connect_db2(cfg):
    import jaydebeapi

    if not config.JT400_JAR:
        raise RuntimeError("jt400.jar no encontrado (define JT400_JAR o colócalo en ./jt400.jar)")
    url = (
        f"jdbc:as400://{cfg['host']};login timeout=10;"
        "socket timeout=20000;thread used=false;"
    )
    return jaydebeapi.connect(
        "com.ibm.as400.access.AS400JDBCDriver", url, [cfg["user"], cfg["pass"]], config.JT400_JAR
    )


# ---------------------------------------------------------------------------
# Ejecución aislada de cada fuente
# ---------------------------------------------------------------------------
def _run(name, country, fn):
    result = SourceResult(name, country)
    log.info("[%s] Consultando BD: %s...", country, name)
    try:
        rows = fn()
        result.rows = rows or []
        result.ok = True
        log.info("[%s] BD '%s' OK (%d registros)", country, name, len(result.rows))
    except Exception as exc:  # noqa: BLE001 - queremos aislar cualquier fallo de fuente
        result.error = str(exc)[:200]
        log.warning("Fuente '%s' (%s) no disponible: %s", name, country, result.error)
    return result


def _central_stellar_query(cfg, sql_file, days_back, origen, database="VENTASSTORE",
                           country=None, default_obs=""):
    sql = read_sql(sql_file)
    if not sql:
        raise RuntimeError(f"SQL no configurado: {sql_file}")
    sql = _named_to_qmark(sql, [":Fi", ":Ff", ":FechaInicial", ":FechaFinal"])
    from_date, to_date = date_range(days_back)
    conn = connect_mssql(cfg, database=database)
    try:
        rows = _fetch(conn, sql, [from_date, to_date])
    finally:
        conn.close()
    return [normalize(r, origen, obs=default_obs, country=country) for r in rows]


def _ma_pagos_stores(stores, days_back, origen, user=None, password=None,
                     sql_file="MA_PAGOS_pendientes.sql", params=None):
    """Pendientes por imprimir/sellar desde el Stellar de cada tienda (en paralelo)."""
    from concurrent.futures import ThreadPoolExecutor

    sql = read_sql(sql_file)
    if not sql:
        raise RuntimeError(f"SQL no configurado: {sql_file}")

    store_user = user or config.STELLAR_STORE_USER
    store_pass = password or config.STELLAR_STORE_PASS

    def query_store(store_id, host):
        store_cfg = {"host": host, "port": 1433, "user": store_user, "pass": store_pass}
        conn = connect_mssql(store_cfg, database="master")
        try:
            return store_id, _fetch(conn, sql, params)
        finally:
            conn.close()

    collected, errors, ok_stores = [], [], 0
    with ThreadPoolExecutor(max_workers=len(stores) or 1) as pool:
        futures = {pool.submit(query_store, sid, host): sid for sid, host in stores.items()}
        for future in futures:
            store_id = futures[future]
            try:
                sid, rows = future.result()
                ok_stores += 1
                for r in rows:
                    row = normalize(r, f"{origen} tienda {sid}")
                    if not row["Tienda"]:
                        row["Tienda"] = sid
                    collected.append(row)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"t{store_id}:{str(exc)[:60]}")
    # Solo se considera fuente no disponible si NINGUNA tienda respondió.
    if ok_stores == 0 and errors:
        raise RuntimeError("; ".join(errors[:3]))
    if errors:
        log.warning("MA_PAGOS: tiendas sin respuesta: %s", "; ".join(errors))
    return collected


def _as400_anomalies(cfg, days_back):
    """Ejecuta las 5 anomalías AS400 (GT) y normaliza cada una."""
    days = days_back or 5
    files = [
        ("as400_anomalias_1.sql", "AS400: no llegó cliente a MAECEC"),
        ("as400_anomalias_2.sql", "AS400: no llegó a OPVTSC"),
        ("as400_anomalias_3.sql", "AS400: no llegó cliente a CR400"),
        ("as400_anomalias_4.sql", "AS400: estatus en blanco"),
        ("as400_anomalias_5.sql", "AS400: devolución sin detalle"),
    ]
    conn = connect_db2(cfg)
    collected, errors = [], []
    try:
        for filename, origen in files:
            sql = read_sql(filename)
            if not sql:
                continue
            try:
                rows = _fetch(conn, sql, [days])
                collected += [normalize(r, origen, country="GT") for r in rows]
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{filename}:{str(exc)[:60]}")
    finally:
        conn.close()
    if not collected and errors:
        raise RuntimeError("; ".join(errors[:3]))
    return collected


# ---------------------------------------------------------------------------
# Validación por país (ejecución en paralelo)
# ---------------------------------------------------------------------------
def _run_specs(specs):
    """Ejecuta una lista de (name, country, fn) en paralelo preservando el orden."""
    from concurrent.futures import ThreadPoolExecutor

    if not specs:
        return []
    with ThreadPoolExecutor(max_workers=len(specs)) as pool:
        futures = [pool.submit(_run, name, country, fn) for name, country, fn in specs]
        return [f.result() for f in futures]


def _specs_ve(days_back):
    return [
        ("Reporte/Cabtra VE", "VE",
         lambda: _central_stellar_query(config.CENTRAL_STELLAR_VE, "Cabtra VE.sql",
                                        days_back, "Cabtra VE", country="VE")),
        ("Falta en VENTASSTORE/VAD20", "VE",
         lambda: _central_stellar_query(
             config.CENTRAL_STELLAR_VE, "VentaStore-VAD20.sql",
             days_back, "VentaStore/VAD20", country="VE",
             default_obs="Falta en VENTASSTORE pero si se encuentra en VAD20.",
         )),
    ]


def _specs_sv(days_back):
    return [
        ("Reporte/Cabtra SV", "SV",
         lambda: _central_stellar_query(config.CENTRAL_STELLAR_SV, "Cabtra SV.sql",
                                        days_back, "Cabtra SV", country="SV")),
        ("Falta en VENTASSTORE/VAD20", "SV",
         lambda: _central_stellar_query(
             config.CENTRAL_STELLAR_SV, "VentaStore-VAD20.sql",
             days_back, "VentaStore/VAD20", country="SV",
             default_obs="Falta en VENTASSTORE pero si se encuentra en VAD20.",
         )),
        ("Pendientes por sellar (Stellar)", "SV",
         lambda: _ma_pagos_stores(
             config.COUNTRIES["SV"]["stellar_stores"], days_back,
             "MA_PAGOS pendiente",
             user=config.STELLAR_SV_STORE_USER,
             password=config.STELLAR_SV_STORE_PASS,
             sql_file="MA_PAGOS_pendientes_SV.sql",
             params=[config.SV_PENDIENTES_FROM_DATE],
         )),
    ]


def _specs_gt(days_back):
    return [
        ("Reporte/Cabtra GT", "GT",
         lambda: _central_stellar_query(config.CENTRAL_STELLAR_GT, "Cabtra GT.sql",
                                        days_back, "Cabtra GT", country="GT")),
        ("Falta en VENTASSTORE/VAD20", "GT",
         lambda: _central_stellar_query(
             config.CENTRAL_STELLAR_GT, "VentaStore-VAD20.sql",
             days_back, "VentaStore/VAD20", country="GT",
             default_obs="Falta en VENTASSTORE pero si se encuentra en VAD20.",
         )),
        ("Pendientes por imprimir (Stellar)", "GT",
         lambda: _ma_pagos_stores(config.COUNTRIES["GT"]["stellar_stores"], days_back,
                                  "MA_PAGOS pendiente")),
        ("Anomalías AS400", "GT",
         lambda: _as400_anomalies(config.AS400_VE_CENTRAL, days_back)),
    ]


def validate_ve(days_back):
    return _run_specs(_specs_ve(days_back))


def validate_sv(days_back, web_rows=None):
    """SV (Stellar SQL Server): Central Stellar SV + tiendas PRDT02SV/03SV/04SV."""
    return _run_specs(_specs_sv(days_back))


def validate_gt(days_back):
    return _run_specs(_specs_gt(days_back))


def validate_all(days_back, mock=False, sv_web_rows=None, only=None):
    """Devuelve {pais: [SourceResult, ...]} ejecutando todas las fuentes en paralelo."""
    if mock:
        return _mock_results()

    builders = {"VE": _specs_ve, "SV": _specs_sv, "GT": _specs_gt}
    countries = [c for c in ("VE", "SV", "GT") if not only or c in only]
    all_specs = []
    for c in countries:
        all_specs.extend(builders[c](days_back))

    flat_results = _run_specs(all_specs)
    results = {c: [] for c in ("VE", "SV", "GT")}
    for res in flat_results:
        results[res.country].append(res)
    return results


# ---------------------------------------------------------------------------
# Mock (para tests locales end-to-end sin red)
# ---------------------------------------------------------------------------
def _mock_results():
    def src(name, country, rows):
        r = SourceResult(name, country)
        r.ok = True
        r.rows = rows
        return r

    return {
        "VE": [
            src("Reporte/Cabtra VE", "VE", []),
            src("Falta en VENTASSTORE/VAD20", "VE", []),
        ],
        "SV": [
            src("Reporte/Cabtra SV", "SV", []),
            src("Falta en VENTASSTORE/VAD20", "SV", []),
            src("Pendientes por sellar (Stellar)", "SV", [
                normalize({"c_Sucursal": "2", "c_Caja": "21", "c_Numero": "045812",
                           "StellarDocID": "02VEN045812",
                           "f_Fecha": "2026-12-07 00:00:00.000",
                           "c_MotivoContingencia": "Pendiente por sellar",
                           "Cliente": "Cliente: 00000000-0"}, "MA_PAGOS pendiente"),
            ]),
        ],
        "GT": [
            src("Reporte/Cabtra GT", "GT", []),
            src("Falta en VENTASSTORE/VAD20", "GT", []),
            src("Pendientes por imprimir (Stellar)", "GT", [
                normalize({"Tienda": "5", "Caja": "12", "TR_EPA": "009912",
                           "Motivo": "Pendiente de imprimir"}, "MA_PAGOS pendiente"),
            ]),
            src("Anomalías AS400", "GT", [
                normalize({"Tienda": "4", "Caja": "8", "TR_EPA": "001234"},
                          "AS400: estatus en blanco"),
            ]),
        ],
    }


def flatten_rows(results):
    """Aplana {pais: [SourceResult]} a {pais: [filas]}, sin duplicar."""
    flat = {}
    for country, sources in results.items():
        rows = []
        for source in sources:
            rows += source.rows
        flat[country] = rows
    return flat


def source_counts(results):
    """Conteo por país y por nombre de fuente (para el cuerpo del correo)."""
    counts = {}
    for country, sources in results.items():
        counts[country] = {s.name: s.count for s in sources}
    return counts


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    res = validate_all(days_back=5, mock=True)
    for country, sources in res.items():
        for s in sources:
            print(s)
    assert res["GT"][2].count == 1
    print("db_validator OK")
