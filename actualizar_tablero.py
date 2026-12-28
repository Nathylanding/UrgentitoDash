import calendar
import datetime as dt
import json
import csv
import os
import re
import time
import unicodedata
import pandas as pd
import requests

GRAPH_VERSION = "v22.0"
BASE_URL = f"https://graph.facebook.com/{GRAPH_VERSION}"

ACCOUNTS = [
    {
        "brand": "Urgentito Talleres",
        "id_env": "URGENTITO_TALLERES_ACCOUNT_ID",
        "token_env": "URGENTITO_TALLERES_ACCESS_TOKEN",
    },
    {
        "brand": "Urgentito Ambato",
        "id_env": "URGENTITO_AMBATO_ACCOUNT_ID",
        "token_env": "URGENTITO_AMBATO_ACCESS_TOKEN",
    },
    {
        "brand": "Urgentito Ibarra",
        "id_env": "URGENTITO_IBARRA_ACCOUNT_ID",
        "token_env": "URGENTITO_IBARRA_ACCESS_TOKEN",
    },
    {
        "brand": "Urgentito Matriz",
        "id_env": "URGENTITO_MATRIZ_ACCOUNT_ID",
        "token_env": "URGENTITO_MATRIZ_ACCESS_TOKEN",
    },
    {
        "brand": "Urgentito Soluciona",
        "id_env": "URGENTITO_SOLUCIONA_ACCOUNT_ID",
        "token_env": "URGENTITO_SOLUCIONA_ACCESS_TOKEN",
    },
    {
        "brand": "Urgentito Manta",
        "id_env": "URGENTITO_MANTA_ACCOUNT_ID",
        "token_env": "URGENTITO_MANTA_ACCESS_TOKEN",
    },
    {
        "brand": "Urgentito Tumbaco",
        "id_env": "URGENTITO_TUMBACO_ACCOUNT_ID",
        "token_env": "URGENTITO_TUMBACO_ACCESS_TOKEN",
    },
]

LEAD_TYPES = (
    "onsite_conversion.lead_grouped",
    "lead",
    "onsite_conversion.lead",
)

MSG_TYPES = (
    "onsite_conversion.messaging_conversation_started_7d",
    "onsite_conversion.messaging_conversation_started",
    "onsite_conversion.total_messaging_connection",
    "messaging_conversation_started_7d",
    "messaging_conversation_started",
)

APPOINTMENT_TYPES = (
    "offline_conversion.schedule",
    "schedule",
    "onsite_conversion.schedule",
    "offsite_conversion.fb_pixel_schedule",
    "omni_schedule",
    "schedule_website",
    "schedule_total",
)


def normalize_text(raw: str) -> str:
    txt = unicodedata.normalize("NFD", raw or "")
    txt = "".join(ch for ch in txt if unicodedata.category(ch) != "Mn")
    return txt.upper()


def classify_campaign_line(campaign_name: str) -> str:
    norm = normalize_text(campaign_name)
    if "TAPICERIA" in norm:
        return "Tapicería"
    if "PINTURA" in norm:
        return "Pintura"
    if "INTERMEDIACION" in norm or "[INTER]" in norm:
        return "Intermediación"
    if "CREDITO" in norm:
        return "Crédito"
    if "VENTA" in norm or "VENTAS" in norm:
        return "Venta"
    return "Otros"


def clean_id(raw: str) -> str:
    val = (raw or "").strip()
    return val[4:] if val.startswith("act_") else val


def actions_to_map(actions) -> dict:
    by_type = {}
    if not isinstance(actions, list):
        return by_type
    for item in actions:
        atype = item.get("action_type")
        if not atype:
            continue
        try:
            val = float(item.get("value", 0) or 0)
        except (ValueError, TypeError):
            val = 0.0
        by_type[atype] = max(by_type.get(atype, 0.0), val)
    return by_type


def extract_leads(actions, campaign_name: str = "") -> int:
    by_type = actions_to_map(actions)
    if not by_type:
        return 0

    name_upper = normalize_text(campaign_name)
    is_msg_campaign = (
        "[SMS]" in name_upper
        or "MENSAJE" in name_upper
        or "WHATSAPP" in name_upper
    )

    if is_msg_campaign:
        for mtype in MSG_TYPES:
            if mtype in by_type and by_type[mtype] > 0:
                return int(round(by_type[mtype]))

    for ltype in LEAD_TYPES:
        if ltype in by_type and by_type[ltype] > 0:
            return int(round(by_type[ltype]))

    for mtype in MSG_TYPES:
        if mtype in by_type and by_type[mtype] > 0:
            return int(round(by_type[mtype]))

    return 0


PURCHASE_TYPES = (
    "omni_purchase",
    "purchase",
    "offsite_conversion.fb_pixel_purchase",
    "onsite_web_purchase",
    "offline_conversion.purchase",
    "onsite_conversion.purchase",
)


def _first_type(by_type: dict, types) -> float:
    for t in types:
        if by_type.get(t, 0) > 0:
            return by_type[t]
    return 0.0


def extract_purchases(actions, conversions=None) -> int:
    v = _first_type(actions_to_map(actions), PURCHASE_TYPES) or _first_type(actions_to_map(conversions), PURCHASE_TYPES)
    return int(round(v))


