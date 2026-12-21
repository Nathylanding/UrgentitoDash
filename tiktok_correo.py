#!/usr/bin/env python3
"""
Lee del buzón de correo (IMAP) los reportes programados de TikTok Ads Manager
("Tablero Urgentito TikTok diario") y los consolida en tiktok/tiktok_diario.csv.

Corre en GitHub Actions. No usa Claude ni la API de TikTok.

Secretos / variables de entorno:
  IMAP_USER      (obligatorio) dirección del buzón que recibe el reporte
  IMAP_PASSWORD  (obligatorio) contraseña de ese buzón
  IMAP_HOST      servidor IMAP (por defecto: mail.<dominio del buzón>)
  IMAP_PORT      puerto IMAP SSL (por defecto: 993)
  DIAS_BUSQUEDA  días hacia atrás para buscar correos (por defecto: 10)
"""

import csv
import email
import email.utils
import imaplib
import io
import os
import re
import sys
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from email.header import decode_header

CARPETA = "tiktok"
CARPETA_RAW = os.path.join(CARPETA, "reportes")
SALIDA = os.path.join(CARPETA, "tiktok_diario.csv")
CAMPOS = ["date", "advertiser_id", "account_name", "campaign_id", "campaign_name",
          "spend", "impressions", "clicks", "conversions"]


def log(msg):
    print(msg, flush=True)


def dec(s):
    if not s:
        return ""
    out = []
    for txt, enc in decode_header(s):
        out.append(txt.decode(enc or "utf-8", "ignore") if isinstance(txt, bytes) else txt)
    return "".join(out)


# ----------------------------------------------------------------- lectura de tablas
def norm(h):
    return re.sub(r"\s+", " ", str(h or "").strip().lower())


def buscar_col(headers, *opciones):
    hs = [norm(h) for h in headers]
    for op in opciones:
        for i, h in enumerate(hs):
            if h == op:
                return i
    for op in opciones:
        for i, h in enumerate(hs):
            if op in h:
                return i
    return None


def numero(v):
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v or "").replace("USD", "").replace("$", "").replace("\u00a0", "").strip()
    if s in ("", "-", "--"):
        return 0.0
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if len(s.split(",")[-1]) in (1, 2) else s.replace(",", "")
    try:
        return float(re.sub(r"[^0-9.\-]", "", s) or 0)
    except ValueError:
        return 0.0


