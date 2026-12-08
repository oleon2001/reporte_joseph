-- Cabtra SV (Central Stellar SV - SQL Server RDS)
-- Parámetros: :Fi = fecha desde (yyyy-mm-dd), :Ff = fecha hasta (yyyy-mm-dd).

WITH FilteredTickets AS (
    SELECT *
    FROM VENTASSTORE.dbo.TICKET t
    where convert(date, t.DDATE) BETWEEN :Fi and :Ff and t.OdooID not in (1,2)
),
MediaChangeAgg AS (
    SELECT StellarDocID, SUM(n_Monto) AS VUELTO
    FROM VENTASSTORE.dbo.MEDIA_CHANGE
    WHERE StellarDocID IN (SELECT StellarDocID FROM FilteredTickets)
    GROUP BY StellarDocID
),
DonacionesAgg AS (
    SELECT 
        a.StellarDocID,
        SUM(md.n_Total) AS DONACION,
        COUNT(1) AS REG_DET_DON
    FROM FilteredTickets a
    INNER JOIN VENTASSTORE.dbo.MA_DONACIONES md 
        ON md.c_Numero_Rel = RIGHT(a.StellarDocID, 8)
        AND a.STORE = md.c_Sucursal
    INNER JOIN VENTASSTORE.dbo.MA_DONACIONES_DETPAG mdd 
        ON md.c_Documento = mdd.c_Documento 
        AND md.c_Caja = mdd.c_Caja 
        AND md.c_Sucursal = mdd.c_Localidad
    WHERE (a.REGTYPE = '1' AND md.c_Concepto = 'DON')
       OR (a.REGTYPE = '5' AND md.c_Concepto = 'DEV')
    GROUP BY a.StellarDocID
),
DetalleConMaestro AS (
    SELECT 
        d.StellarDocID,
        d.CodPrincipal,
        d.PluDefaultCode,
        d.TYPMOV,
        d.QTY,
        d.PRICE,
        d.TOTBAS1,
        d.TAX1,
        d.NO_TAX_AMT,
        d.TOTDISCOUNT,
        d.TOTPRICE,
        d.DISCOUNT_RATE,
        d.IndiceTipoDcto,
        d.TAX_1_RATE,
        d.n_Imp_Percibido,
        c.REGTYPE,
        CASE WHEN mc.c_Codigo IS NULL THEN 1 ELSE 0 END AS missing_product_flag
    FROM VENTASSTORE.dbo.TICKET_DETAIL d
    INNER JOIN VENTASSTORE.dbo.TICKET c ON c.StellarDocID = d.StellarDocID
    LEFT JOIN VAD10.dbo.MA_CODIGOS mc 
        ON mc.c_CodNasa = d.CodPrincipal COLLATE Modern_Spanish_CI_AS
        AND mc.c_Codigo = d.PluDefaultCode COLLATE Modern_Spanish_CI_AS
    LEFT JOIN VAD10.dbo.MA_PRODUCTOS mp 
        ON mp.c_Codigo = mc.c_CodNasa COLLATE Modern_Spanish_CI_AS
    WHERE d.StellarDocID IN (SELECT StellarDocID FROM FilteredTickets)
),
DetalleAgg AS (
    SELECT 
        d.StellarDocID,
        COUNT(1) AS REG_DET,
        SUM(CASE WHEN TRY_CAST(d.QTY AS DECIMAL(13,4)) != 0 THEN 1 ELSE 0 END) AS REG_DET_CONDITION_QTY,
        SUM((CASE WHEN d.TYPMOV = '05' AND d.REGTYPE IN ('1','5') THEN -1 ELSE 1 END) 
            * (TRY_CAST(d.QTY AS DECIMAL(13,4)) * d.PRICE)) AS TOTAL_PVP_BRUTO,
        SUM(d.TOTBAS1) AS TOTAL_BASE_1,
        SUM(d.TAX1) AS TOTAL_IMPUESTO_1,
        SUM(d.NO_TAX_AMT) AS NO_TAX_AMT,
        SUM(d.TOTDISCOUNT) AS TOTAL_REBAJA,
        SUM(d.TOTPRICE) AS TOTAL_ARTICULO,
        SUM(ISNULL(d.n_Imp_Percibido, 0)) AS TOTAL_PERCEPCION,
        STRING_AGG(CASE WHEN (d.TOTDISCOUNT != 0 OR d.DISCOUNT_RATE != 0) AND d.IndiceTipoDcto = '0' 
                    THEN d.CodPrincipal END, ', ') AS error_descart_codes,
        STRING_AGG(CASE WHEN (d.TOTDISCOUNT = 0 AND d.DISCOUNT_RATE = 0) AND d.IndiceTipoDcto != '0' 
                    THEN d.CodPrincipal END, ', ') AS error_redescart_codes,
        STRING_AGG(CASE WHEN LEN(d.PluDefaultCode) != 7 THEN d.CodPrincipal END, ', ') AS leng_codart_codes,
        STRING_AGG(CASE WHEN d.TAX_1_RATE > 0 AND ABS(d.TAX1 - d.TOTBAS1 * d.TAX_1_RATE / 100.0) >= 0.01 
                    THEN d.CodPrincipal END, ', ') AS error_taxrate_codes,
        STRING_AGG(CASE WHEN d.DISCOUNT_RATE > 0 
                         AND ABS(ABS(d.TOTDISCOUNT) - ABS(TRY_CAST(d.QTY AS DECIMAL(13,4)) * d.PRICE * d.DISCOUNT_RATE / 100.0)) >= 0.01 
                    THEN d.CodPrincipal END, ', ') AS discount_violation_list,
        STRING_AGG(CASE WHEN ABS(ABS((CASE WHEN d.TYPMOV = '05' AND d.REGTYPE IN ('1','5') THEN -1 ELSE 1 END) 
                                  * TRY_CAST(d.QTY AS DECIMAL(13,4)) * d.PRICE) 
                              - (ABS(d.TOTBAS1) + ABS(d.NO_TAX_AMT) + ABS(d.TOTDISCOUNT))) >= 0.01 
                    THEN d.CodPrincipal END, ', ') AS base_violation_list,
        STRING_AGG(CASE WHEN ABS(ABS(d.TOTPRICE) - (ABS(d.TOTBAS1) + ABS(d.NO_TAX_AMT) + ABS(d.TAX1) + ABS(ISNULL(d.n_Imp_Percibido,0)))) >= 0.01 
                    THEN d.CodPrincipal END, ', ') AS totprice_violation_codes,
        STRING_AGG(d.CodPrincipal, ', ') AS all_codprincipal,
        STRING_AGG(CASE WHEN d.missing_product_flag = 1 
                    THEN CONCAT(d.CodPrincipal, '/', d.PluDefaultCode) END, ', ') AS missing_product_codes
    FROM DetalleConMaestro d
    GROUP BY d.StellarDocID
),
DescuentosDuplicados AS (
    SELECT StellarDocID,
           SUM(cnt) AS reg_frequency,
           MIN(CodPrincipal) AS F1_CODIGO, 
           MAX(CodPrincipal) AS F2_CODIGO
    FROM (
        SELECT d.StellarDocID, d.CodPrincipal, d.IndiceTipoDcto, COUNT(*) AS cnt 
        FROM VENTASSTORE.dbo.TICKET_DETAIL d
        WHERE d.StellarDocID IN (SELECT StellarDocID FROM FilteredTickets)
        GROUP BY d.StellarDocID, d.CodPrincipal, d.IndiceTipoDcto 
        HAVING COUNT(*) > 1
    ) dup
    GROUP BY StellarDocID
),
PagosAgg AS (
    SELECT StellarDocID,
           SUM(MEDIAAMOUNT) AS total_pago_tr,
           SUM(CASE WHEN ISNUMERIC(MEDIACOD) = 0 THEN 1 ELSE 0 END) AS fdp_desc,
           STRING_AGG(CASE WHEN ISNUMERIC(MEDIACOD) = 0 THEN MEDIACOD END, ', ') AS fdp_desc_codes
    FROM VENTASSTORE.dbo.MEDIA_PAY
    WHERE StellarDocID IN (SELECT StellarDocID FROM FilteredTickets)
    GROUP BY StellarDocID
),
MediaPayPercAgg AS (
    SELECT StellarDocID,
           SUM(ISNULL(n_Imp_Percibido, 0)) AS TOTAL_PERC_PAY
    FROM VENTASSTORE.dbo.MEDIA_PAY
    WHERE StellarDocID IN (SELECT StellarDocID FROM FilteredTickets)
    GROUP BY StellarDocID
),
FdpMissingAgg AS (
    SELECT 
        StellarDocID,
        STRING_AGG(MEDIACOD, ', ') AS fdp_missing_codes
    FROM (
        SELECT DISTINCT 
            mp.StellarDocID,
            LTRIM(RTRIM(mp.MEDIACOD)) AS MEDIACOD
        FROM VENTASSTORE.dbo.MEDIA_PAY mp
        WHERE mp.StellarDocID IN (SELECT StellarDocID FROM FilteredTickets)
          AND mp.MEDIACOD IS NOT NULL
          AND LTRIM(RTRIM(mp.MEDIACOD)) <> ''
          AND NOT EXISTS (
              SELECT 1 
              FROM DATACONVERTION.dbo.payment_method_type pmt
              WHERE pmt.code_st = LTRIM(RTRIM(mp.MEDIACOD))
          )
    ) d
    GROUP BY StellarDocID
),
CustomerClassification AS (
    SELECT DISTINCT
        x.CUSTOMERID,
        COALESCE(mc1.bs_contribuyente, mc2.bs_contribuyente) AS bs_contribuyente
    FROM FilteredTickets x
    LEFT JOIN VAD10.dbo.MA_CLIENTES mc1
        ON mc1.c_CODCLIENTE = x.CUSTOMERID COLLATE Modern_Spanish_CI_AS
    LEFT JOIN VAD10.dbo.MA_CLIENTES mc2
        ON mc2.c_NIT = x.CUSTOMERID COLLATE Modern_Spanish_CI_AS
        AND mc1.c_CODCLIENTE IS NULL
),
tr_cab AS (
    SELECT
        ROW_NUMBER() OVER (ORDER BY x.DDATE, x.TTIME) AS Orden_Transaccion,
        x.STORE AS Tienda,
        x.POS AS Caja,
        x.TICKET AS Numero_ticket,
        SUBSTRING(x.DocumentUID, 5, 6) AS TR_EPA,
        CASE WHEN x.REGTYPE = '5' AND x.TipoNotaCredito = 1 AND LEN(x.Documento_Relacion) > 13 THEN 'LEGADO'
             WHEN x.REGTYPE = '1' THEN ' '
             ELSE 'STELLAR' END AS ORIGEN_DEVOLUCION,
        x.StellarDocID,
        x.CASHIER AS cajero,
        x.FISCALTICKETNUMBER AS Numero_autorizacion,
        x.CUSTOMERID AS Cliente,
        CONVERT(DATE, x.DDATE) AS fecha,
        CASE
            WHEN x.REGTYPE = '1' THEN 'VENTA'
            WHEN x.REGTYPE = '5' AND x.TipoNotaCredito = 1 THEN 'DEVOLUCION'
            WHEN x.REGTYPE = '5' AND x.TipoNotaCredito = 2 THEN 'ANULACION'
            ELSE 'Desconocido'
        END AS TIPO_TRANSACCION,
        CONCAT('"', FORMAT(x.TICKETAMOUNT, '0.################'), '"') AS Total_transaccion,
        CONCAT('"', FORMAT(ISNULL(mc.VUELTO, 0), '0.################'), '"') AS VUELTO,
        CONCAT('"', FORMAT(ISNULL(don.DONACION, 0), '0.################'), '"') AS DONACION,
        CONCAT('"', FORMAT(ISNULL(x.n_Imp_Percibido, 0), '0.################'), '"') AS percepcion,
        CONCAT('"', FORMAT(ISNULL(pay.total_pago_tr, 0), '0.################'), '"') AS TOTAL_PAGOS,
        CASE x.OdooID WHEN 0 THEN 'Pendiente' WHEN 1 THEN 'Enviada' WHEN 2 THEN 'Incidente FE' 
                     WHEN 3 THEN 'No paso extractor' WHEN 4 THEN 'No paso procesador' ELSE '?' END AS Marca_Integracion,
        CASE
            WHEN DATEDIFF(MINUTE, CONVERT(DATETIME, CONVERT(VARCHAR, x.DDATE, 112) + ' ' + x.TTIME), x.Fecha_Reg) >= 60
                THEN CONCAT(DATEDIFF(MINUTE, CONVERT(DATETIME, CONVERT(VARCHAR, x.DDATE, 112) + ' ' + x.TTIME), x.Fecha_Reg) / 60, ' h ',
                           DATEDIFF(MINUTE, CONVERT(DATETIME, CONVERT(VARCHAR, x.DDATE, 112) + ' ' + x.TTIME), x.Fecha_Reg) % 60, ' min')
            ELSE CONCAT(DATEDIFF(MINUTE, CONVERT(DATETIME, CONVERT(VARCHAR, x.DDATE, 112) + ' ' + x.TTIME), x.Fecha_Reg), ' min')
        END AS Tiempo_Subida_Ventas_Store,
        CONCAT(
            CASE 
                WHEN COALESCE(TRIM(x.FISCALTICKETNUMBER),'') = '' THEN 
                    CONCAT('1. Contingencia: falta sello de recepcion (TICKET)', CHAR(10))
                ELSE ''
            END,
            CASE 
                WHEN x.FiscalIssueDate IS NULL OR x.FiscalIssueDate = '1900-01-01' THEN
                    CONCAT('1a. FiscalIssueDate invalido. (TICKET)', CHAR(10))
                ELSE ''
            END,
            CASE 
                WHEN td.TipoDocCode = 'NA' THEN ''
                ELSE
                    CASE WHEN COALESCE(TRIM(x.FiscalReference),'') = '' THEN
                        CONCAT('1b. La transaccion no tiene numero de control! (TICKET)', CHAR(10))
                    ELSE '' END
            END,
            CASE 
                WHEN td.TipoDocCode = 'NA' THEN
                    CASE WHEN COALESCE(TRIM(x.FiscalPrePrinted),'') <> '' THEN
                        CONCAT('1c. Para ', td.TipoDocNombre, ', FiscalPrePrinted debe estar vacio. Valor encontrado: ', 
                               x.FiscalPrePrinted, ' (TICKET)', CHAR(10))
                    ELSE '' END
                ELSE
                    CASE WHEN COALESCE(TRIM(x.FiscalPrePrinted),'') = '' THEN
                        CONCAT('1c. FiscalPrePrinted vacio (TICKET)', CHAR(10))
                    ELSE '' END
            END,
            CASE WHEN TRY_CAST(x.CASHIER AS INT) <= 0 OR LEN(TRIM(x.CASHIER)) > 5
                THEN CONCAT('2. CASHIER invalido: ', COALESCE(x.CASHIER, 'NULL'), ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN LEN(TRIM(x.CUSTOMERID)) = 0 OR x.CUSTOMERID IS NULL
                THEN CONCAT('3. CUSTOMERID vacio o nulo (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN x.REGTYPE NOT IN ('1','5')
                THEN CONCAT('4. REGTYPE invalido: ', x.REGTYPE, ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN x.ITEMQTY != det.REG_DET_CONDITION_QTY
                THEN CONCAT('5. Renglones cabecera(', x.ITEMQTY, ') <> detalle(', det.REG_DET_CONDITION_QTY, ') (TICKET, TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN x.REGTYPE = '5' AND (x.Documento_Relacion = '' OR x.Documento_Relacion IS NULL)
                THEN CONCAT('6. NC sin Documento_Relacion: ', COALESCE(x.StellarDocID, 'NULL'), ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN x.REGTYPE = '5' 
                      AND x.Documento_Relacion IS NOT NULL 
                      AND x.Documento_Relacion <> '' 
                      AND t2.StellarDocID IS NULL
                THEN CONCAT('6b. Documento_Relacion no existe: ', x.Documento_Relacion, ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN v.INDEX_Motivo = 1
                THEN CONCAT('7. Motivo NC invalido: ', x.Transaccion_Motivo, ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN ABS(ABS(x.TICKETAMOUNT) - (ABS(x.TOTBAS1) + ABS(x.TAX_1_AMT) + ABS(x.NO_TAX_AMT) + ABS(ISNULL(x.n_Imp_Percibido,0)))) >= 0.01
                THEN CONCAT('8. Total cabecera <> base+imp+exento+percib. Ticket:', FORMAT(x.TICKETAMOUNT, '0.################'), 
                            ' Calc:', FORMAT(ABS(x.TOTBAS1)+ABS(x.TAX_1_AMT)+ABS(x.NO_TAX_AMT)+ABS(ISNULL(x.n_Imp_Percibido,0)), '0.################'), ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN ABS(ABS(x.TICKETAMOUNT) - ABS(det.TOTAL_ARTICULO)) >= 0.01
                THEN CONCAT('9. Total cabecera <> sum(TOTPRICE). Ticket:', FORMAT(x.TICKETAMOUNT, '0.################'), 
                            ' Detalle:', FORMAT(det.TOTAL_ARTICULO, '0.################'), ' (TICKET, TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN x.TICKETAMOUNT = 0 OR det.TOTAL_ARTICULO = 0 OR x.ITEMQTY = 0 OR det.REG_DET_CONDITION_QTY = 0 OR pay.total_pago_tr = 0
                THEN CONCAT('10. Totales no pueden ser 0. TicketAmount:', FORMAT(x.TICKETAMOUNT, '0.################'), 
                            ' TotalDetalle:', FORMAT(det.TOTAL_ARTICULO, '0.################'),
                            ' ITEMQTY:', x.ITEMQTY,
                            ' RenglonesDetalle:', det.REG_DET_CONDITION_QTY,
                            ' TotalPagos:', FORMAT(pay.total_pago_tr, '0.################'),
                            ' (TICKET, TICKET_DETAIL, MEDIA_PAY)', CHAR(10)) ELSE '' END,
            CASE WHEN ABS(ABS(x.TOTALDISCOUNTTOT) - ABS(det.TOTAL_REBAJA)) >= 0.01
                THEN CONCAT('11. Desc. cabecera <> sum(TOTDISCOUNT). Cab:', FORMAT(x.TOTALDISCOUNTTOT, '0.################'), 
                            ' Det:', FORMAT(det.TOTAL_REBAJA, '0.################'), ' (TICKET, TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN det.error_descart_codes != ''
                THEN CONCAT('12. Articulos con rebaja sin codigo dcto. Codigos: ', det.error_descart_codes, ' (TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN det.error_redescart_codes != ''
                THEN CONCAT('13. Articulos con codigo dcto pero sin rebaja. Codigos: ', det.error_redescart_codes, ' (TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN dupl.reg_frequency != 0
                THEN CONCAT('14. Descuentos duplicados. Codigos: ', dupl.F1_CODIGO, CASE WHEN dupl.F1_CODIGO!=dupl.F2_CODIGO THEN CONCAT(' y ',dupl.F2_CODIGO) ELSE '' END, ' (TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN det.base_violation_list != ''
                THEN CONCAT('15. Articulos con inconsistencia QTY*PRICE vs base+exento+desc. Codigos: ', det.base_violation_list, 
                            '. Totales: Bruto=', FORMAT(det.TOTAL_PVP_BRUTO, '0.################'), ' ; ',
                            FORMAT(ABS(det.TOTAL_BASE_1), '0.################'), ' (Base)+ ', FORMAT(ABS(det.NO_TAX_AMT), '0.################'), 
                            ' (Exento)- ', FORMAT(ABS(det.TOTAL_REBAJA), '0.################'), ' (Desc)=',
                            FORMAT(ABS(det.TOTAL_BASE_1) + ABS(det.NO_TAX_AMT) + ABS(det.TOTAL_REBAJA), '0.################'), ' (TICKET_DETAIL)', CHAR(10))
                ELSE '' END,
            CASE WHEN det.totprice_violation_codes != ''
                THEN CONCAT('16. Articulos con TOTPRICE <> base+exento+imp+percib. Codigos: ', det.totprice_violation_codes,
                            ' TOTPRICE total:', FORMAT(det.TOTAL_ARTICULO, '0.################'), 
                            ' Calc total:', FORMAT(ABS(det.TOTAL_BASE_1)+ABS(det.NO_TAX_AMT)+ABS(det.TOTAL_IMPUESTO_1)+ABS(det.TOTAL_PERCEPCION), '0.################'), ' (TICKET_DETAIL)', CHAR(10))
                ELSE '' END,
            CASE WHEN ISNULL(x.n_Imp_Percibido,0) > 0 AND det.TOTAL_PERCEPCION = 0
                THEN CONCAT('18. Percibido en cabecera (', FORMAT(x.n_Imp_Percibido, '0.################'), ') sin monto en detalle. Articulos: ', det.all_codprincipal, ' (TICKET, TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN pay.fdp_desc != 0
                THEN CONCAT('19. MEDIACOD no numerico. Codigos: ', pay.fdp_desc_codes, ' (MEDIA_PAY)', CHAR(10)) ELSE '' END,
            CASE
                WHEN x.DocumentUID IS NULL OR TRIM(x.DocumentUID) = '' OR x.DocumentUID = '0' THEN
                    CONCAT('20. DocumentUID vacio o cero, no se puede validar DocumentUID2 (TICKET)', CHAR(10))
                WHEN td.TipoDocCode = 'NA' THEN
                    CASE WHEN LEN(x.DocumentUID2) != 10
                              OR LEFT(x.DocumentUID2, 2) <> RIGHT('0' + x.STORE, 2)
                              OR SUBSTRING(x.DocumentUID2, 3, 2) <> RIGHT('0' + x.POS, 2)
                              OR TRY_CAST(RIGHT(x.DocumentUID2, 6) AS INT) IS NULL
                         THEN CONCAT('20. DocumentUID2 incorrecto para ', td.TipoDocNombre, '. Esperado: tienda(2)+caja(2)+correlativo_secuencial(6)=', RIGHT('0' + x.STORE, 2), RIGHT('0' + x.POS, 2), '######', ' Recibido: ', x.DocumentUID2, ' (TICKET)', CHAR(10))
                         ELSE ''
                    END
                ELSE
                    CASE WHEN x.DocumentUID2 != CONCAT(x.POS, '9', RIGHT(x.DocumentUID, 6))
                              OR LEN(x.DocumentUID2) != (LEN(x.POS) + 7)
                              OR TRY_CAST(RIGHT(x.DocumentUID, 6) AS INT) = 0
                         THEN CONCAT('20. DocumentUID2 incorrecto para ', td.TipoDocNombre, '. Esperado: caja+9+correlativo(6)=', x.POS, '9', RIGHT(x.DocumentUID, 6), ' Recibido: ', x.DocumentUID2, ' (TICKET)', CHAR(10))
                         ELSE ''
                    END
            END,
            CASE WHEN det.leng_codart_codes != ''
                THEN CONCAT('21. Codigos articulo sin 7 digitos: ', det.leng_codart_codes, ' (TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN ISNULL(don.DONACION, 0) != 0 AND don.REG_DET_DON = 0
                THEN CONCAT('22. Donacion con cabecera sin detalle de pago (MA_DONACIONES)', CHAR(10)) ELSE '' END,
            CASE WHEN ABS(pay.total_pago_tr - (x.TICKETAMOUNT + ISNULL(mc.VUELTO,0) + ISNULL(don.DONACION,0))) >= 0.01
                THEN CONCAT('23. Desbalance global. ', CHAR(10),
                            'TicketAmount:', FORMAT(x.TICKETAMOUNT, '0.################'), ' (TICKET)', CHAR(10),
                            'TotalDetalle:', FORMAT(det.TOTAL_ARTICULO, '0.################'), ' (TICKET_DETAIL)', CHAR(10),
                            'Pagos:', FORMAT(pay.total_pago_tr, '0.################'), ' (MEDIA_PAY)', CHAR(10),
                            'Vuelto:', FORMAT(ISNULL(mc.VUELTO,0), '0.################'), ' (MEDIA_CHANGE)', CHAR(10),
                            'Donacion:', FORMAT(ISNULL(don.DONACION,0), '0.################'), ' (MA_DONACIONES)', CHAR(10),
                            'Percibido:', FORMAT(ISNULL(x.n_Imp_Percibido,0), '0.################'), ' (TICKET, TICKET_DETAIL)', CHAR(10),
                            'Dif:', FORMAT(pay.total_pago_tr - (x.TICKETAMOUNT + ISNULL(mc.VUELTO,0) + ISNULL(don.DONACION,0) ), '0.################'),
                            ' (TICKET, TICKET_DETAIL, MEDIA_PAY, MEDIA_CHANGE, MA_DONACIONES)', CHAR(10),
                            'Nota: Se debe cumplir regla de integridad - Total pagos = Total cabecera + vuelto + donacion ', CHAR(10))
                ELSE '' END,
            CASE WHEN ABS(ABS(x.TOTBAS1) - ABS(det.TOTAL_BASE_1)) >= 0.01
                THEN CONCAT('24. Base cabecera <> sum(TOTBAS1). Cab:', FORMAT(x.TOTBAS1, '0.################'), 
                            ' Det:', FORMAT(det.TOTAL_BASE_1, '0.################'), ' (TICKET, TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN ABS(ABS(x.TAX_1_AMT) - ABS(det.TOTAL_IMPUESTO_1)) >= 0.01
                THEN CONCAT('25. Impuesto cabecera <> sum(TAX1). Cab:', FORMAT(x.TAX_1_AMT, '0.################'), 
                            ' Det:', FORMAT(det.TOTAL_IMPUESTO_1, '0.################'), ' (TICKET, TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN ABS(ABS(x.NO_TAX_AMT) - ABS(det.NO_TAX_AMT)) >= 0.01
                THEN CONCAT('26. Exento cabecera <> sum(NO_TAX_AMT). Cab:', FORMAT(x.NO_TAX_AMT, '0.################'), 
                            ' Det:', FORMAT(det.NO_TAX_AMT, '0.################'), ' (TICKET, TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN ABS(ABS(ISNULL(x.n_Imp_Percibido,0)) - ABS(det.TOTAL_PERCEPCION)) >= 0.01
                THEN CONCAT('27. Percepcion cabecera <> sum(percib det). Cab:', FORMAT(ISNULL(x.n_Imp_Percibido,0), '0.################'), 
                            ' Det:', FORMAT(det.TOTAL_PERCEPCION, '0.################'), ' (TICKET, TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN det.error_taxrate_codes != ''
                THEN CONCAT('28. Articulos con TAX1 fuera de tolerancia vs TOTBAS1*TAX_1_RATE/100. Codigos: ', det.error_taxrate_codes, ' (TICKET_DETAIL)', CHAR(10)) ELSE '' END,
            CASE WHEN det.discount_violation_list != ''
                THEN CONCAT('29. Articulos con TOTDISCOUNT fuera de tolerancia vs QTY*PRICE*DISCOUNT_RATE/100. Codigos: ', det.discount_violation_list, ' (TICKET_DETAIL)', CHAR(10))
                ELSE '' END,
            CASE WHEN x.StellarDocID NOT LIKE '[0-9][0-9]VEN%' AND x.StellarDocID NOT LIKE '[0-9][0-9]DEV%'
                THEN CONCAT('30. StellarDocID no cumple formato (##VEN|DEV...): ', x.StellarDocID, ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN x.DocumentUID2 = '' OR x.DocumentUID2 IS NULL
                THEN CONCAT('31. DocumentUID2 vacio (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN x.CUSTOMERID LIKE '[0-9]%-[0-9]' AND SUBSTRING(x.StellarDocID,3,3)='VEN'
                      AND td.TipoDocCode NOT IN ('01','03','11')
                THEN CONCAT('32. CUSTOMERID final con documento fiscal incorrecto para VENTA. Tipo doc actual: ', td.TipoDocNombre, ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN x.CUSTOMERID LIKE 'C%' AND SUBSTRING(x.StellarDocID,3,3)='VEN'
                      AND td.TipoDocCode != '01'
                THEN CONCAT('33. CUSTOMERID credito fiscal no coincide con documento 01. Tipo doc actual: ', td.TipoDocNombre, ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN x.CUSTOMERID LIKE '[0-9]%-[0-9]' AND SUBSTRING(x.StellarDocID,3,3)='DEV'
                      AND td.TipoDocCode NOT IN ('IN','NA','05')
                THEN CONCAT('34. CUSTOMERID final para NC con documento incorrecto. Tipo doc actual: ', td.TipoDocNombre, ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN (x.CUSTOMERID LIKE 'C%' OR x.CUSTOMERID LIKE 'P%' OR x.CUSTOMERID LIKE 'O%') 
                      AND SUBSTRING(x.StellarDocID,3,3)='DEV'
                      AND td.TipoDocCode NOT IN ('IN','NA')
                THEN CONCAT('35. CUSTOMERID credito para NC con documento incorrecto. Tipo doc actual: ', td.TipoDocNombre, ' (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN det.REG_DET = 0
                THEN CONCAT('36. No hay registros en TICKET_DETAIL', CHAR(10)) ELSE '' END,
            CASE WHEN x.DocumentUID IS NULL OR TRIM(x.DocumentUID) = '' OR x.DocumentUID = '0'
                THEN CONCAT('37. DocumentUID vacio o cero (TICKET)', CHAR(10)) ELSE '' END,
            CASE WHEN det.missing_product_codes != ''
                THEN CONCAT('38. Codigos no encontrados en MA_PRODUCTOS/MA_CODIGOS: ', det.missing_product_codes, ' (TICKET_DETAIL, VAD10.dbo.MA_PRODUCTOS, VAD10.dbo.MA_CODIGOS)', CHAR(10))
                ELSE '' END,
            CASE WHEN 
                (ABS(ISNULL(x.n_Imp_Percibido,0) - det.TOTAL_PERCEPCION) > 0.01 OR
                 ABS(ISNULL(x.n_Imp_Percibido,0) - ISNULL(mpp.TOTAL_PERC_PAY,0)) > 0.01 OR
                 ABS(det.TOTAL_PERCEPCION - ISNULL(mpp.TOTAL_PERC_PAY,0)) > 0.01)
                THEN CONCAT('39. Discrepancia en percepcion. ',
                            'Cabecera=', FORMAT(ISNULL(x.n_Imp_Percibido,0), '0.################'), ' (TICKET), ',
                            'Detalle=', FORMAT(det.TOTAL_PERCEPCION, '0.################'), ' (TICKET_DETAIL), ',
                            'MediaPay=', FORMAT(ISNULL(mpp.TOTAL_PERC_PAY,0), '0.################'), ' (MEDIA_PAY). ',
                            CASE WHEN ABS(ISNULL(x.n_Imp_Percibido,0) - det.TOTAL_PERCEPCION) > 0.01 
                                 THEN CONCAT(' Dif Cab-Det=', FORMAT(ISNULL(x.n_Imp_Percibido,0)-det.TOTAL_PERCEPCION, '0.################'), ';') ELSE '' END,
                            CASE WHEN ABS(ISNULL(x.n_Imp_Percibido,0) - ISNULL(mpp.TOTAL_PERC_PAY,0)) > 0.01 
                                 THEN CONCAT(' Dif Cab-MP=', FORMAT(ISNULL(x.n_Imp_Percibido,0)-ISNULL(mpp.TOTAL_PERC_PAY,0), '0.################'), ';') ELSE '' END,
                            CASE WHEN ABS(det.TOTAL_PERCEPCION - ISNULL(mpp.TOTAL_PERC_PAY,0)) > 0.01 
                                 THEN CONCAT(' Dif Det-MP=', FORMAT(det.TOTAL_PERCEPCION-ISNULL(mpp.TOTAL_PERC_PAY,0), '0.################'), ';') ELSE '' END,
                            CHAR(10))
                ELSE '' END,
            CASE 
                WHEN TRIM(x.CUSTOMERID) = 'NC' THEN ''
                WHEN TRIM(x.CUSTOMERID) LIKE '[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]-[0-9]' THEN ''
                WHEN TRIM(x.CUSTOMERID) LIKE '[0-9]%-[0-9]'
                    AND LEN(TRIM(x.CUSTOMERID)) BETWEEN 3 AND 9
                    AND PATINDEX('%[^0-9]%', LEFT(TRIM(x.CUSTOMERID), CHARINDEX('-', TRIM(x.CUSTOMERID))-1)) = 0
                    AND LEN(TRIM(x.CUSTOMERID)) - CHARINDEX('-', TRIM(x.CUSTOMERID)) = 1
                    AND SUBSTRING(TRIM(x.CUSTOMERID), CHARINDEX('-', TRIM(x.CUSTOMERID))+1,1) LIKE '[0-9]' THEN ''
                WHEN TRIM(x.CUSTOMERID) LIKE '[0-9][0-9][0-9][0-9]-[0-9][0-9][0-9][0-9][0-9][0-9]-[0-9][0-9][0-9]-[0-9]'
                    AND LEN(TRIM(x.CUSTOMERID)) = 17 THEN ''
                WHEN TRIM(x.CUSTOMERID) LIKE 'P[a-zA-Z0-9]%' 
                    AND LEN(TRIM(x.CUSTOMERID)) BETWEEN 4 AND 21
                    AND TRIM(x.CUSTOMERID) NOT LIKE '%[^a-zA-Z0-9]%'
                    AND TRIM(x.CUSTOMERID) != 'P0' THEN ''
                WHEN TRIM(x.CUSTOMERID) LIKE 'C[a-zA-Z0-9]%' 
                    AND LEN(TRIM(x.CUSTOMERID)) BETWEEN 4 AND 21
                    AND TRIM(x.CUSTOMERID) NOT LIKE '%[^a-zA-Z0-9]%'
                    AND TRIM(x.CUSTOMERID) != 'C0' THEN ''
                WHEN TRIM(x.CUSTOMERID) LIKE 'O[a-zA-Z0-9]%' 
                    AND LEN(TRIM(x.CUSTOMERID)) BETWEEN 4 AND 21
                    AND TRIM(x.CUSTOMERID) NOT LIKE '%[^a-zA-Z0-9]%' THEN ''
                ELSE CONCAT('40. CUSTOMERID no cumple mascara: ''', x.CUSTOMERID, ''' - ',
                    CASE 
                        WHEN TRIM(x.CUSTOMERID) LIKE 'P%' THEN 'Esperado Pasaporte: ^P(?!0$)[a-zA-Z0-9]{3,20}$'
                        WHEN TRIM(x.CUSTOMERID) LIKE 'C%' THEN 'Esperado Carnet: ^C(?!0$)[a-zA-Z0-9]{3,20}$'
                        WHEN TRIM(x.CUSTOMERID) LIKE 'O%' THEN 'Esperado Otros: ^O[a-zA-Z0-9]{3,20}$'
                        WHEN CHARINDEX('-', TRIM(x.CUSTOMERID)) > 0 
                             AND LEN(TRIM(x.CUSTOMERID)) - CHARINDEX('-', TRIM(x.CUSTOMERID)) = 1 
                             AND LEN(LEFT(TRIM(x.CUSTOMERID), CHARINDEX('-', TRIM(x.CUSTOMERID))-1)) = 8 
                             THEN 'Esperado DUI: ^[0-9]{8}-[0-9]{1}$'
                        WHEN CHARINDEX('-', TRIM(x.CUSTOMERID)) > 0 
                             AND LEN(TRIM(x.CUSTOMERID)) - CHARINDEX('-', TRIM(x.CUSTOMERID)) = 1 
                             AND LEN(LEFT(TRIM(x.CUSTOMERID), CHARINDEX('-', TRIM(x.CUSTOMERID))-1)) BETWEEN 1 AND 7 
                             THEN 'Esperado NRC: ^[0-9]{1,7}-[0-9]$'
                        WHEN TRIM(x.CUSTOMERID) LIKE '[0-9]%-[0-9]%-[0-9]%-[0-9]' 
                             THEN 'Esperado NIT: ^[0-9]{4}-[0-9]{6}-[0-9]{3}-[0-9]{1}$'
                        ELSE 'Mascaras validas: DUI (########-D), NRC (N...-D), NIT (####-######-###-D), Pasaporte (P...), Carnet (C...), Otros (O...)'
                    END,
                    ' (TICKET)', CHAR(10))
            END,
            CASE 
                WHEN cust.bs_contribuyente = 1 
                     AND SUBSTRING(x.StellarDocID, 3, 3) = 'VEN'
                     AND td.TipoDocCode NOT IN ('01','03','11')
                THEN CONCAT('41. Cliente contribuyente no cumple con sus tipos de documentos requeridos para tipo transaccion VENTA. Tipo doc actual: ', td.TipoDocNombre, ' (TICKET)', CHAR(10)) 
                ELSE '' 
            END,
            CASE 
                WHEN cust.bs_contribuyente = 0 
                     AND SUBSTRING(x.StellarDocID, 3, 3) = 'VEN'
                     AND td.TipoDocCode NOT IN ('01')
                THEN CONCAT('42. Cliente NO contribuyente no cumple con sus tipos de documentos requeridos para tipo transaccion VENTA. Tipo doc actual: ', td.TipoDocNombre, ' (TICKET)', CHAR(10)) 
                ELSE '' 
            END,
            CASE 
                WHEN cust.bs_contribuyente = 1 
                     AND SUBSTRING(x.StellarDocID, 3, 3) = 'DEV'
                     AND td.TipoDocCode NOT IN ('IN','NA','05')
                THEN CONCAT('43. Cliente contribuyente no cumple con sus tipos de documentos requeridos para tipo de transaccion DEVOLUCION/ANULACION. Tipo doc actual: ', td.TipoDocNombre, ' (TICKET)', CHAR(10)) 
                ELSE '' 
            END,
            CASE 
                WHEN cust.bs_contribuyente = 0 
                     AND SUBSTRING(x.StellarDocID, 3, 3) = 'DEV'
                     AND td.TipoDocCode NOT IN ('IN','NA')
                THEN CONCAT('44. Cliente NO contribuyente no cumple con sus tipos de documentos requeridos para tipo transaccion DEVOLUCION/ANULACION. Tipo doc actual: ', td.TipoDocNombre, ' (TICKET)', CHAR(10)) 
                ELSE '' 
            END,
            CASE 
                WHEN fdp.fdp_missing_codes IS NOT NULL AND fdp.fdp_missing_codes != ''
                THEN CONCAT('45. Las FDP de la transaccion no se encuentra en las tablas de conversion de la integracion! Valide DATACONVERTION.dbo.payment_method_type. FDP faltantes: ', 
                            fdp.fdp_missing_codes, ' (MEDIA_PAY, DATACONVERTION.dbo.payment_method_type)', CHAR(10))
                ELSE ''
            END
        ) AS Observaciones,
        CASE WHEN x.CUSTOMERID != 'NC' 
                  AND (SELECT COUNT(1) FROM VENTASSTORE.dbo.MA_CLIENTES mc WHERE mc.c_CODCLIENTE = x.CUSTOMERID) = 0
                  AND ((SELECT COUNT(1) FROM VAD10.dbo.MA_CLIENTES mc WHERE mc.c_CODCLIENTE = x.CUSTOMERID COLLATE Modern_Spanish_CI_AS)=0 
                       OR (SELECT COUNT(1) FROM VAD10.dbo.MA_CLIENTES mc WHERE CONVERT(DATE,mc.add_date)>='2025-10-11' AND mc.c_CODCLIENTE=x.CUSTOMERID COLLATE Modern_Spanish_CI_AS)!=0)
            THEN 'Cliente no migrado a ERP' ELSE '' END AS Observacion_cliente,
        CONCAT(
            'select * from VENTASSTORE.dbo.TICKET t where t.StellarDocID =''', x.StellarDocID, ''';', CHAR(10),
            'select * from VENTASSTORE.dbo.TICKET_DETAIL td where td.StellarDocID =''', x.StellarDocID, ''';', CHAR(10),
            'select * from VENTASSTORE.dbo.MEDIA_PAY mp where mp.StellarDocID =''', x.StellarDocID, ''';', CHAR(10),
            'select * from VENTASSTORE.dbo.MEDIA_CHANGE mc where mc.StellarDocID =''', x.StellarDocID, ''';', CHAR(10),
            'select md.*, mdd.* from VENTASSTORE.dbo.MA_DONACIONES md inner join VENTASSTORE.dbo.MA_DONACIONES_DETPAG mdd ON mdd.c_Documento=md.c_Documento and mdd.c_Caja=md.c_Caja and mdd.c_Localidad=md.c_Sucursal where md.c_Numero_Rel = RIGHT(''', x.StellarDocID, ''',8) and md.c_Sucursal = ''', x.STORE, ''';'
        ) AS consulta_para_Validar
    FROM FilteredTickets x
    LEFT JOIN MediaChangeAgg mc ON mc.StellarDocID = x.StellarDocID
    LEFT JOIN DonacionesAgg don ON don.StellarDocID = x.StellarDocID
    LEFT JOIN DetalleAgg det ON det.StellarDocID = x.StellarDocID
    LEFT JOIN DescuentosDuplicados dupl ON dupl.StellarDocID = x.StellarDocID
    LEFT JOIN PagosAgg pay ON pay.StellarDocID = x.StellarDocID
    LEFT JOIN MediaPayPercAgg mpp ON mpp.StellarDocID = x.StellarDocID
    LEFT JOIN FdpMissingAgg fdp ON fdp.StellarDocID = x.StellarDocID
    LEFT JOIN VENTASSTORE.dbo.TICKET t2 ON t2.StellarDocID = x.Documento_Relacion
    LEFT JOIN CustomerClassification cust ON cust.CUSTOMERID = x.CUSTOMERID
    CROSS APPLY (
        SELECT 
            CASE 
                WHEN x.REGTYPE = '5' AND x.TipoNotaCredito = 1 
                     AND TRIM(x.Transaccion_Motivo) COLLATE Modern_Spanish_CI_AI NOT IN 
                         ('2_MAL ASESORAMIENTO','3_DECISION DEL CLIENTE','6_VENC CLIENTE RETIRA','8_VENTA SIN EXISTENCIA','1_AVERIADO') THEN 1
                WHEN x.REGTYPE = '5' AND x.TipoNotaCredito = 2 
                     AND TRIM(x.Transaccion_Motivo) COLLATE Modern_Spanish_CI_AI NOT IN 
                         ('0_Anulacion Cambio Condiciones Documento','0_Anulacion Cliente deja mercancia','0_Anulacion Error en el procesamiento','0_Anulacion Prueba de funcionamiento','0_Dev Parcial FE/FEXE') THEN 1
                ELSE 0 
            END AS INDEX_Motivo
    ) v
    CROSS APPLY (
        SELECT 
            SUBSTRING(x.n_DatosFiscales, 11, 2) AS TipoDocCode,
            CASE SUBSTRING(x.n_DatosFiscales, 11, 2)
                WHEN 'NA' THEN 'Nota de Abono (NA)'
                WHEN '05' THEN 'Nota de Credito Electronica (05)'
                WHEN '01' THEN 'Factura Electronica (01)'
                WHEN '11' THEN 'Factura Electronica de Exportacion (11)'
                WHEN '03' THEN 'CCFE (03)'
                WHEN 'IN' THEN 'Documento sin valor fiscal (IN)'
                ELSE CONCAT('Tipo Desconocido (', SUBSTRING(x.n_DatosFiscales, 11, 2), ')')
            END AS TipoDocNombre
    ) td
)
SELECT * FROM tr_cab
ORDER BY Orden_Transaccion,fecha, Tienda, Caja, TR_EPA;
