import calendar
import datetime as dt
import json
import os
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


def extract_appointments(actions) -> int:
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
        "fields": "campaign_id,campaign_name,date_start,spend,impressions,clicks,actions,purchase_roas",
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
                citas_val = extract_appointments(row.get("actions"))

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
                        "linea": linea,
                        "campaign_id": cid,
                        "campaign_name": cname,
                        "status": b.get("status", "ACTIVE"),
                        "daily_budget": b.get("daily_budget", 0.0),
                        "spend": spend_val,
                        "leads": extract_leads(row.get("actions"), cname),
                        "citas": citas_val,
                        "roas": roas_val,
                        "impressions": int(row.get("impressions", 0) or 0),
                        "clicks": int(row.get("clicks", 0) or 0),
                    }
                )
        except Exception as exc:
            print(f"Error en {brand} ({acc_id}): {exc}")
            accounts_failed.append({"brand": brand, "account_id": acc_id, "error": str(exc)})

    scopes = [
        "Juntos",
        "Urgentito Talleres",
        "Urgentito Ambato",
        "Urgentito Ibarra",
        "Urgentito Matriz",
        "Urgentito Soluciona",
        "Urgentito Manta",
        "Urgentito Tumbaco",
    ]
    all_dates = pd.date_range(since_str, until_str, freq="D").strftime("%Y-%m-%d").tolist()
    all_months = sorted({d[:7] for d in all_dates})
    meses_disponibles = [m for m in all_months if m > "2026-08"]

    df = pd.DataFrame(raw_records) if raw_records else pd.DataFrame(
        columns=[
            "fecha", "ym", "day", "brand", "linea", "campaign_id", "campaign_name",
            "status", "daily_budget", "spend", "leads", "citas", "roas", "impressions", "clicks"
        ]
    )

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
                keys.update(zip(curr_c["brand"], curr_c["campaign_name"]))
            if not prev_c.empty:
                keys.update(zip(prev_c["brand"], prev_c["campaign_name"]))

            for br, cname in sorted(keys):
                c_sub = (
                    curr_c[(curr_c["brand"] == br) & (curr_c["campaign_name"] == cname)]
                    if not curr_c.empty
                    else curr_c
                )
                p_sub = (
                    prev_c[(prev_c["brand"] == br) & (prev_c["campaign_name"] == cname)]
                    if not prev_c.empty
                    else prev_c
                )

                g_act = round(float(c_sub["spend"].sum()), 2) if not c_sub.empty else 0.0
                g_ant = round(float(p_sub["spend"].sum()), 2) if not p_sub.empty else 0.0
                l_act = int(c_sub["leads"].sum()) if not c_sub.empty else 0
                l_ant = int(p_sub["leads"].sum()) if not p_sub.empty else 0
                c_act = int(c_sub["citas"].sum()) if not c_sub.empty else 0
                c_ant = int(p_sub["citas"].sum()) if not p_sub.empty else 0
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
            "linea": rec["linea"],
            "campaign_name": rec["campaign_name"],
            "status": rec["status"],
            "daily_budget": rec["daily_budget"],
            "spend": rec["spend"],
            "leads": rec["leads"],
            "citas": rec["citas"],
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
            "lineas": ["Intermediación", "Crédito", "Venta", "Tapicería", "Pintura", "Otros"],
            "accounts_ok": accounts_ok,
            "accounts_failed": accounts_failed,
        },
        "comparativo_por_mes": comparativo_por_mes,
        "serie_diaria_leads": serie_diaria_leads,
        "campanas_por_mes": campanas_por_mes,
        "detalle_diario": detalle_diario,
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
