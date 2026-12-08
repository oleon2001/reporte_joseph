"""
Generación de la hoja de cálculo: replica EXACTAMENTE el diseño y el análisis
de "Detalles de Tr's atrapadas DD-MM-YYYY.xlsx" del equipo de continuidad.

Diseño observado en el archivo de referencia:
  - Sin relleno/bold. Encabezados de sección en columna D combinados D:G.
  - Guatemala:
      A1='StellarDocID'  B1='Observaciones'  B2='Sin observaciones.'
      Secciones en D (merged D:G), cada 4 filas:
        'Sin cliente en VENTAS.MAECEC o Sin documento en VENTAS.OPEVTSC'
        'Sin cliente en CR400'
        'Transacciones con estatus en blanco en sus detalles'
        'Devoluciones sin detalles'
        "TR's Pendientes por imprimir"  (Tienda/POS/TR/Mensaje)
  - Salvador: header A1-D1 centrado; Tienda/POS/TR EPA/Observaciones (desplegable en D).
  - Sin Sello SV: header A1-G1; Sucursal/Caja/Número/StellarDocID/Fecha/Motivo Contingencia/Cliente.
  - Venezuela: header A1-B1; StellarDocID/Observaciones.
  - La columna Observaciones tiene LISTA DESPLEGABLE (data validation) con las
    opciones fijas definidas en config.OBSERVACIONES.
"""
import datetime
import logging
import os

from openpyxl import Workbook
from openpyxl.styles import Alignment
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

import config

log = logging.getLogger(__name__)

_WIDTHS_GT = {"A": 19.13, "B": 77.88, "C": 15.75, "D": 18.75, "G": 14.13}
_WIDTHS_SV = {"A": 9.25, "B": 7.5, "C": 12.25, "D": 66.0}
_WIDTHS_SIN_SELLO_SV = {
    "A": 8.42, "B": 8.42, "C": 11.42, "D": 16.28, "E": 12.42, "F": 103.0, "G": 35.0,
}
_WIDTHS_VE = {"A": 19.13, "B": 106.0, "C": 15.75, "D": 38.13}

_CENTER = Alignment(horizontal="center")