def extract_purchase_value(action_values, conversion_values=None) -> float:
    v = _first_type(actions_to_map(action_values), PURCHASE_TYPES) or _first_type(actions_to_map(conversion_values), PURCHASE_TYPES)
    return round(float(v), 2)


def extract_appointments(actions, conversions=None) -> int:
    # Meta entrega "Citas programadas" (Schedule) en el campo "conversions", no en "actions"
    conv = actions_to_map(conversions)
    for atype in APPOINTMENT_TYPES:
        if conv.get(atype, 0) > 0:
            return int(round(conv[atype]))
    by_type = actions_to_map(actions)
    if not by_type:
        return 0

    for atype in APPOINTMENT_TYPES:
        if atype in by_type and by_type[atype] > 0:
            return int(round(by_type[atype]))

    for atype, val in by_type.items():
        low = str(atype).lower()
        if (
            "schedule" in low
            or "cita" in low
            or "appointment" in low
            or "agend" in low
            or "offline" in low
        ) and val > 0:
            return int(round(val))

    return 0


def extract_roas(purchase_roas) -> float:
    if not isinstance(purchase_roas, list):
        return 0.0
    for item in purchase_roas:
        try:
            val = float(item.get("value", 0) or 0)
            if val > 0:
                return round(val, 2)
        except (ValueError, TypeError):
            continue
    return 0.0


def calc_var(curr: float, prev: float, decimals: int = 2) -> dict:
    diff = round(curr - prev, decimals)
    if prev and prev > 0:
        pct = round(((curr - prev) / prev) * 100.0, 1)
    else:
        pct = None
    return {"abs": diff, "pct": pct}


def prev_month_key(ym: str) -> str:
    y, m = map(int, ym.split("-"))
    if m == 1:
        return f"{y - 1}-12"
    return f"{y}-{m - 1:02d}"


def same_day_prev_month(date_str: str) -> str:
    y, m, d = map(int, date_str.split("-"))
    py, pm = (y - 1, 12) if m == 1 else (y, m - 1)
    max_d = calendar.monthrange(py, pm)[1]
    return f"{py}-{pm:02d}-{min(d, max_d):02d}"


def fetch_campaigns_budget(act_id: str, token: str) -> dict:
    url = f"{BASE_URL}/act_{act_id}/campaigns"
    params = {
        "fields": "id,name,status,daily_budget",
        "limit": 200,
        "access_token": token,
    }
    budgets = {}
    try:
        while url:
            r = requests.get(url, params=params, timeout=60)
            if r.status_code >= 400:
                print(f"Aviso /campaigns en act_{act_id}: {r.status_code} - {r.text}")
                return {}
            data = r.json()
            for c in data.get("data", []):
                db_raw = c.get("daily_budget")
                db = float(db_raw) / 100.0 if db_raw not in (None, "") else 0.0
                budgets[c["id"]] = {
                    "status": c.get("status", "UNKNOWN"),
                    "daily_budget": round(db, 2),
                }
            url = data.get("paging", {}).get("next")
            params = None
    except Exception as exc:
        print(f"Aviso leyendo campañas en act_{act_id}: {exc}")
    return budgets


def fetch_daily_insights(act_id: str, token: str, since_str: str, until_str: str) -> list:
    url = f"{BASE_URL}/act_{act_id}/insights"
    params = {
        "level": "campaign",
        "time_increment": 1,
        "time_range": json.dumps({"since": since_str, "until": until_str}),
        "fields": "campaign_id,campaign_name,date_start,spend,impressions,clicks,actions,action_values,conversions,conversion_values,purchase_roas",
        "limit": 500,
        "access_token": token,
    }
    rows = []
    while url:
        r = requests.get(url, params=params, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"Error /insights act_{act_id} ({r.status_code}): {r.text}")
        data = r.json()
        rows.extend(data.get("data", []))
        url = data.get("paging", {}).get("next")
        params = None
    return rows


def cargar_crm_talleres() -> list:
    """Filas por día y canal que deja crm_ventas.py (si se configuró el CRM)."""
    try:
        with open("crm_talleres.json", encoding="utf-8") as f:
            return json.load(f).get("por_dia", [])
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Asesoras de Urgentito Talleres (por conjunto de anuncios)
# ---------------------------------------------------------------------------
ASESORA_GABRIELA_CONJUNTOS = [
    "[SMS][Gabriela][Pintura][Top Creativos][DIC] II - 099 965 8777",
    "[CAMPAÑA PUBLICOS SIMILARES] II - 099 965 8777",
    "[SMS][SUV][NAVIDAD] III - 099 965 8777",
    "[SMS][SUV][NAVIDAD]",
    "[SMS][Gabriela][Pintura][Top Creativos][DIC]",
    "[CAMPAÑA PUBLICOS SIMILARES]",
    "[SMS][SUV][NAVIDAD II]",
    "[SMS][Gabriela][Pintura]",
    "[SMS][Pintura][Captación][DIC II]",
]
# Número de WhatsApp de Gabriela (solo dígitos, sin 0 ni 593 al inicio).
# Cualquier conjunto que lleve mensajes a este número es de Gabriela; a otro número, de Vanesa.
ASESORA_GABRIELA_TELEFONOS = ["999658777"]

