"""
Extracción web (Playwright headless async + API en paralelo) de:

  1. Reporte Web (BIRT) -> 1 PDF por país + métrica "Total Trx no actualizadas".
  2. Monitor           -> 1 PDF por país (escala 60%) + total de diferencias.

Optimizaciones de rendimiento:
  - API del Monitor: 1 solo login + consultas concurrentes para todos los países.
  - Playwright: 1 solo Chromium headless con pestañas paralelas (Reporte Web y
    Monitor PDF de VE, SV y GT simultáneamente) y esperas basadas en DOM en
    lugar de pausas fijas largas.
"""
import asyncio
import datetime
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor

import config

log = logging.getLogger(__name__)


class WebResult:
    def __init__(self, country):
        self.country = country
        self.report_pdf = None
        self.monitor_pdf = None
        self.report_total = 0
        self.report_rows = []
        self.monitor_total = 0
        self.monitor_rows = []
        self.error = ""

    def __repr__(self):
        return (f"<{self.country} web={self.report_total} monitor={self.monitor_total} "
                f"err={bool(self.error)}>")


def _to_int(value):
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.sub(r"[^\d]", "", str(value))
    return int(digits) if digits else 0


async def _all_text(page):
    chunks = []
    for frame in page.frames:
        try:
            chunks.append(await frame.inner_text("body"))
        except Exception:  # noqa: BLE001
            pass
    return "\n".join(chunks)


async def _param_frame(page, timeout=30000):
    """Espera a que el frame de parámetros del Reporte Web esté visible."""
    deadline = datetime.datetime.now() + datetime.timedelta(milliseconds=timeout)
    while datetime.datetime.now() < deadline:
        for frame in page.frames:
            try:
                loc = frame.locator(config.SELECTORS["report_server"])
                if await loc.count() and await loc.first.is_visible():
                    return frame
            except Exception:  # noqa: BLE001
                continue
        await page.wait_for_timeout(250)
    raise RuntimeError("No se encontró el frame de parámetros del Reporte Web")


async def _extract_report_rows(page):
    """Extrae las filas de la tabla de resultados del Reporte Web.

    Columnas reales: Tienda | Caja | Transacción Inicial | Transacción Final |
    Cantidad Trx | Transacciones Faltantes. La TR EPA es "Transacción Inicial".
    """
    rows = []
    for frame in page.frames:
        try:
            tables = frame.locator("table")
            t_count = await tables.count()
            for t in range(t_count):
                table = tables.nth(t)
                trs = await table.locator("tr").all()
                header_idx = None
                for i, tr in enumerate(trs):
                    cell_els = await tr.locator("td,th").all()
                    cells = [(await c.inner_text()).strip() for c in cell_els]
                    joined = " ".join(cells)
                    if "Tienda" in joined and "Caja" in joined and "Transacci" in joined:
                        header_idx = i
                        break
                if header_idx is None:
                    continue
                for tr in trs[header_idx + 1:]:
                    cell_els = await tr.locator("td").all()
                    cells = [(await c.inner_text()).strip() for c in cell_els]
                    nums = [c for c in cells if re.fullmatch(r"\d{1,9}", c)]
                    if len(nums) < 3:
                        continue
                    tienda, caja, tr_epa = nums[0], nums[1], nums[2]
                    if len(tienda) > 3 or len(caja) > 3 or not (3 <= len(tr_epa) <= 8):
                        continue
                    if re.fullmatch(r"20\d{2}", tr_epa) and len(caja) <= 2 and len(tienda) <= 2:
                        continue
                    rows.append({"Tienda": tienda, "POS/Caja": caja, "TR EPA": tr_epa})
        except Exception:  # noqa: BLE001
            continue
    seen, unique = set(), []
    for r in rows:
        key = (r["Tienda"], r["POS/Caja"], r["TR EPA"])
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


async def _dump_inspect(page, name, out_dir):
    try:
        os.makedirs(out_dir, exist_ok=True)
        html = await page.content()
        with open(os.path.join(out_dir, f"inspect_{name}.html"), "w", encoding="utf-8") as fh:
            fh.write(html)
        await page.screenshot(path=os.path.join(out_dir, f"inspect_{name}.png"), full_page=True)
    except Exception as exc:  # noqa: BLE001
        log.warning("No se pudo volcar inspect %s: %s", name, exc)