def _num(value):
    """El archivo real guarda Tienda/POS/TR como número (entero si aplica)."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else value
    s = str(value).strip()
    if not s:
        return None
    try:
        f = float(s)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return value


def _fmt_fecha(value):
    """Formatea Fecha al estilo SQL Server del archivo de referencia."""
    if value is None or value == "":
        return ""
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S.") + f"{value.microsecond // 1000:03d}"
    if isinstance(value, datetime.date):
        return f"{value.isoformat()} 00:00:00.000"
    return str(value)


def _apply_widths(ws, widths):
    for col, width in widths.items():
        ws.column_dimensions[col].width = width


def _add_dropdown(ws, options, col_letter, start_row, end_row, list_col=None):
    """Agrega la lista desplegable de Observaciones.

    La lista inline tiene un límite de 255 caracteres, así que las opciones se
    guardan en una hoja oculta "Listas" y la validación apunta a ese rango.
    """
    options = [o.rstrip(",") for o in options if o]
    list_sheet = ws.parent["Listas"] if "Listas" in ws.parent.sheetnames else None
    if list_sheet is None:
        list_sheet = ws.parent.create_sheet("Listas")
        list_sheet.sheet_state = "hidden"
    col_idx = list_sheet.max_column + 1
    col_letter_ref = get_column_letter(col_idx)
    for i, opt in enumerate(options, start=1):
        list_sheet.cell(row=i, column=col_idx, value=opt)
    list_sheet.column_dimensions[col_letter_ref].hidden = True
    ref = f"Listas!${col_letter_ref}$1:${col_letter_ref}${len(options)}"
    dv = DataValidation(type="list", formula1=ref, allow_blank=True, showErrorMessage=True)
    ws.add_data_validation(dv)
    last = max(end_row, start_row)
    dv.add(f"{col_letter}{start_row}:{col_letter}{last}")


def _section(ws, start_row, titulo, headers, data_rows, rows_of_data=2):
    """Escribe una sección en col D (merged D:G), expandiendo si hay más filas."""
    ws.merge_cells(start_row=start_row, start_column=4, end_row=start_row, end_column=7)
    ws.cell(row=start_row, column=4).value = titulo
    hdr_row = start_row + 1
    for i, h in enumerate(headers):
        ws.cell(row=hdr_row, column=4 + i).value = h
    effective_rows = max(rows_of_data, len(data_rows))
    for j in range(effective_rows):
        r = hdr_row + 1 + j
        if j < len(data_rows):
            row_data = data_rows[j]
            for i in range(len(headers)):
                ws.cell(row=r, column=4 + i).value = row_data[i] if i < len(row_data) else None
    return hdr_row + effective_rows + 1


# ---------------------------------------------------------------------------
# Por país
# ---------------------------------------------------------------------------
def _sheet_guatemala(ws, rows):
    def take(origen):
        # Coincidencia por prefijo: los orígenes por tienda llevan sufijo
        # (ej. "MA_PAGOS pendiente tienda 5").
        return [r for r in rows if r["Origen"].startswith(origen)]

    # Bloque Cabtra / VentaStore-VAD20 (A/B) con desplegable en B
    ws["A1"] = "StellarDocID"
    ws["B1"] = "Observaciones"
    cabtra = take("Cabtra GT") + take("VentaStore/VAD20")
    if cabtra:
        for i, r in enumerate(cabtra):
            ws.cell(row=2 + i, column=1).value = r["StellarDocID"]
            ws.cell(row=2 + i, column=2).value = r["Observaciones"]
        _add_dropdown(ws, config.OBSERVACIONES["GT"], "B", 2, 1 + len(cabtra))
    else:
        ws["B2"] = "Sin observaciones."
        _add_dropdown(ws, config.OBSERVACIONES["GT"], "B", 2, 2)

    row = _section(
        ws, 1,
        "Sin cliente en VENTAS.MAECEC o Sin documento en VENTAS.OPEVTSC",
        ["Tienda", "POS", "TR EPA"],
        [[_num(r["Tienda"]), _num(r["POS/Caja"]), _num(r["TR EPA"])]
         for r in take("AS400: no llegó cliente a MAECEC") + take("AS400: no llegó a OPVTSC")],
    )
    row = _section(
        ws, row,
        "Sin cliente en CR400",
        ["Tienda", "POS", "TR EPA", "CODCTE"],
        [[_num(r["Tienda"]), _num(r["POS/Caja"]), _num(r["TR EPA"]), r.get("CODCTE", "")]
         for r in take("AS400: no llegó cliente a CR400")],
    )
    row = _section(
        ws, row,
        "Transacciones con estatus en blanco en sus detalles",
        ["Tienda", "POS", "TR EPA"],
        [[_num(r["Tienda"]), _num(r["POS/Caja"]), _num(r["TR EPA"])]
         for r in take("AS400: estatus en blanco")],
    )
    row = _section(
        ws, row,
        "Devoluciones sin detalles",
        ["Tienda", "POS", "TR EPA"],
        [[_num(r["Tienda"]), _num(r["POS/Caja"]), _num(r["TR EPA"])]
         for r in take("AS400: devolución sin detalle")],
    )
    _section(
        ws, row,
        "TR's Pendientes por imprimir",
        ["Tienda", "POS", "TR", "Mensaje"],
        [[_num(r["Tienda"]), _num(r["POS/Caja"]), _num(r["TR EPA"]), r["Observaciones"]]
         for r in take("MA_PAGOS pendiente")],
    )
    _apply_widths(ws, _WIDTHS_GT)


def _sheet_salvador(ws, rows):
    def take(origen):
        return [r for r in rows if r.get("Origen", "").startswith(origen)]

    headers = ["Tienda", "POS", "TR EPA", "Observaciones"]
    for idx, title in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.alignment = _CENTER

    cabtra = take("Cabtra SV") + take("VentaStore/VAD20")
    if not cabtra:
        # Compatibilidad si llegan filas directas sin Origen que no son pendientes
        cabtra = [
            r for r in rows
            if not r.get("Origen", "").startswith("MA_PAGOS pendiente")
            and (r.get("Tienda") or r.get("TR EPA") or r.get("StellarDocID"))
        ]
    for i, r in enumerate(cabtra, start=2):
        ws.cell(row=i, column=1, value=_num(r.get("Tienda")))
        ws.cell(row=i, column=2, value=_num(r.get("POS/Caja")))
        ws.cell(row=i, column=3, value=_num(r.get("TR EPA")))
        ws.cell(row=i, column=4, value=r.get("Observaciones", ""))

    last = max(4, 1 + len(cabtra))
    _add_dropdown(ws, config.OBSERVACIONES["SV"], "D", 2, last)
    _apply_widths(ws, _WIDTHS_SV)


def _sheet_sin_sello_sv(ws, rows):
    headers = [
        "Sucursal", "Caja", "Número", "StellarDocID",
        "Fecha", "Motivo Contingencia", "Cliente",
    ]
    for idx, title in enumerate(headers, start=1):
        ws.cell(row=1, column=idx, value=title)

    pendientes = [r for r in rows if r.get("Origen", "").startswith("MA_PAGOS pendiente")]
    pendientes.sort(key=lambda r: (
        _num(r.get("Tienda")) if isinstance(_num(r.get("Tienda")), (int, float)) else 0,
        _fmt_fecha(r.get("Fecha")),
    ))
    for i, r in enumerate(pendientes, start=2):
        ws.cell(row=i, column=1, value=_num(r.get("Tienda")))
        ws.cell(row=i, column=2, value=_num(r.get("POS/Caja")))
        ws.cell(row=i, column=3, value=_num(r.get("TR EPA")))
        ws.cell(row=i, column=4, value=r.get("StellarDocID", ""))
        ws.cell(row=i, column=5, value=_fmt_fecha(r.get("Fecha")))
        ws.cell(row=i, column=6, value=r.get("Motivo Contingencia") or r.get("Observaciones", ""))
        ws.cell(row=i, column=7, value=r.get("Cliente", ""))

    _apply_widths(ws, _WIDTHS_SIN_SELLO_SV)


def _sheet_venezuela(ws, rows):
    ws["A1"] = "StellarDocID"
    ws["B1"] = "Observaciones"
    for r, item in enumerate(rows, start=2):
        ws.cell(row=r, column=1).value = item["StellarDocID"]
        ws.cell(row=r, column=2).value = item["Observaciones"]
    last = max(2, 1 + len(rows))
    _add_dropdown(ws, config.OBSERVACIONES["VE"], "B", 2, last)
    _apply_widths(ws, _WIDTHS_VE)


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
def build_workbook(rows_by_country, out_dir, date_str):
    os.makedirs(out_dir, exist_ok=True)
    wb = Workbook()
    wb.remove(wb.worksheets[0])
    builders = {"GT": _sheet_guatemala, "SV": _sheet_salvador, "VE": _sheet_venezuela}
    for country in config.SHEET_ORDER:
        meta = config.COUNTRIES[country]
        ws = wb.create_sheet(meta["sheet"])
        builders[country](ws, rows_by_country.get(country, []))
        if country == "SV":
            ws_sin_sello = wb.create_sheet("Sin Sello SV")
            _sheet_sin_sello_sv(ws_sin_sello, rows_by_country.get("SV", []))
    path = os.path.join(out_dir, f"Detalles de Tr's atrapadas {date_str}.xlsx")
    wb.active = 0  # la primera pestaña de datos queda activa
    wb.save(path)
    log.info("Hoja de cálculo generada: %s", path)
    return path


if __name__ == "__main__":
    import tempfile

    sample = {"GT": [
                  {"Tienda": "3", "POS/Caja": "52", "TR EPA": "52023419",
                   "StellarDocID": "03VEN52023419", "Origen": "VentaStore/VAD20",
                   "Observaciones": "Falta en VENTASSTORE pero si se encuentra en VAD20."},
                  {"Tienda": "3", "POS/Caja": "51", "TR EPA": "1001",
                   "StellarDocID": "", "Origen": "AS400: no llegó cliente a MAECEC", "Observaciones": ""},
                  {"Tienda": "3", "POS/Caja": "52", "TR EPA": "1002",
                   "StellarDocID": "", "Origen": "AS400: no llegó cliente a MAECEC", "Observaciones": ""},
                  {"Tienda": "3", "POS/Caja": "53", "TR EPA": "1003",
                   "StellarDocID": "", "Origen": "AS400: no llegó cliente a MAECEC", "Observaciones": ""},
                  {"Tienda": "4", "POS/Caja": "10", "TR EPA": "2001", "CODCTE": "1234567-8",
                   "StellarDocID": "", "Origen": "AS400: no llegó cliente a CR400", "Observaciones": ""},
                  {"Tienda": "3", "POS/Caja": "52", "TR EPA": "52023419",
                   "StellarDocID": "X", "Origen": "MA_PAGOS pendiente",
                   "Observaciones": "FAIL - 82-ERROR"},
              ],
              "SV": [
                  {"Tienda": "2", "POS/Caja": "75", "TR EPA": "75002827",
                   "StellarDocID": "02DEV75002827", "Origen": "MA_PAGOS pendiente tienda 2",
                   "Fecha": "2026-11-30 00:00:00.000",
                   "Motivo Contingencia": "97 - SOSPECHA DE ERROR",
                   "Cliente": "Cliente: 0614-211221-109-9",
                   "Observaciones": "97 - SOSPECHA DE ERROR"},
              ],
              "VE": [{"StellarDocID": "16DEV41012504",
                      "Observaciones": "Falta en VENTASSTORE pero si se encuentra en VAD20."}]}
    with tempfile.TemporaryDirectory() as tmp:
        out = build_workbook(sample, tmp, "01-01-2026")
        from openpyxl import load_workbook

        wb = load_workbook(out)
        data_sheets = [s for s in wb.sheetnames if s != "Listas"]
        assert data_sheets == ["Guatemala", "Salvador", "Sin Sello SV", "Venezuela"], wb.sheetnames
        assert "Listas" in wb.sheetnames and wb["Listas"].sheet_state == "hidden"
        g = wb["Guatemala"]
        assert g["A1"].value == "StellarDocID" and g["B1"].value == "Observaciones"
        assert g["A2"].value == "03VEN52023419"
        assert g["B2"].value == "Falta en VENTASSTORE pero si se encuentra en VAD20."
        assert g["D1"].value.startswith("Sin cliente en VENTAS.MAECEC")
        assert g["F5"].value == 1003  # 3ra fila no truncada
        assert g["D6"].value == "Sin cliente en CR400"
        assert g["G8"].value == "1234567-8"  # CODCTE preservado
        assert g["D18"].value == "TR's Pendientes por imprimir"
        assert len(g.data_validations.dataValidation) >= 1
        s = wb["Salvador"]
        assert [s.cell(1, c).value for c in range(1, 5)] == ["Tienda", "POS", "TR EPA", "Observaciones"]
        assert len(s.data_validations.dataValidation) >= 1
        ss = wb["Sin Sello SV"]
        assert [ss.cell(1, c).value for c in range(1, 8)] == [
            "Sucursal", "Caja", "Número", "StellarDocID", "Fecha", "Motivo Contingencia", "Cliente"
        ]
        assert ss["A2"].value == 2 and ss["B2"].value == 75 and ss["C2"].value == 75002827
        assert ss["D2"].value == "02DEV75002827"
        assert ss["E2"].value == "2026-11-30 00:00:00.000"
        assert ss["F2"].value == "97 - SOSPECHA DE ERROR"
        assert ss["G2"].value == "Cliente: 0614-211221-109-9"
        v = wb["Venezuela"]
        assert v["A1"].value == "StellarDocID"
        assert len(v.data_validations.dataValidation) >= 1
    print("excel_builder OK")
