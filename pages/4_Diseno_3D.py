import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import numpy as np
import math
import json
import re
from collections import defaultdict, deque

st.set_page_config(page_title="Diseño Cableado 3D", page_icon="📐", layout="wide")
st.title("📐 Diseño de Cableado 3D")

# ==========================================
# 0. REGLAS TÉCNICAS DE CAJAS Y CABLES (d&b)
# ==========================================
CAPACIDAD_CABLE = {
    "LK25 (12 ch)": 12,
    "NLT8 (4 ch)": 4,
    "NLT8 + BO 2xNLT4 (4 ch)": 4,
    "NLT4 (2 ch)": 2,
}

COLOR_CABLE = {
    "LK25 (12 ch)": "#38bdf8",              # Azul claro
    "NLT8 (4 ch)": "#fb923c",               # Naranja
    "NLT8 + BO 2xNLT4 (4 ch)": "#4ade80",   # Verde
    "NLT4 (2 ch)": "#e879f9",               # Magenta
}

DESEMBARCO_PLOMO = "A plomo (Sin Pick)"


def analizar_modelo_caja(part_name):
    """
    Devuelve (canales_por_caja, tipo_grupo, linkable) o (None, None, False) si es herraje/etapa.
    Reglas d&b:
      - GSL, SL-SUB, SL-GSUB, KSL-SUB, KSL-GSUB: 2 ch/caja, NUNCA linkados (linkable=False).
      - KSL, XSL, XSL-SUB, XSL-GSUB: 2 ch/caja, pueden ir en AP (1 caja/vía) o Link x2 (linkable=True).
      - Resto (V, Y, T, M4, V-SUB, etc.): 1 ch/caja, linkable=True.
    """
    p = str(part_name).upper().strip()
    ignorar = ["FRAME", "HOIST", "CHAIN", "AIMING", "ADAPTER", "CABLE", "CASE", "COVER",
               "D80", "D40", "D20", "D12", "D6", "DS10", "RACK", "BUMPER", "RIGGING"]
    if any(k in p for k in ignorar):
        return None, None, False
    if re.search(r"\bXSL-G?SUB\b", p):
        return 2, "sub", True
    if re.search(r"\b(SL|KSL|GSL)-G?SUB\b", p):
        return 2, "sub", False
    if re.search(r"\bGSL\d*", p):
        return 2, "array", False
    if re.search(r"\b(KSL|XSL)\d*", p):
        return 2, "array", True
    if any(k in p for k in ["V-SUB", "J-SUB", "B22", "B6", "B4", "Y-SUB"]):
        return 1, "sub", True
    if re.search(r"\b(V7P|V10P|V8|V12|Y7P|Y10P|Y8|Y12|T10|M4|M2|M6|E8|E12|AL60|AL90|A1|A2|J8|J12)\b", p):
        return 1, "point", True
    return None, None, False


def es_material_no_linkable(texto_material):
    t = str(texto_material).upper()
    if re.search(r"\b(SL|KSL|GSL)-G?SUB\b", t):
        return True
    if re.search(r"\bGSL\d*", t):
        return True
    return False


# ==========================================
# 1. PARSER DXF (360° / MULTI-ARRAY / DELAYS)
# ==========================================
def agrupar_arrays_por_vertices(caras, umbral_m=0.04):
    if not caras:
        return []

    vert_a_caras = defaultdict(list)
    for idx, pts in enumerate(caras):
        for p in pts:
            clave = (round(p[0] * 100), round(p[1] * 100), round(p[2] * 100))
            vert_a_caras[clave].append(idx)

    visitado = [False] * len(caras)
    bloques_caras, bloques_pts = [], []

    for i in range(len(caras)):
        if visitado[i]:
            continue
        cola = deque([i])
        visitado[i] = True
        comp = []
        while cola:
            u = cola.popleft()
            comp.append(caras[u])
            for p in caras[u]:
                clave = (round(p[0] * 100), round(p[1] * 100), round(p[2] * 100))
                for v in vert_a_caras[clave]:
                    if not visitado[v]:
                        visitado[v] = True
                        cola.append(v)
        bloques_caras.append(comp)
        bloques_pts.append(np.unique(np.array([p for f in comp for p in f]), axis=0))

    n_b = len(bloques_caras)
    vis_b = [False] * n_b
    clusters = []

    for i in range(n_b):
        if vis_b[i]:
            continue
        cola = deque([i])
        vis_b[i] = True
        grupo = []
        while cola:
            u = cola.popleft()
            grupo.extend(bloques_caras[u])
            pts_u = bloques_pts[u]
            min_u, max_u = pts_u.min(axis=0), pts_u.max(axis=0)
            for v in range(n_b):
                if vis_b[v]:
                    continue
                pts_v = bloques_pts[v]
                min_v, max_v = pts_v.min(axis=0), pts_v.max(axis=0)
                if np.any(min_u > max_v + umbral_m) or np.any(min_v > max_u + umbral_m):
                    continue
                if np.linalg.norm(pts_u[:, None, :] - pts_v[None, :, :], axis=2).min() <= umbral_m:
                    vis_b[v] = True
                    cola.append(v)
        clusters.append(grupo)

    return clusters


def parsear_dxf_arraycalc(contenido_texto, separar_suelo=False, umbral_arrays_m=0.04):
    lineas = [l.strip() for l in contenido_texto.splitlines()]
    escala = 0.001
    for i in range(len(lineas) - 2):
        if lineas[i] == "$INSUNITS":
            try:
                escala = {4: 0.001, 5: 0.01, 6: 1.0}.get(int(lineas[i + 2]), 0.001)
            except ValueError:
                pass
            break

    in_entities = False
    i = 0
    capa_caras = defaultdict(list)
    entidad_actual, capa_actual, coords = None, "0", {}

    def guardar_cara():
        if entidad_actual == "3DFACE":
            pts = []
            for base in (10, 11, 12, 13):
                if base in coords and (base + 10) in coords:
                    pts.append([
                        round(coords[base] * escala, 3),
                        round(coords[base + 10] * escala, 3),
                        round(coords.get(base + 20, 0.0) * escala, 3)
                    ])
            if len(pts) >= 3:
                capa_caras[capa_actual].append(pts)

    while i < len(lineas) - 1:
        code, val = lineas[i], lineas[i + 1]
        if code == "2" and val == "ENTITIES":
            in_entities = True
            i += 2
            continue
        if in_entities:
            if code == "0" and val == "ENDSEC":
                guardar_cara()
                break
            if code == "0":
                guardar_cara()
                entidad_actual, capa_actual, coords = val, "0", {}
            elif code == "8":
                capa_actual = val
            elif code in ("10", "20", "30", "11", "21", "31", "12", "22", "32", "13", "23", "33"):
                try:
                    coords[int(code)] = float(val)
                except ValueError:
                    pass
        i += 2

    colores_capa = {
        "Frames": "#333333", "MainArray": "#1f77b4", "SUB": "#ff7f0e",
        "PointSource": "#2ca02c", "Outfill": "#9467bd", "Delay": "#17becf"
    }
    paleta_extra = [
        "#1f77b4", "#9467bd", "#17becf", "#e377c2",
        "#38bdf8", "#a78bfa", "#34d399", "#fb7185", "#f59e0b", "#60a5fa"
    ]

    def color_de(nombre):
        for k, c in colores_capa.items():
            if k.lower() in nombre.lower():
                return c
        return "#e377c2"

    mallas_json, sistemas, ff_boxes = [], [], []
    color_idx_global = 0

    for capa, caras in sorted(capa_caras.items()):
        todos_capa = np.array([p for cara in caras for p in cara])
        if len(todos_capa) == 0:
            continue

        es_frame = "frame" in capa.lower()
        es_sub_capa = "sub" in capa.lower()

        if es_frame:
            grupos_procesar = [(capa, caras, False, False)]
        else:
            grupos_raw = agrupar_arrays_por_vertices(caras, umbral_m=umbral_arrays_m)
            volados = []
            suelo = []
            for g in grupos_raw:
                pts_g = np.array([p for f in g for p in f])
                if pts_g[:, 2].max() > 2.5:
                    volados.append(g)
                else:
                    suelo.append(g)

            grupos_procesar = []
            if volados:
                volados.sort(key=lambda g: (
                    round(np.mean([p[0] for f in g for p in f]) / 3.0),
                    round(np.mean([p[1] for f in g for p in f]), 1)
                ))
                for k, g in enumerate(volados):
                    nom = capa if len(volados) == 1 else f"{capa} #{k+1}"
                    grupos_procesar.append((nom, g, True, False))

            if suelo:
                if not es_sub_capa:
                    for g in suelo:
                        pts_g = np.array([p for f in g for p in f])
                        ff_boxes.append({
                            "pos": [
                                round(float(pts_g[:, 0].min()), 2),
                                round(float(pts_g[:, 1].mean()), 2),
                                round(float(pts_g[:, 2].mean()), 2),
                            ]
                        })
                    caras_suelo_all = [c for g in suelo for c in g]
                    grupos_procesar.append((f"{capa} (Suelo)", caras_suelo_all, False, True))
                else:
                    if separar_suelo:
                        for k, g in enumerate(suelo):
                            grupos_procesar.append((f"{capa} Suelo #{k+1}", g, False, False))
                    else:
                        caras_suelo_all = [c for g in suelo for c in g]
                        caras_l = [c for c in caras_suelo_all if np.mean([p[1] for p in c]) < 0]
                        caras_r = [c for c in caras_suelo_all if np.mean([p[1] for p in c]) >= 0]
                        if caras_l and caras_r:
                            grupos_procesar.append((f"{capa} Suelo L", caras_l, False, False))
                            grupos_procesar.append((f"{capa} Suelo R", caras_r, False, False))
                        elif caras_l:
                            grupos_procesar.append((f"{capa} Suelo", caras_l, False, False))
                        elif caras_r:
                            grupos_procesar.append((f"{capa} Suelo", caras_r, False, False))

        for nombre_sys, grupo_caras, es_volado, es_point_suelo in grupos_procesar:
            pts_c = np.array([p for cara in grupo_caras for p in cara])
            if es_frame:
                color = "#333333"
            elif es_volado:
                color = paleta_extra[color_idx_global % len(paleta_extra)]
                color_idx_global += 1
            else:
                color = color_de(capa)

            tri_verts, edge_verts = [], []
            for pts in grupo_caras:
                if len(pts) == 3:
                    tri_verts.extend(pts[0] + pts[1] + pts[2])
                elif len(pts) >= 4:
                    tri_verts.extend(pts[0] + pts[1] + pts[2])
                    tri_verts.extend(pts[0] + pts[2] + pts[3])
                for k in range(len(pts)):
                    edge_verts.extend(pts[k] + pts[(k + 1) % len(pts)])

            mallas_json.append({"name": nombre_sys, "color": color, "triangles": tri_verts, "edges": edge_verts})
            if es_frame or es_point_suelo:
                continue

            if es_volado:
                z_max = float(pts_c[:, 2].max())
                z_corte = z_max - max(0.4, (z_max - float(pts_c[:, 2].min())) * 0.25)
                top_pts = pts_c[pts_c[:, 2] >= z_corte]
                ox, oy, oz = float(top_pts[:, 0].mean()), float(top_pts[:, 1].mean()), z_max
            else:
                ox, oy, oz = float(pts_c[:, 0].min()), float(pts_c[:, 1].mean()), float(pts_c[:, 2].mean())

            if es_volado and es_sub_capa:
                tipo_dxf = "flown_sub"
            elif es_volado:
                tipo_dxf = "array"
            else:
                tipo_dxf = "sub"

            sistemas.append({
                "name": nombre_sys,
                "origin": [round(ox, 2), round(oy, 2), round(oz, 2)],
                "color": color,
                "flown": es_volado,
                "tipo": tipo_dxf,
                "side": "L" if oy < 0 else "R",
                "abs_y": abs(oy),
                "mean_x": round(ox, 2),
                "motors": 2 if es_volado else 0,
            })

    ff_boxes.sort(key=lambda b: b["pos"][1])
    for idx_ff, b in enumerate(ff_boxes):
        b["label"] = f"FF{idx_ff + 1}"

    return mallas_json, sistemas, ff_boxes


# ==========================================
# 2. PARSER CSV + AUTO-NOMBRADO (100% HANGS)
# ==========================================
def leer_csv_arraycalc(archivo):
    archivo.seek(0)
    df = pd.read_csv(archivo, sep=";")
    df["Total_num"] = pd.to_numeric(df["Total"], errors="coerce")
    origen_actual, origenes = "", []
    for _, row in df.iterrows():
        if pd.notna(row["Origin"]) and str(row["Origin"]).strip() != "--":
            origen_actual = str(row["Origin"]).strip()
        origenes.append(origen_actual)
    df["Bloque"] = origenes
    limpio = df[df["Total_num"].notna()][["Bloque", "d&b Part no.", "Part name", "Total_num"]].copy()
    limpio.rename(columns={"Total_num": "Cantidad"}, inplace=True)
    limpio["Cantidad"] = limpio["Cantidad"].astype(int)

    mask_amps = limpio["Part name"].astype(str).str.upper().str.match(r"^D(80|40|20|12|6)\b")
    amps_df = limpio[mask_amps]
    etapas_detalle = amps_df.groupby("Part name")["Cantidad"].sum().to_dict()
    total_etapas = int(amps_df["Cantidad"].sum())

    bloques = []
    for bloque_nom, grp in limpio.groupby("Bloque", sort=False):
        if bloque_nom.lower() == "devices":
            continue
        es_volado_csv = grp["Part name"].astype(str).str.upper().str.contains("FLYING FRAME|HOIST").any() or ("delay" in bloque_nom.lower())
        cajas_bloque = []
        for _, r in grp.iterrows():
            ch, tipo, linkable = analizar_modelo_caja(r["Part name"])
            if ch is not None:
                cajas_bloque.append({
                    "modelo": r["Part name"], "cantidad": int(r["Cantidad"]),
                    "ch": ch, "tipo": tipo, "linkable": linkable
                })
        if not cajas_bloque:
            continue
        tiene_array = any(c["tipo"] == "array" for c in cajas_bloque)
        tiene_sub = any(c["tipo"] == "sub" for c in cajas_bloque)
        if tiene_array:
            tipo_blq = "array"
        elif tiene_sub and es_volado_csv:
            tipo_blq = "flown_sub"
        elif tiene_sub:
            tipo_blq = "sub"
        else:
            tipo_blq = "point"
        bloques.append({"bloque": bloque_nom, "tipo": tipo_blq, "cajas": cajas_bloque})

    return {"etapas_total": total_etapas, "etapas_detalle": etapas_detalle, "bloques": bloques}


def generar_touring_desde_csv(total_etapas):
    if not total_etapas or total_etapas <= 0:
        total_etapas = 12
    et_l = math.ceil(total_etapas / 2)
    et_r = total_etapas - et_l

    filas = []
    for lado, et_lado, y_base, paso_y in [("L", et_l, -9.5, -0.9), ("R", et_r, 9.5, 0.9)]:
        rest = et_lado
        idx = 1
        while rest > 0:
            n = min(3, rest)
            filas.append({
                "Touring": f"Touring {lado}{idx}",
                "Etapas": n,
                "X": -4.0,
                "Y": round(y_base + (idx - 1) * paso_y, 1),
                "Z": 0.0
            })
            rest -= n
            idx += 1
    return pd.DataFrame(filas)