# ---------------------------------------------------------------------------
# Reporte Web (BIRT)
# ---------------------------------------------------------------------------
async def _extract_report(browser, country, result, days_back, out_dir, inspect):
    meta = config.COUNTRIES[country]
    sel = config.SELECTORS
    today = datetime.date.today()
    from_date = today - datetime.timedelta(days=days_back)

    # Contexto aislado por país: BIRT guarda el estado del reporte en JSESSIONID.
    context = await browser.new_context(accept_downloads=True)
    page = await context.new_page()
    try:
        await page.goto(config.REPORT_WEB_URL, wait_until="domcontentloaded", timeout=60000)
        frame = await _param_frame(page)

        await frame.select_option(sel["report_server"], config.REPORT_SERVER_VALUES[country])
        await frame.fill(sel["report_date_from"], from_date.strftime(config.REPORT_DATE_FORMAT))
        await frame.fill(sel["report_date_to"], today.strftime(config.REPORT_DATE_FORMAT))
        await frame.locator(sel["report_ok"]).first.click(timeout=10000)

        # Esperar dinámicamente a que aparezca el total y se habilite Exportar (máx 30s).
        match = None
        export_btn = frame.locator(sel["report_export"])
        deadline = datetime.datetime.now() + datetime.timedelta(seconds=30)
        while datetime.datetime.now() < deadline:
            text = await _all_text(page)
            match = re.search(sel["report_metric_re"], text, re.IGNORECASE)
            if match and await export_btn.count() and await export_btn.is_enabled():
                break
            await page.wait_for_timeout(400)
        await page.wait_for_timeout(300)

        if inspect:
            await _dump_inspect(page, f"report_{country}", out_dir)

        if not match:
            match = re.search(sel["report_metric_re"], await _all_text(page), re.IGNORECASE)
        result.report_total = _to_int(match.group(1)) if match else 0
        result.report_rows = await _extract_report_rows(page)

        # Exportar a PDF (diálogo "Export report" -> formato PDF -> OK -> descarga).
        path = os.path.join(out_dir, f"Reporte Web {meta['name']}.pdf")
        await export_btn.click(timeout=15000)
        await frame.locator(sel["report_export_format"]).wait_for(state="visible", timeout=10000)
        await frame.select_option(sel["report_export_format"], label="PDF")
        async with page.expect_download(timeout=60000) as download_info:
            await frame.locator(sel["report_ok"]).last.click(timeout=10000)
        download = await download_info.value
        await download.save_as(path)
        result.report_pdf = path
    finally:
        await context.close()


# ---------------------------------------------------------------------------
# Monitor (API REST en paralelo + PDF)
# ---------------------------------------------------------------------------
_MONITOR_ENDPOINTS = (
    ("pos", "transaction-stellar-front-count"),
    ("cr400", "transaction-cr400-front-count"),
    ("legacy", "transaction-AS400-central-count"),
    ("ventas", "transaction-ventas-front-count"),
    ("pos_central", "transaction-stellar-central-count"),
)