# Formularios que se reparten mitad y mitad entre Gabriela y Vanesa
ASESORA_FORMULARIOS_COMPARTIDOS = [
    "[Formulario][Tapiceria][Sept]",
    "[Formulario][Pintura][18-11-2026]",
]


def _norm_conjunto(txt: str) -> str:
    return re.sub(r"\s+", " ", normalize_text(txt or "")).strip()


_GABRIELA_SET = {_norm_conjunto(x) for x in ASESORA_GABRIELA_CONJUNTOS}
_COMPARTIDOS = [_norm_conjunto(x) for x in ASESORA_FORMULARIOS_COMPARTIDOS]


def asignar_asesora(adset_name: str, campaign_name: str) -> str:
    """Gabriela = sus conjuntos o campañas; Compartido = formularios que se dividen; el resto = Vanesa."""
    a = _norm_conjunto(adset_name)
    c = _norm_conjunto(campaign_name)
    # Los nombres de la lista pueden ser del conjunto o de la campaña
    if a in _GABRIELA_SET or c in _GABRIELA_SET:
        return "Gabriela"
    if any(f in a or f in c for f in _COMPARTIDOS):
        return "Compartido"
    return "Vanesa"


def _tel_core(raw: str) -> str:
    d = re.sub(r"\D", "", str(raw or ""))
    if d.startswith("593"):
        d = d[3:]
    return d.lstrip("0")


_GABRIELA_TELS = {_tel_core(t) for t in ASESORA_GABRIELA_TELEFONOS}


def fetch_adset_phones(act_id: str, token: str) -> dict:
    """adset_id -> número de WhatsApp al que llevan sus anuncios (si Meta lo informa)."""
    url = f"{BASE_URL}/act_{act_id}/adsets"
    params = {
        "fields": "id,name,promoted_object,destination_type",
        "limit": 500,
        "filtering": json.dumps([{"field": "effective_status", "operator": "IN",
                                  "value": ["ACTIVE", "PAUSED", "ARCHIVED", "CAMPAIGN_PAUSED", "ADSET_PAUSED", "IN_PROCESS", "WITH_ISSUES"]}]),
        "access_token": token,
    }
    out = {}
    while url:
        r = requests.get(url, params=params, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"Error /adsets act_{act_id} ({r.status_code}): {r.text}")
        data = r.json()
        for a in data.get("data", []):
            po = a.get("promoted_object") or {}
            tel = po.get("whatsapp_phone_number") or po.get("whats_app_business_phone_number") or ""
            if tel:
                out[a.get("id")] = _tel_core(tel)
        url = data.get("paging", {}).get("next")
        params = None
    return out


def fetch_adset_daily(act_id: str, token: str, since_str: str, until_str: str) -> list:
    url = f"{BASE_URL}/act_{act_id}/insights"
    params = {
        "level": "adset",
        "time_increment": 1,
        "time_range": json.dumps({"since": since_str, "until": until_str}),
        "fields": "campaign_id,campaign_name,adset_id,adset_name,date_start,spend,actions",
        "limit": 500,
        "access_token": token,
    }
    rows = []
    while url:
        r = requests.get(url, params=params, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f"Error /insights adset act_{act_id} ({r.status_code}): {r.text}")
        data = r.json()
        rows.extend(data.get("data", []))
        url = data.get("paging", {}).get("next")
        params = None
    return rows


def build_asesoras_talleres(act_id: str, token: str, since_str: str, until_str: str) -> list:
    out = []
    try:
        phones = fetch_adset_phones(act_id, token)
    except Exception as exc:
        print(f"Aviso: no se pudieron leer los números de WhatsApp de los conjuntos: {exc}")
        phones = {}
    resumen = {}
    for tel in phones.values():
        resumen[tel] = resumen.get(tel, 0) + 1
    print(f"Asesoras: {len(phones)} conjuntos con número de WhatsApp -> "
          + ", ".join(f"...{t[-4:]}: {n}" for t, n in resumen.items()))
    for row in fetch_adset_daily(act_id, token, since_str, until_str):
        fecha = str(row.get("date_start", ""))
        cname = row.get("campaign_name", "")
        aname = row.get("adset_name", "")
        spend = round(float(row.get("spend", 0) or 0), 2)
        leads = extract_leads(row.get("actions"), f"{cname} {aname}")
        if spend <= 0 and leads <= 0:
            continue
        base = {"fecha": fecha, "ym": fecha[:7], "day": int((fecha or "0000-00-01")[8:10]),
                "campaign_name": cname, "adset_name": aname}
        quien = asignar_asesora(aname, cname)
        tel = phones.get(row.get("adset_id"))
        if tel and quien != "Compartido":
            # El número de WhatsApp manda sobre el nombre
            quien = "Gabriela" if tel in _GABRIELA_TELS else "Vanesa"
        base["telefono"] = tel or ""
        if quien == "Compartido":
            # mitad y mitad; el lead impar se alterna por día para no cargarlo siempre a la misma
            g = leads // 2 + (leads % 2 if base["day"] % 2 == 1 else 0)
            out.append({**base, "asesora": "Gabriela", "compartido": True, "spend": round(spend / 2, 2), "leads": g})
            out.append({**base, "asesora": "Vanesa", "compartido": True, "spend": round(spend - round(spend / 2, 2), 2), "leads": leads - g})
        else:
            out.append({**base, "asesora": quien, "compartido": False, "spend": spend, "leads": leads})
    return out


