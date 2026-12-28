"""
Baja del CRM (SEVNEL / HighLevel) los leads, ventas y montos por canal de Urgentito Talleres
y los guarda en crm_talleres.json para el tablero.

Secretos de GitHub necesarios:
  CRM_TOKEN        -> token de la integración privada "Tablero GitHub" (solo lectura)
  CRM_LOCATION_ID  -> ID de la subcuenta de Talleres (VaLrPsAz0poRnfS3bULv)

Reglas de canal: crm_canales.json (se pueden ajustar sin tocar este archivo).
Cuenta igual que "Control Comercial": clientes únicos con oportunidades creadas en el período;
venta = oportunidad ganada; monto = valor de la oportunidad.
"""
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

import requests

API = "https://services.leadconnectorhq.com"
VERSION = "2021-07-28"
TZ = timezone(timedelta(hours=-5))  # Ecuador
DESDE = "2026-09-01"
SALIDA = "crm_talleres.json"

TOKEN = (os.getenv("CRM_TOKEN") or "").strip()
LOCATION = (os.getenv("CRM_LOCATION_ID") or "").strip()

DEFAULT_REGLAS = [
    {"canal": "TikTok", "contiene": ["tiktok", "ttclid", "tik tok"]},
    {"canal": "Meta Ads", "contiene": ["facebook", "instagram", "fbclid", "meta ads", "paid social", "fb ads", "ctwa"]},
    {"canal": "WhatsApp directo", "contiene": ["whatsapp", "wa.me"]},
    {"canal": "Orgánico", "contiene": ["organic", "organico", "orgánico", "direct", "google", "referral", "website"]},
]


def norm(t) -> str:
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", t).strip()


def cargar_reglas():
    try:
        with open("crm_canales.json", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("reglas") or DEFAULT_REGLAS
    except Exception:
        return DEFAULT_REGLAS


def get(path, params=None, url=None):
    headers = {"Authorization": f"Bearer {TOKEN}", "Version": VERSION, "Accept": "application/json"}
    for intento in range(5):
        r = requests.get(url or f"{API}{path}", params=params if not url else None, headers=headers, timeout=60)
        if r.status_code == 429:
            time.sleep(2 + intento * 2)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"CRM {r.status_code} en {path or url}: {r.text[:300]}")
        return r.json()
    raise RuntimeError("CRM: demasiados intentos (límite de velocidad)")


def fecha_local(iso: str) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return dt.astimezone(TZ).strftime("%Y-%m-%d")
    except Exception:
        return iso[:10]


def bajar_oportunidades():
    opps = []
    params = {"location_id": LOCATION, "limit": 100, "date": datetime.strptime(DESDE, "%Y-%m-%d").strftime("%m-%d-%Y")}
    data = get("/opportunities/search", params=params)
    while True:
        lote = data.get("opportunities", []) or []
        opps.extend(lote)
        meta = data.get("meta", {}) or {}
        nxt = meta.get("nextPageUrl")
        if not lote or not nxt:
            break
        data = get(None, url=nxt)
        time.sleep(0.15)
    return opps


_contact_cache = {}


def atribucion_contacto(cid: str) -> str:
    if not cid:
        return ""
    if cid in _contact_cache:
        return _contact_cache[cid]
    txt = ""
    try:
        c = (get(f"/contacts/{cid}") or {}).get("contact", {}) or {}
        partes = [c.get("source")]
        for k in ("attributionSource", "lastAttributionSource"):
            a = c.get(k) or {}
            partes += [a.get("sessionSource"), a.get("medium"), a.get("utmSource"), a.get("utmMedium"),
                       a.get("adSource"), a.get("referrer"), "fbclid" if a.get("fbclid") else "",
                       "ttclid" if a.get("ttclid") else "", "ctwa" if a.get("ctwaClid") else ""]
        txt = " | ".join(str(p) for p in partes if p)
        time.sleep(0.08)
    except Exception as exc:
        print(f"  aviso contacto {cid[:6]}…: {exc}")
    _contact_cache[cid] = txt
    return txt


def texto_atribucion(o: dict) -> str:
    partes = [o.get("source")]
    for a in o.get("attributions") or []:
        partes += [a.get("utmSessionSource"), a.get("medium"), a.get("utmSource"), a.get("utmMedium"),
                   a.get("adSource"), a.get("referrer"), "fbclid" if a.get("fbclid") else "",
                   "ttclid" if a.get("ttclid") else "", "ctwa" if a.get("ctwaClid") else ""]
    txt = " | ".join(str(p) for p in partes if p)
    if not txt.strip():
        txt = atribucion_contacto(o.get("contactId") or (o.get("contact") or {}).get("id"))
    return txt


def clasificar(txt: str, reglas) -> str:
    t = norm(txt)
    if not t:
        return "Sin origen"
    for r in reglas:
        if any(norm(k) in t for k in r.get("contiene", [])):
            return r["canal"]
    return "Sin origen"


def main():
    if not TOKEN or not LOCATION:
        print("Faltan los secretos CRM_TOKEN / CRM_LOCATION_ID. Se omite el CRM.")
        return 0
    reglas = cargar_reglas()
    opps = bajar_oportunidades()
    print(f"CRM: {len(opps)} oportunidades desde {DESDE}")

    # (fecha, canal) -> contactos únicos / ventas / monto
    leads = defaultdict(set)
    ventas = Counter()
    monto = Counter()
    combos = Counter()
    vistos = set()  # cliente único por día+canal
    for o in opps:
        fecha = fecha_local(o.get("createdAt") or o.get("dateAdded"))
        if not fecha or fecha < DESDE:
            continue
        txt = texto_atribucion(o)
        canal = clasificar(txt, reglas)
        combos[(norm(txt)[:90] or "(vacío)", canal)] += 1
        cid = o.get("contactId") or (o.get("contact") or {}).get("id") or o.get("id")
        leads[(fecha, canal)].add(cid)
        if str(o.get("status", "")).lower() == "won":
            ventas[(fecha, canal)] += 1
            monto[(fecha, canal)] += float(o.get("monetaryValue") or 0)

    por_dia = []
    for key in sorted(set(leads) | set(ventas)):
        f, c = key
        por_dia.append({"fecha": f, "ym": f[:7], "day": int(f[8:10]), "canal": c,
                        "leads": len(leads.get(key, ())), "ventas": int(ventas.get(key, 0)),
                        "monto": round(monto.get(key, 0.0), 2)})

    # Resumen del mes en curso para comparar con "Control Comercial"
    ym = datetime.now(TZ).strftime("%Y-%m")
    res = defaultdict(lambda: [set(), 0, 0.0])
    for (f, c), s in leads.items():
        if f.startswith(ym):
            res[c][0] |= s
    for (f, c), v in ventas.items():
        if f.startswith(ym):
            res[c][1] += v
            res[c][2] += monto[(f, c)]
    print(f"Resumen {ym} (clientes únicos · ventas · monto):")
    for c, (s, v, m) in sorted(res.items(), key=lambda x: -len(x[1][0])):
        print(f"  {c:18} {len(s):5} · {v:3} · ${m:,.2f}")
    print("Orígenes más frecuentes (para ajustar crm_canales.json):")
    for (txt, c), n in combos.most_common(25):
        print(f"  {n:5}  -> {c:16} | {txt}")

    with open(SALIDA, "w", encoding="utf-8") as f:
        json.dump({"generado": datetime.now(TZ).isoformat(timespec="seconds"), "desde": DESDE,
                   "por_dia": por_dia}, f, ensure_ascii=False)
    print(f"Guardado {SALIDA} con {len(por_dia)} filas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