def _monitor_api_all(countries, from_date, to_date, apagadas_map):
    """Consulta la API REST del Monitor para todos los países con 1 solo login y en paralelo."""
    import requests
    from requests.adapters import HTTPAdapter

    base = config.MONITOR_API_URL
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=20, pool_maxsize=20)
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    login = session.post(
        f"{base}/v1/auth/login",
        json={"username": config.MONITOR_API_USER, "password": config.MONITOR_API_PASS},
        timeout=20,
    )
    login.raise_for_status()
    token = login.json().get("token")
    headers = {"Authorization": token}
    params = {"startDate": from_date, "endDate": to_date, "page": 1, "limit": 200}

    def fetch_one(country, key, path):
        cc = country.lower()
        resp = session.get(f"{base}/v1/transactions/{path}/{cc}", params=params,
                           headers=headers, timeout=45)
        resp.raise_for_status()
        flat = []
        for item in resp.json().get("results", []):
            flat += item if isinstance(item, list) else [item]
        return country, key, {str(x.get("store")): _to_int(x.get("count")) for x in flat if x.get("store")}

    data = {c: {} for c in countries}
    errors = {}
    with ThreadPoolExecutor(max_workers=max(1, len(countries) * len(_MONITOR_ENDPOINTS))) as pool:
        futs = [
            pool.submit(fetch_one, c, key, path)
            for c in countries
            for key, path in _MONITOR_ENDPOINTS
        ]
        for fut in futs:
            try:
                c, key, mapping = fut.result()
                data[c][key] = mapping
            except Exception as exc:  # noqa: BLE001
                errors.setdefault("global", str(exc)[:120])

    out = {}
    for c in countries:
        c_data = data[c]
        if len(c_data) < len(_MONITOR_ENDPOINTS):
            out[c] = (None, [], errors.get("global", "Error parcial en API Monitor"))
            continue
        pos = c_data["pos"]
        cr400 = c_data["cr400"]
        legacy = c_data["legacy"]
        ventas = c_data["ventas"]
        pos_central = c_data["pos_central"]
        apagadas = set((apagadas_map or {}).get(c, []))
        stores = set(pos) | set(legacy) | set(ventas)
        rows, total = [], 0
        for store in sorted(stores, key=lambda s: int(s) if s.isdigit() else s):
            if store in apagadas:
                continue
            fuentes = [legacy.get(store, 0), ventas.get(store, 0)]
            base_val = pos.get(store, 0)
            diff = max(abs(base_val - f) for f in fuentes)
            total += diff
            rows.append({
                "tienda": store, "diff": diff, "pos": base_val,
                "legacy": legacy.get(store, 0), "ventas": ventas.get(store, 0),
                "cr400": cr400.get(store, 0), "stellar_central": pos_central.get(store, 0),
            })
        out[c] = (total, rows, "")
    return out


async def _monitor_pdf(context, country, result, out_dir, inspect):
    meta = config.COUNTRIES[country]
    sel = config.SELECTORS
    today = datetime.date.today()
    date_from = (today - datetime.timedelta(days=1)).strftime(config.MONITOR_DATE_FORMAT)
    date_to = today.strftime(config.MONITOR_DATE_FORMAT)

    page = await context.new_page()
    try:
        await page.goto(config.MONITOR_BASE_URL + meta["monitor_path"],
                        wait_until="domcontentloaded", timeout=60000)
        dates = page.locator(sel["monitor_date_from"])
        try:
            await dates.first.wait_for(state="visible", timeout=20000)
        except Exception:  # noqa: BLE001
            await page.wait_for_timeout(3000)
        await page.wait_for_timeout(500)

        if await dates.count() >= 2:
            await dates.nth(0).fill(date_from)
            await dates.nth(1).fill(date_to)
        refresh_btn = page.locator(sel["monitor_refresh"])
        if await refresh_btn.count():
            await refresh_btn.first.click()
            try:
                await page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:  # noqa: BLE001
                pass
            await page.wait_for_timeout(1500)

        if meta["has_store_pagination"]:
            await _paginate_down(page, sel["monitor_down"])

        if inspect:
            await _dump_inspect(page, f"monitor_{country}", out_dir)

        path = os.path.join(out_dir, f"Monitor {meta['name']}.pdf")
        await page.pdf(path=path, print_background=True, scale=config.MONITOR_PDF_SCALE)
        result.monitor_pdf = path
    finally:
        await page.close()


async def _paginate_down(page, down_selector, max_pages=12):
    """Pulsa la flecha hacia abajo esperando a que cambie el contenido (best-effort)."""
    for _ in range(max_pages):
        if not await page.locator(down_selector).count():
            return
        before = await page.content()
        try:
            await page.locator(down_selector).last.click(timeout=5000)
        except Exception:  # noqa: BLE001
            return
        await page.wait_for_timeout(600)
        try:
            await page.wait_for_function("prev => document.body.innerHTML !== prev",
                                         arg=before, timeout=2500)
        except Exception:  # noqa: BLE001
            return