# ---------------------------------------------------------------------------
# TikTok Ads (Marketing API v1.3)
# ---------------------------------------------------------------------------
TIKTOK_BASE_URL = "https://business-api.tiktok.com/open_api/v1.3"
TIKTOK_ACCOUNTS_FILE = "cuentas_tiktok.json"


def load_tiktok_accounts() -> list:
    if not os.path.exists(TIKTOK_ACCOUNTS_FILE):
        return []
    with open(TIKTOK_ACCOUNTS_FILE, encoding="utf-8") as f:
        data = json.load(f)
    out = []
    for c in data.get("cuentas", []):
        adv = str(c.get("advertiser_id", "")).strip()
        lugar = (c.get("lugar") or "").strip()
        if adv and lugar:
            out.append({
                "advertiser_id": adv,
                "lugar": lugar,
                "nombre": c.get("nombre_tiktok", adv),
                "solo_campanas": [normalize_text(x) for x in (c.get("solo_campanas") or []) if x],
            })
    return out


def tiktok_get(path: str, token: str, params: dict, retries: int = 4) -> dict:
    query = {k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in params.items()}
    for attempt in range(1, retries + 1):
        r = requests.get(
            f"{TIKTOK_BASE_URL}{path}", params=query, headers={"Access-Token": token}, timeout=60
        )
        try:
            body = r.json()
        except ValueError:
            body = {"code": r.status_code, "message": r.text[:300]}
        code = body.get("code")
        if code == 0:
            return body.get("data", {}) or {}
        if (code in (40100, 50000, 50002) or str(code).startswith("51")) and attempt < retries:
            time.sleep(8 * attempt)
            continue
        raise RuntimeError(f"TikTok {path}: code={code} message={body.get('message')}")
    return {}


def tiktok_date_chunks(since_str: str, until_str: str, size: int = 30):
    cur = dt.date.fromisoformat(since_str)
    end = dt.date.fromisoformat(until_str)
    while cur <= end:
        chunk_end = min(cur + dt.timedelta(days=size - 1), end)
        yield cur.isoformat(), chunk_end.isoformat()
        cur = chunk_end + dt.timedelta(days=1)


def fetch_tiktok_campaign_info(adv_id: str, token: str) -> dict:
    info = {}
    page = 1
    try:
        while True:
            data = tiktok_get(
                "/campaign/get/",
                token,
                {
                    "advertiser_id": adv_id,
                    "fields": ["campaign_id", "operation_status", "budget", "budget_mode"],
                    "page": page,
                    "page_size": 1000,
                },
            )
            for c in data.get("list", []):
                status = "ACTIVE" if c.get("operation_status") == "ENABLE" else "PAUSED"
                budget = 0.0
                if c.get("budget_mode") == "BUDGET_MODE_DAY":
                    try:
                        budget = round(float(c.get("budget") or 0), 2)
                    except (TypeError, ValueError):
                        budget = 0.0
                info[str(c.get("campaign_id"))] = {"status": status, "daily_budget": budget}
            total_pages = int((data.get("page_info") or {}).get("total_page", 1) or 1)
            if page >= total_pages:
                break
            page += 1
    except Exception as exc:
        print(f"Aviso leyendo campañas TikTok {adv_id}: {exc}")
    return info


def fetch_tiktok_daily(adv_id: str, token: str, since_str: str, until_str: str) -> list:
    rows = []
    for c_start, c_end in tiktok_date_chunks(since_str, until_str):
        page = 1
        while True:
            data = tiktok_get(
                "/report/integrated/get/",
                token,
                {
                    "advertiser_id": adv_id,
                    "report_type": "BASIC",
                    "data_level": "AUCTION_CAMPAIGN",
                    "dimensions": ["campaign_id", "stat_time_day"],
                    "metrics": ["campaign_name", "spend", "impressions", "clicks", "conversion"],
                    "filtering": [
                        {"field_name": "campaign_status", "filter_type": "IN", "filter_value": '["STATUS_ALL"]'}
                    ],
                    "start_date": c_start,
                    "end_date": c_end,
                    "page": page,
                    "page_size": 1000,
                },
            )
            rows.extend(data.get("list", []))
            total_pages = int((data.get("page_info") or {}).get("total_page", 1) or 1)
            if page >= total_pages:
                break
            page += 1
    return rows


TIKTOK_CSV_FILE = os.path.join("tiktok", "tiktok_diario.csv")