def fecha(v):
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    s = str(v or "").strip()
    m = re.search(r"(\d{4})[-/](\d{2})[-/](\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m:  # TikTok usa MM/DD/YYYY en inglés
        return f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
    return ""


def filas_de_tabla(filas):
    hdr_idx = None
    for i, f in enumerate(filas[:15]):
        low = [norm(c) for c in f]
        if any("campaign name" in c for c in low) and any(("spend" in c or "cost" in c) for c in low):
            hdr_idx = i
            break
    if hdr_idx is None:
        return []
    h = filas[hdr_idx]
    c_fecha = buscar_col(h, "by day", "date", "day", "stat time day")
    c_adv = buscar_col(h, "account id", "advertiser id")
    c_acc = buscar_col(h, "account name", "advertiser name")
    c_cid = buscar_col(h, "campaign id")
    c_cname = buscar_col(h, "campaign name")
    c_spend = buscar_col(h, "spend", "cost", "total cost")
    c_impr = buscar_col(h, "impressions")
    c_clicks = buscar_col(h, "clicks (destination)", "clicks")
    c_conv = buscar_col(h, "conversions", "results")
    out = []
    for f in filas[hdr_idx + 1:]:
        if not f or not any(str(x).strip() for x in f):
            continue

        def get(c):
            return f[c] if c is not None and c < len(f) else ""

        if norm(f[0]).startswith("total"):
            continue
        d = fecha(get(c_fecha))
        if not d:
            continue
        out.append({
            "date": d,
            "advertiser_id": re.sub(r"\D", "", str(get(c_adv))),
            "account_name": str(get(c_acc)).strip(),
            "campaign_id": re.sub(r"\D", "", str(get(c_cid))),
            "campaign_name": str(get(c_cname)).strip(),
            "spend": round(numero(get(c_spend)), 2),
            "impressions": int(numero(get(c_impr))),
            "clicks": int(numero(get(c_clicks))),
            "conversions": int(round(numero(get(c_conv)))),
        })
    return out


def leer_archivo(nombre, data):
    nombre = nombre.lower()
    if nombre.endswith(".zip"):
        filas = []
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():
                filas += leer_archivo(n, z.read(n))
        return filas
    if nombre.endswith(".xlsx"):
        try:
            import openpyxl
        except ImportError:
            log("  Falta openpyxl para leer .xlsx")
            return []
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        filas = []
        for ws in wb.worksheets:
            filas += filas_de_tabla([[("" if c is None else c) for c in r] for r in ws.iter_rows(values_only=True)])
        return filas
    if nombre.endswith(".csv") or nombre.endswith(".txt"):
        txt = data.decode("utf-8-sig", "ignore")
        delim = ";" if txt.count(";") > txt.count(",") else ","
        return filas_de_tabla(list(csv.reader(io.StringIO(txt), delimiter=delim)))
    return []


# ----------------------------------------------------------------- correo
def descargar_enlaces(cuerpo_html):
    """Si el reporte llega como enlace en el correo, intenta descargarlo."""
    archivos = []
    enlaces = re.findall(r'<a[^>]+href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>', cuerpo_html or "", re.I | re.S)
    # primero el botón "Download report", luego el resto
    enlaces.sort(key=lambda e: 0 if re.search(r"download", re.sub(r"<[^>]+>", "", e[1]), re.I) else 1)
    for url, etiqueta in enlaces:
        if not re.search(r"download", re.sub(r"<[^>]+>", "", etiqueta), re.I) and not re.search(r"(download|export|\.csv|\.xlsx|\.zip)", url, re.I):
            continue
        u = url.replace("&amp;", "&")
        if re.search(r"(unsubscribe|privacy|terms|help|facebook|instagram)", u, re.I):
            continue
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
                ctype = r.headers.get("Content-Type", "")
                disp = r.headers.get("Content-Disposition", "")
            if "text/html" in ctype or data[:15].lstrip().lower().startswith((b"<!doctype", b"<html")):
                log("  El enlace abre una página web (probablemente pide iniciar sesión), no el archivo.")
                continue
            m = re.search(r'filename="?([^";]+)', disp)
            nombre = m.group(1) if m else ("reporte.zip" if "zip" in ctype else "reporte.xlsx" if "sheet" in ctype else "reporte.csv")
            archivos.append((nombre, data))
            log(f"  Descargado desde enlace: {nombre}")
        except Exception as e:
            log(f"  No se pudo descargar un enlace: {e}")
    return archivos


def procesar_correos():
    user_raw = os.environ.get("IMAP_USER", "")
    pwd_raw = os.environ.get("IMAP_PASSWORD", "")
    user = user_raw.strip()
    pwd = pwd_raw.strip("\r\n")
    # Diagnóstico sin revelar los datos
    if user_raw != user:
        log("Aviso: IMAP_USER tenía espacios o saltos de línea al inicio/fin (se quitaron).")
    if pwd_raw != pwd:
        log("Aviso: IMAP_PASSWORD tenía un salto de línea al final (se quitó).")
    if pwd != pwd.strip():
        log("Aviso: IMAP_PASSWORD empieza o termina con un espacio. Revisa si es correcto.")
    if "@" not in user:
        log("Aviso: IMAP_USER no parece un correo completo (debe ser nombre@dominio).")
    log(f"Usuario: {user[:2]}***@{user.split('@')[-1] if '@' in user else '?'} · contraseña de {len(pwd)} caracteres")
    if not user or not pwd:
        log("Faltan IMAP_USER / IMAP_PASSWORD: no se leen correos de TikTok.")
        return 0
    host = os.environ.get("IMAP_HOST", "").strip() or "mail." + user.split("@")[-1]
    port = int(os.environ.get("IMAP_PORT", "993") or 993)
    dias = int(os.environ.get("DIAS_BUSQUEDA", "10") or 10)
    os.makedirs(CARPETA_RAW, exist_ok=True)

    log(f"Conectando al servidor de correo {host}:{port}…")
    M = imaplib.IMAP4_SSL(host, port)
    try:
        M.login(user, pwd)
    except imaplib.IMAP4.error as e1:
        log(f"  LOGIN rechazado ({e1}); probando AUTHENTICATE PLAIN…")
        M = imaplib.IMAP4_SSL(host, port)
        try:
            M.authenticate("PLAIN", lambda _: ("\0" + user + "\0" + pwd).encode("utf-8"))
        except imaplib.IMAP4.error as e2:
            raise RuntimeError(
                f"{e2}. El servidor rechazó el usuario o la contraseña: revisa los secretos "
                "IMAP_USER (correo completo) e IMAP_PASSWORD (la misma del webmail)."
            )
    M.select("INBOX", readonly=True)
    desde = (datetime.now(timezone.utc) - timedelta(days=dias)).strftime("%d-%b-%Y")
    typ, data = M.search(None, f'(SINCE {desde} FROM "tiktok")')
    ids = data[0].split() if data and data[0] else []
    log(f"Correos de TikTok en los últimos {dias} días: {len(ids)}")

    nuevos = 0
    for i in ids:
        typ, msgdata = M.fetch(i, "(BODY.PEEK[])")
        msg = email.message_from_bytes(msgdata[0][1])
        asunto = dec(msg.get("Subject"))
        try:
            fecha_msg = email.utils.parsedate_to_datetime(msg.get("Date")).strftime("%Y%m%d_%H%M%S")
        except Exception:
            fecha_msg = "sinfecha"
        archivos, html = [], ""
        for parte in msg.walk():
            fn = dec(parte.get_filename())
            if fn and re.search(r"\.(csv|xlsx|zip)$", fn, re.I):
                archivos.append((fn, parte.get_payload(decode=True)))
            elif parte.get_content_type() == "text/html" and not fn:
                html += (parte.get_payload(decode=True) or b"").decode(parte.get_content_charset() or "utf-8", "ignore")
        texto = re.sub(r"<[^>]+>", " ", html)
        es_reporte = re.search(r"(report|reporte|tablero|报告)", asunto + " " + texto, re.I)
        if not archivos and not es_reporte:
            continue  # otro correo de TikTok (avisos, novedades), no es el reporte
        if not archivos:
            archivos = descargar_enlaces(html)
        if not archivos:
            log(f"- '{asunto}': sin archivo adjunto ni enlace descargable")
            continue
        for fn, contenido in archivos:
            destino = os.path.join(CARPETA_RAW, f"{fecha_msg}_{re.sub(r'[^A-Za-z0-9._-]', '_', fn)}")
            if os.path.exists(destino):
                continue
            with open(destino, "wb") as f:
                f.write(contenido)
            nuevos += 1
            log(f"- Guardado {destino}")
    M.logout()
    return nuevos


def archivos_de_reportes():
    """Todos los reportes guardados: tiktok/reportes/ y cualquier carpeta 'tiktok'/'reportes'
    del repo aunque su nombre tenga espacios de más (p. ej. 'tiktok / reportes /')."""
    encontrados = []
    for raiz, dirs, files in os.walk("."):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        partes = [p.strip().lower() for p in os.path.normpath(raiz).split(os.sep) if p.strip() not in ("", ".")]
        if not partes or partes[0] != "tiktok":
            continue
        for fn in files:
            if fn.strip() == "tiktok_diario.csv" and len(partes) == 1:
                continue  # es la salida, no un reporte
            if re.search(r"\.(csv|xlsx|zip)$", fn.strip(), re.I):
                encontrados.append(os.path.join(raiz, fn))
    # orden por nombre de archivo: el histórico (00000000_...) primero, lo más nuevo al final
    return sorted(encontrados, key=lambda r: os.path.basename(r).strip())


def consolidar():
    """Junta los reportes en un solo CSV sin duplicados (lo más nuevo gana)."""
    datos = {}
    for ruta in archivos_de_reportes():
        with open(ruta, "rb") as f:
            filas = leer_archivo(os.path.basename(ruta).strip(), f.read())
        log(f"  {ruta.strip()}: {len(filas)} filas")
        for r in filas:
            datos[(r["date"], r["advertiser_id"], r["campaign_id"] or r["campaign_name"])] = r
    filas = sorted(datos.values(), key=lambda r: (r["date"], r["advertiser_id"], r["campaign_name"]))
    os.makedirs(CARPETA, exist_ok=True)
    with open(SALIDA, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS)
        w.writeheader()
        w.writerows(filas)
    fechas = sorted({r["date"] for r in filas})
    log(f"{SALIDA}: {len(filas)} filas" + (f" ({fechas[0]} a {fechas[-1]})" if fechas else ""))


if __name__ == "__main__":
    error = False
    try:
        log(f"Reportes nuevos: {procesar_correos()}")
    except Exception as e:
        log(f"ERROR leyendo el correo: {e}")
        error = True
    consolidar()
    if error:
        sys.exit(1)