# ---------------------------------------------------------------------------
# API principal
# ---------------------------------------------------------------------------
async def _launch_browser(p):
    """Lanza Chromium headless; si falta el binario de Playwright usa el del sistema."""
    import shutil

    args = ["--no-sandbox", "--disable-dev-shm-usage"]
    try:
        return await p.chromium.launch(headless=True, args=args)
    except Exception:  # noqa: BLE001
        for exe in ("chromium", "chromium-browser", "google-chrome"):
            path = shutil.which(exe)
            if path:
                log.info("Usando navegador del sistema: %s", path)
                return await p.chromium.launch(headless=True, executable_path=path, args=args)
        raise


async def _extract_playwright_all(results, days_back, out_dir, inspect):
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        log.info("Iniciando navegador Playwright (Chromium headless)...")
        browser = await _launch_browser(p)
        context = await browser.new_context(accept_downloads=True)
        try:
            async def run_report(country, result):
                log.info("[%s] Extrayendo Reporte Web (BIRT)...", country)
                try:
                    await _extract_report(browser, country, result, days_back, out_dir, inspect)
                    log.info("[%s] Reporte Web OK (total: %s, filas: %s)",
                             country, result.report_total, len(result.report_rows))
                except Exception as exc:  # noqa: BLE001
                    result.error += f"Reporte Web: {str(exc)[:150]}"
                    log.warning("[%s] Reporte Web falló: %s", country, exc)

            async def run_monitor_pdf(country, result):
                log.info("[%s] Generando PDF del Monitor...", country)
                try:
                    await _monitor_pdf(context, country, result, out_dir, inspect)
                    log.info("[%s] PDF Monitor OK", country)
                except Exception as exc:  # noqa: BLE001
                    result.error += f" | PDF Monitor: {str(exc)[:100]}"
                    log.warning("[%s] PDF Monitor falló: %s", country, exc)

            tasks = []
            for country, result in results.items():
                tasks.append(run_report(country, result))
                tasks.append(run_monitor_pdf(country, result))
            await asyncio.gather(*tasks)
        finally:
            await browser.close()


def extract_all(days_back, out_dir, mock=False, inspect=False, apagadas=None, only=None):
    countries = list(config.COUNTRIES)
    if only:
        countries = [c for c in countries if c in only]
    results = {c: WebResult(c) for c in countries}

    if mock:
        _fill_mock(results, out_dir)
        return results

    today = datetime.date.today()
    monitor_from = (today - datetime.timedelta(days=1)).isoformat()
    monitor_to = today.isoformat()

    # Lanzar la API del Monitor en paralelo con Playwright (6 pestañas concurrentes).
    with ThreadPoolExecutor(max_workers=1) as pool:
        api_future = pool.submit(_monitor_api_all, countries, monitor_from, monitor_to, apagadas)
        asyncio.run(_extract_playwright_all(results, days_back, out_dir, inspect))
        try:
            api_data = api_future.result()
            for country, (total, rows, err) in api_data.items():
                if err:
                    results[country].error += f" | API Monitor: {err}"
                    log.warning("[%s] API Monitor falló: %s", country, err)
                else:
                    results[country].monitor_total = total
                    results[country].monitor_rows = rows
                    log.info("[%s] API Monitor OK (diferencias: %s)", country, total)
        except Exception as exc:  # noqa: BLE001
            for country in countries:
                results[country].error += f" | API Monitor: {str(exc)[:120]}"
            log.warning("API Monitor falló: %s", exc)

    return results


def _fill_mock(results, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    for country, result in results.items():
        meta = config.COUNTRIES[country]
        for label, attr in (("Reporte Web", "report_pdf"), ("Monitor", "monitor_pdf")):
            path = os.path.join(out_dir, f"{label} {meta['name']}.pdf")
            with open(path, "wb") as fh:
                fh.write(b"%PDF-1.4\n% mock\n")
            setattr(result, attr, path)
        result.report_total = 0
        result.monitor_total = 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        res = extract_all(5, tmp, mock=True)
        assert set(res) == {"VE", "SV", "GT"}
        assert all(r.report_pdf and r.monitor_pdf for r in res.values())
    print("web_extractor OK")