def load_tiktok_from_csv(tiktok_accounts, raw_records, accounts_ok, since_str, until_str):
    if not os.path.exists(TIKTOK_CSV_FILE):
        print(f"Aviso: no existe {TIKTOK_CSV_FILE}; aún no hay datos de TikTok.")
        return
    by_id = {a["advertiser_id"]: a for a in tiktok_accounts}
    with open(TIKTOK_CSV_FILE, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    last_date = max((r.get("date", "") for r in rows), default="")
    active_campaigns = {
        (r.get("advertiser_id"), r.get("campaign_id") or r.get("campaign_name"))
        for r in rows
        if r.get("date") == last_date and float(r.get("spend") or 0) > 0
    }
    counts = {}
    for r in rows:
        acc = by_id.get(str(r.get("advertiser_id", "")).strip())
        fecha_row = (r.get("date") or "")[:10]
        if not acc or not fecha_row or not (since_str <= fecha_row <= until_str):
            continue
        cname = r.get("campaign_name") or "Sin nombre"
        if acc["solo_campanas"] and not any(p in normalize_text(cname) for p in acc["solo_campanas"]):
            continue
        spend_val = round(float(r.get("spend") or 0), 2)
        leads_val = int(float(r.get("conversions") or 0))
        impr = int(float(r.get("impressions") or 0))
        if spend_val == 0 and leads_val == 0 and impr == 0:
            continue
        cid = r.get("campaign_id") or cname
        raw_records.append(
            {
                "fecha": fecha_row,
                "ym": fecha_row[:7],
                "day": int(fecha_row[8:10]),
                "brand": acc["lugar"],
                "plataforma": "TikTok",
                "linea": classify_campaign_line(cname),
                "campaign_id": f"tt_{cid}",
                "campaign_name": cname,
                "status": "ACTIVE" if (acc["advertiser_id"], cid) in active_campaigns else "PAUSED",
                "daily_budget": 0.0,
                "spend": spend_val,
                "leads": leads_val,
                "citas": 0,
                "compras": 0,
                "valor": 0.0,
                "roas": 0.0,
                "impressions": impr,
                "clicks": int(float(r.get("clicks") or 0)),
            }
        )
        counts[acc["lugar"]] = counts.get(acc["lugar"], 0) + 1
    for acc in tiktok_accounts:
        accounts_ok.append({"brand": acc["lugar"], "account_id": acc["advertiser_id"], "plataforma": "TikTok (correo)"})
    print(f"TikTok desde correo ({TIKTOK_CSV_FILE}): {counts}")


def main():
    hoy_quito = dt.datetime.now(dt.timezone(dt.timedelta(hours=-5))).date()
    since_str = "2026-08-01"
    until_str = hoy_quito.strftime("%Y-%m-%d")
    current_ym = hoy_quito.strftime("%Y-%m")
    current_day = hoy_quito.day

    accounts_ok = []
    accounts_failed = []
    raw_records = []
    debug_talleres_dic_printed = 0
    asesoras_talleres = []

    for acc in ACCOUNTS:
        brand = acc["brand"]
        acc_id = clean_id(os.environ.get(acc["id_env"], ""))
        token = (os.environ.get(acc["token_env"]) or "").strip()
        if not acc_id or not token:
            accounts_failed.append({"brand": brand, "error": "Faltan variables de entorno"})
            continue
        try:
            budgets = fetch_campaigns_budget(acc_id, token)
            insights = fetch_daily_insights(acc_id, token, since_str, until_str)
            accounts_ok.append({"brand": brand, "account_id": acc_id})
            for row in insights:
                cid = row.get("campaign_id", "")
                cname = row.get("campaign_name", "Sin nombre")
                fecha_row = str(row.get("date_start", ""))
                linea = classify_campaign_line(cname)
                b = budgets.get(cid, {})
                spend_val = round(float(row.get("spend", 0) or 0), 2)
                roas_val = extract_roas(row.get("purchase_roas"))
                citas_val = extract_appointments(row.get("actions"), row.get("conversions"))
                compras_val = extract_purchases(row.get("actions"), row.get("conversions"))
                valor_val = extract_purchase_value(row.get("action_values"), row.get("conversion_values"))

                if (
                    brand == "Urgentito Talleres"
                    and spend_val > 0
                    and fecha_row.startswith(current_ym)
                    and debug_talleres_dic_printed < 30
                ):
                    print(
                        "DEBUG TALLERES DIC:",
                        fecha_row,
                        cname,
                        "| ACTIONS:",
                        row.get("actions"),
                        "| ROAS:",
                        row.get("purchase_roas"),
                    )
                    debug_talleres_dic_printed += 1

                raw_records.append(
                    {
                        "fecha": fecha_row,
                        "ym": fecha_row[:7],
                        "day": int((fecha_row or "0000-00-01")[8:10]),
                        "brand": brand,
                        "plataforma": "Meta",
                        "linea": linea,
                        "campaign_id": cid,
                        "campaign_name": cname,
                        "status": b.get("status", "ACTIVE"),
                        "daily_budget": b.get("daily_budget", 0.0),
                        "spend": spend_val,
                        "leads": extract_leads(row.get("actions"), cname),
                        "citas": citas_val,
                        "compras": compras_val,
                        "valor": valor_val,
                        "roas": roas_val,
                        "impressions": int(row.get("impressions", 0) or 0),
                        "clicks": int(row.get("clicks", 0) or 0),
                    }
                )
            if brand == "Urgentito Talleres":
                try:
                    asesoras_talleres = build_asesoras_talleres(acc_id, token, since_str, until_str)
                    print(f"Asesoras Talleres: {len(asesoras_talleres)} filas por conjunto")
                except Exception as as_exc:
                    print(f"Aviso: no se pudo armar el reparto por asesora: {as_exc}")
        except Exception as exc:
            print(f"Error en {brand} ({acc_id}): {exc}")
            accounts_failed.append({"brand": brand, "account_id": acc_id, "error": str(exc)})

    # ----------------------------- TikTok -----------------------------
    tiktok_token = (os.environ.get("TIKTOK_ACCESS_TOKEN") or "").strip()
    tiktok_accounts = load_tiktok_accounts()
    if tiktok_accounts and not tiktok_token:
        # Sin token: se usan los reportes que TikTok envía por correo (ver tiktok_correo.py)
        load_tiktok_from_csv(tiktok_accounts, raw_records, accounts_ok, since_str, until_str)
    elif tiktok_accounts:
        for acc in tiktok_accounts:
            adv_id, brand = acc["advertiser_id"], acc["lugar"]
            try:
                info = fetch_tiktok_campaign_info(adv_id, tiktok_token)
                rows = fetch_tiktok_daily(adv_id, tiktok_token, since_str, until_str)
                accounts_ok.append({"brand": brand, "account_id": adv_id, "plataforma": "TikTok"})
                n = 0
                for item in rows:
                    dims = item.get("dimensions", {}) or {}
                    mets = item.get("metrics", {}) or {}
                    cid = str(dims.get("campaign_id", ""))
                    fecha_row = str(dims.get("stat_time_day", ""))[:10]
                    if not fecha_row:
                        continue
                    spend_val = round(float(mets.get("spend") or 0), 2)
                    leads_val = int(round(float(mets.get("conversion") or 0)))
                    impr = int(float(mets.get("impressions") or 0))
                    clicks = int(float(mets.get("clicks") or 0))
                    if spend_val == 0 and leads_val == 0 and impr == 0:
                        continue
                    cname = mets.get("campaign_name") or "Sin nombre"
                    if acc["solo_campanas"] and not any(
                        pat in normalize_text(cname) for pat in acc["solo_campanas"]
                    ):
                        continue
                    b = info.get(cid, {})
                    raw_records.append(
                        {
                            "fecha": fecha_row,
                            "ym": fecha_row[:7],
                            "day": int(fecha_row[8:10]),
                            "brand": brand,
                            "plataforma": "TikTok",
                            "linea": classify_campaign_line(cname),
                            "campaign_id": f"tt_{cid}",
                            "campaign_name": cname,
                            "status": b.get("status", "ACTIVE"),
                            "daily_budget": b.get("daily_budget", 0.0),
                            "spend": spend_val,
                            "leads": leads_val,
                            "citas": 0,
                            "compras": 0,
                            "valor": 0.0,
                            "roas": 0.0,
                            "impressions": impr,
                            "clicks": clicks,
                        }
                    )
                    n += 1
                print(f"TikTok {acc['nombre']} -> {brand}: {n} filas")
            except Exception as exc:
                print(f"Error TikTok {acc['nombre']} ({adv_id}): {exc}")
                accounts_failed.append(
                    {"brand": brand, "account_id": adv_id, "plataforma": "TikTok", "error": str(exc)}
                )

    base_scopes = [acc["brand"] for acc in ACCOUNTS]
    extra_scopes = sorted(
        {r["brand"] for r in raw_records if r["brand"] not in base_scopes}
    )
    scopes = ["Juntos"] + base_scopes + extra_scopes
    all_dates = pd.date_range(since_str, until_str, freq="D").strftime("%Y-%m-%d").tolist()
    all_months = sorted({d[:7] for d in all_dates})
    meses_disponibles = [m for m in all_months if m > "2026-08"]

    df = pd.DataFrame(raw_records) if raw_records else pd.DataFrame(
        columns=[
            "fecha", "ym", "day", "brand", "plataforma", "linea", "campaign_id", "campaign_name",
            "status", "daily_budget", "spend", "leads", "citas", "compras", "valor", "roas", "impressions", "clicks"
        ]
    )
    for col in ("compras", "valor"):
        if col not in df.columns:
            df[col] = 0
        df[col] = df[col].fillna(0)

    serie_diaria_leads = []
    lookup_daily = {}

    for sc in scopes:
        sub = df if sc == "Juntos" else df[df["brand"] == sc]
        grp = (
            sub.groupby("fecha", as_index=False)[["leads", "citas", "spend", "impressions", "clicks"]].sum()
            if not sub.empty
            else pd.DataFrame(columns=["fecha", "leads", "citas", "spend", "impressions", "clicks"])
        )
        daily_map = grp.set_index("fecha").to_dict(orient="index")

        rolling_window = []
        for f in all_dates:
            vals = daily_map.get(f, {"leads": 0, "citas": 0, "spend": 0.0, "impressions": 0, "clicks": 0})
            leads = int(vals["leads"])
            citas = int(vals["citas"])
            spend = round(float(vals["spend"]), 2)
            impr = int(vals["impressions"])
            clicks = int(vals["clicks"])
            cpl = round(spend / leads, 2) if leads > 0 else 0.0

            rolling_window.append(leads)
            if len(rolling_window) > 7:
                rolling_window.pop(0)
            pm7 = round(sum(rolling_window) / len(rolling_window), 2)

            lookup_daily[(sc, f)] = {"leads": leads, "citas": citas, "spend": spend}

            f_prev = same_day_prev_month(f)
            prev_vals = lookup_daily.get((sc, f_prev), {"leads": 0, "citas": 0, "spend": 0.0})

            serie_diaria_leads.append(
                {
                    "fecha": f,
                    "scope": sc,
                    "leads": leads,
                    "citas": citas,
                    "spend": spend,
                    "cpl_diario": cpl,
                    "promedio_movil_7d": pm7,
                    "impressions": impr,
                    "clicks": clicks,
                    "fecha_mes_pasado": f_prev,
                    "leads_mes_pasado": prev_vals["leads"],
                    "var_leads_vs_mes_pasado": calc_var(leads, prev_vals["leads"], decimals=0),
                    "spend_mes_pasado": prev_vals["spend"],
                    "var_spend_vs_mes_pasado": calc_var(spend, prev_vals["spend"], decimals=2),
                }
            )

    comparativo_por_mes = {}
    for ym in meses_disponibles:
        prev_ym = prev_month_key(ym)
        y_m, m_m = map(int, ym.split("-"))
        dias_comp = current_day if ym == current_ym else calendar.monthrange(y_m, m_m)[1]

        comparativo_por_mes[ym] = {}
        for sc in scopes:
            sub = df if sc == "Juntos" else df[df["brand"] == sc]
            curr_df = sub[(sub["ym"] == ym) & (sub["day"] <= dias_comp)] if not sub.empty else sub
            prev_df = sub[(sub["ym"] == prev_ym) & (sub["day"] <= dias_comp)] if not sub.empty else sub

            g_act = round(float(curr_df["spend"].sum()), 2) if not curr_df.empty else 0.0
            g_ant = round(float(prev_df["spend"].sum()), 2) if not prev_df.empty else 0.0
            l_act = int(curr_df["leads"].sum()) if not curr_df.empty else 0
            l_ant = int(prev_df["leads"].sum()) if not prev_df.empty else 0
            c_act = int(curr_df["citas"].sum()) if not curr_df.empty else 0
            c_ant = int(prev_df["citas"].sum()) if not prev_df.empty else 0
            k_act = int(curr_df["compras"].sum()) if not curr_df.empty else 0
            k_ant = int(prev_df["compras"].sum()) if not prev_df.empty else 0
            v_act = round(float(curr_df["valor"].sum()), 2) if not curr_df.empty else 0.0
            v_ant = round(float(prev_df["valor"].sum()), 2) if not prev_df.empty else 0.0
            cpl_act = round(g_act / l_act, 2) if l_act > 0 else 0.0
            cpl_ant = round(g_ant / l_ant, 2) if l_ant > 0 else 0.0

            roas_rows = curr_df[(curr_df["roas"] > 0) & (curr_df["spend"] > 0)] if not curr_df.empty else pd.DataFrame()
            if not roas_rows.empty and float(roas_rows["spend"].sum()) > 0:
                ret_est = float((roas_rows["roas"] * roas_rows["spend"]).sum())
                roas_act = round(ret_est / float(roas_rows["spend"].sum()), 2)
            else:
                roas_act = 0.0

            comparativo_por_mes[ym][sc] = {
                "mes": ym,
                "mes_anterior": prev_ym,
                "dias_comparados": dias_comp,
                "gasto_actual": g_act,
                "gasto_mes_pasado": g_ant,
                "var_gasto": calc_var(g_act, g_ant, decimals=2),
                "leads_actual": l_act,
                "leads_mes_pasado": l_ant,
                "var_leads": calc_var(l_act, l_ant, decimals=0),
                "citas_actual": c_act,
                "citas_mes_pasado": c_ant,
                "var_citas": calc_var(c_act, c_ant, decimals=0),
                "compras_actual": k_act,
                "compras_mes_pasado": k_ant,
                "valor_actual": v_act,
                "valor_mes_pasado": v_ant,
                "roas_actual": roas_act,
                "cpl_actual": cpl_act,
                "cpl_mes_pasado": cpl_ant,
                "var_cpl": calc_var(cpl_act, cpl_ant, decimals=2),
            }

    campanas_por_mes = {}
    for ym in meses_disponibles:
        prev_ym = prev_month_key(ym)
        y_m, m_m = map(int, ym.split("-"))
        dias_comp = current_day if ym == current_ym else calendar.monthrange(y_m, m_m)[1]

        curr_c = df[(df["ym"] == ym) & (df["day"] <= dias_comp)] if not df.empty else df
        prev_c = df[(df["ym"] == prev_ym) & (df["day"] <= dias_comp)] if not df.empty else df

        rows_camp = []
        if not curr_c.empty or not prev_c.empty:
            keys = set()
            if not curr_c.empty:
                keys.update(zip(curr_c["brand"], curr_c["plataforma"], curr_c["campaign_name"]))
            if not prev_c.empty:
                keys.update(zip(prev_c["brand"], prev_c["plataforma"], prev_c["campaign_name"]))

            for br, plat, cname in sorted(keys):
                c_sub = (
                    curr_c[(curr_c["brand"] == br) & (curr_c["plataforma"] == plat) & (curr_c["campaign_name"] == cname)]
                    if not curr_c.empty
                    else curr_c
                )
                p_sub = (
                    prev_c[(prev_c["brand"] == br) & (prev_c["plataforma"] == plat) & (prev_c["campaign_name"] == cname)]
                    if not prev_c.empty
                    else prev_c
                )

                g_act = round(float(c_sub["spend"].sum()), 2) if not c_sub.empty else 0.0
                g_ant = round(float(p_sub["spend"].sum()), 2) if not p_sub.empty else 0.0
                l_act = int(c_sub["leads"].sum()) if not c_sub.empty else 0
                l_ant = int(p_sub["leads"].sum()) if not p_sub.empty else 0
                c_act = int(c_sub["citas"].sum()) if not c_sub.empty else 0
                c_ant = int(p_sub["citas"].sum()) if not p_sub.empty else 0
                k_act = int(c_sub["compras"].sum()) if not c_sub.empty else 0
                k_ant = int(p_sub["compras"].sum()) if not p_sub.empty else 0
                v_act = round(float(c_sub["valor"].sum()), 2) if not c_sub.empty else 0.0
                v_ant = round(float(p_sub["valor"].sum()), 2) if not p_sub.empty else 0.0
                cpl_act = round(g_act / l_act, 2) if l_act > 0 else 0.0

                roas_rows = c_sub[(c_sub["roas"] > 0) & (c_sub["spend"] > 0)] if not c_sub.empty else pd.DataFrame()
                if not roas_rows.empty and float(roas_rows["spend"].sum()) > 0:
                    ret_est = float((roas_rows["roas"] * roas_rows["spend"]).sum())
                    roas_act = round(ret_est / float(roas_rows["spend"].sum()), 2)
                else:
                    roas_act = 0.0

                status = (
                    c_sub["status"].iloc[-1]
                    if not c_sub.empty
                    else (p_sub["status"].iloc[-1] if not p_sub.empty else "ACTIVE")
                )
                budget = (
                    float(c_sub["daily_budget"].max())
                    if not c_sub.empty
                    else (float(p_sub["daily_budget"].max()) if not p_sub.empty else 0.0)
                )

                rows_camp.append(
                    {
                        "brand": br,
                        "plataforma": plat,
                        "linea": classify_campaign_line(cname),
                        "campaign_name": cname,
                        "status": status,
                        "daily_budget": round(budget, 2),
                        "gasto_actual": g_act,
                        "gasto_mes_pasado": g_ant,
                        "var_gasto": calc_var(g_act, g_ant, decimals=2),
                        "leads_actual": l_act,
                        "leads_mes_pasado": l_ant,
                        "var_leads": calc_var(l_act, l_ant, decimals=0),
                        "citas_actual": c_act,
                        "citas_mes_pasado": c_ant,
                        "compras_actual": k_act,
                        "compras_mes_pasado": k_ant,
                        "valor_actual": v_act,
                        "valor_mes_pasado": v_ant,
                        "roas_actual": roas_act,
                        "cpl_actual": cpl_act,
                    }
                )
        rows_camp.sort(key=lambda x: x["gasto_actual"], reverse=True)
        campanas_por_mes[ym] = rows_camp

    detalle_diario = [
        {
            "fecha": rec["fecha"],
            "ym": rec["ym"],
            "day": rec["day"],
            "brand": rec["brand"],
            "plataforma": rec["plataforma"],
            "linea": rec["linea"],
            "campaign_name": rec["campaign_name"],
            "status": rec["status"],
            "daily_budget": rec["daily_budget"],
            "spend": rec["spend"],
            "leads": rec["leads"],
            "citas": rec["citas"],
            "compras": rec.get("compras", 0),
            "valor": rec.get("valor", 0.0),
            "roas": rec["roas"],
        }
        for rec in raw_records
    ]

    output = {
        "metadata": {
            "since": since_str,
            "until": until_str,
            "fecha_referencia": until_str,
            "generated_at": until_str,
            "meses_disponibles": meses_disponibles,
            "scopes": scopes,
            "plataformas": sorted({r["plataforma"] for r in raw_records}) or ["Meta"],
            "lineas": ["Intermediación", "Crédito", "Venta", "Tapicería", "Pintura", "Otros"],
            "accounts_ok": accounts_ok,
            "accounts_failed": accounts_failed,
        },
        "comparativo_por_mes": comparativo_por_mes,
        "serie_diaria_leads": serie_diaria_leads,
        "campanas_por_mes": campanas_por_mes,
        "detalle_diario": detalle_diario,
        "asesoras_talleres": asesoras_talleres,
        "crm_talleres": cargar_crm_talleres(),
    }

    with open("tablero_leads_urgentito.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(
        f"JSON generado con {len(serie_diaria_leads)} puntos diarios, "
        f"{len(detalle_diario)} filas diarias por campaña y meses {meses_disponibles}."
    )
    if accounts_failed:
        print("Cuentas con error:", accounts_failed)


if __name__ == "__main__":
    main()