def cruzar_dxf_y_csv(sistemas_dxf, csv_info, racks_df):
    sistemas = [dict(s) for s in sistemas_dxf]
    racks_l = [{"name": r["Touring"], "libres": int(r["Etapas"]) * 4} for _, r in racks_df.iterrows() if float(r["Y"]) < 0]
    racks_r = [{"name": r["Touring"], "libres": int(r["Etapas"]) * 4} for _, r in racks_df.iterrows() if float(r["Y"]) >= 0]
    if not racks_l:
        racks_l = [{"name": racks_df.iloc[0]["Touring"], "libres": int(racks_df.iloc[0]["Etapas"]) * 4}]
    if not racks_r:
        racks_r = [{"name": racks_df.iloc[-1]["Touring"], "libres": int(racks_df.iloc[-1]["Etapas"]) * 4}]

    def asignar_rack(lado, ch_necesarios):
        pool = racks_l if lado == "L" else racks_r
        for rk in pool:
            if rk["libres"] >= ch_necesarios:
                rk["libres"] -= ch_necesarios
                return rk["name"]
        mejor = max(pool, key=lambda x: x["libres"])
        mejor["libres"] -= ch_necesarios
        return mejor["name"]

    ff_meta = {"nombre": "Frontfill", "modelo": "Frontfill", "ch_caja": 1}

    if csv_info is None or not csv_info["bloques"]:
        filas = []
        for s in sistemas:
            ch_c = 2
            cajas = 8 if s["tipo"] == "array" else 4
            modo_def = "1 caja/vía (Fijo)" if s["tipo"] in ("sub", "flown_sub") else "AP (1 caja/vía)"
            cable = "LK25 (12 ch)" if s["flown"] else "NLT8 + BO 2xNLT4 (4 ch)"
            ch_req = cajas * ch_c
            filas.append({
                "Sistema": s["name"], "Material": f"{cajas}× cajas", "Cajas": cajas, "ch_caja": ch_c,
                "Modo": modo_def, "Touring": asignar_rack(s["side"], ch_req), "Cable": cable
            })
        return sistemas, pd.DataFrame(filas), ff_meta

    bloques_point = [b for b in csv_info["bloques"] if b["tipo"] == "point"]
    if bloques_point:
        b_ff = bloques_point[0]
        mods = "/".join(dict.fromkeys(c["modelo"] for c in b_ff["cajas"]))
        ff_meta = {"nombre": b_ff["bloque"], "modelo": mods, "ch_caja": b_ff["cajas"][0]["ch"]}

    ch_fijos = sum(c["cantidad"] * c["ch"] for b in csv_info["bloques"] for c in b["cajas"] if not c["linkable"])
    ch_linkables_ap = sum(c["cantidad"] * c["ch"] for b in csv_info["bloques"] for c in b["cajas"] if c["linkable"])
    cap_csv = csv_info["etapas_total"] * 4 if csv_info["etapas_total"] > 0 else 999
    modo_linkables_auto = "AP (1 caja/vía)" if (ch_fijos + ch_linkables_ap) <= cap_csv else "Link x2"

    bloques_por_tipo = defaultdict(list)
    for b in csv_info["bloques"]:
        bloques_por_tipo[b["tipo"]].append(b)

    if not bloques_por_tipo["flown_sub"] and any(s["tipo"] == "flown_sub" for s in sistemas):
        bloques_por_tipo["flown_sub"] = [
            b for b in bloques_por_tipo["sub"]
            if any(c["tipo"] == "sub" for c in b["cajas"])
        ]

    filas = []
    nombres_usados = set()

    def nombre_unico(base):
        if base not in nombres_usados:
            nombres_usados.add(base)
            return base
        k = 2
        while f"{base} #{k}" in nombres_usados:
            k += 1
        res = f"{base} #{k}"
        nombres_usados.add(res)
        return res

    for tipo in ("array", "flown_sub", "sub"):
        dxf_tipo = [s for s in sistemas if s["tipo"] == tipo]
        if not dxf_tipo:
            continue
        blqs = bloques_por_tipo.get(tipo, [])
        dxf_tipo.sort(key=lambda x: (round(x["mean_x"] / 3.0), x["origin"][1]))

        if not blqs:
            for s in dxf_tipo:
                s["name"] = nombre_unico(f"{s['name']} ({s['side']})")
                cajas = 6 if tipo == "array" else 4
                ch_c = 2
                modo_fila = "1 caja/vía (Fijo)" if tipo in ("sub", "flown_sub") else modo_linkables_auto
                ch_req = math.ceil(cajas / 2) * ch_c if modo_fila == "Link x2" else cajas * ch_c
                cable_sug = "LK25 (12 ch)" if (s["flown"] and ch_req > 4) else ("NLT8 (4 ch)" if s["flown"] else "NLT8 + BO 2xNLT4 (4 ch)")
                filas.append({
                    "Sistema": s["name"], "Material": f"{cajas}× cajas", "Cajas": cajas, "ch_caja": ch_c,
                    "Modo": modo_fila, "Touring": asignar_rack(s["side"], ch_req), "Cable": cable_sug
                })
            continue

        n_dxf = len(dxf_tipo)
        n_blq = len(blqs)
        buckets = [[] for _ in range(n_blq)]
        for i_d, s in enumerate(dxf_tipo):
            b_idx = min(n_blq - 1, (i_d * n_blq) // n_dxf)
            buckets[b_idx].append(s)

        for b_idx, b in enumerate(blqs):
            hangs_asignados = buckets[b_idx]
            if not hangs_asignados:
                continue
            n_hangs = len(hangs_asignados)

            grupos_submodelo = defaultdict(lambda: {"modelos": [], "cant": 0, "ch": 2, "es_sub": False, "linkable": True})
            for c in b["cajas"]:
                clave = ("sub" if c["tipo"] == "sub" else "main", c["ch"], c["linkable"])
                g = grupos_submodelo[clave]
                g["modelos"].append(c["modelo"])
                g["cant"] += c["cantidad"]
                g["ch"] = c["ch"]
                g["es_sub"] = (c["tipo"] == "sub")
                g["linkable"] = c["linkable"]

            for h_i, sys_target in enumerate(hangs_asignados):
                etiqueta_lado = sys_target["side"]
                base_nom = f"{b['bloque']} {etiqueta_lado}" if n_hangs <= 2 else f"{b['bloque']} #{h_i+1} ({etiqueta_lado})"
                sys_target["name"] = nombre_unico(base_nom)

                for (_, ch_c, linkable), g in grupos_submodelo.items():
                    base_q = g["cant"] // n_hangs
                    resto = g["cant"] % n_hangs
                    n_cajas_hang = base_q + (1 if h_i < resto else 0)
                    if n_cajas_hang <= 0:
                        continue
                    etiqueta_mod = "/".join(dict.fromkeys(g["modelos"]))
                    modo_fila = modo_linkables_auto if linkable else "1 caja/vía (Fijo)"
                    ch_req = math.ceil(n_cajas_hang / 2) * ch_c if modo_fila == "Link x2" else n_cajas_hang * ch_c

                    if sys_target["flown"]:
                        cable_sug = "LK25 (12 ch)" if ch_req > 4 else "NLT8 (4 ch)"
                    else:
                        cable_sug = "NLT8 + BO 2xNLT4 (4 ch)"

                    filas.append({
                        "Sistema": sys_target["name"],
                        "Material": f"{n_cajas_hang}× {etiqueta_mod}",
                        "Cajas": n_cajas_hang,
                        "ch_caja": ch_c,
                        "Modo": modo_fila,
                        "Touring": asignar_rack(sys_target["side"], ch_req),
                        "Cable": cable_sug
                    })

    return sistemas, pd.DataFrame(filas), ff_meta


# ==========================================
# 3. BARRA LATERAL: CARGAR PROYECTO O ARCHIVOS NUEVOS
# ==========================================
with st.sidebar:
    st.header("💾 1. Cargar Proyecto Guardado")
    archivo_proyecto = st.file_uploader("Abrir diseño (.json)", type=["json"])

    proyecto_cargado = None
    if archivo_proyecto is not None:
        try:
            proyecto_cargado = json.loads(archivo_proyecto.getvalue().decode("utf-8"))
        except Exception as e:
            st.error(f"Error leyendo el archivo JSON: {e}")

    st.markdown("---")
    st.header("📂 2. Nuevo Diseño (ArrayCalc)")
    archivo_dxf = st.file_uploader("Geometría (.dxf)", type=["dxf"])
    archivo_csv = st.file_uploader("PartsList / PartsDetailed (.csv)", type=["csv"])
    umbral_cm = st.number_input("Separación mín. entre arrays DXF (cm)", min_value=1, max_value=30, value=4, step=1)
    separar_suelo = st.checkbox("Separar cada sub de suelo", value=False)

    stg_def = proyecto_cargado.get("stage", {}) if proyecto_cargado else {}
    mrg_def = proyecto_cargado.get("margins", {}) if proyecto_cargado else {}
    proj_tag = archivo_proyecto.name if archivo_proyecto is not None else "NEW"

    st.markdown("---")
    st.header("🎭 3. Escenario")
    c1, c2, c3 = st.columns(3)
    esc_ancho_y = c1.number_input("Ancho Y", value=float(stg_def.get("anchoY", 16.0)), step=1.0, key=f"ey_{proj_tag}")
    esc_fondo_x = c2.number_input("Fondo X", value=float(stg_def.get("fondoX", 10.0)), step=1.0, key=f"ex_{proj_tag}")
    esc_alto_z = c3.number_input("Alto Z", value=float(stg_def.get("altoZ", 1.2)), step=0.2, key=f"ez_{proj_tag}")

    st.markdown("---")
    st.header("🔌 4. Márgenes y Regla Motores")
    margen_coca = st.number_input("Coca / peinado (m)", value=float(mrg_def.get("coca", 4.0)), step=0.5, key=f"mc_{proj_tag}")
    seno_pick = st.number_input("Comba Pick / Salto (m)", value=float(mrg_def.get("senoPick", 1.5)), step=0.5, key=f"sp_{proj_tag}")
    margen_motor = st.number_input("Margen en punto de motor (m)", value=float(mrg_def.get("motor", 1.0)), step=0.5, key=f"mm_{proj_tag}")
    regla_resto_mot = st.selectbox(
        "Motores sobrantes en zona (ej. 6 = 4 + 2)",
        [
            "Auto: 2 CEE directos (pasan a Soca si añades Pick/Truss)",
            "Todo Socapex (dejar 2 vías libres de spare)"
        ],
        index=0,
        key=f"rm_{proj_tag}"
    )
    default_soca_policy = "auto_cee_then_soca" if "Auto" in regla_resto_mot else "all_soca"

# ==========================================
# 4. ESTADO VACÍO vs PROYECTO CARGADO (.json o .dxf+.csv)
# ==========================================
saved_state_3d = None
nombre_proyecto = "Diseno_3D"

if proyecto_cargado is None and archivo_dxf is None:
    st.info("📂 Sube un **.dxf** (+ **.csv**) para crear un diseño nuevo, o abre un proyecto guardado (**.json**) en la barra lateral.")
    mallas_dxf = []
    sistemas_base = []
    racks_list = []
    tiradas_3d = []
    ff_payload = None
    motor_distros = []
else:
    if proyecto_cargado is not None:
        combo_id = f"JSON__{archivo_proyecto.name}__{proyecto_cargado.get('savedAt', '')}"
        nombre_proyecto = archivo_proyecto.name.rsplit(".", 1)[0]
        mallas_dxf = proyecto_cargado.get("meshes", [])
        ff_loaded = proyecto_cargado.get("frontfill")
        ff_boxes = ff_loaded.get("boxes", []) if ff_loaded else []
        motor_distros = proyecto_cargado.get("motorDistros", [])
        saved_state_3d = {
            "picks": proyecto_cargado.get("picks", []),
            "trusses": proyecto_cargado.get("trusses", []),
            "socaBreakoutsList": proyecto_cargado.get("socaBreakoutsList", None),
            "motorConfigs": proyecto_cargado.get("motorConfigs", {}),
            "layers": proyecto_cargado.get("layers", None),
            "camera": proyecto_cargado.get("camera", None),
        }

        if st.session_state.get("combo_id") != combo_id:
            racks_in = proyecto_cargado.get("racks", [])
            st.session_state.df_touring_v5 = pd.DataFrame([
                {
                    "Touring": r["name"], "Etapas": int(r.get("amps", 3)),
                    "X": float(r["pos"][0]), "Y": float(r["pos"][1]), "Z": float(r["pos"][2])
                }
                for r in racks_in
            ]) if racks_in else generar_touring_desde_csv(12)

            runs_in = proyecto_cargado.get("runs", [])
            st.session_state.df_tiradas_v5 = pd.DataFrame([
                {
                    "Sistema": r["system"],
                    "Material": r.get("modelo", ""),
                    "Cajas": int(r.get("cajas", 1)),
                    "ch_caja": int(r.get("ch_caja", 2)),
                    "Modo": r.get("modo", "AP (1 caja/vía)"),
                    "Touring": r["rack"],
                    "Cable": r["cableType"],
                }
                for r in runs_in
            ]) if runs_in else pd.DataFrame(columns=["Sistema", "Material", "Cajas", "ch_caja", "Modo", "Touring", "Cable"])

            st.session_state.saved_routes_v5 = {
                idx: {"route": r.get("route", []), "dropT": float(r.get("dropT", 1.0))}
                for idx, r in enumerate(runs_in)
            }
            st.session_state.sistemas_v5 = proyecto_cargado.get("systems", [])
            st.session_state.ff_meta_v5 = {
                "nombre": "Frontfill",
                "modelo": ff_loaded.get("modelo", "Frontfill") if ff_loaded else "Frontfill",
                "ch_caja": 1,
                "saved_ff": ff_loaded
            }
            st.session_state.combo_id = combo_id

        st.info(f"💾 **Proyecto cargado:** `{archivo_proyecto.name}` · Sistemas ({len(st.session_state.sistemas_v5)}), Trusses ({len(saved_state_3d['trusses'])}), Picks ({len(saved_state_3d['picks'])}) restaurados.")
    else:
        csv_name = archivo_csv.name if archivo_csv is not None else "NOCSV"
        combo_id = f"{archivo_dxf.name}__{csv_name}__{separar_suelo}__{umbral_cm}"
        nombre_proyecto = archivo_dxf.name.rsplit(".", 1)[0]

        mallas_dxf, sistemas_raw, ff_boxes = parsear_dxf_arraycalc(
            archivo_dxf.getvalue().decode("utf-8", errors="replace"),
            separar_suelo=separar_suelo,
            umbral_arrays_m=umbral_cm / 100.0
        )
        csv_info = leer_csv_arraycalc(archivo_csv) if archivo_csv is not None else None

        if st.session_state.get("combo_id") != combo_id:
            etapas_ini = csv_info["etapas_total"] if csv_info else 12
            st.session_state.df_touring_v5 = generar_touring_desde_csv(etapas_ini)
            sistemas_nombrados, df_tir_ini, ff_meta = cruzar_dxf_y_csv(sistemas_raw, csv_info, st.session_state.df_touring_v5)
            st.session_state.sistemas_v5 = sistemas_nombrados
            st.session_state.df_tiradas_v5 = df_tir_ini
            st.session_state.saved_routes_v5 = {}
            st.session_state.ff_meta_v5 = ff_meta
            st.session_state.combo_id = combo_id

        n_volados = sum(1 for s in st.session_state.sistemas_v5 if s.get("flown"))
        if csv_info is not None:
            et_txt = " + ".join(f"{v}× {k}" for k, v in csv_info["etapas_detalle"].items())
            ff_txt = f" · Frontfill: **{len(ff_boxes)}× {st.session_state.ff_meta_v5['modelo']}**" if ff_boxes else ""
            st.info(f"📦 **CSV:** {et_txt} ({csv_info['etapas_total']*4} ch) · **DXF:** {n_volados} sistemas volados detectados{ff_txt}")
        else:
            st.info(f"📐 **DXF cargado:** {n_volados} sistemas volados detectados (sin CSV asociado).")

    sistemas_base = st.session_state.sistemas_v5
    sistemas_dict = {s["name"]: s for s in sistemas_base}
    nombres_sistemas = list(sistemas_dict.keys())
    ff_meta = st.session_state.ff_meta_v5
    saved_routes_map = st.session_state.get("saved_routes_v5", {})

    with st.expander("🎛️ Ajustar Touring Racks, Patch de Arrays/Subs y Gestión de Frontfill", expanded=False):
        c_rk, c_pt = st.columns([0.9, 1.8])
        with c_rk:
            st.caption("**Touring Racks**:")
            df_touring_edit = st.data_editor(
                st.session_state.df_touring_v5,
                num_rows="dynamic",
                use_container_width=True,
                key=f"ed_rk_{combo_id}",
                column_config={
                    "Touring": st.column_config.TextColumn("Touring"),
                    "Etapas": st.column_config.NumberColumn("Etapas", min_value=1, max_value=12, step=1),
                    "X": st.column_config.NumberColumn("X", step=0.5),
                    "Y": st.column_config.NumberColumn("Y", step=0.5),
                    "Z": st.column_config.NumberColumn("Z", step=0.5),
                }
            )

        racks_list = []
        for _, r in df_touring_edit.iterrows():
            if pd.notna(r["Touring"]) and str(r["Touring"]).strip():
                et = int(r["Etapas"]) if pd.notna(r["Etapas"]) else 3
                racks_list.append({
                    "name": str(r["Touring"]).strip(),
                    "amps": et,
                    "channels": et * 4,
                    "pos": [float(r["X"]), float(r["Y"]), float(r["Z"])]
                })
        nombres_racks = [r["name"] for r in racks_list] if racks_list else ["Touring L1"]

        with c_pt:
            st.caption("**Arrays, Delays y Subs** (100% de los sistemas DXF incluidos; >4 ch en volados prioriza LK25):")
            df_tiradas_edit = st.data_editor(
                st.session_state.df_tiradas_v5,
                num_rows="dynamic",
                use_container_width=True,
                key=f"ed_tir_{combo_id}",
                column_config={
                    "Sistema": st.column_config.SelectboxColumn("Sistema", options=nombres_sistemas, required=True),
                    "Material": st.column_config.TextColumn("Material"),
                    "Cajas": st.column_config.NumberColumn("Cajas", min_value=1, max_value=48, step=1),
                    "ch_caja": st.column_config.NumberColumn("ch/caja", min_value=1, max_value=2, step=1),
                    "Modo": st.column_config.SelectboxColumn("Modo", options=["1 caja/vía (Fijo)", "AP (1 caja/vía)", "Link x2"], required=True),
                    "Touring": st.column_config.SelectboxColumn("Touring", options=nombres_racks, required=True),
                    "Cable": st.column_config.SelectboxColumn("Cable", options=list(CAPACIDAD_CABLE.keys()), required=True),
                }
            )

        ff_payload = None
        if ff_boxes:
            st.markdown("---")
            n_ff = len(ff_boxes)
            st.caption(f"**🔊 Gestión de Frontfill ({n_ff}× {ff_meta['modelo']} detectados de L a R):**")
            f1, f2, f3 = st.columns([1.4, 1.0, 1.2])
            modos_ff = ["Cajetines NL8 (In/Thru + 4×NLT4)", "Directo + Link NLT4 (Simétrico)"]
            saved_ff = ff_meta.get("saved_ff")
            if saved_ff:
                idx_modo_def = 0 if saved_ff.get("mode") == "cajetines" else 1
                rack_ff_def = saved_ff.get("rack") if saved_ff.get("rack") in nombres_racks else nombres_racks[0]
            else:
                idx_modo_def = 0 if n_ff > 2 else 1
                racks_l_noms = [r["name"] for r in racks_list if r["pos"][1] < 0]
                rack_ff_def = racks_l_noms[-1] if racks_l_noms else nombres_racks[0]

            ff_modo = f1.selectbox("Topología Frontfill", modos_ff, index=idx_modo_def, key=f"ff_modo_{combo_id}")
            ff_rack = f2.selectbox("Touring origen Frontfill", nombres_racks, index=nombres_racks.index(rack_ff_def), key=f"ff_rk_{combo_id}")
            ff_pares_txt = ", ".join(
                f"Ch{k+1}: {k+1}-{n_ff-k}" if (k + 1) != (n_ff - k) else f"Ch{k+1}: {k+1}"
                for k in range(math.ceil(n_ff / 2))
            )
            f3.markdown(f"**Emparejamiento simétrico:**\n`{ff_pares_txt}`")

    canales_por_rack = defaultdict(int)
    tiradas_3d = []

    for idx, row in df_tiradas_edit.iterrows():
        sis = row.get("Sistema")
        rk = row.get("Touring")
        cajas = row.get("Cajas")
        ch_c = row.get("ch_caja")
        modo = row.get("Modo")
        cable = row.get("Cable")
        mat = row.get("Material") or ""

        if not sis or sis not in sistemas_dict or not rk or pd.isna(cajas) or pd.isna(ch_c) or not cable:
            continue

        cajas = int(cajas)
        ch_c = int(ch_c)

        if es_material_no_linkable(mat):
            modo_real = "1 caja/vía (Fijo)"
            canales_req = cajas * ch_c
        else:
            modo_real = str(modo)
            canales_req = math.ceil(cajas / 2) * ch_c if modo_real == "Link x2" else cajas * ch_c

        num_mangueras = math.ceil(canales_req / CAPACIDAD_CABLE[cable])
        breakouts = num_mangueras if "BO" in cable else 0
        canales_por_rack[rk] += canales_req
        sr = saved_routes_map.get(int(idx), {})

        tiradas_3d.append({
            "id": int(idx),
            "system": sis,
            "rack": rk,
            "route": sr.get("route", []),
            "dropT": sr.get("dropT", 1.0),
            "cajas": cajas,
            "ch_caja": ch_c,
            "modelo": str(mat),
            "modo": modo_real,
            "channels": canales_req,
            "cableType": cable,
            "cableCount": num_mangueras,
            "breakouts": breakouts,
            "color": COLOR_CABLE.get(cable, "#ffffff"),
        })

    if ff_boxes:
        n_ff = len(ff_boxes)
        ff_ch_req = math.ceil(n_ff / 2) * int(ff_meta.get("ch_caja", 1))
        canales_por_rack[ff_rack] += ff_ch_req

        saved_ff = ff_meta.get("saved_ff")
        if saved_ff and saved_ff.get("caj1") and saved_ff.get("caj2"):
            caj1_obj = saved_ff["caj1"]
            caj2_obj = saved_ff["caj2"]
        else:
            mitad = math.ceil(n_ff / 2)
            cajas_l = ff_boxes[:mitad]
            cajas_r = ff_boxes[mitad:]

            def calc_pos_cajetin(grupo, fallback_y):
                if not grupo:
                    return [-1.0, fallback_y, 0.0]
                xs = [b["pos"][0] for b in grupo]
                ys = [b["pos"][1] for b in grupo]
                return [round(min(xs) - 1.2, 2), round(float(np.mean(ys)), 2), 0.0]

            rk_obj = next((r for r in racks_list if r["name"] == ff_rack), racks_list[0])
            origen_en_r = rk_obj["pos"][1] > 0

            if origen_en_r and cajas_r:
                caj1_obj = {"name": "Cajetín FF1 (R)", "pos": calc_pos_cajetin(cajas_r, 4.0), "side": "R"}
                caj2_obj = {"name": "Cajetín FF2 (L)", "pos": calc_pos_cajetin(cajas_l, -4.0), "side": "L"}
            else:
                caj1_obj = {"name": "Cajetín FF1 (L)", "pos": calc_pos_cajetin(cajas_l, -4.0), "side": "L"}
                caj2_obj = {"name": "Cajetín FF2 (R)", "pos": calc_pos_cajetin(cajas_r, 4.0), "side": "R"}

        ff_payload = {
            "enabled": True,
            "mode": "cajetines" if "Cajetines" in ff_modo else "directo",
            "rack": ff_rack,
            "modelo": ff_meta["modelo"],
            "channels": ff_ch_req,
            "boxes": ff_boxes,
            "caj1": caj1_obj,
            "caj2": caj2_obj,
            "trunksCount": math.ceil(ff_ch_req / 4),
        }

    if proyecto_cargado is None or not motor_distros:
        racks_l_pos = [r["pos"] for r in racks_list if r["pos"][1] < 0]
        racks_r_pos = [r["pos"] for r in racks_list if r["pos"][1] >= 0]
        pos_ml = [racks_l_pos[0][0] - 1.1, racks_l_pos[0][1], 0.0] if racks_l_pos else [-5.2, -9.5, 0.0]
        pos_mr = [racks_r_pos[0][0] - 1.1, racks_r_pos[0][1], 0.0] if racks_r_pos else [-5.2, 9.5, 0.0]
        motor_distros = [
            {"name": "Control Motores L", "side": "L", "pos": [round(v, 2) for v in pos_ml]},
            {"name": "Control Motores R", "side": "R", "pos": [round(v, 2) for v in pos_mr]},
        ]

    sobrecargas = []
    total_usados, total_cap = 0, 0
    for rk in racks_list:
        us = canales_por_rack.get(rk["name"], 0)
        rk["usedChannels"] = us
        total_usados += us
        total_cap += rk["channels"]
        if us > rk["channels"]:
            sobrecargas.append(f"{rk['name']} ({us}/{rk['channels']} ch)")

    if sobrecargas:
        st.warning(f"⚠️ **Canales excedidos ({total_usados}/{total_cap} ch):** {', '.join(sobrecargas)} — abre el desplegable superior para repartir o añadir Touring.")
    else:
        st.success(f"✅ **Patch cuadrado:** {total_usados}/{total_cap} canales usados en {len(racks_list)} Touring Racks.")

# ==========================================
# 5. VISOR 3D (CAJETINES ANCLADOS A FRAME/TRUSS/PICK + AUTO CEE->SOCA)
# ==========================================
payload = {
    "projectName": nombre_proyecto,
    "stage": {"anchoY": esc_ancho_y, "fondoX": esc_fondo_x, "altoZ": esc_alto_z},
    "margenCoca": margen_coca,
    "senoPick": seno_pick,
    "margenMotor": margen_motor,
    "defaultSocaPolicy": default_soca_policy,
    "plomoLabel": DESEMBARCO_PLOMO,
    "meshes": mallas_dxf,
    "racks": racks_list,
    "motorDistros": motor_distros,
    "picks": [],
    "systems": sistemas_base,
    "runs": tiradas_3d,
    "frontfill": ff_payload,
    "savedState": saved_state_3d
}
payload_json = json.dumps(payload)
hay_datos_js = "true" if (len(tiradas_3d) > 0 or ff_payload is not None) else "false"

html_threejs = f"""
<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }}
  body {{ background: #141820; color: #f0f4f8; overflow: hidden; }}
  #container {{ position: relative; width: 100vw; height: 780px; }}
  canvas {{ display: block; width: 100%; height: 100%; }}
  .hud {{
    position: absolute; background: rgba(20, 24, 32, 0.92);
    border: 1px solid rgba(255,255,255,0.16); border-radius: 8px;
    padding: 8px 10px; backdrop-filter: blur(6px); font-size: 12px;
  }}
  #hud-help {{ top: 12px; left: 12px; max-width: 420px; z-index: 25; line-height: 1.45; }}
  #hud-views {{ top: 12px; right: 12px; display: flex; gap: 5px; flex-wrap: wrap; max-width: calc(100vw - 210px); justify-content: flex-end; z-index: 15; }}
  #hud-layers {{ top: 58px; right: 12px; width: 255px; display: none; z-index: 30; line-height: 1.5; }}
  #hud-selected {{ bottom: 12px; left: 12px; width: 410px; max-height: 540px; overflow-y: auto; display: none; z-index: 20; line-height: 1.45; }}
  #hud-table {{ bottom: 12px; right: 12px; max-width: 680px; z-index: 15; }}
  button {{
    background: #263042; color: #fff; border: 1px solid #3c4b66;
    border-radius: 5px; padding: 4px 8px; cursor: pointer; font-size: 11px; font-weight: 600;
  }}
  button:hover {{ background: #374660; }}
  button.primary {{ background: #0284c7; border-color: #38bdf8; }}
  button.primary:hover {{ background: #0369a1; }}
  button.truss-btn {{ background: #6d28d9; border-color: #a78bfa; }}
  button.truss-btn:hover {{ background: #5b21b6; }}
  button.layer-btn {{ background: #0f766e; border-color: #2dd4bf; }}
  button.layer-btn:hover {{ background: #115e59; }}
  button.save-btn {{ background: #1d4ed8; border-color: #60a5fa; }}
  button.save-btn:hover {{ background: #1e40af; }}
  button.png-btn {{ background: #7e22ce; border-color: #c084fc; }}
  button.png-btn:hover {{ background: #6b21a8; }}
  button.motor-btn {{ background: #c2410c; border-color: #fb923c; }}
  button.motor-btn:hover {{ background: #9a3412; }}
  button.active {{ background: #0ea5e9; border-color: #7dd3fc; }}
  button.success {{ background: #15803d; border-color: #4ade80; }}
  button.success:hover {{ background: #166534; }}
  button.danger {{ background: #991b1b; border-color: #f87171; }}
  button.danger:hover {{ background: #7f1d1d; }}
  .btn-row {{ display: flex; gap: 5px; flex-wrap: wrap; margin-top: 6px; align-items: center; }}
  .ctrl-row {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; margin-top: 6px; padding-top: 5px; border-top: 1px solid rgba(255,255,255,0.08); }}
  .layer-item {{ display: flex; align-items: center; gap: 8px; padding: 3px 0; cursor: pointer; user-select: none; font-size: 12px; }}
  .layer-item input {{ accent-color: #2dd4bf; cursor: pointer; width: 14px; height: 14px; }}
  .pill {{ display: inline-block; padding: 1px 6px; border-radius: 4px; background: #334155; font-size: 11px; font-weight: 600; }}
  .warn-txt {{ color: #fbbf24; font-weight: 600; font-size: 11px; }}
  select {{
    background: #1e293b; color: #fff; border: 1px solid #475569;
    border-radius: 5px; padding: 4px 6px; font-size: 11px; margin-top: 6px; width: 100%;
  }}
  input[type=range] {{ width: 100%; margin-top: 4px; accent-color: #a78bfa; cursor: pointer; }}
  table {{ width: 100%; border-collapse: collapse; margin-top: 6px; font-size: 11px; }}
  th, td {{ text-align: left; padding: 4px 6px; border-bottom: 1px solid rgba(255,255,255,0.1); }}
  th {{ color: #9fb3c8; font-weight: 600; }}
  .badge {{ display: inline-block; padding: 1px 6px; border-radius: 4px; background: #1f77b4; font-weight: 700; white-space: nowrap; }}
</style>
<script type="importmap">
{{
  "imports": {{
    "three": "https://unpkg.com/three@0.160.0/build/three.module.js",
    "three/addons/": "https://unpkg.com/three@0.160.0/examples/jsm/"
  }}
}}
</script>
</head>
<body>
<div id="container">
  <div id="hud-help" class="hud">
    <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; cursor:pointer;" onclick="toggleHelp()">
      <b>❓ Ayuda y Leyenda</b>
      <button id="btn-toggle-help" type="button" style="padding:2px 6px;">➕</button>
    </div>
    <div id="hud-help-body" style="display:none; margin-top:6px; border-top:1px solid rgba(255,255,255,0.1); padding-top:6px;">
      • <b>Cajetines Soca (<span style="color:#f97316;">■ naranja</span>)</b>: siempre anclados a un Frame, Pick o Truss (nunca en el aire).<br>
      • <b>Regla Auto (6 mot = 4+2):</b> sin Pick/Truss van 1 Soca + 2 CEE directos; si añades Pick o Truss pasan automáticamente a <b>2× Socapex</b>.<br>
      • <b>Clic en punto motor (<span style="color:#ef4444;">● rojo</span>)</b> → cambiar Cajetín, pasar por Pick/Truss o dejar en <b>Spare</b>.<br>
      • <b>Audio:</b>
        <span style="color:#38bdf8;">■ LK25</span> &nbsp;
        <span style="color:#fb923c;">■ NLT8</span> &nbsp;
        <span style="color:#2dd4bf;">■ NL8</span> &nbsp;
        <span style="color:#4ade80;">■ NLT8+BO</span> &nbsp;
        <span style="color:#e879f9;">■ NLT4</span><br>
      • <b>Motores:</b>
        <span style="color:#eab308;">■ Socapex (4 mot)</span> &nbsp;
        <span style="color:#ef4444;">■ CEE16A Rojo</span> &nbsp;
        <span style="color:#94a3b8;">● Spare</span>
    </div>
  </div>

  <div id="hud-views" class="hud">
    <button onclick="setView('foh')">Vista FOH</button>
    <button onclick="setView('top')">Planta</button>
    <button onclick="setView('side')">Lateral</button>
    <button onclick="toggleWireframe()">Sólido/CAD</button>
    <button class="layer-btn" id="btn-capas" onclick="toggleLayersMenu()">👁️ Capas</button>
    <button class="save-btn" id="btn-save" onclick="saveProjectJSON()">💾 Guardar</button>
    <button class="png-btn" id="btn-png" onclick="exportPNG()">📷 PNG</button>
    <button class="success" id="btn-export" onclick="exportReportCSV()">📥 CSV</button>
  </div>

  <div id="hud-layers" class="hud">
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:6px;">
      <b>👁️ Capas visibles</b>
      <button onclick="toggleLayersMenu()" style="padding:2px 6px;">✕</button>
    </div>
    <label class="layer-item"><input type="checkbox" id="lyr-sistema" checked onchange="setLayer('sistema', this.checked)"> 🔊 Sistema (Cajas DXF)</label>
    <label class="layer-item"><input type="checkbox" id="lyr-audio" checked onchange="setLayer('audio', this.checked)"> 🔌 Cableado Audio + FF</label>
    <label class="layer-item"><input type="checkbox" id="lyr-racks" checked onchange="setLayer('racks', this.checked)"> 🎛️ Touring Racks</label>
    <label class="layer-item"><input type="checkbox" id="lyr-trusses" checked onchange="setLayer('trusses', this.checked)"> 🏗️ Trusses y Picks</label>
    <label class="layer-item"><input type="checkbox" id="lyr-motores" checked onchange="setLayer('motores', this.checked)"> ⛓️ Motores y Socapex</label>
    <label class="layer-item"><input type="checkbox" id="lyr-escenario" checked onchange="setLayer('escenario', this.checked)"> 🎭 Escenario</label>

    <div class="ctrl-row" style="flex-direction:column; align-items:stretch; gap:4px; margin-top:8px;">
      <span style="color:#9fb3c8; font-size:11px;">Vistas rápidas:</span>
      <div class="btn-row" style="margin-top:2px;">
        <button onclick="applyLayerPreset('todo')">Todo</button>
        <button onclick="applyLayerPreset('sistema')">Solo Sistema</button>
        <button onclick="applyLayerPreset('audio')">Sist + Audio</button>
        <button onclick="applyLayerPreset('rigging')">Trusses / Rigging</button>
        <button onclick="applyLayerPreset('cables')">Solo Cableado</button>
      </div>
    </div>
  </div>

  <div id="hud-selected" class="hud"></div>

  <div id="hud-table" class="hud" style="display: none;">
    <div style="display:flex; justify-content:space-between; align-items:center; gap:14px; cursor:pointer;" onclick="toggleTabla()">
      <b>📏 Tiradas en vivo (Audio + Motores · coca {margen_coca}m · motor +{margen_motor}m)</b>
      <button id="btn-toggle-tabla" type="button">➕</button>
    </div>
    <div id="hud-table-body" style="display:none; max-height: 230px; overflow-y: auto; margin-top: 6px;">
      <table>
        <thead>
          <tr><th>Sistema</th><th>Material / Detalle</th><th>Desembarco</th><th>Origen</th><th>Real</th><th>Carga</th></tr>
        </thead>
        <tbody id="cable-tbody"></tbody>
      </table>
    </div>
  </div>
</div>

<script type="module">
import * as THREE from 'three';
import {{ OrbitControls }} from 'three/addons/controls/OrbitControls.js';
import {{ TransformControls }} from 'three/addons/controls/TransformControls.js';

const DATA = {payload_json};
const HAY_DATOS = {hay_datos_js};

if (!HAY_DATOS) {{
  document.getElementById('hud-help').innerHTML = '<b>Escenario vacío</b><br>Sube un archivo <b>.dxf</b> (+ <b>.csv</b>) o abre un proyecto guardado (<b>.json</b>) en la barra lateral.';
  document.getElementById('btn-export').style.display = 'none';
  document.getElementById('btn-capas').style.display = 'none';
  document.getElementById('btn-save').style.display = 'none';
  document.getElementById('btn-png').style.display = 'none';
}} else {{
  document.getElementById('hud-table').style.display = 'block';
}}

const acToThree = (p) => new THREE.Vector3(p[1], p[2], p[0]);
const threeToAc = (v) => [Number(v.z.toFixed(3)), Number(v.x.toFixed(3)), Number(v.y.toFixed(3))];

const container = document.getElementById('container');
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x141820);

const camera = new THREE.PerspectiveCamera(45, container.clientWidth / container.clientHeight, 0.1, 300);
camera.position.set(16, 14, 22);

const renderer = new THREE.WebGLRenderer({{ antialias: true, preserveDrawingBuffer: true }});
renderer.setSize(container.clientWidth, container.clientHeight);
renderer.setPixelRatio(window.devicePixelRatio);
container.appendChild(renderer.domElement);

scene.add(new THREE.AmbientLight(0xffffff, 0.72));
const dirLight = new THREE.DirectionalLight(0xffffff, 0.9);
dirLight.position.set(15, 25, 18);
scene.add(dirLight);

scene.add(new THREE.GridHelper(50, 50, 0x445566, 0x26303d));
scene.add(new THREE.AxesHelper(3));

const orbit = new OrbitControls(camera, renderer.domElement);
orbit.enableDamping = true;
orbit.target.set(0, 4, 0);

const transform = new TransformControls(camera, renderer.domElement);
transform.setMode('translate');
transform.setSize(0.85);
scene.add(transform);
transform.addEventListener('dragging-changed', (e) => {{ orbit.enabled = !e.value; }});

// --- ESTADO DE CAPAS ---
const LAYERS = {{
  sistema: true,
  audio: true,
  racks: true,
  trusses: true,
  motores: true,
  escenario: true
}};
let solidVisible = true;

// --- 1. ESCENARIO ---
const stg = DATA.stage;
const stageGeo = new THREE.BoxGeometry(stg.anchoY, stg.altoZ, stg.fondoX);
const stageMesh = new THREE.Mesh(stageGeo, new THREE.MeshStandardMaterial({{ color: 0x4a5568, transparent: true, opacity: 0.45 }}));
stageMesh.position.set(0, stg.altoZ / 2, -stg.fondoX / 2);
scene.add(stageMesh);
stageMesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(stageGeo), new THREE.LineBasicMaterial({{ color: 0x90a4ae }})));

// --- 2. MALLAS DXF ---
const dxfSolidMeshes = [];
const dxfEdgeMeshes = [];
DATA.meshes.forEach((m) => {{
  const triPos = [];
  for (let i = 0; i < m.triangles.length; i += 3) triPos.push(m.triangles[i + 1], m.triangles[i + 2], m.triangles[i]);
  const geo = new THREE.BufferGeometry();
  geo.setAttribute('position', new THREE.Float32BufferAttribute(triPos, 3));
  geo.computeVertexNormals();
  const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({{ color: m.color, flatShading: true, side: THREE.DoubleSide, roughness: 0.55 }}));
  scene.add(mesh);
  dxfSolidMeshes.push(mesh);

  const edgePos = [];
  for (let i = 0; i < m.edges.length; i += 3) edgePos.push(m.edges[i + 1], m.edges[i + 2], m.edges[i]);
  const eGeo = new THREE.BufferGeometry();
  eGeo.setAttribute('position', new THREE.Float32BufferAttribute(edgePos, 3));
  const edgeLine = new THREE.LineSegments(eGeo, new THREE.LineBasicMaterial({{ color: 0x0b0e14, transparent: true, opacity: 0.85 }}));
  scene.add(edgeLine);
  dxfEdgeMeshes.push(edgeLine);
}});

const draggableMeshes = [];
const rackObjects = {{}};
const motorDistroObjects = {{}};
const socaBreakouts = {{}};
const pickObjects = {{}};
const trussObjects = {{}};
const cajetinObjects = {{}};
const sysOriginDots = [];
const ffBoxDots = [];

let pickCounter = 1;
let trussCounter = 1;
let boCounter = 1;

let selectedRunEntry = null;
let selectedMotorId = null;
let selectedBoNameForSoca = null;

const motorConfigs = {{}};
let currentMotorMap = {{}};

// --- 3. TOURING RACKS ---
DATA.racks.forEach((rk) => {{
  const nBlocks = Math.max(1, Math.ceil(rk.amps / 3));
  const widthY = 0.65 * nBlocks;
  const heightZ = 1.05;
  const depthX = 0.8;
  const sobrecarga = rk.usedChannels > rk.channels;

  const group = new THREE.Group();
  group.position.copy(acToThree(rk.pos));

  const boxGeo = new THREE.BoxGeometry(widthY, heightZ, depthX);
  const box = new THREE.Mesh(boxGeo, new THREE.MeshStandardMaterial({{ color: sobrecarga ? 0xff0044 : 0xd62728, roughness: 0.4 }}));
  box.position.y = heightZ / 2;
  group.add(box);
  box.add(new THREE.LineSegments(new THREE.EdgesGeometry(boxGeo), new THREE.LineBasicMaterial({{ color: 0xffffff }})));

  group.userData = {{ type: 'rack', name: rk.name, amps: rk.amps, used: rk.usedChannels, cap: rk.channels }};
  box.userData = {{ parentGroup: group }};
  scene.add(group);
  draggableMeshes.push(box);
  rackObjects[rk.name] = group;
}});

// --- 3B. CONTROLES DE MOTORES (DISTRO L Y R) + CAJETINES SOCAPEX ANCLADOS ---
const motorCableLines = [];
const socaClickableLines = [];
const motorClickableMeshes = [];
let motorReportRows = [];

(DATA.motorDistros || []).forEach((md) => {{
  const grp = new THREE.Group();
  grp.position.copy(acToThree(md.pos));
  const geo = new THREE.BoxGeometry(0.60, 0.85, 0.65);
  const box = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({{ color: 0xca8a04, roughness: 0.4 }}));
  box.position.y = 0.425;
  box.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), new THREE.LineBasicMaterial({{ color: 0xfef08a }})));
  grp.add(box);
  grp.userData = {{ type: 'motor_distro', name: md.name, side: md.side, lastMotorCount: 0, lastSocaCount: 0 }};
  box.userData = {{ parentGroup: grp }};
  scene.add(grp);
  draggableMeshes.push(box);
  motorDistroObjects[md.side] = grp;
}});

function createSocaBreakout(
  name, posThree, distroSide = 'L', routeTarget = 'auto', climbT = 1.0,
  manualMoved = false, socaPolicy = null, anchorSys = ''
) {{
  const boGrp = new THREE.Group();
  boGrp.position.copy(posThree);
  const boGeo = new THREE.BoxGeometry(0.42, 0.24, 0.30);
  const boMesh = new THREE.Mesh(boGeo, new THREE.MeshStandardMaterial({{ color: 0xf97316, emissive: 0x431407, roughness: 0.35 }}));
  boMesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(boGeo), new THREE.LineBasicMaterial({{ color: 0xffffff }})));
  boGrp.add(boMesh);
  boGrp.visible = LAYERS.motores;
  boGrp.userData = {{
    type: 'soca_breakout',
    name: name,
    distroSide: distroSide,
    routeTarget: routeTarget,
    climbT: climbT,
    manualMoved: manualMoved,
    socaPolicy: socaPolicy || DATA.defaultSocaPolicy || 'auto_cee_then_soca',
    anchorSys: anchorSys,
    hitMesh: boMesh,
    motorCount: 0,
    socaCount: 0,
    spareChannels: 0,
    directOverflowCount: 0,
    anchorLabel: anchorSys || 'Frame'
  }};
  boMesh.userData = {{ parentGroup: boGrp }};
  scene.add(boGrp);
  draggableMeshes.push(boMesh);
  socaBreakouts[name] = boGrp;
  return boGrp;
}}

// --- 4. CREACIÓN DE MOTORES PICK ---
function createPickMesh(name, posThree) {{
  const pickGroup = new THREE.Group();
  pickGroup.position.copy(posThree);
  const pickGeo = new THREE.OctahedronGeometry(0.35, 0);
  const pickMesh = new THREE.Mesh(pickGeo, new THREE.MeshStandardMaterial({{ color: 0xf1c40f, emissive: 0x554400 }}));
  pickMesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(pickGeo), new THREE.LineBasicMaterial({{ color: 0x000000 }})));
  pickGroup.add(pickMesh);
  pickGroup.visible = LAYERS.trusses;
  pickGroup.userData = {{ type: 'pick', name: name, hitMesh: pickMesh }};
  pickMesh.userData = {{ parentGroup: pickGroup }};
  scene.add(pickGroup);
  draggableMeshes.push(pickMesh);
  pickObjects[name] = pickGroup;
  return pickGroup;
}}

// --- 5. TRUSSES MODULARES ---
function descomponerModulosTruss(metros) {{
  const mods = [4, 3, 2, 1, 0.5];
  let rem = Math.round(Math.max(1.0, metros) * 2);
  const res = {{}};
  for (const m of mods) {{
    const step = Math.round(m * 2);
    const cnt = Math.floor(rem / step);
    if (cnt > 0) {{
      res[m] = cnt;
      rem -= cnt * step;
    }}
  }}
  return res;
}}

function getTrussSegmentLengths(cfg) {{
  if (cfg.shape === 'L') return [cfg.lenA, cfg.lenB];
  if (cfg.shape === 'U') return [cfg.lenA, cfg.lenB, cfg.lenC];
  return [cfg.lenA];
}}

function textoModulosTruss(trussCfg) {{
  const segs = getTrussSegmentLengths(trussCfg);
  const totalMods = {{}};
  segs.forEach(len => {{
    const d = descomponerModulosTruss(len);
    Object.entries(d).forEach(([k, v]) => {{ totalMods[k] = (totalMods[k] || 0) + v; }});
  }});
  const parts = [4, 3, 2, 1, 0.5]
    .filter(m => totalMods[m])
    .map(m => `${{totalMods[m]}}×${{m}}m`);
  const corners = trussCfg.shape === 'L' ? 1 : (trussCfg.shape === 'U' ? 2 : 0);
  if (corners > 0) parts.push(`${{corners}}×Dado 90°`);
  return {{ text: parts.join(' + '), mods: totalMods, corners }};
}}

function clampDz(dz, segLen) {{
  const lim = Math.max(0.2, segLen - 0.35);
  return Math.max(-lim, Math.min(lim, dz));
}}

function getTrussLocalPoints(cfg) {{
  const d = cfg.turnDir || 1;
  const dz1 = clampDz(cfg.dz1 || 0, cfg.lenA);
  const hA = Math.sqrt(Math.max(0.1, cfg.lenA * cfg.lenA - dz1 * dz1));
  const p0 = new THREE.Vector3(0, 0, 0);
  const p1 = new THREE.Vector3(0, dz1, -hA);
  if (cfg.shape === 'I') return [p0, p1];

  const dz2 = dz1 + clampDz((cfg.dz2 || 0) - dz1, cfg.lenB);
  const hB = Math.sqrt(Math.max(0.1, cfg.lenB * cfg.lenB - (dz2 - dz1) * (dz2 - dz1)));
  const p2 = new THREE.Vector3(d * hB, dz2, -hA);
  if (cfg.shape === 'L') return [p0, p1, p2];

  const dz3 = dz2 + clampDz((cfg.dz3 || 0) - dz2, cfg.lenC);
  const hC = Math.sqrt(Math.max(0.1, cfg.lenC * cfg.lenC - (dz3 - dz2) * (dz3 - dz2)));
  const p3 = new THREE.Vector3(d * hB, dz3, -hA + hC);
  return [p0, p1, p2, p3];
}}

function samplePointAlongPolyline(pts, distTarget) {{
  let acc = 0;
  for (let i = 0; i < pts.length - 1; i++) {{
    const segLen = pts[i].distanceTo(pts[i + 1]);
    if (acc + segLen >= distTarget - 1e-6 || i === pts.length - 2) {{
      const t = segLen > 1e-6 ? Math.max(0, Math.min(1, (distTarget - acc) / segLen)) : 0;
      return new THREE.Vector3().lerpVectors(pts[i], pts[i + 1], t);
    }}
    acc += segLen;
  }}
  return pts[pts.length - 1].clone();
}}

function getTrussWorldPoints(trussGroup) {{
  trussGroup.updateMatrixWorld(true);
  const localPts = getTrussLocalPoints(trussGroup.userData.cfg);
  return localPts.map(p => p.clone().applyMatrix4(trussGroup.matrixWorld));
}}

function getTrussMotorInfo(cfg) {{
  const segs = getTrussSegmentLengths(cfg);
  const spans = [];
  let acc = 0;
  for (let i = 0; i < segs.length; i++) {{
    const L = segs[i];
    const mStart = (i === 0) ? Math.min(0.5, L * 0.2) : 0.0;
    const mEnd = (i === segs.length - 1) ? Math.min(0.5, L * 0.2) : 0.0;
    const s0 = acc + mStart;
    const s1 = acc + L - mEnd;
    spans.push({{ s0, s1, len: Math.max(0.1, s1 - s0), extras: 0 }});
    acc += L;
  }}

  const extraCount = Math.max(0, cfg.extraMotors || 0);
  for (let e = 0; e < extraCount; e++) {{
    let bestIdx = 0;
    let bestSpacing = -1;
    for (let i = 0; i < spans.length; i++) {{
      const sp = spans[i].len / (spans[i].extras + 1);
      if (sp > bestSpacing) {{
        bestSpacing = sp;
        bestIdx = i;
      }}
    }}
    spans[bestIdx].extras++;
  }}

  const dists = [];
  let maxSpacing = 0;
  for (let i = 0; i < spans.length; i++) {{
    const sp = spans[i];
    const divs = sp.extras + 1;
    maxSpacing = Math.max(maxSpacing, sp.len / divs);
    const startK = (i === 0) ? 0 : 1;
    for (let k = startK; k <= divs; k++) {{
      dists.push(sp.s0 + (sp.len * k) / divs);
    }}
  }}

  const minMotors = segs.length + 1;
  return {{ dists, totalLen: acc, totalMotors: dists.length, minMotors, maxSpacing }};
}}

function rebuildTrussVisual(trussGroup) {{
  const oldHits = trussGroup.userData.hitMeshes || [];
  oldHits.forEach(m => {{
    const idx = draggableMeshes.indexOf(m);
    if (idx >= 0) draggableMeshes.splice(idx, 1);
  }});
  while (trussGroup.children.length > 0) {{
    trussGroup.remove(trussGroup.children[0]);
  }}

  const cfg = trussGroup.userData.cfg;
  const localPts = getTrussLocalPoints(cfg);
  const hitMeshes = [];
  const trussMat = new THREE.MeshStandardMaterial({{ color: 0x94a3b8, transparent: true, opacity: 0.38, roughness: 0.45 }});
  const edgeMat = new THREE.LineBasicMaterial({{ color: 0xe2e8f0 }});
  const cornerMat = new THREE.MeshStandardMaterial({{ color: 0x64748b, roughness: 0.4 }});

  for (let i = 0; i < localPts.length - 1; i++) {{
    const a = localPts[i], b = localPts[i + 1];
    const dir = new THREE.Vector3().subVectors(b, a);
    const len = dir.length();
    const mid = new THREE.Vector3().addVectors(a, b).multiplyScalar(0.5);

    const geo = new THREE.BoxGeometry(0.40, 0.40, len);
    const mesh = new THREE.Mesh(geo, trussMat);
    mesh.position.copy(mid);
    mesh.lookAt(b);
    mesh.userData = {{ parentGroup: trussGroup }};
    trussGroup.add(mesh);
    hitMeshes.push(mesh);
    draggableMeshes.push(mesh);

    mesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), edgeMat));

    const nRings = Math.max(1, Math.floor(len));
    for (let r = 1; r < nRings; r++) {{
      const zLocal = -len / 2 + r;
      const ringGeo = new THREE.EdgesGeometry(new THREE.BoxGeometry(0.40, 0.40, 0.01));
      const ring = new THREE.LineSegments(ringGeo, new THREE.LineBasicMaterial({{ color: 0x94a3b8, transparent: true, opacity: 0.7 }}));
      ring.position.z = zLocal;
      mesh.add(ring);
    }}
  }}

  for (let i = 1; i < localPts.length - 1; i++) {{
    const cGeo = new THREE.BoxGeometry(0.44, 0.44, 0.44);
    const cMesh = new THREE.Mesh(cGeo, cornerMat);
    cMesh.position.copy(localPts[i]);
    cMesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(cGeo), new THREE.LineBasicMaterial({{ color: 0xffffff }})));
    cMesh.userData = {{ parentGroup: trussGroup }};
    trussGroup.add(cMesh);
    hitMeshes.push(cMesh);
    draggableMeshes.push(cMesh);
  }}

  const infoM = getTrussMotorInfo(cfg);
  const motorMat = new THREE.MeshStandardMaterial({{ color: 0xfacc15, emissive: 0x422006 }});
  const chainMat = new THREE.LineBasicMaterial({{ color: 0xfde047, transparent: true, opacity: 0.75 }});
  const topChainLocalY = Math.max(...localPts.map(p => p.y)) + 3.2;

  infoM.dists.forEach(d => {{
    const pM = samplePointAlongPolyline(localPts, d);
    const mGeo = new THREE.CylinderGeometry(0.14, 0.14, 0.34, 8);
    const mMesh = new THREE.Mesh(mGeo, motorMat);
    mMesh.position.set(pM.x, pM.y + 0.38, pM.z);
    trussGroup.add(mMesh);

    const chainPts = [
      new THREE.Vector3(pM.x, pM.y + 0.2, pM.z),
      new THREE.Vector3(pM.x, topChainLocalY, pM.z)
    ];
    trussGroup.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(chainPts), chainMat));
  }});

  trussGroup.userData.hitMeshes = hitMeshes;
}}

function createTruss(name, posThree, side, lenA = 6.0, rotDeg = 0, customCfg = null) {{
  const grp = new THREE.Group();
  grp.position.copy(posThree);
  const cfg = customCfg ? Object.assign({{
    shape: 'I', lenA: 6.0, lenB: 4.0, lenC: 4.0,
    dz1: 0.0, dz2: 0.0, dz3: 0.0,
    turnDir: side === 'L' ? -1 : 1, extraMotors: 0, rotDeg: 0
  }}, customCfg) : {{
    shape: 'I', lenA: lenA, lenB: 4.0, lenC: 4.0,
    dz1: 0.0, dz2: 0.0, dz3: 0.0,
    turnDir: side === 'L' ? -1 : 1, extraMotors: 0, rotDeg: rotDeg
  }};
  grp.rotation.y = THREE.MathUtils.degToRad(cfg.rotDeg || 0);
  grp.visible = LAYERS.trusses;
  grp.userData = {{
    type: 'truss',
    name: name,
    side: side,
    hitMeshes: [],
    cfg: cfg
  }};
  rebuildTrussVisual(grp);
  scene.add(grp);
  trussObjects[name] = grp;
  return grp;
}}

// --- 6. CAJETINES NL8 DE FRONTFILL ---
const ffLines = [];
let ffReportRows = [];

function createCajetinMesh(name, posArr) {{
  const grp = new THREE.Group();
  grp.position.copy(acToThree(posArr));
  const geo = new THREE.BoxGeometry(0.45, 0.25, 0.35);
  const mesh = new THREE.Mesh(geo, new THREE.MeshStandardMaterial({{ color: 0x06b6d4, emissive: 0x083344, roughness: 0.35 }}));
  mesh.position.y = 0.125;
  mesh.add(new THREE.LineSegments(new THREE.EdgesGeometry(geo), new THREE.LineBasicMaterial({{ color: 0xffffff }})));
  grp.add(mesh);
  grp.userData = {{ type: 'cajetin', name: name }};
  mesh.userData = {{ parentGroup: grp }};
  scene.add(grp);
  draggableMeshes.push(mesh);
  cajetinObjects[name] = grp;
  return grp;
}}

if (DATA.frontfill && DATA.frontfill.enabled) {{
  const ff = DATA.frontfill;
  ff.boxes.forEach((b) => {{
    const dot = new THREE.Mesh(new THREE.SphereGeometry(0.11, 10, 10), new THREE.MeshBasicMaterial({{ color: 0x22c55e }}));
    dot.position.copy(acToThree(b.pos));
    scene.add(dot);
    ffBoxDots.push(dot);
  }});
  if (ff.mode === 'cajetines') {{
    createCajetinMesh(ff.caj1.name, ff.caj1.pos);
    if (ff.boxes.length > 1) createCajetinMesh(ff.caj2.name, ff.caj2.pos);
  }}
}}

// --- 7. ORÍGENES DE ARRAYS / SUBS ---
const sysOrigins = {{}};
const sysMeta = {{}};
DATA.systems.forEach((sys) => {{
  const origin3 = acToThree(sys.origin);
  sysOrigins[sys.name] = origin3;
  sysMeta[sys.name] = sys;
  const origDot = new THREE.Mesh(new THREE.SphereGeometry(0.16, 12, 12), new THREE.MeshBasicMaterial({{ color: sys.color }}));
  origDot.position.copy(origin3);
  scene.add(origDot);
  sysOriginDots.push(origDot);
}});

// --- 8. TIRADAS DE ARRAYS / SUBS ---
const runEntries = [];
const cableLines = [];

DATA.runs.forEach((run, i) => {{
  run.route = Array.isArray(run.route) ? run.route : [];
  const mat = new THREE.LineBasicMaterial({{ color: run.color }});
  const line = new THREE.Line(new THREE.BufferGeometry(), mat);
  scene.add(line);
  const entry = {{ run, line, baseColor: run.color, offsetIdx: i, lastDist: 0, lastTotal: 0, lastTiro: '', maxJumpDist: 0 }};
  line.userData = {{ runEntry: entry }};
  runEntries.push(entry);
  cableLines.push(line);
}});

// --- 8B. CLUSTERING ESPACIAL REAL POR ESQUINAS/ZONAS (SIN CAJETINES EN EL AIRE) ---
function autoInicializarCajetinesSocapex() {{
  const flownArr = DATA.systems.filter(s => s.flown);
  if (flownArr.length === 0) return;

  const visited = new Array(flownArr.length).fill(false);
  const clusters = [];

  for (let i = 0; i < flownArr.length; i++) {{
    if (visited[i]) continue;
    const queue = [i];
    visited[i] = true;
    const comp = [];
    while (queue.length > 0) {{
      const u = queue.shift();
      comp.push(flownArr[u]);
      const pU = sysOrigins[flownArr[u].name];
      for (let v = 0; v < flownArr.length; v++) {{
        if (!visited[v]) {{
          const pV = sysOrigins[flownArr[v].name];
          const dHoriz = Math.hypot(pU.x - pV.x, pU.z - pV.z);
          if (dHoriz <= 5.0) {{
            visited[v] = true;
            queue.push(v);
          }}
        }}
      }}
    }}
    clusters.push(comp);
  }}

  clusters.forEach((comp) => {{
    const totalMot = comp.reduce((acc, s) => acc + (s.motors !== undefined ? s.motors : 2), 0);
    const cent = new THREE.Vector3();
    comp.forEach(s => cent.add(sysOrigins[s.name]));
    cent.divideScalar(comp.length);

    let anchorHang = comp[0];
    let bestD = Infinity;
    comp.forEach(s => {{
      const d = sysOrigins[s.name].distanceTo(cent);
      if (d < bestD) {{ bestD = d; anchorHang = s; }}
    }});

    const side = cent.x < 0 ? 'L' : 'R';
    if (totalMot < 4) {{
      comp.forEach(s => {{
        const nM = s.motors !== undefined ? s.motors : 2;
        for (let k = 1; k <= nM; k++) {{
          motorConfigs[`arr::${{s.name}}::M${{k}}`] = {{
            status: 'active',
            feedType: 'direct',
            breakoutId: '',
            distroSide: side,
            routeMode: 'auto'
          }};
        }}
      }});
      return;
    }}

    const anchorPos = sysOrigins[anchorHang.name].clone();
    anchorPos.y = Math.max(1.0, anchorPos.y - 0.15);
    const boName = `Cajetín Soca ${{side}}${{boCounter++}}`;
    createSocaBreakout(boName, anchorPos, side, 'auto', 1.0, false, DATA.defaultSocaPolicy, anchorHang.name);

    comp.forEach(s => {{
      const nM = s.motors !== undefined ? s.motors : 2;
      for (let k = 1; k <= nM; k++) {{
        motorConfigs[`arr::${{s.name}}::M${{k}}`] = {{
          status: 'active',
          feedType: 'breakout',
          breakoutId: boName,
          distroSide: side,
          routeMode: 'auto'
        }};
      }}
    }});
  }});
}}

if (DATA.savedState) {{
  const st = DATA.savedState;
  if (st.layers) Object.assign(LAYERS, st.layers);
  if (st.motorConfigs) Object.assign(motorConfigs, st.motorConfigs);

  (st.picks || []).forEach(pk => {{
    createPickMesh(pk.name, acToThree(pk.pos));
    const m = pk.name.match(/(\d+)$/);
    if (m) pickCounter = Math.max(pickCounter, parseInt(m[1]) + 1);
  }});

  (st.trusses || []).forEach(tr => {{
    createTruss(tr.name, acToThree(tr.pos), tr.side || 'L', tr.cfg?.lenA || 6.0, tr.cfg?.rotDeg || 0, tr.cfg);
    const m = tr.name.match(/(\d+)$/);
    if (m) trussCounter = Math.max(trussCounter, parseInt(m[1]) + 1);
  }});

  if (Array.isArray(st.socaBreakoutsList)) {{
    st.socaBreakoutsList.forEach(bo => {{
      createSocaBreakout(
        bo.name, acToThree(bo.pos), bo.distroSide || 'L',
        bo.routeTarget || 'auto', bo.climbT !== undefined ? bo.climbT : 1.0,
        !!bo.manualMoved, bo.socaPolicy || DATA.defaultSocaPolicy, bo.anchorSys || ''
      );
      const m = bo.name.match(/(\d+)$/);
      if (m) boCounter = Math.max(boCounter, parseInt(m[1]) + 1);
    }});
  }} else {{
    autoInicializarCajetinesSocapex();
  }}

  if (st.camera && st.camera.pos && st.camera.target) {{
    camera.position.set(st.camera.pos[0], st.camera.pos[1], st.camera.pos[2]);
    orbit.target.set(st.camera.target[0], st.camera.target[1], st.camera.target[2]);
    orbit.update();
  }}
}} else if (HAY_DATOS) {{
  autoInicializarCajetinesSocapex();
}}

// --- GESTOR DE VISIBILIDAD DE CAPAS ---
function applyLayerVisibility() {{
  stageMesh.visible = LAYERS.escenario;

  dxfSolidMeshes.forEach(m => m.visible = LAYERS.sistema && solidVisible);
  dxfEdgeMeshes.forEach(m => m.visible = LAYERS.sistema);
  sysOriginDots.forEach(d => d.visible = LAYERS.sistema);
  ffBoxDots.forEach(d => d.visible = LAYERS.sistema);

  Object.values(rackObjects).forEach(g => g.visible = LAYERS.racks);

  cableLines.forEach(l => l.visible = LAYERS.audio);
  ffLines.forEach(l => l.visible = LAYERS.audio);
  Object.values(cajetinObjects).forEach(g => g.visible = LAYERS.audio);

  Object.values(trussObjects).forEach(g => g.visible = LAYERS.trusses);
  Object.values(pickObjects).forEach(g => g.visible = LAYERS.trusses);

  Object.values(motorDistroObjects).forEach(g => g.visible = LAYERS.motores);
  Object.values(socaBreakouts).forEach(g => {{
    g.visible = LAYERS.motores && (g.userData.socaPolicy !== 'all_direct');
  }});
  motorCableLines.forEach(l => l.visible = LAYERS.motores);
  motorClickableMeshes.forEach(d => d.visible = LAYERS.motores);

  if (transform.object && !transform.object.visible) {{
    transform.detach();
  }}
  if (!LAYERS.audio && selectedRunEntry) selectedRunEntry = null;
  if (!LAYERS.motores) {{
    selectedMotorId = null;
    selectedBoNameForSoca = null;
  }}

  Object.keys(LAYERS).forEach(k => {{
    const chk = document.getElementById(`lyr-${{k}}`);
    if (chk) chk.checked = LAYERS[k];
  }});
}}

window.toggleLayersMenu = () => {{
  const el = document.getElementById('hud-layers');
  el.style.display = (el.style.display === 'block') ? 'none' : 'block';
}};

window.setLayer = (key, val) => {{
  LAYERS[key] = !!val;
  updateCablesAndTable();
}};

window.applyLayerPreset = (preset) => {{
  if (preset === 'todo') {{
    Object.assign(LAYERS, {{ sistema: true, audio: true, racks: true, trusses: true, motores: true, escenario: true }});
  }} else if (preset === 'sistema') {{
    Object.assign(LAYERS, {{ sistema: true, audio: false, racks: false, trusses: false, motores: false, escenario: true }});
  }} else if (preset === 'audio') {{
    Object.assign(LAYERS, {{ sistema: true, audio: true, racks: true, trusses: false, motores: false, escenario: true }});
  }} else if (preset === 'rigging') {{
    Object.assign(LAYERS, {{ sistema: true, audio: false, racks: false, trusses: true, motores: true, escenario: true }});
  }} else if (preset === 'cables') {{
    Object.assign(LAYERS, {{ sistema: false, audio: true, racks: true, trusses: false, motores: true, escenario: true }});
  }}
  updateCablesAndTable();
}};

// --- EXPORTAR CAPTURA PNG LIMPIA ---
window.exportPNG = () => {{
  const prevTransformVis = transform.visible;
  transform.visible = false;
  renderer.render(scene, camera);
  const dataUrl = renderer.domElement.toDataURL('image/png');
  transform.visible = prevTransformVis;
  renderer.render(scene, camera);

  const a = document.createElement('a');
  a.href = dataUrl;
  a.download = `${{DATA.projectName || 'Diseno_3D'}}_3D.png`;
  a.click();
}};

// --- GUARDAR PROYECTO COMPLETO EN JSON ---
window.saveProjectJSON = () => {{
  const racksSaved = DATA.racks.map(rk => {{
    const grp = rackObjects[rk.name];
    return Object.assign({{}}, rk, {{ pos: grp ? threeToAc(grp.position) : rk.pos }});
  }});

  const distrosSaved = (DATA.motorDistros || []).map(md => {{
    const grp = motorDistroObjects[md.side];
    return Object.assign({{}}, md, {{ pos: grp ? threeToAc(grp.position) : md.pos }});
  }});

  const socaBreakoutsList = Object.values(socaBreakouts).map(bo => ({{
    name: bo.userData.name,
    distroSide: bo.userData.distroSide || 'L',
    routeTarget: bo.userData.routeTarget || 'auto',
    climbT: bo.userData.climbT !== undefined ? bo.userData.climbT : 1.0,
    manualMoved: !!bo.userData.manualMoved,
    socaPolicy: bo.userData.socaPolicy || 'auto_cee_then_soca',
    anchorSys: bo.userData.anchorSys || '',
    pos: threeToAc(bo.position)
  }}));

  const picksSaved = Object.entries(pickObjects).map(([name, grp]) => ({{
    name,
    pos: threeToAc(grp.position)
  }}));

  const trussesSaved = Object.entries(trussObjects).map(([name, grp]) => ({{
    name,
    side: grp.userData.side || 'L',
    pos: threeToAc(grp.position),
    cfg: grp.userData.cfg
  }}));

  let ffSaved = null;
  if (DATA.frontfill && DATA.frontfill.enabled) {{
    ffSaved = JSON.parse(JSON.stringify(DATA.frontfill));
    if (ffSaved.caj1 && cajetinObjects[ffSaved.caj1.name]) {{
      ffSaved.caj1.pos = threeToAc(cajetinObjects[ffSaved.caj1.name].position);
    }}
    if (ffSaved.caj2 && cajetinObjects[ffSaved.caj2.name]) {{
      ffSaved.caj2.pos = threeToAc(cajetinObjects[ffSaved.caj2.name].position);
    }}
  }}

  const projectObj = {{
    version: 3,
    savedAt: new Date().toISOString(),
    projectName: DATA.projectName || 'Diseno_3D',
    stage: DATA.stage,
    margins: {{
      coca: DATA.margenCoca,
      senoPick: DATA.senoPick,
      motor: DATA.margenMotor
    }},
    meshes: DATA.meshes,
    systems: DATA.systems,
    racks: racksSaved,
    motorDistros: distrosSaved,
    socaBreakoutsList: socaBreakoutsList,
    motorConfigs: motorConfigs,
    picks: picksSaved,
    trusses: trussesSaved,
    runs: runEntries.map(e => e.run),
    frontfill: ffSaved,
    layers: LAYERS,
    camera: {{
      pos: [Number(camera.position.x.toFixed(2)), Number(camera.position.y.toFixed(2)), Number(camera.position.z.toFixed(2))],
      target: [Number(orbit.target.x.toFixed(2)), Number(orbit.target.y.toFixed(2)), Number(orbit.target.z.toFixed(2))]
    }}
  }};

  const blob = new Blob([JSON.stringify(projectObj)], {{ type: 'application/json;charset=utf-8;' }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${{DATA.projectName || 'Diseno_3D'}}_Proyecto.json`;
  a.click();
  URL.revokeObjectURL(url);
}};

function redondearManguera(m) {{
  const est = [3, 5, 10, 15, 20, 25, 30, 35, 40, 50, 60, 75, 100];
  for (const e of est) if (m <= e) return `${{e}}m`;
  return `${{Math.ceil(m / 10) * 10}}m`;
}}

function redondearSocapex(m) {{
  const est = [10, 15, 20, 25, 30, 35, 40, 50, 60, 75, 100];
  for (const e of est) if (m <= e) return `${{e}}m`;
  return `${{Math.ceil(m / 10) * 10}}m`;
}}

function descomponerCEE16A(m) {{
  const est = [5, 10, 15, 20, 25];
  const piezas = [];
  let rem = m;
  while (rem > 25) {{
    piezas.push(25);
    rem -= 25;
  }}
  let elegido = 25;
  for (const e of est) {{
    if (rem <= e) {{ elegido = e; break; }}
  }}
  piezas.push(elegido);
  return piezas;
}}

function rutaOrtogonalSuelo(pA, pB, ySuelo = 0.06) {{
  return [
    new THREE.Vector3(pA.x, Math.max(ySuelo, pA.y), pA.z),
    new THREE.Vector3(pA.x, ySuelo, pA.z),
    new THREE.Vector3(pB.x, ySuelo, pA.z),
    new THREE.Vector3(pB.x, ySuelo, pB.z),
    new THREE.Vector3(pB.x, Math.max(ySuelo, pB.y), pB.z),
  ];
}}

function medirPuntos(pts) {{
  let d = 0;
  for (let i = 0; i < pts.length - 1; i++) d += pts[i].distanceTo(pts[i + 1]);
  return d;
}}

function closestDistAlongPolyline(pts, target) {{
  let bestD = Infinity, bestAlong = 0, bestPt = pts[0].clone(), acc = 0;
  for (let i = 0; i < pts.length - 1; i++) {{
    const a = pts[i], b = pts[i + 1];
    const ab = new THREE.Vector3().subVectors(b, a);
    const lenSq = ab.lengthSq();
    const t = lenSq > 1e-8 ? Math.max(0, Math.min(1, new THREE.Vector3().subVectors(target, a).dot(ab) / lenSq)) : 0;
    const proj = new THREE.Vector3().lerpVectors(a, b, t);
    const dist = proj.distanceTo(target);
    if (dist < bestD) {{
      bestD = dist;
      bestPt = proj;
      bestAlong = acc + Math.sqrt(lenSq) * t;
    }}
    acc += Math.sqrt(lenSq);
  }}
  return {{ along: bestAlong, point: bestPt, dist: bestD, totalLen: acc }};
}}

function slicePolyline(pts, dStart, dEnd) {{
  const reverse = dEnd < dStart;
  const aD = Math.min(dStart, dEnd);
  const bD = Math.max(dStart, dEnd);
  const out = [samplePointAlongPolyline(pts, aD)];
  let acc = 0;
  for (let i = 0; i < pts.length - 1; i++) {{
    acc += pts[i].distanceTo(pts[i + 1]);
    if (acc > aD + 1e-4 && acc < bD - 1e-4) out.push(pts[i + 1].clone());
  }}
  out.push(samplePointAlongPolyline(pts, bD));
  if (reverse) out.reverse();
  return out;
}}

function dibujarLineaFF(pts, colorHex) {{
  const line = new THREE.Line(
    new THREE.BufferGeometry().setFromPoints(pts),
    new THREE.LineBasicMaterial({{ color: colorHex }})
  );
  line.visible = LAYERS.audio;
  scene.add(line);
  ffLines.push(line);
}}

// --- RUTEO POR CADENA DE TRUSSES / PICKS ---
function getNodeWorldInfo(nodeName) {{
  if (trussObjects[nodeName]) {{
    return {{ type: 'truss', pts: getTrussWorldPoints(trussObjects[nodeName]) }};
  }}
  if (pickObjects[nodeName]) {{
    return {{ type: 'pick', pos: pickObjects[nodeName].position.clone() }};
  }}
  return null;
}}

function distPointToNode(info, pt) {{
  if (info.type === 'truss') return closestDistAlongPolyline(info.pts, pt);
  return {{ dist: info.pos.distanceTo(pt), point: info.pos.clone(), along: 0, totalLen: 0 }};
}}

function routeBetweenPointsOnChain(pStart, pEnd, chainNames, yOffset = 0.06) {{
  const valid = chainNames.filter(n => trussObjects[n] || pickObjects[n]);
  if (valid.length === 0) return [pStart.clone(), pEnd.clone()];

  let idxStart = 0, bestS = Infinity;
  let idxEnd = 0, bestE = Infinity;
  valid.forEach((n, idx) => {{
    const info = getNodeWorldInfo(n);
    const dS = distPointToNode(info, pStart).dist;
    const dE = distPointToNode(info, pEnd).dist;
    if (dS < bestS) {{ bestS = dS; idxStart = idx; }}
    if (dE < bestE) {{ bestE = dE; idxEnd = idx; }}
  }});

  const pts = [pStart.clone()];
  const step = idxEnd >= idxStart ? 1 : -1;

  for (let k = idxStart; ; k += step) {{
    const info = getNodeWorldInfo(valid[k]);
    const prevPt = pts[pts.length - 1];

    if (info.type === 'pick') {{
      const dJump = prevPt.distanceTo(info.pos);
      if (dJump > 0.8) {{
        pts.push(new THREE.Vector3(
          (prevPt.x + info.pos.x) / 2,
          Math.max(0.5, Math.min(prevPt.y, info.pos.y) - Math.min(0.4, dJump * 0.15)),
          (prevPt.z + info.pos.z) / 2
        ));
      }}
      pts.push(info.pos.clone());
    }} else if (info.type === 'truss') {{
      const entry = closestDistAlongPolyline(info.pts, k === idxStart ? pStart : prevPt);
      let exitAlong;
      if (k === idxEnd) {{
        exitAlong = closestDistAlongPolyline(info.pts, pEnd).along;
      }} else {{
        const nextInfo = getNodeWorldInfo(valid[k + step]);
        const p0 = info.pts[0];
        const pLast = info.pts[info.pts.length - 1];
        const d0 = distPointToNode(nextInfo, p0).dist;
        const dL = distPointToNode(nextInfo, pLast).dist;
        exitAlong = (d0 <= dL) ? 0.0 : entry.totalLen;
      }}

      const segPath = slicePolyline(info.pts, entry.along, exitAlong);
      const firstPt = new THREE.Vector3(segPath[0].x, segPath[0].y + yOffset, segPath[0].z);
      const dJump = prevPt.distanceTo(firstPt);
      if (dJump > 0.8) {{
        pts.push(new THREE.Vector3(
          (prevPt.x + firstPt.x) / 2,
          Math.max(0.5, Math.min(prevPt.y, firstPt.y) - Math.min(0.4, dJump * 0.15)),
          (prevPt.z + firstPt.z) / 2
        ));
      }}
      segPath.forEach(tp => pts.push(new THREE.Vector3(tp.x, tp.y + yOffset, tp.z)));
    }}

    if (k === idxEnd) break;
  }}

  const lastPt = pts[pts.length - 1];
  const dEnd = lastPt.distanceTo(pEnd);
  if (dEnd > 0.8) {{
    pts.push(new THREE.Vector3(
      (lastPt.x + pEnd.x) / 2,
      Math.max(0.5, Math.min(lastPt.y, pEnd.y) - Math.min(0.4, dEnd * 0.15)),
      (lastPt.z + pEnd.z) / 2
    ));
  }}
  pts.push(pEnd.clone());
  return pts;
}}

function dibujarLineaMotor(pts, colorHex, boNameForSoca = null) {{
  const line = new THREE.Line(
    new THREE.BufferGeometry().setFromPoints(pts),
    new THREE.LineBasicMaterial({{ color: colorHex }})
  );
  line.visible = LAYERS.motores;
  scene.add(line);
  motorCableLines.push(line);
  if (boNameForSoca) {{
    line.userData = {{ boName: boNameForSoca }};
    socaClickableLines.push(line);
  }}
  return line;
}}

function ensureMotorConfig(m) {{
  if (!motorConfigs[m.id]) {{
    let bestBo = null;
    let bestD = Infinity;
    Object.values(socaBreakouts).forEach(b => {{
      const d = Math.hypot(b.position.x - m.pos.x, b.position.z - m.pos.z);
      if (d < bestD) {{ bestD = d; bestBo = b; }}
    }});
    const enMismaZona = (bestBo && bestD <= 6.5);
    motorConfigs[m.id] = {{
      status: 'active',
      feedType: enMismaZona ? 'breakout' : 'direct',
      breakoutId: enMismaZona ? bestBo.userData.name : '',
      distroSide: m.side,
      routeMode: 'auto'
    }};
  }}
  const cfg = motorConfigs[m.id];
  if (cfg.feedType === 'breakout' && !socaBreakouts[cfg.breakoutId]) {{
    cfg.feedType = 'direct';
    cfg.breakoutId = '';
  }}
  return cfg;
}}

// --- 9. MOTOR DE CABLEADO DE MOTORES (ANCLADO A FRAME/PICK/TRUSS + AUTO CEE->SOCA) ---
function actualizarCableadoMotores(tbody) {{
  motorCableLines.forEach(l => {{ scene.remove(l); l.geometry.dispose(); }});
  motorCableLines.length = 0;
  socaClickableLines.length = 0;
  motorClickableMeshes.forEach(d => {{ scene.remove(d); d.geometry.dispose(); }});
  motorClickableMeshes.length = 0;
  motorReportRows = [];
  currentMotorMap = {{}};

  if (!HAY_DATOS) return;

  const margenM = DATA.margenMotor !== undefined ? DATA.margenMotor : 1.0;

  const allMotors = [];

  DATA.systems.filter(s => s.flown).forEach(sys => {{
    const o = sysOrigins[sys.name];
    const nMot = sys.motors !== undefined ? sys.motors : 2;
    const runArr = runEntries.find(e => e.run.system === sys.name);
    const rutaArr = runArr ? (runArr.run.route || []) : [];
    const dropT = runArr && runArr.run.dropT !== undefined ? runArr.run.dropT : 1.0;

    if (nMot === 1) {{
      allMotors.push({{
        id: `arr::${{sys.name}}::M1`,
        label: `${{sys.name}} M1`,
        side: sys.side,
        pos: new THREE.Vector3(o.x, o.y + 0.4, o.z),
        audioRoute: rutaArr,
        dropT,
        source: 'array'
      }});
    }} else {{
      allMotors.push({{
        id: `arr::${{sys.name}}::M1`,
        label: `${{sys.name}} M1 (Front)`,
        side: sys.side,
        pos: new THREE.Vector3(o.x, o.y + 0.4, o.z + 0.45),
        audioRoute: rutaArr,
        dropT,
        source: 'array'
      }});
      allMotors.push({{
        id: `arr::${{sys.name}}::M2`,
        label: `${{sys.name}} M2 (Rear)`,
        side: sys.side,
        pos: new THREE.Vector3(o.x, o.y + 0.4, o.z - 0.45),
        audioRoute: rutaArr,
        dropT,
        source: 'array'
      }});
    }}
  }});

  Object.values(trussObjects).forEach(tGrp => {{
    const side = tGrp.userData.side || (tGrp.position.x < 0 ? 'L' : 'R');
    const wPts = getTrussWorldPoints(tGrp);
    const infoM = getTrussMotorInfo(tGrp.userData.cfg);
    infoM.dists.forEach((d, idxM) => {{
      const pW = samplePointAlongPolyline(wPts, d);
      pW.y += 0.35;
      allMotors.push({{
        id: `truss::${{tGrp.userData.name}}::M${{idxM + 1}}`,
        label: `${{tGrp.userData.name}} M${{idxM + 1}}`,
        side: side,
        pos: pW,
        audioRoute: [tGrp.userData.name],
        dropT: 1.0,
        source: 'truss',
        trussGrp: tGrp
      }});
    }});
  }});

  Object.values(pickObjects).forEach(pGrp => {{
    const side = pGrp.position.x < 0 ? 'L' : 'R';
    const pW = pGrp.position.clone();
    pW.y += 0.25;
    allMotors.push({{
      id: `pick::${{pGrp.userData.name}}`,
      label: pGrp.userData.name,
      side: side,
      pos: pW,
      audioRoute: [pGrp.userData.name],
      dropT: 1.0,
      source: 'pick'
    }});
  }});

  Object.values(motorDistroObjects).forEach(d => {{
    d.userData.lastMotorCount = 0;
    d.userData.lastSocaCount = 0;
  }});
  Object.values(socaBreakouts).forEach(bo => {{
    bo.userData.motorCount = 0;
    bo.userData.socaCount = 0;
    bo.userData.spareChannels = 0;
    bo.userData.directOverflowCount = 0;
    bo.userData.assignedMotors = [];
    bo.userData.socaMotors = [];
    bo.userData.overflowDirectMotors = [];
  }});

  // 1) Dibujar cada punto de motor clicable y agrupar por cajetín
  allMotors.forEach(m => {{
    const cfg = ensureMotorConfig(m);
    m.cfg = cfg;
    m.effectiveFeed = cfg.feedType;
    currentMotorMap[m.id] = m;

    const isSel = (selectedMotorId === m.id);
    const isSpare = (cfg.status === 'spare');
    const dotColor = isSel ? 0xffffff : (isSpare ? 0x64748b : 0xef4444);
    const radius = isSel ? 0.18 : 0.13;
    const dot = new THREE.Mesh(
      new THREE.SphereGeometry(radius, 10, 10),
      new THREE.MeshBasicMaterial({{ color: dotColor, transparent: isSpare, opacity: isSpare ? 0.55 : 1.0 }})
    );
    dot.position.copy(m.pos);
    dot.visible = LAYERS.motores;
    dot.userData = {{ motorId: m.id }};
    scene.add(dot);
    motorClickableMeshes.push(dot);

    if (!isSpare) {{
      if (cfg.feedType === 'breakout' && socaBreakouts[cfg.breakoutId]) {{
        const bo = socaBreakouts[cfg.breakoutId];
        bo.userData.assignedMotors.push(m);
        bo.userData.motorCount++;
        const dGrp = motorDistroObjects[bo.userData.distroSide || 'L'];
        if (dGrp) dGrp.userData.lastMotorCount++;
      }} else {{
        const dGrp = motorDistroObjects[cfg.distroSide || m.side];
        if (dGrp) dGrp.userData.lastMotorCount++;
      }}
    }}
  }});

  // 2) Evaluar cada Cajetín Soca: anclaje físico (Truss / Pick / Frame) + regla Auto CEE->Soca
  Object.values(socaBreakouts).forEach(bo => {{
    const assigned = bo.userData.assignedMotors;
    const nTotal = assigned.length;
    const policy = bo.userData.socaPolicy || 'auto_cee_then_soca';

    const rTarget = bo.userData.routeTarget || 'auto';
    let climbT = bo.userData.climbT !== undefined ? bo.userData.climbT : 1.0;
    let activeTruss = null;
    let activePick = null;
    let socaChain = [];

    if (rTarget === 'plomo') {{
      activeTruss = null;
      activePick = null;
    }} else if (rTarget !== 'auto') {{
      if (trussObjects[rTarget]) {{ activeTruss = trussObjects[rTarget]; socaChain = [rTarget]; }}
      else if (pickObjects[rTarget]) {{ activePick = pickObjects[rTarget]; }}
    }} else {{
      const mConRuta = assigned.find(m => (m.audioRoute || []).length > 0);
      if (mConRuta) {{
        socaChain = mConRuta.audioRoute.filter(n => trussObjects[n] || pickObjects[n]);
        const lastN = socaChain[socaChain.length - 1];
        if (trussObjects[lastN]) {{
          activeTruss = trussObjects[lastN];
          climbT = mConRuta.dropT !== undefined ? mConRuta.dropT : 1.0;
        }} else if (pickObjects[lastN]) {{
          activePick = pickObjects[lastN];
        }}
      }}
    }}

    const hasPickOrTruss = !!(activeTruss || activePick || assigned.some(m => m.source === 'truss' || m.source === 'pick'));

    if (!bo.userData.manualMoved && nTotal > 0) {{
      if (activeTruss) {{
        const wPts = getTrussWorldPoints(activeTruss);
        const cent = new THREE.Vector3();
        assigned.forEach(m => cent.add(m.pos));
        cent.divideScalar(nTotal);
        const p0 = wPts[0], pEnd = wPts[wPts.length - 1];
        const anchorPt = (p0.distanceTo(cent) <= pEnd.distanceTo(cent) ? p0 : pEnd).clone();
        anchorPt.y = Math.max(1.0, anchorPt.y - 0.25);
        bo.position.copy(anchorPt);
        bo.userData.anchorLabel = activeTruss.userData.name;
      }} else if (activePick) {{
        const pP = activePick.position.clone();
        pP.y = Math.max(1.0, pP.y - 0.30);
        bo.position.copy(pP);
        bo.userData.anchorLabel = activePick.userData.name;
      }} else if (bo.userData.anchorSys && sysOrigins[bo.userData.anchorSys]) {{
        const pF = sysOrigins[bo.userData.anchorSys].clone();
        pF.y = Math.max(1.0, pF.y - 0.15);
        bo.position.copy(pF);
        bo.userData.anchorLabel = `Frame ${{bo.userData.anchorSys}}`;
      }}
    }}

    let nSoca = 0;
    let socaList = [];
    let overflowDirect = [];

    if (nTotal === 0 || policy === 'all_direct') {{
      nSoca = 0;
      overflowDirect = assigned.slice();
    }} else if (policy === 'all_soca' || hasPickOrTruss) {{
      nSoca = Math.ceil(nTotal / 4);
      socaList = assigned.slice();
    }} else {{
      const fullBlocks = Math.floor(nTotal / 4);
      const rem = nTotal % 4;
      if (rem === 0) {{
        nSoca = fullBlocks;
        socaList = assigned.slice();
      }} else if (rem <= 2) {{
        nSoca = fullBlocks;
        const cut = fullBlocks * 4;
        socaList = assigned.slice(0, cut);
        overflowDirect = assigned.slice(cut);
      }} else {{
        nSoca = fullBlocks + 1;
        socaList = assigned.slice();
      }}
    }}

    bo.userData.socaCount = nSoca;
    bo.userData.socaMotors = socaList;
    bo.userData.overflowDirectMotors = overflowDirect;
    bo.userData.directOverflowCount = overflowDirect.length;
    bo.userData.spareChannels = Math.max(0, nSoca * 4 - socaList.length);

    socaList.forEach(m => {{ m.effectiveFeed = 'breakout'; }});
    overflowDirect.forEach(m => {{ m.effectiveFeed = 'direct'; }});

    const side = bo.userData.distroSide || 'L';
    const distroGrp = motorDistroObjects[side];
    if (distroGrp) distroGrp.userData.lastSocaCount += nSoca;
    if (!distroGrp || nSoca === 0) return;

    const dPos = distroGrp.position.clone();
    dPos.y = Math.max(0.5, dPos.y + 0.5);
    const boPos = bo.position.clone();

    const ptsSoca = [dPos.clone(), new THREE.Vector3(dPos.x, 0.08, dPos.z)];
    let sDes = 'A plomo';

    if (activeTruss) {{
      const wPts = getTrussWorldPoints(activeTruss);
      const totalL = medirPuntos(wPts);
      const climbPt = samplePointAlongPolyline(wPts, totalL * climbT);
      ptsSoca.push(new THREE.Vector3(climbPt.x, 0.08, dPos.z));
      ptsSoca.push(new THREE.Vector3(climbPt.x, 0.08, climbPt.z));
      if (!socaChain.includes(activeTruss.userData.name)) socaChain.push(activeTruss.userData.name);
      const chainPts = routeBetweenPointsOnChain(climbPt, boPos, socaChain, -0.14);
      chainPts.forEach(tp => ptsSoca.push(tp));
      sDes = socaChain.join(' → ');
    }} else if (activePick) {{
      const pP = activePick.position;
      ptsSoca.push(new THREE.Vector3(pP.x, 0.08, dPos.z));
      ptsSoca.push(new THREE.Vector3(pP.x, 0.08, pP.z));
      ptsSoca.push(new THREE.Vector3(pP.x, pP.y, pP.z));
      ptsSoca.push(boPos.clone());
      sDes = activePick.userData.name;
    }} else {{
      ptsSoca.push(new THREE.Vector3(boPos.x, 0.08, dPos.z));
      ptsSoca.push(new THREE.Vector3(boPos.x, 0.08, boPos.z));
      ptsSoca.push(boPos.clone());
      sDes = `A plomo (${{bo.userData.anchorLabel}})`;
    }}

    const socaCol = (selectedBoNameForSoca === bo.userData.name) ? '#ffffff' : '#eab308';
    dibujarLineaMotor(ptsSoca, socaCol, bo.userData.name);
    const dSoca = medirPuntos(ptsSoca);
    const totSoca = dSoca + DATA.margenCoca;
    const tiroSoca = redondearSocapex(totSoca);
    const spareTxt = bo.userData.spareChannels > 0 ? ` · ${{bo.userData.spareChannels}} spare` : '';

    motorReportRows.push({{
      sys: `${{bo.userData.name}} (Socapex)`,
      mat: `${{nSoca}}× Soca (${{socaList.length}} mot${{spareTxt}})`,
      des: sDes,
      rack: distroGrp.userData.name,
      cable: 'Socapex Motor (4 mot)',
      count: nSoca,
      dist: dSoca,
      total: totSoca,
      piezas: [parseInt(tiroSoca)],
      tiroTxt: `${{nSoca}}× Soca ${{tiroSoca}}`,
      color: '#eab308',
      isSoca: true,
      boName: bo.userData.name
    }});
  }});

  // 3) Ramales CEE16A 4-pin rojo para cada motor activo
  allMotors.forEach(m => {{
    const cfg = m.cfg;
    if (cfg.status === 'spare') {{
      motorReportRows.push({{
        sys: `Mot: ${{m.label}}`,
        mat: 'SPARE (Sin cable)',
        des: '—',
        rack: '—',
        cable: 'SPARE',
        count: 0,
        dist: 0,
        total: 0,
        piezas: [],
        tiroTxt: 'SPARE',
        color: '#64748b',
        isSoca: false,
        isSpare: true,
        motorId: m.id
      }});
      return;
    }}

    let chainNames = [];
    if (cfg.routeMode === 'plomo') {{
      chainNames = [];
    }} else if (cfg.routeMode && cfg.routeMode !== 'auto') {{
      if (trussObjects[cfg.routeMode] || pickObjects[cfg.routeMode]) chainNames = [cfg.routeMode];
    }} else {{
      chainNames = (m.audioRoute || []).filter(n => trussObjects[n] || pickObjects[n]);
      if (m.source === 'truss' && m.trussGrp && !chainNames.includes(m.trussGrp.userData.name)) {{
        chainNames.unshift(m.trussGrp.userData.name);
      }}
    }}

    if (m.effectiveFeed === 'breakout' && socaBreakouts[cfg.breakoutId]) {{
      const bo = socaBreakouts[cfg.breakoutId];
      const boPos = bo.position.clone();
      let ptsRamal;
      if (chainNames.length > 0) {{
        ptsRamal = routeBetweenPointsOnChain(boPos, m.pos, chainNames, 0.06);
      }} else {{
        const mid = new THREE.Vector3(
          (boPos.x + m.pos.x) / 2,
          Math.max(0.5, Math.min(boPos.y, m.pos.y) - 0.30),
          (boPos.z + m.pos.z) / 2
        );
        ptsRamal = [boPos.clone(), mid, m.pos.clone()];
      }}

      const cCol = (selectedMotorId === m.id) ? '#ffffff' : '#ef4444';
      dibujarLineaMotor(ptsRamal, cCol);
      const dM = medirPuntos(ptsRamal);
      const totM = dM + margenM;
      const piezas = descomponerCEE16A(totM);
      const tiroStr = piezas.map(p => `${{p}}m`).join('+');

      motorReportRows.push({{
        sys: `Mot: ${{m.label}}`,
        mat: `CEE16A Rojo (+${{margenM}}m)`,
        des: chainNames.length > 0 ? chainNames.join(' → ') : bo.userData.name,
        rack: bo.userData.name,
        cable: 'CEE16A 4-pin Rojo',
        count: 1,
        dist: dM,
        total: totM,
        piezas: piezas,
        tiroTxt: `1× CEE16A ${{tiroStr}}`,
        color: '#ef4444',
        isSoca: false,
        motorId: m.id
      }});
    }} else {{
      const boRef = socaBreakouts[cfg.breakoutId];
      const dSide = (boRef ? boRef.userData.distroSide : null) || cfg.distroSide || m.side;
      const distroGrp = motorDistroObjects[dSide] || Object.values(motorDistroObjects)[0];
      if (!distroGrp) return;
      const dPos = distroGrp.position.clone();
      dPos.y = Math.max(0.5, dPos.y + 0.5);

      const ptsDir = [dPos.clone(), new THREE.Vector3(dPos.x, 0.08, dPos.z)];
      let desTxt = 'A plomo';
      const lastNode = chainNames.length > 0 ? chainNames[chainNames.length - 1] : null;

      if (lastNode && trussObjects[lastNode]) {{
        const wPts = getTrussWorldPoints(trussObjects[lastNode]);
        const climbPt = samplePointAlongPolyline(wPts, medirPuntos(wPts) * (m.dropT !== undefined ? m.dropT : 1.0));
        ptsDir.push(new THREE.Vector3(climbPt.x, 0.08, dPos.z));
        ptsDir.push(new THREE.Vector3(climbPt.x, 0.08, climbPt.z));
        const chainPts = routeBetweenPointsOnChain(climbPt, m.pos, chainNames, -0.15);
        chainPts.forEach(tp => ptsDir.push(tp));
        desTxt = chainNames.join(' → ');
      }} else if (lastNode && pickObjects[lastNode]) {{
        const pP = pickObjects[lastNode].position;
        ptsDir.push(new THREE.Vector3(pP.x, 0.08, dPos.z));
        ptsDir.push(new THREE.Vector3(pP.x, 0.08, pP.z));
        ptsDir.push(pP.clone(), m.pos.clone());
        desTxt = lastNode;
      }} else {{
        ptsDir.push(new THREE.Vector3(m.pos.x, 0.08, dPos.z));
        ptsDir.push(new THREE.Vector3(m.pos.x, 0.08, m.pos.z));
        ptsDir.push(m.pos.clone());
      }}

      const cCol = (selectedMotorId === m.id) ? '#ffffff' : '#ef4444';
      dibujarLineaMotor(ptsDir, cCol);
      const dM = medirPuntos(ptsDir);
      const totM = dM + DATA.margenCoca + margenM;
      const piezas = descomponerCEE16A(totM);
      const tiroStr = piezas.map(p => `${{p}}m`).join('+');

      motorReportRows.push({{
        sys: `Mot: ${{m.label}}`,
        mat: `Directo CEE16A (+${{margenM}}m)`,
        des: desTxt,
        rack: distroGrp.userData.name,
        cable: 'CEE16A 4-pin Rojo',
        count: 1,
        dist: dM,
        total: totM,
        piezas: piezas,
        tiroTxt: `1× CEE16A ${{tiroStr}}`,
        color: '#ef4444',
        isSoca: false,
        motorId: m.id
      }});
    }}
  }});

  if (LAYERS.motores) {{
    motorReportRows.forEach(r => {{
      const tr = document.createElement('tr');
      tr.style.cursor = 'pointer';
      tr.onclick = () => {{
        if (r.isSoca && r.boName) selectSocaByBoName(r.boName);
        else if (r.motorId) selectMotorPoint(r.motorId);
      }};
      const bg = r.isSpare ? '#475569' : (r.isSoca ? '#a16207' : '#b91c1c');
      tr.innerHTML = `
        <td><span style="color:${{r.color}}">●</span> ${{r.sys}}</td>
        <td>${{r.mat}}</td>
        <td>${{r.des}}</td>
        <td>${{r.rack}}</td>
        <td>${{r.isSpare ? '—' : r.dist.toFixed(1) + 'm'}}</td>
        <td><span class="badge" style="background:${{bg}}">${{r.tiroTxt}}</span></td>
      `;
      tbody.appendChild(tr);
    }});
  }}
}}

function actualizarFrontfill(tbody) {{
  ffLines.forEach(l => {{ scene.remove(l); l.geometry.dispose(); }});
  ffLines.length = 0;
  ffReportRows = [];

  const ff = DATA.frontfill;
  if (!ff || !ff.enabled || !ff.boxes.length) return;
  const rkGrp = rackObjects[ff.rack];
  if (!rkGrp) return;

  const rPos = rkGrp.position.clone();
  rPos.y = Math.max(0.5, rPos.y + 0.5);
  const n = ff.boxes.length;
  const mitad = Math.ceil(n / 2);

  if (ff.mode === 'cajetines' && n > 1) {{
    const c1Grp = cajetinObjects[ff.caj1.name];
    const c2Grp = cajetinObjects[ff.caj2.name];
    if (!c1Grp || !c2Grp) return;

    const pC1 = c1Grp.position.clone(); pC1.y = Math.max(0.15, pC1.y);
    const pC2 = c2Grp.position.clone(); pC2.y = Math.max(0.15, pC2.y);

    const ptsT1 = rutaOrtogonalSuelo(rPos, pC1, 0.08);
    dibujarLineaFF(ptsT1, '#2dd4bf');
    const dT1 = medirPuntos(ptsT1);
    const totT1 = dT1 + DATA.margenCoca;
    ffReportRows.push({{
      sys: 'Frontfill (Troncal 1)', mat: `${{ff.trunksCount}}× NL8 a Cajetín 1`, modo: 'Cajetín NL8',
      des: ff.caj1.name, rack: ff.rack, ch: ff.channels, cable: 'NL8', count: ff.trunksCount,
      dist: dT1, total: totT1, tiro: redondearManguera(totT1), bo: 0, color: '#2dd4bf'
    }});

    const ptsT2 = rutaOrtogonalSuelo(pC1, pC2, 0.08);
    dibujarLineaFF(ptsT2, '#2dd4bf');
    const dT2 = medirPuntos(ptsT2);
    const totT2 = dT2 + 2.0;
    ffReportRows.push({{
      sys: 'Frontfill (Link Cajetines)', mat: 'NL8 Thru Caj1 → Caj2', modo: 'Cajetín NL8',
      des: ff.caj2.name, rack: ff.caj1.name, ch: ff.channels, cable: 'NL8', count: ff.trunksCount,
      dist: dT2, total: totT2, tiro: redondearManguera(totT2), bo: 0, color: '#2dd4bf'
    }});

    const cajL = ff.caj1.side === 'L' ? {{ name: ff.caj1.name, pos: pC1 }} : {{ name: ff.caj2.name, pos: pC2 }};
    const cajR = ff.caj1.side === 'R' ? {{ name: ff.caj1.name, pos: pC1 }} : {{ name: ff.caj2.name, pos: pC2 }};

    ff.boxes.forEach((b, idx) => {{
      const esL = idx < mitad;
      const caj = esL ? cajL : cajR;
      const bPos = acToThree(b.pos);
      const ptsB = rutaOrtogonalSuelo(caj.pos, bPos, 0.05);
      dibujarLineaFF(ptsB, '#e879f9');

      const dB = medirPuntos(ptsB);
      const totB = dB + 1.5;
      const chNum = esL ? (idx + 1) : (n - idx);
      const parTxt = (n - idx) !== (idx + 1) ? `Ch${{chNum}} (${{Math.min(idx+1, n-idx)}}-${{Math.max(idx+1, n-idx)}})` : `Ch${{chNum}} (Centro)`;

      ffReportRows.push({{
        sys: `FF ${{b.label}}`, mat: `${{ff.modelo}} · ${{parTxt}}`, modo: 'Simétrico',
        des: caj.name, rack: caj.name, ch: 1, cable: 'NLT4', count: 1,
        dist: dB, total: totB, tiro: redondearManguera(totB), bo: 0, color: '#e879f9'
      }});
    }});
  }} else {{
    for (let k = 0; k < mitad; k++) {{
      const bA = ff.boxes[k];
      const idxB = n - 1 - k;
      const bB = idxB !== k ? ff.boxes[idxB] : null;
      const posA = acToThree(bA.pos);

      const pts1 = rutaOrtogonalSuelo(rPos, posA, 0.06);
      dibujarLineaFF(pts1, '#e879f9');
      const d1 = medirPuntos(pts1);
      const tot1 = d1 + DATA.margenCoca;
      ffReportRows.push({{
        sys: `FF ${{bA.label}}`, mat: `${{ff.modelo}} · Ch${{k+1}}`, modo: 'Directo NLT4',
        des: 'A plomo', rack: ff.rack, ch: 1, cable: 'NLT4', count: 1,
        dist: d1, total: tot1, tiro: redondearManguera(tot1), bo: 0, color: '#e879f9'
      }});

      if (bB) {{
        const posB = acToThree(bB.pos);
        const pts2 = rutaOrtogonalSuelo(posA, posB, 0.05);
        dibujarLineaFF(pts2, '#e879f9');
        const d2 = medirPuntos(pts2);
        const tot2 = d2 + 1.5;
        ffReportRows.push({{
          sys: `FF Link ${{bA.label}}→${{bB.label}}`, mat: `Link simétrico Ch${{k+1}}`, modo: 'Link NLT4',
          des: bA.label, rack: bA.label, ch: 0, cable: 'NLT4', count: 1,
          dist: d2, total: tot2, tiro: redondearManguera(tot2), bo: 0, color: '#e879f9'
        }});
      }}
    }}
  }}

  if (LAYERS.audio) {{
    ffReportRows.forEach(r => {{
      const tr = document.createElement('tr');
      tr.innerHTML = `
        <td><span style="color:${{r.color}}">●</span> ${{r.sys}}</td>
        <td>${{r.mat}}</td>
        <td>${{r.des}}</td>
        <td>${{r.rack}}</td>
        <td>${{r.dist.toFixed(1)}}m</td>
        <td><span class="badge">${{r.count}}× ${{r.cable}} ${{r.tiro}}</span></td>
      `;
      tbody.appendChild(tr);
    }});
  }}
}}

function getRouteLabel(route) {{
  return (route && route.length > 0) ? route.join(' → ') : 'A plomo';
}}

function updateCablesAndTable(skipHudRebuild = false) {{
  const tbody = document.getElementById('cable-tbody');
  tbody.innerHTML = '';

  runEntries.forEach((entry) => {{
    const {{ run, line, offsetIdx }} = entry;
    const o = sysOrigins[run.system];
    const rkGroup = rackObjects[run.rack];
    if (!o || !rkGroup) return;

    const isSel = selectedRunEntry && selectedRunEntry.run.system === run.system;
    line.material.color.set(isSel ? '#ffffff' : entry.baseColor);

    const r = rkGroup.position;
    const sep = ((offsetIdx % 5) - 2) * 0.05;
    const pts = [new THREE.Vector3(o.x + sep, o.y, o.z)];
    let prevPt = o.clone();
    entry.maxJumpDist = 0;

    run.route = (run.route || []).filter(n => trussObjects[n] || pickObjects[n]);

    run.route.forEach((nodeName, idxNode) => {{
      const isLast = (idxNode === run.route.length - 1);
      const tGrp = trussObjects[nodeName];
      const pGrp = pickObjects[nodeName];

      if (tGrp) {{
        const wPts = getTrussWorldPoints(tGrp);
        const closest = closestDistAlongPolyline(wPts, prevPt);
        const jumpD = Math.hypot(prevPt.x - closest.point.x, prevPt.z - closest.point.z);
        entry.maxJumpDist = Math.max(entry.maxJumpDist, jumpD);

        let exitAlong;
        if (isLast) {{
          exitAlong = closest.totalLen * (run.dropT !== undefined ? run.dropT : 1.0);
        }} else {{
          exitAlong = (closest.along <= closest.totalLen * 0.5) ? closest.totalLen : 0.0;
        }}

        const trussPath = slicePolyline(wPts, closest.along, exitAlong);
        const entryPt = trussPath[0];
        const midJump = new THREE.Vector3(
          (prevPt.x + entryPt.x) / 2 + sep,
          Math.max(0.5, Math.min(prevPt.y, entryPt.y) - Math.min(DATA.senoPick, jumpD * 0.35 + 0.25)),
          (prevPt.z + entryPt.z) / 2
        );
        pts.push(midJump);
        trussPath.forEach(tp => pts.push(new THREE.Vector3(tp.x + sep, tp.y - 0.22, tp.z)));
        prevPt = trussPath[trussPath.length - 1].clone();
      }} else if (pGrp) {{
        const p = pGrp.position;
        const jumpD = Math.hypot(prevPt.x - p.x, prevPt.z - p.z);
        entry.maxJumpDist = Math.max(entry.maxJumpDist, jumpD);
        const mid = new THREE.Vector3(
          (prevPt.x + p.x) / 2 + sep,
          Math.max(0.5, Math.min(prevPt.y, p.y) - Math.min(DATA.senoPick, jumpD * 0.35 + 0.3)),
          (prevPt.z + p.z) / 2
        );
        pts.push(mid, new THREE.Vector3(p.x + sep, p.y, p.z));
        prevPt = p.clone();
      }}
    }});

    pts.push(new THREE.Vector3(prevPt.x + sep, 0.05, prevPt.z));
    pts.push(new THREE.Vector3(r.x + sep, 0.05, prevPt.z));
    pts.push(new THREE.Vector3(r.x + sep, 0.05, r.z));
    pts.push(new THREE.Vector3(r.x + sep, Math.max(0.5, r.y + 0.5), r.z));

    line.geometry.setFromPoints(pts);

    const dist = medirPuntos(pts);
    const total = dist + DATA.margenCoca;
    const tiro = redondearManguera(total);
    entry.lastDist = dist;
    entry.lastTotal = total;
    entry.lastTiro = tiro;

    if (LAYERS.audio) {{
      const cableShort = run.cableType.split(' (')[0];
      const boTxt = run.breakouts > 0 ? ` + ${{run.breakouts}}×BO` : '';
      const desShort = getRouteLabel(run.route);
      const warnBridge = entry.maxJumpDist > 4.0 ? ` <span class="warn-txt" title="Puente > 4m">⚠️${{entry.maxJumpDist.toFixed(1)}}m</span>` : '';

      const tr = document.createElement('tr');
      tr.style.cursor = 'pointer';
      tr.onclick = () => {{ selectCableEntry(entry); }};
      tr.innerHTML = `
        <td><span style="color:${{entry.baseColor}}">●</span> ${{run.system}}</td>
        <td>${{run.modelo}}</td>
        <td>${{desShort}}${{warnBridge}}</td>
        <td>${{run.rack}}</td>
        <td>${{dist.toFixed(1)}}m</td>
        <td><span class="badge">${{run.cableCount}}× ${{cableShort}} ${{tiro}}${{boTxt}}</span></td>
      `;
      tbody.appendChild(tr);
    }}
  }});

  actualizarFrontfill(tbody);
  actualizarCableadoMotores(tbody);
  applyLayerVisibility();
  if (!skipHudRebuild) updateSelectedHUD();
}}

function selectCableEntry(entry) {{
  transform.detach();
  selectedMotorId = null;
  selectedBoNameForSoca = null;
  selectedRunEntry = entry;
  updateCablesAndTable();
}}

function selectMotorPoint(motorId) {{
  transform.detach();
  selectedRunEntry = null;
  selectedBoNameForSoca = null;
  selectedMotorId = motorId;
  updateCablesAndTable();
}}

function selectSocaByBoName(boName) {{
  const bo = socaBreakouts[boName];
  if (!bo) return;
  selectedRunEntry = null;
  selectedMotorId = null;
  selectedBoNameForSoca = boName;
  transform.attach(bo);
  updateCablesAndTable();
}}

// --- ACCIONES DE PUNTOS DE MOTOR Y CAJETINES SOCAPEX ---
window.setMotorFeed = (motorId, val) => {{
  const cfg = motorConfigs[motorId];
  if (!cfg) return;
  if (val === 'DIRECT_L') {{
    cfg.feedType = 'direct';
    cfg.distroSide = 'L';
  }} else if (val === 'DIRECT_R') {{
    cfg.feedType = 'direct';
    cfg.distroSide = 'R';
  }} else {{
    cfg.feedType = 'breakout';
    cfg.breakoutId = val;
  }}
  updateCablesAndTable();
}};

window.setMotorRouteMode = (motorId, mode) => {{
  const cfg = motorConfigs[motorId];
  if (!cfg) return;
  cfg.routeMode = mode;
  updateCablesAndTable();
}};

window.toggleMotorSpare = (motorId) => {{
  const cfg = motorConfigs[motorId];
  if (!cfg) return;
  cfg.status = (cfg.status === 'spare') ? 'active' : 'spare';
  updateCablesAndTable();
}};

window.crearCajetinParaMotor = (motorId) => {{
  const m = currentMotorMap[motorId];
  if (!m) return;
  LAYERS.motores = true;
  const boName = `Cajetín Soca ${{m.side}}${{boCounter++}}`;
  const pos3 = m.pos.clone();
  pos3.y = Math.max(1.0, pos3.y - 0.35);
  const newBo = createSocaBreakout(boName, pos3, m.side, 'auto', 1.0, true, DATA.defaultSocaPolicy, '');
  motorConfigs[motorId].status = 'active';
  motorConfigs[motorId].feedType = 'breakout';
  motorConfigs[motorId].breakoutId = boName;
  selectedMotorId = null;
  transform.attach(newBo);
  updateCablesAndTable();
}};

window.crearPickParaMotor = (motorId) => {{
  const m = currentMotorMap[motorId];
  if (!m) return;
  LAYERS.trusses = true;
  const pickName = `Pick ${{m.side}}${{pickCounter++}}`;
  const pos3 = new THREE.Vector3(m.pos.x, Math.max(1.5, m.pos.y - 0.3), m.pos.z - 1.5);
  const newPick = createPickMesh(pickName, pos3);
  motorConfigs[motorId].routeMode = pickName;
  selectedMotorId = null;
  transform.attach(newPick);
  updateCablesAndTable();
}};

window.crearNuevoCajetinDesdeDistro = (side) => {{
  LAYERS.motores = true;
  const boName = `Cajetín Soca ${{side}}${{boCounter++}}`;
  const dGrp = motorDistroObjects[side];
  const pos3 = dGrp ? dGrp.position.clone().add(new THREE.Vector3(0, 6.0, 3.0)) : new THREE.Vector3(side === 'L' ? -6 : 6, 6, 0);
  const newBo = createSocaBreakout(boName, pos3, side, 'auto', 1.0, true, DATA.defaultSocaPolicy, '');
  transform.attach(newBo);
  updateCablesAndTable();
}};

window.setBoDistroSide = (boName, side) => {{
  const bo = socaBreakouts[boName];
  if (!bo) return;
  bo.userData.distroSide = side;
  updateCablesAndTable();
}};

window.setBoPolicy = (boName, policy) => {{
  const bo = socaBreakouts[boName];
  if (!bo) return;
  bo.userData.socaPolicy = policy;
  updateCablesAndTable();
}};

window.setBoRouteTarget = (boName, target) => {{
  const bo = socaBreakouts[boName];
  if (!bo) return;
  bo.userData.routeTarget = target;
  bo.userData.manualMoved = false;
  updateCablesAndTable();
}};

window.setBoClimbT = (boName, valPct) => {{
  const bo = socaBreakouts[boName];
  if (!bo) return;
  const pct = Math.round(parseFloat(valPct));
  bo.userData.climbT = Math.max(0, Math.min(1, pct / 100));
  if (bo.userData.routeTarget === 'auto') {{
    const tAny = Object.keys(trussObjects)[0];
    if (tAny) bo.userData.routeTarget = tAny;
  }}
  const lbl = document.getElementById('bo-climb-val');
  if (lbl) lbl.textContent = `${{pct}}%`;
  updateCablesAndTable(true);
}};

window.reubicarCajetinEnAnclaje = (boName) => {{
  const bo = socaBreakouts[boName];
  if (!bo) return;
  bo.userData.manualMoved = false;
  updateCablesAndTable();
}};

window.eliminarCajetinSoca = (boName) => {{
  const bo = socaBreakouts[boName];
  if (!bo) return;
  transform.detach();
  const idx = draggableMeshes.indexOf(bo.userData.hitMesh);
  if (idx >= 0) draggableMeshes.splice(idx, 1);
  scene.remove(bo);
  delete socaBreakouts[boName];
  Object.values(motorConfigs).forEach(cfg => {{
    if (cfg.feedType === 'breakout' && cfg.breakoutId === boName) {{
      cfg.feedType = 'direct';
      cfg.breakoutId = '';
    }}
  }});
  selectedBoNameForSoca = null;
  updateCablesAndTable();
}};

function getTargetRunEntries() {{
  if (!selectedRunEntry) return [];
  const soloEsta = document.getElementById('chk-solo-tirada')?.checked;
  const sysName = selectedRunEntry.run.system;
  return runEntries.filter(e => soloEsta ? (e === selectedRunEntry) : (e.run.system === sysName));
}}

function getLastNodeExitPos(run) {{
  const o = sysOrigins[run.system];
  if (!run.route || run.route.length === 0) return {{ pos: o.clone(), dir: new THREE.Vector3(0, 0, -1) }};
  const last = run.route[run.route.length - 1];
  if (trussObjects[last]) {{
    const wPts = getTrussWorldPoints(trussObjects[last]);
    const pEnd = wPts[wPts.length - 1];
    const pPrev = wPts[wPts.length - 2];
    const dir = new THREE.Vector3().subVectors(pEnd, pPrev).normalize();
    return {{ pos: pEnd.clone(), dir }};
  }}
  if (pickObjects[last]) {{
    return {{ pos: pickObjects[last].position.clone(), dir: new THREE.Vector3(0, 0, -1) }};
  }}
  return {{ pos: o.clone(), dir: new THREE.Vector3(0, 0, -1) }};
}}

// --- ACCIONES DE CABLE AUDIO (PICK / TRUSS / MOTORES ARRAY / PLOMO) ---
window.toggleArrayMotors = (sysName) => {{
  const meta = sysMeta[sysName];
  if (!meta || !meta.flown) return;
  meta.motors = (meta.motors === 1) ? 2 : 1;
  updateCablesAndTable();
}};

window.crearNuevoPickParaSeleccion = () => {{
  const targets = getTargetRunEntries();
  if (!targets.length) return;
  LAYERS.trusses = true;
  const ref = getLastNodeExitPos(selectedRunEntry.run);
  const lado = ref.pos.x < 0 ? 'L' : 'R';
  const pickName = `Pick ${{lado}}${{pickCounter++}}`;
  const pos3 = ref.pos.clone().addScaledVector(ref.dir, 1.8);
  pos3.y = Math.max(1.5, pos3.y - 0.3);
  const newPick = createPickMesh(pickName, pos3);

  targets.forEach(e => {{
    if (!e.run.route.includes(pickName)) e.run.route.push(pickName);
  }});

  selectedRunEntry = null;
  transform.attach(newPick);
  updateCablesAndTable();
}};

window.crearNuevoTrussParaSeleccion = () => {{
  const targets = getTargetRunEntries();
  if (!targets.length) return;
  LAYERS.trusses = true;
  const ref = getLastNodeExitPos(selectedRunEntry.run);
  const lado = ref.pos.x < 0 ? 'L' : 'R';
  const trussName = `Truss ${{lado}}${{trussCounter++}}`;
  const sepIni = selectedRunEntry.run.route.length > 0 ? 1.0 : 1.5;
  const pos3 = ref.pos.clone().addScaledVector(ref.dir, sepIni);
  pos3.y = Math.max(2.0, pos3.y);
  const newTruss = createTruss(trussName, pos3, lado, 5.0, 0);

  targets.forEach(e => {{
    if (!e.run.route.includes(trussName)) e.run.route.push(trussName);
    e.run.dropT = 1.0;
  }});

  selectedRunEntry = null;
  transform.attach(newTruss);
  updateCablesAndTable();
}};

window.anadirNodoExistenteARuta = (targetName) => {{
  const targets = getTargetRunEntries();
  if (!targets.length || !targetName) return;
  targets.forEach(e => {{
    if (!e.run.route.includes(targetName)) e.run.route.push(targetName);
    if (trussObjects[targetName]) e.run.dropT = 1.0;
  }});
  updateCablesAndTable();
}};

window.quitarUltimoNodoRuta = () => {{
  const targets = getTargetRunEntries();
  if (!targets.length) return;
  targets.forEach(e => {{
    if (e.run.route.length > 0) e.run.route.pop();
  }});
  updateCablesAndTable();
}};

window.cambiarPuntoBajadaCable = (valPct) => {{
  const targets = getTargetRunEntries();
  if (!targets.length) return;
  const pct = Math.round(parseFloat(valPct));
  const t = Math.max(0, Math.min(1, pct / 100));
  targets.forEach(e => {{ e.run.dropT = t; }});
  const lbl = document.getElementById('drop-pct-val');
  if (lbl) lbl.textContent = `${{pct}}%`;
  updateCablesAndTable(true);
}};

window.volverAPlomoSeleccion = () => {{
  const targets = getTargetRunEntries();
  if (!targets.length) return;
  targets.forEach(e => {{ e.run.route = []; }});
  updateCablesAndTable();
}};

// --- ACCIONES DE PICK Y TRUSS ---
window.stepPickZ = (delta) => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'pick') return;
  obj.position.y = Math.max(0.5, Math.round((obj.position.y + delta) * 2) / 2);
  updateCablesAndTable();
}};

window.setTrussShape = (shape) => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  obj.userData.cfg.shape = shape;
  rebuildTrussVisual(obj);
  updateCablesAndTable();
}};

window.stepTrussLen = (field, delta) => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  const cur = obj.userData.cfg[field];
  obj.userData.cfg[field] = Math.max(1.0, Math.round((cur + delta) * 2) / 2);
  rebuildTrussVisual(obj);
  updateCablesAndTable();
}};

window.stepTrussNodeZ = (nodeIdx, delta) => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  const cfg = obj.userData.cfg;
  if (nodeIdx === 0) {{
    const newY = Math.max(0.5, Math.round((obj.position.y + delta) * 2) / 2);
    const actualDelta = newY - obj.position.y;
    obj.position.y = newY;
    cfg.dz1 = (cfg.dz1 || 0) - actualDelta;
    cfg.dz2 = (cfg.dz2 || 0) - actualDelta;
    cfg.dz3 = (cfg.dz3 || 0) - actualDelta;
  }} else if (nodeIdx === 1) {{
    const targetZ = Math.max(0.5, Math.round((obj.position.y + (cfg.dz1 || 0) + delta) * 2) / 2);
    cfg.dz1 = clampDz(targetZ - obj.position.y, cfg.lenA);
  }} else if (nodeIdx === 2) {{
    const targetZ = Math.max(0.5, Math.round((obj.position.y + (cfg.dz2 || 0) + delta) * 2) / 2);
    cfg.dz2 = (cfg.dz1 || 0) + clampDz(targetZ - (obj.position.y + (cfg.dz1 || 0)), cfg.lenB);
  }} else if (nodeIdx === 3) {{
    const targetZ = Math.max(0.5, Math.round((obj.position.y + (cfg.dz3 || 0) + delta) * 2) / 2);
    cfg.dz3 = (cfg.dz2 || 0) + clampDz(targetZ - (obj.position.y + (cfg.dz2 || 0)), cfg.lenC);
  }}
  rebuildTrussVisual(obj);
  updateCablesAndTable();
}};

window.nivelarTruss = () => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  obj.userData.cfg.dz1 = 0;
  obj.userData.cfg.dz2 = 0;
  obj.userData.cfg.dz3 = 0;
  rebuildTrussVisual(obj);
  updateCablesAndTable();
}};

window.stepTrussExtraMotors = (delta) => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  obj.userData.cfg.extraMotors = Math.max(0, Math.min(10, (obj.userData.cfg.extraMotors || 0) + delta));
  rebuildTrussVisual(obj);
  updateCablesAndTable();
}};

window.setTrussAngle = (deg, fromSlider = false) => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  const norm = ((Math.round(parseFloat(deg)) % 360) + 360) % 360;
  obj.userData.cfg.rotDeg = norm;
  obj.rotation.y = THREE.MathUtils.degToRad(norm);

  const lbl = document.getElementById('truss-angle-val');
  if (lbl) lbl.textContent = `${{norm}}°`;
  if (!fromSlider) {{
    const sl = document.getElementById('truss-angle-slider');
    if (sl) sl.value = norm;
  }}
  updateCablesAndTable(true);
}};

window.stepTrussAngle = (deltaDeg) => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  window.setTrussAngle((obj.userData.cfg.rotDeg || 0) + deltaDeg, false);
}};

window.voltearTruss = () => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  obj.userData.cfg.turnDir = -(obj.userData.cfg.turnDir || 1);
  rebuildTrussVisual(obj);
  updateCablesAndTable();
}};

window.encadenarTrussDesdeSeleccion = () => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  const prevName = obj.userData.name;
  const side = obj.userData.side || (obj.position.x < 0 ? 'L' : 'R');
  const wPts = getTrussWorldPoints(obj);
  const pEnd = wPts[wPts.length - 1];
  const pPrev = wPts[wPts.length - 2];
  const dir = new THREE.Vector3().subVectors(pEnd, pPrev).normalize();

  const posNext = pEnd.clone().addScaledVector(dir, 1.0);
  posNext.y = Math.max(1.0, pEnd.y);
  const nextName = `Truss ${{side}}${{trussCounter++}}`;
  const newTruss = createTruss(nextName, posNext, side, 4.0, obj.userData.cfg.rotDeg || 0);

  runEntries.forEach(e => {{
    if (e.run.route.length > 0 && e.run.route[e.run.route.length - 1] === prevName) {{
      e.run.route.push(nextName);
      e.run.dropT = 1.0;
    }}
  }});

  transform.attach(newTruss);
  updateCablesAndTable();
}};

window.eliminarTrussSeleccionado = () => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'truss') return;
  const tName = obj.userData.name;
  runEntries.forEach(e => {{
    e.run.route = (e.run.route || []).filter(n => n !== tName);
  }});
  Object.values(socaBreakouts).forEach(bo => {{
    if (bo.userData.routeTarget === tName) bo.userData.routeTarget = 'auto';
  }});
  Object.values(motorConfigs).forEach(cfg => {{
    if (cfg.routeMode === tName) cfg.routeMode = 'auto';
  }});
  transform.detach();
  (obj.userData.hitMeshes || []).forEach(m => {{
    const idx = draggableMeshes.indexOf(m);
    if (idx >= 0) draggableMeshes.splice(idx, 1);
  }});
  scene.remove(obj);
  delete trussObjects[tName];
  updateCablesAndTable();
}};

window.eliminarPickSeleccionado = () => {{
  const obj = transform.object;
  if (!obj || obj.userData.type !== 'pick') return;
  const pName = obj.userData.name;
  runEntries.forEach(e => {{
    e.run.route = (e.run.route || []).filter(n => n !== pName);
  }});
  Object.values(socaBreakouts).forEach(bo => {{
    if (bo.userData.routeTarget === pName) bo.userData.routeTarget = 'auto';
  }});
  Object.values(motorConfigs).forEach(cfg => {{
    if (cfg.routeMode === pName) cfg.routeMode = 'auto';
  }});
  transform.detach();
  scene.remove(obj);
  const idx = draggableMeshes.indexOf(obj.userData.hitMesh);
  if (idx >= 0) draggableMeshes.splice(idx, 1);
  delete pickObjects[pName];
  updateCablesAndTable();
}};

function updateSelectedHUD() {{
  const box = document.getElementById('hud-selected');
  const obj = transform.object;

  if (obj) {{
    const ac = threeToAc(obj.position);
    if (obj.userData.type === 'rack') {{
      box.style.display = 'block';
      box.innerHTML = `
        <b>🎛️ ${{obj.userData.name}}</b> (${{obj.userData.amps}} etapas · ${{obj.userData.used}}/${{obj.userData.cap}} ch)<br>
        <span style="color:#9fb3c8;">ArrayCalc:</span> <b>X:</b> ${{ac[0].toFixed(2)}}m | <b>Y:</b> ${{ac[1].toFixed(2)}}m | <b>Z:</b> ${{ac[2].toFixed(2)}}m
      `;
    }} else if (obj.userData.type === 'motor_distro') {{
      const sd = obj.userData.side;
      box.style.display = 'block';
      box.innerHTML = `
        <b>⚡ ${{obj.userData.name}}</b> <span class="pill">${{obj.userData.lastMotorCount}} motores activos</span><br>
        <span style="color:#fde047;">Socapex saliendo de este Distro:</span> <b>${{obj.userData.lastSocaCount}}</b><br>
        <span style="color:#9fb3c8; font-size:10px;">ArrayCalc: X:${{ac[0].toFixed(2)}}m | Y:${{ac[1].toFixed(2)}}m | Z:${{ac[2].toFixed(2)}}m</span>
        <div class="btn-row">
          <button class="motor-btn" onclick="crearNuevoCajetinDesdeDistro('${{sd}}')">+ Nuevo Cajetín Socapex</button>
        </div>
      `;
    }} else if (obj.userData.type === 'soca_breakout') {{
      const boName = obj.userData.name;
      const nM = obj.userData.motorCount;
      const nS = obj.userData.socaCount;
      const nSp = obj.userData.spareChannels || 0;
      const nDir = obj.userData.directOverflowCount || 0;
      const sd = obj.userData.distroSide || 'L';
      const pol = obj.userData.socaPolicy || 'auto_cee_then_soca';
      const rT = obj.userData.routeTarget || 'auto';
      const pct = Math.round((obj.userData.climbT !== undefined ? obj.userData.climbT : 1.0) * 100);
      const trussesAll = Object.keys(trussObjects);
      const picksAll = Object.keys(pickObjects);
      const optsT = trussesAll.map(t => `<option value="${{t}}" ${{rT === t ? 'selected' : ''}}>🏗️ ${{t}}</option>`).join('');
      const optsP = picksAll.map(p => `<option value="${{p}}" ${{rT === p ? 'selected' : ''}}>⛓️ ${{p}}</option>`).join('');

      const infoDetalle = nDir > 0
        ? `<span style="color:#fb923c;">${{nS}}× Soca + ${{nDir}}× CEE16A directos (pasan a Soca si añades Pick/Truss)</span>`
        : `<span style="color:#fde047;">${{nS}}× Soca (${{nM}} mot${{nSp > 0 ? ` · ${{nSp}} vías spare` : ''}})</span>`;

      box.style.display = 'block';
      box.innerHTML = `
        <b>🔌 ${{boName}}</b> <span class="pill">Anclado: ${{obj.userData.anchorLabel}}</span><br>
        ${{infoDetalle}}

        <div class="ctrl-row">
          <span>Reparto zona:</span>
          <span>
            <button class="${{pol === 'auto_cee_then_soca' ? 'active' : ''}}" onclick="setBoPolicy('${{boName}}', 'auto_cee_then_soca')" title="Si sobran 1-2 mot sin Pick/Truss van por CEE; con Pick/Truss pasan a Soca">Auto CEE→Soca</button>
            <button class="${{pol === 'all_soca' ? 'active' : ''}}" onclick="setBoPolicy('${{boName}}', 'all_soca')" title="Todo en Socapex dejando vías libres de spare">Todo Soca</button>
            <button class="${{pol === 'all_direct' ? 'active' : ''}}" onclick="setBoPolicy('${{boName}}', 'all_direct')">Directo CEE</button>
          </span>
        </div>

        <div class="ctrl-row">
          <span>Alimentado desde:</span>
          <span>
            <button class="${{sd === 'L' ? 'active' : ''}}" onclick="setBoDistroSide('${{boName}}', 'L')">Control L</button>
            <button class="${{sd === 'R' ? 'active' : ''}}" onclick="setBoDistroSide('${{boName}}', 'R')">Control R</button>
          </span>
        </div>

        <select onchange="setBoRouteTarget('${{boName}}', this.value)">
          <option value="auto" ${{rT === 'auto' ? 'selected' : ''}}>✨ Subida Auto (seguir Truss/Pick o Frame)</option>
          <option value="plomo" ${{rT === 'plomo' ? 'selected' : ''}}>⬇️ Subida A plomo (sin Truss)</option>
          ${{optsT}}${{optsP}}
        </select>
        ${{(trussesAll.length > 0 && rT !== 'plomo') ? `
          <div style="margin-top:6px;">
            <span style="color:#fde047;">Punto de subida en Truss: <b id="bo-climb-val">${{pct}}%</b></span>
            <input type="range" min="0" max="100" step="5" value="${{pct}}" oninput="setBoClimbT('${{boName}}', this.value)">
          </div>
        ` : ''}}
        <span style="color:#9fb3c8; font-size:10px; display:block; margin-top:4px;">X:${{ac[0].toFixed(2)}}m | Y:${{ac[1].toFixed(2)}}m | Z:${{ac[2].toFixed(2)}}m</span>
        <div class="btn-row">
          <button class="primary" onclick="reubicarCajetinEnAnclaje('${{boName}}')">🎯 Reanclar a Frame/Truss</button>
          <button class="danger" onclick="eliminarCajetinSoca('${{boName}}')">🗑️ Eliminar</button>
        </div>
      `;
    }} else if (obj.userData.type === 'cajetin') {{
      box.style.display = 'block';
      box.innerHTML = `
        <b>📦 ${{obj.userData.name}}</b> (NL8 In/Thru → 4× NLT4)<br>
        <span style="color:#9fb3c8;">ArrayCalc:</span> <b>X:</b> ${{ac[0].toFixed(2)}}m | <b>Y:</b> ${{ac[1].toFixed(2)}}m | <b>Z:</b> ${{ac[2].toFixed(2)}}m
      `;
    }} else if (obj.userData.type === 'pick') {{
      const conectados = [...new Set(runEntries.filter(e => (e.run.route || []).includes(obj.userData.name)).map(e => e.run.system))].join(', ') || 'Ninguno';
      box.style.display = 'block';
      box.innerHTML = `
        <b>⛓️ Motor: ${{obj.userData.name}}</b><br>
        <span style="color:#9fb3c8;">Sistemas:</span> ${{conectados}}<br>
        <div class="ctrl-row">
          <span>Altura Z: <b>${{ac[2].toFixed(1)}} m</b></span>
          <span>
            <button onclick="stepPickZ(-1.0)">-1m</button>
            <button onclick="stepPickZ(-0.5)">-0.5</button>
            <button onclick="stepPickZ(0.5)">+0.5</button>
            <button onclick="stepPickZ(1.0)">+1m</button>
          </span>
        </div>
        <span style="color:#9fb3c8; font-size:10px;">X:${{ac[0].toFixed(2)}}m | Y:${{ac[1].toFixed(2)}}m | Z:${{ac[2].toFixed(2)}}m</span>
        <div class="btn-row">
          <button class="danger" onclick="eliminarPickSeleccionado()">🗑️ Eliminar Pick</button>
        </div>
      `;
    }} else if (obj.userData.type === 'truss') {{
      const cfg = obj.userData.cfg;
      const infoM = getTrussMotorInfo(cfg);
      const despiece = textoModulosTruss(cfg);
      const wPts = getTrussWorldPoints(obj);
      const conectados = [...new Set(runEntries.filter(e => (e.run.route || []).includes(obj.userData.name)).map(e => e.run.system))].join(', ') || 'Ninguno';

      const lenRow = (label, field, val) => `
        <div class="ctrl-row">
          <span>${{label}}: <b>${{val.toFixed(1)}} m</b></span>
          <span>
            <button onclick="stepTrussLen('${{field}}', -1.0)">-1m</button>
            <button onclick="stepTrussLen('${{field}}', -0.5)">-0.5</button>
            <button onclick="stepTrussLen('${{field}}', 0.5)">+0.5</button>
            <button onclick="stepTrussLen('${{field}}', 1.0)">+1m</button>
          </span>
        </div>
      `;

      const zLabels = cfg.shape === 'I'
        ? ['Z Motor Inicio', 'Z Motor Final']
        : (cfg.shape === 'L'
            ? ['Z Inicio', 'Z Esquina 90°', 'Z Final']
            : ['Z Inicio', 'Z Esquina 1', 'Z Esquina 2', 'Z Final']);

      const zRowsHtml = wPts.map((pt, idxZ) => `
        <div class="ctrl-row" style="margin-top:4px; padding-top:4px;">
          <span>${{zLabels[idxZ]}}: <b>${{pt.y.toFixed(1)}} m</b></span>
          <span>
            <button onclick="stepTrussNodeZ(${{idxZ}}, -1.0)">-1m</button>
            <button onclick="stepTrussNodeZ(${{idxZ}}, -0.5)">-0.5</button>
            <button onclick="stepTrussNodeZ(${{idxZ}}, 0.5)">+0.5</button>
            <button onclick="stepTrussNodeZ(${{idxZ}}, 1.0)">+1m</button>
          </span>
        </div>
      `).join('');

      box.style.display = 'block';
      box.innerHTML = `
        <b>🏗️ ${{obj.userData.name}}</b> <span class="pill">${{infoM.totalLen.toFixed(1)}} m</span><br>
        <span style="color:#c4b5fd;">Despiece:</span> ${{despiece.text}}<br>
        <span style="color:#9fb3c8;">Sistemas:</span> ${{conectados}}

        <div class="ctrl-row">
          <span>Forma:</span>
          <span>
            <button class="${{cfg.shape === 'I' ? 'active' : ''}}" onclick="setTrussShape('I')">Recto</button>
            <button class="${{cfg.shape === 'L' ? 'active' : ''}}" onclick="setTrussShape('L')">En L</button>
            <button class="${{cfg.shape === 'U' ? 'active' : ''}}" onclick="setTrussShape('U')">En U</button>
            ${{cfg.shape !== 'I' ? '<button onclick="voltearTruss()" title="Voltear giro L/U">⇄</button>' : ''}}
          </span>
        </div>

        <div class="ctrl-row" style="flex-direction:column; align-items:stretch;">
          <div style="display:flex; justify-content:space-between; align-items:center;">
            <span>Ángulo: <b id="truss-angle-val">${{cfg.rotDeg}}°</b></span>
            <span>
              <button onclick="stepTrussAngle(-15)">-15°</button>
              <button onclick="stepTrussAngle(-5)">-5°</button>
              <button onclick="stepTrussAngle(5)">+5°</button>
              <button onclick="stepTrussAngle(15)">+15°</button>
              <button onclick="stepTrussAngle(90)">+90°</button>
            </span>
          </div>
          <input id="truss-angle-slider" type="range" min="0" max="359" step="1" value="${{cfg.rotDeg}}" oninput="setTrussAngle(this.value, true)">
        </div>

        ${{lenRow('Tramo A', 'lenA', cfg.lenA)}}
        ${{cfg.shape !== 'I' ? lenRow('Tramo B', 'lenB', cfg.lenB) : ''}}
        ${{cfg.shape === 'U' ? lenRow('Tramo C', 'lenC', cfg.lenC) : ''}}

        <div class="ctrl-row" style="border-top:1px solid rgba(167,139,250,0.35);">
          <span style="color:#fde047;"><b>↕️ Altura Z por punto / motor</b></span>
          <button onclick="nivelarTruss()" title="Igualar alturas">Nivelar</button>
        </div>
        ${{zRowsHtml}}

        <div class="ctrl-row">
          <span>⛓️ Motores: <b>${{infoM.totalMotors}}</b> <span style="color:#9fb3c8;">(mín ${{infoM.minMotors}} · vano ${{infoM.maxSpacing.toFixed(1)}}m)</span></span>
          <span>
            <button onclick="stepTrussExtraMotors(-1)">- Extra</button>
            <button class="primary" onclick="stepTrussExtraMotors(1)">+ Extra</button>
          </span>
        </div>

        <div class="btn-row">
          <button class="truss-btn" onclick="encadenarTrussDesdeSeleccion()">+ Encadenar otro Truss (salto 1m)</button>
          <button class="danger" onclick="eliminarTrussSeleccionado()">🗑️ Eliminar</button>
        </div>
      `;
    }}
    return;
  }}

  if (selectedMotorId && currentMotorMap[selectedMotorId]) {{
    const m = currentMotorMap[selectedMotorId];
    const cfg = m.cfg;
    const isSpare = cfg.status === 'spare';
    const curFeedVal = cfg.feedType === 'breakout' ? cfg.breakoutId : `DIRECT_${{cfg.distroSide || m.side}}`;

    const boOpts = Object.values(socaBreakouts).map(bo => {{
      const cnt = bo.userData.motorCount;
      return `<option value="${{bo.userData.name}}" ${{curFeedVal === bo.userData.name ? 'selected' : ''}}>🔌 ${{bo.userData.name}} (${{cnt}} mot · ${{bo.userData.socaCount}}× Soca)</option>`;
    }}).join('');

    const trussesAll = Object.keys(trussObjects);
    const picksAll = Object.keys(pickObjects);
    const optsT = trussesAll.map(t => `<option value="${{t}}" ${{cfg.routeMode === t ? 'selected' : ''}}>🏗️ ${{t}}</option>`).join('');
    const optsP = picksAll.map(p => `<option value="${{p}}" ${{cfg.routeMode === p ? 'selected' : ''}}>⛓️ ${{p}}</option>`).join('');

    box.style.display = 'block';
    box.innerHTML = `
      <b>⛓️ Punto Motor: ${{m.label}}</b> <span class="pill">${{isSpare ? 'SPARE' : (m.effectiveFeed === 'breakout' ? 'SOCA' : 'CEE DIRECTO')}}</span><br>
      <span style="color:#9fb3c8;">Alimentación (Cajetín Soca o Directo):</span>
      <select onchange="setMotorFeed('${{m.id}}', this.value)" ${{isSpare ? 'disabled' : ''}}>
        ${{boOpts}}
        <option value="DIRECT_L" ${{curFeedVal === 'DIRECT_L' ? 'selected' : ''}}>⚡ Directo CEE16A desde Control L</option>
        <option value="DIRECT_R" ${{curFeedVal === 'DIRECT_R' ? 'selected' : ''}}>⚡ Directo CEE16A desde Control R</option>
      </select>

      <span style="color:#9fb3c8; display:block; margin-top:6px;">Ruta del cable CEE16A:</span>
      <select onchange="setMotorRouteMode('${{m.id}}', this.value)" ${{isSpare ? 'disabled' : ''}}>
        <option value="auto" ${{cfg.routeMode === 'auto' ? 'selected' : ''}}>✨ Auto (seguir Truss del array)</option>
        <option value="plomo" ${{cfg.routeMode === 'plomo' ? 'selected' : ''}}>⬇️ A plomo (sin Truss ni Pick)</option>
        ${{optsT}}${{optsP}}
      </select>

      <div class="btn-row">
        <button class="motor-btn" onclick="crearCajetinParaMotor('${{m.id}}')">+ Nuevo Cajetín aquí</button>
        <button class="primary" onclick="crearPickParaMotor('${{m.id}}')">+ Pick para motor</button>
        <button class="${{isSpare ? 'success' : 'danger'}}" onclick="toggleMotorSpare('${{m.id}}')">
          ${{isSpare ? '✅ Activar cable' : '🚫 Dejar en Spare'}}
        </button>
      </div>
    `;
    return;
  }}

  if (selectedRunEntry) {{
    const r = selectedRunEntry.run;
    const ruta = r.route || [];
    const meta = sysMeta[r.system];
    const picksDisponibles = Object.keys(pickObjects).filter(p => !ruta.includes(p));
    const trussesDisponibles = Object.keys(trussObjects).filter(t => !ruta.includes(t));
    let selHtml = '';
    if (trussesDisponibles.length > 0 || picksDisponibles.length > 0) {{
      const optsT = trussesDisponibles.map(t => `<option value="${{t}}">🏗️ ${{t}}</option>`).join('');
      const optsP = picksDisponibles.map(p => `<option value="${{p}}">⛓️ ${{p}}</option>`).join('');
      selHtml = `<select onchange="anadirNodoExistenteARuta(this.value)"><option value="">— Añadir Truss o Pick existente a la ruta —</option>${{optsT}}${{optsP}}</select>`;
    }}

    const lastNode = ruta.length > 0 ? ruta[ruta.length - 1] : null;
    let dropHtml = '';
    if (lastNode && trussObjects[lastNode]) {{
      const pct = Math.round((r.dropT !== undefined ? r.dropT : 1.0) * 100);
      dropHtml = `
        <div style="margin-top:6px;">
          <span style="color:#c4b5fd;">Punto de bajada en ${{lastNode}}: <b id="drop-pct-val">${{pct}}%</b></span>
          <input type="range" min="0" max="100" step="5" value="${{pct}}" oninput="cambiarPuntoBajadaCable(this.value)">
        </div>
      `;
    }}

    let motArrayHtml = '';
    if (meta && meta.flown) {{
      const nM = meta.motors !== undefined ? meta.motors : 2;
      motArrayHtml = `
        <div class="ctrl-row">
          <span>⛓️ Motores del array: <b>${{nM}}</b></span>
          <button onclick="toggleArrayMotors('${{r.system}}')">Cambiar a ${{nM === 2 ? '1' : '2'}} motor(es)</button>
        </div>
      `;
    }}

    const warnTxt = selectedRunEntry.maxJumpDist > 4.0
      ? `<div class="warn-txt">⚠️ Salto aéreo de ${{selectedRunEntry.maxJumpDist.toFixed(1)}} m (&gt; 4 m recomendados)</div>`
      : '';

    box.style.display = 'block';
    box.innerHTML = `
      <b>🔌 ${{r.system}}</b> (${{r.modelo}} · ${{r.modo}})<br>
      <span style="color:#9fb3c8;">Tirada:</span> ${{r.cableCount}}× ${{r.cableType.split(' (')[0]}} → ${{r.rack}}<br>
      <span style="color:#9fb3c8;">Ruta:</span> <b>${{getRouteLabel(ruta)}}</b>
      ${{warnTxt}}
      <label style="font-size:11px; color:#cbd5e1; display:block; margin-top:4px;">
        <input type="checkbox" id="chk-solo-tirada"> Aplicar solo a esta tirada
      </label>
      <div class="btn-row">
        <button class="truss-btn" onclick="crearNuevoTrussParaSeleccion()">+ Nuevo Truss</button>
        <button class="primary" onclick="crearNuevoPickParaSeleccion()">+ Motor Pick</button>
        ${{ruta.length > 0 ? '<button onclick="quitarUltimoNodoRuta()">↩️ Quitar último</button>' : ''}}
        <button onclick="volverAPlomoSeleccion()">⬇️ A plomo</button>
      </div>
      ${{selHtml}}
      ${{dropHtml}}
      ${{motArrayHtml}}
    `;
    return;
  }}

  box.style.display = 'none';
}}

window.exportReportCSV = () => {{
  const lines = [];
  lines.push('=== DETALLE DE TIRADAS DE AUDIO ===');
  lines.push('Sistema;Material;Modo;Ruta Desembarco;Origen;Canales;Tipo Cable;Cantidad;Real (m);Con Coca (m);Tiro Estandar;Breakouts 2xNLT4');

  const resumenCarga = {{}};
  let totalBO = 0;

  runEntries.forEach(e => {{
    const r = e.run;
    const cableShort = r.cableType.split(' (')[0];
    lines.push([
      r.system, r.modelo, r.modo, getRouteLabel(r.route), r.rack, r.channels,
      cableShort, r.cableCount, e.lastDist.toFixed(1), e.lastTotal.toFixed(1),
      e.lastTiro, r.breakouts
    ].join(';'));

    const key = `${{cableShort}} - ${{e.lastTiro}}`;
    resumenCarga[key] = (resumenCarga[key] || 0) + r.cableCount;
    totalBO += r.breakouts;
  }});

  ffReportRows.forEach(r => {{
    lines.push([
      r.sys, r.mat, r.modo, r.des, r.rack, r.ch,
      r.cable, r.count, r.dist.toFixed(1), r.total.toFixed(1),
      r.tiro, r.bo
    ].join(';'));
    const key = `${{r.cable}} - ${{r.tiro}}`;
    resumenCarga[key] = (resumenCarga[key] || 0) + r.count;
  }});

  lines.push('');
  lines.push('=== CABLEADO DE MOTORES (SOCAPEX 4-MOT + CEE16A 4-PIN ROJO) ===');
  lines.push('Motor / Troncal;Detalle;Desembarco;Origen;Tipo Cable;Cantidad;Real (m);Total con Margen (m);Tiros Estandar');

  const resumenMotores = {{}};
  let totalSocaBO = 0;
  Object.values(socaBreakouts).forEach(bo => {{
    if (bo.userData.socaCount > 0) totalSocaBO += bo.userData.socaCount;
  }});

  motorReportRows.forEach(r => {{
    if (r.isSpare) {{
      lines.push([r.sys, 'SPARE (Sin cable)', '-', '-', 'SPARE', 0, '0.0', '0.0', 'SPARE'].join(';'));
      return;
    }}
    const tirosStr = r.piezas.map(p => `${{p}}m`).join(' + ');
    lines.push([
      r.sys, r.mat, r.des, r.rack, r.cable, r.count,
      r.dist.toFixed(1), r.total.toFixed(1), tirosStr
    ].join(';'));

    r.piezas.forEach(p => {{
      const k = `${{r.cable}} - ${{p}}m`;
      resumenMotores[k] = (resumenMotores[k] || 0) + r.count;
    }});
  }});

  const trussModsTotal = {{}};
  let totalCorners = 0;
  let totalTrussMotors = 0;
  Object.values(trussObjects).forEach(grp => {{
    const d = textoModulosTruss(grp.userData.cfg);
    const infoM = getTrussMotorInfo(grp.userData.cfg);
    Object.entries(d.mods).forEach(([m, cnt]) => {{ trussModsTotal[m] = (trussModsTotal[m] || 0) + cnt; }});
    totalCorners += d.corners;
    totalTrussMotors += infoM.totalMotors;
  }});

  lines.push('');
  lines.push('=== RESUMEN DE CARGA (AUDIO + MOTORES + RIGGING) ===');
  lines.push('Material;Cantidad');
  Object.keys(resumenCarga).sort().forEach(k => lines.push(`${{k}};${{resumenCarga[k]}}`));
  if (totalBO > 0) lines.push(`Breakout NLT8 a 2xNLT4;${{totalBO}}`);
  const nCajetines = Object.keys(cajetinObjects).length;
  if (nCajetines > 0) lines.push(`Cajetín NL8 (In/Thru -> 4xNLT4);${{nCajetines * (DATA.frontfill?.trunksCount || 1)}}`);
  Object.keys(resumenMotores).sort().forEach(k => lines.push(`${{k}};${{resumenMotores[k]}}`));
  if (totalSocaBO > 0) lines.push(`Cajetín / Breakout Socapex a 4xCEE16A Rojo;${{totalSocaBO}}`);
  const nDistros = Object.values(motorDistroObjects).filter(d => d.userData.lastMotorCount > 0).length;
  if (nDistros > 0) lines.push(`Control de Motores (Distro);${{nDistros}}`);
  const nPicks = Object.keys(pickObjects).length;
  if (nPicks > 0) lines.push(`Motores Cable Pick;${{nPicks}}`);
  [4, 3, 2, 1, 0.5].forEach(m => {{
    if (trussModsTotal[m]) lines.push(`Truss Modulo ${{m}}m;${{trussModsTotal[m]}}`);
  }});
  if (totalCorners > 0) lines.push(`Truss Dado Esquina 90 grados;${{totalCorners}}`);
  if (totalTrussMotors > 0) lines.push(`Motores Truss;${{totalTrussMotors}}`);

  if (Object.keys(trussObjects).length > 0) {{
    lines.push('');
    lines.push('=== DETALLE DE TRUSSES Y MOTORES (RIGGING) ===');
    lines.push('Truss;Forma;Angulo (deg);Longitud Total (m);Despiece Modulos;Motores;Vano Max (m);Punto Motor;X Fondo (m);Y Ancho (m);Z Altura (m)');
    Object.entries(trussObjects).forEach(([name, grp]) => {{
      const cfg = grp.userData.cfg;
      const wPts = getTrussWorldPoints(grp);
      const infoM = getTrussMotorInfo(cfg);
      const despiece = textoModulosTruss(cfg);
      const formaTxt = cfg.shape === 'I' ? 'Recto' : (cfg.shape === 'L' ? 'En L' : 'En U');
      infoM.dists.forEach((d, idxM) => {{
        const pW = samplePointAlongPolyline(wPts, d);
        const ac = threeToAc(pW);
        lines.push([
          name, formaTxt, cfg.rotDeg || 0, infoM.totalLen.toFixed(1), despiece.text, infoM.totalMotors,
          infoM.maxSpacing.toFixed(2), `Motor ${{idxM + 1}} (${{d.toFixed(2)}}m)`,
          ac[0].toFixed(2), ac[1].toFixed(2), ac[2].toFixed(2)
        ].join(';'));
      }});
    }});
  }}

  lines.push('');
  lines.push('=== POSICIONES FINALES 3D (ARRAYCALC X,Y,Z) ===');
  lines.push('Elemento;Tipo;X Fondo (m);Y Ancho (m);Z Altura (m)');
  Object.entries(rackObjects).forEach(([name, grp]) => {{
    const ac = threeToAc(grp.position);
    lines.push(`${{name}};Touring Rack;${{ac[0].toFixed(2)}};${{ac[1].toFixed(2)}};${{ac[2].toFixed(2)}}`);
  }});
  Object.values(motorDistroObjects).forEach((grp) => {{
    const ac = threeToAc(grp.position);
    lines.push(`${{grp.userData.name}};Control Motores;${{ac[0].toFixed(2)}};${{ac[1].toFixed(2)}};${{ac[2].toFixed(2)}}`);
  }});
  Object.values(socaBreakouts).forEach((grp) => {{
    if (grp.userData.socaCount > 0) {{
      const ac = threeToAc(grp.position);
      lines.push(`${{grp.userData.name}};Cajetín Soca->CEE16A (${{grp.userData.anchorLabel}});${{ac[0].toFixed(2)}};${{ac[1].toFixed(2)}};${{ac[2].toFixed(2)}}`);
    }}
  }});
  Object.entries(cajetinObjects).forEach(([name, grp]) => {{
    const ac = threeToAc(grp.position);
    lines.push(`${{name}};Cajetín FF NL8;${{ac[0].toFixed(2)}};${{ac[1].toFixed(2)}};${{ac[2].toFixed(2)}}`);
  }});
  Object.entries(pickObjects).forEach(([name, grp]) => {{
    const ac = threeToAc(grp.position);
    lines.push(`${{name}};Motor Cable Pick;${{ac[0].toFixed(2)}};${{ac[1].toFixed(2)}};${{ac[2].toFixed(2)}}`);
  }});

  const blob = new Blob(["\\uFEFF" + lines.join('\\n')], {{ type: 'text/csv;charset=utf-8;' }});
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${{DATA.projectName || 'Diseno_3D'}}_Report.csv`;
  a.click();
  URL.revokeObjectURL(url);
}};

transform.addEventListener('objectChange', () => {{
  if (transform.object) {{
    if (transform.object.position.y < 0) transform.object.position.y = 0;
    if (transform.object.userData.type === 'soca_breakout') {{
      transform.object.userData.manualMoved = true;
    }}
  }}
  updateCablesAndTable();
}});

const raycaster = new THREE.Raycaster();
raycaster.params.Line.threshold = 0.35;
const mouse = new THREE.Vector2();
let pointerDownPos = null;

renderer.domElement.addEventListener('pointerdown', (e) => {{ pointerDownPos = {{ x: e.clientX, y: e.clientY }}; }});
renderer.domElement.addEventListener('pointerup', (e) => {{
  if (!pointerDownPos) return;
  if (Math.hypot(e.clientX - pointerDownPos.x, e.clientY - pointerDownPos.y) > 5) return;

  const rect = renderer.domElement.getBoundingClientRect();
  mouse.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
  mouse.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(mouse, camera);

  // 1) Puntos de motor clicables (esferas rojas/grises)
  const visibleMotors = motorClickableMeshes.filter(m => m.visible);
  const hitsMotor = raycaster.intersectObjects(visibleMotors, false);
  if (hitsMotor.length > 0) {{
    selectMotorPoint(hitsMotor[0].object.userData.motorId);
    return;
  }}

  // 2) Objetos arrastrables (Racks, Distros, Cajetines Soca, Trusses, Picks, Cajetines FF)
  const visibleDraggables = draggableMeshes.filter(m => m.visible && (!m.userData.parentGroup || m.userData.parentGroup.visible));
  const hitsObj = raycaster.intersectObjects(visibleDraggables, false);
  if (hitsObj.length > 0) {{
    selectedRunEntry = null;
    selectedMotorId = null;
    selectedBoNameForSoca = null;
    transform.attach(hitsObj[0].object.userData.parentGroup);
    updateCablesAndTable();
    return;
  }}

  // 3) Cables de Audio
  const visibleCables = cableLines.filter(l => l.visible);
  const hitsCable = raycaster.intersectObjects(visibleCables, false);
  if (hitsCable.length > 0) {{
    selectCableEntry(hitsCable[0].object.userData.runEntry);
    return;
  }}

  // 4) Cables Socapex de Motores
  const visibleSoca = socaClickableLines.filter(l => l.visible);
  const hitsSoca = raycaster.intersectObjects(visibleSoca, false);
  if (hitsSoca.length > 0) {{
    selectSocaByBoName(hitsSoca[0].object.userData.boName);
    return;
  }}

  // 5) Clic en vacío -> deseleccionar
  if (!transform.dragging) {{
    transform.detach();
    selectedRunEntry = null;
    selectedMotorId = null;
    selectedBoNameForSoca = null;
    updateCablesAndTable();
  }}
}});

window.addEventListener('keydown', (e) => {{
  if (e.key === 'Escape') {{
    transform.detach();
    selectedRunEntry = null;
    selectedMotorId = null;
    selectedBoNameForSoca = null;
    updateCablesAndTable();
  }}
}});

window.setView = (mode) => {{
  if (mode === 'foh')  {{ camera.position.set(0, 9, 26); orbit.target.set(0, 5, 0); }}
  if (mode === 'top')  {{ camera.position.set(0, 34, 0.1); orbit.target.set(0, 0, 0); }}
  if (mode === 'side') {{ camera.position.set(28, 8, 0); orbit.target.set(0, 5, 0); }}
  orbit.update();
}};

window.toggleWireframe = () => {{
  solidVisible = !solidVisible;
  applyLayerVisibility();
}};

let helpAbierta = false;
window.toggleHelp = () => {{
  helpAbierta = !helpAbierta;
  document.getElementById('hud-help-body').style.display = helpAbierta ? 'block' : 'none';
  document.getElementById('btn-toggle-help').textContent = helpAbierta ? '➖' : '➕';
}};

let tablaAbierta = false;
window.toggleTabla = () => {{
  tablaAbierta = !tablaAbierta;
  document.getElementById('hud-table-body').style.display = tablaAbierta ? 'block' : 'none';
  document.getElementById('btn-toggle-tabla').textContent = tablaAbierta ? '➖' : '➕';
}};

window.addEventListener('resize', () => {{
  camera.aspect = container.clientWidth / container.clientHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(container.clientWidth, container.clientHeight);
}});

updateCablesAndTable();
function animate() {{
  requestAnimationFrame(animate);
  orbit.update();
  renderer.render(scene, camera);
}}
animate();
</script>
</body>
</html>
"""

components.html(html_threejs, height=790, scrolling=False)
