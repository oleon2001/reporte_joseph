-- Pendientes por sellar (tiendas Stellar SV: PRDT02SV, PRDT03SV, PRDT04SV).
-- Parámetro: ? = fecha desde (yyyy-mm-dd, por defecto 2026-11-01).
SELECT
    c_Sucursal,
    c_Caja,
    c_Numero,
    c_Sucursal + c_Concepto + c_Numero AS StellarDocID,
    f_Fecha,
    c_MotivoContingencia,
    'Cliente: ' + c_Cliente AS Cliente
FROM vad20.dbo.MA_PAGOS mp
WHERE bs_Impresa <> 1
  AND CONVERT(date, f_Fecha) >= ?
ORDER BY f_Fecha
